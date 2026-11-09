from pathlib import Path
import importlib.util
import json
import os
import shutil
from copy import deepcopy
import sys

import pytest
from shapely.geometry import Point, box, mapping,LineString

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('plan_solver_tested',HERE/'plan_solver.py')
solver=importlib.util.module_from_spec(spec);spec.loader.exec_module(solver)

def test_request_paths_resolve_against_manifest_not_cwd(tmp_path,monkeypatch):
    request=tmp_path/'bundle'/'request.json';request.parent.mkdir()
    request.write_text(json.dumps(dict(engine_root='../engine',input_directory='inputs',output_directory='out',contract_path='contract.json',support_directory='support',surface_directory='surfaces')),'utf8')
    monkeypatch.chdir(tmp_path)
    r=solver.config(request)
    assert r['engine_root']==tmp_path/'engine'
    assert r['input_directory']==request.parent/'inputs'
    assert r['surface_directory']==request.parent/'surfaces'

def test_foreign_ownership_overlap_is_not_a_terminal_exception():
    root=HERE.parents[1]
    engine=root/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'
    sys.path.insert(0,str(engine))
    from cad2gis.design.reviewed_surface_routing import admit_surfaces,entry_line
    def feature(code,g):return dict(properties=dict(CODE=code),geometry=mapping(g))
    r=dict(crs='EPSG:32629',routing_policy=dict(building_boundary_tolerance_m=0,ground_boundary_tolerance_m=0),layers=dict(buildings=[feature('owner',box(0,0,2,2)),feature('foreign',box(1.5,0,3,2))],obstacles_static=[],routing_surface_candidates=[feature('ground',box(-2,-2,4,4).difference(box(0,0,3,2)))],design_scope=[feature('scope',box(-2,-2,4,4))],roads=[]))
    policy=admit_surfaces(r);target=Point(1.8,1);policy['fixed_entry_points']={'owner':[target]}
    assert entry_line(Point(-1,1),target,'owner',policy) is None
    assert policy['tolerance_m']==0

def test_orchestrator_plan_phase_arguments_match_solver_cli():
    path=HERE.parents[1]/'project/cad2gis/design/multisource_routing_job.py'
    spec=importlib.util.spec_from_file_location('plan_orchestrator_tested',path)
    job=importlib.util.module_from_spec(spec);spec.loader.exec_module(job)
    phases=[p for p in job.plan_phases('Plan') if p['script']=='plan_solver.py']
    assert {p['key'] for p in phases}>={'init','graph','choose','prepare','deliver'}
    modes=set()
    for p in phases:
        arguments=[x.replace('{request}','request.json') for x in p['arguments']]
        phase,request,args=solver.parse_cli(arguments)
        assert request=='request.json'
        if args:modes.add(args[0])
        if phase in {'screen','replay','portfolio','portfolio_review'}:assert args[0] in {'COST','LENGTH'}
    assert modes=={'COST','LENGTH'}

def test_solver_proof_rejects_stale_nine_category_evidence(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(HERE.parents[1]/'.codex-build/plan-group-portals'))
    from constraint_gate import bind_proof
    contract=tmp_path/'contract.json';contract.write_text('{}','utf8')
    out=tmp_path/'solve';dest=out/'delivery/LENGTH';dest.mkdir(parents=True);(out/'inputs').mkdir()
    package=dict(publication_status='PROVISIONAL',layers={'SITE':[]},goal_candidate=dict(mode_generated='LENGTH'))
    audit=bind_proof(dict(eligible_for_selection=True,categories={str(i):'PASS' for i in range(1,10)},details=dict(fixed_geometry={'SITE':dict(source=3,retained=3)})),package,solver.sha(contract))
    well=bind_proof(dict(completed=True),package,solver.sha(contract))
    values={'design-records.json':package,'constraint-audit.json':audit,'constraint-well-review.json':well,'verification.json':{'status':'PASS'},'accounting.json':{'total_mad':42},'well-review-ledger.json':{},'network.json':{}}
    for name,value in values.items():solver.dump(dest/name,value)
    proof=solver.solver_proof(out,dest,'LENGTH',dict(contract_path=contract))
    assert proof['price_free_selection'] and proof['fixed_source_geometry_preserved']
    assert proof['files_sha256']['design-records.json']==solver.sha(dest/'design-records.json')
    package['layers']['SITE'].append({'changed':True});solver.dump(dest/'design-records.json',package)
    with pytest.raises(ValueError,match='CURRENT_NINE_CATEGORY_PROOF_REQUIRED'):
        solver.solver_proof(out,dest,'LENGTH',dict(contract_path=contract))

def test_explicit_unknown_blocks_private_lead_even_inside_owners_scope(tmp_path,monkeypatch):
    root=HERE.parents[1];engine=root/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'
    monkeypatch.setenv('FIBERWEAVE_SOLVER_ENGINE',str(engine))
    monkeypatch.syspath_prepend(str(root/'.codex-build/plan-group-portals'))
    shutil.copy2(root/'.codex-build/plan-group-portals/experiment.py',tmp_path/'experiment.py')
    solver.patch_policy_snapshot(tmp_path)
    spec=importlib.util.spec_from_file_location('unknown_policy_tested',tmp_path/'experiment.py');experiment=importlib.util.module_from_spec(spec);spec.loader.exec_module(experiment)
    def feature(code,g):return dict(properties=dict(CODE=code),geometry=mapping(g))
    unknown=box(-.5,.5,.5,1.5)
    record=dict(crs='EPSG:32629',routing_policy=dict(building_boundary_tolerance_m=0,ground_boundary_tolerance_m=0),layers=dict(buildings=[feature('owner',box(0,0,2,2))],obstacles_static=[],unknown_ground=[feature('unknown',unknown)],routing_surface_candidates=[feature('ground',box(-2,-2,4,4).difference(box(0,0,2,2)))],design_scope=[feature('scope',box(-2,-2,4,4))],roads=[]))
    policy=experiment.normalized_policy(record);target=Point(1,1);policy['fixed_entry_points']={'owner':[target]}
    assert not policy['public_allowed'].intersects(unknown.buffer(-.01))
    from cad2gis.design.reviewed_surface_routing import entry_line
    assert entry_line(Point(-1,1),target,'owner',policy) is None

