from copy import deepcopy
import json

import pytest
from shapely.geometry import LineString, MultiLineString, Point, Polygon, mapping

from cad2gis.design.live_assurance import assess_design, RULE_VERSION
from cad2gis.design.live_network import fingerprint
from cad2gis.design.live_quantities import calculate_quantities


def obj(role, code, geometry, **properties):
    return dict(id=code, role=role, code=code, geometry=mapping(geometry),
                properties=dict(CODE=code, fw_uuid=code, fw_origin='CAD',
                    HANDLE=code, SOURCE_LAYER=role, STATUT='EXISTANT', TYPE='KNOWN', **properties))


def scene():
    path = LineString([(0, 0), (0, 10), (10, 10)])
    zone = Polygon([(-1, -1), (20, -1), (20, 20), (-1, 20)])
    return dict(crs='EPSG:32629', source_crs={'SITE': 'EPSG:26191'}, objects=[
        obj('SITE', 'S', Point(0, 0)),
        obj('BOITE', 'B', Point(10, 10), CAPACITE=12),
        obj('PTECH', 'P', Point(0, 10)),
        obj('CABLE', 'C', path, ORIGINE='S', EXTREMITE='B', CODE_INFRA='R',
            CAPACITE=24, NB_FIBRE_UTIL=4, NB_FIBRE_DISP=20),
        obj('INFRASTRUCTURE', 'R', path),
        obj('IMB', 'I', Point(11, 10), BPE_CODE='B', NB_LOC_TOT=4),
        obj('ZPM', 'Z', zone), obj('ZNRO', 'N', zone),
    ])


def row(snapshot, identity):
    return next(r for r in snapshot['objects'] if r['id'] == identity)


def issues(result):
    return {r['issue_code'] for r in result['findings']}


def test_draft_only_and_full_shared_inventory_without_mutation():
    snapshot = scene()
    before = deepcopy(snapshot)
    result = assess_design(snapshot)
    assert result['kind'] == 'ASSURANCE'
    assert result['rule_version'] == RULE_VERSION
    assert result['status'] == 'REVIEW_REQUIRED'
    assert result['release_allowed'] is True
    assert result['approval'] == result['summary']['approval'] == 'NOT_ASSESSED'
    assert result['deliverable_class'] == 'DRAFT_REVIEW_ONLY'
    assert result['fingerprint'] == fingerprint(snapshot)
    assert result['network_summary']['connected_premises'] == 1
    assert result['quantities'] == calculate_quantities(snapshot, {'scope': 'ALL'})
    assert result['quantities']['summary']['cable_installation_length_m'] == 20
    assert all(r['quantity_type'] == 'INVENTORY' and r['unit_price'] is None for r in result['quantities']['rows'])
    assert {'FW-A-POWER_CLEARANCE', 'FW-A-OPTICAL_BUDGET', 'FW-A-COMMON_RISK', 'FW-A-CAD_FIDELITY'} <= {r['id'] for r in result['unassessed']}
    assert all(c['status'] in ('PASS', 'FAIL', 'UNASSESSED', 'UNVERIFIABLE') and c['scope'] and c['basis'] for c in result['checks'])
    assert snapshot == before
    assert result == assess_design(snapshot)
    json.dumps(result, allow_nan=False)


def test_input_order_determinism_and_changes_invalidate_fingerprint():
    snapshot = scene()
    baseline = assess_design(snapshot)
    snapshot['objects'].reverse()
    assert assess_design(snapshot) == baseline
    for field, value in [('geometry', mapping(Point(11, 11))), ('code', 'NEW')]:
        changed = deepcopy(snapshot)
        row(changed, 'I')[field] = value
        assert assess_design(changed)['fingerprint'] != baseline['fingerprint']
    changed = deepcopy(snapshot)
    row(changed, 'I')['properties']['NB_LOC_TOT'] = 5
    assert assess_design(changed)['fingerprint'] != baseline['fingerprint']
    changed['source_crs']['SITE'] = 'EPSG:4326'
    assert assess_design(changed)['fingerprint'] != assess_design(snapshot)['fingerprint']


