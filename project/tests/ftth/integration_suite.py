"""Native plugin-to-FTTH entry test; no user QGIS windows or settings."""
import os,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
os.environ['QT_QPA_PLATFORM']='offscreen'
isolated=tempfile.TemporaryDirectory(prefix='fw160-native-')
os.environ['QGIS_CUSTOM_CONFIG_PATH']=isolated.name
package=Path(os.environ.get('FTTH_PLUGIN_ROOT',ROOT/'project/qgis_plugin/fiberweave'))
engine=package/'engine' if (package/'engine').is_dir() else ROOT/'project'
os.environ['CAD2GIS_ENGINE_ROOT']=str(engine)
sys.path[:0]=[str(package.parent),str(engine),str(engine/'vendor'),str(engine/'vendor/qgis')]
from qgis.core import QgsApplication,QgsProject
from qgis.gui import QgsMapCanvas,QgsMessageBar
from qgis.PyQt.QtWidgets import QMainWindow,QAction,QMessageBox
from qgis.PyQt.QtGui import QFont,QFontDatabase
app=QgsApplication([],False);app.initQgis()
QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
app.setFont(QFont('Microsoft YaHei',9))

class Iface:
    def __init__(self):
        self.window=QMainWindow();self.canvas=QgsMapCanvas();self.window.setCentralWidget(self.canvas)
        self.menus=[];self.icons=[];self.bar=QgsMessageBar();self.active=None
    def mainWindow(self):return self.window
    def mapCanvas(self):return self.canvas
    def addPluginToMenu(self,name,action):self.menus.append(action)
    def removePluginMenu(self,name,action):self.menus.remove(action)
    def addToolBarIcon(self,action):self.icons.append(action)
    def removeToolBarIcon(self,action):self.icons.remove(action)
    def addDockWidget(self,area,dock):self.window.addDockWidget(area,dock)
    def removeDockWidget(self,dock):self.window.removeDockWidget(dock)
    def actionOpenProject(self):return QAction('Open',self.window)
    def actionMoveFeature(self):return QAction('Move',self.window)
    def actionVertexTool(self):return QAction('Vertex',self.window)
    def messageBar(self):return self.bar
    def activeLayer(self):return self.active
    def setActiveLayer(self,layer):self.active=layer

class UnifiedEntryTests(unittest.TestCase):
    def test_cancelled_review_unload_preserves_ftth_workspace_and_host_actions(self):
        from fiberweave.plugin import FiberWeavePlugin
        from qgis_plugin.cad2gis_design.plugin import DesignReviewPlugin
        from cad2gis.ftth.workspace import Workspace
        from qgis.core import QgsGeometry,QgsPointXY
        from types import SimpleNamespace
        from unittest.mock import patch
        iface=Iface();plugin=FiberWeavePlugin(iface)
        try:
            plugin.initGui();plugin.show_ftth_design();extension=plugin.ftth_extension;dock=extension.dock
            workspace=Workspace.create(Path(isolated.name)/'unload',QgsProject.instance(),'EPSG:32629');dock.set_workspace(workspace)
            uid=workspace.place_device('SITE','PM',QgsGeometry.fromPointXY(QgsPointXY(500000,3600000)))
            review=DesignReviewPlugin(iface);review.engineering_dock=SimpleNamespace(confirm_close=lambda:False)
            plugin.design_plugin=review;before=list(iface.menus)
            with patch.object(QMessageBox,'question',return_value=QMessageBox.Discard):
                with self.assertRaises(RuntimeError):plugin.unload()
            self.assertIs(plugin.ftth_extension,extension)
            self.assertIs(dock.ws,workspace)
            self.assertEqual(workspace.object(uid)[0],'SITE')
            self.assertEqual(iface.menus,before)
        finally:
            plugin.design_plugin=None
            if getattr(plugin,'ftth_extension',None) and plugin.ftth_extension.dock:
                plugin.ftth_extension.dock.close_workspace(decision='discard')
            plugin.unload();QgsProject.instance().clear();iface.window.close()

    def test_blank_project_workbench_and_menu_share_persistent_ftth_editor(self):
        from fiberweave.plugin import FiberWeavePlugin
        from cad2gis.ftth.workspace import Workspace
        iface=Iface();plugin=FiberWeavePlugin(iface);errors=[]
        original=QMessageBox.warning
        QMessageBox.warning=lambda parent,title,message,*args:errors.append((title,message))
        try:
            plugin.initGui();plugin.show_workbench();wb=plugin.workbench
            if not Path(wb.multisource.manifest.text()).is_file():
                self.assertFalse(wb.multisource.prepare.isEnabled(),'missing optional presets must not look ready to solve')
                self.assertTrue(wb.multisource.new_project.isEnabled())
            self.assertIn('ftth',wb.actions,'FTTH must be reachable in the unified workbench')
            self.assertTrue(wb.actions['ftth'].isEnabled(),'blank projects must not require CAD conversion')
            wb.actions['ftth'].trigger();app.processEvents()
            self.assertFalse(errors,errors)
            dock=plugin.ftth_extension.dock;self.assertIsNotNone(dock)
            workspace=Workspace.create(Path(isolated.name)/'editor',QgsProject.instance(),'EPSG:32629')
            dock.set_workspace(workspace)
            from qgis.core import QgsGeometry,QgsPointXY
            uid=workspace.place_device('SITE','PM',QgsGeometry.fromPointXY(QgsPointXY(500000,3600000)))
            workspace.save();plugin.ftth_extension.action.trigger();app.processEvents()
            self.assertIs(plugin.ftth_extension.dock,dock)
            self.assertEqual(dock.ws.object(uid)[0],'SITE')
            self.assertFalse(errors,errors)
            output=os.environ.get('FTTH_INTEGRATION_SCREENSHOT')
            if output:
                iface.window.resize(1550,1000);iface.window.show();dock.show();app.processEvents();iface.window.grab().save(output)
            dock.close_workspace(decision='save')
        finally:
            QMessageBox.warning=original
            plugin.unload();QgsProject.instance().clear();iface.window.close()

if __name__=='__main__':
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(UnifiedEntryTests))
    app.exitQgis();sys.exit(0 if result.wasSuccessful() else 1)
