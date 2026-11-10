from __future__ import annotations

from pathlib import Path

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction
from qgis.core import QgsApplication

from .dialog import FiberWeaveDialog
from .processing.provider import FiberWeaveProvider


class FiberWeavePlugin:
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
        self.location_action = None
        self.visualization_action = None

    def initGui(self):
        from .ftth_extension import register_ftth
        register_ftth(self)
        self.initProcessing()
        if self.iface is None:
            return
        if self.action is None:
            icon = QIcon(str(Path(__file__).parent / "icons" / "fiberweave.svg"))
            self.action = QAction(icon, "FiberWeave 功能栏", self.iface.mainWindow())
            self.action.triggered.connect(self.show_workbench)
            self.iface.addPluginToMenu(self.MENU, self.action)
            self.iface.addToolBarIcon(self.action)
        if self.conversion_action is None:
            self.conversion_action = QAction("FiberWeave 转换 CAD", self.iface.mainWindow())
            self.conversion_action.triggered.connect(self.show_dialog)
            self.iface.addPluginToMenu(self.MENU, self.conversion_action)
        if self.visualization_action is None:
            self.visualization_action = QAction('FiberWeave 网络可视化', self.iface.mainWindow())
            self.visualization_action.triggered.connect(self.show_visualization)
            self.iface.addPluginToMenu(self.MENU, self.visualization_action)
        if self.review_action is None:
            self.review_action = QAction("FiberWeave 候选审核（兼容入口）", self.iface.mainWindow())
            self.review_action.triggered.connect(self.show_review)
            self.iface.addPluginToMenu(self.MENU, self.review_action)
        if getattr(self, 'handover_action', None) is None:
            self.handover_action = QAction('FiberWeave 原图配准与交付版本', self.iface.mainWindow())
            self.handover_action.triggered.connect(self.show_handover)
            self.iface.addPluginToMenu(self.MENU, self.handover_action)
        if self.location_action is None:
            self.location_action = QAction('FiberWeave 打开街区定位工程', self.iface.mainWindow())
            self.location_action.triggered.connect(self.show_location)
            self.iface.addPluginToMenu(self.MENU, self.location_action)
        if self.topology_action is None:
            self.topology_action = QAction("FiberWeave 光纤拓扑（兼容入口，只读）", self.iface.mainWindow())
            self.topology_action.triggered.connect(self.show_topology)
            self.iface.addPluginToMenu(self.MENU, self.topology_action)
        if self.engineering_action is None:
            self.engineering_action = QAction("FiberWeave 智能设计工作台（预览）", self.iface.mainWindow())
            self.engineering_action.triggered.connect(self.show_engineering)
            self.iface.addPluginToMenu(self.MENU, self.engineering_action)

        if getattr(self, 'cold_start_action', None) is None:
            self.cold_start_action = QAction('FiberWeave 场勘重新设计', self.iface.mainWindow())
            self.cold_start_action.triggered.connect(self.show_cold_design)
            self.iface.addPluginToMenu(self.MENU, self.cold_start_action)
        if getattr(self, 'imagery_action', None) is None:
            self.imagery_action = QAction('FiberWeave 影像导入与对照', self.iface.mainWindow())
            self.imagery_action.triggered.connect(self.show_imagery)
            self.iface.addPluginToMenu(self.MENU, self.imagery_action)

        if getattr(self, 'multisource_action', None) is None:
            self.multisource_action = QAction('FiberWeave 多源通行网络与方案', self.iface.mainWindow())
            self.multisource_action.triggered.connect(self.show_multisource_design)
            self.iface.addPluginToMenu(self.MENU, self.multisource_action)

    def initProcessing(self):
        """Register for both QGIS Desktop and headless qgis_process."""
        if self.provider is None:
            self.provider = FiberWeaveProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)

    def unload(self):
        # Collect FTTH's decision first, but do not discard or detach anything
        # until all legacy review/engineering cancellation guards have passed.
        extension = getattr(self, 'ftth_extension', None)
        ftth_decision = extension.prepare_unload() if extension is not None else None
        if self.design_plugin is not None:
            self.design_plugin.unload()
        from .ftth_extension import unregister_ftth
        unregister_ftth(self, decision=ftth_decision)
        for name in ('cold_start_action','imagery_action','multisource_action'):
            action=getattr(self,name,None)
            if action is not None and self.iface is not None:
                self.iface.removePluginMenu(self.MENU,action)
                action.deleteLater();setattr(self,name,None)
        if self.visualization_action is not None and self.iface is not None:
            self.iface.removePluginMenu(self.MENU, self.visualization_action)
            self.visualization_action.deleteLater()
            self.visualization_action = None
        if getattr(self, 'handover_action', None) is not None and self.iface is not None:
            self.iface.removePluginMenu(self.MENU, self.handover_action)
            self.handover_action.deleteLater()
            self.handover_action = None
        if self.workbench is not None:
            self.workbench.dispose()
            self.workbench = None
        if self.location_action is not None and self.iface is not None:
            self.iface.removePluginMenu(self.MENU,self.location_action)
            self.location_action = None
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
            self.dialog = FiberWeaveDialog(self.iface)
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
                lambda mode: set_basemap(self.iface, mode), self.show_premise_design,
                ftth_callback=self.show_ftth_design)
            if self.dialog is not None and self.dialog.task is not None:
                self.workbench.set_busy(True)
        else:
            self.workbench.toggle()

    def show_ftth_design(self, operation='show'):
        from .ftth_extension import register_ftth
        register_ftth(self)
        extension = getattr(self, 'ftth_extension', None)
        if extension is None:
            return
        dock = extension.show()
        if dock is not None and operation in ('new', 'open', 'import'):
            if operation == 'import' and dock.ws is None:
                dock.run(dock.new_workspace)
                if dock.ws is None:
                    return
            callback = {'new': dock.new_workspace, 'open': dock.open_workspace,
                        'import': dock.import_layers}[operation]
            dock.run(callback)

    def show_visualization(self):
        if self.workbench is None:
            self.show_workbench()
        self.workbench.show_topology_visualization()

    def _conversion_state(self, busy):
        if self.workbench is not None:
            self.workbench.set_busy(busy)

    def show_location(self):
        from qgis.core import QgsProject
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices
        filename=QgsProject.instance().fileName()
        if filename:
            folder=Path(filename).parent
            for root in (folder,folder.parent):
                candidate=root/'Location.qgz'
                if candidate.is_file():
                    QDesktopServices.openUrl(QUrl.fromLocalFile(str(candidate)));return
        self.iface.messageBar().pushWarning('街区定位','本工程没有街区定位成果。用新版转换含地名线索的原图后，可从此入口打开独立地图。')

    def show_handover(self):
        from qgis.core import QgsProject
        from qgis.PyQt.QtCore import QSettings
        from .bootstrap import restore_engine_root
        from .runtime import default_worker_python
        from .handover import HandoverSession
        filename = QgsProject.instance().fileName()
        if filename:
            folder = Path(filename).parent
            for root in (folder, folder.parent):
                entry = root / 'audit/review-workspace.html'
                if entry.is_file():
                    sessions = getattr(self, '_handover_sessions', {})
                    self._handover_sessions = sessions
                    session = sessions.get(str(root))
                    if session and session.open():
                        return
                    settings = QSettings()
                    prefix = FiberWeaveDialog.SETTINGS_PREFIX
                    try:
                        engine = restore_engine_root(settings.value(f'{prefix}/engine', '', type=str))
                        python = settings.value(f'{prefix}/python', default_worker_python(), type=str)
                        sessions[str(root)] = HandoverSession(self.iface, root, engine, python)
                        self.iface.messageBar().pushInfo('交付版本', '正在核对原件并启动本地审阅工作台…')
                    except (OSError, RuntimeError) as exc:
                        self.iface.messageBar().pushWarning('交付版本', str(exc))
                    return
        self.iface.messageBar().pushInfo('交付版本', '请先打开转换生成的 FiberWeave.qgz，再进入原图配准与交付版本。')

    def show_review(self):
        self.review_plugin = self._shared_design_plugin()
        self.review_plugin.run()

    def show_premise_design(self):
        """Use the managed review dock, including its existing unload guards."""
        self.show_review()
        self.review_plugin.dock.open_premise_generator()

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
        from .bootstrap import prepare_engine_imports

        prepare_engine_imports()
        from qgis_plugin.cad2gis_design.plugin import DesignReviewPlugin

        return DesignReviewPlugin

    def show_cold_design(self):
        if self.workbench is None:self.show_workbench()
        self.workbench.toolbar.show();self.workbench.show();self.workbench.raise_()
        self.workbench.tabs.setCurrentWidget(self.workbench.multisource)

    def show_imagery(self):
        if self.workbench is None:self.show_workbench()
        self.workbench.toolbar.show();self.workbench.show();self.workbench.raise_()
        self.workbench.tabs.setCurrentWidget(self.workbench.imagery)

    def show_multisource_design(self):
        if self.workbench is None:self.show_workbench()
        self.workbench.toolbar.show();self.workbench.show();self.workbench.raise_()
        self.workbench.tabs.setCurrentWidget(self.workbench.multisource)
