import os,sys,json,hashlib
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
sys.stdout.reconfigure(encoding='utf8')
from qgis.core import QgsApplication,QgsProject,QgsMapSettings,QgsMapRendererParallelJob,QgsCoordinateReferenceSystem,QgsCoordinateTransform,QgsRectangle,QgsLineSymbol,QgsMarkerSymbol,QgsSingleSymbolRenderer,QgsPalLayerSettings,QgsVectorLayerSimpleLabeling,QgsTextFormat,QgsTextBufferSettings
from qgis.PyQt.QtCore import QSize,Qt,QRectF
from qgis.PyQt.QtGui import QColor,QImage,QPainter,QFont,QPen,QFontDatabase
P=Path(sys.argv[1]).resolve()
def read(path):return json.loads(path.read_text('utf8'))
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
app=QgsApplication([],False);app.initQgis()
font_id=QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');families=QFontDatabase.applicationFontFamilies(font_id);assert families
FAMILY=families[0]
entries=[]
for mode in ['COST','LENGTH']:
    qgz=P/('候选_'+mode+'.qgz');before=sha(qgz);project=QgsProject();assert project.read(str(qgz))
    all_layers=list(project.mapLayers().values());business={layer.name():layer for layer in all_layers if layer.name() in {'SITE','BOITE','IMB','PTECH','CABLE','INFRASTRUCTURE'}}
    google=next(layer for layer in all_layers if layer.name()=='Google · 本轮分析输入' and layer.providerType()=='gdal')
    raster_path=Path(google.source().split('|')[0]);raster_hash=sha(raster_path)
    assert raster_hash=='0597bf2a3cd73dbdfecf50c9f5b34577a5241c084fb0a6589795b4ae33a418d4'
    for layer in business.values():layer.setLabelsEnabled(False)
    for name,color,width in [('INFRASTRUCTURE','#00d8ff','1.05'),('CABLE','#ff791f','.48')]:
        business[name].setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({'line_color':color,'line_width':width,'line_style':'solid','joinstyle':'round','capstyle':'round'})))
    for name,shape_,color,size in [('PTECH','circle','#ffffff','1.15'),('IMB','diamond','#80f1ba','1.8'),('BOITE','square','#ffe749','1.5'),('SITE','triangle','#ff3ba7','4.0')]:
        business[name].setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple({'name':shape_,'color':color,'outline_color':'#152a3a','outline_width':'.2','size':size})))
    fmt=QgsTextFormat();fmt.setFont(QFont(FAMILY));fmt.setSize(11);fmt.setColor(QColor('#071b2e'));buffer=QgsTextBufferSettings();buffer.setEnabled(True);buffer.setColor(QColor('white'));buffer.setSize(1);fmt.setBuffer(buffer)
    pal=QgsPalLayerSettings();pal.fieldName='CODE';pal.setFormat(fmt);business['SITE'].setLabeling(QgsVectorLayerSimpleLabeling(pal));business['SITE'].setLabelsEnabled(True)
    destination=QgsCoordinateReferenceSystem('EPSG:32629');extent=None
    for layer in business.values():
        bounds=QgsCoordinateTransform(layer.crs(),destination,project).transformBoundingBox(layer.extent())
        if extent is None:extent=QgsRectangle(bounds)
        else:extent.combineExtentWith(bounds)
    extent.scale(1.09)
    W,H,MAP_H,TOP=2500,1800,1510,165
    layers=[business[name] for name in ['SITE','BOITE','IMB','PTECH','CABLE','INFRASTRUCTURE']]+[google]
    settings=QgsMapSettings();settings.setDestinationCrs(destination);settings.setTransformContext(project.transformContext());settings.setLayers(layers);settings.setExtent(extent);settings.setOutputSize(QSize(W,MAP_H));settings.setOutputDpi(110);settings.setBackgroundColor(QColor('white'));settings.setFlag(QgsMapSettings.Antialiasing,True)
    render=QgsMapRendererParallelJob(settings);render.start();render.waitForFinished();map_image=render.renderedImage();assert not map_image.isNull()
    image=QImage(W,H,QImage.Format_ARGB32_Premultiplied);image.fill(QColor('white'));painter=QPainter(image);painter.setRenderHint(QPainter.Antialiasing);painter.drawImage(0,TOP,map_image)
    account=read(P/'solve/delivery'/mode/'accounting.json');package=read(P/'solve/delivery'/mode/'design-records.json');ptech=len(package['layers']['PTECH'])
    painter.setPen(QColor('#15334b'));painter.setFont(QFont(FAMILY,24,QFont.Bold));painter.drawText(45,58,'EJA02 · '+('成本目标候选' if mode=='COST' else '长度目标候选')+' · 新版三类地面求解')
    painter.setFont(QFont(FAMILY,14));painter.drawText(45,105,f"费用 {account['total_mad']/10000:.4f} 万 MAD HT   |   光缆 {account['cable_field_m']:.2f}m   |   设施字段 {account['infra_field_m']:.2f}m   |   PTECH {ptech}")
    painter.setFont(QFont(FAMILY,11));painter.drawText(45,141,'47栋 / 804户 / 93 PBO；公地允许合法直连，建筑避让、道路穿越规则保留。')
    y=1710;x=45
    for text,color in [('光缆','#ff791f'),('承载管道','#00d8ff'),('箱盒','#ffe749'),('IMB','#80f1ba'),('PTECH','#ffffff'),('PM','#ff3ba7')]:
        painter.setPen(QPen(QColor('#15334b'),1));painter.setBrush(QColor(color));painter.drawRect(x,y-15,27,18);painter.setPen(QColor('#15334b'));painter.setFont(QFont(FAMILY,12));painter.drawText(x+38,y,text);x+=260
    painter.setFont(QFont(FAMILY,10));painter.drawText(45,1760,'底图：同一冻结 Google GeoTIFF（0597bf2a3cd7…）；在线图层及辅助公地多边形未参与渲染。青色为承载管道，橙色为管内光缆；共用段土建只计一次。');painter.end()
    output=P/(mode+'_新版三类地面_线路图.png');assert image.save(str(output));assert sha(qgz)==before
    entries.append(dict(mode=mode,output=str(output),native_qgz=str(qgz),qgz_sha256_before=before,qgz_sha256_after=sha(qgz),native_qgz_unchanged=True,raster_source=str(raster_path),raster_sha256=raster_hash,raster_copied=False,online_layers_rendered=0,auxiliary_polygons_rendered=False,business_layers_rendered=list(business),size=[W,H],destination_crs=destination.authid()))
    project.clear()
(P/'native-overview-render-proof.json').write_text(json.dumps(dict(status='RENDERED_FROM_CURRENT_NATIVE_QGZ_IN_MEMORY',entries=entries),ensure_ascii=False,indent=2),'utf8')
print(json.dumps(dict(status='PASS',outputs=[entry['output'] for entry in entries],qgz_unchanged=True,same_frozen_google=True),ensure_ascii=False))
# QgsApplication cleanup is left to process teardown after every map is finished.
