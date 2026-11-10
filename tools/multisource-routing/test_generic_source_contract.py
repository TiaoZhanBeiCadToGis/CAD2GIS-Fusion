"""Dynamic source completeness, identity and fixed geometry regressions."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path

import pytest
from pyproj import Transformer


def api():
    path = Path(__file__).with_name('generic_source_contract.py')
    assert path.exists(), 'dynamic source completeness implementation is missing'
    spec = importlib.util.spec_from_file_location('generic_source_contract', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def point(x, y):
    return {'type': 'Point', 'coordinates': [x, y]}


def feature(code, x, y, **properties):
    return {'type': 'Feature', 'properties': dict(CODE=code, **properties),
            'geometry': point(x, y)}


def project(count=2, prefix='AnyProject', metric='EPSG:32748'):
    layers = {name: [] for name in
              ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')}
    layers['SITE'] = [feature(prefix + ':PM', 500000, 9200000, TYPE='PM')]
    buildings = {}
    for index in range(count):
        code, pbo = f'{prefix}:B{index}', f'{prefix}:P{index}'
        x, y, units = 500010 + 10 * index, 9200010, 3 + index
        layers['IMB'].append(feature(code, x, y, NB_LOC_TOT=units))
        layers['BOITE'].append(feature(pbo, x, y, TYPE='PBO'))
        buildings[code] = dict(entry_node='entry:' + code, units=units, ports=12,
                              source_pbo_codes=[pbo], riser_geometries=[], slots=[
                                  dict(source_pbo_codes=[pbo], units=units, capacity=12,
                                       geometry=point(x, y))])
    return dict(crs=metric, metric_crs=metric, layers=layers), buildings


@pytest.mark.parametrize('count,prefix', [(1, 'Village-独立'), (5, 'RemoteSurvey-2031')])
def test_dynamic_counts_and_arbitrary_identifiers(count, prefix):
    original, buildings = project(count, prefix)
    frozen = api().freeze_input_contract(original, buildings, 'EPSG:32748')
    result = api().validate_input_contract(original, buildings, frozen, prefix + ':PM')
    assert result['status'] == 'PASS'
    assert result['counts'] == dict(site=1, imb=count, pbo=count,
                                    households=sum(3 + i for i in range(count)))
    assert result['pm_codes'] == [prefix + ':PM']
    assert result['root_code'] == prefix + ':PM'
    assert api().source_counts(original) == result['counts']
    assert api().validate_input_contract(original, buildings)['status'] == 'PASS'
    assert json.loads(json.dumps(frozen)) == frozen


def test_multiple_real_pm_and_source_nro_preserved():
    original, buildings = project()
    original['layers']['SITE'] += [feature('PM2', 500100, 9200000, TYPE='PM'),
                                   feature('Existing NRO', 500200, 9200000, TYPE='NRO')]
    frozen = api().freeze_input_contract(original, buildings, 'EPSG:32748')
    result = api().validate_input_contract(original, buildings, frozen, 'PM2')
    assert result['pm_codes'] == ['AnyProject:PM', 'PM2']
    assert result['nro_codes'] == ['Existing NRO']
    assert result['counts']['site'] == 3
    for root in ('Invented', 'Existing NRO'):
        with pytest.raises(ValueError, match='SOURCE_ROOT_PM_REQUIRED'):
            api().validate_input_contract(original, buildings, frozen, root)
    original['layers']['SITE'].pop()
    with pytest.raises(ValueError, match='FROZEN_SOURCE_IDS_CHANGED'):
        api().validate_input_contract(original, buildings, frozen)


def test_joint_source_and_model_deletion_is_detected_after_freezing():
    original, buildings = project()
    frozen = api().freeze_input_contract(original, buildings, 'EPSG:32748')
    original['layers']['IMB'].pop()
    original['layers']['BOITE'].pop()
    buildings.pop('AnyProject:B1')
    with pytest.raises(ValueError, match='FROZEN_SOURCE_IDS_CHANGED'):
        api().validate_input_contract(original, buildings, frozen)


@pytest.mark.parametrize('layer', ['SITE', 'IMB', 'BOITE', 'PTECH'])
@pytest.mark.parametrize('bad_code', ['', '   ', None, 'duplicate'])
def test_blank_and_duplicate_source_ids_rejected_in_every_layer(layer, bad_code):
    original, buildings = project()
    if layer == 'PTECH':
        original['layers'][layer] = [feature('Existing', 500000, 9200000)]
    row = deepcopy(original['layers'][layer][0])
    if bad_code == 'duplicate':
        original['layers'][layer].append(row)
        diagnostic = 'SOURCE_CODE_DUPLICATE'
    else:
        row['properties']['CODE'] = bad_code
        original['layers'][layer][0] = row
        diagnostic = 'SOURCE_CODE_REQUIRED'
    with pytest.raises(ValueError, match=diagnostic):
        api().freeze_input_contract(original, buildings, 'EPSG:32748')


@pytest.mark.parametrize('demand', [-1, 0, 1.5, True, '3', None])
def test_invalid_source_demands_are_rejected(demand):
    original, buildings = project()
    original['layers']['IMB'][0]['properties']['NB_LOC_TOT'] = demand
    with pytest.raises(ValueError, match='SOURCE_IMB_DEMAND_INVALID'):
        api().freeze_input_contract(original, buildings, 'EPSG:32748')


@pytest.mark.parametrize('mutation,diagnostic', [
    ('drop_building', 'SOURCE_IMB_BUILDING_IDS'),
    ('change_demand', 'SOURCE_IMB_DEMAND_CHANGED'),
    ('entry_node', 'BUILDING_ENTRY_NODE'),
    ('slot_units', 'BUILDING_DEMAND_ALLOCATION'),
    ('ports', 'BUILDING_DEMAND_ALLOCATION'),
    ('low_capacity', 'BUILDING_SLOT_CAPACITY'),
    ('drop_pbo', 'SOURCE_PBO_OWNERSHIP_COVERAGE'),
    ('duplicate_pbo', 'SOURCE_PBO_OWNERSHIP_COVERAGE'),
    ('invent_pbo', 'SOURCE_PBO_ID'),
    ('binding_list', 'BUILDING_PBO_BINDING_IDS'),
    ('move_pbo', 'SOURCE_PBO_POSITION_CHANGED'),
])
def test_incomplete_or_changed_building_model_is_rejected(mutation, diagnostic):
    original, buildings = project()
    building = buildings['AnyProject:B0']
    if mutation == 'drop_building':
        buildings.pop('AnyProject:B1')
    elif mutation == 'change_demand':
        building['units'] += 1
    elif mutation == 'entry_node':
        building['entry_node'] = 'invented'
    elif mutation == 'slot_units':
        building['slots'][0]['units'] += 1
    elif mutation == 'ports':
        building['ports'] += 1
    elif mutation == 'low_capacity':
        building['slots'][0]['capacity'] = 1
        building['ports'] = 1
    elif mutation == 'drop_pbo':
        original['layers']['BOITE'].append(feature('unserved', 500050, 9200000, TYPE='PBO'))
    elif mutation == 'duplicate_pbo':
        buildings['AnyProject:B1']['slots'][0]['source_pbo_codes'] = ['AnyProject:P0']
        buildings['AnyProject:B1']['slots'][0]['geometry'] = point(500010, 9200010)
        buildings['AnyProject:B1']['source_pbo_codes'] = ['AnyProject:P0']
    elif mutation == 'invent_pbo':
        building['slots'][0]['source_pbo_codes'] = ['invented']
    elif mutation == 'binding_list':
        building['source_pbo_codes'] = ['AnyProject:P1']
    elif mutation == 'move_pbo':
        building['slots'][0]['geometry']['coordinates'][0] += .0002
    with pytest.raises(ValueError, match=diagnostic):
        api().freeze_input_contract(original, buildings, 'EPSG:32748')


@pytest.mark.parametrize('metric', ['EPSG:4326', 'EPSG:2263', 'not-a-crs'])
def test_geographic_feet_and_invalid_metric_crs_are_rejected(metric):
    original, buildings = project()
    with pytest.raises(ValueError, match='METRIC_CRS_PROJECTED_METRES_REQUIRED'):
        api().freeze_input_contract(original, buildings, metric)


def test_source_geographic_coordinates_are_compared_in_declared_metric_projection():
    original, buildings = project(1)
    inverse = Transformer.from_crs('EPSG:32748', 'EPSG:4326', always_xy=True)
    for rows in original['layers'].values():
        for row in rows:
            row['geometry']['coordinates'] = list(inverse.transform(*row['geometry']['coordinates']))
    original['crs'] = 'EPSG:4326'
    frozen = api().freeze_input_contract(original, buildings, 'EPSG:32748')
    assert api().validate_input_contract(original, buildings, frozen)['status'] == 'PASS'
    buildings['AnyProject:B0']['slots'][0]['geometry']['coordinates'][0] += .001
    with pytest.raises(ValueError, match='SOURCE_PBO_POSITION_CHANGED'):
        api().validate_input_contract(original, buildings, frozen)


@pytest.mark.parametrize('tampering,diagnostic', [
    ('source_site_position', 'FROZEN_SOURCE_GEOMETRY_CHANGED'),
    ('source_imb_position', 'FROZEN_SOURCE_GEOMETRY_CHANGED'),
    ('joint_demand', 'FROZEN_SOURCE_DEMAND_CHANGED'),
    ('slot_capacity', 'FROZEN_MODEL_BINDINGS_CHANGED'),
    ('riser', 'FROZEN_MODEL_BINDINGS_CHANGED'),
    ('invent_nro', 'FROZEN_SOURCE_IDS_CHANGED'),
])
def test_frozen_contract_detects_consistent_source_and_model_tampering(tampering, diagnostic):
    original, buildings = project()
    frozen = api().freeze_input_contract(original, buildings, 'EPSG:32748')
    if tampering.startswith('source_'):
        layer = 'SITE' if tampering == 'source_site_position' else 'IMB'
        original['layers'][layer][0]['geometry']['coordinates'][0] += 1
    elif tampering == 'joint_demand':
        original['layers']['IMB'][0]['properties']['NB_LOC_TOT'] += 1
        buildings['AnyProject:B0']['units'] += 1
        buildings['AnyProject:B0']['slots'][0]['units'] += 1
    elif tampering == 'slot_capacity':
        buildings['AnyProject:B0']['ports'] += 4
        buildings['AnyProject:B0']['slots'][0]['capacity'] += 4
    elif tampering == 'riser':
        buildings['AnyProject:B0']['riser_geometries'] = [
            {'type': 'LineString', 'coordinates': [[1, 2], [3, 4]]}]
    elif tampering == 'invent_nro':
        original['layers']['SITE'].append(feature('invented NRO', 500000, 9200000, TYPE='NRO'))
    with pytest.raises(ValueError, match=diagnostic):
        api().validate_input_contract(original, buildings, frozen)


def test_non_serving_boite_is_preserved_without_becoming_pbo_demand():
    original, buildings = project(1)
    original['layers']['BOITE'].append(feature('Splice-box', 500300, 9200000, TYPE='BPE'))
    frozen = api().freeze_input_contract(original, buildings, 'EPSG:32748')
    assert frozen['source_counts']['pbo'] == 1
    assert frozen['source_ids']['BOITE'] == ['AnyProject:P0', 'Splice-box']
    assert api().validate_input_contract(original, buildings, frozen)['status'] == 'PASS'


@pytest.mark.parametrize('layer', ['SITE', 'IMB', 'BOITE'])
def test_no_empty_real_service_sources(layer):
    original, buildings = project(1)
    original['layers'][layer] = []
    with pytest.raises(ValueError, match='SOURCE_REQUIRED_OBJECTS_EMPTY'):
        api().freeze_input_contract(original, buildings, 'EPSG:32748')


def test_freeze_and_validate_do_not_mutate_source_or_models():
    original, buildings = project()
    before = deepcopy((original, buildings))
    frozen = api().freeze_input_contract(original, buildings, 'EPSG:32748')
    api().validate_input_contract(original, buildings, frozen)
    assert (original, buildings) == before


@pytest.mark.parametrize('geometry', [None, {'type': 'InventedShape', 'coordinates': []},
                                    {'type': 'LineString', 'coordinates': [[1, 2]]},
                                    point(float('nan'), 1)])
def test_malformed_source_geometry_raises_stable_diagnostic(geometry):
    original, buildings = project()
    original['layers']['PTECH'] = [dict(properties={'CODE': 'Bad'}, geometry=geometry)]
    with pytest.raises(ValueError, match='SOURCE_GEOMETRY_INVALID'):
        api().freeze_input_contract(original, buildings, 'EPSG:32748')


@pytest.mark.parametrize('value', [-1, 0, .5, True, None, float('nan')])
def test_slot_demand_must_be_positive_integer(value):
    original, buildings = project()
    buildings['AnyProject:B0']['slots'][0]['units'] = value
    with pytest.raises(ValueError, match='BUILDING_SLOT_DEMAND_INVALID'):
        api().freeze_input_contract(original, buildings, 'EPSG:32748')


def test_root_cannot_be_invented_when_all_source_sites_are_nro():
    original, buildings = project()
    original['layers']['SITE'][0]['properties']['TYPE'] = 'NRO'
    with pytest.raises(ValueError, match='SOURCE_REQUIRED_OBJECTS_EMPTY'):
        api().freeze_input_contract(original, buildings, 'EPSG:32748')


def test_legacy_metric_is_derived_only_from_projected_metre_source():
    original, buildings = project()
    original.pop('metric_crs')
    assert api().validate_input_contract(original, buildings)['metric_crs'] == 'EPSG:32748'
    original['crs'] = 'EPSG:4326'
    with pytest.raises(ValueError, match='METRIC_CRS_PROJECTED_METRES_REQUIRED'):
        api().validate_input_contract(original, buildings)


@pytest.mark.parametrize('original', [None, [], 'not-an-input-record'])
def test_malformed_original_has_stable_value_error(original):
    with pytest.raises(ValueError, match='SOURCE_LAYERS_REQUIRED'):
        api().validate_input_contract(original, {})


def test_explicit_building_pm_assignment_cannot_change_to_another_real_pm_after_freeze():
    original, buildings = project()
    original['layers']['SITE'].append(feature('PM2', 500100, 9200000, TYPE='PM'))
    buildings['AnyProject:B0']['pm_code'] = 'AnyProject:PM'
    buildings['AnyProject:B1']['pm_code'] = 'PM2'
    frozen = api().freeze_input_contract(original, buildings, 'EPSG:32748')
    assert api().validate_input_contract(original, buildings, frozen)['status'] == 'PASS'
    buildings['AnyProject:B0']['pm_code'] = 'PM2'
    with pytest.raises(ValueError, match='FROZEN_MODEL_BINDINGS_CHANGED'):
        api().validate_input_contract(original, buildings, frozen)
