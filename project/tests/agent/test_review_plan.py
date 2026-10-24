from copy import deepcopy

from cad2gis.agent.review_plan import build_review_plan, plan_from_assurance
from cad2gis.design.live_assurance import assess_design


def finding(rule, status, index, severity='WARNING'):
    return dict(rule_id=rule, status=status, severity=severity, finding_id=str(index),
                feature_refs=['uuid-' + str(index)], remediation='核对该对象的原始证据')


def test_plan_distinguishes_failure_missing_data_and_executor_errors():
    rows = [finding('capacity', 'UNVERIFIABLE', i) for i in range(35)]
    rows += [finding('geometry', 'FAIL', 40, 'ERROR'), finding('reader', 'ERROR', 41)]
    original = deepcopy(rows)
    plan = build_review_plan(rows, binding={'source_sha256': 'a' * 64}, limit=1)
    assert plan['status'] == 'BLOCKED'
    assert plan['metrics']['finding_count'] == 37
    assert plan['total'] == 3
    assert plan['next_offset'] == 1
    full = build_review_plan(list(reversed(rows)), binding={'source_sha256': 'a' * 64})
    assert full['plan_sha256'] == plan['plan_sha256']
    group = next(i for i in full['items'] if i['rule_id'] == 'capacity')
    assert group['affected_object_count'] == 35 and len(group['feature_refs']) == 10
    assert group['action'] == 'COLLECT_EVIDENCE' and group['automatic_apply'] is False
    assert rows == original
    assert full['engineering_approval'] is False
    assert build_review_plan(rows, binding={'source_sha256': 'b' * 64})['plan_sha256'] != plan['plan_sha256']


def test_unexecuted_rule_and_external_geometry_cannot_disappear():
    plan = build_review_plan([], evaluations=[{'rule_id': 'TOP', 'status': 'UNVERIFIABLE'}],
        source_audit={'warnings': [{'code': 'EXTERNAL_GEOMETRY', 'message': 'xref', 'required_action': 'bind source'}]})
    assert plan['status'] == 'REVIEW_REQUIRED'
    assert {row['rule_id'] for row in plan['items']} == {'TOP', 'SOURCE:EXTERNAL_GEOMETRY'}
    assert plan['metrics']['finding_count'] == 0


def test_design_plan_preserves_unassessed_scope_and_actual_snapshot():
    snapshot = {'crs': 'EPSG:32631', 'objects': []}
    assurance = assess_design(snapshot)
    plan = plan_from_assurance(assurance)
    assert plan['binding']['input_fingerprint'] == assurance['fingerprint']
    assert plan['status'] == 'BLOCKED'
    assert plan['metrics']['unassessed_count'] == len(assurance['unassessed'])
    assert any(row['rule_id'] == 'FW-A-OPTICAL_BUDGET' and row['status'] == 'UNASSESSED' for row in plan['items'])


def test_rule_level_failures_and_exact_missing_inputs_survive_without_findings():
    plan = build_review_plan([], evaluations=[
        dict(rule_id='capacity', status='UNVERIFIABLE', missing_evidence=['profile.capacity_evidence']),
        dict(rule_id='reader', status='ERROR', execution_error='Invalid geometry'),
        dict(rule_id='network', status='FAIL')])
    assert plan['status'] == 'BLOCKED'
    items = {row['rule_id']: row for row in plan['items']}
    assert items['capacity']['missing_evidence'] == ['profile.capacity_evidence']
    assert items['reader']['execution_error'] == 'Invalid geometry'
    assert items['network']['action'] == 'REVIEW_CONFLICT'
