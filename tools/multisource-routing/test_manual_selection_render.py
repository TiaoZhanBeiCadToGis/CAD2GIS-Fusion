"""Native pixel proof that selection preserves the underlying imagery."""
import os,sys,json,importlib.util
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
from qgis.core import QgsApplication,QgsVectorLayer,QgsFeature,QgsGeometry,QgsRasterLayer,QgsMapSettings,QgsMapRendererParallelJob,QgsRectangle,QgsProject,QgsCoordinateReferenceSystem
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor
from osgeo import gdal,osr
import numpy as np

def main():
    out=Path(sys.argv[1]);out.mkdir(parents=True,exist_ok=True)
    app=QgsApplication([],False);app.initQgis()
    spec=importlib.util.spec_from_file_location('selection_style',Path(__file__).with_name('manual_selection_style.py'));module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    data=gdal.GetDriverByName('GTiff').Create(str(out/'test-imagery.tif'),40,40,3,gdal.GDT_Byte)
    data.SetGeoTransform([0,.5,0,20,0,-.5]);srs=osr.SpatialReference();srs.ImportFromEPSG(32629);data.SetProjection(srs.ExportToWkt())
    yy,xx=np.indices((40,40));mask=(xx//5+yy//5)%2
    for n,values in enumerate([(60,185),(110,75),(150,100)],1):data.GetRasterBand(n).WriteArray(np.where(mask,values[0],values[1]).astype('uint8'))
    data=None;raster=QgsRasterLayer(str(out/'test-imagery.tif'),'imagery');assert raster.isValid()
    layer=QgsVectorLayer('Polygon?crs=EPSG:32629','manual','memory');feature=QgsFeature();feature.setGeometry(QgsGeometry.fromWkt('POLYGON ((4 4,16 4,16 16,4 16,4 4))'));layer.dataProvider().addFeatures([feature]);layer.updateExtents();fid=next(layer.getFeatures()).id();layer.selectByIds([fid]);layer.startEditing()
    original_geometry=next(layer.getFeatures()).geometry().asWkb();ids=layer.selectedFeatureIds();undo_index=layer.undoStack().index();project=QgsProject.instance();project_color=project.selectionColor()
    settings=QgsMapSettings();settings.setDestinationCrs(QgsCoordinateReferenceSystem(32629));settings.setExtent(QgsRectangle(0,0,20,20));settings.setOutputSize(QSize(400,400));settings.setFlag(QgsMapSettings.DrawSelection,True)
    def render(layers,name):
        settings.setLayers(layers);job=QgsMapRendererParallelJob(settings);job.start();job.waitForFinished();assert not job.errors();image=job.renderedImage();image.save(str(out/name));return image
    reference=render([raster],'imagery-only.png');before=render([layer,raster],'selected-before.png')
    assert before.pixelColor(200,200)!=reference.pixelColor(200,200),'Reproduction failed: opaque selected fill was not visible'
    module.apply_manual_edit_style(layer,'#e6aa34');after=render([layer,raster],'selected-after.png')
    checked=0
    for y in range(110,290,10):
        for x in range(110,290,10):assert after.pixelColor(x,y)==reference.pixelColor(x,y);checked+=1
    assert layer.selectedFeatureIds()==ids and next(layer.getFeatures()).geometry().asWkb()==original_geometry
    assert layer.isEditable() and layer.undoStack().index()==undo_index and project.selectionColor()==project_color
    assert sum(after.pixelColor(x,80).green()>200 and after.pixelColor(x,80).blue()>200 for x in range(90,310))>100
    report=dict(status='PASS',unchanged_interior_pixels=checked,selection_preserved=True,geometry_and_undo_preserved=True,project_selection_color_unchanged=True)
    (out/'pixel-proof.json').write_text(json.dumps(report,indent=2),'utf8');print(json.dumps(report),flush=True)
    del settings,layer,raster,project
    app.exitQgis()

if __name__=='__main__':main()
