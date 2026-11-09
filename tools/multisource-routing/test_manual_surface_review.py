from copy import deepcopy
import importlib.util
import json
from pathlib import Path

import pytest
from shapely.geometry import LineString, Point, box, mapping, shape
from shapely.ops import unary_union

REFS = [dict(path='immutable-facts.json', provider='TEST_FACTS', sha256='a'*64)]


def feature(code, geometry, **properties):
    return dict(type='Feature', geometry=mapping(geometry), properties=dict(CODE=code, **properties))


def fc(features):
    return dict(type='FeatureCollection', crs=dict(type='name', properties=dict(name='EPSG:32629')), features=features)


def fixture_documents():
    building = feature('B', box(8, 10, 12, 14), geometry_role='CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE',
        authorization='USER_ACCEPTED_RESEARCH_ASSUMPTION', ground_uncertainty='Research boundary.',
        reason='Existing interpreted building.', source_pbo_codes=['PBO'], source_refs=REFS,
        review_status='ACCEPTED_RESEARCH', ground_reference_status='UNCERTAIN_RESEARCH_ENVELOPE',
        field_verified=False, source_measurement_id='IMMUTABLE-MEASUREMENT-REFERENCE')
    scope = feature('SCOPE', box(0, 0, 20, 20), geometry_role='DESIGN_SCOPE', review_status='ACCEPTED_RESEARCH', source_refs=REFS)
    road = feature('R0', box(0, 2, 20, 8), geometry_role='ROAD_AREA', review_status='ACCEPTED_RESEARCH',
        ground_reference_status='INTERPRETED_NOT_SURVEYED', source_refs=REFS, motor_vehicle_guard=True)
    public = feature('PUBLIC', box(0, 0, 20, 20).difference(box(8, 10, 12, 14)),
        geometry_role='RESEARCH_ROUTING_SURFACE', review_status='ACCEPTED_RESEARCH',
        ground_reference_status='INTERPRETED_NOT_SURVEYED', source_refs=REFS)
    surface = dict(crs='EPSG:32629', layers=dict(buildings=[building], obstacles_static=[], roads=[road],
        design_scope=[scope], routing_surface_candidates=[public], unknown_ground=[]),
        routing_policy=dict(hard_obstacle_layers=['buildings', 'obstacles_static'], road_verge_m=1),
        private_fixed_indoor_evidence=[feature('INDOOR', LineString([(10, 11), (11, 13)]))])
    assets = [dict(layer='IMB', crs='EPSG:32629', properties=dict(CODE='B'), geometry=mapping(Point(10, 12))),
              dict(layer='BOITE', crs='EPSG:32629', properties=dict(CODE='PBO', TYPE='PBO'), geometry=mapping(Point(11, 13)))]
    admission = dict(project_id='TEST', crs='EPSG:32629', status='ADMITTED_RESEARCH',
        layers=deepcopy(surface['layers']), unknown_ground=[], fixed_assets=assets, blocking_reasons=[])
    return surface, admission


