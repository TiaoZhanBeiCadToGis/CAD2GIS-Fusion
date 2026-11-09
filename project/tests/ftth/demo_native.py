"""Headless real-widget walkthrough, synthetic engineering fixture on C:."""
import os,sys,json,argparse
from pathlib import Path
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
parser=argparse.ArgumentParser();parser.add_argument('--engine',default=str(Path(__file__).resolve().parents[2]));parser.add_argument('--output',required=True);a=parser.parse_args();sys.path.insert(0,a.engine)
from qgis.core import QgsApplication,QgsProject,QgsGeometry,QgsPointXY,QgsRectangle,QgsCoordinateReferenceSystem,QgsPalLayerSettings,QgsVectorLayerSimpleLabeling
from qgis.gui import QgsMapCanvas,QgsAdvancedDigitizingDockWidget
from qgis.PyQt.QtWidgets import QMainWindow
from qgis.PyQt.QtCore import Qt,QPoint
from qgis.PyQt.QtGui import QFontDatabase,QFont
from qgis.PyQt.QtTest import QTest
from types import SimpleNamespace
from cad2gis.ftth.workspace import Workspace
from qgis_plugin.cad2gis_design.ftth.dock import FtthDock

out=Path(a.output).resolve();out.mkdir(parents=True,exist_ok=False);app=QgsApplication([],True);app.initQgis()
# The offscreen Windows Qt backend has no system font database. Load the actual
# installed Chinese font for review captures; live QGIS keeps its own font.
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc');app.setFont(QFont('Microsoft YaHei',10))
project=QgsProject();project.setCrs(QgsCoordinateReferenceSystem('EPSG:32629'))
main=QMainWindow();main.setWindowTitle('FiberWeave FTTH工程绘制 · 独立合成验收工程');main.resize(1580,980);canvas=QgsMapCanvas(main);main.setCentralWidget(canvas);canvas.setDestinationCrs(project.crs());canvas.setCanvasColor(Qt.white);cad=QgsAdvancedDigitizingDockWidget(canvas,main)
iface=SimpleNamespace(mainWindow=lambda:main,mapCanvas=lambda:canvas,cadDockWidget=lambda:cad,setActiveLayer=lambda l:canvas.setCurrentLayer(l))
dock=FtthDock(iface,project=project);main.addDockWidget(Qt.RightDockWidgetArea,dock);main.resizeDocks([dock],[640],Qt.Horizontal);w=Workspace.create(out/'示例工作区',project,'EPSG:32629',name='FTTH空白新建设计示例');dock.set_workspace(w);canvas.setLayers(list(w.layers.values()));canvas.setExtent(QgsRectangle(499985,3599975,500100,3600055));main.show();app.processEvents();canvas.refresh();QTest.qWait(300)

# Actual native map click through our continuous point-capture tool.
dock.role.setCurrentIndex(dock.role.findData('SITE'));dock.start_device();position=canvas.getCoordinateTransform().transform(QgsPointXY(500000,3600000));QTest.mouseClick(canvas.viewport(),Qt.LeftButton,pos=QPoint(round(position.x()),round(position.y())));app.processEvents()
assert w.layers['SITE'].featureCount()==1,'Native map-click device placement did not create PM'
pm=str(next(w.layers['SITE'].getFeatures())['fw_uuid']);w.rename(pm,'PM-示例01');point=lambda x,y:QgsGeometry.fromPointXY(QgsPointXY(x,y));line=lambda pts:QgsGeometry.fromPolylineXY([QgsPointXY(x,y) for x,y in pts])
pm_point=w.object(pm)[1].geometry().asPoint();p0=(pm_point.x(),pm_point.y());box=w.place_device('BOITE','PBO',point(500060,3600000),attrs={'CODE':'PBO-示例01','CAPACITE':16});tech=w.place_device('PTECH','手孔',point(500060,3600000),attrs={'CODE':'PT-示例01'});building=w.place_device('IMB','建筑需求',point(500080,3600020),attrs={'CODE':'IMB-示例01','NB_LOC_TOT':12})
first=w.draw_carrier(line([p0,(500030,3600000)]),mode='UNDERGROUND');second=w.draw_carrier(line([(500030,3600000),(500060,3600000)]),end=tech,mode='UNDERGROUND');feed=w.draw_cable(pm,box,[second,first],capacity=24);w.bind('BOX_SUPPORT',box,tech);w.bind('BUILDING_SERVICE',building,box,data={'units':12,'is_entry':True});w.bind('PM',building,pm);w.bind('PM',box,pm)
indoor=w.draw_carrier(line([(500060,3600000),(500080,3600020)]),mode='INDOOR');drop=w.draw_cable(box,building,[indoor],capacity=12,mode='INDOOR')
zone=w.draw_zone('ZPM',QgsGeometry.fromRect(QgsRectangle(499990,3599980,500095,3600035)),pm);w.bind('AREA',building,zone)
w.move(box,point(500061,3600000));assert w.object(feed)[1].geometry().asPolyline()[-1].x()==500061;w.undo();assert w.object(feed)[1].geometry().asPolyline()[-1].x()==500060
for role,layer in w.layers.items():
    if role in ('SITE','BOITE','PTECH','IMB'):
        settings=QgsPalLayerSettings();settings.fieldName='CODE';fmt=settings.format();fmt.setFont(QFont('Microsoft YaHei',9));settings.setFormat(fmt);layer.setLabeling(QgsVectorLayerSimpleLabeling(settings));layer.setLabelsEnabled(True)
dock.stop_tool();dock.clear_selection();cad.hide();canvas.setLayers([w.layers[r] for r in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO')]);canvas.refresh();QTest.qWait(300);app.processEvents();main.grab().save(str(out/'01_原生绘制工作台.png'))
dock.tabs.setCurrentIndex(1);main.grab().save(str(out/'02_关系配置.png'));dock.selected=box;dock.tabs.setCurrentIndex(2);dock.render_properties();main.grab().save(str(out/'03_属性与联动.png'))
path=w.save();before=w.snapshot();dock.detach_workspace();w.close(discard=True);project.clear();assert project.read(str(path));w=Workspace.open(path.parent,project);dock.set_workspace(w);assert len(w.snapshot()['objects'])==len(before['objects']);assert len(w.snapshot()['relations'])==len(before['relations']);w.export_package(out/'完整研究包')
(out/'验收记录.json').write_text(json.dumps(dict(native_map_click=True,save_reopen=True,device_move_undo=True,objects=len(before['objects']),relations=len(before['relations']),layers={r:l.featureCount() for r,l in w.layers.items()},issues=w.checks(),qgis_project=str(path),engine=a.engine),ensure_ascii=False,indent=2),'utf8')
dock.detach_workspace();w.close(discard=True);project.clear();main.close();main.deleteLater();app.processEvents();app.exitQgis();print(str(out))
