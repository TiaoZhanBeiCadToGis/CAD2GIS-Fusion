"""Native QGIS Agent checks; all writes target owned memory layers."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from qgis.core import (QgsApplication, QgsFeature, QgsGeometry, QgsProject,
                       QgsVectorLayer, QgsCoordinateTransform)
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtTest import QTest
from qgis.PyQt.QtCore import QThread

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    assert importlib.util.find_spec('qgis_plugin.cad2gis_design.workbench.agent_bridge'), 'AgentBridge is missing'
    from qgis_plugin.cad2gis_design.workbench.agent_bridge import AgentBridge
    project = QgsProject.instance()
    canvas = QgsMapCanvas()
    wb = SimpleNamespace(project=project, canvas=canvas)
    checks = []

    def layer(uri, name, wkts):
        result = QgsVectorLayer(uri, name, 'memory')
        rows = []
        for wkt in wkts:
            row = QgsFeature(result.fields())
            row.setGeometry(QgsGeometry.fromWkt(wkt))
            rows.append(row)
        assert result.dataProvider().addFeatures(rows)[0]
        result.updateExtents()
        project.addMapLayer(result)
        return result

    points = layer('PointZM?crs=EPSG:4326', 'points', ['POINT ZM (110 -1 9 7)'])
    points.selectAll()
    bridge = AgentBridge(wb)
    inspected = bridge.execute('inspect_selection', {})
    assert inspected['ok'] and inspected['features'][0]['coordinates_wgs84'][:2] == [110., -1.], inspected
    assert not bridge.execute('approve', {'proposal_id': 'x'})['ok']
    before = bytes(next(points.getFeatures()).geometry().asWkb())
    proposal = bridge.execute('prepare_move', {'dx_m': 12, 'dy_m': -3})
    assert proposal['ok'] and proposal['requires_approval']
    assert bytes(next(points.getFeatures()).geometry().asWkb()) == before
    approved = bridge.approve(proposal['proposal_id'])
    assert approved['ok'], approved
    copy = project.mapLayer(approved['layer_id'])
    moved = next(copy.getFeatures()).geometry().constGet()
    assert moved.z() == 9 and moved.m() == 7
    assert bridge.execute('measure_selection', {})['ok']
    undone = bridge.execute('undo', {'undo_id': approved['undo_id']})
    assert undone['ok'] and bytes(next(copy.getFeatures()).geometry().asWkb()) == before, undone
    checks.append('geographic move approval and undo preserve Z and M and source')
    proposal = bridge.execute('prepare_move', {'dx_m': 1, 'dy_m': 0})
    points.removeSelection()
    assert not bridge.approve(proposal['proposal_id'])['ok']
    points.selectAll()
    proposal = bridge.execute('prepare_move', {'dx_m': 1, 'dy_m': 0})
    approved = bridge.approve(proposal['proposal_id'])
    copy = project.mapLayer(approved['layer_id'])
    copy.startEditing()
    row = next(copy.getFeatures())
    geom = row.geometry()
    geom.translate(.01, .01)
    copy.changeGeometry(row.id(), geom)
    assert not bridge.execute('undo', {'undo_id': approved['undo_id']})['ok']
    assert not bridge.execute('remove_result', {'result_id': approved['result_id']})['ok'], 'External edits must protect result removal'
    edited_copy_id = copy.id()
    checks.append('selection staleness and external edit undo conflict rejected')
    assert bridge.execute('reproject_layer', {'layer_id': points.id()})['need_input'] == 'target_crs'
    projected = bridge.execute('reproject_layer', {'layer_id': points.id(), 'target_crs': 'EPSG:32649'})
    assert projected['ok'], projected
    vertex = next(project.mapLayer(projected['layer_id']).getFeatures()).geometry().constGet()
    assert vertex.z() == 9 and vertex.m() == 7
    assert not bridge.execute('remove_result', {'result_id': points.id()})['ok']
    assert bridge.execute('remove_result', {'result_id': projected['result_id']})['ok']
    # A request arriving from a network worker must never touch map objects.
    class Worker(QThread):
        def run(self):
            self.result = bridge.execute('get_context', {})
    worker = Worker()
    worker.start()
    worker.wait()
    assert not worker.result['ok'] and 'main thread' in worker.result['error']
    feet = layer('Point?crs=EPSG:2263', 'feet', ['POINT(1000000 200000)'])
    feet.selectAll()
    points.removeSelection()
    move = bridge.execute('prepare_move', {'dx_m': 3.048, 'dy_m': 0})
    assert move['ok'], move
    applied = bridge.approve(move['proposal_id'])
    assert applied['ok'], applied
    old = next(feet.getFeatures()).geometry().asPoint()
    new = next(project.mapLayer(applied['layer_id']).getFeatures()).geometry().asPoint()
    from qgis.core import QgsDistanceArea
    measure = QgsDistanceArea()
    measure.setSourceCrs(feet.crs(), project.transformContext())
    measure.setEllipsoid('WGS84')
    assert abs(measure.measureLine(old, new) - 3.048) < .002
    feet.removeSelection()
    checks.append('worker thread refused and US survey feet converted to metres')
    mercator = layer('Point?crs=EPSG:3857', 'mercator60', ['POINT(0 8399737.889818357)'])
    mercator.selectAll()
    move = bridge.execute('prepare_move', {'layer_id': mercator.id(), 'dx_m': 100, 'dy_m': 0})
    assert move['ok'], move
    applied = bridge.approve(move['proposal_id'])
    assert applied['ok'], applied
    measure.setSourceCrs(mercator.crs(), project.transformContext())
    ground = measure.measureLine(next(mercator.getFeatures()).geometry().asPoint(), next(project.mapLayer(applied['layer_id']).getFeatures()).geometry().asPoint())
    assert abs(ground - 100) < .005, f'100m east at Mercator latitude60 measured {ground}m on ellipsoid'
    mercator.removeSelection()
    region = layer('LineString?crs=EPSG:4326', 'oversized_region', ['LINESTRING(-5 0,5 0)'])
    region.selectAll()
    refused = bridge.execute('prepare_move', {'layer_id': region.id(), 'dx_m': 100, 'dy_m': 0})
    assert not refused['ok'] and '100 km' in refused['error'], refused
    project.removeMapLayer(region.id())
    checks.append('Mercator latitude60 move is 100 ground metres; oversized local region refused')
    buildings = layer('Point?crs=EPSG:4326&field=CODE_POSTA:string', 'IMB', ['POINT(110 -1)'])
    fields = bridge.execute('layer_summary', {'layer_id': buildings.id()})['layers'][0]
    assert 'GESTION' not in fields['required_fields'], fields
    assert 'CODE_POSTAL' not in fields['missing_fields'], fields
    project.removeMapLayer(buildings.id())
    evidence_layer = layer('Point?crs=EPSG:4326&field=FIELD_EVIDENCE_JSON:string(20000)', 'evidence', ['POINT(110 -1)'])
    evidence_feature = next(evidence_layer.getFeatures())
    assert evidence_layer.dataProvider().changeAttributeValues({evidence_feature.id(): {0: 'a' * 5000}})
    assert len(next(evidence_layer.getFeatures())[0]) == 5000
    evidence_layer.selectAll()
    bounded = bridge.execute('inspect_selection', {'layer_id': evidence_layer.id()})
    assert bounded.get('output_limited') and len(bounded['features'][0]['properties']['FIELD_EVIDENCE_JSON']) < 1200, bounded
    project.removeMapLayer(evidence_layer.id())
    many = layer('Point?crs=EPSG:4326', 'many', ['POINT(110 -1)'] * 101)
    many.selectAll()
    limited = bridge.execute('inspect_selection', {'layer_id': many.id()})
    assert limited['need_input'] == 'narrow_selection' and limited['count'] == 101
    project.removeMapLayer(many.id())
    points.removeSelection()
    roads = layer('LineString?crs=EPSG:3857', 'highway', ['LINESTRING(0 0,100 0)', 'LINESTRING(50 -50,50 50)'])
    ends = layer('Point?crs=EPSG:3857', 'endpoints', ['POINT(10 0)', 'POINT(50 40)'])
    ends.selectAll()
    assert not bridge.execute('shortest_path', {'start': [10, 0]})['ok'], 'Partial explicit endpoints must not be ignored'
    routed = bridge.execute('shortest_path', {})
    measure.setSourceCrs(roads.crs(), project.transformContext())
    expected_length = measure.measureLength(QgsGeometry.fromWkt('LINESTRING(10 0,50 0,50 40)'))
    assert routed['ok'] and abs(routed['length_m'] - expected_length) < .005, routed
    assert bridge.execute('flash_result', {'result_id': routed['result_id'], 'interval_ms': 20})['ok']
    route_layer = project.mapLayer(routed['layer_id'])
    route_extent = QgsCoordinateTransform(route_layer.crs(), canvas.mapSettings().destinationCrs(), project).transformBoundingBox(route_layer.extent())
    assert canvas.extent().contains(route_extent), 'Ordered highlighting must frame the whole route, including long detours'
    QTest.qWait(160)
    assert bridge.execute('remove_result', {'result_id': routed['result_id']})['ok']
    routed_again = bridge.execute('shortest_path', {})
    assert routed_again['ok'], routed_again
    assert bridge.execute('flash_result', {'result_id': routed_again['result_id'], 'interval_ms': 20})['ok']
    exceptions = []
    previous_hook = sys.excepthook
    sys.excepthook = lambda kind, value, tb: exceptions.append(str(value))
    try:
        project.removeMapLayer(routed_again['layer_id'])
        QTest.qWait(100)
    finally:
        sys.excepthook = previous_hook
    assert not exceptions and (bridge._timer is None or not bridge._timer.isActive()), exceptions
    checks.append('native highway crossing route length and ordered timer highlighting')
    duplicate = layer('Point?crs=EPSG:4326', 'points', ['POINT(0 0)'])
    assert not bridge.execute('reproject_layer', {'layer_id': 'points', 'target_crs': 'EPSG:3857'})['ok']
    invalid = layer('Point', 'unknown', ['POINT(0 0)'])
    invalid.setCrs(type(points.crs())())
    assert not bridge.execute('reproject_layer', {'layer_id': invalid.id(), 'target_crs': 'EPSG:3857'})['ok']
    bridge.dispose()
    assert project.mapLayer(points.id()) and project.mapLayer(roads.id())
    assert project.mapLayer(edited_copy_id), 'Closing Agent must preserve approved working copies and external edits'
    project.clear()
    for country, count in [('Indonesia', 971), ('Morocco', 125)]:
        root = Path(__file__).resolve().parents[2] / 'data/output/final' / country
        hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}
        source = next(root.rglob('*.qgz'))
        assert project.read(str(source))
        bridge = AgentBridge(wb)
        summary = bridge.execute('layer_summary', {})
        assert summary['ok'] and sum(row['feature_count'] for row in summary['layers']) == count, summary
        assert len(summary['layers']) == 8
        from qgis_plugin.cad2gis_design.workbench.delivery import read_delivery
        from qgis_plugin.cad2gis_design.workbench.editing import create_working_copy
        create_working_copy(project, read_delivery(project), output / (country + '-wide-working-copy'))
        summary = bridge.execute('layer_summary', {})
        assert summary['ok'] and summary['counts_complete'] and summary['total_features'] == count, summary
        assert len(summary['layers']) == 8 and sum(summary['counts_by_role'].values()) == count, summary
        assert sum(row['feature_count'] for row in summary['layers']) == count, summary
        assert len(json.dumps(summary, ensure_ascii=False)) <= 20000
        (output / f'{country}-layer-summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        target = next(l for l in project.mapLayers().values() if isinstance(l, QgsVectorLayer) and l.geometryType() == 0 and l.featureCount())
        target.selectByIds([next(target.getFeatures()).id()])
        inspected = bridge.execute('inspect_selection', {'layer_id': target.id()})
        assert inspected['ok'] and inspected['features'][0]['handle'], inspected
        proposal = bridge.execute('prepare_move', {'layer_id': target.id(), 'dx_m': 2, 'dy_m': 1})
        assert proposal['ok'], proposal
        approved = bridge.approve(proposal['proposal_id'])
        assert approved['ok'], approved
        assert bridge.execute('undo', {'undo_id': approved['undo_id']})['ok']
        assert bridge.execute('remove_result', {'result_id': approved['result_id']})['ok']
        for tool in ('infrastructure_connectivity', 'coverage', 'reuse_summary', 'service_relations'):
            result = bridge.execute(tool, {})
            assert result['ok'], (tool, result)
            json.dumps(result, allow_nan=False)
            if country == 'Indonesia' and tool == 'infrastructure_connectivity':
                assert result['segment_count'] > 0, result
                assert not any(i['kind']=='MULTIPART_INFRA' for i in result['issues']), result
            if country == 'Indonesia' and tool == 'coverage':
                assert result['logically_reachable']==682, result
                assert not any(i['kind'] in ('INVALID_CABLE_GEOMETRY','UNSUPPORTED_CABLE_MULTIPART')
                               for i in result['logical_network_issues']), result
            if country == 'Indonesia' and tool == 'service_relations':
                assert result['created_features'] == 682, result
                relation_layer = project.mapLayer(result['layer_id'])
                assert {'premise_id', 'boite_id', 'bpe_code', 'prem_handle', 'boite_handle', 'meaning'} <= set(f.name() for f in relation_layer.fields())
                assert all(abs(f['straight_distance_m']-f.geometry().length())<1e-5 for f in relation_layer.getFeatures())
                assert len(json.dumps(result, ensure_ascii=False)) <= 20000, 'Tool output must be bounded'
            (output / f'{country}-{tool}.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        bridge.dispose()
        project.clear()
        assert hashes == {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}
        (output / f'{country}-source-hashes.json').write_text(json.dumps(hashes, indent=2), encoding='utf-8')
        checks.append(f'{country} {count} native objects analyzed, original file hashes unchanged')
    output.mkdir(parents=True, exist_ok=True)
    report = {'status': 'PASS', 'checks': checks}
    (output / 'agent-native-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


if __name__ == '__main__':
    app = QgsApplication([], False)
    app.initQgis()
    print(json.dumps(run(Path(sys.argv[1]).resolve()), ensure_ascii=False, indent=2))
