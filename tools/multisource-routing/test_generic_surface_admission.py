"""Generic PREPARE uses the real admission contract and truthful input hashes."""
from copy import deepcopy
import hashlib
import importlib
import json

import pytest
from shapely.geometry import Point, box, mapping, shape


def data():
    def row(code, geom, **props):
        return dict(type='Feature',properties=dict(CODE=code,**props),geometry=mapping(geom))
    return dict(project_id='south-three',metric_crs='EPSG:32748',blocking_issues=[],
        original=dict(crs='EPSG:32748',layers=dict(SITE=[row('PM',Point(500002,9000002),TYPE='PM')],
            IMB=[row('B',Point(500010,9000012),NB_LOC_TOT=4)],BOITE=[row('PBO',Point(500011,9000013),TYPE='PBO')],PTECH=[])),
        buildings={'B':dict(source_pbo_codes=['PBO'])},
        surfaces=dict(crs='EPSG:32748',three_class_review=dict(status='IMPORTED_REVIEWED_THREE_CLASS_INPUT'),
            routing_policy=dict(allow_shared_boundary_entry=False),layers=dict(
                buildings=[row('B',box(500008,9000010,500012,9000014))],roads=[],obstacles_static=[],unknown_ground=[],
                design_scope=[row('SCOPE',box(500000,9000000,500020,9000020))],
                routing_surface_candidates=[row('PUBLIC',box(500000,9000000,500020,9000020))])))


def helper():
    return importlib.import_module('generic_surface_admission').build_generic_admission


def test_generic_prepare_builds_actual_admission_with_file_byte_hash_and_fixed_facts(tmp_path):
    project = data(); before = deepcopy(project)
    path = tmp_path/'project-input.json'; path.write_text(json.dumps(project,indent=3),'utf8')
    record, admission = helper()(project, source_path=path)
    assert admission['status'] == 'ADMITTED_RESEARCH', admission
    assert admission['crs'] == 'EPSG:32748'
    assert len(admission['layers']['buildings']) == 1
    assert shape(admission['layers']['routing_surface_candidates'][0]['geometry']).area == pytest.approx(384.)
    assert admission['layers']['buildings'][0]['properties']['source_pbo_codes'] == ['PBO']
    assert admission['fixed_assets'][1]['geometry'] == project['original']['layers']['IMB'][0]['geometry']
    ref = record['layers']['design_scope'][0]['properties']['source_refs'][-1]
    assert ref['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert ref['hash_scope'] == 'FILE_BYTES'
    assert 'IMPORTED' in ref['provider']
    assert project == before


def test_generic_prepare_without_file_uses_explicit_inline_payload_hash_scope():
    record, admission = helper()(data())
    assert admission['status'] == 'ADMITTED_RESEARCH'
    ref = record['layers']['design_scope'][0]['properties']['source_refs'][-1]
    assert ref['hash_scope'] == 'CANONICAL_JSON_PAYLOAD'
    assert ref['path'].startswith('inline:')
    assert record['inline_sources'][ref['path']] == data()


def test_admitted_generic_surface_can_be_reused_by_actual_manual_revision_backend():
    from test_manual_surface_review import module
    record, admission = helper()(data())
    surface = admission['design_surfaces']
    backend = module()
    edit = dict(surfaces=backend._snapshot(surface),passages=backend._fc([], 'EPSG:32748'))
    revised = backend.build_manual_revision(surface,admission,edit,project_id='south-three',source_refs=record['source_refs'])
    assert revised['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE', revised['issues']
    assert revised['admission']['crs'] == 'EPSG:32748'


def test_generic_admission_keeps_unknown_excluded_and_blocks_inconsistent_owner():
    project = data()
    project['surfaces']['layers']['unknown_ground'] = [dict(properties={'CODE':'U'},geometry=mapping(box(500014,9000000,500016,9000010)))]
    _, admission = helper()(project)
    assert not shape(admission['layers']['routing_surface_candidates'][0]['geometry']).covers(Point(500015,9000005))
    project['original']['layers']['IMB'][0]['geometry'] = mapping(Point(500018,9000018))
    _, admission = helper()(project)
    assert admission['status'] == 'BLOCKED'
    assert 'OWNERSHIP_ENVELOPE_NOT_ADMITTED' in admission['blocking_reasons']


def test_generic_admission_rejects_blocked_input_and_source_file_mismatch(tmp_path):
    project = data(); path = tmp_path/'project-input.json'; path.write_text(json.dumps(project),'utf8')
    project['blocking_issues'] = ['MISSING_SOURCE_PBO']
    with pytest.raises(ValueError,match='BLOCKED'):
        helper()(project)
    project = data(); project['project_id'] = 'changed'
    with pytest.raises(ValueError,match='SOURCE.*MISMATCH'):
        helper()(project,source_path=path)
