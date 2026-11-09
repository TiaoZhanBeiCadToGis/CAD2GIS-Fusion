from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
import json
import shutil
import subprocess

import pytest
from shapely.geometry import LineString, Point, Polygon, box, mapping, shape
from shapely.ops import unary_union


def module():
    path = Path(__file__).with_name('three_class_surfaces.py')
    assert path.exists(), 'three-class OSM research surface implementation is missing'
    spec = importlib.util.spec_from_file_location('three_class_tested', path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def feature(code, geometry, **attrs):
    return dict(type='Feature', geometry=mapping(geometry), properties=dict(CODE=code, **attrs))


def union(features):
    return unary_union([shape(f['geometry']) for f in features])


def inputs():
    layers = dict(design_scope=[feature('AOI', box(0, 0, 100, 100))],
                  buildings=[feature('OWNER', box(40, 40, 50, 60), owner='OWNER')],
                  obstacles_static=[feature('OTHER-REAL-ROOF', box(80, 80, 90, 90))],
                  roads=[feature('OLD-WIDE-ACCESS', box(0, 10, 100, 30))],
                  routing_surface_candidates=[feature('OLD-PUBLIC', box(0, 0, 100, 40))],
                  unknown_ground=[feature('OLD-UNKNOWN', box(0, 60, 100, 100))])
    design = dict(crs='EPSG:32629', layers=deepcopy(layers), routing_policy=dict(hard_obstacle_layers=['buildings', 'obstacles_static'],
                  unconfirmed_ground='EXCLUDE', road_verge_m=1), private_fixed_indoor_evidence=[feature('INDOOR', LineString([(41, 41), (44, 45)]))])
    admission = dict(crs='EPSG:32629', status='ADMITTED_RESEARCH', layers=deepcopy(layers),
                     unknown_ground=deepcopy(layers['unknown_ground']), fixed_assets=[dict(layer='BOITE', geometry=mapping(Point(43, 45)), properties=dict(CODE='PBO'))],
                     blocking_reasons=[], fixed_asset_reviews=[])
    roads = [feature('OSM1', LineString([(0, 20), (100, 20)]), osm_id='1', highway='residential'),
             feature('OSM2', LineString([(20, 20), (20, 90)]), osm_id='2', highway='residential')]
    return design, admission, roads


def build(roads=None, **kwargs):
    design, admission, default_roads = inputs()
    return module().rebuild_three_class_surfaces(design, admission, roads if roads is not None else default_roads,
                                                 accepted_research_assumptions=True, **kwargs)


def test_osm_replaces_old_wide_guard_and_fills_previously_unclassified_local_road():
    result = build()
    road = union(result['design_surfaces']['layers']['roads'])
    assert road.covers(Point(20, 80))
    assert not road.covers(Point(60, 28))
    assert road.intersection(box(55, 0, 65, 40)).area == pytest.approx(50)


def test_blocked_research_preview_keeps_rejected_buildings_visible(monkeypatch):
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'project'))
    import cad2gis.design.multisource_surface_contract as contract
    result=build();original=deepcopy(result['design_surfaces']['layers']['buildings'])
    def reject(*args,**kwargs):
        return dict(status='BLOCKED',blocking_reasons=['OWNERSHIP_FIXED_POINT_INCONSISTENT'],
            pending=['OWNER'],layers=dict(buildings=[],roads=[],routing_surface_candidates=[]))
    monkeypatch.setattr(contract,'build_surface_admission',reject)
    value=module().admit_three_class_result(result,project_id='Plan')
    assert value['admission']['status']=='BLOCKED'
    assert value['design_surfaces']['layers']['buildings']==original
    assert value['report']['preview_rejected_buildings_retained'] is True
    assert result['report']['old_road_removed_m2'] > 1000
    assert result['report']['new_road_added_m2'] > 200


def test_three_classes_exactly_partition_scope_and_unknown_is_open_research_evidence():
    result = build()
    classes = {key: union(values) for key, values in result['class_layers'].items()}
    assert set(classes) == {'buildings', 'roads', 'open_ground'}
    assert unary_union(list(classes.values())).symmetric_difference(box(0, 0, 100, 100)).area < 1e-7
    assert all(a.intersection(b).area < 1e-7 for i, a in enumerate(classes.values()) for b in list(classes.values())[i+1:])
    assert classes['open_ground'].covers(Point(60, 80))
    assert result['admission']['unknown_ground'] == []
    assert result['design_surfaces']['layers']['unknown_ground'] == []
    assert result['design_surfaces']['three_class_review']['unknown_ground_evidence']


