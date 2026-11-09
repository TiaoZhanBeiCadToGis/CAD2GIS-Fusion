"""Offline view of a screened physical tree, explicitly not a final design."""
import json,os,sys
from pathlib import Path
from shapely.geometry import shape
os.environ['QT_QPA_PLATFORM']='offscreen'
from qgis.core import (QgsApplication,QgsVectorLayer,QgsFeature,QgsGeometry,QgsRasterLayer,
    QgsLineSymbol,QgsSingleSymbolRenderer,QgsMapSettings,QgsCoordinateReferenceSystem,
    QgsRectangle,QgsMapRendererParallelJob)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor,QImage,QPainter,QFont,QFontDatabase

def main():
    sys.stdout.reconfigure(encoding='utf8');folder=Path(sys.argv[1])
    app=QgsApplication([],False);app.initQgis();font=QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');family=QFontDatabase.applicationFontFamilies(font)[0]
    tree=json.loads((folder/'solve/screens/COST/MST_NEAR-physical-tree.json').read_text('utf8'))
    layer=QgsVectorLayer('LineString?crs=EPSG:32629','本轮新管道树（筛选中）','memory');provider=layer.dataProvider();features=[]
    for row in tree['edges']:
        feature=QgsFeature();feature.setGeometry(QgsGeometry.fromWkt(shape(row['geometry']).wkt));features.append(feature)
    provider.addFeatures(features);layer.updateExtents()
    layer.setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({'line_color':'#00dcff','line_width':'.7'})))
    raster=QgsRasterLayer(str(folder/'vision/Google/imagery/source_imagery.tif'),'Google冻结影像');assert raster.isValid()
    extent=QgsRectangle(layer.extent());extent.scale(1.10)
    settings=QgsMapSettings();settings.setDestinationCrs(QgsCoordinateReferenceSystem('EPSG:32629'));settings.setLayers([layer,raster]);settings.setExtent(extent);settings.setOutputSize(QSize(2000,1500));settings.setOutputDpi(110);settings.setFlag(QgsMapSettings.Antialiasing,True)
    render=QgsMapRendererParallelJob(settings);render.start();render.waitForFinished();assert not render.errors(),str(render.errors())
    image=QImage(2000,1660,QImage.Format_ARGB32_Premultiplied);image.fill(QColor('white'));p=QPainter(image);p.drawImage(0,110,render.renderedImage());p.setPen(QColor('#15334b'));p.setFont(QFont(family,22,QFont.Bold));p.drawText(30,45,'EJA02 · 最新三类地面生成的公共管道候选')
    p.setFont(QFont(family,12));p.drawText(30,83,'中间预览，尚未完成容量、全造价回放与最终方案选优。');p.drawText(30,1640,'建筑避让；道路按穿路规则；其余地面允许合法直连。青色为本轮新生成的物理通道。');p.end()
    output=folder/'EJA02_本轮新管道树_中间预览.png';assert image.save(str(output));print(str(output),flush=True)
    del render,settings,layer,raster,provider,features
    app.exitQgis()

if __name__=='__main__':main()
