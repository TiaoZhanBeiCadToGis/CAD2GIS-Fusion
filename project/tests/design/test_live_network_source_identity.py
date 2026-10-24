"""Unnamed source premises remain observable without inventing business IDs."""
from copy import deepcopy

import pytest
from shapely.geometry import LineString, Point, mapping

from cad2gis.design.live_network import build_network, plan_completion


def scene():
    objects = []
    for role, code, geom, props in [
        ('SITE', 'S', Point(0, 0), {}),
        ('BOITE', 'B', Point(10, 0), {'TYPE': 'FAT'}),
        ('CABLE', 'C', LineString([(0, 0), (10, 0)]), {'ORIGINE': 'S', 'EXTREMITE': 'B'}),
        ('INFRASTRUCTURE', 'R', LineString([(10, 0), (10, 20), (30, 20)]), {}),
    ]:
        objects.append(dict(id=code, role=role, code=code, geometry=mapping(geom), properties={'CODE': code, **props}))
    for i in range(3):
        objects.append(dict(id=f'source-school-{i}', role='IMB', code='',
            geometry=mapping(Point(30-i, 20)),
            properties={'CODE': None, 'HANDLE': f'AB{i}', 'fw_origin': 'CAD', 'BPE_CODE': 'B'}))
    return {'crs': 'EPSG:32629', 'objects': objects}


def test_three_unnamed_source_premises_keep_separate_identity_and_service_links():
    snapshot = scene()
    before = deepcopy(snapshot)
    result = build_network(snapshot)
    assert result['summary']['premises'] == 3
    assert result['summary']['connected_premises'] == 3
    unresolved = {i['object_id'] for i in result['issues'] if i['kind'] == 'MISSING_BUSINESS_CODE'}
    assert unresolved == {f'source-school-{i}' for i in range(3)}
    assert len([e for e in result['edges'] if e['kind'] == 'SERVICE']) == 3
    assert snapshot == before


def test_completion_requires_business_code_before_proposing_written_cable_endpoint():
    snapshot = scene()
    for row in snapshot['objects'][-3:]:
        row['properties']['BPE_CODE'] = None
    result = plan_completion(snapshot, {'access_m': 2})
    assert result['candidates'] == []
    assert len(result['unresolved']) == 3
    assert all('MISSING_BUSINESS_CODE' in row['reason'] for row in result['unresolved'])


@pytest.mark.parametrize('change', [
    {'fw_origin': 'MANUAL'}, {'fw_origin': 'PLANNED'}, {'HANDLE': ''}, {'CODE': 'known-but-lost'},
])
def test_missing_code_exception_does_not_hide_new_or_inconsistent_objects(change):
    snapshot = scene()
    snapshot['objects'] = snapshot['objects'][:4] + snapshot['objects'][-1:]
    snapshot['objects'][-1]['properties'].update(change)
    with pytest.raises(ValueError, match='MISSING_ID_OR_CODE'):
        build_network(snapshot)


def test_missing_source_code_is_only_supported_for_demand_not_network_assets():
    snapshot = scene()
    snapshot['objects'] = snapshot['objects'][:4] + snapshot['objects'][-1:]
    snapshot['objects'][-1]['role'] = 'BOITE'
    with pytest.raises(ValueError, match='MISSING_ID_OR_CODE'):
        build_network(snapshot)


def test_duplicate_stable_id_is_rejected_even_when_business_codes_are_missing():
    snapshot = scene()
    snapshot['objects'][-1]['id'] = snapshot['objects'][-2]['id']
    with pytest.raises(ValueError, match='DUPLICATE'):
        build_network(snapshot)


@pytest.mark.parametrize('values', [(' ', ' ', ' '), (' ', '  ', '\t')])
def test_whitespace_source_codes_are_unknown_and_never_written_as_endpoints(values):
    snapshot = scene()
    for row, value in zip(snapshot['objects'][-3:], values):
        row['code'] = value
        row['properties']['CODE'] = value
    before = deepcopy(snapshot)
    network = build_network(snapshot)
    assert sum(i['kind'] == 'MISSING_BUSINESS_CODE' for i in network['issues']) == 3
    assert network['summary']['connected_premises'] == 3
    assert snapshot == before
    for row in snapshot['objects'][-3:]:
        row['properties']['BPE_CODE'] = None
    result = plan_completion(snapshot, {'access_m': 2})
    assert result['candidates'] == []
    assert len(result['unresolved']) == 3
    assert all('MISSING_BUSINESS_CODE' in r['reason'] for r in result['unresolved'])