@pytest.mark.parametrize('role,wrong', [
    ('SITE', LineString([(0, 0), (1, 0)])), ('BOITE', Polygon([(0, 0), (1, 0), (1, 1)])),
    ('PTECH', LineString([(0, 0), (1, 0)])), ('IMB', LineString([(0, 0), (1, 0)])),
    ('CABLE', Point(0, 0)), ('INFRASTRUCTURE', Point(0, 0)), ('ROAD', Point(0, 0)),
    ('ZPM', LineString([(0, 0), (1, 0)])), ('ZNRO', Point(0, 0)),
])
def test_all_semantic_roles_reject_wrong_geometry(role, wrong):
    snapshot = scene()
    existing = next((r for r in snapshot['objects'] if r['role'] == role), None)
    if existing:
        existing['geometry'] = mapping(wrong)
    else:
        snapshot['objects'].append(obj(role, 'BAD', wrong))
    result = assess_design(snapshot)
    assert result['status'] == 'BLOCKED'
    assert not result['release_allowed']
    assert 'INVALID_ROLE_GEOMETRY' in issues(result)
    assert result['network_summary'] is None


@pytest.mark.parametrize('geometry', [
    None, {}, {'type': 'LineString', 'coordinates': []},
    {'type': 'LineString', 'coordinates': [[0, 0], [0, 0]]},
    {'type': 'LineString', 'coordinates': [[0, 0], [float('nan'), 1], [10, 10]]},
    {'type': 'LineString', 'coordinates': [[0, 0], [0, 10, float('inf')], [10, 10]]},
    {'type': 'LineString', 'coordinates': [[0, 0], ['bad', 1]]},
    {'type': 'LineString', 'coordinates': [[0, 0], [10 ** 1000, 1]]},
    mapping(MultiLineString([[(0, 0), (0, 1)], [(10, 10), (11, 10)]])),
])
def test_empty_nonfinite_interior_zero_length_and_discontinuous_geometry_block(geometry):
    snapshot = scene()
    row(snapshot, 'C')['geometry'] = geometry
    result = assess_design(snapshot)
    assert result['status'] == 'BLOCKED'
    assert 'INVALID_ROLE_GEOMETRY' in issues(result)
    json.dumps(result, allow_nan=False)


def test_continuous_multipart_carrier_and_cable_keep_all_parts():
    snapshot = scene()
    geometry = mapping(MultiLineString([[(0, 0), (0, 10)], [(0, 10), (10, 10)]]))
    row(snapshot, 'C')['geometry'] = geometry
    row(snapshot, 'R')['geometry'] = geometry
    result = assess_design(snapshot)
    assert result['release_allowed']
    assert result['quantities']['summary']['cable_installation_length_m'] == 20
    assert result['quantities']['summary']['infrastructure_length_m'] == 20


def test_self_intersecting_zone_and_malformed_properties_block():
    snapshot = scene()
    row(snapshot, 'Z')['geometry'] = mapping(Polygon([(0, 0), (10, 10), (0, 10), (10, 0)]))
    row(snapshot, 'P')['properties'] = ['invalid']
    result = assess_design(snapshot)
    assert {'INVALID_ROLE_GEOMETRY', 'INVALID_PROPERTIES'} <= issues(result)
    assert result['status'] == 'BLOCKED'
    assert result['quantities'] is None


@pytest.mark.parametrize('geometry', [
    {'type': 'NotAGeoJSONType', 'coordinates': [[0, 0], [1, 1]]},
    {'type': 'LineString', 'coordinates': [[0, 0]]},
    mapping(Polygon([(0, 0), (10, 10), (0, 10), (10, 0)])),
])
def test_invalid_evidence_geometry_is_retained_but_never_published(geometry):
    snapshot = scene()
    row(snapshot, 'C')['geometry'] = geometry
    result = assess_design(snapshot)
    assert not result['release_allowed']
    finding = next(f for f in result['findings'] if f['issue_code'] == 'INVALID_ROLE_GEOMETRY')
    assert finding['geometry'] == geometry
    assert finding['id'] in {r['id'] for r in result['rows']}
    assert not any(f['object_id'] == 'C' for f in result['map_features'])


