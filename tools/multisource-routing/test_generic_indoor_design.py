from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest
from shapely.geometry import Point, Polygon, LineString, box, mapping, shape
from shapely.ops import transform
from pyproj import Transformer


def api():
    path = Path(__file__).with_name('generic_indoor_design.py')
    assert path.exists(), 'indoor planning preparation is missing'
    spec = importlib.util.spec_from_file_location('generic_indoor_design', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def row(code, geometry, **values):
    return dict(type='Feature', properties=dict(CODE=code, **values), geometry=mapping(geometry))


def fixture(polygon=None, pbos=((1, 1),), terminal=(8, 8)):
    polygon = polygon if polygon is not None else box(0, 0, 10, 10)
    original = dict(crs='EPSG:32748', layers={name: [] for name in
        ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')})
    original['layers']['IMB'] = [row('B', Point(terminal), NB_LOC_TOT=3)]
    slots = []
    for index, coordinates in enumerate(pbos):
        pbo = f'P{index}'
        original['layers']['BOITE'].append(row(pbo, Point(coordinates), TYPE='PBO'))
        slots.append(dict(source_pbo_codes=[pbo], units=3, capacity=12,
                          geometry=mapping(Point(coordinates))))
    buildings = dict(B=dict(slots=slots, units=3 * len(slots), ports=12 * len(slots)))
    surfaces = dict(crs='EPSG:32748', layers=dict(buildings=[row('B', polygon)]))
    return original, buildings, surfaces


def add_fixed(original, start, end, coordinates, code='Observed', carrier='Carrier'):
    original['layers']['CABLE'].append(row(code, LineString(coordinates), ORIGINE=start,
        EXTREMITE=end, CODE_INFRA=carrier, MODE_POSE='COLONNE MONTANTE'))
    original['layers']['INFRASTRUCTURE'].append(row(carrier, LineString(coordinates),
        ORIGINE=start, EXTREMITE=end, TYPE='COLONNE MONTANTE'))


def test_missing_routes_disabled_gives_explicit_building_diagnostic():
    original, buildings, surfaces = fixture()
    with pytest.raises(ValueError, match='INDOOR_ROUTE_INPUTS_MISSING:B'):
        api().prepare_indoor_inputs(original, buildings, surfaces)


def test_generated_routes_honestly_label_proposals_and_leave_original_unchanged():
    original, buildings, surfaces = fixture()
    before = deepcopy((original, buildings, surfaces))
    planning, report = api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)
    assert (original, buildings, surfaces) == before
    assert report['original_source_modified'] is False
    assert report['actual_height_inferred'] is False
    assert report['source_fixed_segment_count'] == 0
    assert report['proposed_segment_count'] == 1
    assert len(planning['layers']['CABLE']) == 1
    assert len(planning['layers']['INFRASTRUCTURE']) == 1
    assert len(planning['layers']['PTECH']) == 1
    assert report['proposed_source_codes']
    for layer in ('CABLE', 'INFRASTRUCTURE', 'PTECH'):
        for record in planning['layers'][layer]:
            properties = record['properties']
            assert len(properties['CODE'].encode('utf8')) <= 20
            assert properties['_geometry_basis'] == 'SYSTEM_PROPOSED_INDOOR_PLAN_2D'
            assert properties['_object_origin'] == 'SYSTEM_GENERATED_PROPOSAL'
            assert properties['_source_refs'] is None
    assert api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True) == (planning, report)


def test_shortest_planar_path_turns_at_real_l_corner():
    polygon = Polygon([(0, 0), (6, 0), (6, 2), (2, 2), (2, 6), (0, 6)])
    original, buildings, surfaces = fixture(polygon, ((5, 1),), (1, 5))
    planning, report = api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)
    line = shape(planning['layers']['CABLE'][0]['geometry'])
    assert polygon.covers(line)
    assert list(line.coords) == [(5., 1.), (2., 2.), (1., 5.)]
    assert line.length == pytest.approx(2 * 10 ** .5)
    assert report['path_basis'] == 'SHORTEST_LEGAL_OWNED_BUILDING_PLAN_2D'


def test_hole_and_foreign_building_interiors_are_avoided():
    polygon = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)],
                      holes=[[(4, 2), (6, 2), (6, 8), (4, 8)]])
    original, buildings, surfaces = fixture(polygon, ((1, 5),), (9, 5))
    foreign = box(7, 1, 8, 4)
    surfaces['layers']['buildings'].append(row('Foreign', foreign))
    planning, _ = api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)
    line = shape(planning['layers']['CABLE'][0]['geometry'])
    assert polygon.covers(line)
    assert line.relate_pattern(foreign, 'F********')
    assert line.length < 17


