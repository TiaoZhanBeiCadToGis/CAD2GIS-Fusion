"""Export a checked cold-start job through the bundled native QGIS runtime."""
from pathlib import Path
import sys,os,json,shutil,gc
WORK=Path(os.environ['FIBERWEAVE_SOLVER_ENGINE']);OUT=Path(os.environ['FIBERWEAVE_SOLVER_OUTPUT']);sys.path.insert(0,str(WORK));sys.stdout.reconfigure(encoding='utf8')
import scripts.qgis_shared_homepass_preview
from scripts.qgis_eight_layer_design import _build
from qgis.core import QgsApplication,QgsProject,QgsVectorLayer,QgsFeature,QgsField,QgsGeometry,QgsPointXY,QgsVectorFileWriter,QgsLineSymbol,QgsFillSymbol,Qgis,QgsMapSettings,QgsMapRendererParallelJob
from qgis.PyQt.QtCore import QVariant,QSize
from qgis.PyQt.QtGui import QColor
from shapely.geometry import shape
def read(p):return json.loads(Path(p).read_text('utf8'))
def dump(p,v):Path(p).write_text(json.dumps(v,ensure_ascii=False,indent=2),'utf8')
app=QgsApplication([],False);app.initQgis()
try:
    for mode,label in [('COST','成本候选'),('LENGTH','纯长度候选')]:
        base=OUT/'delivery'/mode;folder=base/'QGIS';audit=read(base/'constraint-audit.json');summary=read(base/'delivery-summary.json')
        assert audit['eligible_for_selection']
        _build(base/'design-records.json',folder,None)
        project=QgsProject();assert project.read(str(folder/'PLAN_标准八层设计草案.qgz'));project.setFilePathStorage(Qgis.FilePathType.Relative)
        project.setTitle('FiberWeave 从场勘重新设计 · '+label)
        group=project.layerTreeRoot().insertGroup(1,'场勘与入口核验')
        context=folder/'context';context.mkdir(exist_ok=True)
        source=read(OUT/'inputs/design-surfaces.json')
        for key,name,color in [('buildings','场勘建筑面','#ca923d'),('roads','场勘道路面','#8d9da6')]:
            mem=QgsVectorLayer('Polygon?crs='+source['crs'],name,'memory');dp=mem.dataProvider();dp.addAttributes([QgsField('CODE',QVariant.String)]);mem.updateFields();features=[]
            for i,r in enumerate(source['layers'][key]):
                f=QgsFeature(mem.fields());f.setGeometry(QgsGeometry.fromWkt(shape(r['geometry']).wkt));f.setAttributes([str(r.get('properties',{}).get('CODE',i+1))]);features.append(f)
            dp.addFeatures(features);mem.updateExtents();options=QgsVectorFileWriter.SaveVectorOptions();options.driverName='GPKG';options.layerName=key
            path=context/(key+'.gpkg');assert QgsVectorFileWriter.writeAsVectorFormatV3(mem,str(path),project.transformContext(),options)[0]==QgsVectorFileWriter.NoError
            layer=QgsVectorLayer(str(path)+'|layername='+key,name,'ogr');assert layer.isValid();layer.renderer().setSymbol(QgsFillSymbol.createSimple({'color':'0,0,0,0','outline_color':color,'outline_width':'.2'}));project.addMapLayer(layer,False);group.addLayer(layer)
        entries=QgsVectorLayer('LineString?crs=EPSG:32629','实际使用的共边入口','memory');dp=entries.dataProvider();dp.addAttributes([QgsField('ENTRY_ID',QVariant.String)]);entries.updateFields();used={r['id'] for r in audit['details']['geometry']['entrance']['used']};features=[]
        for r in read(OUT/'all-portals.json'):
            if r['id'] not in used:continue
            f=QgsFeature(entries.fields());f.setGeometry(QgsGeometry.fromPolylineXY([QgsPointXY(*xy) for xy in r['coordinates']]));f.setAttributes([r['id']]);features.append(f)
        dp.addFeatures(features);entries.updateExtents();options=QgsVectorFileWriter.SaveVectorOptions();options.driverName='GPKG';options.layerName='entries';path=context/'entries.gpkg';assert QgsVectorFileWriter.writeAsVectorFormatV3(entries,str(path),project.transformContext(),options)[0]==QgsVectorFileWriter.NoError
        layer=QgsVectorLayer(str(path)+'|layername=entries','实际共边入口：每组最多2处','ogr');layer.renderer().setSymbol(QgsLineSymbol.createSimple({'line_color':'#ff3366','line_width':'.85'}));project.addMapLayer(layer,False);group.addLayer(layer)
        target=folder/('Plan_从零求解_'+label+'.qgz');project.setFileName(str(target));project.writeEntry('fiberweave','cold_start_result_manifest',str(OUT/'新方案交付与指标.json'));project.writeEntry('fiberweave','candidate_mode',mode);assert project.write()
        check=QgsProject();assert check.read(str(target));assert all(l.isValid() for l in check.mapLayers().values())
        settings=QgsMapSettings();settings.setLayers([n.layer() for n in project.layerTreeRoot().findLayers() if n.itemVisibilityChecked()]);settings.setDestinationCrs(project.crs());settings.setExtent(project.viewSettings().defaultViewExtent());settings.setOutputSize(QSize(1920,1080));settings.setBackgroundColor(QColor('white'))
        job=QgsMapRendererParallelJob(settings);job.start();job.waitForFinished();assert job.renderedImage().save(str(folder/'Plan_从零求解预览.png'))
        moved=OUT/'relocated-check'/mode;shutil.copytree(folder,moved);reopened=QgsProject();assert reopened.read(str(moved/target.name));assert all(l.isValid() for l in reopened.mapLayers().values())
        dump(folder/'原生交付核验.json',{'status':'PASS','project':str(target),'moved_reopen':True,'business_layers':8,'business_fields':141,'gate_counts':audit['details']['geometry']['entrance']['counts'],'total_mad':summary['total_mad'],'official_acceptance':False})
        print(json.dumps({'mode':mode,'status':'NATIVE_PASS','project':str(target)},ensure_ascii=False),flush=True)
        reopened.clear();check.clear();project.clear();del reopened,check,project,job,settings;gc.collect()
    from cad2gis.design.cold_start_job import seal_result
    seal_result(OUT,os.environ['FIBERWEAVE_SOLVER_CONTRACT'])
finally:
    gc.collect();app.exitQgis()
