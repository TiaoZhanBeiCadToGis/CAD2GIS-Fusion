"""Read-only, equal-extent native maps of the three entry strategies."""
import hashlib
import json
import os
from pathlib import Path
import sys

os.environ['QT_QPA_PLATFORM']='offscreen'
from qgis.core import (QgsApplication,QgsProject,QgsVectorLayer,QgsFeature,QgsGeometry,QgsField,
    QgsMapSettings,QgsMapRendererParallelJob,QgsCoordinateReferenceSystem,QgsRectangle,QgsFillSymbol,
    QgsLineSymbol,QgsMarkerSymbol,QgsSingleSymbolRenderer,QgsPalLayerSettings,QgsTextFormat,
    QgsTextBufferSettings,QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import QSize,QVariant
from qgis.PyQt.QtGui import QColor,QImage,QPainter,QFont,QFontDatabase,QPen
from shapely.geometry import shape
from shapely.ops import unary_union

root=Path(sys.argv[1]).resolve()
read=lambda p:json.loads(Path(p).read_text('utf8'))
digest=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
baseline=Path(read(root/'baseline.json')['directory'])
app=QgsApplication([],False);app.initQgis();font_id=QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
family=QFontDatabase.applicationFontFamilies(font_id)[0]
surface=read(baseline/'prepared/design-surfaces.json')
members={f'EJA02-MRJ02-BAT-{n:05}' for n in [*range(225,230),*range(248,253)]}
regions=[shape(row['geometry']) for row in surface['layers']['buildings'] if row['properties']['CODE'] in members]
extent=QgsRectangle(*unary_union(regions).bounds);extent.scale(1.28)


def memory(rows,geometry_type,crs):
    layer=QgsVectorLayer(geometry_type+'?crs='+crs,'comparison-memory','memory')
    provider=layer.dataProvider();provider.addAttributes([QgsField('label',QVariant.String)]);layer.updateFields()
    features=[]
    for row in rows:
        feature=QgsFeature(layer.fields());feature.setGeometry(QgsGeometry.fromWkt(shape(row['geometry']).wkt))
        feature['label']=row.get('label',row.get('properties',{}).get('CODE','')[-4:]);features.append(feature)
    provider.addFeatures(features);layer.updateExtents();return layer


def label(layer,size=11):
    settings=QgsPalLayerSettings();settings.fieldName='label'
    fmt=QgsTextFormat();fmt.setFont(QFont(family));fmt.setSize(size);fmt.setColor(QColor('#152b40'))
    buffer=QgsTextBufferSettings();buffer.setEnabled(True);buffer.setColor(QColor('white'));buffer.setSize(.7);fmt.setBuffer(buffer)
    settings.setFormat(fmt);layer.setLabeling(QgsVectorLayerSimpleLabeling(settings));layer.setLabelsEnabled(True)


receipts=[]
for mode in ['COST','LENGTH']:
    selected=read(root/'comparison-case-selection.json') if (root/'comparison-case-selection.json').exists() else {}
    cases=[('原方案：多入口',baseline),('各组单入口',Path(selected.get('single',{}).get(mode,str(root/'SINGLE_NEAR')))),
           ('配对汇合后各组单入口',Path(selected.get('paired',{}).get(mode,str(root/'PAIRED_SHARED'))))]
    width,height,map_height,top=1080,1500,1220,170
    image=QImage(width*3,height,QImage.Format_ARGB32_Premultiplied);image.fill(QColor('white'));painter=QPainter(image)
    for index,(title,job) in enumerate(cases):
        file=job/('候选_'+mode+'.qgz');before=digest(file);project=QgsProject();assert project.read(str(file))
        raster=next(layer for layer in project.mapLayers().values() if layer.name().startswith('Google · 本轮'))
        package=read(job/'solve/delivery'/mode/'design-records.json');account=read(job/'solve/delivery'/mode/'accounting.json')
        pipes=memory([r for r in package['layers']['INFRASTRUCTURE'] if r['properties']['TYPE']=='SOUTERRAIN'],'LineString',package['crs'])
        pipes.setRenderer(QgsSingleSymbolRenderer(QgsLineSymbol.createSimple({'line_color':'#04e9ee','line_width':'.9','joinstyle':'round'})))
        buildings=memory(surface['layers']['buildings'],'Polygon',surface['crs'])
        buildings.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple({'color':'0,0,0,0','outline_color':'#ffb527','outline_width':'.3'})));label(buildings,10)
        pbos=memory([r for r in package['layers']['BOITE'] if r['properties']['TYPE']=='PBO'],'Point',package['crs'])
        pbos.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple({'name':'circle','color':'#11c9c4','outline_color':'#116a7e','size':'2'})))
        layers=[pbos,pipes,buildings,raster];gate_layer=None
        proof=read(job/'solve/delivery'/mode/'solver-proof.json')
        contract=proof.get('courtyard_entry_contract')
        if contract:
            rows=[dict(geometry=dict(type='Point',coordinates=g['gate_point']),label='入口1') for g in contract['groups'] if g['id']!='PAIRED_COMMON_APPROACH']
            gate_layer=memory(rows,'Point','EPSG:32629');gate_layer.setRenderer(QgsSingleSymbolRenderer(QgsMarkerSymbol.createSimple({'name':'diamond','color':'#ff39b5','outline_color':'white','size':'4.2'})));label(gate_layer,12);layers.insert(0,gate_layer)
        settings=QgsMapSettings();settings.setLayers(layers);settings.setDestinationCrs(QgsCoordinateReferenceSystem('EPSG:32629'))
        settings.setTransformContext(project.transformContext());settings.setExtent(extent);settings.setOutputSize(QSize(width,map_height));settings.setOutputDpi(120);settings.setFlag(QgsMapSettings.Antialiasing,True)
        render=QgsMapRendererParallelJob(settings);render.start();render.waitForFinished();assert not render.errors(),str(render.errors())
        x=index*width;painter.drawImage(x,top,render.renderedImage());painter.setPen(QColor('#14334d'));painter.setFont(QFont(family,21,QFont.Bold));painter.drawText(x+24,45,title)
        painter.setFont(QFont(family,14));painter.drawText(x+24,86,('成本目标' if mode=='COST' else '纯长度目标')+f"：{account['total_mad']/10000:.4f} 万MAD HT")
        painter.setFont(QFont(family,12));painter.drawText(x+24,121,f"光缆 {account['cable_field_m']:.2f} m　设施字段 {account['infra_field_m']:.2f} m")
        painter.drawText(x+24,152,f"联合字段 {account['joint_field_m']:.2f} m　PTECH {len(package['layers']['PTECH'])} 个")
        painter.setFont(QFont(family,11));painter.drawText(x+24,1430,'青色：地下管道及入楼支线　黄色：建筑研究边界')
        painter.drawText(x+24,1463,'同一地面、影像、固定点位与完整需求；楼内管线未在此局部图显示')
        receipts.append(dict(mode=mode,case=title,qgz=str(file),sha256=before,unchanged=digest(file)==before,raster_sha256=digest(raster.source())))
        project.clear()
    painter.end();target=root/(mode+'_两组单入口_局部对比.png');assert image.save(str(target));print(str(target),flush=True)
(root/'comparison-render-proof.json').write_text(json.dumps(dict(status='PASS',equal_extent_utm=extent.toString(),entries=receipts),ensure_ascii=False,indent=2),'utf8')
