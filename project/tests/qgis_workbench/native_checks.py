"""Real Qt events and PyQGIS assertions, runnable inside an isolated QGIS host."""
import importlib.util
import json
from pathlib import Path


def run(iface, output):
    assert importlib.util.find_spec('qgis_plugin.cad2gis_design.workbench.dock'), 'Q1 Dock is not implemented'
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtTest import QTest
    from qgis.PyQt.QtWidgets import QApplication
    from qgis.core import QgsProject, QgsVectorLayer
    from qgis.gui import QgsMapToolPan
    from qgis_plugin.cad2gis_design.workbench.dock import ReadOnlyWorkbenchDock

    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    project = QgsProject.instance()
    unrelated = QgsVectorLayer('Point?crs=EPSG:32631', 'CABLE', 'memory')
    project.addMapLayer(unrelated)
    other_id = unrelated.id()
    canvas = iface.mapCanvas()
    previous_tool = QgsMapToolPan(canvas)
    canvas.setMapTool(previous_tool)
    dock = ReadOnlyWorkbenchDock(iface)
    iface.addDockWidget(Qt.RightDockWidgetArea, dock)
    dock.show()
    QApplication.processEvents()
    checks = []

    def capture(name):
        print('Q1 CHECKPOINT ' + name, flush=True)
        QApplication.processEvents()
        QTest.qWait(400)
        assert iface.mainWindow().grab().save(str(output / f'{name}.png'))

    dock.load_fixture('topology_gap')
    QTest.qWait(500)
    assert len(dock.session.objects) == 15
    assert len(dock.session.issues) == 1
    assert dock.session.selected == []
    before = dock.layers.geometry_fingerprint()
    site = next(o for o in dock.session.objects if o['code'] == 'SITE')
    dock.inspect_action.trigger()
    assert canvas.mapTool() is dock.inspect_tool and dock.inspect_action.isChecked()
    dock.inspect_action.trigger()
    assert canvas.mapTool() is previous_tool and not dock.inspect_action.isChecked(), 'Unchecked action must exit the inspect tool'
    checks.append('inspect action toggles tool activation and cancellation consistently')
    dock.activate_inspect()
    assert dock.clear_button.isEnabled(), 'Active selection tool must be cancellable before selecting an object'
    point = dock.layers.canvas_point(site['fw_uuid'])
    QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point)
    QApplication.processEvents()
    assert [o['code'] for o in dock.session.selected] == ['SITE'], dock.session.selected
    assert 'SITE' in dock.object_details.toPlainText()
    checks.append('map click selects UUID and shows source attributes')
    capture('01-map-selection')

    dock.tabs.setCurrentWidget(dock.issue_page)
    item = dock.issue_list.item(0)
    rect = dock.issue_list.visualItemRect(item)
    QTest.mouseClick(dock.issue_list.viewport(), Qt.LeftButton, pos=rect.center())
    QApplication.processEvents()
    assert [o['code'] for o in dock.session.selected] == ['PREMISE']
    assert '未连接' in dock.issue_details.toPlainText()
    assert dock.layers.selected_uuids() == set(dock.session.issues[0]['object_uuids'])
    checks.append('issue click selects and zooms to the referenced premise')
    capture('02-issue-location')

    late = dock.agent_snapshot()
    QTest.mouseClick(dock.clear_button, Qt.LeftButton)
    assert dock.session.selected == [] and not dock.layers.selected_uuids()
    assert dock.layers.overlay_count == 0
    assert '未选择' in dock.object_details.toPlainText()
    assert not dock.locate_from_snapshot(late, [site['fw_uuid']])
    assert canvas.mapTool() is previous_tool
    checks.append('clear resets inspector, map, overlays and rejects late Agent result')
    capture('03-cleared')

    layer, fid = dock.layers.lookup(site['fw_uuid'])
    layer.selectByIds([fid])
    assert [o['code'] for o in dock.session.selected] == ['SITE']
    dock.activate_inspect()
    QTest.keyClick(canvas, Qt.Key_Escape)
    assert not dock.session.selected and canvas.mapTool() is previous_tool
    checks.append('native QGIS selection and Esc synchronize with workbench')

    # A real drag must go through map-tool event handlers, not direct selection.
    dock.activate_inspect()
    p = dock.layers.canvas_point(site['fw_uuid'])
    from qgis.PyQt.QtCore import QPoint
    QTest.mousePress(canvas.viewport(), Qt.LeftButton, pos=p - QPoint(14, 14))
    QTest.mouseMove(canvas.viewport(), p + QPoint(14, 14), 30)
    QTest.mouseRelease(canvas.viewport(), Qt.LeftButton, pos=p + QPoint(14, 14))
    assert site['fw_uuid'] in {o['fw_uuid'] for o in dock.session.selected}
    assert {item.data(Qt.UserRole) for item in dock.object_list.selectedItems()} == {o['fw_uuid'] for o in dock.session.selected}
    checks.append('rectangle selection works through Qt mouse events')

    dock.clear_selection()
    dock.activate_inspect()
    node = project.layerTreeRoot().findLayer(layer.id())
    node.setItemVisibilityChecked(False)
    QApplication.processEvents()
    QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=p)
    assert site['fw_uuid'] not in {o['fw_uuid'] for o in dock.session.selected}, 'Hidden points must not win map hit testing'
    node.setItemVisibilityChecked(True)
    dock.layers.group.setItemVisibilityChecked(False)
    QApplication.processEvents()
    QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=p)
    assert not dock.session.selected, 'Hidden group must not be selectable on the map'
    dock.layers.group.setItemVisibilityChecked(True)
    QApplication.processEvents()
    checks.append('hidden layers and groups are excluded from map hit testing')

    assert dock.layers.geometry_fingerprint() == before
    old_ids = set(dock.layers.layer_ids)
    old_snapshot = dock.agent_snapshot()
    dock.load_fixture('normal')
    assert not dock.session.issues and not dock.session.selected
    assert not old_ids.intersection(project.mapLayers())
    assert not dock.locate_from_snapshot(old_snapshot, [site['fw_uuid']])
    dock.load_fixture('crs_blocked')
    assert not dock.layers.layer_ids and not dock.inspect_action.isEnabled()
    assert 'CRS' in dock.status.text()
    assert dock.object_list.count() == 15
    dock.object_list.setCurrentRow(0)
    assert dock.session.selected and '未确认' in dock.banner.text()
    attr_selection = list(dock.session.selected)
    assert not dock.locate_from_snapshot(dock.agent_snapshot(), [site['fw_uuid']]), 'Agent map location must also respect unknown CRS'
    assert dock.session.selected == attr_selection
    capture('04-crs-blocked')
    checks.append('fixture switch invalidates old results; unknown CRS permits attributes only')

    dock.load_fixture('topology_gap')
    owned = set(dock.layers.layer_ids)
    # Simulate dragging an unrelated user layer into the workbench group.
    other_node = project.layerTreeRoot().findLayer(other_id)
    user_group = dock.layers.group.addGroup('User work')
    user_group.addChildNode(other_node.clone())
    other_node.parent().removeChildNode(other_node)
    QApplication.processEvents()
    assert project.mapLayer(other_id) is unrelated
    dock.activate_inspect()
    dock.close()
    QApplication.processEvents()
    assert not owned.intersection(project.mapLayers())
    assert project.mapLayer(other_id) is unrelated and unrelated.isValid()
    assert canvas.mapTool() is previous_tool
    assert dock.session.context is None
    checks.append('close preserves unrelated CABLE layer even inside a nested workbench group')

    dock.show()
    dock.load_fixture('topology_gap')
    # This runner is ONLY invoked in a new test project/profile.
    snapshot = dock.agent_snapshot()
    project.clear()
    QApplication.processEvents()
    assert not dock.layers.layer_ids and dock.session.context is None
    assert not dock.locate_from_snapshot(snapshot, [site['fw_uuid']])
    checks.append('project clear invalidates the session and all pending location tokens')
    dock.load_fixture('topology_gap')
    dock.activate_inspect()
    capture('05-ready-for-user')
    return dock, checks


if __name__ == '__main__':
    import os
    import sys
    import tempfile
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsProject
    from qgis.gui import QgsMapCanvas
    from qgis.PyQt.QtWidgets import QMainWindow
    app = QgsApplication([], False)
    app.initQgis()
    def report_error(kind, value, tb):
        import traceback
        traceback.print_exception(kind, value, tb)
        sys.stderr.flush()
        os._exit(1)
    sys.excepthook = report_error
    window = QMainWindow()
    canvas = QgsMapCanvas(window)
    window.setCentralWidget(canvas)
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem('EPSG:32631'))
    window.resize(1500, 900)
    window.show()

    class Iface:
        def mainWindow(self): return window
        def mapCanvas(self): return canvas
        def addDockWidget(self, area, dock): window.addDockWidget(area, dock)

    dock, checks = run(Iface(), tempfile.mkdtemp(prefix='q1-native-'))
    print(json.dumps({'status': 'PASS', 'checks': checks}))
    dock.close()
    window.close()