def test_confirmed_core_is_retained_without_inventing_missing_public_leads():
    a,b='JAD-MAR-BAT-0001','JAD-MAR-BAT-0002';core=LineString([(0,0),(0,2)])
    def feature(code,g):return dict(properties=dict(CODE=code),geometry=mapping(g))
    source=[feature(a,box(-2,0,0,2)),feature(b,box(0,0,2,2))]
    feature_core=dict(geometry=mapping(core),properties=dict(CODE='G1:CORE001',group_id='G1',owners=[a,b],authorization='USER_CONFIRMED_SHARED_BOUNDARY_ENTRY',geometry_role='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE',source_refs=[dict(path='source-roofs.json',sha256='a'*64)]))
    record=dict(layers=dict(shared_boundary_corridors=[feature_core],shared_boundary_source_roofs=source))
    policy=dict(buildings={a:box(-2,0,.2,2),b:box(-.2,0,2,2)},other_buildings=[],roads=box(10,10,12,12),public_allowed=box(-3,-3,3,3).difference(box(-2,0,2,2)),scope=box(-3,-3,3,3))
    admitted=solver.merge_explicit_corridors([],record,policy)[0]
    assert admitted['registry_eligible']
    policy['public_allowed']=box(-3,-3,3,-.5)
    pending=solver.merge_explicit_corridors([],record,policy)[0]
    assert not pending['registry_eligible']
    assert pending['coordinates']==list(core.coords)
    assert 'SOURCE_CORE_ENDPOINT_NOT_ON_ADMITTED_PUBLIC_GROUND' in pending['registry_rejection_reasons']

def test_routing_aoi_does_not_rewrite_service_boundary_or_terminal_pm():
    zone=box(500000,3600000,500010,3600010)
    source=dict(crs='EPSG:32629',layers=dict(ZNRO=[dict(geometry=mapping(zone))]))
    package=dict(crs='EPSG:32629',layers=dict(ZNRO=[dict(geometry=mapping(zone))],ZPM=[dict(properties=dict(REF_SRO='PM1'),geometry=mapping(box(500000,3600000,500005,3600010))),dict(properties=dict(REF_SRO='PM2'),geometry=mapping(box(500005,3600000,500010,3600010)))],BOITE=[dict(properties=dict(TYPE='PBO',CODE='PBO1',REF_PM='PM1'),geometry=mapping(Point(500001,3600001)))],CABLE=[dict(geometry=mapping(LineString([(499990,3600000),(500001,3600001)])))]))
    before=deepcopy(source)
    assert solver.check_service_boundaries(package,source)['source_znro_unchanged']
    assert source==before
    changed=deepcopy(package);changed['layers']['ZNRO'][0]['geometry']=mapping(box(499990,3599990,500020,3600020))
    with pytest.raises(ValueError,match='ROUTING_AOI_MUST_NOT_REPLACE_SOURCE_ZNRO'):
        solver.check_service_boundaries(changed,source)
    changed=deepcopy(package);changed['layers']['BOITE'][0]['properties']['REF_PM']='PM2'
    with pytest.raises(ValueError,match='FIXED_PBO_SERVICE_ZONE_OR_PM_MISMATCH'):
        solver.check_service_boundaries(changed,source)

def test_length_optical_search_does_not_read_any_prices(monkeypatch):
    import networkx as nx
    from cad2gis.design import joint_distribution_tree as joint
    class ForbiddenPrices(dict):
        def __getitem__(self,key):raise AssertionError('LENGTH read a monetary price')
    monkeypatch.setattr(joint,'FO_PRICES',ForbiddenPrices())
    tree=nx.Graph();tree.add_edge('PM','junction',length_m=10.);tree.add_edge('junction','entry:A',length_m=5.);tree.add_edge('junction','entry:B',length_m=6.)
    for node in tree:tree.nodes[node]['support_cost_mad']='FORBIDDEN_IN_LENGTH'
    result=joint.optimize_distribution_tree(tree,'PM',{'entry:A':dict(units=10,ports=12),'entry:B':dict(units=10,ports=12)},mode='LENGTH',seconds=.2,price_supports=True)
    assert result['status']=='PASS'
    assert result['cost_components']=={}
    assert result['objective']==pytest.approx(result['civil_m']+result['optical_cable_m'])

def test_reference_source_core_is_not_a_granted_physical_portal(tmp_path):
    shutil.copy2(HERE.parents[1]/'.codex-build/plan-group-portals/shared_boundary_portals.py',tmp_path/'shared_boundary_portals.py')
    solver.patch_portal_audit_snapshot(tmp_path)
    spec=importlib.util.spec_from_file_location('physical_portal_audit_tested',tmp_path/'shared_boundary_portals.py');portals=importlib.util.module_from_spec(spec);spec.loader.exec_module(portals)
    line=LineString([(0,0),(0,2)]);gate=dict(id='G1:source',group_id='G1',coordinates=list(line.coords),shared_wall_coordinates=list(line.coords),registry_eligible=False,graph_usable=False)
    result=portals.audit_portals([line],[gate],maximum_per_group=0)
    assert result['counts']=={'G1':0}
    assert result['reference_only_core_count']==1
    actual=dict(gate,registry_eligible=True,graph_usable=True)
    result=portals.audit_portals([line],[actual],maximum_per_group=0)
    assert result['status']=='FAIL' and result['counts']=={'G1':1}

def test_well_parent_cache_is_invalidated_after_accepting_new_parent_objects():
    from types import SimpleNamespace
    calls=dict(validate=0,routes=0,support=0)
    def validate(parent):calls['validate']+=1;return parent['version']
    def routes(parent,physical):calls['routes']+=1;return (parent['version'],physical['version'])
    def support(point,points):calls['support']+=1;return points['anchor']
    module=SimpleNamespace(validate_field_convergence=validate,_routes=routes,_support=support)
    solver.memoize_current_well_parent(module)
    parent={'version':1};physical={'version':1};points={'anchor':'old'}
    for _ in range(2):
        assert module.validate_field_convergence(parent)==1
        assert module._routes(parent,physical)==(1,1)
        assert module._support(Point(0,0),points)=='old'
    assert calls==dict(validate=1,routes=1,support=1)
    assert module.validate_field_convergence({'version':2})==2
    assert module._routes({'version':2},{'version':2})==(2,2)
    assert module._support(Point(0,0),{'anchor':'new'})=='new'
    assert calls==dict(validate=2,routes=2,support=2)


def test_candidate_specs_preserve_unique_building_pm_without_group_lock():
    assignments={'GROUP0':dict(ownership={'A':'PM1','B':'PM1'},ports={'PM1':24}),
                 'CURRENT':dict(ownership={'A':'PM1','B':'PM2'},ports={'PM1':12,'PM2':12})}
    specs={'ROOT_CURRENT':dict(assignment='CURRENT',tree_strategy='ROOT')}
    selected=solver.expand_candidate_assignments(assignments,specs)
    assert selected['ROOT_CURRENT']['ownership']=={'A':'PM1','B':'PM2'}
    assert selected['GROUP0']==assignments['GROUP0']
    assert 'ROOT_CURRENT' not in assignments


def test_partition_archive_is_replayed_with_diverse_district_combinations():
    plans={'PM1':[{'groups':[{'targets':['A','B']}],'score':100},
                  {'groups':[{'targets':['A']},{'targets':['B']}],'score':90}],
           'PM2':[{'groups':[{'targets':['C','D']}],'score':100},
                  {'groups':[{'targets':['C']},{'targets':['D']}],'score':90}]}
    choices=solver.archive_choice_vectors(plans,limit=4)
    assert choices[0]=={'PM1':0,'PM2':0}
    assert {'PM1':1,'PM2':1} in choices
    assert len(choices)>1