def test_all_source_segments_and_branch_geometry_are_preserved():
    original, buildings, surfaces = fixture(pbos=((1, 1), (4, 4), (7, 1)), terminal=(8, 8))
    add_fixed(original, 'P0', 'P1', [(1, 1), (2, 3), (4, 4)], 'ObservedA', 'CarrierA')
    add_fixed(original, 'P0', 'P2', [(1, 1), (7, 1)], 'ObservedB', 'CarrierB')
    add_fixed(original, 'P1', 'B', [(4, 4), (5, 7), (8, 8)], 'ObservedC', 'CarrierC')
    before = deepcopy(original)
    planning, report = api().prepare_indoor_inputs(original, buildings, surfaces)
    assert original == before
    assert planning == original
    assert report['source_fixed_segment_count'] == 3
    assert report['proposed_segment_count'] == 0


def test_source_fixed_indoor_detour_on_explicit_free_ground_is_preserved_and_flagged():
    original,buildings,surfaces=fixture(pbos=((1,1),),terminal=(8,8))
    coordinates=[(1,1),(-1,1),(-1,8),(8,8)]
    add_fixed(original,'P0','B',coordinates,'ObservedOutside','CarrierOutside')
    surfaces['layers']['routing_surface_candidates']=[row('FREE',box(-2,-2,12,12).difference(box(0,0,10,10)))]
    before=deepcopy(original)
    planning,audit=api().prepare_indoor_inputs(original,buildings,surfaces)
    assert planning==before and original==before
    assert audit['source_outside_owner_review_count']==2
    assert all(item['outside_owner_length_m']>0 and item['status']=='PENDING_FOOTPRINT_REVIEW'for item in audit['source_outside_owner_reviews'])
    assert audit['proposed_segment_count']==0


def test_preserved_source_indoor_detour_does_not_authorize_unknown_ground():
    original,buildings,surfaces=fixture(pbos=((1,1),),terminal=(8,8))
    add_fixed(original,'P0','B',[(1,1),(-1,1),(-1,8),(8,8)])
    surfaces['layers']['routing_surface_candidates']=[row('FREE',box(-2,-2,12,12))]
    surfaces['layers']['unknown_ground']=[row('UNKNOWN',box(-1.5,3,-.5,4))]
    with pytest.raises(ValueError,match='INDOOR_SOURCE_ROUTE_OUTSIDE_OWNER'):
        api().prepare_indoor_inputs(original,buildings,surfaces)


def test_fill_only_disconnected_ordered_pbo_components_and_terminal():
    original, buildings, surfaces = fixture(pbos=((1, 1), (4, 4), (7, 1)))
    add_fixed(original, 'P0', 'P1', [(1, 1), (4, 4)])
    before = deepcopy(original)
    planning, report = api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)
    assert planning['layers']['CABLE'][0] == before['layers']['CABLE'][0]
    assert planning['layers']['INFRASTRUCTURE'][0] == before['layers']['INFRASTRUCTURE'][0]
    assert report['source_fixed_segment_count'] == 1
    assert report['proposed_segment_count'] == 2
    assert [(r['properties']['ORIGINE'], r['properties']['EXTREMITE']) for r in
            planning['layers']['CABLE'][1:]] == [('P1', 'P2'), ('P2', 'B')]


def test_explicit_terminal_carrier_derives_resource_without_new_geometry():
    original, buildings, surfaces = fixture()
    original['layers']['BOITE'][0]['properties']['CODE_PTC'] = 'Support'
    original['layers']['PTECH'].append(row('Support', Point(1, 1), TYPE='POTEAU'))
    carrier = row('ExistingCarrier', LineString([(1, 1), (4, 5), (8, 8)]),
                  ORIGINE='Support', EXTREMITE='B', TYPE='IMMEUBLE')
    original['layers']['INFRASTRUCTURE'].append(carrier)
    planning, report = api().prepare_indoor_inputs(original, buildings, surfaces)
    assert planning['layers']['INFRASTRUCTURE'] == [carrier]
    cable = planning['layers']['CABLE'][0]
    assert cable['geometry'] == carrier['geometry']
    assert cable['properties']['_geometry_basis'] == 'SOURCE_INFRASTRUCTURE_RESOURCE_DESIGN'
    assert cable['properties']['CODE_INFRA'] == 'ExistingCarrier'
    assert report['proposed_segment_count'] == 0
    assert report['source_infrastructure_derived_segment_count'] == 1


def test_zero_length_missing_terminal_is_blocked_without_fake_offset():
    original, buildings, surfaces = fixture(pbos=((1, 1),), terminal=(1, 1))
    with pytest.raises(ValueError, match='INDOOR_ZERO_LENGTH_ROUTE'):
        api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)


