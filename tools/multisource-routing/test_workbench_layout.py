"""Native layout regression on real widgets, with optional in-memory UI overlay."""
from pathlib import Path
import argparse
import gc
import importlib
import importlib.util
import json
import os
import sys
import time

ROOT=Path(__file__).resolve().parents[2]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--package',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--source-ui',action='store_true');args=parser.parse_args()
    package=args.package.resolve();out=args.output.resolve();out.mkdir(parents=True,exist_ok=True)
    os.environ['QT_QPA_PLATFORM']='offscreen';os.environ['QGIS_CUSTOM_CONFIG_PATH']=str(out/'isolated-profile');sys.stdout.reconfigure(encoding='utf8');sys.path.insert(0,str(package.parent))
    bootstrap=importlib.import_module(package.name+'.bootstrap');bootstrap.prepare_engine_imports(str(package/'engine'));importlib.import_module('scripts.build_qgis_project')
    if args.source_ui:
        prefix='qgis_plugin.cad2gis_design.workbench';importlib.import_module(prefix)
        for filename,module in [('workbench_layout.py','adaptive_layout'),('workbench_topology.py','topology_panel'),('multisource_panel.py','multisource'),('workbench_live.py','live')]:
            deployed=package/'engine/qgis_plugin/cad2gis_design/workbench'/(module+'.py');spec=importlib.util.spec_from_file_location(prefix+'.'+module,deployed);obj=importlib.util.module_from_spec(spec);sys.modules[spec.name]=obj
            exec(compile((ROOT/'tools/multisource-routing'/filename).read_text('utf8'),str(deployed),'exec'),obj.__dict__)
    from qgis.core import QgsApplication,QgsProject,QgsCoordinateReferenceSystem
    from qgis.gui import QgsMapCanvas,QgsMessageBar
    from qgis.PyQt.QtCore import Qt,QPoint,QProcess
    from qgis.PyQt.QtGui import QFontDatabase,QFont
    from qgis.PyQt.QtWidgets import QMainWindow,QAction,QMessageBox,QScrollArea,QDialog,QDockWidget,QGraphicsItem
    app=QgsApplication([],False);app.initQgis()
    for f in ['C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/segoeui.ttf']:QFontDatabase.addApplicationFont(f)
    app.setFont(QFont('Microsoft YaHei',10));project=QgsProject.instance();project.setCrs(QgsCoordinateReferenceSystem('EPSG:3857'))
    window=QMainWindow();canvas=QgsMapCanvas();canvas.setDestinationCrs(project.crs());window.setCentralWidget(canvas)
    warnings=[];QMessageBox.warning=lambda parent,title,text,*a:warnings.append(str(text));QMessageBox.information=lambda *a:None
    class Iface:
        def __init__(self):self.menus=[];self.bar=QgsMessageBar()
        def mainWindow(self):return window
        def mapCanvas(self):return canvas
        def addPluginToMenu(self,name,action):self.menus.append(action)
        def removePluginMenu(self,name,action):self.menus.remove(action)
        def addToolBarIcon(self,action):return None
        def removeToolBarIcon(self,action):return None
        def addToolBar(self,toolbar):return window.addToolBar(toolbar)
        def addDockWidget(self,area,dock):window.addDockWidget(area,dock)
        def removeDockWidget(self,dock):window.removeDockWidget(dock)
        def actionOpenProject(self):return QAction('Open',window)
        def actionAddWmsLayer(self):return QAction('WMS',window)
        def actionMoveFeature(self):return QAction('Move',window)
        def actionVertexTool(self):return QAction('Vertex',window)
        def messageBar(self):return self.bar
        def setActiveLayer(self,layer):return None
        def addProject(self,path):return project.read(path)
    plugin=importlib.import_module(package.name+'.plugin').FiberWeavePlugin(Iface());plugin.initGui();plugin.show_workbench();wb=plugin.workbench
    def events():
        for _ in range(5):app.processEvents();time.sleep(.015)
    def area_for(panel):
        parent=panel.parentWidget()
        while parent is not None and parent is not wb:
            if isinstance(parent,QScrollArea) and parent.widget() is panel:return parent
            parent=parent.parentWidget()
        return None
    report={'package':str(package),'source_ui_overlay':args.source_ui,'checks':[],'user_qgis_changed':False}
    report['diagnostic']={'dock_minimum_hint':[wb.minimumSizeHint().width(),wb.minimumSizeHint().height()],'dock_features':int(wb.features()),'tabs_minimum_hint':[wb.tabs.minimumSizeHint().width(),wb.tabs.minimumSizeHint().height()],'multisource_minimum_hint':[wb.multisource.minimumSizeHint().width(),wb.multisource.minimumSizeHint().height()]}
    def resize_and_reach_bottom():
        sizes=[];window.show();wb.show();wb.setFloating(True)
        assert wb.features() & QDockWidget.DockWidgetFloatable
        assert wb.features() & QDockWidget.DockWidgetMovable
        for width,height in [(1280,720),(1024,700)]:
            wb.setFloating(False);window.resize(width,height);events()
            assert window.width()<=width and window.height()<=height,('docked workbench prevents main window resize',window.size())
            wb.setFloating(True)
            window.resize(width,height);wb.tabs.setCurrentWidget(wb.multisource);wb.resize(width-100,height-100);events()
            sizes.append({'screen':[width,height],'actual_dock':[wb.width(),wb.height()]})
            assert wb.width()<=width-60 and wb.height()<=height-60,('dock minimum prevents resize',sizes,report['diagnostic'])
            area=area_for(wb.multisource);assert area is not None,'No overall panel scroll area'
            area.verticalScrollBar().setValue(area.verticalScrollBar().maximum());events()
            for button in [wb.multisource.load_surface,wb.multisource.load_result,wb.multisource.open_report,wb.multisource.saved,wb.multisource.reference]:
                area.ensureWidgetVisible(button,8,8);events();pos=button.mapTo(area.viewport(),QPoint(button.width()//2,button.height()//2))
                assert area.viewport().rect().contains(pos),('bottom action unreachable',button.text(),pos.x(),pos.y())
            assert area.horizontalScrollBar().maximum()==0,'Actions need responsive wrapping instead of horizontal overflow'
            wb.grab().save(str(out/f'workbench-{width}x{height}-bottom.png'))
        report['resize_cases']=sizes
    def all_tabs_scroll_and_expand():
        for index in range(wb.tabs.count()):
            panel=wb.tabs.widget(index);wb.tabs.setCurrentIndex(index);events()
            assert area_for(panel) is not None,('Tab is missing adaptive scrolling',wb.tabs.tabText(index))
        wb.tabs.setCurrentWidget(wb.topology);wb.resize(820,600);events();small=wb.topology.graph.size();wb.resize(1180,950);events();large=wb.topology.graph.size()
        assert large.height()>small.height()+40,('topology does not use added space',small.height(),large.height())
    def popout_worker_preserved():
        panel=wb.multisource;wb.tabs.setCurrentWidget(panel);events();provider=panel.primary_source.currentData();text=str(out/'persistent-output');panel.outdir.setText(text)
        panel.output=out/'owned-worker';panel.output.mkdir(exist_ok=True);cancel=panel.output/'cancel.request';cancel.unlink(missing_ok=True)
        process=QProcess(panel);panel.process=process;process.finished.connect(panel.finished)
        code='from pathlib import Path;import time;p=Path('+repr(str(cancel))+');\nwhile not p.exists():time.sleep(.02)'
        process.start(sys.executable,['-B','-u','-c',code]);assert process.waitForStarted(3000);pid=process.processId();panel.primary_source.setEnabled(False);panel.cancel.setEnabled(True)
        try:
            button=wb.tabs.cornerWidget();assert button is not None,'No independent page window action';button.click();events()
            dialog=panel.window();assert isinstance(dialog,QDialog) and dialog is not wb.window(),'Page was not independently detached'
            assert wb.tabs.currentWidget() is panel and process.processId()==pid and process.state()!=QProcess.NotRunning
            assert panel.outdir.text()==text and panel.primary_source.currentData()==provider and not panel.primary_source.isEnabled()
            dialog.showMaximized();events();assert dialog.isMaximized();dialog.grab().save(str(out/'multisource-independent-maximized.png'))
            dialog.close();events();assert panel.window() is wb.window() and wb.tabs.currentWidget() is panel
            assert process.processId()==pid and process.state()!=QProcess.NotRunning and panel.outdir.text()==text
            panel.cancel_job();deadline=time.monotonic()+8
            while process.state()!=QProcess.NotRunning and time.monotonic()<deadline:events()
            assert process.state()==QProcess.NotRunning and cancel.exists() and panel.primary_source.isEnabled()
        finally:
            if process.state()!=QProcess.NotRunning:process.kill();process.waitForFinished(3000)
            if hasattr(wb.tabs,'restore_all'):wb.tabs.restore_all()
    def topology_independent_graph():
        wb.tabs.setCurrentWidget(wb.topology);events();graph=wb.topology.graph;scene=graph.scene();item=scene.addRect(10,20,80,40);item.setPos(33,49);graph.scale(1.25,1.25);scale=graph.transform().m11();floating=wb.isFloating()
        wb.topology.expand_button.click();events();dialog=graph.window()
        assert isinstance(dialog,QDialog) and dialog is not wb.window(),'Graph action resized the outer dock instead of the graph'
        assert wb.isFloating()==floating and graph.scene() is scene and item.pos()==QPoint(33,49)
        item.setFlag(item.ItemIsSelectable,True);item.setSelected(True);item.setPos(55,71);graph.scale(1.1,1.1);updated_scale=graph.transform().m11()
        dialog.showMaximized();events();assert graph.height()>300 and graph.width()>550
        dialog.grab().save(str(out/'topology-independent-maximized.png'));dialog.close();events()
        assert graph.window() is wb.window() and graph.scene() is scene and item in scene.items() and item.isSelected() and item.pos()==QPoint(55,71)
        assert abs(graph.transform().m11()-updated_scale)<1e-9,'Zoom changed while detached was lost on restore'
    def reject_restores_page():
        wb.tabs.setCurrentIndex(0);panel=wb.tabs.currentWidget();dialog=wb.tabs.detach_current();events()
        # Keep a broken implementation alive long enough to report and restore it.
        dialog.setAttribute(Qt.WA_DeleteOnClose,False)
        try:
            dialog.reject();events();assert panel.window() is wb.window(),'Esc/reject hid the independent page without restoring its panel'
        finally:dialog.close();dialog.deleteLater();events()
    try:
        for name,check in [('resize_1280_720_and_1024_700_bottom_actions',resize_and_reach_bottom),('all_tabs_scroll_and_graph_expands',all_tabs_scroll_and_expand),('page_popout_keeps_running_worker_and_source_state',popout_worker_preserved),('topology_graph_independent_maximize_restore',topology_independent_graph),('escape_restores_original_page',reject_restores_page)]:
            try:check();report['checks'].append({'name':name,'status':'PASS'})
            except Exception as exc:report['checks'].append({'name':name,'status':'FAIL','reason':str(exc)})
        report['status']='PASS' if all(row['status']=='PASS' for row in report['checks']) and not warnings else 'FAIL';report['warnings']=warnings
    finally:
        plugin.unload();project.clear();window.close();app.processEvents();gc.collect();app.exitQgis()
    (out/'layout-check.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8');print(json.dumps(report,ensure_ascii=False),flush=True)
    return 0 if report['status']=='PASS' else 1


if __name__=='__main__':raise SystemExit(main())
