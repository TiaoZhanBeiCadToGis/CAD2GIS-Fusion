"""Independent registration. Existing workbench/solvers are not patched."""
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QAction,QMessageBox
from qgis.core import QgsApplication

def register_ftth(plugin):
    if plugin.iface is None or getattr(plugin,'ftth_extension',None) is not None:return
    plugin.ftth_extension=FtthExtension(plugin)

def unregister_ftth(plugin,*,decision=None):
    extension=getattr(plugin,'ftth_extension',None)
    if extension is not None:extension.dispose(decision=decision);plugin.ftth_extension=None

class FtthExtension:
    def __init__(self,plugin):
        self.plugin=plugin;self.iface=plugin.iface;self.dock=None
        self.action=QAction(QgsApplication.getThemeIcon('/mActionAddPoint.svg'),'FiberWeave FTTH工程绘制',self.iface.mainWindow());self.action.setToolTip('新建或继续编辑设备、承载、光缆与服务关系')
        self.action.triggered.connect(self.show);self.iface.addPluginToMenu(plugin.MENU,self.action);self.iface.addToolBarIcon(self.action)

    def show(self):
        try:
            if self.dock is None:
                from .bootstrap import prepare_engine_imports
                prepare_engine_imports()
                from qgis_plugin.cad2gis_design.ftth.dock import FtthDock
                self.dock=FtthDock(self.iface);self.iface.addDockWidget(Qt.RightDockWidgetArea,self.dock)
            self.dock.show();self.dock.raise_()
            return self.dock
        except Exception as e:QMessageBox.warning(self.iface.mainWindow(),'FTTH工程绘制无法打开',str(e))

    def prepare_unload(self):
        return self.dock.prepare_workspace_close() if self.dock is not None else None

    def dispose(self,*,decision=None):
        # Runs before the existing plugin teardown. Cancel/failure preserves the
        # workspace and stops teardown; never silently drops edit buffers.
        if self.dock:
            self.dock.close_workspace(decision=decision);self.dock.stop_tool();self.iface.removeDockWidget(self.dock);self.dock.deleteLater();self.dock=None
        self.iface.removePluginMenu(self.plugin.MENU,self.action);self.iface.removeToolBarIcon(self.action);self.action.deleteLater()