def make_manual_review_fixture(directory):
    """Small real-CLI/native-QGIS fixture; no inference or installed mutation."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    surface, admission = fixture_documents()
    for name, value in [('design-surfaces.json', surface), ('admission.json', admission)]:
        (directory/name).write_text(json.dumps(value, ensure_ascii=False, indent=2), 'utf8')
    return dict(project_id='TEST', input_directory=str(directory.resolve()))


def edits(building=None, passages=()):
    b = box(8, 10, 12, 14) if building is None else building
    road = box(0, 2, 20, 8)
    open_ground = box(0, 0, 20, 20).difference(b.union(road))
    return dict(surfaces=fc([feature('B', b, review_class='BUILDING', action='REPLACE', owner_code='B'),
        feature('R0', road, review_class='ROAD', action='REPLACE'),
        feature('OPEN0', open_ground, review_class='OPEN_GROUND', action='REPLACE')]), passages=fc(list(passages)))


def module():
    path = Path(__file__).with_name('manual_surface_review.py')
    assert path.exists(), 'manual research revision backend is missing'
    spec = importlib.util.spec_from_file_location('manual_review_tested', path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def build(edit=None):
    surface, admission = fixture_documents()
    return module().build_manual_revision(surface, admission, edit or edits(), project_id='TEST', source_refs=REFS)


def test_valid_snapshot_generates_new_ledger_and_fresh_admission_without_mutating_facts():
    surface, admission = fixture_documents()
    before = deepcopy((surface, admission))
    result = module().build_manual_revision(surface, admission, edits(box(7, 10, 12, 14)), project_id='TEST', source_refs=REFS)
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    assert result['solve_ready'] is False
    assert result['admission']['status'] == 'ADMITTED_RESEARCH'
    assert result['admission']['fixed_assets'] == admission['fixed_assets']
    assert result['design_surfaces']['private_fixed_indoor_evidence'] == surface['private_fixed_indoor_evidence']
    assert (surface, admission) == before
    assert result['ledger']['changed_building_codes'] == ['B']
    change = next(item for item in result['ledger']['surface_changes'] if item['CODE'] == 'B')
    assert change['before_area_m2'] == 16 and change['after_area_m2'] == 20
    assert change['before_geometry_sha256'] != change['after_geometry_sha256']
    assert result['design_surfaces']['layers']['buildings'][0]['properties']['source_measurement_id'] == 'IMMUTABLE-MEASUREMENT-REFERENCE'


def test_modified_building_must_cover_fixed_imb_and_be_single_connected():
    result = build(edits(box(1, 10, 5, 14)))
    assert result['status'] == 'INVALID_REVISION'
    assert any(i['CODE'] == 'B' and 'IMB' in i['message'] for i in result['issues'])
    result = build(edits(unary_union([box(8, 10, 12, 14), box(17, 17, 18, 18)])))
    assert any('SINGLE_CONNECTED' in i['message'] for i in result['issues'])


def test_snapshot_gap_or_class_overlap_is_invalid_and_never_returns_solve_documents():
    proposal = edits()
    proposal['surfaces']['features'][-1]['geometry'] = mapping(box(0, 0, 1, 1))
    result = build(proposal)
    assert result['status'] == 'INVALID_REVISION'
    assert 'design_surfaces' not in result and 'admission' not in result
    assert any('PARTITION' in i['message'] for i in result['issues'])


def test_edit_properties_cannot_claim_field_measurement_or_move_fixed_assets():
    proposal = edits()
    proposal['surfaces']['features'][0]['properties']['field_verified'] = True
    assert any('MEASUREMENT' in i['message'] for i in build(proposal)['issues'])


def test_public_add_line_is_candidate_only_and_road_parallel_line_is_rejected():
    normal = feature('ADD1', LineString([(3, 0), (3, 10)]), review_class='PASSAGE', action='ADD')
    result = build(edits(passages=[normal]))
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    assert result['passage_candidates'][0]['properties']['candidate_only'] is True
    parallel = feature('BADROAD', LineString([(1, 5), (18, 5)]), review_class='PASSAGE', action='ADD')
    assert any(i['CODE'] == 'BADROAD' and 'ROAD' in i['message'] for i in build(edits(passages=[parallel]))['issues'])


def test_add_cannot_pass_through_building_interior():
    line = feature('BADBUILDING', LineString([(1, 12), (19, 12)]), review_class='PASSAGE', action='ADD')
    result = build(edits(passages=[line]))
    assert any('BUILDING_INTERIOR' in i['message'] for i in result['issues'])


def test_block_forbids_crossing_and_use_without_creating_a_wide_obstacle_buffer():
    block = feature('BLOCK1', LineString([(2, 15), (6, 15)]), review_class='PASSAGE', action='BLOCK')
    result = build(edits(passages=[block]))
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    predicate = module().manual_edge_allowed
    assert not predicate(LineString([(4, 14), (4, 16)]), result['passage_blocks'])
    assert not predicate(LineString([(2, 15), (6, 15)]), result['passage_blocks'])
    assert predicate(LineString([(2, 15.01), (6, 15.01)]), result['passage_blocks'])


def test_add_block_conflict_is_located_by_code():
    add = feature('A', LineString([(2, 15), (6, 15)]), review_class='PASSAGE', action='ADD')
    block = feature('X', LineString([(4, 14), (4, 16)]), review_class='PASSAGE', action='BLOCK')
    assert any(i['CODE'] == 'A' and 'BLOCK' in i['message'] for i in build(edits(passages=[add, block]))['issues'])


def test_quota_counts_selected_physical_gates_not_alternative_candidate_segments():
    selected = [dict(portal_group='G1', portal_id='P1'), dict(portal_group='G1', portal_id='P1'), dict(portal_group='G1', portal_id='P2')]
    assert module().audit_manual_gate_quota(selected)['valid'] is True
    assert module().audit_manual_gate_quota(selected + [dict(portal_group='G1', portal_id='P3')], maximum_per_group=2)['valid'] is False


def test_export_uses_existing_public_ground_without_filling_legacy_unknown(tmp_path):
    request = make_manual_review_fixture(tmp_path/'base')
    surface, admission = fixture_documents()
    unknown = feature('UNKNOWN', box(15, 15, 20, 20))
    surface['layers']['routing_surface_candidates'][0]['geometry'] = mapping(shape(surface['layers']['routing_surface_candidates'][0]['geometry']).difference(shape(unknown['geometry'])))
    surface['layers']['unknown_ground'] = [unknown]
    admission['unknown_ground'] = [unknown]
    for name, value in [('design-surfaces.json', surface), ('admission.json', admission)]:
        (tmp_path/'base'/name).write_text(json.dumps(value), 'utf8')
    snapshot = module().export_review_snapshot(request['input_directory'])
    open_ground = unary_union([shape(f['geometry']) for f in snapshot['features'] if f['properties']['review_class'] == 'OPEN_GROUND'])
    assert not open_ground.covers(Point(18, 18))


def test_validated_revision_is_hash_pinned_and_reapplied_to_a_new_prepared_directory(tmp_path):
    request = make_manual_review_fixture(tmp_path/'base')
    paths = dict(surface_edits_file=str(tmp_path/'surface.geojson'), passage_edits_file=str(tmp_path/'passage.geojson'))
    module().apply_request(dict(request, action='EXPORT', **paths))
    validated = module().apply_request(dict(request, output_directory=str(tmp_path/'revision'), **paths))
    assert validated['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    applied = module().apply_request(dict(action='APPLY_VALIDATED', project_id='TEST',
        manual_revision_directory=str(tmp_path/'revision'), input_directory=request['input_directory'], output_directory=str(tmp_path/'new-prepared')))
    assert applied['status'] == 'APPLIED_VALIDATED_REVISION'
    assert (tmp_path/'new-prepared'/'admission.json').exists()
    (tmp_path/'revision'/'revision-surfaces.json').write_text('{}')
    failed = module().apply_request(dict(action='APPLY_VALIDATED', project_id='TEST',
        manual_revision_directory=str(tmp_path/'revision'), input_directory=request['input_directory'], output_directory=str(tmp_path/'bad-prepared')))
    assert failed['status'] == 'INVALID_REVISION'
    assert not (tmp_path/'bad-prepared'/'design-surfaces.json').exists()


def test_manifest_metadata_tamper_is_not_ignored_when_input_directory_is_explicit(tmp_path):
    request = make_manual_review_fixture(tmp_path/'base')
    paths = dict(surface_edits_file=str(tmp_path/'surface.geojson'), passage_edits_file=str(tmp_path/'passage.geojson'))
    module().apply_request(dict(request, action='EXPORT', **paths))
    module().apply_request(dict(request, output_directory=str(tmp_path/'revision'), **paths))
    path = tmp_path/'revision/revision-manifest.json'
    manifest = json.loads(path.read_text('utf8'))
    manifest['base_directory'] = 'untrusted-altered-directory'
    path.write_text(json.dumps(manifest), 'utf8')
    result = module().apply_request(dict(action='APPLY_VALIDATED', project_id='TEST', manual_revision_directory=str(path.parent),
        input_directory=request['input_directory'], output_directory=str(tmp_path/'new')))
    assert result['status'] == 'INVALID_REVISION'
    assert not (tmp_path/'new/design-surfaces.json').exists()


def test_unresolved_upstream_fact_block_cannot_be_cleared_by_weaker_fresh_admission():
    surface, admission = fixture_documents()
    admission.update(status='BLOCKED', blocking_reasons=['SOURCE_MEASUREMENT_PENDING'])
    result = module().build_manual_revision(surface, admission, edits(), project_id='TEST', source_refs=REFS)
    assert result['status'] == 'INVALID_REVISION'
    assert any('SOURCE_MEASUREMENT_PENDING' in i['message'] for i in result['issues'])


def test_exact_shared_boundary_add_is_candidate_with_group_quota_metadata():
    surface, admission = fixture_documents()
    other = deepcopy(surface['layers']['buildings'][0])
    other['properties'].update(CODE='B2', source_pbo_codes=[])
    other['geometry'] = mapping(box(12, 10, 16, 14))
    surface['layers']['buildings'].append(other)
    admission['fixed_assets'].append(dict(layer='IMB', crs='EPSG:32629', properties=dict(CODE='B2'), geometry=mapping(Point(14, 12))))
    proposal = edits(passages=[feature('GATE', LineString([(12, 10), (12, 14)]), review_class='PASSAGE', action='ADD', group_id='G1')])
    proposal['surfaces']['features'].append(feature('B2', box(12, 10, 16, 14), review_class='BUILDING', action='REPLACE', owner_code='B2'))
    proposal['surfaces']['features'][2]['geometry'] = mapping(shape(proposal['surfaces']['features'][2]['geometry']).difference(box(12, 10, 16, 14)))
    result = module().build_manual_revision(surface, admission, proposal, project_id='TEST', source_refs=REFS)
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    gate = result['passage_candidates'][0]['properties']['manual_shared_boundary_candidates'][0]
    assert gate['group_id'] == 'G1' and gate['owners'] == ['B', 'B2']
    assert result['passage_candidates'][0]['properties']['requires_final_quota_audit'] is True


def test_new_other_roof_also_requires_one_connected_building_face():
    proposal = edits()
    geometry = unary_union([box(1, 15, 2, 16), box(4, 17, 5, 18)])
    proposal['surfaces']['features'].append(feature('NEW_OTHER', geometry, review_class='BUILDING', action='REPLACE', owner_code='', subtype='OTHER_ROOF'))
    proposal['surfaces']['features'][2]['geometry'] = mapping(shape(proposal['surfaces']['features'][2]['geometry']).difference(geometry))
    result = build(proposal)
    assert result['status'] == 'INVALID_REVISION'
    assert any('SINGLE_CONNECTED' in issue['message'] for issue in result['issues'])


def test_legacy_positive_only_public_snapshot_is_noop_without_implicitly_filling_a_mask_gap(tmp_path):
    request = make_manual_review_fixture(tmp_path/'base')
    path = tmp_path/'base/design-surfaces.json'
    surface = json.loads(path.read_text('utf8'))
    gap = box(0, 15, 5, 20)
    surface['layers']['routing_surface_candidates'][0]['geometry'] = mapping(shape(surface['layers']['routing_surface_candidates'][0]['geometry']).difference(gap))
    path.write_text(json.dumps(surface), 'utf8')
    snapshot = module().export_review_snapshot(request['input_directory'])
    _, admission = fixture_documents()
    result = module().build_manual_revision(surface, admission, dict(surfaces=snapshot, passages=fc([])), project_id='TEST', source_refs=REFS)
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    public = unary_union([shape(f['geometry']) for f in result['design_surfaces']['layers']['routing_surface_candidates']])
    assert not public.covers(Point(2, 18))


def test_saved_revision_refs_point_to_immutable_snapshot_not_mutable_editor_staging(tmp_path):
    request = make_manual_review_fixture(tmp_path/'base')
    paths = dict(surface_edits_file=str(tmp_path/'surface.geojson'), passage_edits_file=str(tmp_path/'passage.geojson'))
    module().apply_request(dict(request, action='EXPORT', **paths))
    revision = tmp_path/'revision'
    result = module().apply_request(dict(request, output_directory=str(revision), **paths))
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    manifest = json.loads((revision/'revision-manifest.json').read_text('utf8'))
    refs = [ref for ref in manifest['source_refs'] if ref['provider'].startswith('USER_MANUAL')]
    assert refs and all(Path(ref['path']).resolve().is_relative_to(revision.resolve()) for ref in refs)


def test_micrometre_scope_edge_roundoff_is_numeric_but_internal_partition_gap_is_not():
    proposal = edits()
    geometry = shape(proposal['surfaces']['features'][2]['geometry'])
    proposal['surfaces']['features'][2]['geometry'] = mapping(geometry.difference(box(0, 19.999999, 20, 20)))
    result = build(proposal)
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    assert result['ledger']['numeric_boundary_partition_sliver_area_m2'] > 0
    proposal = edits()
    proposal['surfaces']['features'][2]['geometry'] = mapping(geometry.difference(box(0, 15, 20, 15.000001)))
    assert build(proposal)['status'] == 'INVALID_REVISION'


def paired_pending_documents(repaired=False):
    surface, admission = fixture_documents()
    surface['layers']['buildings'][0]['geometry'] = mapping(box(8, 10, 10.8, 14))
    other = deepcopy(surface['layers']['buildings'][0])
    other['geometry'] = mapping(box(10.8, 10, 16, 14))
    other['properties'].update(CODE='B2', source_pbo_codes=[])
    surface['layers']['buildings'].append(other)
    surface['routing_policy']['fixed_entry_endpoint_exceptions'] = [dict(owner='B', foreign_building='B2',
        source_pbo_code='PBO', target=mapping(Point(11, 13)), max_depth_m=.05, authorization='USER_CONFIRMED')]
    admission['fixed_assets'].append(dict(layer='IMB', crs='EPSG:32629', properties=dict(CODE='B2'), geometry=mapping(Point(14, 12))))
    admission.update(status='BLOCKED', blocking_reasons=['FIXED_ENDPOINT_FOREIGN_DEPTH_REVIEW_REQUIRED'])
    left = box(8, 10, 11.2 if repaired else 10.8, 14)
    right = box(11.2 if repaired else 10.8, 10, 16, 14)
    proposal = edits(left)
    proposal['surfaces']['features'].append(feature('B2', right, review_class='BUILDING', action='REPLACE', owner_code='B2'))
    proposal['surfaces']['features'][2]['geometry'] = mapping(box(0, 0, 20, 20).difference(left.union(right).union(box(0, 2, 20, 8))))
    return surface, admission, proposal


def test_manual_geometry_repair_can_clear_rechecked_mechanical_block_without_moving_points():
    surface, admission, proposal = paired_pending_documents(repaired=True)
    result = module().build_manual_revision(surface, admission, proposal, project_id='TEST', source_refs=REFS)
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    assert result['admission']['fixed_assets'] == admission['fixed_assets']
    assert 'FIXED_ENDPOINT_FOREIGN_DEPTH_REVIEW_REQUIRED' in result['ledger']['mechanical_upstream_revalidated']


def test_blocked_base_depth_is_not_grandfathered_by_a_noop_manual_snapshot():
    surface, admission, proposal = paired_pending_documents()
    result = module().build_manual_revision(surface, admission, proposal, project_id='TEST', source_refs=REFS)
    assert result['status'] == 'INVALID_REVISION'
    assert any(issue['CODE'] == 'B2' and 'FOREIGN_FIXED_PBO_DEPTH' in issue['message'] for issue in result['issues'])


def test_explicit_pending_preview_is_hash_pinned_and_never_substitutes_immutable_baseline(tmp_path):
    request = make_manual_review_fixture(tmp_path/'base')
    main, admission = fixture_documents()
    preview = deepcopy(main)
    main['layers']['routing_surface_candidates'] = []
    main['surface_admission_status'] = 'BLOCKED'
    admission.update(status='BLOCKED', blocking_reasons=['OWNERSHIP_ENVELOPE_NOT_ADMITTED'])
    for name, value in [('design-surfaces.json', main), ('admission.json', admission), ('design-surfaces-review-required.json', preview)]:
        (tmp_path/'base'/name).write_text(json.dumps(value), 'utf8')
    path = tmp_path/'base/design-surfaces-review-required.json'
    from hashlib import sha256
    pin = dict(pending_preview_file=str(path), pending_preview_sha256=sha256(path.read_bytes()).hexdigest())
    paths = dict(surface_edits_file=str(tmp_path/'surface.json'), passage_edits_file=str(tmp_path/'passages.json'))
    exported = module().apply_request(dict(request, action='EXPORT', **paths, **pin))
    assert exported['status'] == 'EXPORTED'
    assert any(f['properties']['review_class']=='OPEN_GROUND' for f in json.loads(Path(paths['surface_edits_file']).read_text('utf8'))['features'])
    result = module().apply_request(dict(request, output_directory=str(tmp_path/'revision'), **paths, **pin))
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    manifest = json.loads((tmp_path/'revision/revision-manifest.json').read_text('utf8'))
    assert manifest['pending_preview_pin']['sha256'] == pin['pending_preview_sha256']
    applied=module().apply_request(dict(action='APPLY_VALIDATED',project_id='TEST',
        output_directory=str(tmp_path/'applied'),manual_revision_directory=str(tmp_path/'revision')))
    assert applied['status']=='APPLIED_VALIDATED_REVISION'
    assert not (tmp_path/'applied/design-surfaces-review-required.json').exists()
    assert json.loads((tmp_path/'applied/design-surfaces.json').read_text('utf8'))['manual_revision']['revision_id']==result['revision_id']
    path.write_text('{}')
    failed = module().apply_request(dict(action='APPLY_VALIDATED', project_id='TEST', input_directory=request['input_directory'],
        output_directory=str(tmp_path/'new'), manual_revision_directory=str(tmp_path/'revision')))
    assert failed['status'] == 'INVALID_REVISION'


def test_manual_payload_cannot_mark_a_shared_gate_internal_to_bypass_quota():
    surface, admission, proposal = paired_pending_documents(repaired=True)
    proposal['passages'] = fc([feature('GATE', LineString([(11.2, 10), (11.2, 14)]),
        review_class='PASSAGE', action='ADD', group_id='G1', quota_role='INTERNAL_SHARED_BOUNDARY',
        portal_id='FORGED', portal_group='G1', source_id='FORGED_AUTHORIZATION')])
    result = module().build_manual_revision(surface, admission, proposal, project_id='TEST', source_refs=REFS)
    assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    props = result['passage_candidates'][0]['properties']
    assert 'source_id' not in props and 'portal_id' not in props
    assert module().audit_manual_gate_quota([props])['counts'] == {'G1': 1}


RESEARCH_GEOMETRY_PENDING = [
    'DRAFT_REQUIRES_USER_BOUNDARY_ACCEPTANCE',
    'IMB_GROUND_BASELINE_REVIEW_REQUIRED',
    'NEW_FACADE_OUTER_JOINT_IMAGE_REVIEW_REQUIRED',
    'PLAN_0008_0009_NEW_GROUND_FRONTAGE_OUTER_JOINT_REVIEW_REQUIRED',
]


@pytest.mark.parametrize('reason', RESEARCH_GEOMETRY_PENDING)
def test_explicit_manual_research_acceptance_can_replace_only_named_geometry_evidence(reason):
    surface, admission = fixture_documents()
    admission.update(status='BLOCKED', blocking_reasons=[reason])
    backend = module()
    ordinary = backend.build_manual_revision(surface, admission, edits(), project_id='TEST', source_refs=REFS)
    assert ordinary['status'] == 'INVALID_REVISION'
    accepted = backend.build_manual_revision(surface, admission, edits(), project_id='TEST', source_refs=REFS,
        accepted_manual_research_geometry=True, review_note='User accepts this unmeasured working geometry for manual revision.')
    assert accepted['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    assert accepted['ledger']['research_geometry_pending_replaced'] == [reason]
    assert accepted['ledger']['manual_research_geometry_acceptance']['accepted_manual_research_geometry'] is True
    building = accepted['design_surfaces']['layers']['buildings'][0]['properties']
    assert building['field_verified'] is False and building['HUMAN_REVIEWED'] is False
    assert any(ref['provider'] == 'USER_ACCEPTED_MANUAL_RESEARCH_GEOMETRY' for ref in building['source_refs'])
    assert accepted['admission']['fixed_assets'] == admission['fixed_assets']


@pytest.mark.parametrize('reason', ['ACCESS_PERMISSION_NOT_GRANTED', 'CONSTRUCTION_PERMISSION_REQUIRED',
    'SOURCE_MEASUREMENT_PENDING', 'UNKNOWN_RESEARCH_GEOMETRY_REVIEW_REQUIRED'])
def test_manual_acceptance_never_replaces_unlisted_or_permission_blocks(reason):
    surface, admission = fixture_documents()
    admission.update(status='BLOCKED', blocking_reasons=[reason, RESEARCH_GEOMETRY_PENDING[0]])
    result = module().build_manual_revision(surface, admission, edits(), project_id='TEST', source_refs=REFS,
        accepted_manual_research_geometry=True, review_note='Explicit research boundary acceptance')
    assert result['status'] == 'INVALID_REVISION'
    assert any(reason in issue['message'] for issue in result['issues'])


@pytest.mark.parametrize('flag,note', [(True, ''), (True, '  '), ('true', 'clicked'), (1, 'clicked')])
def test_manual_research_acceptance_requires_real_boolean_and_nonempty_note(flag, note):
    surface, admission = fixture_documents()
    result = module().build_manual_revision(surface, admission, edits(), project_id='TEST', source_refs=REFS,
        accepted_manual_research_geometry=flag, review_note=note)
    assert result['status'] == 'INVALID_REVISION'
    assert any('MANUAL_RESEARCH' in issue['message'] for issue in result['issues'])


def test_manual_research_acceptance_does_not_waive_geometry_or_road_rules():
    backend = module()
    surface, admission, proposal = paired_pending_documents()
    admission['blocking_reasons'].append(RESEARCH_GEOMETRY_PENDING[0])
    result = backend.build_manual_revision(surface, admission, proposal, project_id='TEST', source_refs=REFS,
        accepted_manual_research_geometry=True, review_note='Research only')
    assert result['status'] == 'INVALID_REVISION'
    assert any('FOREIGN_FIXED_PBO_DEPTH' in issue['message'] for issue in result['issues'])
    surface, admission = fixture_documents()
    line = feature('PARALLEL', LineString([(1, 5), (18, 5)]), review_class='PASSAGE', action='ADD')
    result = backend.build_manual_revision(surface, admission, edits(passages=[line]), project_id='TEST', source_refs=REFS,
        accepted_manual_research_geometry=True, review_note='Research only')
    assert any('ROAD_RULE' in issue['message'] for issue in result['issues'])


def test_manual_research_choice_is_pinned_and_apply_cannot_flip_it(tmp_path):
    request = make_manual_review_fixture(tmp_path/'base')
    path = tmp_path/'base/admission.json'
    admission = json.loads(path.read_text('utf8'))
    admission.update(status='BLOCKED', blocking_reasons=RESEARCH_GEOMETRY_PENDING)
    path.write_text(json.dumps(admission), 'utf8')
    paths = dict(surface_edits_file=str(tmp_path/'surface.json'), passage_edits_file=str(tmp_path/'passages.json'))
    backend = module()
    backend.apply_request(dict(request, action='EXPORT', **paths))
    choice = dict(accepted_manual_research_geometry=True, review_note='I accept the research boundary for manual editing.')
    validated = backend.apply_request(dict(request, output_directory=str(tmp_path/'revision'), **paths, **choice))
    assert validated['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
    manifest = json.loads((tmp_path/'revision/revision-manifest.json').read_text('utf8'))
    assert manifest['manual_research_geometry_acceptance'] == choice
    assert 'manual-research-geometry-choice.json' in manifest['files_sha256']
    proof = json.loads((tmp_path/'revision/revision-proof.json').read_text('utf8'))
    assert proof['manual_research_geometry_acceptance'] == choice
    apply = dict(action='APPLY_VALIDATED', manual_revision_directory=str(tmp_path/'revision'))
    denied = backend.apply_request(dict(apply, output_directory=str(tmp_path/'denied'), accepted_manual_research_geometry=False))
    assert denied['status'] == 'INVALID_REVISION'
    applied = backend.apply_request(dict(apply, output_directory=str(tmp_path/'new')))
    assert applied['status'] == 'APPLIED_VALIDATED_REVISION'
    assert applied['manual_research_geometry_acceptance'] == choice
    saved = json.loads((tmp_path/'new/design-surfaces.json').read_text('utf8'))
    assert saved['manual_revision']['manual_research_geometry_acceptance'] == choice
    (tmp_path/'revision/manual-research-geometry-choice.json').write_text('{}', 'utf8')
    tampered = backend.apply_request(dict(apply, output_directory=str(tmp_path/'tampered')))
    assert tampered['status'] == 'INVALID_REVISION'


def test_draft_mechanical_counts_are_rechecked_after_edits_not_inherited_forever():
    backend = module()
    for repaired in (False, True):
        surface, admission, proposal = paired_pending_documents(repaired=repaired)
        admission.update(status='BLOCKED', blocking_reasons=['OWNERSHIP_ENVELOPE_NOT_ADMITTED',
            'DRAFT_IMB_NOT_COVERED', 'DRAFT_FIXED_PBO_FOREIGN_FACE_REVIEW',
            'DRAFT_REQUIRES_USER_BOUNDARY_ACCEPTANCE'])
        result = backend.build_manual_revision(surface, admission, proposal, project_id='TEST', source_refs=REFS,
            accepted_manual_research_geometry=True, review_note='User accepts manually revised research draft.')
        if not repaired:
            assert result['status'] == 'INVALID_REVISION'
            assert any('FOREIGN_FIXED_PBO_DEPTH' in issue['message'] for issue in result['issues'])
        else:
            assert result['status'] == 'VALIDATED_REVISION_AWAITING_PREPARE'
            assert set(result['ledger']['mechanical_upstream_revalidated']) == {
                'OWNERSHIP_ENVELOPE_NOT_ADMITTED', 'DRAFT_IMB_NOT_COVERED', 'DRAFT_FIXED_PBO_FOREIGN_FACE_REVIEW'}
            assert result['ledger']['research_geometry_pending_replaced'] == ['DRAFT_REQUIRES_USER_BOUNDARY_ACCEPTANCE']


def test_manual_surface_revision_preserves_real_cap_and_ledger_uses_it():
    for cap in (2,3):
        surface,admission=fixture_documents()
        surface['routing_policy']['maximum_shared_boundary_entries_per_group']=cap
        result=module().build_manual_revision(surface,admission,edits(),project_id='Plan',source_refs=REFS)
        assert result['status']=='VALIDATED_REVISION_AWAITING_PREPARE'
        assert result['ledger']['all_candidates_if_selected_quota']['maximum_per_group']==cap
        assert result['design_surfaces']['routing_policy']['maximum_shared_boundary_entries_per_group']==cap


def test_manual_default_three_rejects_four_and_preserves_internal_opening_exemptions():
    selected=[dict(portal_group='G',portal_id=str(i)) for i in [0,0,1,2]]
    audit=module().audit_manual_gate_quota(selected)
    assert audit['valid'] and audit['counts']=={'G':3}
    assert not module().audit_manual_gate_quota(selected+[dict(portal_group='G',portal_id='fourth')])['valid']
    selected += [dict(manual_shared_boundary_candidates=[dict(group_id='G',physical_entry_id='inner',quota_role='INTERNAL_SHARED_BOUNDARY'),dict(group_id='G',physical_entry_id='open',quota_role='VISIBLE_PUBLIC_OPENING')])]
    assert module().audit_manual_gate_quota(selected)['counts']=={'G':3}


def test_manual_add_cannot_override_disabled_actual_shared_wall_but_true_still_requires_proof():
    for enabled in (False,True):
        surface,admission,proposal=paired_pending_documents(repaired=True)
        surface['routing_policy']['allow_shared_boundary_entry']=enabled
        proposal['passages']=fc([feature('GATE',LineString([(11.2,10),(11.2,14)]),review_class='PASSAGE',action='ADD',group_id='G1')])
        result=module().build_manual_revision(surface,admission,proposal,project_id='Plan',source_refs=REFS)
        if enabled:assert result['status']=='VALIDATED_REVISION_AWAITING_PREPARE'
        else:
            assert result['status']=='INVALID_REVISION'
            assert any('SHARED_BOUNDARY_ENTRY_DISABLED' in issue['message'] for issue in result['issues'])


def test_apply_cannot_change_frozen_shared_entry_option(tmp_path):
    request=make_manual_review_fixture(tmp_path/'base')
    paths=dict(surface_edits_file=str(tmp_path/'surface.json'),passage_edits_file=str(tmp_path/'passages.json'))
    backend=module();backend.apply_request(dict(request,action='EXPORT',**paths))
    assert backend.apply_request(dict(request,output_directory=str(tmp_path/'revision'),**paths))['status']=='VALIDATED_REVISION_AWAITING_PREPARE'
    failed=backend.apply_request(dict(action='APPLY_VALIDATED',manual_revision_directory=str(tmp_path/'revision'),output_directory=str(tmp_path/'bad'),allow_shared_boundary_entry=False))
    assert failed['status']=='INVALID_REVISION' and any('FROZEN' in issue['message'] for issue in failed['issues'])


def test_manual_eja_freezes_disabled_option_consistently_in_all_output_documents():
    surface,admission=fixture_documents()
    result=module().build_manual_revision(surface,admission,edits(),project_id='EJA02',source_refs=REFS)
    assert result['status']=='VALIDATED_REVISION_AWAITING_PREPARE'
    for name in ('design_surfaces','admission','admission_record'):
        assert result[name]['routing_policy']['allow_shared_boundary_entry'] is False
