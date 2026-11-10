import importlib.util
from pathlib import Path
from types import SimpleNamespace
import networkx as nx
import pytest
from shapely.geometry import Point,LineString,box,mapping,shape
spec=importlib.util.spec_from_file_location('manual_graph_constraints',Path(__file__).with_name('manual_graph_constraints.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

@pytest.fixture(autouse=True)
def isolate_runtime_imports():
    """Different suites intentionally use distinct read-only engine snapshots."""
    import sys
    saved={k:v for k,v in sys.modules.items() if k=='cad2gis' or k.startswith('cad2gis.')};paths=list(sys.path)
    for key in saved:sys.modules.pop(key,None)
    yield
    for key in list(sys.modules):
        if key=='cad2gis' or key.startswith('cad2gis.'):sys.modules.pop(key,None)
    sys.modules.update(saved);sys.path[:]=paths

def feature(code,line,action='ADD',**extra):
    return dict(type='Feature',geometry=mapping(line),properties=dict(CODE=code,action=action,**extra))

def record(add=(),blocks=(),changed=()):
    return dict(crs='EPSG:32629',manual_revision=dict(revision_id='r1',passage_add_candidates=list(add),passage_blocks=list(blocks),ledger=dict(changed_building_codes=list(changed),shared_core_revalidation_required=bool(changed))))

def test_block_rejects_cross_touch_and_overlap_without_buffer():
    c=m.constraints_from_record(record(blocks=[feature('B',LineString([(5,0),(5,10)]),'BLOCK')]))
    for line in [LineString([(0,5),(10,5)]),LineString([(0,0),(5,0)]),LineString([(5,2),(5,7)])]:assert not m.manual_allowed(line,c)
    assert m.manual_allowed(LineString([(4.999,1),(4.999,9)]),c)

def test_add_all_vertices_enter_visibility_but_candidate_is_not_selected():
    add=feature('A',LineString([(1,1),(3,4),(8,8)]));policy=dict(public_allowed=box(0,0,10,10),scope=box(0,0,10,10),_manual_graph_constraints=m.constraints_from_record(record(add=[add])))
    points={};ledger=m.inject_manual_vertices(points,policy,{},lambda line,road:True)
    assert len(points)==3 and {tuple(p.coords[0]) for p in points.values()}=={(1,1),(3,4),(8,8)}
    graph=nx.Graph();m.attach_manual_candidates(graph,points,policy,{},lambda line,road:True)
    assert graph.number_of_edges()==2 and ledger['accepted']==1
    assert all(d['candidate_only'] and not d['selected'] for _,_,d in graph.edges(data=True))

def test_add_cannot_open_building_or_fail_road_or_cross_block():
    add=feature('A',LineString([(1,5),(9,5)]));public=box(0,0,10,10).difference(box(4,4,6,6))
    for free,road_check,blocks in [(public,lambda l,r:True,[]),(box(0,0,10,10),lambda l,r:False,[]),(box(0,0,10,10),lambda l,r:True,[feature('B',LineString([(5,0),(5,10)]),'BLOCK')])]:
        policy=dict(public_allowed=free,scope=box(0,0,10,10),_manual_graph_constraints=m.constraints_from_record(record(add=[add],blocks=blocks)));points={}
        ledger=m.inject_manual_vertices(points,policy,{},road_check)
        assert not points and ledger['rejected']==1

def test_unproved_nonpublic_shared_entry_is_rejected_even_with_manual_permission():
    add=feature('A',LineString([(1,5),(9,5)]),manual_shared_boundary_candidates=[dict(group_id='G1',physical_entry_id='GATE',owners=['a','b'])])
    policy=dict(public_allowed=box(0,0,3,10),scope=box(0,0,10,10),_manual_graph_constraints=m.constraints_from_record(record(add=[add],changed=['a'])))
    points={};ledger=m.inject_manual_vertices(points,policy,{},lambda l,r:True)
    assert not points and ledger['rows'][0]['reason']=='FRESH_SOURCE_PORTAL_ADMISSION_REQUIRED'

def test_block_is_shared_by_public_root_private_and_final_audit_hooks():
    block=feature('B',LineString([(5,0),(5,10)]),'BLOCK');module=SimpleNamespace(admit_surfaces=lambda r,**k:dict(public_allowed=box(0,0,10,10)),road_policy=lambda roads,**k:{},road_route_allowed=lambda l,r:True,entry_line=lambda a,b,o,p:LineString([a,b]))
    m.install_manual_hooks(module,record(blocks=[block]));policy=module.admit_surfaces({});road=module.road_policy(None)
    crossing=LineString([(1,5),(9,5)])
    assert not module.road_route_allowed(crossing,road)
    assert module.entry_line(Point(1,5),Point(9,5),'a',policy) is None
    package=dict(crs='EPSG:32629',layers={'CABLE':[dict(geometry=mapping(crossing),properties={'CODE':'C'})],'INFRASTRUCTURE':[]})
    with pytest.raises(ValueError,match='MANUAL_BLOCK_INTERSECTION'):m.require_manual_package(package,record(blocks=[block]))

def test_manual_quota_counts_distinct_physical_entries_and_keeps_two_limit():
    rows=[dict(manual_shared_boundary_candidates=[dict(group_id='G1',physical_entry_id=str(i))]) for i in [0,0,1,2]]
    with pytest.raises(ValueError,match='MANUAL_SHARED_ENTRY_QUOTA'):m.require_manual_quota(rows,maximum_per_group=2)
    assert m.require_manual_quota(rows[:3])['counts']=={'G1':2}

@pytest.mark.parametrize('filename',['plan_solver.py','eja_solver.py'])
def test_solver_private_or_public_guard_rejects_exact_block_even_without_road_rejection(filename):
    import sys
    here=Path(__file__).parent;sys.path.insert(0,str(here));sys.path.insert(0,str(here.parents[1]/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'))
    spec=importlib.util.spec_from_file_location('manual_guard_'+filename[:-3],here/filename);solver=importlib.util.module_from_spec(spec);spec.loader.exec_module(solver)
    block=feature('B',LineString([(5,0),(5,10)]),'BLOCK');line=LineString([(1,5),(9,5)])
    policy=dict(scope=box(0,0,10,10),public_allowed=box(0,0,10,10),buildings={'a':box(20,20,22,22)},other_buildings=[],_manual_graph_constraints=m.constraints_from_record(record(blocks=[block])))
    if filename=='eja_solver.py':assert solver.private_ground_allowed(line,'a',policy) is False
    else:
        from cad2gis.design.reviewed_surface_routing import road_policy
        assert solver.public_line_is_admitted(line,policy,road_policy(box(20,20,30,30),verge_m=1.)) is False


def test_block_removes_preexisting_portal_core_as_well_as_ordinary_edges():
    graph=nx.Graph();graph.add_edge('a','b',geometry=mapping(LineString([(1,5),(9,5)])),portal_id='old-core')
    graph.add_edge('c','d',geometry=mapping(LineString([(1,11),(9,11)])))
    receipt=m.filter_manual_graph(graph,record(blocks=[feature('B',LineString([(5,0),(5,10)]),'BLOCK')]))
    assert not graph.has_edge('a','b') and graph.has_edge('c','d') and receipt['rejected_edges']==1

def test_plan_graph_template_runs_manual_nodes_in_visibility_and_blocks_all_edges(tmp_path,monkeypatch):
    import sys,json,types
    from pyproj import Transformer
    here=Path(__file__).parent;engine=here.parents[1]/'.codex-build/fiberweave-cold-start-integration/package/fiberweave/engine/cold_runtime'
    sys.path.insert(0,str(here));sys.path.insert(0,str(engine))
    spec=importlib.util.spec_from_file_location('plan_manual_template_test',here/'plan_solver.py');solver=importlib.util.module_from_spec(spec);spec.loader.exec_module(solver)
    template=tmp_path/'build_graph.py';template.write_text((engine/'runtime_templates/build_graph.py').read_text('utf8'),'utf8');solver.patch_manual_graph_template(template)
    monkeypatch.setenv('FIBERWEAVE_PROJECT_ROOT',str(tmp_path));monkeypatch.setenv('FIBERWEAVE_SOLVER_ENGINE',str(engine))
    x,y=543900,3676200
    def gbox(a,b,c,d):return box(x+a,y+b,x+c,y+d)
    def line(xy):return LineString([(x+a,y+b) for a,b in xy])
    add=feature('ADD1',line([(2,10),(5,12),(8,10)]));block=feature('BLOCK1',line([(10,-1),(10,7)]),'BLOCK')
    rec=record(add=[add],blocks=[block]);rec['routing_policy']=dict(building_boundary_tolerance_m=0,ground_boundary_tolerance_m=0)
    rec['layers']=dict(buildings=[dict(properties={'CODE':'A'},geometry=mapping(gbox(8,8,10,10)))],roads=[dict(properties={'CODE':'R'},geometry=mapping(gbox(30,30,35,35)))],obstacles_static=[],routing_surface_candidates=[dict(properties={'CODE':'P'},geometry=mapping(gbox(0,0,20,20).difference(gbox(8,8,10,10))))],design_scope=[dict(properties={'CODE':'S'},geometry=mapping(gbox(0,0,20,20)))])
    inverse=Transformer.from_crs(32629,4326,always_xy=True).transform
    sites=[dict(CODE=name,TYPE=kind,geometry=mapping(Point(inverse(x+a,y+b)))) for name,kind,a,b in [('NRO','NRO',1,1),('PM','PM',18,1)]]
    inp=tmp_path/'inputs';inp.mkdir()
    documents={'design-surfaces':rec,'buildings':{'A':dict(slots=[dict(geometry=mapping(Point(x+9,y+9)))],owned_roof_indices=[0])},'original-records':{'layers':{'SITE':sites}},'schema-bootstrap':{'layers':{'CABLE':[dict(properties=dict(TYPE_CABLE='TRANSPORT',ORIGINE='NRO',EXTREMITE='BPE'))],'BOITE':[dict(properties={'CODE':'BPE'},geometry=mapping(Point(inverse(x+3,y+3))))]}},'raw-road-catalog':{'access_evidence':{'__surface__':{}},'points':{}}}
    for name,value in documents.items():(inp/(name+'.json')).write_text(json.dumps(value),'utf8')
    from cad2gis.design import reviewed_surface_routing as reviewed
    for name in ('admit_surfaces','road_policy','road_route_allowed','entry_line'):monkeypatch.setattr(reviewed,name,getattr(reviewed,name))
    monkeypatch.setattr(reviewed,'_manual_native_hooks',{name:getattr(reviewed,name) for name in ('admit_surfaces','road_policy','road_route_allowed','entry_line')},raising=False)
    m.install_manual_hooks(reviewed,rec)
    mod=types.ModuleType('manual_graph_template');mod.__file__=str(template);exec(compile(template.read_text('utf8'),str(template),'exec'),mod.__dict__)
    mod.INP=inp;mod.DEST=tmp_path/'graph';mod.main()
    output=json.loads((mod.DEST/'public-graph.json').read_text('utf8'))
    assert all('manual:ADD1:'+str(i) in output['nodes'] for i in range(3))
    assert all(not shape(e['geometry']).intersects(shape(block['geometry'])) for e in output['edges'])
    assert any(e.get('source_id')=='USER_MANUAL_ADD_CANDIDATE' for e in output['edges'])


def test_changed_building_cannot_reuse_old_source_portal_roof_evidence():
    policy={'buildings':{'a':box(0,0,10,10),'b':box(10,0,20,10)},'_manual_graph_constraints':m.constraints_from_record(record(changed=['a']))}
    assert not m.manual_portal_evidence_current(['a','b'],policy,{'a':box(0,0,9,10),'b':box(10,0,20,10)})
    assert m.manual_portal_evidence_current(['a','b'],policy,policy['buildings'])


def test_final_quota_does_not_count_internal_boundary_or_visible_opening():
    line=LineString([(1,5),(9,5)]);package={'crs':'EPSG:32629','layers':{'CABLE':[{'geometry':mapping(line),'properties':{'CODE':'C'}}]}}
    gates=[dict(id=str(i),group_id='G1',core_geometry=mapping(line),quota_role=role) for i,role in enumerate(['INTERNAL_SHARED_BOUNDARY','VISIBLE_PUBLIC_OPENING','EXTERNAL_SHARED_BOUNDARY'])]
    result=m.require_manual_package(package,record(),automatic_portals=gates)
    assert result['shared_entry_quota']['counts']=={'G1':1}

def test_manual_and_automatic_reference_to_same_physical_gate_are_not_counted_twice():
    a=LineString([(1,1),(1,9)]);b=LineString([(3,1),(3,9)]);package={'crs':'EPSG:32629','layers':{'CABLE':[{'geometry':mapping(g),'properties':{}} for g in [a,b]]}}
    add=feature('A',a,manual_shared_boundary_candidates=[dict(group_id='G1',physical_entry_id='manual1',exact_shared_boundary=mapping(a))])
    gates=[dict(id='auto'+str(i),group_id='G1',core_geometry=mapping(g)) for i,g in enumerate([a,b])]
    assert m.require_manual_package(package,record(add=[add]),automatic_portals=gates)['shared_entry_quota']['counts']=={'G1':2}


def test_manual_package_reads_actual_record_quota_three_and_keeps_legacy_two():
    rows=[dict(manual_shared_boundary_candidates=[dict(group_id='G',physical_entry_id=str(i))]) for i in range(4)]
    package=dict(crs='EPSG:32629',layers={'CABLE':[],'INFRASTRUCTURE':[]})
    r=record();r['routing_policy']=dict(maximum_shared_boundary_entries_per_group=3)
    assert m.require_manual_package(package,r,selected_edges=rows[:3])['shared_entry_quota']['maximum_per_group']==3
    with pytest.raises(ValueError,match='MANUAL_SHARED_ENTRY_QUOTA'):m.require_manual_package(package,r,selected_edges=rows)
    r['routing_policy']['maximum_shared_boundary_entries_per_group']=2
    with pytest.raises(ValueError,match='MANUAL_SHARED_ENTRY_QUOTA'):m.require_manual_package(package,r,selected_edges=rows[:3])


def test_disabled_shared_entry_filters_public_but_preserves_private_and_final_rejects_malicious_core():
    r=record();r['project_id']='EJA02';r['routing_policy']=dict(allow_shared_boundary_entry=False,maximum_shared_boundary_entries_per_group=3)
    r['layers']=dict(buildings=[dict(properties={'CODE':'A'},geometry=mapping(box(0,0,2,4))),dict(properties={'CODE':'B'},geometry=mapping(box(2,0,4,4)))])
    line=LineString([(2,0),(2,4)]);g=nx.Graph()
    g.add_edge('a','b',geometry=mapping(line));g.add_edge('private','end',geometry=mapping(line),private_building='A')
    assert m.filter_manual_graph(g,r)['rejected_edges']==1
    assert g.has_edge('private','end') and not g.has_edge('a','b')
    package=dict(crs='EPSG:32629',layers={'CABLE':[dict(geometry=mapping(line),properties={'MODE_POSE':'SOUTERRAIN'})],'INFRASTRUCTURE':[]})
    with pytest.raises(ValueError,match='SHARED_BOUNDARY_ENTRY_DISABLED'):m.require_manual_package(package,r)
    assert m.require_manual_package(package,r,selected_edges=list(g.edges(data=True)))['status']=='PASS'
