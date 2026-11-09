from copy import deepcopy

import networkx as nx
import pytest
from shapely.geometry import LineString, Point, box, mapping, shape

import courtyard_entry_routing as routing


def fixture():
    graph = nx.Graph()
    positions = {'root': (-5, 0), 'outside1': (-1, 1), 'outside2': (-1, 3),
                 'inside1': (1, 1), 'inside2': (1, 3), 'host1': (3, 1), 'host2': (3, 3)}
    for name, xy in positions.items():
        graph.add_node(name, geometry=mapping(Point(xy)))
    for a, b in [('root', 'outside1'), ('outside1', 'outside2'),
                 ('outside1', 'inside1'), ('outside2', 'inside2'),
                 ('inside1', 'inside2'), ('inside1', 'host1'), ('inside2', 'host2')]:
        line = LineString([positions[a], positions[b]])
        graph.add_edge(a, b, geometry=mapping(line), length_m=line.length)
    groups = [dict(id='A', buildings=['B1', 'B2'], region=mapping(box(0, 0, 4, 4)))]
    options = {b: [dict(node=n, geometry=mapping(LineString([positions[n], (3.5, y)])), length_m=.5)]
               for b, n, y in [('B1', 'host1', 1), ('B2', 'host2', 3)]}
    return graph, groups, options


def test_single_entry_removes_other_crossings_but_preserves_source_and_both_buildings():
    graph, groups, options = fixture()
    saved = deepcopy(graph)
    restricted, filtered, contract = routing.single_entry_graph(graph, options, groups, strategy='NEAR')
    assert nx.utils.graphs_equal(graph, saved)
    assert set(filtered) == set(options) and all(filtered.values())
    assert nx.has_path(restricted, 'root', 'host1') and nx.has_path(restricted, 'root', 'host2')
    assert sum(restricted.has_edge(a, b) for a, b in [('outside1', 'inside1'), ('outside2', 'inside2')]) == 1
    assert routing.audit_entries([d['geometry'] for _, _, d in restricted.edges(data=True)], contract)['status'] == 'PASS'


def test_public_courtyard_gate_does_not_claim_shared_building_core_identity():
    graph,groups,options=fixture()
    restricted,_,contract=routing.single_entry_graph(graph,options,groups,strategy='NEAR')
    a,b=contract['groups'][0]['gate_edge']
    assert restricted[a][b].get('courtyard_entry_id')=='A'
    assert not restricted[a][b].get('portal_id')
    from generic_portal_routing import selected_portal_policy
    policy=dict(public_allowed=box(-10,-10,10,10),allow_shared_boundary_entry=False)
    assert selected_portal_policy(policy,[],tree=restricted)['_selected_project_portal_ids']==[]


def test_single_entry_guard_rejects_new_shortcut_and_counts_shared_cables_once():
    graph, groups, options = fixture()
    restricted, _, contract = routing.single_entry_graph(graph, options, groups, strategy='NEAR')
    gate = contract['groups'][0]['gate_point']
    assert routing.line_allowed(LineString([(-1, gate[1]), (2, gate[1])]), contract)
    assert not routing.line_allowed(LineString([(-1, 2), (2, 2)]), contract)
    lines = [d['geometry'] for _, _, d in restricted.edges(data=True)]
    result = routing.audit_entries(lines + lines, contract)
    assert result['groups'][0]['entry_count'] == 1
    assert routing.audit_entries(lines + [mapping(LineString([(-1, 2), (2, 2)]))], contract)['status'] == 'FAIL'


def test_group_cannot_claim_single_entry_when_private_route_exits_region():
    graph, groups, options = fixture()
    options['B2'][0]['geometry'] = mapping(LineString([(3, 3), (-2, 3), (3.5, 3)]))
    with pytest.raises(ValueError, match='NO_INTERNAL_ENTRY_OPTIONS'):
        routing.single_entry_graph(graph, options, groups, strategy='NEAR')


def test_long_outside_chord_cannot_pass_through_group():
    graph, groups, options = fixture()
    graph.add_node('far', geometry=mapping(Point(5, 1)))
    graph.add_edge('outside1', 'far', geometry=mapping(LineString([(-1, 1), (5, 1)])), length_m=6)
    restricted, _, _ = routing.single_entry_graph(graph, options, groups, strategy='NEAR')
    assert not restricted.has_edge('outside1', 'far')