def test_building_static_fixed_and_indoor_features_are_preserved_without_input_mutation():
    design, admission, roads = inputs()
    before = deepcopy((design, admission, roads))
    result = module().rebuild_three_class_surfaces(design, admission, roads, accepted_research_assumptions=True)
    assert (design, admission, roads) == before
    for key in ['buildings', 'obstacles_static']:
        assert result['design_surfaces']['layers'][key] == design['layers'][key]
    assert result['admission']['fixed_assets'] == admission['fixed_assets']
    assert result['design_surfaces']['private_fixed_indoor_evidence'] == design['private_fixed_indoor_evidence']
    assert result['design_surfaces']['routing_policy']['road_verge_m'] == 1


def test_explicit_width_overrides_lanes_and_configurable_defaults():
    road = feature('WIDTH', LineString([(10, 10), (90, 10)]), highway='service', width='3 m', lanes='2')
    result = build([road])
    row = result['report']['roads'][0]
    assert row['base_width_m'] == 3
    assert row['proxy_total_width_m'] == 3.5
    assert row['width_basis'] == 'OSM_WIDTH_TAG'
    assert row['width_surveyed'] is False


def test_lanes_and_class_default_parameters_are_explicit_research_proxies():
    roads = [feature('LANES', LineString([(10, 10), (90, 10)]), highway='primary', lanes='2'),
             feature('DEFAULT', LineString([(10, 30), (90, 30)]), highway='residential')]
    result = build(roads, config=dict(margin_each_side_m=.1, class_widths_m=dict(residential=4)))
    assert [(r['base_width_m'], r['proxy_total_width_m']) for r in result['report']['roads']] == [(6.5, 6.7), (4, 4.2)]
    assert result['report']['centerline_width_is_research_proxy_not_measurement'] is True


def test_nonmotor_osm_white_paths_are_road_class_without_motor_vehicle_guard():
    roads = [feature('FOOT', LineString([(10, 50), (90, 50)]), highway='footway'),
             feature('AISLE', LineString([(10, 70), (90, 70)]), highway='service', service='parking_aisle')]
    result = build(roads)
    assert union(result['class_layers']['roads']).covers(Point(20, 50))
    assert not union(result['design_surfaces']['layers']['roads']).covers(Point(20, 50))
    assert union(result['design_surfaces']['layers']['roads']).covers(Point(20, 70))
    assert result['report']['roads'][0]['motor_vehicle_guard'] is False
    assert result['report']['roads'][1]['base_width_m'] == 2.5


def test_real_roofs_clip_roads_without_inventing_a_connection_through_buildings():
    result = build([feature('CROSS', LineString([(10, 50), (90, 50)]), highway='residential')])
    road = union(result['class_layers']['roads'])
    assert road.intersection(box(40, 40, 50, 60)).area == 0
    assert not road.covers(Point(45, 50))
    assert result['report']['roads'][0]['axis_blocked_by_building_m'] == pytest.approx(10)


def test_round_junctions_turning_ends_and_roundabout_island_are_preserved():
    roads = [feature('X', LineString([(10, 20), (50, 20)]), highway='service'),
             feature('Y', LineString([(30, 20), (30, 40)]), highway='service'),
             feature('RING', LineString([(70, 40), (80, 50), (70, 60), (60, 50), (70, 40)]), highway='residential', junction='roundabout')]
    result = build(roads)
    road = union(result['class_layers']['roads'])
    assert road.covers(Point(30, 20)) and road.covers(Point(50.5, 20))
    assert not road.covers(Point(70, 50))
    assert result['report']['unblocked_axis_missing_total_m'] == pytest.approx(0)


def test_osm_area_highway_is_used_but_a_parking_area_is_not_promoted():
    roads = [feature('AREA', box(10, 10, 20, 20), highway='pedestrian', area='yes'),
             feature('PARKING', box(60, 60, 90, 90), amenity='parking')]
    result = build(roads)
    assert union(result['class_layers']['roads']).covers(Point(15, 15))
    assert not union(result['class_layers']['roads']).covers(Point(70, 70))
    assert result['report']['unsupported_osm_features'][0]['CODE'] == 'PARKING'


