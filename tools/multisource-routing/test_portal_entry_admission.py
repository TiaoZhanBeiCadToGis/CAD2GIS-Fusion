"""Real frozen Plan regression witnesses for exact shared-core admission."""
from pathlib import Path
from copy import deepcopy
import importlib.util
import json
import sys

import pytest
from shapely.geometry import shape, Point, mapping, box, LineString
from shapely.ops import unary_union

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FROZEN = ROOT / 'outputs/multisource-routing-20261106/Plan/solve-v4'
ENGINE = ROOT / '.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'
sys.path.insert(0, str(ENGINE))
from cad2gis.design.reviewed_surface_routing import admit_surfaces, entry_line, road_policy, road_route_allowed


def module():
    path = HERE / 'portal_entry_admission.py'
    assert path.is_file(), 'exact one-public-end admission implementation is missing'
    spec = importlib.util.spec_from_file_location('portal_entry_admission_tested', path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def read(path):
    return json.loads(path.read_text('utf8'))


@pytest.fixture(scope='module')
def real():
    if not FROZEN.exists():
        pytest.skip('frozen local Plan regression corpus is not installed')
    import networkx as nx
    record = read(FROZEN / 'inputs/design-surfaces.json')
    policy = admit_surfaces(record)
    # This frozen V4 regression corpus explicitly retains its historical two-entry contract.
    policy['maximum_shared_boundary_entries_per_group'] = 2
    unknown = [shape(f['geometry']) for f in record['layers'].get('unknown_ground', [])]
    policy['other_buildings'] += unknown
    candidates = unary_union([shape(f['geometry']) for f in record['layers']['routing_surface_candidates']])
    policy['public_allowed'] = candidates.intersection(policy['scope']).difference(unary_union([*policy['buildings'].values(), *policy['other_buildings']]))
    buildings = read(FROZEN / 'inputs/buildings.json')
    policy['fixed_entry_points'] = {code: [shape(s['geometry']) for s in b['slots']] for code, b in buildings.items()}
    graph_record = read(FROZEN / 'graph-all.json')
    graph = nx.Graph()
    graph.add_nodes_from(graph_record['nodes'])
    graph.add_edges_from((e['from_node'], e['to_node']) for e in graph_record['edges'])
    return dict(
        features={f['properties']['id']: f for f in record['layers']['shared_boundary_corridors']},
        policy=policy,
        kwargs=dict(
            source_roofs={f['properties']['CODE']: shape(f['geometry']) for f in record['layers']['shared_boundary_source_roofs']},
            group_members={g['id']: set(g['members']) for g in read(FROZEN / 'groups.json')},
            buildings=buildings,
            graph_points={n: shape(v['geometry']) for n, v in graph_record['nodes'].items()},
            main_nodes=set(nx.node_connected_component(graph, 'site:JAD-MAR1076')),
            entry_line=entry_line, road_route_allowed=road_route_allowed,
            road=road_policy(policy['roads'], verge_m=1.0),
        ),
        cache={},
    )


def portal_id(group, a, b, part=0):
    return f'{group}:JAD-MAR-BAT-{a:04d}:JAD-MAR-BAT-{b:04d}:{part}'


EXPECTED = [
    ('G1', 2, 3), ('G1', 3, 4), ('G1', 5, 6), ('G1', 8, 9),
    ('G2', 19, 20),
    ('G3', 33, 34), ('G3', 34, 35), ('G3', 35, 36), ('G3', 36, 37),
    ('G3', 37, 38), ('G3', 38, 39), ('G3', 39, 40), ('G3', 40, 41),
]


def result_for(real, key):
    if key not in real['cache']:
        real['cache'][key] = module().admit_source_portal(real['features'][key], real['policy'], **real['kwargs'])
    return real['cache'][key]


@pytest.mark.parametrize('group,a,b', EXPECTED)
def test_real_authorized_core_reaches_owned_fixed_terminal_from_existing_public_main_graph(real, group, a, b):
    result = result_for(real, portal_id(group, a, b))
    assert result['registry_eligible'] and result['graph_usable']
    assert result['topology'] == 'PUBLIC_BACKBONE_WITH_OPTIONAL_OWNED_FIXED_TERMINALS'
    assert result['coordinates'] == real['features'][result['id']]['geometry']['coordinates']
    assert result['public_end_leads']
    assert any(host['fraction'] > 0 and host['entries'] for host in result['terminal_hosts'])
    assert result['physical_entry_id'] == result['id']
    assert result['maximum_entries_per_group'] == 2
    for end in result['public_end_leads']:
        assert all(lead['node'] in real['kwargs']['main_nodes'] for lead in end['graph_leads'])
        assert all(real['policy']['public_allowed'].buffer(.002).covers(shape(lead['geometry'])) for lead in end['graph_leads'])


@pytest.mark.parametrize('group,a,b,owner,fraction,length', [
    ('G1', 3, 4, 3, 1.0, 7.509238612014594),
    ('G2', 19, 20, 20, .75, 14.895450251068935),
    ('G3', 33, 34, 33, 1.0, 7.09779787348548),
])
def test_three_counterexamples_preserve_fixed_target_and_only_add_exact_core_hosts(real, group, a, b, owner, fraction, length):
    result = result_for(real, portal_id(group, a, b))
    host = next(h for h in result['terminal_hosts'] if h['fraction'] == fraction)
    owner = f'JAD-MAR-BAT-{owner:04d}'
    entry = next(e for e in host['entries'] if e['owner'] == owner)
    assert entry['length_m'] == pytest.approx(length, abs=1e-7)
    assert Point(shape(entry['geometry']).coords[-1]).equals(shape(real['kwargs']['buildings'][owner]['slots'][0]['geometry']))
    assert shape(result['core_geometry']).distance(Point(host['coordinates'])) < 1e-8
    assert max(result['source_core_endpoint_public_gaps_m']) > 10


@pytest.mark.parametrize('group,a,b,part', [('G1', 8, 9, 2), ('G3', 42, 43, 0)])
def test_actual_research_envelope_conflicts_remain_rejected(real, group, a, b, part):
    result = result_for(real, portal_id(group, a, b, part))
    assert not result['registry_eligible'] and not result['graph_usable']
    assert 'CORE_INTERSECTS_RESEARCH_BUILDING_INTERIOR' in result['registry_rejection_reasons']


def test_no_public_endpoint_does_not_invent_long_ground_connector(real):
    result = result_for(real, portal_id('G2', 22, 23))
    assert not result['graph_usable']
    assert not result['public_end_leads']
    assert 'NO_ADMITTED_PUBLIC_MAIN_GRAPH_LEAD' in result['registry_rejection_reasons']


def test_unauthorized_source_core_remains_rejected(real):
    feature = deepcopy(real['features'][portal_id('G1', 3, 4)])
    feature['properties']['authorization'] = 'ASSISTANT_INFERRED'
    result = module().admit_source_portal(feature, real['policy'], **real['kwargs'])
    assert not result['graph_usable']
    assert 'EXPLICIT_SHARED_ENTRY_AUTHORIZATION_REQUIRED' in result['registry_rejection_reasons']


def test_static_or_unknown_core_obstacle_remains_hard_rejection(real):
    key = portal_id('G1', 3, 4)
    policy = real['policy'].copy()
    midpoint = shape(real['features'][key]['geometry']).interpolate(.5, normalized=True)
    policy['other_buildings'] = [*policy['other_buildings'], midpoint.buffer(.3)]
    result = module().admit_source_portal(real['features'][key], policy, **real['kwargs'])
    assert not result['graph_usable']
    assert 'CORE_STATIC_OR_UNKNOWN_INTERSECTION' in result['registry_rejection_reasons']


def test_lead_on_an_isolated_public_island_cannot_authorize_entry(real):
    kwargs = dict(real['kwargs'], main_nodes=set())
    result = module().admit_source_portal(real['features'][portal_id('G1', 3, 4)], real['policy'], **kwargs)
    assert not result['graph_usable']
    assert not result['public_end_leads']


def test_blocked_public_connector_is_not_resurrected_by_candidate_or_numerical_tolerance(real):
    key = portal_id('G1', 3, 4)
    # This independent known obstacle is outside the authorized source core.
    # A stale/optimistic public polygon must never override a current exclusion.
    blocked = Point(543828.42875, 3676211.28755).buffer(.03)
    policy = real['policy'].copy()
    policy['other_buildings'] = [*policy['other_buildings'], blocked]
    result = module().admit_source_portal(real['features'][key], policy, **real['kwargs'])
    assert all(shape(lead['geometry']).intersection(blocked).length <= .001
               for end in result['public_end_leads'] for lead in end['graph_leads'])


def test_one_dimensional_admission_does_not_mutate_policy_or_fixed_facts(real):
    policy = real['policy']
    before = policy['public_allowed'].wkb
    building_facts = deepcopy(real['kwargs']['buildings'])
    cache_before = dict(policy['_entry_cache'])
    result_for(real, portal_id('G1', 3, 4))
    assert policy['public_allowed'].wkb == before
    assert policy['_entry_cache'] == cache_before
    assert real['kwargs']['buildings'] == building_facts


def test_empty_admitted_public_ground_has_json_safe_rejection_instead_of_nan_gap(real):
    policy = dict(real['policy'], public_allowed=shape({'type': 'GeometryCollection', 'geometries': []}))
    result = module().admit_source_portal(real['features'][portal_id('G1', 3, 4)], policy, **real['kwargs'])
    assert not result['graph_usable']
    json.dumps(result, allow_nan=False)


def test_owned_terminal_cannot_erase_explicit_unknown_with_entry_numerical_buffer(real):
    # Known private terminal midpoint; a small exclusion can disappear in the
    # engine's 1mm prepared-geometry buffer, so admission must check it directly.
    unknown = Point(543836.8455316264, 3676198.0380616183).buffer(.00075)
    policy = dict(real['policy'], other_buildings=[*real['policy']['other_buildings'], unknown])
    result = module().admit_source_portal(real['features'][portal_id('G1', 3, 4)], policy, **real['kwargs'])
    assert all(shape(entry['geometry']).intersection(unknown).length <= .001
               for host in result['terminal_hosts'] for entry in host['entries'])


def public_courtyard_case():
    roofs={'A':box(-1,0,0,10),'B':box(0,0,1,10)}
    record=dict(crs='EPSG:32629',routing_policy=dict(building_boundary_tolerance_m=0,ground_boundary_tolerance_m=0),layers=dict(buildings=[dict(properties=dict(CODE=key),geometry=mapping(g)) for key,g in roofs.items()],obstacles_static=[],routing_surface_candidates=[dict(geometry=mapping(box(-2,-2,2,0))),dict(geometry=mapping(box(-2,10,2,12)))],design_scope=[dict(geometry=mapping(box(-5,-5,5,15)))],roads=[dict(geometry=mapping(box(20,20,25,25))) ]))
    policy=admit_surfaces(record)
    feature=dict(properties=dict(id='generic-public-court',group_id='district',owners=['A','B'],authorization='USER_CONFIRMED_SHARED_BOUNDARY_ENTRY',geometry_role='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE',source_refs=[dict(path='immutable-source',sha256='a'*64)]),geometry=mapping(LineString([(0,0),(0,10)])))
    kwargs=dict(source_roofs=roofs,group_members={'district':{'A','B'}},buildings={key:dict(slots=[dict(geometry=mapping(Point(-.5 if key=='A' else .5,5)))]) for key in roofs},graph_points={'main':Point(0,-1),'courtyard':Point(0,11)},main_nodes={'main'},entry_line=lambda *args:None,road_route_allowed=road_route_allowed,road=road_policy(policy['roads'],verge_m=1.))
    return feature,policy,kwargs


def test_public_backbone_can_reach_courtyard_without_an_owner_specific_pbo_host():
    feature,policy,kwargs=public_courtyard_case();before=policy['public_allowed'].wkb
    result=module().admit_source_portal(feature,policy,**kwargs)
    assert result['registry_eligible'] and result['graph_usable']
    assert result['terminal_hosts']==[]
    assert result['topology']=='PUBLIC_BACKBONE_WITH_OPTIONAL_OWNED_FIXED_TERMINALS'
    assert result['public_distribution_proof']['uses_authorized_nonpublic_core'] is True
    assert any(lead['node']=='courtyard' for end in result['public_end_leads'] for lead in end['graph_leads'])
    assert any(lead['node']=='main' for end in result['public_end_leads'] for lead in end['graph_leads'])
    assert policy['public_allowed'].wkb==before


def test_public_courtyard_backbone_still_needs_main_anchor_and_clear_exact_core():
    feature,policy,kwargs=public_courtyard_case()
    no_main=module().admit_source_portal(feature,policy,**dict(kwargs,main_nodes=set()))
    assert not no_main['graph_usable']
    blocked=dict(policy,other_buildings=[box(-.01,4,.01,6)])
    result=module().admit_source_portal(feature,blocked,**kwargs)
    assert not result['graph_usable'] and 'CORE_STATIC_OR_UNKNOWN_INTERSECTION' in result['registry_rejection_reasons']


@pytest.mark.parametrize('cap',[2,3])
def test_portal_metadata_reads_actual_entry_cap_even_when_geometry_is_rejected(cap):
    feature=dict(properties={},geometry=mapping(LineString([(0,0),(0,1)])))
    result=module().admit_source_portal(feature,dict(buildings={},routing_policy=dict(maximum_shared_boundary_entries_per_group=cap)),source_roofs={},group_members={},buildings={},graph_points={},main_nodes=set(),entry_line=lambda *a:None,road_route_allowed=lambda *a:False,road={'verge_m':1.})
    assert result['maximum_entries_per_group']==cap and result['graph_usable'] is False


def test_explicit_plan_false_rejects_source_portal_before_any_old_proof_can_admit_it():
    feature=dict(properties={},geometry=mapping(LineString([(0,0),(0,1)])))
    result=module().admit_source_portal(feature,dict(buildings={},allow_shared_boundary_entry=False),source_roofs={},group_members={},buildings={},graph_points={},main_nodes=set(),entry_line=lambda *a:None,road_route_allowed=lambda *a:True,road={'verge_m':1.})
    assert not result['graph_usable'] and 'SHARED_BOUNDARY_ENTRY_DISABLED' in result['registry_rejection_reasons']
