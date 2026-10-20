from copy import deepcopy
import pytest
from shapely.geometry import Point, LineString, mapping

from cad2gis.design.live_network import apply_plan, build_network
from cad2gis.design.live_operations import (
    trace_network, plan_reliability, simulate_reliability_candidate,
)


def obj(role, code, xy, **props):
    geometry = LineString(xy) if role in ('CABLE', 'INFRASTRUCTURE', 'ROAD') else Point(xy)
    return dict(id=code, role=role, code=code, geometry=mapping(geometry),
                properties=dict(CODE=code, **props))


def branch():
    return {'crs': 'EPSG:32629', 'objects': [
        obj('SITE', 'S', (0, 0)), obj('BOITE', 'A', (10, 0)),
        obj('BOITE', 'B', (20, 0), TYPE='PBO'),
        obj('BOITE', 'X', (10, -10), TYPE='PBO'),
        obj('CABLE', 'C1', [(0, 0), (10, 0)], ORIGINE='S', EXTREMITE='A', CODE_INFRA='R1'),
        obj('CABLE', 'C2', [(10, 0), (20, 0)], ORIGINE='A', EXTREMITE='B', CODE_INFRA='R2'),
        obj('CABLE', 'CX', [(10, 0), (10, -10)], ORIGINE='A', EXTREMITE='X', CODE_INFRA='RX'),
        obj('IMB', 'I', (22, 0), BPE_CODE='B', NB_LOC_TOT=5),
        obj('IMB', 'J', (22, 2), BPE_CODE='B'),
        obj('IMB', 'K', (10, -12), BPE_CODE='X', NB_LOC_TOT=2),
        obj('IMB', 'OFF', (99, 99), NB_LOC_TOT=100),
        obj('INFRASTRUCTURE', 'R1', [(0, 0), (10, 0)]),
        obj('INFRASTRUCTURE', 'R2', [(10, 0), (20, 0)]),
        obj('INFRASTRUCTURE', 'RX', [(10, 0), (10, -10)]),
    ]}


def test_branch_trace_uses_rooted_direction_and_preserves_service_and_unknown_counts():
    s = branch()
    out = trace_network(s, {'start_id': 'B', 'direction': 'BOTH'})
    assert {r['object_id'] for r in out['rows']} == {'S', 'A', 'B', 'C1', 'C2', 'I', 'J', 'SERVICE:I', 'SERVICE:J'}
    assert out['summary']['premises'] == 2
    assert out['summary']['known_households'] == 5
    assert out['summary']['unknown_household_premises'] == 1
    assert out['summary']['cable_length_m'] == pytest.approx(20)
    assert sum(r['kind'] == 'SERVICE' for r in out['rows']) == 2
    assert all(r.get('evidence') for r in out['rows'])
    down = trace_network(s, {'start_id': 'C2', 'direction': 'DOWNSTREAM'})
    assert 'X' not in {r['object_id'] for r in down['rows']}
    carrier = trace_network(s, {'start_id': 'R2', 'direction': 'DOWNSTREAM'})
    assert carrier['summary']['premises'] == 2
    assert any(r['object_id'] == 'R2' and r['kind'] == 'INFRASTRUCTURE' for r in carrier['rows'])
    assert s == branch()


def test_trace_upstream_premise_has_no_sibling_or_backfeed():
    out = trace_network(branch(), {'start_id': 'I', 'direction': 'UPSTREAM'})
    assert 'J' not in {r['object_id'] for r in out['rows']}
    assert out['summary']['premises'] == 1
    with pytest.raises(ValueError, match='START'):
        trace_network(branch(), {})
    with pytest.raises(ValueError, match='DIRECTION'):
        trace_network(branch(), {'start_id': 'I', 'direction': 'SIDEWAYS'})


