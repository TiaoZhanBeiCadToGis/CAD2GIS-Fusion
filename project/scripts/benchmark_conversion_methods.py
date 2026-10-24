"""Reproducible, isolated conversion benchmark; never modifies source/formal outputs.

Run prepare with the FiberWeave venv. Run gdal/zero2 with QGIS Python;
run studio/sky/runker with the venv. Each method calls upstream code unchanged.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import time
import traceback

PROJECT = Path(__file__).resolve().parents[1]
WORKSPACE = PROJECT.parents[1]
BENCH = PROJECT / 'data/temp/conversion-benchmark-20261023'
REFS = WORKSPACE / 'basic_info/reference_tools/conversion-benchmark-20261023'
OLD_REFS = WORKSPACE / 'basic_info/reference_tools/github-comparison-20261023'
SAMPLES = {
    'Indonesia': ('APD - DUSUN MENARA DAN PUSAT HUTABOHU GORONTALO.dwg', 3857),
    'Morocco': ('AGA-Al Baraka TR2-含坐标系.dwg', 26192),
}

def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding='utf-8')

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def prepare():
    sys.path.insert(0, str(PROJECT))
    from cad2gis.dwg_converter import dwg_to_dxf
    import ezdxf
    from collections import Counter
    sources = {}
    for sample, (name, epsg) in SAMPLES.items():
        source = PROJECT / 'data/cad_input' / name
        target = BENCH / 'sources' / (sample + '.dxf')
        target.parent.mkdir(parents=True, exist_ok=True)
        t = time.perf_counter()
        if target.exists():
            raise FileExistsError(f'Refuse to replace frozen input {target}')
        intermediate = Path(dwg_to_dxf(str(source), prefer='oda', dxf_version='ACAD2013'))
        shutil.copy2(intermediate, target)
        decoder_seconds = time.perf_counter() - t
        doc = ezdxf.readfile(target)
        model = doc.modelspace()
        inventory = [dict(handle=e.dxf.get('handle'), type=e.dxftype(), layer=e.dxf.get('layer'),
                          block=e.dxf.get('name') if e.dxftype()=='INSERT' else None,
                          text=(e.plain_text() if hasattr(e,'plain_text') else e.dxf.get('text',''))
                          if e.dxftype() in ('TEXT','MTEXT','ATTRIB') else None)
                     for e in model]
        dump(BENCH/'sources'/f'{sample}-inventory.json', inventory)
        sources[sample] = dict(dwg=str(source),dwg_sha256=sha(source),dxf=str(target),dxf_sha256=sha(target),
                               epsg=epsg,decoder='ODA 27.1.0 -> ACAD2013 DXF',decoder_seconds=decoder_seconds,
                               model_entities=len(model),entity_types=dict(Counter(e.dxftype() for e in model)))
        print(sample, sources[sample]['model_entities'], flush=True)
    dump(BENCH/'sources.json', sources)

def execute(method, sample):
    source_data=json.loads((BENCH/'sources.json').read_text(encoding='utf-8'))[sample]
    source=Path(source_data['dxf']); epsg=source_data['epsg']
    output=BENCH/method/sample
    output.mkdir(parents=True,exist_ok=False)
    receipt=dict(method=method,sample=sample,input=str(source),input_sha256=sha(source),
                 source_epsg=epsg,target_epsg=epsg,scope='DXF-to-GIS conversion; common ODA decode excluded',
                 configuration={},status='FAILED')
    start=time.perf_counter()
    try:
        if method=='studio':
            # Upstream MoveFileExW maps cross-volume error 17 to FileExistsError.
            # A same-volume TMP directory avoids that Windows publishing issue
            # without changing upstream extraction, geometry, QA or write code.
            import tempfile
            stage_root=BENCH/'studio-staging'
            stage_root.mkdir(exist_ok=True)
            tempfile.tempdir=str(stage_root)
            spec=importlib.util.spec_from_file_location('cad_studio', REFS/'cad-to-gis-studio/script.py')
            mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)
            args=['convert',str(source),'-o',str(output),'--name',sample,'--format','gpkg',
                  '--source-crs',f'EPSG:{epsg}','--target-crs',f'EPSG:{epsg}','--2d',
                  '--block-mode','both','--curve-tolerance','0.01']
            receipt['configuration']={'argv':args,'version':mod.APP_VERSION,'tempdir':str(stage_root)}
            code=mod.main(args)
            if code: raise RuntimeError(f'upstream exit code {code}')
        elif method=='sky':
            # Use the actual service module without importing the QGIS GUI package.
            spec=importlib.util.spec_from_file_location('sky_conversion',REFS/'cad_to_gis_convert/services/conversion_service.py')
            mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)
            config=dict(source_epsg=epsg,target_epsg=epsg,include_3d=False,bbox_wgs84=None,
                        target_layers=None,block_mode='keep-merge',merge_tolerance=0)
            receipt['configuration']=config
            buckets=mod.precise_convert([str(source)],**config,on_progress=lambda s:print(s,flush=True))
            receipt['outputs']=mod.write_outputs(buckets,out_path=str(output/f'{sample}.gpkg'),
                                                 driver='GPKG',overwrite=False)
        elif method=='runker':
            sys.path.insert(0,str(OLD_REFS/'runker54-cad2gis/engine'))
            from cad2gis.document import Session
            session=Session()
            summary=session.open(str(source))
            config=dict(rules=[dict(name='ANNOTATION',filter={'geom_types':['text']},target_geom='point'),
                               dict(name='RAW_CAD',filter={'geom_types':['point','line','polygon']},target_geom='auto')],
                        format='gpkg',out_dir=str(output),base_name=sample,layer_strategy='single',
                        source_crs=f'EPSG:{epsg}',target_crs=f'EPSG:{epsg}')
            receipt['configuration']=config;receipt['summary']=summary
            receipt['outputs']=session.export(summary['doc_id'],config)
            for ident in list(session.docs):session.close_doc(ident)
        elif method in ('gdal','zero2'):
            os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
            from qgis.core import QgsApplication,QgsCoordinateReferenceSystem
            app=QgsApplication([],False);app.initQgis()
            if method=='gdal':
                from osgeo import gdal
                gdal.UseExceptions()
                gdal.SetConfigOption('DXF_INLINE_BLOCKS','TRUE')
                gdal.SetConfigOption('DXF_MERGE_BLOCK_GEOMETRIES','FALSE')
                receipt['configuration']={'DXF_INLINE_BLOCKS':True,'DXF_MERGE_BLOCK_GEOMETRIES':False,
                                           'dim':'XY','modelspace_only':True,'gdal':gdal.VersionInfo('--version')}
                ds=gdal.VectorTranslate(str(output/f'{sample}.gpkg'),str(source),format='GPKG',
                    srcSRS=f'EPSG:{epsg}',dstSRS=f'EPSG:{epsg}',dim='XY',
                    where='PaperSpace IS NULL OR PaperSpace = 0')
                if ds is None:raise RuntimeError('GDAL did not return a dataset')
                ds=None
            else:
                sys.path.insert(0,str(REFS))
                from zero2cadgis.core.gis_engine import GisConverterEngine
                crs=QgsCoordinateReferenceSystem(f'EPSG:{epsg}')
                engine=GisConverterEngine(str(source),str(output/f'{sample}.gpkg'),crs,source_crs=crs)
                infos,field=engine.discover_cad_layers(is_kmz=False)
                engine.cad_split_field=field or ''
                receipt['configuration']={'split_cad_layers':True,'discovered_layers':infos,'split_field':field}
                layers=engine.convert(is_kmz=False,progress_cb=lambda s:print(s,flush=True))
                receipt['outputs']=[dict(name=l.name(),count=l.featureCount(),source=l.source()) for l in layers]
                receipt['warnings']=engine.last_warnings
        else:raise ValueError(method)
        receipt['status']='SUCCESS'
    except Exception as exc:
        receipt['error']=f'{type(exc).__name__}: {exc}'
        receipt['traceback']=traceback.format_exc()
        traceback.print_exc()
    finally:
        receipt['seconds']=time.perf_counter()-start
        receipt['input_unchanged']=sha(source)==receipt['input_sha256']
        receipt['files']=[{'path':str(p),'sha256':sha(p),'bytes':p.stat().st_size} for p in output.rglob('*') if p.is_file()]
        dump(output/'receipt.json',receipt)
        print(json.dumps({k:receipt.get(k) for k in ('method','sample','status','seconds','error')},ensure_ascii=False),flush=True)
    return 0 if receipt['status']=='SUCCESS' else 1

if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8',errors='replace')
    parser=argparse.ArgumentParser()
    parser.add_argument('method',choices=['prepare','studio','sky','runker','gdal','zero2'])
    parser.add_argument('sample',nargs='?',choices=list(SAMPLES))
    args=parser.parse_args()
    if args.method=='prepare':prepare()
    else:raise SystemExit(execute(args.method,args.sample))