def test_root_host_avoids_short_private_lead_with_long_public_detour(monkeypatch):
    import networkx as nx
    engine=HERE.parents[1]/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'
    monkeypatch.syspath_prepend(str(engine))
    public=nx.Graph()
    for name,xy in [('PM',(0,0)),('near',(96,0)),('far',(100,0))]:public.add_node(name,geometry=mapping(Point(xy)))
    for a,b,length in [('PM','near',96),('PM','far',200)]:public.add_edge(a,b,length_m=length,geometry=mapping(LineString([Point(public.nodes[a]['geometry']['coordinates']),Point(public.nodes[b]['geometry']['coordinates'])])))
    options={'A':[dict(node='far',length_m=1,geometry=mapping(LineString([(100,0),(101,0)]))),dict(node='near',length_m=5,geometry=mapping(LineString([(96,0),(101,0)])))]}
    near=solver.build_candidate_tree(public,'PM',options,strategy='NEAREST')
    root=solver.build_candidate_tree(public,'PM',options,strategy='ROOT')
    assert next(iter(near['entry:A']))=='far'
    assert next(iter(root['entry:A']))=='near'


def test_full_quote_winner_never_replaces_better_incumbent():
    incumbent=dict(candidate='GROUP0-COST-0',mode='COST',total_mad=100,length_objective_m=20)
    worse=dict(candidate='NEW-COST-0',mode='COST',total_mad=110,length_objective_m=18)
    improved=dict(candidate='NEW-COST-1',mode='COST',total_mad=90,length_objective_m=30)
    assert solver.select_nonregressing([worse],incumbent,'COST')==incumbent
    assert solver.select_nonregressing([worse,improved],incumbent,'COST')==improved
    assert solver.select_nonregressing([improved],dict(incumbent,mode='LENGTH'),'LENGTH')['candidate']=='GROUP0-COST-0'


@pytest.mark.parametrize('variant',['TWO','TERMINAL_FULL_PUBLIC'])
def test_controlled_clone_preserves_input_graph_and_seed_bytes(tmp_path,variant):
    source=tmp_path/'v4';out=tmp_path/'v5';source.mkdir();out.mkdir()
    for name in ('inputs','snapshot','graph-01',variant+'/inputs',variant+'/graph',variant+'/prepared'):(source/name).mkdir(parents=True,exist_ok=True)
    for name in ('graph-all.json','entry-options.json','all-portals.json','groups.json','selected-portfolios.json'):
        solver.dump(source/name,{'frozen':name})
    solver.dump(source/'inputs/buildings.json',{'A':{'ports':12}})
    solver.dump(source/variant/'inputs/buildings.json',{'A':{'ports':12}})
    assignments={'GROUP0':dict(ownership={'A':'PM1'},ports={'PM1':12}),'CURRENT':dict(ownership={'A':'PM1'},ports={'PM1':12})}
    solver.dump(source/variant/'prepared/assignments.json',assignments)
    selected={}
    for mode in ('COST','LENGTH'):
        folder='TWO/replays-v2/GROUP0-'+mode+'-0';selected[mode]={'folder':folder}
        solver.dump(source/folder/'design-records.json',{'original':mode})
    solver.dump(source/'research-solve-result.json',dict(selected=selected))
    contract=tmp_path/'contract.json';solver.dump(contract,{'immutable':True})
    before=solver.sha(source/'graph-all.json')
    solver.controlled_initialize(dict(incumbent_directory=source,output_directory=out,contract_path=contract,variant=variant,candidate_specs={'ROOT_CURRENT':dict(assignment='CURRENT',tree_strategy='ROOT')}))
    assert solver.sha(out/'graph-all.json')==before==solver.sha(source/'graph-all.json')
    assert solver.sha(out/'TWO/replays-v2/GROUP0-COST-0/design-records.json')==solver.sha(source/'TWO/replays-v2/GROUP0-COST-0/design-records.json')
    assert solver.read(out/'controlled-experiment.json')['graph_rebuilt'] is False
    assert 'ROOT_CURRENT' not in solver.read(source/variant/'prepared/assignments.json')
    assert solver.read(out/'cold-start-inputs.json')['fresh_graph_claimed'] is False


def test_pm_feeder_partition_reserves_the_frozen_transport_incoming_port():
    assert solver.feasible_feeder_counts((4,5,6),outlet_limit=6,total_port_limit=6,upstream_count=1)==(4,5)
    assert solver.feasible_feeder_counts((4,5,6),outlet_limit=4,total_port_limit=6,upstream_count=1)==(4,)


def test_bounded_archive_includes_feeder_count_diversity_before_repeated_swaps():
    def plan(groups):return {'groups':[{'targets':g} for g in groups]}
    plans={'PM1':[plan([['A','B'],['C']]),plan([['A'],['B','C']]),plan([['B'],['A','C']]),plan([['A','B','C']])],
           'PM2':[plan([['D','E'],['F']]),plan([['D'],['E','F']])]}
    choices=solver.archive_choice_vectors(plans,limit=3)
    assert any(vector['PM1']==3 for vector in choices)


def test_failed_optional_candidate_does_not_abort_incumbent_selection():
    candidates=[{'candidate':'seed','eligible':True},{'candidate':'failed-review','eligible':False}]
    def validate(row):
        if not row['eligible']:raise ValueError('CURRENT_NINE_CATEGORY_PROOF_REQUIRED')
        return {'current':True}
    kept,rejected=solver.filter_candidate_evidence(candidates,validate)
    assert [row['candidate'] for row,proof in kept]==['seed']
    assert rejected[0]['candidate']=='failed-review'


def test_single_public_end_portal_is_split_at_terminal_host_without_new_ground():
    import networkx as nx
    graph=nx.Graph();graph.add_node('main',geometry=mapping(Point(-1,0)))
    points={'main':Point(-1,0)}
    gate=dict(id='G1:gate',group_id='G1',owners=['A','B'],registry_eligible=True,graph_usable=True,nodes=['portal:G1:gate:0','portal:G1:gate:1'],coordinates=[[0,0],[0,10]],core_geometry=mapping(LineString([(0,0),(0,10)])),public_end_leads=[dict(end=0,node='portal:G1:gate:0',coordinates=[0,0],graph_leads=[dict(node='main',length_m=1.,geometry=mapping(LineString([(-1,0),(0,0)])))])],terminal_hosts=[dict(node='portal:G1:gate:host:1',fraction=.5,coordinates=[0,5],uses_authorized_core=True,entries=[dict(owner='A',geometry=mapping(LineString([(0,5),(1,5)])),length_m=1.,owned_roof_indices=[0])])])
    options=solver.attach_admitted_portals(graph,points,[gate])
    assert nx.has_path(graph,'main','portal:G1:gate:host:1')
    assert not graph.has_edge(*gate['nodes'])
    assert graph['portal:G1:gate:0']['portal:G1:gate:host:1']['portal_id']=='G1:gate'
    assert options['A'][0]['node']=='portal:G1:gate:host:1'
    assert 'entry:A' not in graph
    assert all('public' not in data for _,data in graph.nodes(data=True))


