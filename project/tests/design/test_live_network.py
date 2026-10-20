from copy import deepcopy
import pytest
from shapely.geometry import Point, LineString, mapping
from cad2gis.design.live_network import build_network, plan_completion, plan_growth, apply_plan, fingerprint


def obj(role, code, xy, **props):
    g = LineString(xy) if role in ('CABLE', 'INFRASTRUCTURE', 'ROAD') else Point(xy)
    return {'id': code, 'role': role, 'code': code, 'geometry': mapping(g),
            'properties': {'CODE': code, **props}}


def scene():
    return {'crs': 'EPSG:32629', 'objects': [
        obj('SITE', 'S', (0, 0)), obj('BOITE', 'B', (10, 0), TYPE='PBO', CAPACITE=12),
        obj('CABLE', 'C', [(0, 0), (10, 0)], ORIGINE='S', EXTREMITE='B', CAPACITE=24),
        obj('INFRASTRUCTURE', 'R', [(10, 0), (10, 20), (30, 20)]),
        obj('IMB', 'I', (30, 20), NB_LOC_TOT=4)]}


def test_endpoint_and_interior_evidence_but_not_crossing():
    s = scene()
    s['objects'] += [obj('BOITE', 'M', (5, 0), CONNECTED_CABLE='C'),
                     obj('BOITE', 'X', (5, 5)),
                     obj('CABLE', 'X1', [(5,-5),(5,5)], EXTREMITE='X')]
    r = build_network(s, {})
    assert {'S','M','B'} <= set(r['reachable'])
    assert 'X' not in r['reachable']
    assert r['summary']['unconnected_premises'] == 1


def test_completion_follows_detour_and_is_repeatable():
    s = scene()
    p = plan_completion(s, {'access_m': 1, 'max_route_m': 100})
    assert len(p['candidates']) == 1
    c = p['candidates'][0]
    assert c['length_m'] == pytest.approx(40)
    assert c['route_ids'] == ['R']
    out = apply_plan(s, p, [c['id']])
    assert build_network(out, {})['summary']['connected_premises'] == 1
    assert plan_completion(out, {'access_m':1})['candidates'] == []
    assert s == scene()


def test_no_route_and_ambiguous_reference_stay_unresolved():
    s = scene(); s['objects'] = [o for o in s['objects'] if o['role'] != 'INFRASTRUCTURE']
    assert plan_completion(s, {'access_m':1})['candidates'] == []
    s['objects'].append(obj('BOITE', 'B', (11,0)))
    with pytest.raises(ValueError, match='DUPLICATE'):
        build_network(s, {})


def test_stale_plan_rejected_and_partial_iteration():
    s = scene(); s['objects'].append(obj('IMB','I2',(20,20),NB_LOC_TOT=2))
    p = plan_completion(s, {'access_m':1})
    changed = deepcopy(s); changed['objects'][0]['geometry'] = mapping(Point(1,1))
    with pytest.raises(ValueError, match='STALE'):
        apply_plan(changed,p,[p['candidates'][0]['id']])
    out = apply_plan(s,p,[p['candidates'][0]['id']])
    p2 = plan_completion(out, {'access_m':1})
    assert len(p2['candidates']) == 1
    out2 = apply_plan(out,p2,[p2['candidates'][0]['id']])
    assert build_network(out2,{})['summary']['connected_premises'] == 2


def test_growth_requires_counts_and_respects_selection():
    s = scene(); s['objects'][-1]['properties'].update(BPE_CODE='B',NB_LOC_TOT=None)
    assert not plan_growth(s, {'percent':100})['candidates']
    p = plan_growth(s, {'percent':100,'fallback_demand':8,'selected':['I']})
    assert p['demand'][0]['after'] == 16
    assert any(c['kind']=='CAPACITY_UPGRADE' and c['object_id']=='B' for c in p['candidates'])
    out = apply_plan(s,p,[c['id'] for c in p['candidates']])
    assert next(o for o in out['objects'] if o['id']=='I')['properties']['NB_LOC_TOT'] == 16
    s['objects'].append(obj('IMB','I2',(20,20),BPE_CODE='B',NB_LOC_TOT=3))
    p = plan_growth(s, {'percent':100,'fallback_demand':8,'selected':['I']})
    assert next(d for d in p['demand'] if d['object_id']=='I2')['after'] == 3


