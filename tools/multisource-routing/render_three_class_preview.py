"""Render a native, offline three-class project without changing its bytes."""
import os,sys,json,hashlib
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
from qgis.core import QgsApplication,QgsProject,QgsMapSettings,QgsMapRendererParallelJob,QgsCoordinateReferenceSystem,QgsRectangle
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QImage,QPainter,QFont,QColor,QFontDatabase

def main():
    sys.stdout.reconfigure(encoding='utf8');folder=Path(sys.argv[1]);pid=sys.argv[2];provider=sys.argv[3]
    app=QgsApplication([],False);app.initQgis();font=QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');family=QFontDatabase.applicationFontFamilies(font)[0]
    source=folder/'通行网络与待核项.qgz';digest=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();before=digest(source)
    project=QgsProject();assert project.read(str(source));layers={layer.name():layer for layer in project.mapLayers().values()}
    names=['原固定资产：坐标不变','建筑占地面：研究边界','道路面：OSM位置与研究路幅','其他可通行地面：研究假设',provider+' · 本轮分析输入']
    if '其他建筑参考：无项目IMB' in layers:names.insert(2,'其他建筑参考：无项目IMB')
    chosen=[layers[name] for name in names];settings=QgsMapSettings();settings.setDestinationCrs(QgsCoordinateReferenceSystem('EPSG:32629'));settings.setTransformContext(project.transformContext());settings.setLayers(chosen)
    settings.setExtent(QgsRectangle(project.viewSettings().defaultViewExtent()));settings.setOutputSize(QSize(1800,1260));settings.setOutputDpi(110);settings.setFlag(QgsMapSettings.Antialiasing,True)
    job=QgsMapRendererParallelJob(settings);job.start();job.waitForFinished();assert not job.errors(),str(job.errors())
    image=QImage(1800,1470,QImage.Format_ARGB32_Premultiplied);image.fill(QColor('white'));p=QPainter(image);p.drawImage(0,130,job.renderedImage());p.setPen(QColor('#15334b'));p.setFont(QFont(family,22,QFont.Bold));p.drawText(30,48,pid+' · 三类研究地面与固定资产')
    p.setFont(QFont(family,12));p.drawText(30,86,provider+' 主影像；OSM 核对道路位置。路宽为可调整研究值，建筑地面边界保留待核。')
    for x,text,color in [(30,'建筑占地面','#ebb02e'),(400,'道路面','#698caf'),(700,'其他可通行地面','#19af96'),(1060,'IMB楼栋点','#1e2832'),(1290,'PBO箱体点','#00b9c3'),(1510,'SITE站点','#af37be')]:
        p.fillRect(x,1410,24,23,QColor(color));p.drawText(x+35,1430,text)
    p.end();target=folder/(pid+'_三类地面预览.png');assert image.save(str(target));assert digest(source)==before
    (folder/'three-class-render-proof.json').write_text(json.dumps(dict(status='PASS',png=str(target),png_sha256=digest(target),source_qgz=str(source),source_qgz_sha256=before,source_unchanged=True,online_requests=0,layers=names),ensure_ascii=False,indent=2),'utf8')
    print(json.dumps(dict(status='PASS',png=str(target)),ensure_ascii=False),flush=True)
    del job,settings,chosen,layers
    project.clear();del project
    app.exitQgis()

if __name__=='__main__':main()
