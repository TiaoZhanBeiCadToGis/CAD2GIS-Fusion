"""Interaction checks against the installed plugin and real conversion files."""
from pathlib import Path


def check_empty(plugin, iface):
    from qgis.core import QgsProject
    from qgis.PyQt.QtWidgets import QApplication
    assert not QgsProject.instance().mapLayers(), 'Requires a new test project'
    plugin.action.trigger()
    QApplication.processEvents()
    assert getattr(plugin, 'workbench', None) is not None, 'The installed plugin action must expose the live workbench'
    workbench = plugin.workbench
    assert workbench.toolbar.isVisible()
    assert plugin.dialog is None, 'Main action opens the function row; conversion has its own button'
    assert workbench.actions['convert'].isEnabled()
    assert workbench.actions['open'].isEnabled()
    for key in ('select', 'objects', 'issues', 'clear', 'extent'):
        assert not workbench.actions[key].isEnabled(), key
    return workbench


def check_delivery(plugin, iface, project_path, output):
    from qgis.core import QgsProject
    from qgis.PyQt.QtCore import Qt, QPoint
    from qgis.PyQt.QtTest import QTest
    from qgis.PyQt.QtWidgets import QApplication
    project = QgsProject.instance()
    assert project.read(str(project_path))
    QTest.qWait(800)
    wb = plugin.workbench
    assert wb.ready, wb.status.text()
    assert len(wb.records) > 0
    assert wb.actions['select'].isEnabled() and wb.actions['objects'].isEnabled()
    original_layers = set(project.mapLayers())
    before = wb.layers.geometry_fingerprint()
    ref = next(key for key, item in wb.records.items() if item['role'] == 'SITE')
    wb.actions['extent'].trigger()
    wb.actions['select'].trigger()
    QTest.qWait(400)
    point = wb.layers.canvas_point(ref)
    QTest.mouseClick(iface.mapCanvas().viewport(), Qt.LeftButton, pos=point)
    QApplication.processEvents()
    assert ref in wb.selected, wb.selected
    assert wb.records[ref]['handle'] in wb.object_details.toPlainText()
    assert wb.actions['clear'].isEnabled()
    output = Path(output)
    iface.mainWindow().grab().save(str(output / '02-real-object.png'))
    wb.actions['issues'].trigger()
    issue = next((wb.issue_list.item(i) for i in range(wb.issue_list.count())
                  if wb.issue_list.item(i).data(Qt.UserRole)['object_ids']), None)
    assert issue is not None, 'Real report needs a locatable finding'
    wb.issue_list.scrollToItem(issue)
    QTest.mouseClick(wb.issue_list.viewport(), Qt.LeftButton,
                     pos=wb.issue_list.visualItemRect(issue).center())
    QTest.qWait(400)
    assert set(wb.selected) == set(issue.data(Qt.UserRole)['object_ids'])
    assert wb.layers.selected_uuids() == set(wb.selected)
    iface.mainWindow().grab().save(str(output / '03-real-issue.png'))
    stale = wb.agent_snapshot()
    wb.actions['clear'].trigger()
    assert not wb.selected and not wb.layers.selected_uuids()
    assert not wb.locate_from_snapshot(stale, [ref])
    iface.mainWindow().grab().save(str(output / '04-real-cleared.png'))
    wb.actions['extent'].trigger()
    wb.actions['select'].trigger()
    point = wb.layers.canvas_point(ref)
    QTest.mousePress(iface.mapCanvas().viewport(), Qt.LeftButton, pos=point-QPoint(15, 15))
    QTest.mouseMove(iface.mapCanvas().viewport(), point+QPoint(15, 15), 30)
    QTest.mouseRelease(iface.mapCanvas().viewport(), Qt.LeftButton, pos=point+QPoint(15, 15))
    assert ref in wb.selected
    QTest.keyClick(iface.mapCanvas(), Qt.Key_Escape)
    assert not wb.selected
    wb.set_busy(True)
    assert not wb.actions['select'].isEnabled() and not wb.actions['objects'].isEnabled()
    wb.set_busy(False)
    QTest.qWait(300)
    assert wb.ready
    assert wb.layers.geometry_fingerprint() == before
    assert set(project.mapLayers()) == original_layers
    stale = wb.agent_snapshot()
    project.clear()
    QTest.qWait(300)
    assert not wb.ready and not wb.actions['select'].isEnabled()
    assert not wb.locate_from_snapshot(stale, [ref])
    assert project.read(str(project_path))
    QTest.qWait(500)
    assert wb.ready
    wb.actions['extent'].trigger()
    wb.actions['objects'].trigger()
    return ['installed plugin entry and second toolbar row', 'empty project capabilities disabled',
            'real project reopens and enables capabilities', 'map click and rectangle inspect actual source handles',
            'real audit finding locates matching layer and HANDLE', 'clear/Esc remove actual selection and reject late result',
            'conversion busy state disables capabilities', 'source geometry and project layer registry unchanged',
            'closing and reopening project invalidates pending locations']


