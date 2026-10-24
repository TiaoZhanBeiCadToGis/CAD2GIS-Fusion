"""Real DeliveryWorkbench in an independent native QGIS/Qt host.

No running desktop QGIS process is accessed; formal providers are read-only.
"""
import hashlib
import json
from pathlib import Path
import sys
from uuid import uuid4

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtWidgets import QAction, QMainWindow
from qgis.core import QgsApplication, QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer
from qgis.gui import QgsMapCanvas

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from qgis_plugin.cad2gis_design.workbench.live import DeliveryWorkbench
from qgis_plugin.cad2gis_design.workbench.editing import create_working_copy


class NativeIface:
    def __init__(self):
        self.window = QMainWindow()
        self.canvas = QgsMapCanvas(self.window)
        self.window.setCentralWidget(self.canvas)
        self.open_action = QAction(self.window)

    def mainWindow(self):
        return self.window

    def mapCanvas(self):
        return self.canvas

    def addDockWidget(self, area, dock):
        self.window.addDockWidget(area, dock)

    def removeDockWidget(self, dock):
        self.window.removeDockWidget(dock)

    def actionOpenProject(self):
        return self.open_action

    def messageBar(self):
        return self

    def pushWarning(self, *args):
        raise AssertionError('Unexpected host warning: ' + str(args))


def hashes(root):
    return {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob('*') if path.is_file()}


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parents[2] / 'data/output/final/Indonesia'
    before = hashes(root)
    source = next(root.rglob('*.qgz'))
    project = QgsProject.instance()
    assert project.read(str(source))
    iface = NativeIface()
    wb = DeliveryWorkbench(iface, lambda: None)
    assert wb.ready and len(wb.records) == 971, wb.status.text()
    ref = next(ref for ref, row in wb.records.items() if row['role'] == 'IMB')
    layer, fid = wb.layers.lookup(ref)
    layer.selectByIds([fid])
    assert wb.selected == [ref]
    events = []
    layer.selectionChanged.connect(lambda *args: events.append(args))
    wb.refresh()
    assert layer.selectedFeatureIds() == [fid] and wb.selected == [ref], 'Pure refresh erased formal native selection'
    assert not events, 'Refresh must not clear and reselect native features'
    temp = QgsVectorLayer('Point?crs=EPSG:4326', 'Agent temporary result', 'memory')
    project.addMapLayer(temp)
    QTest.qWait(150)
    assert layer.selectedFeatureIds() == [fid] and wb.selected == [ref], 'Adding unrelated result erased formal selection'
    assert not events, 'Temporary layer addition must not write formal selection'
    generic = QgsVectorLayer('Point?crs=EPSG:4326', 'generic points', 'memory')
    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromWkt('POINT(122.9 .62)'))
    assert generic.dataProvider().addFeatures([feature])[0]
    project.addMapLayer(generic)
    generic.selectAll()
    generic_ids = generic.selectedFeatureIds()
    generic_events = []
    generic.selectionChanged.connect(lambda *args: generic_events.append(args))
    QTest.qWait(150)
    wb.refresh()
    assert generic.selectedFeatureIds() == generic_ids and not generic_events
    assert layer.selectedFeatureIds() == [fid]
    wb.clear_selection()
    wb.refresh()
    assert not layer.selectedFeatureIds() and not wb.selected, 'Explicit clear was resurrected by refresh'
    layer.selectByIds([fid])
    project.clear()
    QTest.qWait(150)
    assert not wb.ready and not wb.selected
    assert project.read(str(source))
    QTest.qWait(200)
    assert wb.ready and not wb.selected and not wb.layers.selected_uuids(), 'Project switch restored stale identities'
    created = create_working_copy(project, wb.delivery, output / ('working-' + uuid4().hex[:8]))
    wb.refresh()
    work_ref = next(ref for ref, row in wb.records.items() if row['role'] == 'IMB')
    working, work_fid = wb.layers.lookup(work_ref)
    working.selectByIds([work_fid])
    work_events = []
    working.selectionChanged.connect(lambda *args: work_events.append(args))
    wb.refresh()
    assert working.selectedFeatureIds() == [work_fid] and not work_events, 'Working refresh clears and reselects'
    assert working.startEditing()
    assert working.deleteFeature(work_fid)
    QTest.qWait(200)
    wb.refresh()
    assert work_ref not in wb.records and work_ref not in wb.selected
    assert work_fid not in working.selectedFeatureIds(), 'Deleted feature selection was restored'
    working.rollBack()
    wb.dispose()
    project.clear()
    assert before == hashes(root), 'Formal source files changed'
    report = {'status': 'PASS', 'checks': [
        'formal pure refresh and temporary layer addition preserve native selection without reselection',
        'generic memory-layer selection is untouched',
        'explicit clear, project switch and deleted features never restore old selections',
        'working delivery refresh preserves selection without native writes',
        'formal delivery file hashes unchanged'], 'working_project': str(created['project'])}
    (output / 'selection-refresh-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    app = QgsApplication([], False)
    app.initQgis()
    print(json.dumps(run(Path(sys.argv[1]).resolve()), ensure_ascii=False, indent=2))
