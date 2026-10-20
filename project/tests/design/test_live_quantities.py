from copy import deepcopy
import json

import pytest
from shapely.geometry import LineString, Point, mapping

from cad2gis.design.live_quantities import calculate_quantities


def obj(role, code, coordinates, **properties):
    geometry = LineString(coordinates) if role in ('CABLE', 'INFRASTRUCTURE', 'ROAD') else Point(coordinates)
    return {'id': code, 'role': role, 'code': code, 'geometry': mapping(geometry),
            'properties': properties}


def scene():
    return {'crs': 'EPSG:32629', 'objects': [
        obj('SITE', 'S', (0, 0), TYPE='NRO', STATUT='DEPLOYE'),
        obj('BOITE', 'B', (10, 10), TYPE='PBO', CAPACITE=12, STATUT='EN PROJET'),
        obj('CABLE', 'C', [(0, 0), (0, 10), (10, 10)], TYPE_CABLE='OPTICAL', CAPACITE=24,
            ORIGINE='S', EXTREMITE='B', CODE_INFRA='R', STATUT='EN PROJET'),
        obj('INFRASTRUCTURE', 'R', [(0, 0), (0, 10), (10, 10)], TYPE='DUCT', STATUT='DEPLOYE'),
        obj('IMB', 'I', (11, 10), BPE_CODE='B', NB_LOC_TOT=4)]}


def find(result, object_id, quantity_type):
    return next(r for r in result['rows'] if r['object_id'] == object_id and r['quantity_type'] == quantity_type)


def test_full_geometry_inventory_and_unique_carriers_without_source_mutation():
    s = scene()
    s['objects'].append(obj('CABLE', 'C2', [(0, 0), (0, 10), (10, 10)],
        CODE_INFRA='R', TYPE_CABLE='OPTICAL', CAPACITE=24))
    before = deepcopy(s)
    result = calculate_quantities(s)
    assert find(result, 'C', 'INVENTORY')['quantity'] == 20
    assert result['summary']['cable_installation_length_m'] == 40
    assert result['summary']['infrastructure_length_m'] == 20
    assert result['summary']['shared_carriers'] == 1
    assert result['carrier_utilisation'][0]['cable_count'] == 2
    assert all(r['category'] == 'INVENTORY' for r in result['rows'])
    assert not any(r['quantity_type'] == 'PROCUREMENT' for r in result['rows'])
    assert result['summary']['connected_premises'] == 1
    assert result['summary']['connected_known_households'] == 4
    assert s == before
    assert result == calculate_quantities(s)
    json.dumps(result, allow_nan=False)


def test_allowance_once_per_actual_cable_even_with_interior_graph_device():
    s = scene()
    s['objects'].append(obj('BOITE', 'M', (0, 10), TYPE='BPE', CONNECTED_CABLE='C'))
    result = calculate_quantities(s, {'scope': 'PLANNED', 'slack_percent': 10, 'end_reserve_m': 2})
    assert find(result, 'C', 'INSTALLATION')['quantity'] == 20
    assert find(result, 'C', 'PROCUREMENT')['quantity'] == 26
    assert result['summary']['cable_procurement_length_m'] == 26
    assert find(result, 'C', 'PROCUREMENT')['status'] == 'PLANNED'


def test_distinct_coincident_infrastructure_not_dissolved_and_context_not_billed():
    s = scene()
    s['objects'] += [obj('INFRASTRUCTURE', 'R2', [(10, 10), (0, 10), (0, 0)], TYPE='DUCT'),
                     obj('ROAD', 'ROAD', [(0, 0), (100, 0)])]
    result = calculate_quantities(s)
    assert result['summary']['infrastructure_length_m'] == 40
    assert any(u['reason'] == 'COINCIDENT_DISTINCT_CARRIERS' for u in result['unresolved'])
    assert not any(r['object_id'].startswith(('ROAD', 'SERVICE:')) for r in result['rows'])


def test_unknowns_and_declared_length_discrepancy_are_explicit():
    s = scene()
    cable = s['objects'][2]
    cable['properties'].update(CAPACITE=None, LONGUEUR=9)
    s['objects'][-1]['properties']['NB_LOC_TOT'] = None
    s['objects'].append(obj('CABLE', 'BAD', [(1, 1), (2, 2)]))
    s['objects'][-1]['geometry'] = None
    result = calculate_quantities(s)
    reasons = {u['reason'] for u in result['unresolved']}
    assert {'UNKNOWN_CAPACITY', 'MISSING_SPECIFICATION', 'SOURCE_LENGTH_MISMATCH',
            'UNKNOWN_HOUSEHOLDS', 'MISSING_PRICE', 'INVALID_GEOMETRY'} <= reasons
    assert find(result, 'BAD', 'INVENTORY')['quantity'] is None
    assert result['summary']['households_unknown_premises'] == 1
    assert result['summary']['price_complete'] is False
    assert result['summary']['total_amount'] is None


