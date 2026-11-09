"""Portable frozen RGB-to-ONNX semantic runner; model/environment are local dependencies.
Derived from the reviewed 20261103 runner; no training, uploads, or weight redistribution.
"""
from pathlib import Path
import argparse
import hashlib
import json
import math
import os
import threading
import time
import importlib.metadata
from datetime import datetime, timezone
import ctypes

def preload_windows_runtime():
    loaded=[]
    if os.name=='nt':
        directory=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32'
        for name in ('vcruntime140.dll','vcruntime140_1.dll','msvcp140.dll','msvcp140_1.dll','msvcp140_2.dll','concrt140.dll'):
            path=directory/name
            if path.is_file(): ctypes.WinDLL(str(path));loaded.append(str(path))
    return loaded
PRELOADED_RUNTIME=preload_windows_runtime()
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageDraw
import psutil
import rasterio
from rasterio.features import shapes, geometry_mask
from rasterio.transform import Affine
from pyproj import Transformer, Geod
from shapely.geometry import shape, mapping
from shapely.ops import transform as transform_geometry

ROOT=Path(__file__).resolve().parent
ort.disable_telemetry_events()
SOURCE=ROOT/'imagery'
MODEL=ROOT/'models/buildings_ramp_XUnet_256.onnx'
EXPECTED='97cdf2d6c45daad8367efdb86dbb421a40926a50d4b493df6e71360b0cb03920'

def dump(path,data):
    Path(path).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')