def test_unrelated_admission_block_is_not_cleared_by_three_class_reclassification():
    design, admission, roads = inputs()
    admission.update(status='BLOCKED', blocking_reasons=['FOREIGN_SOURCE_OWNER_CONFLICT'])
    result = module().rebuild_three_class_surfaces(design, admission, roads, accepted_research_assumptions=True)
    assert result['admission']['status'] == 'BLOCKED'
    assert result['admission']['blocking_reasons'] == ['FOREIGN_SOURCE_OWNER_CONFLICT']


def test_reclassification_requires_explicit_three_class_research_authorization():
    design, admission, roads = inputs()
    with pytest.raises(ValueError, match='EXPLICIT_THREE_CLASS_RESEARCH_AUTHORIZATION_REQUIRED'):
        module().rebuild_three_class_surfaces(design, admission, roads)


def test_new_road_and_public_features_can_pass_the_existing_fresh_surface_contract():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'project'))
    from cad2gis.design.multisource_surface_contract import build_surface_admission
    refs = [dict(path='cached-osm.geojson', provider='OpenStreetMap', sha256='a'*64)]
    result = build(source_refs=refs)
    scope = feature('AOI', box(0, 0, 100, 100), geometry_role='DESIGN_SCOPE',
                    review_status='ACCEPTED_RESEARCH', source_refs=refs)
    record = dict(crs='EPSG:32629', layers=dict(design_scope=[scope],
        roads_ground_research=result['design_surfaces']['layers']['roads'],
        routing_surface_candidates=result['design_surfaces']['layers']['routing_surface_candidates']))
    fresh = build_surface_admission(record, project_id='TEST', fixed_assets=[], accepted_research_assumptions=True)
    assert fresh['status'] == 'ADMITTED_RESEARCH'
    assert fresh['layers']['roads']
    assert not any(entry['feature_id'] == 'THREE_CLASS_RESEARCH_PUBLIC' for entry in fresh['pending'])


def test_cli_writes_actual_fresh_admission_provenance_instead_of_reusing_old_proof(tmp_path):
    design, admission, roads = inputs()
    refs = [dict(path='original-facts.json', provider='SYNTHETIC_SOURCE', sha256='a'*64)]
    design['layers']['buildings'] = []
    design['layers']['obstacles_static'] = []
    design['layers']['design_scope'][0]['properties'].update(
        geometry_role='DESIGN_SCOPE', review_status='ACCEPTED_RESEARCH', source_refs=refs)
    admission['fixed_assets'] = []
    baseline = tmp_path / 'baseline'
    baseline.mkdir()
    for name, value in [('design-surfaces.json', design), ('admission.json', admission)]:
        (baseline/name).write_text(json.dumps(value), 'utf8')
    osm = tmp_path/'osm.geojson'
    osm.write_text(json.dumps(dict(crs='EPSG:32629', features=roads)), 'utf8')
    output = tmp_path/'new-prepared'
    module().apply_request(dict(project_id='TEST', baseline_directory=str(baseline),
        output_directory=str(output), osm_roads_file=str(osm), accepted_research_assumptions=True))
    saved = json.loads((output/'admission.json').read_text('utf8'))
    assert saved['status'] == 'ADMITTED_RESEARCH'
    assert any(p['feature_id'] == 'THREE_CLASS_RESEARCH_PUBLIC' and p['admitted'] for p in saved['provenance'])
    assert saved['three_class_review']['fresh_surface_admission_status'] == 'ADMITTED_RESEARCH'


def test_legacy_unknown_aliases_cannot_silently_reexclude_other_land_in_solver_adapter():
    design, admission, roads = inputs()
    alias = [feature('OLD-UNCONFIRMED', box(0, 30, 100, 40))]
    design['layers']['unconfirmed_ground'] = deepcopy(alias)
    design['unknown_ground'] = deepcopy(alias)
    admission['layers']['unconfirmed_ground'] = deepcopy(alias)
    result = module().rebuild_three_class_surfaces(design, admission, roads, accepted_research_assumptions=True)
    assert result['design_surfaces']['layers']['unconfirmed_ground'] == []
    assert result['design_surfaces']['unknown_ground'] == []
    assert result['admission']['layers']['unconfirmed_ground'] == []
    assert result['design_surfaces']['three_class_review']['legacy_unknown_alias_evidence']


