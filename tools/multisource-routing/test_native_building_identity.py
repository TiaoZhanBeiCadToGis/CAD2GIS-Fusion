"""Native exported features retain one IMB identity and visible party walls."""
import os,sys,json,importlib.util
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
from qgis.core import QgsApplication,QgsProject,QgsGeometry,QgsPointXY
from osgeo import gdal,osr
from shapely.geometry import box,Point,mapping,shape
from pyproj import Transformer

def main():
    out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
    source=Path(sys.argv[2]) if len(sys.argv)>2 else Path(__file__).with_name('export_multisource.py')
    app=QgsApplication([],False);app.initQgis()
    spec=importlib.util.spec_from_file_location('identity_export',source);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    origin=(543800,3676100);xy=lambda x,y:(origin[0]+x,origin[1]+y)
    face=lambda code,g:dict(type='Feature',geometry=mapping(g),properties=dict(CODE=code))
    buildings=[face('IMB-A',box(*xy(0,0),*xy(10,10))),face('IMB-B',box(*xy(10,0),*xy(20,10)))]
    prepared=out/'prepared';prepared.mkdir(exist_ok=True)
    m.dump(prepared/'design-surfaces.json',dict(crs='EPSG:32629',three_class_review={'report':{}},layers=dict(buildings=buildings,obstacles_static=[face('OTHER',box(*xy(30,0),*xy(40,10)))],roads=[face('ROAD',box(*xy(-5,-4),*xy(45,-2)))],design_scope=[face('SCOPE',box(*xy(-5,-5),*xy(45,15)))])))
    facts=out/'fixed-inputs';facts.mkdir(exist_ok=True)
    record=lambda code,x,y,**props:dict(type='Feature',geometry=mapping(Point(*xy(x,y))),properties=dict(CODE=code,**props))
    m.dump(facts/'original-records.json',dict(crs='EPSG:32629',layers=dict(IMB=[record('IMB-A',5,5),record('IMB-B',15,5)],BOITE=[record('PBO-A',6,5,TYPE='PBO'),record('PBO-B',16,5,TYPE='PBO')],SITE=[record('SITE',0,-2)])))
    vision=out/'vision'
    for provider in ('Google','Esri'):
        file=vision/provider/'imagery/source_imagery.tif';file.parent.mkdir(parents=True,exist_ok=True)
        ds=gdal.GetDriverByName('GTiff').Create(str(file),4,4,3,gdal.GDT_Byte);ds.SetGeoTransform([origin[0]-5,12.5,0,origin[1]+15,0,-5]);crs=osr.SpatialReference();crs.ImportFromEPSG(32629);ds.SetProjection(crs.ExportToWkt())
        for i in (1,2,3):ds.GetRasterBand(i).Fill(180)
        ds=None
    m.export_surfaces(dict(project_id='Plan',output_directory=str(out),prepared_directory=str(prepared),fixed_input_directory=str(facts),vision_directory=str(vision),primary_provider='Esri'))
    p=QgsProject();assert p.read(str(out/'通行网络与待核项.qgz'))
    layer=next(l for l in p.mapLayers().values() if l.name()=='建筑占地面：研究边界')
    assert layer.featureCount()==2,'BUILDING_IDENTITIES_DISSOLVED'
    rows=list(layer.getFeatures());assert {f['IMB_CODE'] for f in rows}=={'IMB-A','IMB-B'}
    assert all(f['IMB_MATCH_COUNT']==1 for f in rows)
    tf=Transformer.from_crs(32629,4326,always_xy=True)
    for f in rows:
        coord=tf.transform(*xy(5 if f['IMB_CODE']=='IMB-A' else 15,5))
        assert f.geometry().contains(QgsGeometry.fromPointXY(QgsPointXY(*coord))) and not f.geometry().isMultipart()
    assert rows[0].geometry().intersection(rows[1].geometry()).area()<1e-12
    assert shape(json.loads(rows[0].geometry().asJson())).boundary.intersection(shape(json.loads(rows[1].geometry().asJson())).boundary).length>0
    assert any(l.name().startswith('其他建筑参考') and l.featureCount()==1 for l in p.mapLayers().values())
    assets=next(l for l in p.mapLayers().values() if l.name()=='原固定资产：坐标不变')
    assert assets.renderer().type()=='categorizedSymbol'
    assert {str(c.value()) for c in assets.renderer().categories()}=={'IMB','BOITE','SITE'}
    assert assets.labelsEnabled() and 'ROLE' in assets.labeling().settings().fieldName
    (out/'building-identity-native-proof.json').write_text(json.dumps(dict(status='PASS',buildings=2,unique_imb_links=2,shared_wall_preserved=True,other_buildings_separate=True,point_roles_distinguished=True,export_module=str(source)),ensure_ascii=False,indent=2),'utf8')
    print('BUILDING_IDENTITY_NATIVE_PASS',flush=True)
    del layer,assets,rows;p.clear();del p;app.exitQgis()

if __name__=='__main__':main()
