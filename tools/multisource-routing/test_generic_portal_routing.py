"""Authorized zero-width seams really connect a closed public courtyard."""
from copy import deepcopy
import hashlib
import importlib
from pathlib import Path
import sys

import networkx as nx
import pytest
from shapely.geometry import LineString, Point, box, mapping, shape
from shapely.ops import unary_union
from shapely.ops import substring

from test_design_metric_context import engine


def module():
    return importlib.import_module('generic_portal_routing')


@pytest.fixture
def case(tmp_path,engine):
    reviewed = engine('reviewed_surface_routing')
    ring = box(-10,0,10,20).difference(box(-8,2,8,18))
    roofs = {'A':ring.intersection(box(-10,0,0,20)), 'B':ring.intersection(box(0,0,10,20))}
    scope = box(-12,-3,12,23)
    core = LineString([(0,0),(0,2)])
    path = tmp_path/'frozen-source.json'; path.write_text('authorized frozen reference bytes','utf8')
    refs = [dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())]
    feature = dict(type='Feature',geometry=mapping(core),properties=dict(id='COURT-IN',CODE='COURT-IN',
        physical_entry_id='PHYSICAL-IN',group_id='COURT',owners=['A','B'],
        authorization='USER_CONFIRMED_SHARED_BOUNDARY_ENTRY',geometry_role='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE',
        shared_wall_geometry=mapping(core),source_refs=deepcopy(refs)))
    record = dict(crs='EPSG:32748',routing_policy=dict(allow_shared_boundary_entry=True,
        building_boundary_tolerance_m=0,ground_boundary_tolerance_m=0,maximum_shared_boundary_entries_per_group=2),layers=dict(
        buildings=[dict(properties={'CODE':code},geometry=mapping(g))for code,g in roofs.items()],
        obstacles_static=[],unknown_ground=[],roads=[],design_scope=[dict(geometry=mapping(scope))],
        routing_surface_candidates=[dict(geometry=mapping(scope))],shared_boundary_corridors=[feature],
        shared_boundary_source_roofs=[dict(properties=dict(CODE=code,source_refs=deepcopy(refs)),geometry=mapping(g))for code,g in roofs.items()]))
    policy = reviewed.admit_surfaces(record,tolerance_m=0)
    policy.update(allow_shared_boundary_entry=True,maximum_shared_boundary_entries_per_group=2)
    buildings = {code:dict(units=1,slots=[dict(geometry=mapping(Point(-9 if code=='A'else 9,1)))])for code in roofs}
    points = {'root':Point(0,-1),'outer':Point(0,-2),'court':Point(0,3),'court-side':Point(1,3)}
    graph = nx.Graph()
    for key,p in points.items():graph.add_node(key,geometry=mapping(p))
    for a,b in [('root','outer'),('court','court-side')]:
        line=LineString([points[a],points[b]]);graph.add_edge(a,b,length_m=line.length,geometry=mapping(line))
    return dict(graph=graph,points=points,policy=policy,road=reviewed.road_policy(policy['roads'],verge_m=1.),
        record=record,buildings=buildings,groups=[dict(id='COURT',buildings=['A','B'])],
        entry_line=reviewed.entry_line,road_route_allowed=reviewed.road_route_allowed,path=path,core=core)


def attach(case,**changes):
    kwargs={key:case[key]for key in ('graph','points','policy','road','record','buildings','groups','entry_line','road_route_allowed')}
    kwargs.update(changes)
    return module().attach_project_portals(**kwargs)


def test_exact_authorized_seam_connects_real_closed_courtyard_without_opening_a_strip(case):
    assert not nx.has_path(case['graph'],'root','court')
    baseline=case['policy']['public_allowed'];before=deepcopy(case['record'])
    assert not baseline.covers(case['core'])
    result=attach(case)
    assert nx.has_path(case['graph'],'root','court')
    assert result['gates'][0]['graph_usable']
    assert set(result['entry_options']) <= {'A','B'}
    assert case['record']==before
    assert case['policy']['_portal_base_public'].equals(baseline)
    assert case['policy']['public_allowed'].covers(case['core'])
    assert case['policy']['public_allowed'].area == pytest.approx(baseline.area,abs=1e-10)
    assert not case['policy']['public_allowed'].covers(Point(.0001,1))
    path=nx.shortest_path(case['graph'],'root','court',weight='length_m')
    edges=[case['graph'][a][b]for a,b in zip(path,path[1:])]
    core_edges=[d for d in edges if d.get('portal_id')]
    assert core_edges and all(d['physical_entry_id']=='PHYSICAL-IN' and d['portal_group']=='COURT'for d in core_edges)