def test_foreign_source_indoor_connection_rejected_even_when_geometrically_close():
    original, buildings, surfaces = fixture()
    original['layers']['IMB'].append(row('Other', Point(2, 2), NB_LOC_TOT=3))
    original['layers']['BOITE'].append(row('ForeignPBO', Point(2, 3), TYPE='PBO'))
    buildings['Other'] = dict(slots=[dict(source_pbo_codes=['ForeignPBO'])])
    surfaces['layers']['buildings'].append(row('Other', box(1.5, 1.5, 3, 4)))
    add_fixed(original, 'P0', 'Other', [(1, 1), (2, 2)])
    with pytest.raises(ValueError, match='INDOOR_FOREIGN_SOURCE_CONNECTION'):
        api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)


def test_disconnected_polygon_has_no_legal_route():
    original, buildings, surfaces = fixture(box(0, 0, 2, 2).union(box(7, 7, 9, 9)))
    with pytest.raises(ValueError, match='INDOOR_NO_LEGAL_PLANAR_PATH'):
        api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)


def test_geographic_source_keeps_original_crs_and_metric_path_logic():
    offset = lambda x, y, z=None: (x + 500000, y + 9200000)
    original, buildings, surfaces = fixture()
    to_source = Transformer.from_crs('EPSG:32748', 'EPSG:4326', always_xy=True).transform
    to_metric = Transformer.from_crs('EPSG:4326', 'EPSG:32748', always_xy=True).transform
    for records in original['layers'].values():
        for record in records:
            record['geometry'] = mapping(transform(to_source, transform(offset, shape(record['geometry']))))
    for record in surfaces['layers']['buildings']:
        record['geometry'] = mapping(transform(offset, shape(record['geometry'])))
    original['crs'] = 'EPSG:4326'
    before = deepcopy(original)
    planning, report = api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)
    assert original == before
    assert planning['crs'] == 'EPSG:4326'
    line = transform(to_metric, shape(planning['layers']['CABLE'][0]['geometry']))
    assert line.length == pytest.approx(98 ** .5, abs=1e-7)
    assert report['metric_crs'] == 'EPSG:32748'


def test_existing_support_reused_without_synthetic_support():
    original, buildings, surfaces = fixture()
    original['layers']['BOITE'][0]['properties']['CODE_PTC'] = 'ExistingSupport'
    support = row('ExistingSupport', Point(1, 1), TYPE='POTEAU')
    original['layers']['PTECH'].append(support)
    planning, report = api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)
    assert planning['layers']['PTECH'] == [support]
    assert planning['layers']['INFRASTRUCTURE'][0]['properties']['ORIGINE'] == 'ExistingSupport'
    assert len(report['proposed_source_codes']) == 2


def test_source_carrier_terminal_geometry_reversed_without_moving_carrier():
    original, buildings, surfaces = fixture()
    carrier = row('ReverseCarrier', LineString([(8, 8), (1, 1)]),
                  ORIGINE='P0', EXTREMITE='B', TYPE='IMMEUBLE')
    original['layers']['INFRASTRUCTURE'].append(carrier)
    planning, _ = api().prepare_indoor_inputs(original, buildings, surfaces)
    assert planning['layers']['INFRASTRUCTURE'] == [carrier]
    assert list(shape(planning['layers']['CABLE'][0]['geometry']).coords) == [(1, 1), (8, 8)]


def test_shared_support_never_guesses_between_two_pbo_owners():
    original, buildings, surfaces = fixture(pbos=((1, 1), (2, 1)))
    for pbo in original['layers']['BOITE']:
        pbo['properties']['CODE_PTC'] = 'SharedSupport'
    original['layers']['PTECH'].append(row('SharedSupport', Point(1, 1)))
    original['layers']['INFRASTRUCTURE'].append(row('Ambiguous', LineString([(1, 1), (8, 8)]),
        ORIGINE='SharedSupport', EXTREMITE='B', TYPE='IMMEUBLE'))
    with pytest.raises(ValueError, match='INDOOR_SOURCE_SUPPORT_AMBIGUOUS'):
        api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)


def test_declared_support_position_must_match_fixed_pbo():
    original, buildings, surfaces = fixture()
    original['layers']['BOITE'][0]['properties']['CODE_PTC'] = 'MovedSupport'
    original['layers']['PTECH'].append(row('MovedSupport', Point(3, 3)))
    with pytest.raises(ValueError, match='INDOOR_SOURCE_SUPPORT_POSITION_MISMATCH'):
        api().prepare_indoor_inputs(original, buildings, surfaces, allow_generated=True)
