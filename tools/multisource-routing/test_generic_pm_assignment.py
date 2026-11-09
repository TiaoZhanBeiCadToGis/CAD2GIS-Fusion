"""Whole-building PM alternatives use admitted route distances, never location guesses."""
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest
from test_design_metric_context import engine
from test_generic_portal_routing import case


def api():
    path=Path(__file__).with_name('generic_pm_assignment.py')
    assert path.exists(),'authorized design PM assignment proposals are missing'
    spec=importlib.util.spec_from_file_location('generic_pm_assignment',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def checksum(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode('utf8')).hexdigest()


def project(assignments=None,units=None,capacity=24,enabled=True):
    assignments=assignments or {'B1':'A','B2':'B','B3':'A','B4':'B'}
    units=units or {'B1':5,'B2':4,'B3':1,'B4':1}
    layers={name:[]for name in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO')}
    def feature(code,xy,**properties):return dict(properties=dict(CODE=code,**properties),
        geometry=dict(type='Point',coordinates=xy))
    layers['SITE']=[feature('A',[0,0],TYPE='PM'),feature('B',[100,0],TYPE='PM'),
                    feature('ExistingNRO',[50,-10],TYPE='NRO')]
    buildings={};bindings=[]
    for index,(code,pm)in enumerate(assignments.items()):
        xy=[index*10,20];pbo='P'+code
        layers['IMB'].append(feature(code,xy,NB_LOC_TOT=units[code],REF_PM=pm))
        layers['BOITE'].append(feature(pbo,xy,TYPE='PBO',REF_PM=pm))
        slot=dict(source_pbo_codes=[pbo],units=units[code],capacity=12,
                  geometry=dict(type='Point',coordinates=xy))
        buildings[code]=dict(pm_code=pm,units=units[code],ports=12,entry_node='entry:'+code,
            slots=[slot],source_pbo_codes=[pbo],riser_geometries=[],private_riser_edges=[])
        bindings.append(dict(imb_code=code,pbo_code=pbo,pm_code=pm,evidence='ENGINEER_CONFIRMED_ORIGINAL_BINDING'))
    return dict(project_id='ArbitraryRouteAssignment',original=dict(crs='EPSG:32748',layers=layers),
        buildings=buildings,root_assignments=deepcopy(assignments),service_bindings=bindings,
        settings=dict(allow_pm_reassignment=enabled),price_catalog=dict(pm=[[capacity,100.]]))


def route_costs():
    # All four buildings prefer A; A can serve only two 12-port buildings.
    return {'B1':{'A':1.,'B':10.},'B2':{'A':1.,'B':9.},
            'B3':{'A':1.,'B':4.},'B4':{'A':1.,'B':3.}}


def test_policy_disabled_returns_only_unchanged_baseline():
    source=project(enabled=False);before=deepcopy(source)
    variants=api().propose_assignments(source,route_costs())
    assert len(variants)==1
    assert variants[0]['id']=='BASELINE'
    assert variants[0]['root_assignments']==before['root_assignments']
    assert variants[0]['proof']['policy_authorized'] is False
    assert source==before


def test_capacity_constrained_nearest_keeps_baseline_and_full_weighted_demand():
    source=project();before=deepcopy(source)
    variants=api().propose_assignments(source,route_costs(),maximum_candidates=3)
    assert variants[0]['root_assignments']==before['root_assignments']
    best=variants[1]
    assert best['root_assignments']=={'B1':'A','B2':'A','B3':'B','B4':'B'}
    assert best['proof']['weighted_route_m']==16.
    assert variants[0]['proof']['weighted_route_m']==45.
    assert len(variants)<=3
    for variant in variants:
        proof=variant['proof']
        assert set(variant['root_assignments'])==set(source['buildings'])
        assert proof['total_units']==11
        assert proof['total_ports']==48
        assert proof['port_limit_per_pm']==24
        assert proof['whole_buildings_only'] is True
        assert proof['global_optimum_claimed'] is False
        assert all(0<pm['building_count']and pm['ports']<=24 for pm in proof['per_pm'].values())
    assert source==before
    assert json.loads(json.dumps(variants))==variants


def test_full_cabinets_can_improve_through_pair_swap_without_splitting_a_building():
    source=project()
    variants=api().propose_assignments(source,route_costs())
    best=variants[1]
    assert best['proof']['proposal_type']=='PAIR_SWAP'
    assert 'PAIR_SWAP'in best['proof']['proposal_methods']
    changed=[code for code,pm in best['root_assignments'].items()if source['root_assignments'][code]!=pm]
    assert changed==['B2','B3']


def test_legal_single_building_move_keeps_every_active_pm_nonempty():
    source=project({'B1':'A','B2':'B','B3':'B'},{'B1':3,'B2':2,'B3':1},capacity=36)
    costs={'B1':{'A':1,'B':10},'B2':{'A':1,'B':5},'B3':{'A':1,'B':2}}
    best=api().propose_assignments(source,costs)[1]
    assert best['root_assignments']=={'B1':'A','B2':'A','B3':'B'}
    assert best['proof']['proposal_type']=='SINGLE_BUILDING_MOVE'
    assert best['proof']['weighted_route_m']==7
    assert best['proof']['per_pm']['B']['building_count']==1


def test_foreign_pm_and_nonfinite_routes_never_become_design_assignments():
    source=project();costs=route_costs()
    costs['B1']={'A':1,'B':float('inf'),'InventedPM':0,'ExistingNRO':0}
    costs['B2']['A']=float('nan')
    costs['B3']['B']=-1
    variants=api().propose_assignments(source,costs)
    for variant in variants:
        if not variant['proof']['feasible']:continue
        assert variant['root_assignments']['B1']=='A'
        assert variant['root_assignments']['B2']=='B'
        assert variant['root_assignments']['B3']=='A'
        assert set(variant['root_assignments'].values())=={'A','B'}
    assert json.loads(json.dumps(variants,allow_nan=False))==variants


def test_no_improvement_returns_baseline_and_no_global_optimum_claim():
    source=project();costs={code:{'A':1,'B':1}for code in source['buildings']}
    variants=api().propose_assignments(source,costs)
    assert len(variants)==1
    assert variants[0]['proof']['search']['reason']=='NO_STRICT_FEASIBLE_IMPROVEMENT'
    assert variants[0]['proof']['global_optimum_claimed'] is False


def test_missing_baseline_route_is_disclosed_and_can_be_repaired_without_source_edit():
    source=project();before=deepcopy(source);costs=route_costs();costs['B1'].pop('A')
    variants=api().propose_assignments(source,costs)
    assert variants[0]['id']=='BASELINE'
    assert variants[0]['proof']['feasible'] is False
    assert 'PM_ASSIGNMENT_LEGAL_ROUTE_MISSING:B1:A'in variants[0]['proof']['blocking_issues']
    assert len(variants)>1
    assert all(variant['proof']['feasible']for variant in variants[1:])
    assert all(variant['root_assignments']['B1']=='B'for variant in variants[1:])
    assert source==before


def test_apply_changes_only_design_fields_and_preserves_source_geometry_and_ref_pm():
    source=project();before=deepcopy(source)
    source_hash=checksum(source['original'])
    variant=api().propose_assignments(source,route_costs())[1]
    applied=api().apply_assignment(source,variant)
    assert source==before
    assert applied['original']==before['original']
    assert checksum(applied['original'])==source_hash
    assert applied['root_assignments']==variant['root_assignments']
    for code,building in applied['buildings'].items():
        assert building['pm_code']==variant['root_assignments'][code]
        original=deepcopy(before['buildings'][code]);original['pm_code']=building['pm_code']
        assert building==original
    for old,new in zip(before['service_bindings'],applied['service_bindings']):
        assert new['pm_code']==variant['root_assignments'][old['imb_code']]
        assert new['design_pm_code']==new['pm_code']
        assert new['evidence']==old['evidence']
    metadata=applied['pm_assignment_design']
    assert metadata['user_authorized'] is True
    assert metadata['source_objects_modified'] is False
    assert metadata['source_ref_pm_rewritten'] is False
    assert metadata['full_engine_replay_required'] is True


def test_unavailable_route_for_any_root_cannot_become_feasible_alternative():
    source=project();costs=route_costs();costs['B1']={}
    variants=api().propose_assignments(source,costs)
    assert len(variants)==1
    assert variants[0]['proof']['feasible'] is False


def test_apply_requires_authorization_and_original_variant_binding():
    source=project();variant=api().propose_assignments(source,route_costs())[1]
    disabled=deepcopy(source);disabled['settings']['allow_pm_reassignment']=False
    with pytest.raises(ValueError,match='PM_ASSIGNMENT_NOT_AUTHORIZED'):
        api().apply_assignment(disabled,variant)
    tampered=deepcopy(variant);tampered['root_assignments']['B1']='InventedPM'
    with pytest.raises(ValueError,match='PM_ASSIGNMENT_'):
        api().apply_assignment(source,tampered)
    changed=deepcopy(source);changed['original']['layers']['IMB'][0]['geometry']['coordinates'][0]+=.1
    with pytest.raises(ValueError,match='PM_ASSIGNMENT_VARIANT_SOURCE_MISMATCH'):
        api().apply_assignment(changed,variant)


@pytest.mark.parametrize('limit',[0,-1,True])
def test_invalid_candidate_limit_is_rejected(limit):
    with pytest.raises(ValueError,match='PM_ASSIGNMENT_CANDIDATE_LIMIT'):
        api().propose_assignments(project(),route_costs(),maximum_candidates=limit)


def test_disabled_baseline_without_route_probe_is_unchanged_and_left_for_full_replay():
    source=project(enabled=False)
    baseline=api().propose_assignments(source,{})[0]
    assert baseline['proof']['feasible'] is False
    result=api().apply_assignment(source,baseline)
    assert result['original']==source['original']
    assert result['root_assignments']==source['root_assignments']
    assert result['buildings']==source['buildings']
    assert result['pm_assignment_design']['full_engine_replay_required'] is True
    assert result['pm_assignment_design']['proof']['feasible'] is False


def test_optimized_variant_cannot_apply_after_its_route_evidence_is_removed():
    source=project();variant=api().propose_assignments(source,route_costs())[1]
    variant['proof']['selected_legal_routes']={}
    with pytest.raises(ValueError,match='PM_ASSIGNMENT_VARIANT_NOT_FEASIBLE'):
        api().apply_assignment(source,variant)


def admitted_probe(tmp_path,engine,isolate_b=False):
    """A tiny graph is independently checked against the real surface policy."""
    import networkx as nx
    from shapely.geometry import Point,LineString,box,mapping
    from shapely.ops import unary_union
    import eja_solver as solver
    from generic_source_contract import freeze_input_contract
    source=project({'B1':'A','B2':'B'},{'B1':2,'B2':2})
    source['original']['layers']['SITE']=source['original']['layers']['SITE'][:2]
    source['original']['layers']['SITE'][1]['geometry']['coordinates']=[20,0]
    for code,xy in [('B1',[22,20]),('B2',[2,20])]:
        source['buildings'][code]['slots'][0]['geometry']['coordinates']=xy
        for layer in ['IMB','BOITE']:
            next(row for row in source['original']['layers'][layer]if row['properties']['CODE']==(code if layer=='IMB'else'P'+code))['geometry']['coordinates']=xy
    buildings=[dict(properties={'CODE':code},geometry=mapping(face))for code,face in
               [('B1',box(20,18,24,22)),('B2',box(0,18,4,22))]]
    unknown=box(9,-2,11,18)
    if isolate_b:unknown=unknown.union(box(18,-2,26,6).difference(box(19,-1,21,1)))
    scope=box(-2,-2,26,24)
    free=scope.difference(unary_union([box(20,18,24,22),box(0,18,4,22)])).difference(unknown)
    record=dict(crs='EPSG:32748',analysis_crs='EPSG:32748',routing_policy={'allow_shared_boundary_entry':False},layers=dict(
        buildings=buildings,roads=[],obstacles_static=[],design_scope=[dict(geometry=mapping(scope))],
        routing_surface_candidates=[dict(geometry=mapping(free))],unconfirmed_ground=[dict(geometry=mapping(unknown))]))
    coordinates={'a':(0,2),'b':(0,16),'c':(8,20),'d':(12,20),'e':(18,20),'f':(6,20),'r':(20,2),'h':(20,16)}
    graph=nx.Graph()
    for node,xy in coordinates.items():
        if isolate_b and node=='r':continue
        graph.add_node(node,geometry=mapping(Point(xy)))
    for a,b in [('a','b'),('b','c'),('c','d'),('d','e'),('c','f'),('r','h'),('h','e')]:
        if a not in graph or b not in graph:continue
        line=LineString([coordinates[a],coordinates[b]])
        graph.add_edge(a,b,geometry=mapping(line),length_m=line.length)
    graph.add_node('root',geometry=mapping(Point(0,0)))
    graph.add_edge('root','a',geometry=mapping(LineString([(0,0),coordinates['a']])),length_m=2.,source_id='FIXED_SOURCE_PM_ACCESS')
    entries={code:[dict(node=host,geometry=mapping(LineString([coordinates[host],target])),length_m=4.)]
        for code,host,target in [('B1','e',(22,20)),('B2','f',(2,20))]}
    folder=tmp_path/'input';output=tmp_path/'solve'
    for name in solver.FIXED_INPUTS:solver.dump(folder/(name+'.json'),{})
    for name,value in [('original-records',source['original']),('buildings',source['buildings']),
                       ('source-contract',freeze_input_contract(source['original'],source['buildings'],'EPSG:32748')),
                       ('design-surfaces',record)]:solver.dump(folder/(name+'.json'),value)
    for name,value in [('public-graph',solver.serial(graph)),('entry-options',entries),('design-surfaces',record),
                       ('graph-proof',dict(status='PASS',buildings=2,graph_origin='EXPLICIT_TEST_GRAPH_RECHECKED_AGAINST_REAL_ADMISSION'))]:
        solver.dump(output/'graph'/(name+'.json'),value)
    from test_generic_project_import import RUNTIME
    request=dict(engine_root=str(RUNTIME),metric_crs='EPSG:32748',root_code='A',project_id='ExplicitGraphTest',
        input_directory=str(folder),output_directory=str(output),require_source_contract=True,no_roads_confirmed=True,
        allow_shared_boundary_entry=False)
    solver.dump(output/'graph/input-pins.json',solver.input_pins(request))
    return source,request


def test_route_matrix_uses_real_admitted_graph_detour_and_legal_private_entry(tmp_path,engine):
    source,request=admitted_probe(tmp_path,engine)
    before=deepcopy(source)
    matrix=api().compute_route_costs(request,source)
    assert set(matrix)=={'B1','B2'}
    assert all(set(row)=={'A','B'}for row in matrix.values())
    # The direct A→B1 chord crosses unknown ground. The legal graph must detour.
    assert matrix['B1']['A']> (22**2+20**2)**.5+1
    assert matrix['B1']['B']<matrix['B1']['A']
    assert matrix['B2']['A']<matrix['B2']['B']
    variant=api().propose_assignments(source,matrix)[1]
    assert variant['root_assignments']=={'B1':'B','B2':'A'}
    assert source==before


def test_isolated_source_pm_does_not_receive_euclidean_route_cost(tmp_path,engine):
    source,request=admitted_probe(tmp_path,engine,isolate_b=True)
    matrix=api().compute_route_costs(request,source)
    assert all(set(row)=={'A'}for row in matrix.values())
    variants=api().propose_assignments(source,matrix)
    assert len(variants)==1
    assert variants[0]['proof']['feasible'] is False


def test_route_probe_rejects_changed_frozen_surface_inputs(tmp_path,engine):
    source,request=admitted_probe(tmp_path,engine)
    path=Path(request['input_directory'])/'design-surfaces.json'
    raw=json.loads(path.read_text('utf8'));raw['routing_policy']['allow_shared_boundary_entry']=True
    path.write_text(json.dumps(raw),'utf8')
    with pytest.raises(ValueError,match='INPUT_CHANGED_SINCE_FRESH_GRAPH'):
        api().compute_route_costs(request,source)


def portal_probe(tmp_path,case):
    from test_generic_portal_routing import attach
    from shapely.geometry import mapping
    import eja_solver as solver
    from generic_source_contract import freeze_input_contract
    from test_generic_project_import import RUNTIME
    admitted=attach(case)
    assert admitted['gates'][0]['graph_usable']
    source=project({'A':'PM_OUT','B':'PM_OUT'},{'A':1,'B':1})
    source['original']['layers']['SITE']=[dict(properties={'CODE':code,'TYPE':'PM'},geometry=mapping(point))
        for code,point in [('PM_OUT',case['points']['root']),('PM_OUT2',case['points']['outer'])]]
    for code in ['A','B']:
        xy=case['buildings'][code]['slots'][0]['geometry']['coordinates']
        source['buildings'][code]['slots'][0]['geometry']['coordinates']=deepcopy(xy)
        for layer in ['IMB','BOITE']:
            row=next(row for row in source['original']['layers'][layer]if row['properties']['CODE']==(code if layer=='IMB'else'P'+code))
            row['geometry']['coordinates']=deepcopy(xy)
    folder=tmp_path/'portal-input';output=tmp_path/'portal-solve'
    for name in solver.FIXED_INPUTS:solver.dump(folder/(name+'.json'),{})
    for name,value in [('original-records',source['original']),('buildings',source['buildings']),
        ('source-contract',freeze_input_contract(source['original'],source['buildings'],'EPSG:32748')),
        ('design-surfaces',case['record'])]:solver.dump(folder/(name+'.json'),value)
    for name,value in [('public-graph',solver.serial(case['graph'])),('entry-options',admitted['entry_options']),
        ('design-surfaces',case['record']),('project-portals',admitted),('graph-proof',{'status':'PASS','buildings':2})]:
        solver.dump(output/'graph'/(name+'.json'),value)
    request=dict(engine_root=str(RUNTIME),metric_crs='EPSG:32748',root_code='PM_OUT',project_id='AuthorizedPortalProbe',
        input_directory=str(folder),output_directory=str(output),require_source_contract=True,no_roads_confirmed=True,
        allow_shared_boundary_entry=True,generic_portal_groups=deepcopy(case['groups']))
    solver.dump(output/'graph/input-pins.json',solver.input_pins(request))
    return source,request


def test_route_proxy_uses_only_revalidated_exact_portal_cores(tmp_path,case):
    source,request=portal_probe(tmp_path,case)
    before=deepcopy(source)
    matrix=api().compute_route_costs(request,source)
    assert set(matrix)=={'A','B'}
    assert all(set(row)=={'PM_OUT','PM_OUT2'}for row in matrix.values())
    assert source==before


def test_stale_portal_source_hash_cannot_authorize_assignment_route_proxy(tmp_path,case):
    source,request=portal_probe(tmp_path,case)
    case['path'].write_text('source changed after graph approval','utf8')
    with pytest.raises(ValueError,match='PROJECT_PORTAL_.*SOURCE_HASH'):
        api().compute_route_costs(request,source)


def test_assignment_proxy_does_not_buffer_approved_core_into_an_extra_public_strip(tmp_path,case):
    from shapely.geometry import shape,mapping
    from shapely.affinity import translate
    source,request=portal_probe(tmp_path,case)
    path=Path(request['output_directory'])/'graph/public-graph.json'
    raw=json.loads(path.read_text('utf8'))
    edge=next(row for row in raw['edges']if row.get('portal_id'))
    edge['geometry']=mapping(translate(shape(edge['geometry']),xoff=.0005))
    path.write_text(json.dumps(raw),'utf8')
    with pytest.raises(ValueError,match='PM_ROUTE_PROBE_PUBLIC_EDGE_NOT_ADMITTED'):
        api().compute_route_costs(request,source)


def test_routes_cli_writes_the_actual_admitted_matrix(tmp_path,engine,monkeypatch):
    import sys
    source,request=admitted_probe(tmp_path,engine)
    request_file=tmp_path/'request.json';project_file=tmp_path/'project.json';output=tmp_path/'routes.json'
    request_file.write_text(json.dumps(request),'utf8');project_file.write_text(json.dumps(source),'utf8')
    monkeypatch.setattr(sys,'argv',['generic_pm_assignment.py','routes',str(request_file),str(project_file),str(output)])
    assert api()._main()==0
    result=json.loads(output.read_text('utf8'))
    assert result['status']=='PASS'
    assert result['route_costs']['B1']['B']<result['route_costs']['B1']['A']
    assert result['assignment_route_proxy_only'] is True
    assert result['portal_quota_checked'] is False
    assert result['full_engine_replay_required'] is True


def test_port_limit_uses_six_288_feeders_even_when_catalogue_offers_2048_ports():
    source=project({'B1':'A','B2':'B'},{'B1':145,'B2':145},capacity=2048)
    source['original']['layers']['BOITE']=[]
    for code,building in source['buildings'].items():
        slots=[]
        for index in range(145):
            pbo=f'{code}_P{index}'
            geometry=deepcopy(building['slots'][0]['geometry'])
            slots.append(dict(source_pbo_codes=[pbo],units=1,capacity=12,geometry=geometry))
            source['original']['layers']['BOITE'].append(dict(properties=dict(CODE=pbo,TYPE='PBO',REF_PM=building['pm_code']),geometry=deepcopy(geometry)))
        building.update(slots=slots,source_pbo_codes=[slot['source_pbo_codes'][0]for slot in slots],ports=1740)
    variants=api().propose_assignments(source,{'B1':{'A':1,'B':2},'B2':{'A':2,'B':1}})
    assert len(variants)==1
    assert variants[0]['proof']['port_limit_per_pm']==1728
    assert variants[0]['proof']['feasible'] is False
    assert any('PM_ASSIGNMENT_PM_PORT_CAPACITY'in reason for reason in variants[0]['proof']['blocking_issues'])