def test_custom_network_tolerance_keeps_quantity_basis_explicit():
    snapshot = scene()
    row(snapshot, 'B')['geometry'] = mapping(Point(11, 10))
    result = assess_design(snapshot, {'tolerance_m': 2})
    assert result['network_summary']['connected_premises'] == 1
    assert result['quantities']['summary']['connected_premises'] == 0
    assert result['basis'] == dict(network_tolerance_m=2, quantity_network_tolerance_m=.5,
                                   inventory_scope='ALL', price_catalogue_supplied=False)
    assert 'fixed 0.5 m endpoint tolerance' in next(c['basis'] for c in result['checks'] if c['id'] == 'FW-A-INVENTORY')


@pytest.mark.parametrize('change,expected', [
    ({'id': 'S'}, 'DUPLICATE_ID'), ({'id': ''}, 'MISSING_ID_OR_CODE'),
    ({'code': ''}, 'MISSING_ID_OR_CODE'), ({'role': 'NOPE'}, 'UNSUPPORTED_ROLE'),
])
def test_identity_and_role_blockers(change, expected):
    snapshot = scene()
    row(snapshot, 'I').update(change)
    result = assess_design(snapshot)
    assert expected in issues(result)
    assert not result['release_allowed']


def test_role_code_duplicate_and_conflicting_property_are_visible():
    snapshot = scene()
    duplicate = deepcopy(row(snapshot, 'B'))
    duplicate['id'] = 'B2'
    duplicate['properties']['fw_uuid'] = 'B2'
    snapshot['objects'].append(duplicate)
    result = assess_design(snapshot)
    assert 'DUPLICATE_ROLE_CODE' in issues(result)
    row(snapshot, 'S')['properties']['CODE'] = 'DIFFERENT'
    assert 'IDENTITY_PROPERTY_MISMATCH' in issues(assess_design(snapshot))


@pytest.mark.parametrize('snapshot', [None, [], {}, {'objects': None}, {'objects': [None]},
    {'crs': 'EPSG:32629', 'objects': [{'id': [], 'role': [], 'properties': None}]},
    {'crs': [], 'objects': []}])
def test_malformed_snapshots_return_serializable_blockers(snapshot):
    result = assess_design(snapshot)
    assert result['status'] == 'BLOCKED' and not result['release_allowed']
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize('options', [[], {'tolerance_m': -1}, {'tolerance_m': float('nan')},
    {'tolerance_m': True}, {'tolerance_m': 'bad'}, {'tolerance_m': 11}])
def test_invalid_options_block(options):
    result = assess_design(scene(), options)
    assert result['status'] == 'BLOCKED'
    assert any(f['rule_id'] == 'FW-A-INPUT' for f in result['findings'])


def test_bad_crs_and_no_site_block_without_invented_network():
    snapshot = scene()
    snapshot['crs'] = 'EPSG:4326'
    assert 'METRIC_UTM_CRS_REQUIRED' in issues(assess_design(snapshot))
    snapshot = scene()
    snapshot['objects'] = [r for r in snapshot['objects'] if r['role'] != 'SITE']
    result = assess_design(snapshot)
    assert 'NO_SITE_ROOT' in issues(result)
    assert result['network_summary']['roots'] == 0
    assert not result['release_allowed']


def test_disconnected_premise_and_dangling_cable_have_locatable_full_geometry():
    snapshot = scene()
    row(snapshot, 'I')['properties']['BPE_CODE'] = None
    row(snapshot, 'C')['properties']['EXTREMITE'] = 'WRONG'
    result = assess_design(snapshot)
    assert {'DANGLING_CABLE_ENDPOINT', 'UNCONNECTED_PREMISE'} <= issues(result)
    assert result['status'] == 'BLOCKED'
    finding = next(f for f in result['findings'] if f['issue_code'] == 'DANGLING_CABLE_ENDPOINT')
    assert finding['geometry'] == row(snapshot, 'C')['geometry']
    assert len(finding['geometry']['coordinates']) == 3
    assert all(f['id'] and f['recommendation'] for f in result['findings'])