def test_selected_core_prepared_policy_is_linear_and_owned_lead_is_hard_gated():
    from shapely.prepared import prep
    public=box(-2,-2,2,0);core=LineString([(0,0),(0,10)])
    policy=dict(public_allowed=public,_prepared_allowed=prep(public.buffer(.002)),_entry_cache={},buildings={'A':box(0,0,2,10),'B':box(-2,0,0,10)},other_buildings=[])
    selected=[dict(id='gate',coordinates=list(core.coords),registry_eligible=True,graph_usable=True)]
    augmented=solver.selected_core_policy(policy,selected)
    assert augmented['_prepared_allowed'].covers(Point(0,5))
    assert augmented['public_allowed'].area==public.area
    assert not policy['_prepared_allowed'].covers(Point(0,5))
    native=lambda a,b,owner,p:LineString([a,b])
    assert solver.portal_owned_entry_line(Point(0,5),Point(1,5),'A',augmented,native) is not None
    assert solver.portal_owned_entry_line(Point(0,5),Point(-1,5),'A',augmented,native) is None


def test_portal_subset_restores_all_split_edges_and_excludes_unselected_hosts():
    import networkx as nx
    graph=nx.Graph();graph.add_edge('main','start',length_m=1.)
    graph.add_edge('start','host',length_m=5.,portal_id='gate')
    graph.add_edge('host','end',length_m=5.,portal_id='gate')
    chosen=solver.portal_subset_graph(graph,{'gate'})
    omitted=solver.portal_subset_graph(graph,set())
    assert nx.has_path(chosen,'main','end')
    assert not nx.has_path(omitted,'main','host')
    assert graph.has_edge('host','end')


def test_public_endpoint_of_selected_core_does_not_bypass_unknown_private_lead():
    from shapely.prepared import prep
    public=box(-2,-2,2,0);core=LineString([(0,0),(0,10)]);unknown=box(.49,.49,.51,.51)
    policy=dict(public_allowed=public,_prepared_allowed=prep(public.buffer(.002)),_entry_cache={},buildings={'A':box(0,0,2,10),'B':box(-2,0,0,10)},other_buildings=[unknown])
    augmented=solver.selected_core_policy(policy,[dict(coordinates=list(core.coords),registry_eligible=True,graph_usable=True)])
    native=lambda a,b,owner,p:LineString([a,b])
    assert solver.portal_owned_entry_line(Point(0,0),Point(1,1),'A',augmented,native) is None


def test_terminal_portfolio_retains_zero_root_distance_but_shorter_owned_leads():
    gates=[]
    for i in range(3):
        gates.append(dict(id='G1:'+str(i),group_id='G1',graph_usable=True,registry_eligible=True,terminal_hosts=[dict(uses_authorized_core=True,entries=[dict(owner='A'+str(i),length_m=2+i)])]))
    options={'A'+str(i):[dict(length_m=10.)] for i in range(3)}
    buildings={'A'+str(i):dict(units=10) for i in range(3)}
    result=solver.terminal_entry_portfolio(gates,options,buildings,maximum_per_group=2)
    assert result['portals']==['G1:0','G1:1']
    assert result['surrogate_is_complete_quote'] is False


def test_new_portal_public_nodes_do_not_leak_unproved_private_options_into_baseline():
    ordinary={'A':[dict(node='surface:1',length_m=10.),dict(node='portal:G1:0',length_m=2.)]}
    extra={'A':[dict(node='portal:G1:host:1',length_m=3.,requires_selected_portal=True,portal_id='G1')]}
    result=solver.merge_portal_entry_options(ordinary,extra)
    assert [row['node'] for row in result['A']]==['surface:1','portal:G1:host:1']
    assert len(ordinary['A'])==2


def test_native_entry_cap_is_not_consumed_by_unproved_portal_nodes(tmp_path):
    path=tmp_path/'builder.py'
    path.write_text("def sample(points,graph,sites):\n    return [n for n,p in sorted(points.items(),key=lambda row:row[1]) if n in graph and n not in sites.values()][:2]\n",'utf8')
    solver.patch_ordinary_entry_sampling(path)
    namespace={};exec(compile(path.read_text('utf8'),str(path),'exec'),namespace)
    assert namespace['sample']({'portal:gate:0':0,'surface:1':1,'surface:2':2},{'portal:gate:0','surface:1','surface:2'}, {})==['surface:1','surface:2']


def test_cost_route_reuses_already_required_transport_civil_without_making_it_free():
    from shapely.geometry import shape
    import networkx as nx,math
    from shapely.ops import unary_union
    positions={'PM':(0,2),'A':(1,0),'B':(9,0),'host':(10,2)}
    graph=nx.Graph()
    for node,xy in positions.items():graph.add_node(node,geometry=mapping(Point(xy)))
    for a,b in [('PM','host'),('PM','A'),('A','B'),('B','host')]:
        line=LineString([positions[a],positions[b]]);graph.add_edge(a,b,length_m=line.length,geometry=mapping(line))
    options={'building':[dict(node='host',length_m=.2,geometry=mapping(LineString([(10,2),(10,2.2)])))]}
    independent=solver.build_incremental_shared_tree(graph,'PM',options,paid_public_edges=set())
    joint=solver.build_incremental_shared_tree(graph,'PM',options,paid_public_edges={('A','B')})
    assert independent.has_edge('PM','host')
    assert joint.has_edge('A','B') and not joint.has_edge('PM','host')
    paid=shape(graph['A']['B']['geometry'])
    independent_civil=unary_union([paid,*[shape(d['geometry']) for _,_,d in independent.edges(data=True)]]).length
    joint_civil=unary_union([paid,*[shape(d['geometry']) for _,_,d in joint.edges(data=True)]]).length
    assert joint_civil<independent_civil
    assert joint['A']['B']['length_m']==8.
    assert graph['A']['B']['length_m']==8.
    assert joint.degree('entry:building')==1


def test_incremental_route_recognizes_paid_geometry_inside_long_visibility_edge():
    import networkx as nx
    graph=nx.Graph();graph.add_node('PM',geometry=mapping(Point(0,0)));graph.add_node('host',geometry=mapping(Point(10,0)))
    graph.add_edge('PM','host',geometry=mapping(LineString([(0,0),(10,0)])),length_m=10.)
    options={'A':[dict(node='host',geometry=mapping(LineString([(10,0),(10,.1)])),length_m=.1)]}
    tree=solver.build_incremental_shared_tree(graph,'PM',options,paid_public_geometry=LineString([(1,0),(9,0)]))
    assert tree['PM']['host']['length_m']==10.
    assert tree.graph['incremental_public_civil_proxy_m']==pytest.approx(2.,abs=.001)


