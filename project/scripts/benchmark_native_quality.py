"""Run full upstream conversion paths and preserve unmodified native QGIS styles.

The Sky path includes the GUI's default text/block augmentation, unlike v1.
Only output files in this experiment are created. No upstream source is edited.
"""
import os,sys,json,time,hashlib,traceback,shutil
from pathlib import Path
PROJECT=Path(__file__).resolve().parents[1];ROOT=PROJECT.parent
OLD=PROJECT/'data/temp/conversion-benchmark-20261023'
OUT=ROOT/'outputs/conversion-quality-20261023'
REFS=ROOT.parent/'basic_info/reference_tools/conversion-benchmark-20261023'
VENDOR=Path.home()/'AppData/Roaming/QGIS/QGIS3/profiles/default/python/plugins/fiberweave/engine/vendor'
sys.path.append(str(VENDOR));sys.path.insert(0,str(REFS))
os.environ['QT_QPA_PLATFORM']='offscreen'
ODA='C:/Program Files/ODA/ODAFileConverter 27.1.0/ODAFileConverter.exe'
os.environ['ODA_CONVERTER']=ODA

def save(p,d):
    p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(d,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def main(method,sample):
    from qgis.core import QgsApplication,QgsProject,QgsVectorLayer,QgsCoordinateReferenceSystem,QgsRectangle,QgsReferencedRectangle
    from qgis.PyQt.QtCore import QSettings
    app=QgsApplication([],False);app.initQgis()
    # Headless QGIS is initialized already. Do not leak its offscreen platform
    # request into the external ODA Qt application (a harness-only failure).
    os.environ.pop('QT_QPA_PLATFORM',None)
    os.environ.pop('QT_PLUGIN_PATH',None)
    # Use an experiment-local setting store; never change the user's profile.
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat,QSettings.Scope.UserScope,str(OUT/'settings'))
    QgsApplication.setOrganizationName('FiberWeaveBench');QgsApplication.setApplicationName('NativeQuality')
    QSettings().setValue('zero2cadgis/oda_converter_path',ODA)
    sources=json.loads((OLD/'sources.json').read_text(encoding='utf-8'));source=Path(sources[sample]['dwg'])
    epsg=3857 if sample=='Indonesia' else 26192
    folder=OUT/'runs'/method/sample;folder.mkdir(parents=True,exist_ok=False)
    project=QgsProject.instance();project.setCrs(QgsCoordinateReferenceSystem(f'EPSG:{epsg}'))
    receipt=dict(method=method,sample=sample,input=str(source),sha256=sha(source),status='FAILED',scope='Original DWG; full native conversion path; native loading styles')
    start=time.perf_counter()
    try:
        if method in ['sky','sky-oda']:
            from cad_to_gis_convert.services import dwg_support,conversion_service,augment
            kind,dxf=dwg_support.open_dwg(str(source),prefer='oda',dxf_version='ACAD2013',on_progress=lambda s:print(s,flush=True))
            assert kind=='dxf'
            receipt['decoder_output_sha256']=sha(dxf)
            shutil.copy2(dxf,folder/'decoded.dxf')
            buckets=conversion_service.precise_convert(dxf,source_epsg=epsg,target_epsg=epsg,include_3d=False,bbox_wgs84=None,target_layers=None,block_mode='keep-merge',merge_tolerance=0,flat_dist_precise=.2)
            extras=augment.collect_annotations_and_blocks(dxf,src_epsg=epsg,tgt_epsg=epsg,include_text=True,include_blocks=True,keep_block_transform=True,target_layers=None)
            buckets.update(extras)
            written=conversion_service.write_outputs(buckets,out_path=str(folder/f'{sample}.gpkg'),driver='GPKG',overwrite=False)
            layers=[]
            for w in written:
                layer=QgsVectorLayer(f"{w['path']}|layername={w['layer']}",w['layer'],'ogr');assert layer.isValid()
                project.addMapLayer(layer);layers.append(layer)
            receipt['settings']=dict(source_epsg=epsg,target_epsg=epsg,block_mode='keep-merge',spline_tolerance=.2,extract_text=True,block_attributes=True,keep_block_transform=True)
        elif method in ['zero2','zero2-wgs84']:
            from zero2cadgis.core.gis_engine import GisConverterEngine
            from zero2cadgis.core.cad_engine import is_helper_or_noise_layer
            target=4326 if method=='zero2-wgs84' else epsg
            project.setCrs(QgsCoordinateReferenceSystem(f'EPSG:{target}'))
            engine=GisConverterEngine(str(source),str(folder/f'{sample}.gpkg'),project.crs(),source_crs=None)
            catalog,split=engine.discover_cad_layers(is_kmz=False);engine.cad_split_field=split or ''
            layers=engine.convert(is_kmz=False,html_expansion=True)
            group=project.layerTreeRoot().addGroup(f'{sample}_DWG_GPKG')
            for layer in layers:
                project.addMapLayer(layer,False);node=group.addLayer(layer)
                if is_helper_or_noise_layer(layer.name()):node.setItemVisibilityChecked(False)
            receipt['settings']=dict(target_epsg=target,source_crs='GUI auto-detection',split_layers=True,hide_helper_layers='upstream is_helper_or_noise_layer',mpyy=False)
            receipt['warnings']=engine.last_warnings
            receipt['decoder_output_sha256']=sha(engine._resolved_src)
            shutil.copy2(engine._resolved_src,folder/'decoded.dxf')
        else:raise ValueError(method)
        box=QgsRectangle();box.setMinimal()
        from qgis.core import QgsCoordinateTransform
        for l in layers:
            node=project.layerTreeRoot().findLayer(l.id())
            if not node.isVisible() or l.featureCount()==0:continue
            e=l.extent()
            if l.crs()!=project.crs():e=QgsCoordinateTransform(l.crs(),project.crs(),project).transformBoundingBox(e)
            if e.isFinite():box.combineExtentWith(e)
        box.scale(1.05)
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(box,project.crs()))
        project.setTitle(f'{sample} | {method} | native output')
        qgz=folder/f'{sample}-{method}.qgz';assert project.write(str(qgz))
        receipt.update(status='SUCCESS',project=str(qgz),layers=[dict(name=l.name(),source=l.source(),labels_enabled=l.labelsEnabled(),count=l.featureCount()) for l in layers],extent=[box.xMinimum(),box.yMinimum(),box.xMaximum(),box.yMaximum()])
    except Exception as e:receipt.update(error=str(e),traceback=traceback.format_exc());traceback.print_exc()
    receipt['seconds']=time.perf_counter()-start;receipt['input_unchanged']=sha(source)==receipt['sha256']
    save(folder/'receipt.json',receipt)
    print(json.dumps({k:receipt.get(k) for k in ['method','sample','status','error','seconds','project']},ensure_ascii=False),flush=True)
    os._exit(0 if receipt['status']=='SUCCESS' else 1)

if __name__=='__main__':main(*sys.argv[1:])