def test_unknown_demand_and_capacity_are_review_gaps_zero_is_known():
    snapshot = scene()
    row(snapshot, 'I')['properties']['NB_LOC_TOT'] = None
    row(snapshot, 'C')['properties'].update(CAPACITE=None, NB_FIBRE_UTIL=None, NB_FIBRE_DISP=None)
    result = assess_design(snapshot)
    assert {'UNKNOWN_DEMAND', 'UNKNOWN_CAPACITY', 'UNKNOWN_USED_FIBRES', 'UNKNOWN_AVAILABLE_FIBRES'} <= issues(result)
    assert result['release_allowed']
    assert result['quantities']['summary']['households_unknown_premises'] == 1
    assert result['quantities']['cable_utilisation'][0]['used_fibres'] is None
    row(snapshot, 'I')['properties']['NB_LOC_TOT'] = 0
    result = assess_design(snapshot)
    assert 'UNKNOWN_DEMAND' not in issues(result)
    assert result['quantities']['summary']['households_unknown_premises'] == 0


@pytest.mark.parametrize('field', ['NB_LOC_TOT', 'CAPACITE', 'NB_FIBRE_UTIL', 'NB_FIBRE_DISP'])
@pytest.mark.parametrize('value', [-1, 1.5, True, float('inf'), 'invalid'])
def test_invalid_declared_counts_are_blockers(field, value):
    snapshot = scene()
    row(snapshot, 'I' if field == 'NB_LOC_TOT' else 'C')['properties'][field] = value
    result = assess_design(snapshot)
    assert result['status'] == 'BLOCKED'
    assert ('INVALID_DEMAND' if field == 'NB_LOC_TOT' else 'INVALID_CAPACITY_COUNT') in issues(result)
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize('updates,expected', [
    ({'NB_FIBRE_UTIL': 25}, 'FIBRES_OVER_CAPACITY'),
    ({'NB_FIBRE_DISP': 25}, 'FIBRES_OVER_CAPACITY'),
    ({'NB_FIBRE_UTIL': 5}, 'FIBRE_BALANCE_MISMATCH'),
    ({'NB_FIBRES_UTILISEES': 8}, 'CONFLICTING_FIBRE_DECLARATIONS'),
    ({'NB_FIBRES_DISPONIBLES': 21}, 'CONFLICTING_FIBRE_DECLARATIONS'),
])
def test_capacity_balance_and_alias_contradictions(updates, expected):
    snapshot = scene()
    row(snapshot, 'C')['properties'].update(updates)
    result = assess_design(snapshot)
    assert expected in issues(result)
    assert not result['release_allowed']


def test_consistent_and_alias_only_fibre_counts_are_accepted():
    snapshot = scene()
    props = row(snapshot, 'C')['properties']
    props.update(NB_FIBRES_UTILISEES=4, NB_FIBRES_DISPONIBLES=20)
    assert assess_design(snapshot)['release_allowed']
    del props['NB_FIBRE_UTIL'], props['NB_FIBRE_DISP']
    result = assess_design(snapshot)
    assert result['release_allowed']
    assert 'UNKNOWN_USED_FIBRES' not in issues(result)
    assert result['quantities']['cable_utilisation'][0]['used_fibres'] == 4


def test_cad_planned_lifecycle_is_distinct_from_design_origin():
    snapshot = scene()
    row(snapshot, 'C')['properties']['STATUT'] = 'EN PROJET'
    result = assess_design(snapshot)
    assert result['summary']['planned_objects'] == 1
    assert result['summary']['origins'] == {'CAD': 8}
    assert 'DESIGN_ASSET_REQUIRES_REVIEW' not in issues(result)
    row(snapshot, 'C')['properties']['fw_origin'] = 'PLANNED'
    result = assess_design(snapshot)
    assert result['summary']['origins'] == {'CAD': 7, 'PLANNED': 1}
    assert 'DESIGN_ASSET_REQUIRES_REVIEW' in issues(result)
    assert result['release_allowed']


def test_all_information_gaps_remain_deterministic_for_many_premises():
    snapshot = scene()
    snapshot['objects'] += [obj('IMB', f'I{i}', Point(11, 10), BPE_CODE='B', NB_LOC_TOT=None) for i in range(100)]
    result = assess_design(snapshot)
    assert result['release_allowed']
    assert result['quantities']['summary']['households_unknown_premises'] == 100
    assert sum(f['issue_code'] == 'UNKNOWN_DEMAND' for f in result['findings']) == 100
    assert result['summary']['rules_total'] == len(result['checks'])
    assert result['summary']['rules_total'] < result['summary']['findings']
    assert 'not industry-standard coverage' in result['summary']['rule_statistics_basis']