@pytest.mark.parametrize('defect,reason', [('authorization','AUTHORIZATION'),('stale_file','SOURCE_HASH'),
    ('stale_roof','FRESH_SOURCE'),('unknown','UNKNOWN'),('third_building','INTERIOR'),('road','ROAD'),('disabled','DISABLED')])
def test_rejected_core_never_connects_courtyard_or_changes_public_allowed(case,defect,reason):
    feature=case['record']['layers']['shared_boundary_corridors'][0]
    if defect=='authorization':feature['properties']['authorization']='ASSISTANT_INFERRED'
    if defect=='stale_file':case['path'].write_text('changed source','utf8')
    if defect=='stale_roof':case['record']['layers']['shared_boundary_source_roofs'][0]['geometry']=mapping(box(-10,0,-.1,20))
    if defect=='unknown':case['record']['layers']['unknown_ground']=[dict(geometry=mapping(box(-.1,.5,.1,1.5)))]
    if defect=='third_building':
        third=box(-.1,.5,.1,1.5);case['policy']['buildings']['THIRD']=third
        case['record']['layers']['shared_boundary_source_roofs'].append(dict(properties=dict(CODE='THIRD',source_refs=deepcopy(feature['properties']['source_refs'])),geometry=mapping(third)))
    if defect=='road':case['road_route_allowed']=lambda line,road:False
    if defect=='disabled':case['policy']['allow_shared_boundary_entry']=False;case['record']['routing_policy']['allow_shared_boundary_entry']=False
    before=case['policy']['public_allowed'].wkb
    result=attach(case)
    assert not nx.has_path(case['graph'],'root','court')
    assert not any(g['graph_usable']for g in result['gates'])
    reasons=[r for g in result['gates']for r in g['registry_rejection_reasons']]
    assert any(reason in r for r in reasons),reasons
    assert case['policy']['public_allowed'].wkb==before


def test_cross_pm_or_missing_owner_stays_pending_with_original_source_facts(case):
    before=deepcopy(case['record']);owned={'A':case['buildings']['A']}
    result=attach(case,buildings=owned)
    assert not nx.has_path(case['graph'],'root','court')
    assert result['pending'] and any('ROOT_SCOPE' in row['reason']for row in result['pending'])
    assert case['record']==before


def test_restore_policy_uses_only_tree_selected_cores_and_keeps_two_entry_limit(case):
    result=attach(case)
    selected=module().selected_portal_policy(case['policy'],result['gates'],selected=[])
    assert selected['public_allowed'].equals(case['policy']['_portal_base_public'])
    tree=case['graph'].edge_subgraph(nx.utils.pairwise(nx.shortest_path(case['graph'],'root','court'))).copy()
    selected=module().selected_portal_policy(case['policy'],result['gates'],tree=tree)
    assert selected['public_allowed'].covers(case['core'])
    assert selected['public_allowed'].area==case['policy']['_portal_base_public'].area
    assert selected['maximum_shared_boundary_entries_per_group']==2
    gates=[]
    for i in range(3):
        gate=deepcopy(result['gates'][0]);gate['id']=f'g{i}';gate['physical_entry_id']=f'p{i}';gates.append(gate)
    with pytest.raises(ValueError,match='QUOTA'):
        module().selected_portal_policy(case['policy'],gates,selected=['g0','g1','g2'])


def test_core_needs_a_real_main_component_anchor(case):
    case['points']['root']=Point(100,100);case['points']['outer']=Point(101,100)
    result=attach(case)
    assert not nx.has_path(case['graph'],'root','court')
    assert any('MAIN_GRAPH_LEAD' in r for g in result['gates']for r in g['registry_rejection_reasons'])