def test_incremental_route_can_branch_at_an_interior_node_of_its_own_paid_edge():
    import networkx as nx,math
    graph=nx.Graph()
    for node,xy in [('PM',(0,0)),('far',(10,0)),('middle',(5,0))]:graph.add_node(node,geometry=mapping(Point(xy)))
    for a,b in [('PM','far'),('PM','middle'),('middle','far')]:
        line=LineString([Point(graph.nodes[a]['geometry']['coordinates']),Point(graph.nodes[b]['geometry']['coordinates'])]);graph.add_edge(a,b,geometry=mapping(line),length_m=line.length)
    options={'A':[dict(node='far',geometry=mapping(LineString([(10,0),(10,.1)])),length_m=.1)],
             'B':[dict(node='middle',geometry=mapping(LineString([(5,0),(5,20)])),length_m=20.),dict(node='PM',geometry=mapping(LineString([(0,0),(5,20)])),length_m=math.sqrt(425))]}
    tree=solver.build_incremental_shared_tree(graph,'PM',options)
    assert next(iter(tree['entry:B']))=='middle'
    assert tree.graph['incremental_public_civil_proxy_m']==pytest.approx(10.,abs=.001)


def test_incremental_route_keeps_shorter_label_when_cheaper_label_uses_detour_budget():
    import networkx as nx
    from shapely.ops import unary_union
    graph=nx.Graph();xy={'PM':(0,0),'bend':(0,2.5),'X':(4,0),'host':(5,0)}
    for n,p in xy.items():graph.add_node(n,geometry=mapping(Point(p)))
    for a,b in [('PM','bend'),('bend','X'),('PM','X'),('X','host')]:
        line=LineString([xy[a],xy[b]]);graph.add_edge(a,b,geometry=mapping(line),length_m=line.length)
    paid=unary_union([LineString([xy['PM'],xy['bend']]),LineString([xy['bend'],xy['X']])])
    options={'A':[dict(node='host',geometry=mapping(LineString([(5,0),(5,.1)])),length_m=.1)]}
    tree=solver.build_incremental_shared_tree(graph,'PM',options,paid_public_geometry=paid)
    assert tree.has_edge('PM','X')
    assert nx.shortest_path_length(tree,'PM','entry:A',weight='length_m')<=1.5*5.1