def test_selected_cable_and_site_failure_only_count_newly_lost_premises():
    cable = plan_reliability(branch(), {'failure_id': 'C2'})
    assert cable['summary']['lost_premises'] == 2
    assert cable['summary']['lost_known_households'] == 5
    assert cable['summary']['lost_unknown_household_premises'] == 1
    assert cable['lost_premise_ids'] == ['I', 'J']
    assert cable['ranked_outages'][0]['object_id'] == 'C1'
    site = plan_reliability(branch(), {'failure_id': 'S'})
    assert site['summary']['lost_premises'] == 3
    assert 'OFF' not in site['lost_premise_ids']
    assert plan_reliability(branch())['summary']['failure_id'] == 'C1'


def test_ring_survives_single_cable_but_shared_carrier_cuts_parallel_feeds():
    s = branch()
    s['objects'].append(obj('CABLE', 'ALT', [(0, 0), (0, 10), (20, 10), (20, 0)],
                            ORIGINE='S', EXTREMITE='B', CODE_INFRA='R2'))
    assert plan_reliability(s, {'failure_id': 'C2'})['summary']['lost_premises'] == 0
    out = plan_reliability(s, {'failure_id': 'R2'})
    assert out['options']['failure_mode'] == 'CARRIER'
    assert out['summary']['lost_premises'] == 2
    assert set(out['summary']['failed_object_ids']) == {'R2', 'C2', 'ALT'}
    assert out['summary']['mapping_verified']


def test_srlg_is_explicit_and_unmapped_carrier_is_unverified():
    s = branch()
    for row in s['objects']:
        if row['id'] in ('R2', 'RX'):
            row['properties']['SRLG'] = 'TRENCH-1'
    out = plan_reliability(s, {'failure_id': 'R2', 'failure_mode': 'SRLG'})
    assert out['summary']['lost_premises'] == 3
    s = branch()
    next(r for r in s['objects'] if r['id'] == 'C2')['properties'].pop('CODE_INFRA')
    out = plan_reliability(s, {'failure_id': 'C2', 'failure_mode': 'CARRIER'})
    assert not out['summary']['mapping_verified']
    assert any('CARRIER_MAPPING' in u['reason'] for u in out['unresolved'])


def test_real_bypass_uses_alternative_carrier_survives_same_fault_and_is_stale_checked():
    s = branch()
    s['objects'].append(obj('ROAD', 'DETOUR', [(0, 0), (0, 15), (20, 15), (20, 0)]))
    original = deepcopy(s)
    out = plan_reliability(s, {'failure_id': 'R2', 'propose': True, 'access_m': .1})
    assert out['candidates']
    c = next(c for c in out['candidates'] if c['object_id'] == 'B')
    assert c['route_ids'] == ['DETOUR']
    assert c['restored_premises'] == 2
    assert c['restored_known_households'] == 5
    assert c['length_m'] == pytest.approx(50)
    addition = c['additions'][0]
    assert addition['properties']['fw_origin'] == 'PLANNED'
    assert addition['properties']['fw_status'] == 'DRAFT'
    assert 'CAPACITE' not in addition['properties']
    assert simulate_reliability_candidate(s, out, c['id'])['restored_premises'] == 2
    applied = apply_plan(s, out, [c['id']])
    assert plan_reliability(applied, {'failure_id': 'R2'})['summary']['lost_premises'] == 0
    assert s == original
    assert any('CAPACITY' in u['reason'] for u in out['unresolved'])
    changed = deepcopy(s)
    changed['objects'][0]['properties']['COMMENT'] = 'changed'
    with pytest.raises(ValueError, match='STALE'):
        simulate_reliability_candidate(changed, out, c['id'])
    with pytest.raises(ValueError, match='INVALID_CANDIDATE'):
        simulate_reliability_candidate(s, out, 'missing')


def test_unavailable_bypass_cannot_invent_straight_line_or_relay_through_premise():
    out = plan_reliability(branch(), {'failure_id': 'C1', 'propose': True, 'access_m': .1})
    assert not out['candidates']
    assert any('NO_SUPPORTED_BYPASS' in u['reason'] for u in out['unresolved'])
    with pytest.raises(ValueError, match='FAILURE'):
        plan_reliability(branch(), {'failure_id': 'missing'})
    with pytest.raises(ValueError, match='ROUTE'):
        plan_reliability(branch(), {'max_route_m': -1})


