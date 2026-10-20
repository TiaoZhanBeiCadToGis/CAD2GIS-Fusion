"""Explicit registration for the plugin owner; does not alter plugin.py."""
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QAction

from .dock import ReadOnlyWorkbenchDock


class WorkbenchRegistration:
    def __init__(self, iface, dock=None):
        self.iface = iface
        self.dock = dock
        self.action = QAction('FiberWeave · 地图检查 Q1', iface.mainWindow())
        self.action.triggered.connect(self.show)
        iface.addPluginToMenu('FiberWeave', self.action)
        self.toolbar = iface.addToolBar('FiberWeave Q1')
        self.toolbar.setObjectName('FiberWeaveQ1Toolbar')
        self.toolbar.addAction(self.action)

    def show(self):
        if self.dock is None:
            self.dock = ReadOnlyWorkbenchDock(self.iface)
            self.iface.addDockWidget(Qt.RightDockWidgetArea, self.dock)
        self.dock.show()
        self.dock.raise_()
        if self.dock.session.context is None:
            self.dock.load_fixture('topology_gap')
        self.dock.activate_inspect()

    def dispose(self):
        if self.action is None:
            return
        if self.dock is not None:
            self.dock.close()
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        self.iface.removePluginMenu('FiberWeave', self.action)
        self.toolbar.removeAction(self.action)
        self.iface.mainWindow().removeToolBar(self.toolbar)
        self.toolbar.deleteLater()
        self.action.deleteLater()
        self.action = None
        if getattr(self.iface, 'fiberweave_q1', None) is self:
            delattr(self.iface, 'fiberweave_q1')


def register(iface, dock=None):
    registration = getattr(iface, 'fiberweave_q1', None)
    if registration is None:
        registration = WorkbenchRegistration(iface, dock)
        iface.fiberweave_q1 = registration
    return registration