def test_shared_stage_guard_keeps_paid_corridor_but_accepts_real_incremental_improvement(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE.parents[1]/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'))
    import networkx as nx
    def tree(points):
        g=nx.Graph()
        for i,p in enumerate(points):g.add_node(str(i),geometry=mapping(Point(p)))
        for i in range(len(points)-1):
            line=LineString(points[i:i+2]);g.add_edge(str(i),str(i+1),geometry=mapping(line),length_m=line.length)
        return g
    paid=LineString([(0,0),(10,0)])
    original=tree([(0,1),(0,0),(10,0),(10,1)])
    shortcut=tree([(0,1),(10,1)])
    selected,audit=solver.guard_shared_physical_stage(original,shortcut,paid_geometry=paid,support_cost=lambda p:6000.)
    assert selected is original
    assert audit['accepted'] is False
    assert audit['candidate']['physical_edge_m']<audit['before']['physical_edge_m']
    assert audit['candidate']['proxy_mad']>audit['before']['proxy_mad']
    detour=tree([(0,2),(0,1),(0,0),(10,0),(10,1)])
    selected,audit=solver.guard_shared_physical_stage(detour,original,paid_geometry=paid,support_cost=lambda p:6000.)
    assert selected is original and audit['accepted'] is True
    assert audit['surrogate_is_complete_quote'] is False


def test_shared_stage_guard_can_accept_more_civil_for_a_cheaper_real_branch_support(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE.parents[1]/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'))
    import networkx as nx
    def star(center):
        graph=nx.Graph();points={'branch':center,'A':(-1,0),'B':(1,0),'C':(0,2)}
        for n,p in points.items():graph.add_node(n,geometry=mapping(Point(p)))
        for n in ['A','B','C']:
            line=LineString([center,points[n]]);graph.add_edge('branch',n,geometry=mapping(line),length_m=line.length)
        return graph
    initial=star((0,0));proposal=star((0,1.9))
    selected,audit=solver.guard_shared_physical_stage(initial,proposal,paid_geometry=LineString(),support_cost=lambda p:6000. if p.y<1 else 100.)
    assert selected is proposal
    assert audit['candidate']['unique_civil_m']>audit['before']['unique_civil_m']
    assert audit['candidate']['branch_support_proxy_mad']<audit['before']['branch_support_proxy_mad']


def test_admitted_core_connects_courtyard_component_only_with_a_verified_main_anchor():
    import networkx as nx
    from shapely.ops import unary_union
    gate=dict(id='G1:core',group_id='G1',registry_eligible=True,graph_usable=True,nodes=['portal:0','portal:1'],core_geometry=mapping(LineString([(0,0),(4,0)])),terminal_hosts=[],public_end_leads=[dict(end=0,node='portal:0',coordinates=[0,0],graph_leads=[dict(node='street',length_m=1.,geometry=mapping(LineString([(0,0),(-1,0)])))])])
    policy=dict(public_allowed=unary_union([box(-2,-1,0,1),box(4,-1,6,1)]),buildings={},other_buildings=[])
    points={'street':Point(-1,0),'courtyard':Point(5,0)};before=deepcopy(gate)
    completed=solver.complete_public_portal_component_leads(gate,policy,graph_points=points,main_nodes={'street'},road_route_allowed=lambda line,road:True,road={'verge_m':1.})
    assert gate==before
    assert any(lead['node']=='courtyard' for end in completed['public_end_leads'] for lead in end['graph_leads'])
    graph=nx.Graph();graph.add_nodes_from(points);solver.attach_admitted_portals(graph,dict(points),[completed])
    assert nx.has_path(graph,'street','courtyard')
    assert not nx.has_path(solver.portal_subset_graph(graph,set()),'street','courtyard')
    no_anchor=deepcopy(gate);no_anchor['public_end_leads']=[]
    rejected=solver.complete_public_portal_component_leads(no_anchor,policy,graph_points=points,main_nodes={'street'},road_route_allowed=lambda line,road:True,road={'verge_m':1.})
    assert rejected['graph_usable'] is False


def test_courtyard_component_lead_keeps_native_unknown_and_road_exclusions():
    from shapely.ops import unary_union
    gate=dict(id='G1:core',group_id='G1',registry_eligible=True,graph_usable=True,nodes=['portal:0','portal:1'],core_geometry=mapping(LineString([(0,0),(4,0)])),terminal_hosts=[],public_end_leads=[dict(end=0,node='portal:0',coordinates=[0,0],graph_leads=[dict(node='street',length_m=1.,geometry=mapping(LineString([(0,0),(-1,0)])))])])
    policy=dict(public_allowed=unary_union([box(-2,-1,0,1),box(4,-1,6,1)]),buildings={},other_buildings=[box(4.49,-.01,4.51,.01)])
    points={'street':Point(-1,0),'courtyard':Point(5,0)}
    for exclusions,road_allowed in [(policy['other_buildings'],True),([],False)]:
        local=dict(policy,other_buildings=exclusions)
        result=solver.complete_public_portal_component_leads(gate,local,graph_points=points,main_nodes={'street'},road_route_allowed=lambda line,road:road_allowed or line.bounds[2]<=0,road={'verge_m':1.})
        assert not any(lead['node']=='courtyard' for end in result['public_end_leads'] for lead in end['graph_leads'])


def test_reviewed_surface_install_retains_explicit_unknown_and_rejects_before_overwriting(tmp_path):
    surface=tmp_path/'surface';surface.mkdir();inputs=tmp_path/'inputs';inputs.mkdir()
    record=dict(crs='EPSG:32629',surface_admission_status='ADMITTED_RESEARCH',layers={})
    unknown=[dict(type='Feature',properties={'CODE':'unknown'},geometry=mapping(box(1,1,2,2)))]
    solver.dump(surface/'design-surfaces.json',record);solver.dump(surface/'admission.json',dict(status='ADMITTED_RESEARCH',blocking_reasons=[],crs='EPSG:32629',unknown_ground=unknown))
    result=solver.install_admitted_surface(dict(surface_directory=surface),inputs)
    assert solver.read(inputs/'design-surfaces.json')['layers']['unknown_ground']==solver.read(surface/'admission.json')['unknown_ground']
    assert solver.sha(inputs/'design-surfaces-source.json')==solver.sha(surface/'design-surfaces.json')
    assert result['explicit_unknown_count']==1
    before=solver.sha(inputs/'design-surfaces.json')
    solver.dump(surface/'admission.json',dict(status='BLOCKED',blocking_reasons=['unreviewed']))
    with pytest.raises(ValueError,match='SURFACE_ADMISSION_REJECTED'):solver.install_admitted_surface(dict(surface_directory=surface),inputs)
    assert solver.sha(inputs/'design-surfaces.json')==before


def test_entry_options_follow_the_active_portfolio_instead_of_the_two_alias():
    options={'A':[dict(node='ordinary'),dict(node='court',requires_selected_portal=True,portal_id='COURT'),dict(node='other',requires_selected_portal=True,portal_id='OTHER')]}
    portfolios={'TWO':dict(portals=['OTHER']),'TERMINAL':dict(portals=['COURT'])}
    result=solver.filter_portfolio_entry_options(options,portfolios,'TERMINAL')
    assert [r['node'] for r in result['A']]==['ordinary','court']


def test_surface_revision_can_refresh_core_provenance_but_cannot_change_its_geometry_or_owners():
    feature=dict(geometry=mapping(LineString([(0,0),(1,0)])),properties=dict(id='core',owners=['A','B'],group_id='G1',authorization='USER_CONFIRMED_SHARED_BOUNDARY_ENTRY',geometry_role='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE',source_refs=['old']))
    previous=dict(layers={'shared_boundary_corridors':[feature]},routing_policy={'tolerance':0})
    current=deepcopy(previous);current['layers']['shared_boundary_corridors'][0]['properties']['source_refs']=['new']
    assert all(solver.surface_fixed_sections_match(previous,current).values())
    current['layers']['shared_boundary_corridors'][0]['geometry']=mapping(LineString([(0,0),(2,0)]))
    assert not all(solver.surface_fixed_sections_match(previous,current).values())
    current=deepcopy(previous);current['layers']['shared_boundary_corridors'][0]['properties']['owners']=['A','C']
    assert not all(solver.surface_fixed_sections_match(previous,current).values())


def test_portfolio_surrogate_rewards_reconnecting_island_demand_before_total_distance():
    options={'A':[dict(node='street',length_m=1.)],'B':[dict(node='court',length_m=1.)]}
    buildings={'A':dict(units=2),'B':dict(units=10)}
    disconnected=solver.reachable_entry_distance_surrogate([{'street':4.}],options,buildings)
    connected=solver.reachable_entry_distance_surrogate([{'street':4.,'court':100.}],options,buildings)
    assert disconnected==(10,10.)
    assert connected==(0,1020.)
    assert connected<disconnected
    json.dumps(disconnected,allow_nan=False)


def test_activation_portfolio_prefers_public_islands_over_private_only_hosts_and_retains_two_diversity():
    import networkx as nx
    graph=nx.Graph();graph.add_edge('root','street')
    graph.add_edges_from([('east1','east2'),('west1','west2'),('west2','west3')])
    gates=[]
    for key,group,a,b in [('island-east','east','street','east1'),('island-west','west','street','west1'),('local-east','east','street','portal:east'),('local-west','west','street','portal:west')]:
        graph.add_edge(a,b,portal_id=key);gates.append(dict(id=key,group_id=group,registry_eligible=True,graph_usable=True))
    options={'A':[dict(node='east2')],'B':[dict(node='west3')],'C':[dict(node='street')]}
    options['A'] += [dict(node='portal:east',requires_selected_portal=True,portal_id='local-east') for _ in range(20)]
    buildings={'A':dict(units=10),'B':dict(units=20),'C':dict(units=30)}
    original=deepcopy(graph);two=['local-east','local-west','island-east','island-west']
    result=solver.activation_entry_portfolio(graph,gates,options,buildings,'root',two_portals=two)
    assert result['first_per_group']=={'east':'island-east','west':'island-west'}
    assert result['available'] is True and result['unreachable_buildings']==[]
    assert result['quota_counts']=={'east':2,'west':2}
    assert result['new_public_component_count']==2 and result['new_public_node_count']==5
    assert set(result['portals'])==set(two)
    assert two==['local-east','local-west','island-east','island-west']
    assert nx.utils.graphs_equal(graph,original)
    assert result['is_primary'] is False


def test_activation_portfolio_marks_demand_unreachable_without_exceeding_physical_gate_quota():
    import networkx as nx
    graph=nx.Graph();graph.add_node('root');gates=[];options={};buildings={}
    for size,owner in [(3,'first'),(2,'second'),(1,'third')]:
        nodes=[f'{owner}:{i}' for i in range(size)];graph.add_nodes_from(nodes);graph.add_edges_from(zip(nodes,nodes[1:]));key='gate-'+owner
        graph.add_edge('root',nodes[0],portal_id=key);gates.append(dict(id=key,group_id='district',registry_eligible=True,graph_usable=True));options[owner]=[dict(node=nodes[-1])];buildings[owner]=dict(units=10)
    result=solver.activation_entry_portfolio(graph,gates,options,buildings,'root',two_portals=['gate-second','gate-third'],maximum_per_group=2)
    assert result['first_per_group']=={'district':'gate-first'}
    assert result['quota_counts']=={'district':2}
    assert result['available'] is False and result['unreachable_buildings']==['third']
    assert result['unreachable_demand_units']==10
    assert 'DEMAND_UNREACHABLE' in result['unavailable_reasons']
    assert result['is_primary'] is False


@pytest.mark.parametrize('cap',[2,3])
def test_source_choose_emits_activation_alongside_actual_contract_primary(tmp_path,cap):
    import networkx as nx
    from types import SimpleNamespace
    graph=nx.Graph();graph.add_edges_from([('site:nro','street'),('site:one','street'),('site:two','street')]);graph.add_edge('street','court',portal_id='any-court-gate')
    for a,b in graph.edges:graph[a][b]['length_m']=1.
    solver.dump(tmp_path/'all-portals.json',[dict(id='any-court-gate',group_id='arbitrary-group',registry_eligible=True,graph_usable=True,terminal_hosts=[])])
    solver.dump(tmp_path/'entry-options.json',{'A':[dict(node='court',length_m=1.)],'B':[dict(node='street',length_m=1.)]})
    solver.dump(tmp_path/'inputs/buildings.json',{'A':dict(units=10),'B':dict(units=20)})
    solver.dump(tmp_path/'inputs/original-records.json',dict(layers={'SITE':[dict(CODE='arbitrary-nro-code',TYPE='NRO')]}))
    solver.dump(tmp_path/'graph-01/site-contacts.json',dict(sites={'arbitrary-nro-code':'site:nro','one':'site:one','two':'site:two'}))
    solver.dump(tmp_path/'inputs/design-surfaces.json',dict(routing_policy=dict(maximum_shared_boundary_entries_per_group=cap)))
    fresh=SimpleNamespace(e=SimpleNamespace(load=lambda path:graph))
    solver.choose_source_portfolios(fresh,tmp_path);result=solver.read(tmp_path/'selected-portfolios.json')
    assert result['ACTIVATION']['available'] is True
    assert result['ACTIVATION']['root']=='site:nro'
    assert result['ACTIVATION']['portals']==['any-court-gate']
    assert result['ACTIVATION']['is_primary'] is False and result[{2:'TWO',3:'THREE'}[cap]]['is_primary'] is True
    assert result['ACTIVATION']['maximum_entries_per_group']==cap
    if cap==3:assert result['TWO']['is_primary'] is False


def test_unavailable_optional_activation_does_not_enter_prepare(tmp_path):
    from types import SimpleNamespace
    solver.dump(tmp_path/'selected-portfolios.json',dict(ACTIVATION=dict(portals=['gate'],available=False)))
    fresh=SimpleNamespace(harness=lambda variant:pytest.fail('Unavailable optional portfolio entered harness'))
    with pytest.raises(ValueError,match='PORTFOLIO_UNAVAILABLE:ACTIVATION'):
        solver.prepare_source_portfolio(fresh,dict(output_directory=tmp_path),'ACTIVATION')


def test_exact_connected_source_pieces_form_one_physical_entry_without_filling_gaps():
    def feature(key,a,b):return dict(properties=dict(id=key,group_id='G',owners=['A','B'],authorization='USER_CONFIRMED_SHARED_BOUNDARY_ENTRY',geometry_role='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE',source_refs=[dict(path='source',sha256='a'*64)]),geometry=mapping(LineString([a,b])))
    rows=[feature('piece0',(0,0),(0,4)),feature('piece1',(0,4),(0,8)),feature('separate',(0,9),(0,12))]
    before=deepcopy(rows);merged=solver.merge_contiguous_source_cores(rows)
    assert len(merged)==2 and rows==before
    component=next(row for row in merged if len(row['properties']['source_segment_ids'])==2)
    from shapely.geometry import shape
    from shapely.ops import unary_union
    assert shape(component['geometry']).equals(unary_union([shape(rows[0]['geometry']),shape(rows[1]['geometry'])]))
    assert component['properties']['source_segment_ids']==['piece0','piece1']
    assert shape(component['geometry']).length==8


def test_shared_entry_audit_counts_physical_external_entries_not_internal_fragments():
    rows=[dict(id='part1',group_id='G',physical_entry_id='door1',coordinates=[(0,0),(0,2)]),dict(id='part2',group_id='G',physical_entry_id='door1',coordinates=[(0,2),(0,4)]),dict(id='internal',group_id='G',quota_role='INTERNAL_SHARED_BOUNDARY',coordinates=[(0,4),(2,4)]),dict(id='door2',group_id='G',physical_entry_id='door2',coordinates=[(3,0),(3,3)])]
    audit=solver.audit_physical_shared_entries([LineString([(0,0),(0,4),(2,4)]),LineString([(3,0),(3,3)])],rows)
    assert audit['status']=='PASS' and audit['counts']=={'G':2}
    assert audit['counted_physical_entry_ids']=={'G':['door1','door2']}


def test_public_chain_straightening_preserves_private_host_and_rejects_obstacle_chord():
    import networkx as nx
    graph=nx.Graph();xy={'site:root':(0,0),'bend':(1,1),'host':(2,0),'entry:A':(2,-1)}
    for n,p in xy.items():graph.add_node(n,geometry=mapping(Point(p)))
    for a,b in [('site:root','bend'),('bend','host'),('host','entry:A')]:
        line=LineString([xy[a],xy[b]]);graph.add_edge(a,b,geometry=mapping(line),length_m=line.length,**({'private_building':'A'} if b=='entry:A' else {}))
    original=deepcopy(graph);straight,trace=solver.straighten_public_tree_chains(graph,public_validator=lambda line:box(-1,-2,3,2).covers(line))
    assert straight.has_edge('site:root','host') and straight['site:root']['host']['length_m']==2
    assert straight['host']['entry:A']==original['host']['entry:A'] and straight.nodes['entry:A']==original.nodes['entry:A']
    assert nx.is_tree(straight) and nx.utils.graphs_equal(graph,original)
    blocked,_=solver.straighten_public_tree_chains(graph,public_validator=lambda line:not line.intersects(box(.9,-.1,1.1,.1)))
    assert nx.utils.graphs_equal(blocked,original)


def test_visible_site_access_keeps_other_legal_direct_leads_and_native_unknown_exclusion(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE.parents[1]/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'))
    import networkx as nx
    from cad2gis.design.reviewed_surface_routing import road_policy
    public=box(-1,-1,3,3);policy=dict(public_allowed=public,scope=public,buildings={},other_buildings=[]);road=road_policy(box(20,20,25,25),verge_m=1.)
    roots=[(1.,'near',LineString([(0,0),(0,1)])),(2.,'far',LineString([(0,0),(2,0)]))]
    graph=nx.Graph();graph.add_edge('site:PM','near',length_m=1.,geometry=mapping(roots[0][2]))
    audit=solver.add_visible_site_access(graph,'site:PM',roots,policy,road)
    assert graph.has_edge('site:PM','far') and audit['added']==1
    blocked=nx.Graph();blocked.add_edge('site:PM','near',length_m=1.,geometry=mapping(roots[0][2]))
    solver.add_visible_site_access(blocked,'site:PM',roots,dict(policy,other_buildings=[box(.9,-.1,1.1,.1)]),road)
    assert not blocked.has_edge('site:PM','far') and blocked.has_edge('site:PM','near')


def test_direct_public_validator_preserves_one_metre_road_normal_crossing_rule(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE.parents[1]/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'))
    from cad2gis.design.reviewed_surface_routing import road_policy
    public=box(-1,-5,9,16);policy=dict(public_allowed=public,scope=public,buildings={},other_buildings=[]);road=road_policy(box(2,-5,6,15),verge_m=1.)
    assert solver.public_line_is_admitted(LineString([(0,0),(8,0)]),policy,road)
    assert not solver.public_line_is_admitted(LineString([(0,0),(8,8)]),policy,road)


def test_length_tree_never_uses_a_cost_guide_when_specs_are_shared_between_modes(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE.parents[1]/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'))
    import networkx as nx
    graph=nx.Graph();graph.add_node('root',geometry=mapping(Point(0,0)));graph.add_node('host',geometry=mapping(Point(1,0)));graph.add_edge('root','host',length_m=1.,geometry=mapping(LineString([(0,0),(1,0)])))
    options={'A':[dict(node='host',length_m=1.,geometry=mapping(LineString([(1,0),(2,0)])))]}
    tree=solver.build_candidate_tree(graph,'root',options,strategy='COST_INCREMENTAL',mode='LENGTH')
    assert nx.is_tree(tree) and tree.graph['requested_tree_strategy']=='COST_INCREMENTAL'
    assert tree.graph['effective_tree_strategy']=='LENGTH_SHARE' and tree.graph['price_free_generation'] is True


def test_default_plan_three_entries_pass_four_fail_and_explicit_two_still_fails_three():
    gates=[dict(id=f'g{i}',physical_entry_id=f'p{i}',group_id='G',coordinates=[(i,0),(i,3)]) for i in range(4)]
    lines=[LineString(g['coordinates']) for g in gates]
    assert solver.audit_physical_shared_entries(lines[:3],gates)['status']=='PASS'
    assert solver.audit_physical_shared_entries(lines,gates)['status']=='FAIL'
    assert solver.audit_physical_shared_entries(lines[:3],gates,maximum_per_group=2)['status']=='FAIL'


def test_activation_accepts_three_distinct_entries_but_not_four_and_two_legacy_stays_two():
    import networkx as nx
    graph=nx.Graph();graph.add_node('root');gates=[];options={};buildings={}
    for i in range(4):
        key=f'g{i}';node=f'court{i}';graph.add_edge('root',node,portal_id=key)
        gates.append(dict(id=key,group_id='G',registry_eligible=True,graph_usable=True))
        options[node]=[dict(node=node)];buildings[node]=dict(units=1)
    selected=[g['id'] for g in gates]
    result=solver.activation_entry_portfolio(graph,gates,options,buildings,'root',two_portals=selected,maximum_per_group=3)
    assert result['quota_counts']=={'G':3} and len(result['portals'])==3
    old=solver.activation_entry_portfolio(graph,gates,options,buildings,'root',two_portals=selected,maximum_per_group=2)
    assert old['quota_counts']=={'G':2}


@pytest.mark.parametrize('cap',[2,3])
def test_greedy_source_portfolio_uses_real_cap_not_historical_two_loop(tmp_path,cap):
    import networkx as nx
    from types import SimpleNamespace
    graph=nx.Graph();graph.add_edge('site:nro','street',length_m=1.)
    gates=[];options={};buildings={}
    for i in range(4):
        court=f'court{i}';long=f'long{i}';key=f'gate{i}'
        graph.add_edge('street',long,length_m=50.)
        graph.add_edge(long,court,length_m=50.)
        graph.add_edge('street',court,length_m=1.,portal_id=key)
        gates.append(dict(id=key,group_id='G',physical_entry_id=key,registry_eligible=True,graph_usable=True,terminal_hosts=[]))
        options[court]=[dict(node=court,length_m=1.)];buildings[court]=dict(units=1)
    solver.dump(tmp_path/'all-portals.json',gates);solver.dump(tmp_path/'entry-options.json',options)
    solver.dump(tmp_path/'inputs/buildings.json',buildings)
    solver.dump(tmp_path/'inputs/design-surfaces.json',dict(routing_policy=dict(maximum_shared_boundary_entries_per_group=cap)))
    solver.dump(tmp_path/'inputs/original-records.json',dict(layers={'SITE':[dict(CODE='NRO',TYPE='NRO')]}))
    solver.dump(tmp_path/'graph-01/site-contacts.json',dict(sites={'NRO':'site:nro'}))
    solver.choose_source_portfolios(SimpleNamespace(e=SimpleNamespace(load=lambda path:graph)),tmp_path)
    rows=solver.read(tmp_path/'selected-portfolios.json');primary={2:'TWO',3:'THREE'}[cap]
    assert rows[primary]['is_primary'] and len(rows[primary]['portals'])==cap
    assert rows[primary]['quota_counts']=={'G':cap}
    assert len(rows['TWO']['portals'])==2
    assert solver.read(tmp_path/'portal-selection-search.json')['maximum_per_group']==cap


def test_request_contract_and_surface_limits_choose_new_primary_without_loosening_legacy(tmp_path):
    contract=tmp_path/'contract.json';solver.dump(contract,dict(geometry=dict(maximum_shared_boundary_entries_per_group=3)))
    surface=tmp_path/'surfaces';solver.dump(surface/'design-surfaces.json',dict(routing_policy=dict(maximum_shared_boundary_entries_per_group=3)))
    r=dict(contract_path=contract,surface_directory=surface)
    assert solver.request_entry_limit(r)==3 and solver.requested_variant(r)=='THREE'
    assert solver.requested_variant(dict(r,variant='TWO'))=='TWO'
    solver.dump(surface/'design-surfaces.json',dict(routing_policy=dict(maximum_shared_boundary_entries_per_group=2)))
    assert solver.request_entry_limit(r)==2 and solver.requested_variant(r)=='TWO'
    assert solver.request_entry_limit(dict(r,maximum_shared_boundary_entries_per_group=3))==2


def test_updated_snapshot_support_reads_three_and_audits_physical_entries(tmp_path,monkeypatch):
    root=HERE.parents[1]
    support=HERE/'plan_support'
    for name in ['experiment.py','shared_boundary_portals.py','audit_constraints.py']:
        shutil.copy2(support/name,tmp_path/name)
    monkeypatch.syspath_prepend(str(tmp_path))
    solver.patch_policy_snapshot(tmp_path)
    solver.patch_portal_audit_snapshot(tmp_path)
    solver.patch_owned_portal_audit(tmp_path)
    text=(tmp_path/'experiment.py').read_text('utf8')
    assert 'for quota in range(1,maximum+1):' in text
    assert 'maximum_per_group=active_shared_entries' in text
    compile(text,str(tmp_path/'experiment.py'),'exec')
    compile((tmp_path/'shared_boundary_portals.py').read_text('utf8'),str(tmp_path/'shared_boundary_portals.py'),'exec')


def test_disabled_plan_does_not_union_old_flagged_usable_cores_into_public():
    policy=dict(public_allowed=box(-2,-2,4,5).difference(box(0,0,2,4)),allow_shared_boundary_entry=False)
    gate=dict(coordinates=[(1,0),(1,4)],registry_eligible=True,graph_usable=True)
    result=solver.selected_core_policy(policy,[gate])
    assert result['_authorized_portal_cores'].is_empty
    assert result['public_allowed'].equals(policy['public_allowed'])