def test_manual_block_cannot_be_bypassed_by_an_otherwise_public_portal_lead(case):
    case['record']['manual_revision']=dict(passage_blocks=[dict(properties=dict(CODE='BLOCK',action='BLOCK'),
        geometry=mapping(LineString([(-2,-.5),(2,-.5)])))])
    result=attach(case)
    assert not nx.has_path(case['graph'],'root','court')
    assert not any(g['graph_usable']for g in result['gates'])


def test_repeated_attach_revalidates_sources_and_revokes_stale_core(case):
    first=attach(case)
    count=len(case['graph'])
    second=attach(case)
    assert len(case['graph'])==count and nx.has_path(case['graph'],'root','court')
    assert len(first['entry_options']['A'])==len(second['entry_options']['A'])
    case['path'].write_text('newer source bytes','utf8')
    rejected=attach(case)
    assert not nx.has_path(case['graph'],'root','court')
    assert rejected['pending']
    assert case['policy']['public_allowed'].equals(case['policy']['_portal_base_public'])


def test_inline_sources_are_hash_checked_without_reading_a_default_project(case):
    payload={'authority':'explicit inline test source'}
    digest=hashlib.sha256(__import__('json').dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    ref=dict(path='inline:approved-source',sha256=digest)
    case['record']['inline_sources']={ref['path']:payload}
    for row in [*case['record']['layers']['shared_boundary_corridors'],*case['record']['layers']['shared_boundary_source_roofs']]:
        row['properties']['source_refs']=[deepcopy(ref)]
    assert attach(case)['gates'][0]['graph_usable']
    case['record']['inline_sources'][ref['path']]['authority']='unreviewed change'
    assert not attach(case)['gates'][0]['graph_usable']


def test_global_cap_cannot_exceed_two_and_explicit_one_is_retained(case):
    case['record']['routing_policy']['maximum_shared_boundary_entries_per_group']=3
    case['policy']['maximum_shared_boundary_entries_per_group']=3
    assert attach(case)['maximum_entries_per_group']==2
    case['record']['routing_policy']['maximum_shared_boundary_entries_per_group']=1
    assert attach(case)['maximum_entries_per_group']==1


def test_replay_restores_candidates_but_requires_a_selected_tree(case):
    result=attach(case)
    restored=module().restore_project_portals(case['policy'],case['record'],result['gates'])
    assert restored['public_allowed'].equals(case['policy']['_portal_base_public'])
    assert restored['_project_portal_gates']==result['gates']
    assert module().selected_portal_policy(restored,result['gates'],selected=['COURT-IN'])['public_allowed'].covers(case['core'])


@pytest.mark.parametrize('defect',['file','roof','authorization','unknown','block','disabled'])
def test_replay_rejects_stale_accepted_gates_without_rebuilding_graph(case,defect):
    result=attach(case);before=len(case['graph'])
    if defect=='file':case['path'].write_text('external mutation','utf8')
    if defect=='roof':case['policy']['buildings']['A']=box(-10,0,-1,20)
    if defect=='authorization':case['record']['layers']['shared_boundary_corridors'][0]['properties']['authorization']='NONE'
    if defect=='unknown':case['record']['layers']['unknown_ground']=[dict(geometry=mapping(box(-.1,.5,.1,1.5)))]
    if defect=='block':case['record']['manual_revision']=dict(passage_blocks=[dict(properties=dict(action='BLOCK'),geometry=mapping(LineString([(-1,-.5),(1,-.5)])))])
    if defect=='disabled':case['record']['routing_policy']['allow_shared_boundary_entry']=False
    with pytest.raises(ValueError,match='PROJECT_PORTAL|SHARED_BOUNDARY'):
        module().restore_project_portals(case['policy'],case['record'],result['gates'])
    assert len(case['graph'])==before


def test_selected_policy_recognizes_exact_core_after_real_planarization(case,engine):
    result=attach(case)
    tree=case['graph'].edge_subgraph(nx.utils.pairwise(nx.shortest_path(case['graph'],'root','court'))).copy()
    solver=engine('actual_entry_routing')
    planar,_=solver.planarize_public_tree(tree,'root',{'court'})
    assert not any(d.get('portal_id')for _,_,d in planar.edges(data=True))
    selected=module().selected_portal_policy(case['policy'],result['gates'],tree=planar)
    assert selected['_selected_project_portal_ids']==['COURT-IN']
    assert selected['public_allowed'].covers(case['core'])


@pytest.mark.parametrize('line',[LineString([(-1,1),(1,1)]),LineString([(.000001,0),(.000001,2)]),LineString([(.0005,0),(.0005,2)])])
def test_selection_recovery_does_not_count_crossing_or_nearby_parallel_lines(case,line):
    result=attach(case);tree=nx.Graph()
    tree.add_edge('a','b',geometry=mapping(line))
    selected=module().selected_portal_policy(case['policy'],result['gates'],tree=tree)
    assert selected['_selected_project_portal_ids']==[]
    assert selected['public_allowed'].equals(case['policy']['_portal_base_public'])


def test_pending_geometry_cannot_turn_existing_public_line_into_a_selected_portal(case):
    result=attach(case)
    rejected=deepcopy(result['gates'][0]);rejected.update(id='REJECTED',registry_eligible=False,graph_usable=False,
        core_geometry=mapping(LineString([(0,-1),(0,-2)])))
    tree=nx.Graph();tree.add_edge('root','outer',geometry=rejected['core_geometry'])
    selected=module().selected_portal_policy(case['policy'],[rejected],tree=tree)
    assert selected['_selected_project_portal_ids']==[]
    assert selected['public_allowed'].equals(case['policy']['_portal_base_public'])
    tree['root']['outer']['portal_id']='REJECTED'
    with pytest.raises(ValueError,match='UNADMITTED'):
        module().selected_portal_policy(case['policy'],[rejected],tree=tree)


def test_source_file_sha_is_not_replaced_by_an_analysis_payload_sha(case):
    for row in [*case['record']['layers']['shared_boundary_corridors'],*case['record']['layers']['shared_boundary_source_roofs']]:
        row['properties']['source_refs'][0]['analysis_sha256']='a'*64
    result=attach(case)
    assert result['gates'][0]['graph_usable']
    assert module().restore_project_portals(case['policy'],case['record'],result['gates'])


def test_source_substrings_are_allowed_by_numeric_identity_without_a_buffer_strip(case):
    core=LineString([(543941.4751713406,3676131.8545965776),(543939.5244478121,3676120.1975324308)])
    gate=dict(id='SOURCE',core_geometry=mapping(core),registry_eligible=True,graph_usable=True)
    base=box(0,0,1,1)
    parts=[substring(core,i*core.length/4,(i+1)*core.length/4)for i in range(4)]
    assert any(not core.covers(line)for line in parts)
    assert all(module().core_line_allowed(line,base,[gate])for line in parts)
    assert not module().core_line_allowed(parts[0],base,[dict(gate,graph_usable=False)])
    for gap in (1e-6,.0005):
        shifted=LineString([(x+gap,y)for x,y in parts[0].coords])
        assert not module().core_line_allowed(shifted,base,[gate])
    crossing=LineString([(543940,3676120),(543940,3676135)])
    assert not module().core_line_allowed(crossing,base,[gate])


def test_selection_uses_robust_source_substring_overlap_after_metadata_loss(case,engine):
    result=attach(case);gate=result['gates'][0]
    core=LineString([(543941.4751713406,3676131.8545965776),(543939.5244478121,3676120.1975324308)])
    gate['core_geometry']=mapping(core);tree=nx.Graph()
    tree.add_edge('a','b',geometry=mapping(substring(core,.25*core.length,.5*core.length)))
    selected=module().selected_portal_policy(case['policy'],[gate],tree=tree)
    assert selected['_selected_project_portal_ids']==[gate['id']]
    divided=nx.Graph()
    names=['root','one','two','three','entry']
    for index,name in enumerate(names):divided.add_node(name,geometry=mapping(core.interpolate(index/4,normalized=True)))
    for index,(a,b)in enumerate(zip(names,names[1:])):
        line=substring(core,index*core.length/4,(index+1)*core.length/4)
        divided.add_edge(a,b,geometry=mapping(line),length_m=line.length)
    planar,_=engine('actual_entry_routing').planarize_public_tree(divided,'root',{'entry'})
    assert module().selected_portal_policy(case['policy'],[gate],tree=planar)['_selected_project_portal_ids']==[gate['id']]


def test_public_lead_repairs_use_existing_exact_boundary_vertex_without_endpoint_moves():
    base=box(-2,-2,2,2).difference(box(-.5,0,.5,1))
    line=LineString([(-1,.001),(1,-.001)])
    assert not base.covers(line)and base.buffer(.002).covers(line)
    repaired,audit=module().repair_public_lead(line,base,lambda candidate:True)
    assert repaired is not None and base.covers(repaired)
    assert repaired.coords[0]==line.coords[0]and repaired.coords[-1]==line.coords[-1]
    assert list(repaired.coords)[1]in list(base.boundary.geoms[1].coords)
    assert audit['status']=='EXACT_BOUNDARY_BEND'
    omitted,audit=module().repair_public_lead(line,base,lambda candidate:False)
    assert omitted is None and audit['status']=='OMITTED_NO_EXACT_LEGAL_PUBLIC_LEAD'


def test_public_lead_repair_preserves_original_fifteen_metre_policy():
    line=LineString([(-8,0),(8,0)])
    repaired,audit=module().repair_public_lead(line,box(-10,-10,10,10),lambda candidate:True)
    assert repaired is None and audit['status']=='OMITTED_NO_EXACT_LEGAL_PUBLIC_LEAD'


def test_group_hull_boundary_contact_is_external_without_expanding_permission(case):
    before=case['policy']['public_allowed'];result=attach(case);gate=result['gates'][0]
    assert gate['quota_role']=='EXTERNAL_SHARED_BOUNDARY'
    assert gate['quota_counting_evidence']['basis']=='EXISTING_BUILDING_HULL_COUNTING_LINE_ONLY'
    assert gate['quota_counting_evidence']['boundary_distance_m']==pytest.approx(0)
    assert case['policy']['public_allowed'].equals(before.union(case['core']))


def test_declared_counting_region_exempts_only_internal_shared_wall(case):
    case['groups'][0]['region']=mapping(box(-11,-1,11,21))
    result=attach(case);gate=result['gates'][0]
    assert gate['quota_role']=='INTERNAL_SHARED_BOUNDARY'
    assert gate['quota_counting_evidence']['basis']=='DECLARED_GROUP_REGION_COUNTING_LINE_ONLY'
    assert gate['quota_counting_evidence']['boundary_distance_m']>.001
    copies=[]
    for i in range(3):
        row=deepcopy(gate);row.update(id=f'i{i}',physical_entry_id=f'p{i}');copies.append(row)
    selected=module().selected_portal_policy(case['policy'],copies,selected=[g['id']for g in copies])
    assert len(selected['_selected_project_portal_ids'])==3
    assert selected['maximum_shared_boundary_entries_per_group']==2
    for i in range(2):
        row=deepcopy(gate);row.update(id=f'e{i}',physical_entry_id=f'external{i}',quota_role='EXTERNAL_SHARED_BOUNDARY');copies.append(row)
    assert len(module().selected_portal_policy(case['policy'],copies,selected=[g['id']for g in copies])['_selected_project_portal_ids'])==5
    row=deepcopy(copies[-1]);row.update(id='e2',physical_entry_id='external2');copies.append(row)
    with pytest.raises(ValueError,match='QUOTA'):
        module().selected_portal_policy(case['policy'],copies,selected=[g['id']for g in copies])


def test_explicit_source_external_role_cannot_be_reclassified_internal(case):
    case['groups'][0]['region']=mapping(box(-11,-1,11,21))
    case['record']['layers']['shared_boundary_corridors'][0]['properties']['quota_role']='EXTERNAL_SHARED_BOUNDARY'
    gate=attach(case)['gates'][0]
    assert gate['quota_role']=='EXTERNAL_SHARED_BOUNDARY'
    assert gate['quota_counting_evidence']['source_explicit_external']


@pytest.mark.parametrize('distance,role',[(.0005,'EXTERNAL_SHARED_BOUNDARY'),(.001,'EXTERNAL_SHARED_BOUNDARY'),(.0011,'INTERNAL_SHARED_BOUNDARY')])
def test_internal_classification_needs_strictly_more_than_one_mm_boundary_clearance(case,distance,role):
    case['groups'][0]['region']=mapping(box(-11,-distance,11,21))
    assert attach(case)['gates'][0]['quota_role']==role


def test_complete_group_counting_inventory_includes_foreign_roofs_in_static_layer(case):
    case['groups'][0]['buildings'].append('C')
    extra=dict(properties=dict(CODE='C'),geometry=mapping(box(-1,-2,1,-1)))
    case['record']['layers']['obstacles_static'].append(extra)
    gate=attach(case)['gates'][0]
    assert gate['graph_usable']
    assert gate['quota_role']=='INTERNAL_SHARED_BOUNDARY'
    assert gate['quota_counting_evidence']['complete_current_building_facts']


def test_incomplete_counting_inventory_is_counted_and_explicitly_pending(case):
    case['groups'][0]['buildings'].append('MISSING')
    result=attach(case);gate=result['gates'][0]
    assert gate['graph_usable']and gate['quota_role']=='EXTERNAL_SHARED_BOUNDARY'
    assert not gate['quota_counting_evidence']['complete_current_building_facts']
    assert any('COUNTING' in row['reason']for row in result['pending'])


@pytest.mark.parametrize('change',['role','declared_region','member_geometry','group_membership'])
def test_restore_rechecks_counting_role_region_and_full_current_facts(case,change):
    case['groups'][0]['region']=mapping(box(-11,-1,11,21))
    case['groups'][0]['buildings'].append('C')
    case['record']['layers']['obstacles_static'].append(dict(properties=dict(CODE='C'),geometry=mapping(box(30,30,31,31))))
    result=attach(case);gates=deepcopy(result['gates'])
    assert gates[0]['quota_role']=='INTERNAL_SHARED_BOUNDARY'
    assert module().restore_project_portals(case['policy'],case['record'],gates,groups=case['groups'])
    if change=='role':gates[0]['quota_role']='VISIBLE_PUBLIC_OPENING'
    if change=='declared_region':case['groups'][0]['region']=mapping(box(-10,0,10,20))
    if change=='member_geometry':case['record']['layers']['obstacles_static'][0]['geometry']=mapping(box(31,31,32,32))
    if change=='group_membership':case['groups'][0]['buildings'].remove('C')
    with pytest.raises(ValueError,match='PROJECT_PORTAL'):
        module().restore_project_portals(case['policy'],case['record'],gates,groups=case['groups'])


def _portfolio_gate(identifier,group='G',role='EXTERNAL_SHARED_BOUNDARY',physical=None):
    return dict(id=identifier,group_id=group,quota_role=role,physical_entry_id=physical or identifier,
        registry_eligible=True,graph_usable=True)


def test_portal_subsets_enumerates_physical_external_choices_and_keeps_internal():
    gates=[_portfolio_gate('a'),_portfolio_gate('a-piece',physical='a'),_portfolio_gate('b'),_portfolio_gate('c'),
        _portfolio_gate('inside',role='INTERNAL_SHARED_BOUNDARY'),_portfolio_gate('open',role='VISIBLE_PUBLIC_OPENING')]
    result=module().portal_subsets(gates)
    assert len(result['portfolios'])==3
    assert {tuple(row['allowed_external_ids'])for row in result['portfolios']}=={('a','a-piece','b'),('a','a-piece','c'),('b','c')}
    assert result['always_allowed_portal_ids']==['inside','open']
    assert result['audit']['total_possible_portfolios']==3 and not result['audit']['bounded']
    assert not result['audit']['optimality_claimed']


def test_portal_subsets_includes_all_when_feasible_and_reports_bounded_search():
    assert module().portal_subsets([_portfolio_gate('a')])['portfolios'][0]['allowed_external_ids']==['a']
    gates=[_portfolio_gate(f'{group}-{i}',group)for group in ('A','B')for i in range(4)]
    before=deepcopy(gates);result=module().portal_subsets(gates,maximum_portfolios=5)
    assert len(result['portfolios'])==5 and result['audit']['bounded']
    assert result['audit']['total_possible_portfolios']==36
    assert gates==before
    assert len({tuple(row['allowed_external_ids'])for row in result['portfolios']})==5
    assert module().portal_subsets([])['portfolios'][0]['allowed_external_ids']==[]


@pytest.mark.parametrize('kwargs',[dict(maximum=3),dict(maximum=0),dict(maximum_portfolios=0),dict(maximum_portfolios=33)])
def test_portal_subset_bounds_cannot_widen_or_disable_policy(kwargs):
    with pytest.raises(ValueError,match='PROJECT_PORTAL'):
        module().portal_subsets([_portfolio_gate('a')],**kwargs)


def test_restrict_portal_graph_removes_only_owned_excluded_external_candidates():
    gates=[_portfolio_gate('a'),_portfolio_gate('b'),_portfolio_gate('i',role='INTERNAL_SHARED_BOUNDARY')]
    graph=nx.Graph()
    graph.add_edges_from([('root','ordinary'),('ordinary','pa'),('ordinary','pb'),('ordinary','pi'),('pb','island')])
    for node,portal in [('pa','a'),('pb','b'),('pi','i')]:graph.nodes[node].update(portal_id=portal,project_portal_owned=True)
    graph.nodes['ordinary'].update(portal_id='b',project_portal_owned=False,source_fixed=True)
    options=dict(A=[dict(node='pa',portal_id='a',requires_selected_portal=True),dict(node='pb',portal_id='b',requires_selected_portal=True),
        dict(node='pi',portal_id='i',requires_selected_portal=True),dict(node='ordinary'),dict(node='island')])
    original_nodes=set(graph);before=deepcopy(options)
    result=module().restrict_portal_graph(graph,options,gates,{'a'})
    assert result['feasible']and set(result['graph'])==original_nodes-{'pb'}
    assert set(graph)==original_nodes and options==before
    assert [row['node']for row in result['options']['A']]==['pa','pi','ordinary']
    assert 'island'in result['graph']and result['audit']['unreachable_nodes']==['island']
    assert any('DISCONNECTED' in row['reason']for row in result['reasons'])


def test_restrict_portal_graph_reports_missing_required_entry_without_route_invention():
    graph=nx.Graph();graph.add_edge('root','pb');graph.nodes['pb'].update(portal_id='b',project_portal_owned=True)
    result=module().restrict_portal_graph(graph,dict(A=[dict(node='pb',portal_id='b',requires_selected_portal=True)]),[_portfolio_gate('b')],set())
    assert not result['feasible']and result['options']['A']==[]
    assert set(result['graph'])=={'root'}
    assert any(row.get('building')=='A'and'MISSING_ENTRY'in row['reason']for row in result['reasons'])
    with pytest.raises(ValueError,match='PROJECT_PORTAL'):
        module().restrict_portal_graph(graph,{},[_portfolio_gate('b')],{'UNKNOWN'})


def test_restrict_portal_graph_fails_closed_if_excluded_candidate_is_marked_source_fixed():
    graph=nx.Graph();graph.add_edge('root','source')
    graph.nodes['source'].update(portal_id='b',project_portal_owned=True,source_fixed=True)
    result=module().restrict_portal_graph(graph,dict(A=[dict(node='root')]),[_portfolio_gate('b')],set())
    assert not result['feasible']and'source'in result['graph']
    assert result['audit']['removed_candidate_nodes']==[]
    assert any('SOURCE_FIXED'in row['reason']for row in result['reasons'])