def positions(length,tile,stride):
    return list(range(0,max(length-tile,0),stride))+[max(length-tile,0)]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',default=str(SOURCE))
    parser.add_argument('--output-root',default=str(ROOT/'results'))
    parser.add_argument('--output-directory')
    parser.add_argument('--mode',choices=['smoke','full'],required=True)
    parser.add_argument('--model',default=str(MODEL))
    parser.add_argument('--sha256',default=EXPECTED)
    parser.add_argument('--class-name',default='BUILDING')
    parser.add_argument('--threads',type=int,default=4)
    parser.add_argument('--target-gsd',type=float)
    parser.add_argument('--threshold',type=float,default=.5)
    parser.add_argument('--budget-s',type=float,default=240)
    parser.add_argument('--tag',default='')
    parser.add_argument('--crop-box',type=int,nargs=4,help='Explicit original-pixel x,y,width,height; retained in contract')
    args=parser.parse_args()
    start=time.perf_counter(); process=psutil.Process(); initial_cpu=process.cpu_times()
    assert all(c.isalnum() or c in '_-' for c in args.tag)
    source=Path(args.source)
    output=Path(args.output_directory) if args.output_directory else Path(args.output_root)/(f'{args.class_name.lower()}_{args.mode}'+('_'+args.tag if args.tag else ''))
    output.mkdir(parents=True,exist_ok=True)
    if (output/'summary.json').exists(): raise FileExistsError('Preserve previous run; choose another result directory')
    event_path=output/'inference.jsonl'
    if event_path.exists():event_path=output/f'inference_{time.time_ns()}.jsonl'
    eventfile=event_path.open('w',encoding='utf-8')
    def log(event,**values):
        record=dict(event=event,elapsed_s=round(time.perf_counter()-start,5),utc=datetime.now(timezone.utc).isoformat(),clock='time.perf_counter')
        record.update(values)
        line=json.dumps(record,ensure_ascii=False,allow_nan=False)
        eventfile.write(line+'\n');eventfile.flush();print(line,flush=True)
    peak=[0]; stopped=threading.Event()
    def monitor():
        while not stopped.wait(.05): peak[0]=max(peak[0],process.memory_info().rss)
    threading.Thread(target=monitor,daemon=True).start()
    model=Path(args.model); digest=hashlib.sha256(model.read_bytes()).hexdigest()
    assert digest==args.sha256,'MODEL_SHA256_MISMATCH'
    options=ort.SessionOptions();options.intra_op_num_threads=args.threads
    options.inter_op_num_threads=1;options.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
    options.graph_optimization_level=ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    session=ort.InferenceSession(str(model),sess_options=options,providers=['CPUExecutionProvider'])
    inp=session.get_inputs()[0];meta=session.get_modelmeta().custom_metadata_map
    labels=json.loads(meta.get('class_names','{}'))
    assert args.class_name.lower() in labels.get('1','').lower(),'POSITIVE_CLASS_MAPPING_UNCONFIRMED'
    tile=inp.shape[-1]; assert type(tile)==int and inp.shape[-3]==3
    model_gsd=args.target_gsd or float(meta.get('resolution','50'))/100
    config=dict(model=str(model),model_sha256=digest,model_bytes=model.stat().st_size,
        input_name=inp.name,input_shape=inp.shape,output_shapes=[o.shape for o in session.get_outputs()],
        onnx_metadata=meta,provider=session.get_providers(),threads=args.threads,target_ground_gsd_m=model_gsd,
        runtime_preloaded_in_process=PRELOADED_RUNTIME,onnx_runtime_telemetry_disabled=True,
        input_normalization='RGB uint8 / 255 -> float32 NCHW; per GeoDeep preprocess',
        threshold=args.threshold,minimum_vector_pixels=16,mode=args.mode,
        versions={k:importlib.metadata.version(k) for k in ['numpy','onnxruntime','Pillow','rasterio','pyproj','shapely','psutil']})
    log('model_loaded',**config)
    with rasterio.open(source/'source_imagery.tif') as ds:
        assert ds.crs.to_epsg()==3857 and ds.count==3 and ds.width>=256 and ds.height>=256
        original=ds.read();base_transform=ds.transform;source_crs=ds.crs.to_string()
    jpg=np.asarray(Image.open(source/'source_imagery.jpg').convert('RGB'))
    assert np.array_equal(original.transpose(1,2,0),jpg),'JPEG_GEOTIFF_PIXEL_MISMATCH'
    source_sha=hashlib.sha256((source/'source_imagery.jpg').read_bytes()).hexdigest()
    geo_sha=hashlib.sha256((source/'source_imagery.tif').read_bytes()).hexdigest()
    meta_sha=hashlib.sha256((source/'imagery-source.json').read_bytes()).hexdigest()
    w,h=jpg.shape[1],jpg.shape[0]
    if args.mode=='smoke':
        cw,ch=min(1536,w),min(1536,h);x0,y0=(w-cw)//2,(h-ch)//2
    else: x0,y0,cw,ch=0,0,w,h
    if args.crop_box:
        x0,y0,cw,ch=args.crop_box
        assert min(x0,y0)>=0 and min(cw,ch)>0 and x0+cw<=w and y0+ch<=h
    to_lonlat=Transformer.from_crs(3857,4326,always_xy=True)
    cx,cy=base_transform*(w/2,h/2);lon,lat=to_lonlat.transform(cx,cy)
    gx,gy=base_transform*(w/2+1,h/2);lonx,latx=to_lonlat.transform(gx,gy)
    gx,gy=base_transform*(w/2,h/2+1);lony,laty=to_lonlat.transform(gx,gy)
    geod=Geod(ellps='WGS84');gsdx=geod.inv(lon,lat,lonx,latx)[2];gsdy=geod.inv(lon,lat,lony,laty)[2]
    rw=max(1,round(cw*gsdx/model_gsd));rh=max(1,round(ch*gsdy/model_gsd))
    crop=Image.fromarray(jpg[y0:y0+ch,x0:x0+cw]);rgb=np.asarray(crop.resize((rw,rh),Image.Resampling.BILINEAR))
    transform=base_transform*Affine.translation(x0,y0)*Affine.scale(cw/rw,ch/rh)
    stride=round(tile*.75);xs=positions(rw,tile,stride);ys=positions(rh,tile,stride)
    score=np.zeros((rh,rw),np.float32);weight=np.zeros_like(score)
    run_times=[];rawstats=None;score_kind=None
    log('source_verified',jpeg_sha256=source_sha,geotiff_sha256=geo_sha,metadata_sha256=meta_sha,
        jpeg_geotiff_identical=True,source_size=[w,h],source_crop=[x0,y0,cw,ch],work_size=[rw,rh],
        source_ground_pixel_m=[gsdx,gsdy],affine=list(transform)[:6],source_crs=source_crs,
        tiles=len(xs)*len(ys),tile_size=tile,stride=stride)
    for n,(y,x) in enumerate((y,x) for y in ys for x in xs):
        if time.perf_counter()-start>args.budget_s: raise TimeoutError('INFERENCE_STAGE_TIME_BUDGET')
        patch=rgb[y:y+tile,x:x+tile]
        ph,pw=patch.shape[:2]
        patch=np.pad(patch,((0,tile-ph),(0,tile-pw),(0,0)),mode='edge')
        tensor=np.ascontiguousarray(patch.transpose(2,0,1)[None].astype(np.float32)/255)
        t=time.perf_counter(); raw=session.run(None,{inp.name:tensor})[0];run_times.append(time.perf_counter()-t)
        assert raw.ndim==4 and raw.shape[0]==1 and raw.shape[2:]==(tile,tile)
        if rawstats is None:
            rawstats=dict(shape=list(raw.shape),min=float(raw.min()),max=float(raw.max()),
                channel_sum_min=float(raw.sum(axis=1).min()),channel_sum_max=float(raw.sum(axis=1).max()),
                raw_tensor_sha256=hashlib.sha256(raw.tobytes()).hexdigest())
            log('raw_output_observed',**rawstats)
            # This export wraps foreground as [1-score,score]. Some values can
            # overshoot [0,1]. Keep the release's 0.5 decision boundary; do not
            # invent a softmax/sigmoid or call raw scores calibrated probability.
            assert raw.shape[1]==2
            assert np.allclose(raw.sum(axis=1),1,atol=1e-4),'OUTPUT_NOT_COMPLEMENTARY_BINARY_SCORES'
            score_kind=('normalized_class_scores_uncalibrated' if raw.min()>=0 and raw.max()<=1
                        else 'complementary_raw_class_scores_not_probabilities')
            log('first_real_inference',raw_output=rawstats,tile_s=run_times[-1],score_kind=score_kind)
        assert np.isfinite(raw).all()
        score[y:y+ph,x:x+pw]+=raw[0,1,:ph,:pw];weight[y:y+ph,x:x+pw]+=1
        log('tile',index=n+1,total=len(xs)*len(ys),tile_s=run_times[-1],rss_bytes=process.memory_info().rss)
    assert weight.min()>=1
    score/=weight; mask=(score>=args.threshold).astype('uint8')
    profile=dict(driver='GTiff',height=rh,width=rw,count=1,crs=source_crs,transform=transform,compress='deflate')
    with rasterio.open(output/'model_score.tif','w',dtype='float32',**profile) as ds:
        ds.write(score,1);ds.update_tags(evidence='MODEL_CANDIDATE_UNREVIEWED',calibrated='false',score_kind=score_kind)
    with rasterio.open(output/'mask.tif','w',dtype='uint8',**profile) as ds: ds.write(mask,1)
    Image.fromarray(mask*255).save(output/'mask.png')
    features=[];pixel_features=[];removed=0;retained_px=0
    for geometry,value in shapes(mask,mask=mask.astype(bool),transform=Affine.identity(),connectivity=4):
        pixel=shape(geometry)
        if pixel.area<16: removed+=1; continue
        assert pixel.is_valid
        idx=len(features)+1; bounds=pixel.bounds
        bx,by,bxx,byy=map(int,bounds);inside=geometry_mask([geometry],out_shape=(byy-by,bxx-bx),
            transform=Affine.translation(bx,by),invert=True)
        local_score=score[by:byy,bx:bxx][inside]
        projected=transform_geometry(lambda x,y,z=None:transform*(x,y),pixel)
        geographic=transform_geometry(to_lonlat.transform,projected)
        original_pixel=transform_geometry(lambda x,y,z=None:(x0+x*cw/rw,y0+y*ch/rh),pixel)
        properties=dict(candidate_id=f'{args.class_name.lower()}-{idx:05}',candidate_class=args.class_name,
            evidence='LOCAL_ONNX_SEMANTIC_MODEL',review_status='UNREVIEWED',human_reviewed=False,
            surveyed=False,access_permission_confirmed=False,construction_permission_confirmed=False,
            building_height_m=None,model_sha256=digest,source_image_sha256=source_sha,
            mean_model_score_uncalibrated=float(local_score.mean()),min_model_score_uncalibrated=float(local_score.min()),
            model_grid_pixels=int(pixel.area),threshold=args.threshold)
        retained_px+=int(pixel.area)
        features.append(dict(type='Feature',geometry=mapping(geographic),properties=properties))
        pixel_features.append(dict(candidate_id=properties['candidate_id'],pixel_geometry=mapping(original_pixel),
            projected_geometry_epsg3857=mapping(projected),properties=properties))
    dump(output/'candidates.geojson',dict(type='FeatureCollection',features=features))
    contract=dict(inference_origin='REAL_NEW_CPU_INFERENCE',runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),contract='cad2gis.local_model_candidates.v1',source_image_sha256=source_sha,
        source_geotiff_sha256=geo_sha,source_metadata_sha256=meta_sha,source_size=[w,h],source_crop=[x0,y0,cw,ch],
        model_sha256=digest,model_config=config,review_status='UNREVIEWED',human_reviewed=False,
        interpretation='IMAGE_SEMANTIC_CANDIDATES_NOT_SURVEYED',crs='EPSG:3857',
        pixel_coordinates='Original JPEG pixel corner coordinates: x right, y down',
        business_schema=False,source_manual_geometry_used=False,candidates=pixel_features,
        pending=['HUMAN_REVIEW_REQUIRED','FIELD_ALIGNMENT_UNCONFIRMED','IMAGERY_DATE_UNKNOWN',
            'HEIGHT_NOT_INFERRED','ACCESS_AND_CONSTRUCTION_PERMISSIONS_UNCONFIRMED','LICENSE_CHAIN_REVIEW_REQUIRED'])
    dump(output/'candidate_contract.json',contract)
    overlay=rgb.astype(np.float32).copy();color=np.array([0,230,255] if args.class_name=='BUILDING' else [255,80,180])
    overlay[mask.astype(bool)]=overlay[mask.astype(bool)]*.58+color*.42
    overview=Image.fromarray(overlay.astype('uint8'));overview.thumbnail((1500,1800));overview.save(output/'overlay.jpg',quality=93)
    src=Image.fromarray(rgb);src.thumbnail((1500,1800));src.save(output/'input_at_model_scale.jpg',quality=93)
    panel=Image.new('RGB',(src.width*2,src.height+42),'#171d24');panel.paste(src,(0,42));panel.paste(overview,(src.width,42))
    draw=ImageDraw.Draw(panel);draw.text((10,12),'SOURCE RGB / MODEL SCALE',fill='white')
    draw.text((src.width+10,12),f'{args.class_name} MODEL CANDIDATES / UNREVIEWED',fill='white');panel.save(output/'comparison.jpg',quality=93)
    stopped.set();cpu=process.cpu_times()
    summary=dict(inference_origin='REAL_NEW_CPU_INFERENCE',clock='time.perf_counter',finished_utc=datetime.now(timezone.utc).isoformat(),status='INFERENCE_COMPLETED_CANDIDATES_UNREVIEWED',mode=args.mode,class_name=args.class_name,
        candidate_count=len(features),removed_components_under_16_pixels=removed,
        predicted_positive_pixels=int(mask.sum()),retained_vector_pixels=retained_px,positive_fraction=float(mask.mean()),
        tile_count=len(run_times),actual_onnx_wall_s=sum(run_times),mean_tile_s=float(np.mean(run_times)),
        elapsed_s=time.perf_counter()-start,cpu_s=cpu.user+cpu.system-initial_cpu.user-initial_cpu.system,
        peak_rss_bytes=max(peak[0],process.memory_info().rss),score_range=[float(score.min()),float(score.max())],
        score_kind=score_kind,raw_output_first_tile=rawstats,config=config,
        source_image_sha256=source_sha,source_ground_pixel_m=[gsdx,gsdy],working_size=[rw,rh],
        quantitative_accuracy=None,accuracy_reason='No independent ground truth; counts are candidates, not buildings confirmed on site')
    dump(output/'summary.json',summary);log('completed',**summary)
    eventfile.close()

if __name__=='__main__':main()
