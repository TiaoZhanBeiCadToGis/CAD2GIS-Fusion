"""Exercise the installed editor in QGIS Desktop using real canvas mouse input."""
import json
import os
from pathlib import Path
import traceback

from qgis.PyQt.QtCore import Qt, QPoint, QTimer
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QApplication, QLabel
from qgis.core import QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle
from qgis.utils import iface, plugins, loadPlugin, startPlugin

output = Path(os.environ['FIBERWEAVE_EDIT_OUTPUT'])
output.mkdir(parents=True, exist_ok=True)
source = Path(os.environ['FIBERWEAVE_EDIT_SOURCE'])
report = {'status': 'RUNNING', 'checks': []}
errors = []


def record():
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


def error_hook(kind, value, tb):
    errors.append(''.join(traceback.format_exception(kind, value, tb)))
    (output / 'qgis-errors.log').write_text('\n'.join(errors), encoding='utf-8')


def run():
    import sys
    sys.excepthook = error_hook
    try:
        if 'tracenet_cad2gis' not in plugins:
            assert loadPlugin('tracenet_cad2gis') and startPlugin('tracenet_cad2gis')
        plugin = plugins['tracenet_cad2gis']
        import tracenet_cad2gis
        report['installed_path'] = str(Path(tracenet_cad2gis.__file__).parent)
        assert '/profiles/default/python/plugins/' in report['installed_path'].replace('\\', '/')
        project = QgsProject.instance()
        assert project.read(str(source))
        plugin.show_workbench()
        QTest.qWait(500)
        wb, canvas = plugin.workbench, iface.mapCanvas()
        assert wb.ready, wb.status.text()
        assert wb.toolbar.toolButtonStyle() == Qt.ToolButtonIconOnly
        assert not wb.toolbar.findChildren(QLabel), '工具栏不得出现文字标签'
        for action in wb.actions.values():
            assert not action.icon().isNull(), action.objectName()
            assert action.toolTip(), action.objectName()
        report['checks'].append('icon-only toolbar and Chinese tooltips')
        from qgis_plugin.cad2gis_design.workbench.editing import create_working_copy, read_working_delivery
        created = create_working_copy(project, wb.delivery, output / 'working')
        wb.refresh()
        wb.actions['edit'].trigger()
        editor = wb.editor
        editor.role.setCurrentIndex(editor.role.findData('PTECH'))
        layer = editor.begin()
        assert layer.isEditable()
        assert 'PTECH' in layer.name()
        for action in editor.actions.values():
            assert not action.icon().isNull(), action.objectName()
        report['checks'].append('real eight-layer editable workspace and empty PTECH initialization')
        # Use a small area near an actual converted BOITE, in the canvas CRS.
        boite = next(l for l in wb.delivery['layers'] if l.customProperty('fiberweave/edit_role') == 'BOITE')
        center = next(boite.getFeatures()).geometry().centroid().asPoint()
        transform = QgsCoordinateTransform(boite.crs(), canvas.mapSettings().destinationCrs(), project)
        center = transform.transform(center)
        canvas.setExtent(QgsRectangle(center.x()-70, center.y()-60, center.x()+70, center.y()+60))
        canvas.refresh()
        QTest.qWait(450)
        before = layer.featureCount()
        editor.actions['draw'].trigger()
        QTest.qWait(200)
        point = QPoint(canvas.width()//2 + 65, canvas.height()//2 + 40)
        QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point)
        QTest.qWait(350)
        assert layer.featureCount() == before + 1
        assert layer.selectedFeatureCount() == 1
        feature = layer.selectedFeatures()[0]
        ref = str(feature['fw_uuid'])
        assert feature['fw_origin'] == 'MANUAL'
        assert ref in wb.records
        editor.actions['undo'].trigger()
        QTest.qWait(200)
        assert layer.featureCount() == before
        editor.actions['redo'].trigger()
        QTest.qWait(200)
        assert layer.featureCount() == before + 1
        report['checks'].append('canvas click creates real feature; undo/redo changes feature count')
        editor.actions['select'].trigger()
        QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point)
        QTest.qWait(180)
        assert layer.selectedFeatureCount() == 1
        # Edit a real attribute through the displayed table, then click Apply.
        row = next(r for r in range(editor.attributes.rowCount()) if editor.attributes.item(r, 0).data(Qt.UserRole) == 'CODE')
        editor.attributes.item(row, 1).setText('FW-PTECH-UI-EDIT')
        editor.apply_button.click()
        QTest.qWait(200)
        assert layer.selectedFeatures()[0]['CODE'] == 'FW-PTECH-UI-EDIT'
        editor.actions['delete'].trigger()
        assert layer.featureCount() == before
        editor.actions['undo'].trigger()
        assert layer.featureCount() == before + 1
        editor.actions['save'].trigger()
        QTest.qWait(300)
        assert not layer.isEditable()
        assert wb.ready and ref in wb.records, wb.status.text()
        report['checks'].append('map selection, table attribute apply, delete/undo and validated save')
        # Route ends on the newly created point: exercise snapping and finishing.
        editor.role.setCurrentIndex(editor.role.findData('INFRASTRUCTURE'))
        line = editor.begin()
        count = line.featureCount()
        editor.actions['draw'].trigger()
        QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point + QPoint(-100, -70))
        QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point + QPoint(-45, -40))
        QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point + QPoint(2, 2))
        QTest.mouseClick(canvas.viewport(), Qt.RightButton, pos=point)
        QTest.qWait(250)
        assert line.featureCount() == count + 1
        route = line.selectedFeatures()[0].geometry()
        endpoint = list(route.vertices())[-1]
        ptech = next(f for f in layer.getFeatures() if f['fw_uuid'] == ref)
        assert QgsGeometry.fromPointXY(QgsPointXY(endpoint)).distance(ptech.geometry()) < 0.01
        # Escape clears unfinished rubber bands and restores a non-draw tool.
        tool = editor._draw
        QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=point + QPoint(80, 80))
        QTest.keyClick(canvas, Qt.Key_Escape)
        assert canvas.mapTool() is not tool and editor._draw is None
        assert line.featureCount() == count + 1
        editor.actions['save'].trigger()
        QTest.qWait(200)
        report['checks'].append('multi-vertex route snaps to facility; right-click finish and Esc cleanup')
        editor.actions['move'].trigger()
        assert editor._native_tool is canvas.mapTool()
        editor.stop_tools()
        assert editor._native_tool is None
        editor.actions['vertex'].trigger()
        assert editor._native_tool is canvas.mapTool()
        editor.stop_tools()
        editor.session.rollback()
        editor.role.setCurrentIndex(editor.role.findData('ZPM'))
        zone = editor.begin()
        zone_count = zone.featureCount()
        editor.actions['draw'].trigger()
        for vertex in (point + QPoint(-110, 50), point + QPoint(-60, 50), point + QPoint(-60, 100)):
            QTest.mouseClick(canvas.viewport(), Qt.LeftButton, pos=vertex)
        QTest.keyClick(canvas, Qt.Key_Return)
        QTest.qWait(150)
        assert zone.featureCount() == zone_count + 1
        assert zone.selectedFeatures()[0].geometry().isGeosValid()
        editor.actions['undo'].trigger()
        assert zone.featureCount() == zone_count
        editor.stop_tools()
        editor.session.rollback()
        report['checks'].append('polygon canvas drawing/undo and native move/vertex tool cleanup')
        # Restore both basemaps in an existing project, then ensure idempotency.
        from tracenet_cad2gis.presenter import restore_basemaps, set_basemap
        assert len(restore_basemaps(project)) == 2
        assert restore_basemaps(project) == []
        set_basemap(iface, 'satellite')
        nodes = {n.layer().name(): n for n in project.layerTreeRoot().findLayers()}
        assert nodes['Google Satellite Hybrid'].itemVisibilityChecked()
        assert not nodes['OpenStreetMap'].itemVisibilityChecked()
        set_basemap(iface, 'street')
        assert nodes['OpenStreetMap'].itemVisibilityChecked()
        assert not nodes['Google Satellite Hybrid'].itemVisibilityChecked()
        set_basemap(iface, 'off')
        assert not nodes['OpenStreetMap'].itemVisibilityChecked()
        report['checks'].append('basemap repair, no duplicate layers, exclusive street/satellite switch')
        assert project.write()
        assert project.read(str(created['project']))
        QTest.qWait(400)
        assert wb.ready and wb.records[ref]['code'] == 'FW-PTECH-UI-EDIT'
        assert len(wb.records) == 127
        assert editor.session.layer is None and editor.attributes.rowCount() == 0
        assert not errors, '\n'.join(errors)
        report['checks'].append('saved project reopens with 127 objects and stable UUID')
        report['status'] = 'PASS'
        report['project'] = str(created['project'])
        record()
        iface.mainWindow().grab().save(str(output / 'editor-acceptance.png'))
        # Optional delivery setup leaves a clean, real-data project ready for
        # the operator, without the temporary test point/route above.
        if os.environ.get('FIBERWEAVE_EDIT_FINAL'):
            assert project.read(str(source))
            wb.refresh()
            final = create_working_copy(project, wb.delivery, Path(os.environ['FIBERWEAVE_EDIT_FINAL']))
            wb.refresh()
            set_basemap(iface, 'satellite')
            for layer in project.mapLayers().values():
                node = project.layerTreeRoot().findLayer(layer.id())
                if node:
                    node.setExpanded(False)
            wb.actions['extent'].trigger()
            iface.mainWindow().resizeDocks([wb], [450], Qt.Horizontal)
            wb.actions['edit'].trigger()
            editor.role.setCurrentIndex(editor.role.findData('INFRASTRUCTURE'))
            editor.hint.setText('选择设施类型，点击铅笔开始编辑；＋绘制新图元。定位图和卫星图已恢复。')
            assert project.write()
            report['ready_project'] = str(final['project'])
            report['ready_objects'] = len(wb.records)
            record()
            QTimer.singleShot(6000, lambda: iface.mainWindow().grab().save(str(output / 'ready-editor.png')))
    except Exception:
        report.update(status='FAIL', error=traceback.format_exc())
        record()


record()
QTimer.singleShot(1800, run)