def test_catalogue_exact_match_overrides_wildcard_and_currency_totals_stay_separate():
    s = scene()
    unpriced = calculate_quantities(s, {'scope': 'PLANNED', 'selected_ids': ['C']})
    rows = unpriced['rows']
    catalogue = [{'item_code': r['item_code'], 'specification': '*', 'unit': r['unit'],
                  'unit_price': 2, 'currency': 'MAD'} for r in rows]
    procurement = find(unpriced, 'C', 'PROCUREMENT')
    catalogue.append({'item_code': procurement['item_code'], 'specification': procurement['specification'],
                      'unit': 'm', 'unit_price': 3, 'currency': 'EUR'})
    result = calculate_quantities(s, {'scope': 'PLANNED', 'selected_ids': ['C'], 'catalogue': catalogue})
    assert find(result, 'C', 'INSTALLATION')['amount'] == 40
    assert find(result, 'C', 'PROCUREMENT')['amount'] == 60
    assert result['summary']['priced_subtotals'] == {'EUR': 60, 'MAD': 40}
    assert result['summary']['price_complete'] is True
    assert result['summary']['total_amount'] is None
    assert any(u['reason'] == 'MIXED_CURRENCIES' for u in result['unresolved'])


@pytest.mark.parametrize('value', [-1, float('nan'), float('inf'), True, 'oops'])
def test_invalid_allowance_and_price_rejected(value):
    with pytest.raises(ValueError, match='INVALID_SLACK_PERCENT'):
        calculate_quantities(scene(), {'slack_percent': value})
    with pytest.raises(ValueError, match='INVALID_CATALOGUE_PRICE'):
        calculate_quantities(scene(), {'catalogue': [{'item_code': 'CABLE_INVENTORY',
            'specification': '*', 'unit': 'm', 'unit_price': value, 'currency': 'MAD'}]})


def test_selection_limits_physical_quantities_without_billing_referenced_carriers():
    result = calculate_quantities(scene(), {'selected_ids': ['C']})
    assert {r['object_id'] for r in result['rows']} == {'C'}
    assert result['summary']['infrastructure_length_m'] == 0
    assert result['summary']['cable_installation_length_m'] == 20


def test_delta_capacity_replacement_full_procurement_and_deleted_recovery():
    baseline = scene()
    current = deepcopy(baseline)
    current['objects'][2]['properties']['CAPACITE'] = 48
    current['objects'] = [o for o in current['objects'] if o['id'] != 'R']
    current['objects'].append(obj('PTECH', 'P', (1, 1), TYPE='POLE', STATUT='EN PROJET'))
    result = calculate_quantities(current, {'scope': 'DELTA', 'end_reserve_m': 1}, baseline)
    assert find(result, 'C', 'PROCUREMENT')['quantity'] == 22
    assert find(result, 'C', 'PROCUREMENT')['category'] == 'REPLACED'
    assert find(result, 'C', 'RECOVERY')['quantity'] == 20
    assert find(result, 'R', 'RECOVERY')['category'] == 'DELETED'
    assert find(result, 'P', 'COUNT')['category'] == 'ADDED'
    assert all(r['quantity'] is None or r['quantity'] >= 0 for r in result['rows'])
    assert result['summary']['delta'] == {'added': 1, 'modified': 0, 'replaced': 1, 'deleted': 1, 'unchanged': 3}
    assert result['baseline_fingerprint'] != result['fingerprint']
    assert all(r['snapshot_fingerprint'] == result['fingerprint'] for r in result['rows'])


def test_delta_metadata_change_does_not_invent_procurement_and_requires_baseline():
    s = scene()
    current = deepcopy(s)
    current['objects'][2]['properties']['COMMENT'] = 'reviewed'
    result = calculate_quantities(current, {'scope': 'DELTA'}, s)
    assert result['summary']['delta']['modified'] == 1
    assert not any(r['quantity_type'] == 'PROCUREMENT' for r in result['rows'])
    assert find(result, 'C', 'MODIFICATION')['quantity'] is None
    with pytest.raises(ValueError, match='DELTA_BASELINE_REQUIRED'):
        calculate_quantities(s, {'scope': 'DELTA'})


def test_persisted_parent_json_arrays_do_not_create_false_geometry_replacements():
    s = scene()
    parent = json.loads(json.dumps(s))
    result = calculate_quantities(s, {'scope': 'DELTA'}, parent)
    assert result['rows'] == []
    assert result['summary']['delta']['unchanged'] == len(s['objects'])


def test_empty_selection_scope_and_missing_selected_uuid_are_explicit():
    result = calculate_quantities(scene(), {'selected_ids': ['ABSENT']})
    assert result['rows'] == []
    assert result['summary']['price_complete'] is False
    assert any(u['reason'] == 'SELECTED_OBJECT_NOT_FOUND' for u in result['unresolved'])