def check_changed_attributes(plugin, project_path, output):
    import shutil
    from qgis.core import QgsProject
    from qgis.PyQt.QtTest import QTest
    root = Path(project_path).parent.parent
    copied = Path(output) / 'edited-copy'
    shutil.copytree(root, copied)
    assert QgsProject.instance().read(str(copied/'Shape'/Path(project_path).name))
    QTest.qWait(400)
    wb = plugin.workbench
    assert wb.ready, wb.status.text()
    ref = next(key for key, item in wb.records.items() if item['role'] == 'BOITE')
    layer, fid = wb.layers.lookup(ref)
    field_index = layer.fields().indexFromName('CAPACITE')
    assert layer.dataProvider().changeAttributeValues({fid: {field_index: 9876}})
    wb.refresh()
    assert not wb.ready, 'Changed Shape attributes must not be presented as unchanged canonical GPKG values'
    assert '属性' in wb.status.text()


if __name__ == '__main__':
    import os, sys, tempfile, traceback
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qgis.core import QgsApplication, QgsProject
    from qgis.gui import QgsMapCanvas, QgsLayerTreeMapCanvasBridge
    from qgis.PyQt.QtWidgets import QMainWindow, QToolBar
    from qgis_plugin.tracenet_cad2gis import classFactory
    app = QgsApplication([], False)
    app.initQgis()
    def fail(kind, value, tb):
        traceback.print_exception(kind, value, tb)
        sys.stderr.flush()
        os._exit(1)
    sys.excepthook = fail
    window = QMainWindow()
    canvas = QgsMapCanvas(window)
    bridge = QgsLayerTreeMapCanvasBridge(QgsProject.instance().layerTreeRoot(), canvas)
    window.setCentralWidget(canvas)
    base_toolbar = window.addToolBar('Plugins')
    window.resize(1500, 940)
    window.show()
    class Iface:
        def mainWindow(self): return window
        def mapCanvas(self): return canvas
        def addPluginToMenu(self, *args): pass
        def removePluginMenu(self, *args): pass
        def addToolBarIcon(self, action): base_toolbar.addAction(action)
        def removeToolBarIcon(self, action): base_toolbar.removeAction(action)
        def addDockWidget(self, area, dock): window.addDockWidget(area, dock)
        def removeDockWidget(self, dock): window.removeDockWidget(dock)
        def actionOpenProject(self): return base_toolbar.addAction('Open')
    iface = Iface()
    plugin = classFactory(iface)
    plugin.initGui()
    check_empty(plugin, iface)
    root = Path(__file__).resolve().parents[2]
    project_file = Path(sys.argv[1]) if len(sys.argv) > 1 else next((root/'data/output/final/Morocco/Shape').glob('*.qgz'))
    print(check_delivery(plugin, iface, project_file, tempfile.mkdtemp(prefix='fw-live-')), flush=True)
    check_changed_attributes(plugin, project_file, tempfile.mkdtemp(prefix='fw-attributes-'))
    plugin.unload()
    assert QgsProject.instance().mapLayers(), 'Unloading must preserve user layers'
    print('PASS live plugin checks', flush=True)