def test_portable_cli_finds_adjacent_cold_runtime_contract_without_repository_pythonpath(tmp_path):
    runtime = tmp_path/'cold_runtime'
    script = runtime/'multisource_runtime/three_class_surfaces.py'
    contract = runtime/'cad2gis/design/multisource_surface_contract.py'
    script.parent.mkdir(parents=True)
    contract.parent.mkdir(parents=True)
    shutil.copy2(Path(__file__).with_name('three_class_surfaces.py'), script)
    shutil.copy2(Path(__file__).with_name('shared_entry_policy.py'), script.with_name('shared_entry_policy.py'))
    shutil.copy2(Path(__file__).resolve().parents[2]/'project/cad2gis/design/multisource_surface_contract.py', contract)
    (runtime/'cad2gis/__init__.py').write_text('')
    (runtime/'cad2gis/design/__init__.py').write_text('')
    design, admission, roads = inputs()
    design['layers']['buildings'] = []
    design['layers']['obstacles_static'] = []
    design['layers']['design_scope'][0]['properties'].update(geometry_role='DESIGN_SCOPE',
        review_status='ACCEPTED_RESEARCH', source_refs=[dict(path='facts.json', provider='SYNTHETIC', sha256='a'*64)])
    admission['fixed_assets'] = []
    baseline = tmp_path/'baseline'
    baseline.mkdir()
    for name, data in [('design-surfaces.json', design), ('admission.json', admission)]:
        (baseline/name).write_text(json.dumps(data), 'utf8')
    osm = tmp_path/'osm.json'
    osm.write_text(json.dumps(dict(crs='EPSG:32629', features=roads)), 'utf8')
    request = tmp_path/'request.json'
    request.write_text(json.dumps(dict(project_id='TEST', baseline_directory=str(baseline),
        output_directory=str(tmp_path/'new'), osm_roads_file=str(osm), accepted_research_assumptions=True)), 'utf8')
    completed = subprocess.run([sys.executable, '-I', str(script), str(request)], cwd=tmp_path,
        capture_output=True, text=True, encoding='utf8', timeout=30)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)['fresh_surface_admission_status'] == 'ADMITTED_RESEARCH'


@pytest.mark.parametrize('project,option,expected',[('Plan',False,False),('EJA02',True,True),('Plan',None,True),('EJA02',None,False)])
def test_vision_request_freezes_shared_entry_option_in_actual_outputs(tmp_path,project,option,expected):
    design,admission,roads=inputs()
    refs=[dict(path='facts.json',provider='SYNTHETIC',sha256='a'*64)]
    design['layers']['buildings']=[];design['layers']['obstacles_static']=[];admission['fixed_assets']=[]
    design['layers']['design_scope'][0]['properties'].update(geometry_role='DESIGN_SCOPE',review_status='ACCEPTED_RESEARCH',source_refs=refs)
    design['layers']['shared_boundary_corridors']=[feature('OLD-CORE',LineString([(5,5),(5,10)]))]
    baseline=tmp_path/'baseline';baseline.mkdir()
    for name,value in [('design-surfaces.json',design),('admission.json',admission)]:
        (baseline/name).write_text(json.dumps(value),'utf8')
    osm=tmp_path/'osm.json';osm.write_text(json.dumps(dict(crs='EPSG:32629',features=roads)),'utf8')
    out=tmp_path/'output';request=dict(project_id=project,baseline_directory=str(baseline),output_directory=str(out),osm_roads_file=str(osm),accepted_research_assumptions=True)
    if option is not None:request['allow_shared_boundary_entry']=option
    result=module().apply_request(request)
    assert result['allow_shared_boundary_entry'] is expected
    for name in ['design-surfaces.json','admission.json','three-class-admission-record.json']:
        document=json.loads((out/name).read_text('utf8'))
        assert document['routing_policy']['allow_shared_boundary_entry'] is expected
    saved=json.loads((out/'design-surfaces.json').read_text('utf8'))
    assert bool(saved['layers']['shared_boundary_corridors']) is expected


@pytest.mark.parametrize('bad',['false',1,None])
def test_vision_explicit_shared_entry_option_requires_real_boolean_before_geometry(tmp_path,bad):
    request=dict(project_id='Plan',baseline_directory=str(tmp_path/'missing'),output_directory=str(tmp_path/'output'),osm_roads_file=str(tmp_path/'osm'),allow_shared_boundary_entry=bad)
    with pytest.raises(ValueError,match='BOOLEAN'):module().apply_request(request)