def test_missing_or_overlapping_group_members_fail_closed():
    graph, groups, options = fixture()
    with pytest.raises(ValueError, match='GROUP_BUILDING'):
        routing.single_entry_graph(graph, options, [dict(groups[0], buildings=['MISSING'])], strategy='NEAR')
    with pytest.raises(ValueError, match='OVERLAPPING'):
        routing.single_entry_graph(graph, options, groups + [dict(groups[0], id='B')], strategy='NEAR')


def test_shared_strategy_records_actual_common_outside_route_without_price_reads():
    graph, groups, options = fixture()
    _, _, contract = routing.single_entry_graph(graph, options, groups, strategy='SHARED')
    assert contract['strategy'] == 'SHARED' and contract['price_reads'] is False
    assert contract['groups'][0]['members'] == ['B1', 'B2']


def test_inner_facade_touch_is_not_second_external_entry_and_restriction_is_repeatable():
    graph, groups, options = fixture()
    restricted, filtered, contract = routing.single_entry_graph(graph, options, groups, strategy='NEAR')
    lines = [d['geometry'] for _, _, d in restricted.edges(data=True)]
    lines.append(mapping(LineString([(1, 3), (0, 3)])))
    assert routing.audit_entries(lines, contract)['status'] == 'PASS'
    repeated, _ = routing.restrict_to_contract(graph, options, contract)
    assert set(repeated.edges()) == set(restricted.edges())


def test_actual_shared_trunk_uses_selected_tree_not_ranking_proxy():
    graph, groups, options=fixture()
    _, _, contract=routing.single_entry_graph(graph,options,groups,strategy='SHARED')
    # Two groups with different gates reached through the same root stem.
    graph=nx.Graph()
    for a,b,length in [('root','junction',10),('junction','a',3),('junction','b',4)]:
        graph.add_edge(a,b,length_m=length)
    measurement=routing.measure_shared_trunk(graph,['a','b'])
    assert measurement['shared_trunk_m']==10
    assert measurement['branch_lengths_m']==[13,14]


def test_pair_common_entry_preserves_both_children_and_prevents_two_root_approaches():
    graph,groups,options=fixture()
    graph.add_node('right_external',geometry=mapping(Point(-1,9)))
    graph.add_node('right_internal',geometry=mapping(Point(1,9)))
    for a,b in [('outside2','right_external'),('root','right_external'),('right_external','right_internal')]:
        line=LineString([shape(graph.nodes[a]['geometry']),shape(graph.nodes[b]['geometry'])])
        graph.add_edge(a,b,geometry=mapping(line),length_m=line.length)
    options['B3']=[dict(node='right_internal',geometry=mapping(LineString([(1,9),(3,9)])),length_m=2)]
    groups.append(dict(id='B',buildings=['B3'],region=mapping(box(0,8,4,12))))
    child,filtered,contract=routing.single_entry_graph(graph,options,groups,strategy='SHARED')
    paired,_,combined=routing.pair_entry_graph(child,filtered,contract,region=box(-2,-1,5,13))
    assert len(combined['groups'])==3
    assert combined['groups'][-1]['id']=='PAIRED_COMMON_APPROACH'
    assert sum(paired.has_edge('root',n)for n in ['outside1','right_external'])==1
    assert nx.has_path(paired,'root','host1') and nx.has_path(paired,'root','right_internal')


def test_unrelated_private_entry_cannot_create_hidden_second_gate():
    graph,groups,options=fixture()
    options['OTHER']=[dict(node='outside1',geometry=mapping(LineString([(-1,1),(1,2),(-2,2)])),length_m=6),
                      dict(node='outside1',geometry=mapping(LineString([(-1,1),(-2,1)])),length_m=1)]
    _,filtered,_=routing.single_entry_graph(graph,options,groups,strategy='NEAR')
    assert len(filtered['OTHER'])==1 and filtered['OTHER'][0]['length_m']==1


def test_paired_common_pipe_search_keeps_near_host_and_shared_tree_variants():
    assert routing.guide_spec('COURTYARD_NEAR')==('NEAR','MST_NEAR',False)
    assert routing.guide_spec('COURTYARD_SHARED')==('SHARED','MST_SHARED',True)
    assert routing.guide_spec('COURTYARD_PAIRED_NEAR')==('SHARED','MST_NEAR',True)
    assert routing.guide_spec('COURTYARD_SINGLE_SHARED')==('SHARED','MST_SHARED',False)
    with pytest.raises(ValueError):routing.guide_spec('COURTYARD_UNKNOWN')