def test_device_fault_removes_all_incident_edges_and_never_relays_through_imb():
    s = branch()
    s['objects'] += [obj('CABLE', 'MISLEADING', [(22, 0), (10, -10)], ORIGINE='I', EXTREMITE='X')]
    out = plan_reliability(s, {'failure_id': 'A'})
    assert out['summary']['lost_premises'] == 3
    assert 'A' in out['summary']['failed_object_ids']


def test_segmented_cable_is_removed_as_one_object_and_trace_length_is_unique():
    s = branch()
    s['objects'].append(obj('BOITE', 'MID', (5, 0), CONNECTED_CABLE='C1'))
    out = trace_network(s, {'start_id': 'C1', 'direction': 'BOTH'})
    assert out['summary']['cable_length_m'] == pytest.approx(30)
    assert plan_reliability(s, {'failure_id': 'C1'})['summary']['lost_premises'] == 3


def test_shared_carrier_references_use_uuid_ids_and_codes_without_geometry_guessing():
    s = branch()
    carrier = next(r for r in s['objects'] if r['id'] == 'R2')
    carrier['id'] = 'carrier-uuid'
    s['objects'].append(obj('CABLE', 'ALT', [(0, 0), (0, 10), (20, 10), (20, 0)],
                            ORIGINE='S', EXTREMITE='B', fw_route_ids='["carrier-uuid"]'))
    result = plan_reliability(s, {'failure_id': 'carrier-uuid'})
    assert result['summary']['lost_premises'] == 2
    assert {'C2', 'ALT'} <= set(result['summary']['failed_object_ids'])
    # Mere geometric coincidence is not a risk-group association.
    next(r for r in s['objects'] if r['id'] == 'ALT')['properties']['fw_route_ids'] = '["R1"]'
    assert plan_reliability(s, {'failure_id': 'carrier-uuid'})['summary']['lost_premises'] == 0


def test_candidate_is_not_allowed_to_reuse_failed_device_via_access_stub():
    s = branch()
    # A short ACCESS segment would go directly through failed A even though
    # DETOUR itself is beyond the device and does not intersect its point.
    s['objects'].append(obj('ROAD', 'DETOUR', [(0, 0), (0, 10), (9, 10), (9, 0)]))
    result = plan_reliability(s, {'failure_id': 'A', 'propose': True, 'access_m': 30})
    for candidate in result['candidates']:
        from shapely.geometry import shape
        assert shape(candidate['geometry']).distance(Point(10, 0)) > .5


def test_empty_scene_still_rejects_invalid_options_and_invalid_plan_shape():
    empty = dict(crs='EPSG:32629', objects=[])
    assert plan_reliability(empty)['summary']['lost_premises'] == 0
    with pytest.raises(ValueError, match='FAILURE_MODE'):
        plan_reliability(empty, {'failure_mode': 'UNKNOWN'})
    for options in ({'propose': 'False'}, {'critical_min_premises': 1.5}):
        with pytest.raises(ValueError, match='INVALID'):
            plan_reliability(branch(), options)
    out = plan_reliability(branch(), {'failure_id': 'C2'})
    out['candidates'] = [dict(id='bad', kind='PROTECTION_BYPASS')]
    with pytest.raises(ValueError, match='INVALID'):
        simulate_reliability_candidate(branch(), out, 'bad')


def test_disconnected_service_stays_directed_and_cannot_backfeed_after_fault():
    s = branch()
    # I remains physically fed from S. It must never become a relay to B
    # through reversed logical SERVICE, or to X through a physical extra drop.
    s['objects'] += [
        obj('CABLE', 'DIRECT', [(0, 0), (0, 3), (22, 3), (22, 0)], ORIGINE='S', EXTREMITE='I', CODE_INFRA='R1'),
        obj('CABLE', 'FROM_CUSTOMER', [(22, 0), (10, -10)], ORIGINE='I', EXTREMITE='X', CODE_INFRA='RX'),
    ]
    result = plan_reliability(s, {'failure_id': 'A'})
    assert result['lost_premise_ids'] == ['J', 'K']
    assert 'I' not in result['lost_premise_ids']


