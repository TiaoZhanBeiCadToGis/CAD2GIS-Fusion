import importlib.util
from pathlib import Path
import networkx as nx
from shapely.geometry import Point,LineString,box,mapping,shape

def module():
    spec=importlib.util.spec_from_file_location('public_straight_tested',Path(__file__).with_name('public_route_simplification.py'))
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def tree():
    g=nx.Graph()
    for n,xy in {'root':(-2,0),'a':(0,0),'b':(2,1),'c':(4,0),'entry:X':(5,0)}.items():g.add_node(n,geometry=mapping(Point(xy)))
    for a,b in [('root','a'),('a','b'),('b','c'),('c','entry:X')]:
        line=LineString([shape(g.nodes[a]['geometry']),shape(g.nodes[b]['geometry'])]);g.add_edge(a,b,geometry=mapping(line),length_m=line.length,source_id='FRESH')
    g['root']['a']['source_id']='FIXED_SOURCE_PM_ACCESS';g['c']['entry:X']['private_building']='X'
    return g

def test_public_open_ground_takes_legal_chord_keeps_fixed_pm_and_private_entry():
    g=tree();result,proof=module().straighten_public_chains(g,public_validator=box(-10,-10,10,10).covers)
    assert 'b' not in result and result.has_edge('a','c') and nx.is_tree(result)
    assert result['root']['a']==g['root']['a'] and result['c']['entry:X']==g['c']['entry:X']
    assert g.has_node('b') and proof['accepted_chords']==1 and proof['length_saved_m']>0

def test_chord_cannot_cross_building_or_forbidden_road():
    g=tree();allowed=box(-10,-10,10,10).difference(box(1,-.1,3,.3))
    result,proof=module().straighten_public_chains(g,public_validator=allowed.covers)
    assert 'b' in result and proof['accepted_chords']==0
    result,proof=module().straighten_public_chains(g,public_validator=lambda line:False)
    assert nx.utils.graphs_equal(result,g)

def test_real_branch_and_manual_portal_provenance_are_protected():
    g=tree();g['a']['b']['portal_id']='CONFIRMED-GATE'
    result,proof=module().straighten_public_chains(g,public_validator=lambda line:True)
    assert nx.utils.graphs_equal(result,g)
    g=tree();g.add_node('leaf',geometry=mapping(Point(2,3)));g.add_edge('b','leaf',geometry=mapping(LineString([(2,1),(2,3)])),length_m=2)
    result,proof=module().straighten_public_chains(g,public_validator=lambda line:True)
    assert result.degree('b')==3 and nx.is_tree(result)


def test_pm_keeps_multiple_legal_exit_directions_not_only_nearest_host():
    graph=nx.Graph();positions={'west':Point(-5,0),'east':Point(6,0),'bad':Point(0,5)}
    for key,point in positions.items():graph.add_node(key,geometry=mapping(point))
    graph.add_edge('west','east',length_m=11,geometry=mapping(LineString([(-5,0),(6,0)])))
    graph.add_edge('bad','east',length_m=8,geometry=mapping(LineString([(0,5),(6,0)])))
    result=module().attach_legal_pm_access(graph,Point(0,0),positions,
        ground_validator=box(-10,-1,10,1).covers,road_validator=lambda line:True)
    assert graph.has_edge('root','west') and graph.has_edge('root','east')
    assert not graph.has_edge('root','bad') and result['candidate_count']==2


def test_pm_seed_uses_network_reach_and_preserves_frozen_exit_alternatives():
    g=nx.Graph()
    for name,xy in {'root':(0,0),'near':(1,0),'far':(0,3),'target':(0,4)}.items():
        g.add_node(name,geometry=mapping(Point(xy)))
    for a,b,length in [('root','near',1),('root','far',3),('near','target',20),('far','target',1)]:
        g.add_edge(a,b,length_m=length)
    chosen,proof=module().select_pm_exit_seed(g,{'B':[{'node':'target','length_m':1}]})
    assert list(chosen.neighbors('root'))==['far']
    assert g.degree('root')==2 and proof['seed_only'] and proof['pm_hardware_limits_unchanged']
