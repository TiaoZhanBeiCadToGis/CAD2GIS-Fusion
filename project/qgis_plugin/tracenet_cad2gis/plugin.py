from __future__ import annotations

from pathlib import Path
import sys

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction
from qgis.core import QgsApplication

from .dialog import TraceNetDialog
from .processing.provider import TraceNetProvider


class TraceNetPlugin:
    MENU = "&FiberWeave CAD2GIS"

    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.dialog = None
        self.provider = None
        self.review_action = None
        self.review_plugin = None
        self.topology_action = None
        self.topology_plugin = None
        self.engineering_action = None
        self.engineering_plugin = None
        self.design_plugin = None
        self.workbench = None
        self.conversion_action = None

    def initGui(self):
        self.initProcessing()
        if self.iface is None:
            return
        if self.action is None:
            icon = QIcon(str(Path(__file__).parent / "icons" / "tracenet.svg"))
            self.action = QAction(icon, "FiberWeave 功能栏", self.iface.mainWindow())
            self.action.triggered.connect(self.show_workbench)
            self.iface.addPluginToMenu(self.MENU, self.action)
            self.iface.addToolBarIcon(self.action)
        if self.conversion_action is None:
            self.conversion_action = QAction("FiberWeave 转换 CAD", self.iface.mainWindow())
            self.conversion_action.triggered.connect(self.show_dialog)
            self.iface.addPluginToMenu(self.MENU, self.conversion_action)
        if self.review_action is None:
            self.review_action = QAction("FiberWeave 候选审核（兼容入口）", self.iface.mainWindow())
            self.review_action.triggered.connect(self.show_review)
            self.iface.addPluginToMenu(self.MENU, self.review_action)
        if self.topology_action is None:
            self.topology_action = QAction("FiberWeave 光纤拓扑（兼容入口，只读）", self.iface.mainWindow())
            self.topology_action.triggered.connect(self.show_topology)
            self.iface.addPluginToMenu(self.MENU, self.topology_action)
        if self.engineering_action is None:
            self.engineering_action = QAction("FiberWeave 智能设计工作台（预览）", self.iface.mainWindow())
            self.engineering_action.triggered.connect(self.show_engineering)
            self.iface.addPluginToMenu(self.MENU, self.engineering_action)

    def initProcessing(self):
        """Register for both QGIS Desktop and headless qgis_process."""
        if self.provider is None:
            self.provider = TraceNetProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)

    def unload(self):
        # A cancelled review close must leave all host resources registered.
        if self.design_plugin is not None:
            self.design_plugin.unload()
        if self.workbench is not None:
            self.workbench.dispose()
            self.workbench = None
        if self.conversion_action is not None and self.iface is not None:
            self.iface.removePluginMenu(self.MENU, self.conversion_action)
            self.conversion_action.deleteLater()
            self.conversion_action = None
        self.design_plugin = None
        self.engineering_plugin = None
        self.review_plugin = None
        self.topology_plugin = None
        if self.topology_action is not None and self.iface is not None:
            self.iface.removePluginMenu(self.MENU, self.topology_action)
            self.topology_action.deleteLater()
            self.topology_action = None
        if self.engineering_action is not None and self.iface is not None:
            self.iface.removePluginMenu(self.MENU, self.engineering_action)
            self.engineering_action.deleteLater()
            self.engineering_action = None
        if self.review_action is not None and self.iface is not None:
            self.iface.removePluginMenu(self.MENU, self.review_action)
            self.review_action.deleteLater()
            self.review_action = None
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None
        if self.action is not None and self.iface is not None:
            self.iface.removePluginMenu(self.MENU, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action = None
        if self.dialog is not None:
            self.dialog.close()
            self.dialog = None

    def show_dialog(self):
        if self.dialog is None:
            self.dialog = TraceNetDialog(self.iface)
            self.dialog.conversionStateChanged.connect(self._conversion_state)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def show_workbench(self):
        if self.workbench is None:
            # Resolve the same packaged core used by conversion/design.
            self._design_plugin_class()
            from qgis_plugin.cad2gis_design.workbench.live import DeliveryWorkbench
            from .presenter import set_basemap
            self.workbench = DeliveryWorkbench(self.iface, self.show_dialog,
                lambda mode: set_basemap(self.iface, mode))
            if self.dialog is not None and self.dialog.task is not None:
                self.workbench.set_busy(True)
        else:
            self.workbench.toggle()

    def _conversion_state(self, busy):
        if self.workbench is not None:
            self.workbench.set_busy(busy)

    def show_review(self):
        self.review_plugin = self._shared_design_plugin()
        self.review_plugin.run()

    def show_topology(self):
        self.topology_plugin = self._shared_design_plugin()
        self.topology_plugin.run_fibre()

    def show_engineering(self):
        self.engineering_plugin = self._shared_design_plugin()
        self.engineering_plugin.run_engineering()

    def _shared_design_plugin(self):
        if self.design_plugin is None:
            DesignReviewPlugin = self._design_plugin_class()
            self.design_plugin = DesignReviewPlugin(self.iface)
        return self.design_plugin

    @property
    def command_client(self):
        return self.design_plugin.command_client if self.design_plugin else None

    def register_command_host(self, registration, *, actor_id, contract_version="1.12"):
        """Expose the owner's trusted registration on the installed root plugin."""
        return self._shared_design_plugin().register_command_host(
            registration, actor_id=actor_id, contract_version=contract_version)

    @staticmethod
    def _design_plugin_class():
        from .bootstrap import resolve_engine_root

        root = resolve_engine_root()
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from qgis_plugin.cad2gis_design.plugin import DesignReviewPlugin

        return DesignReviewPlugin