def test_fingerprint_stable_order_and_crs_sensitive():
    s = scene(); other = deepcopy(s); other['objects'].reverse()
    assert fingerprint(s) == fingerprint(other)
    other['crs'] = 'EPSG:32630'
    assert fingerprint(s) != fingerprint(other)


def test_empty_geometry_is_reported_without_stopping_network():
    s=scene(); empty=obj('PTECH','EMPTY',(1,1)); empty['geometry']=None
    s['objects'].append(empty)
    result=build_network(s,{})
    assert 'B' in result['reachable']
    assert any(i['kind']=='INVALID_GEOMETRY' and i['object_id']=='EMPTY' for i in result['issues'])


def test_service_premise_never_backfeeds_an_isolated_box():
    s=scene(); s['objects'][-1]['properties']['BPE_CODE']='B2'
    s['objects'] += [obj('CABLE','DROP',[(10,0),(30,20)],ORIGINE='B',EXTREMITE='I'),
                     obj('BOITE','B2',(40,20)),obj('IMB','I2',(40,25),BPE_CODE='B2')]
    result=build_network(s,{})
    assert 'I' in result['reachable']
    assert 'B2' not in result['reachable'] and 'I2' not in result['reachable']
    assert any(i['kind']=='SERVICE_CONFLICT' for i in result['issues'])


def test_completion_does_not_use_closure_as_customer_terminal():
    s=scene()
    s['objects'][1]['properties']['TYPE']='BPE'
    plan=plan_completion(s,{'access_m':1})
    assert not plan['candidates']
    assert any('SERVICE_TERMINAL' in u['reason'] for u in plan['unresolved'])


def test_access_radius_does_not_shortcut_via_an_unrelated_carrier():
    s=scene(); s['objects'].append(obj('INFRASTRUCTURE','UNRELATED',[(11,-1),(11,-2)]))
    p=plan_completion(s,{'access_m':100,'max_route_m':100})
    assert len(p['candidates'])==1
    assert p['candidates'][0]['length_m']==pytest.approx(40)
    assert p['candidates'][0]['route_ids']==['R']


def test_multicarrier_relation_survives_without_overflowing_singular_field():
    s=scene(); s['objects']=[o for o in s['objects'] if o['id']!='R']
    s['objects'] += [obj('INFRASTRUCTURE','LONG-CARRIER-CODE-0001',[(10,0),(10,20)]),
                     obj('INFRASTRUCTURE','LONG-CARRIER-CODE-0002',[(10,20),(20,20)]),
                     obj('INFRASTRUCTURE','LONG-CARRIER-CODE-0003',[(20,20),(30,20)])]
    p=plan_completion(s,{'access_m':1})
    candidate=p['candidates'][0]
    assert len(candidate['route_ids'])==3
    assert candidate['additions'][0]['properties']['CODE_INFRA'] is None
    result=apply_plan(s,p,[candidate['id']])
    issues=build_network(result,{})['issues']
    assert not any(i['kind'].startswith('MISSING_') and i['object_id']==candidate['additions'][0]['id'] for i in issues)


def test_invalid_near_target_does_not_hide_valid_carrier_route():
    s={'crs':'EPSG:32629','objects':[
        obj('SITE','S',(0,-4)), obj('BOITE','NEAR',(0,-2),TYPE='PBO'),
        obj('BOITE','VALID',(10,0),TYPE='PBO'),
        obj('CABLE','C1',[(0,-4),(0,-2)],ORIGINE='S',EXTREMITE='NEAR'),
        obj('CABLE','C2',[(0,-4),(10,0)],ORIGINE='S',EXTREMITE='VALID'),
        obj('INFRASTRUCTURE','R',[(0,0),(10,0)]), obj('IMB','I',(0,2))]}
    p=plan_completion(s,{'access_m':10})
    assert len(p['candidates'])==1
    assert p['candidates'][0]['target_code']=='VALID'
    assert p['candidates'][0]['length_m']==pytest.approx(12)
