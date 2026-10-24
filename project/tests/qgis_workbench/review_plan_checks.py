"""Native QGIS check for current design triage and stale-safe map location.

Creates an independent scratch working copy from the Morocco delivery. No API
key/model is used; this validates the actual Agent tool bridge, not model skill.
"""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from qgis.core import QgsApplication, QgsProject, QgsVectorLayer, QgsCoordinateReferenceSystem
from qgis.gui import QgsMapCanvas

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'project'))


def run(output):
    from qgis_plugin.cad2gis_design.workbench.agent_bridge import AgentBridge
    from qgis_plugin.cad2gis_design.workbench.delivery import read_delivery
    from qgis_plugin.cad2gis_design.workbench.editing import create_working_copy, working_layers
    from qgis_plugin.cad2gis_design.workbench.network import capture
    source = ROOT / 'project/data/output/final/Morocco'
    protected = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.rglob('*') if p.is_file()}
    output.mkdir(parents=True, exist_ok=False)
    project = QgsProject.instance()
    canvas = QgsMapCanvas()
    manifest = json.loads((source / 'conversion_manifest.json').read_text('utf-8'))
    project.setCrs(QgsCoordinateReferenceSystem(f"EPSG:{manifest['crs']['target_epsg']}"))
    canvas.setDestinationCrs(project.crs())
    assert project.read(str(source / manifest['artifacts']['qgis_project']))
    bridge = AgentBridge(SimpleNamespace(project=project, canvas=canvas))
    large_page = bridge._bounded(dict(schema_version='fiberweave-review-plan-1',
        items=[dict(action_id=str(i)) for i in range(40)], offset=7, next_offset=None, total=47))
    assert large_page['total'] == 47 and large_page['next_offset'] == 7 + len(large_page['items'])
    assert bridge.execute('review_plan')['need_input'] == 'working_layers'
    assert bridge.current_review_summary()['review_state']=='NOT_REVIEWED'
    create_working_copy(project, read_delivery(project), output / 'work')
    snapshot = capture(project)
    plan = bridge.execute('review_plan')
    assert plan['ok'] and plan['binding']['input_fingerprint'] == snapshot['fingerprint'], plan
    assert not plan['engineering_approval'] and not plan['formal_output_modified']
    summary=bridge.current_review_summary()
    assert summary['review_state']=='CURRENT' and summary['input_fingerprint']==snapshot['fingerprint']
    assert len(summary['rules'])==plan['metrics']['rule_evaluation_count']
    assert summary['rule_status_counts']==plan['metrics']['evaluation_status_counts']
    actions = list(plan['items'])
    offset = plan.get('next_offset')
    while offset is not None:
        page = bridge.execute('review_plan', {'offset': offset})
        assert page['ok'], page
        actions.extend(page['items'])
        offset = page.get('next_offset')
    action = next(row for row in actions if row.get('affected_object_count', 0))
    located = bridge.execute('locate_review_action', dict(action_id=action['action_id'],
                                                         input_fingerprint=snapshot['fingerprint']))
    assert located['ok'] and located['selected_count'] == action['affected_object_count'], located
    assert capture(project)['fingerprint'] == snapshot['fingerprint']
    source_layer = working_layers(project)['IMB']
    original = next(source_layer.getFeatures())
    source_layer.startEditing()
    moved = original.geometry()
    moved.translate(.00001, 0)
    source_layer.changeGeometry(original.id(), moved)
    stale = bridge.execute('locate_review_action', dict(action_id=action['action_id'],
                                                       input_fingerprint=snapshot['fingerprint']))
    assert not stale['ok'] and 'STALE_REVIEW' in stale['error'], stale
    assert bridge.current_review_summary()['review_state']=='STALE'
    source_layer.rollBack()
    assert bridge.current_review_summary()['review_state']=='CURRENT'
    assert protected == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}
    result = dict(status='PASS', plan=plan, located=located, stale_rejected=stale,
                  protected_files=len(protected), model_used=False,
                  checks=['real working copy reviewed', 'whole action group located',
                          'bounded action pages do not skip unseen actions',
                          'view/selection do not change snapshot', 'geometry edit invalidates action',
                          'formal source hashes unchanged','live review summary follows current snapshot',
                          'stale review summary is never reused'])
    (output / 'report.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    bridge.dispose()
    project.clear()
    return result


if __name__ == '__main__':
    app = QgsApplication([], False)
    app.initQgis()
    result = run(Path(sys.argv[1]).resolve())
    print(json.dumps({k: result[k] for k in ('status', 'protected_files', 'checks')}, ensure_ascii=False))