def test_cyclic_network_trace_uses_bounded_tree_and_reports_policy():
    s = branch()
    s['objects'].append(obj('CABLE', 'RING', [(0, 0), (0, 5), (20, 5), (20, 0)],
                            ORIGINE='S', EXTREMITE='B', CODE_INFRA='R2'))
    result = trace_network(s, {'start_id': 'B', 'direction': 'BOTH'})
    assert len({r['id'] for r in result['rows']}) == len(result['rows'])
    assert 'RING' not in {r['object_id'] for r in result['rows']}
    assert result['summary']['cycle_policy'] == 'ROOTED_PARENT_TREE_WITH_VISITED_LIMIT'
    threshold = plan_reliability(s, {'critical_min_premises': 3})
    assert threshold['summary']['critical_cables'] == 0


def test_broken_endpoint_topology_diagnostics_survive_trace_and_zero_impact_fault():
    s = branch()
    next(r for r in s['objects'] if r['id'] == 'C2')['properties']['EXTREMITE'] = 'MISSING'
    for result in (trace_network(s, {'start_id': 'A', 'direction': 'DOWNSTREAM'}),
                   plan_reliability(s, {'failure_id': 'C2'})):
        dangling = next(u for u in result['unresolved']
                        if u.get('kind') == 'DANGLING_CABLE_ENDPOINT' and u['object_id'] == 'C2')
        assert dangling['code'] == 'C2'
        assert dangling['geometry']['type'] == 'Point'
        assert 'MISSING' in dangling['reason']
        assert any(u.get('kind') == 'UNCONNECTED_PREMISE' and u['object_id'] == 'I'
                   for u in result['unresolved'])
    assert plan_reliability(s, {'failure_id': 'C2'})['summary']['lost_premises'] == 0


@pytest.mark.parametrize('invalid_count', [True, False, 1.5, '1.5', -1, 'nan', 'inf'])
def test_household_counts_require_finite_nonnegative_integers(invalid_count):
    s = branch()
    next(r for r in s['objects'] if r['id'] == 'I')['properties']['NB_LOC_TOT'] = invalid_count
    traced = trace_network(s, {'start_id': 'B'})
    fault = plan_reliability(s, {'failure_id': 'C2'})
    assert traced['summary']['known_households'] == 0
    assert traced['summary']['unknown_household_premises'] == 2
    assert fault['summary']['lost_known_households'] == 0
    assert fault['summary']['lost_unknown_household_premises'] == 2
    assert next(r for r in fault['ranked_outages'] if r['object_id'] == 'C2')['lost_known_households'] == 0
    for result in (traced, fault):
        issue = next(u for u in result['unresolved'] if u['object_id'] == 'I' and 'UNKNOWN_HOUSEHOLDS' in u['reason'])
        assert issue['code'] == 'I'
        assert issue['geometry']['type'] == 'Point'


@pytest.mark.parametrize('count', [0, 0.0, 3, '3', '3.0'])
def test_integral_household_counts_remain_known(count):
    s = branch()
    next(r for r in s['objects'] if r['id'] == 'I')['properties']['NB_LOC_TOT'] = count
    result = trace_network(s, {'start_id': 'B'})
    assert result['summary']['known_households'] == float(count)
    assert result['summary']['unknown_household_premises'] == 1


def test_invalid_households_are_exposed_for_ranking_outside_selected_fault():
    s = branch()
    next(r for r in s['objects'] if r['id'] == 'I')['properties']['NB_LOC_TOT'] = True
    result = plan_reliability(s, {'failure_id': 'CX'})
    assert result['summary']['lost_known_households'] == 2
    assert any(u['object_id'] == 'I' and u.get('kind') == 'UNKNOWN_HOUSEHOLDS'
               for u in result['unresolved'])