def test_multipart_cable_measures_every_part_without_inventing_connectors():
    s = scene()
    s['objects'][2]['geometry'] = {'type': 'MultiLineString', 'coordinates': [
        [(0, 0), (0, 10)], [(5, 15), (15, 15)]]}
    result = calculate_quantities(s, {'selected_ids': ['C']})
    assert find(result, 'C', 'INVENTORY')['quantity'] == 20
    assert any(u['reason'] == 'DISCONTINUOUS_CABLE_GEOMETRY' for u in result['unresolved'])


def test_catalogue_missing_currency_cannot_produce_a_priced_total():
    result = calculate_quantities(scene(), {'selected_ids': ['C'], 'catalogue': [
        {'item_code': 'CABLE_INVENTORY', 'specification': '*', 'unit': 'm', 'unit_price': 0}]})
    row = find(result, 'C', 'INVENTORY')
    assert row['unit_price'] == 0 and row['amount'] is None
    assert result['summary']['price_complete'] is False
    assert any(u['reason'] == 'MISSING_CURRENCY' for u in result['unresolved'])


def test_equipment_grouping_retains_type_specification_and_asset_status():
    s = scene()
    s['objects'] += [obj('BOITE', 'B2', (20, 10), TYPE='PBO', CAPACITE=12, STATUT='EN PROJET'),
                     obj('BOITE', 'B3', (30, 10), TYPE='BPE', CAPACITE=24)]
    result = calculate_quantities(s)
    groups = [g for g in result['summary']['item_groups'] if g['item_code'] == 'BOITE_INVENTORY']
    assert len(groups) == 2
    assert next(g for g in groups if g['status'] == 'PLANNED')['quantity'] == 2
    assert next(g for g in groups if g['status'] == 'UNKNOWN')['quantity'] == 1
    assert result['summary']['total_complete'] is False


def test_explicit_fibre_utilisation_never_emits_nonfinite_ratio():
    s = scene()
    s['objects'][2]['properties'].update(CAPACITE=1e-308, NB_FIBRES_UTILISEES=1e308)
    result = calculate_quantities(s, {'selected_ids': ['C']})
    assert result['cable_utilisation'][0]['utilisation_ratio'] is None
    assert any(u['reason'] == 'INVALID_FIBRE_UTILISATION' for u in result['unresolved'])
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize('options', [{'selected_ids': ['C']}, {'scope': 'PLANNED'},
                                    {'scope': 'PLANNED', 'selected_ids': ['C']}])
def test_cable_load_uses_full_network_premises_independently_of_quantity_scope(options):
    s = scene()
    all_result = calculate_quantities(s)
    scoped_result = calculate_quantities(s, options)
    cable_load = lambda result: next(row for row in result['cable_utilisation'] if row['object_id'] == 'C')
    assert cable_load(scoped_result)['connected_premises'] == cable_load(all_result)['connected_premises'] == 1
    assert cable_load(scoped_result)['premise_ids'] == ['I']
    assert scoped_result['summary']['premises'] == 0
    assert scoped_result['summary']['known_households'] == 0
    assert {row['object_id'] for row in scoped_result['cable_utilisation']} == {'C'}


@pytest.mark.parametrize('declarations, expected_field, expected_used', [
    ({'NB_FIBRE_UTIL': 0, 'NB_FIBRE_DISP': 24}, 'NB_FIBRE_UTIL', 0),
    ({'NB_FIBRE_UTIL': 6, 'NB_FIBRES_UTILISEES': 6}, 'NB_FIBRE_UTIL', 6),
    ({'NB_FIBRES_UTILISEES': 6}, 'NB_FIBRES_UTILISEES', 6),
    ({'NB_FIBRE_UTIL': None}, 'NB_FIBRE_UTIL', None),
])
def test_canonical_declared_fibre_use_and_legacy_fallback(declarations, expected_field, expected_used):
    s = scene()
    s['objects'][2]['properties'].update(declarations)
    result = calculate_quantities(s, {'selected_ids': ['C']})
    row = result['cable_utilisation'][0]
    assert row['used_fibres_field'] == expected_field
    assert row['used_fibres'] == expected_used
    assert row['utilisation_ratio'] == (expected_used / 24 if expected_used is not None else None)
    assert expected_field in row['basis']
    assert 'do not prove available fibres' in row['basis']
    assert 'available_fibres' not in row


@pytest.mark.parametrize('canonical', [0, None])
def test_conflicting_fibre_declarations_suppress_confident_use_and_ratio(canonical):
    s = scene()
    s['objects'][2]['properties'].update(NB_FIBRE_UTIL=canonical, NB_FIBRES_UTILISEES=6)
    result = calculate_quantities(s, {'selected_ids': ['C']})
    row = result['cable_utilisation'][0]
    assert row['used_fibres_field'] == 'NB_FIBRE_UTIL'
    assert row['declared_used_fibres'] == {'NB_FIBRE_UTIL': canonical, 'NB_FIBRES_UTILISEES': 6}
    assert row['used_fibres'] is None
    assert row['utilisation_ratio'] is None
    assert row['declaration_conflict'] is True
    assert any(u['reason'] == 'CONFLICTING_FIBRE_UTILISATION_DECLARATIONS' for u in result['unresolved'])
