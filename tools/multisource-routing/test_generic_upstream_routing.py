"""Fresh upstream routes use the existing hard geometry gates and optical stars."""
from copy import deepcopy
import importlib

import networkx as nx
import pytest
from shapely.geometry import Point,LineString,box,mapping,shape
from shapely.ops import unary_union

from test_design_metric_context import engine


def api():return importlib.import_module('generic_upstream_routing')


def case(engine,*,building=None,unknown=None,block=None):
    reviewed=engine('reviewed_surface_routing')
    scope=box(-2,-2,12,12)
    record=dict(crs='EPSG:32748',routing_policy=dict(building_boundary_tolerance_m=0,ground_boundary_tolerance_m=0),
        layers=dict(buildings=[]if building is None else[dict(properties=dict(CODE='WALL'),geometry=mapping(building))],
            obstacles_static=[],roads=[],unknown_ground=[]if unknown is None else[dict(geometry=mapping(unknown))],
            unconfirmed_ground=[],routing_surface_candidates=[dict(geometry=mapping(scope if unknown is None else scope.difference(unknown)))],
            design_scope=[dict(geometry=mapping(scope))]))
    if block is not None:record['manual_revision']=dict(revision_id='BLOCKED',passage_blocks=[dict(properties=dict(CODE='BLOCK',action='BLOCK'),geometry=mapping(block))])
    policy=reviewed.admit_surfaces(record,tolerance_m=0);road=reviewed.road_policy(policy['roads'],verge_m=1.)
    points={'N':Point(0,0),'A':Point(0,5),'B':Point(5,5),'C':Point(10,5),'D':Point(5,0),'P1':Point(10,0),'P2':Point(10,10)}
    graph=nx.Graph()
    for key,point in points.items():graph.add_node(key,geometry=mapping(point))
    for a,b in [('N','A'),('A','B'),('B','C'),('C','P1'),('C','P2'),('N','D'),('D','P1'),('D','P2')]:
        line=LineString([points[a],points[b]]);graph.add_edge(a,b,geometry=mapping(line),length_m=line.length)
    package=dict(crs='EPSG:32748',layers={key:[]for key in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO')})
    for code,kind,key in [('NRO','NRO','N'),('PM1','PM','P1'),('PM2','PM','P2')]:
        package['layers']['SITE'].append(dict(properties=dict(CODE=code,TYPE=kind),geometry=mapping(points[key])))
    project=dict(metric_crs='EPSG:32748',settings={},groups=[],surfaces=dict(crs='EPSG:32748',layers=dict(buildings=record['layers']['buildings'])))
    options=dict(public_graph=graph,record=record,policy=policy,road=road,seconds=2.,max_candidates=8,connector_neighbours=4)
    return package,project,dict(metric_crs='EPSG:32748'),options


def test_fixed_nro_and_pm_points_generate_independent_star_paths_and_noded_shared_physical_edges(engine):
    package,project,request,options=case(engine);before=deepcopy(package);nodes=deepcopy(dict(options['public_graph'].nodes(data=True)))
    result=api().generate_upstream_routes(package,project,request,**options)
    assert result['status']=='PASS' and result['candidates']
    assert package==before and dict(options['public_graph'].nodes(data=True))==nodes
    assert result['audit']['global_optimum_claimed']is False
    assert {'DIRECT_SHORTEST','SHARED_ORDER'}<=set(result['audit']['attempted_strategy_families'])
    for candidate in result['candidates']:
        segments={row['id']:row for row in candidate['physical_segments']}
        assert set(candidate['pm_paths'])=={'PM1','PM2'}
        for pm,path in candidate['pm_paths'].items():
            line=shape(path['geometry']);target=Point(10,0 if pm=='PM1'else 10)
            assert Point(line.coords[0]).equals(Point(0,0)) and Point(line.coords[-1]).equals(target)
            assert path['nro_code']=='NRO' and path['pm_code']==pm
            assert path['edge_ids'] and all(pm in segments[code]['owners']for code in path['edge_ids'])
        assert candidate['geometric_audit']['status']=='PASS'


@pytest.mark.parametrize('mode',['COST','LENGTH'])
def test_existing_planned_downstream_civil_reuse_is_exact_geometry_not_a_capacity_claim(engine,mode):
    package,project,request,options=case(engine)
    package['layers']['INFRASTRUCTURE']=[dict(properties=dict(CODE='PLANNED',TYPE='SOUTERRAIN'),geometry=mapping(LineString([(0,0),(5,0),(10,0)])))]
    result=api().generate_upstream_routes(package,project,request,mode=mode,**options)
    assert result['status']=='PASS'
    assert any(c['screening_proxy']['downstream_overlap_m']>0 for c in result['candidates'])
    assert result['audit']['source_capacity_assumed']is False
    assert all(c['screening_proxy']['is_formal_quote']is False for c in result['candidates'])
    if mode=='LENGTH':assert result['audit']['catalogue_prices_read']is False


@pytest.mark.parametrize('obstacle',['building','unknown','manual_block'])
def test_old_candidate_edges_and_new_anchor_connectors_cannot_bypass_hard_masks(engine,obstacle):
    obstruction=box(4,-1,6,1);block=LineString([(5,-1),(5,1)])
    package,project,request,options=case(engine,**({'block':block}if obstacle=='manual_block'else{obstacle:obstruction}))
    result=api().generate_upstream_routes(package,project,request,**options)
    assert result['status']=='PASS'
    for candidate in result['candidates']:
        for path in candidate['pm_paths'].values():
            line=shape(path['geometry'])
            assert not line.intersects(block)if obstacle=='manual_block'else line.intersection(obstruction.buffer(-1e-7)).length==0


def test_fixed_nro_inside_a_building_stays_blocked_and_does_not_invent_an_exit(engine):
    package,project,request,options=case(engine,building=box(-1,-1,1,1))
    with pytest.raises(ValueError,match='SITE_NOT_ON_ADMITTED_PUBLIC_GROUND'):
        api().generate_upstream_routes(package,project,request,**options)


def test_multiple_nro_require_explicit_assignment_instead_of_nearest_station(engine):
    package,project,request,options=case(engine)
    package['layers']['SITE'].append(dict(properties=dict(CODE='OTHER_NRO',TYPE='NRO'),geometry=mapping(Point(0,10))))
    with pytest.raises(ValueError,match='EXPLICIT_PM_NRO_ASSIGNMENT_REQUIRED'):
        api().generate_upstream_routes(package,project,request,**options)
    result=api().generate_upstream_routes(package,project,request,pm_to_nro={'PM1':'NRO','PM2':'OTHER_NRO'},**options)
    assert result['status']=='PASS'
    assert all(c['pm_paths']['PM2']['nro_code']=='OTHER_NRO'for c in result['candidates'])
    project['settings']['pm_nro_assignments']={'PM1':'NRO','PM2':'OTHER_NRO'}
    assert api().generate_upstream_routes(package,project,request,**options)['status']=='PASS'


def test_final_screen_rejects_pm_transit_wrong_endpoints_and_group_quota_for_complete_union(engine):
    package,project,request,options=case(engine)
    result=api().generate_upstream_routes(package,project,request,**options);candidate=deepcopy(result['candidates'][0])
    candidate['pm_paths']['PM2']['geometry']=mapping(LineString([(0,0),(10,0),(10,10)]))
    with pytest.raises(ValueError,match='PM_TRANSIT'):
        api().audit_upstream_candidate(candidate,package,project,request,**{key:options[key]for key in ('record','policy','road')})
    candidate=deepcopy(result['candidates'][0]);candidate['pm_paths']['PM1']['geometry']=mapping(LineString([(1,0),(10,0)]))
    with pytest.raises(ValueError,match='FIXED_ENDPOINT'):
        api().audit_upstream_candidate(candidate,package,project,request,**{key:options[key]for key in ('record','policy','road')})
    candidate=deepcopy(result['candidates'][0])
    request['generic_group_entry_contracts']=[dict(id='COUNT_ONLY',region=mapping(box(4,-1,6,1)),region_basis='EXPLICIT_COUNTING_LINE',
        maximum_entries=1,unrestricted_openings=[])]
    candidate['pm_paths']['PM1']['geometry']=mapping(LineString([(0,0),(10,0)]))
    with pytest.raises(ValueError,match='GROUP_ENTRY_LIMIT'):
        api().audit_upstream_candidate(candidate,package,project,request,**{key:options[key]for key in ('record','policy','road')})


def test_final_screen_uses_the_actual_road_gate_instead_of_trusting_existing_carrier(engine):
    package,project,request,options=case(engine)
    reviewed=engine('reviewed_surface_routing');roads=box(-1,-2,11,2)
    options['record']['layers']['roads']=[dict(geometry=mapping(roads))]
    options['road']=reviewed.road_policy(roads,verge_m=1.)
    candidate=dict(pm_paths={pm:dict(nro_code='NRO',pm_code=pm,geometry=mapping(LineString([(0,0),(10,0 if pm=='PM1'else 10)])))for pm in ('PM1','PM2')})
    with pytest.raises(ValueError,match='ROAD_CONSTRAINT'):
        api().audit_upstream_candidate(candidate,package,project,request,**{key:options[key]for key in ('record','policy','road')})


def test_physical_path_ids_must_form_the_ordered_nro_to_pm_chain(engine):
    package,project,request,options=case(engine)
    segments=[dict(id='S0',geometry=mapping(LineString([(0,0),(5,0)])),owners=['PM1','PM2']),
        dict(id='S1',geometry=mapping(LineString([(5,0),(10,0)])),owners=['PM1']),
        dict(id='S2',geometry=mapping(LineString([(5,0),(10,10)])),owners=['PM2'])]
    candidate=dict(physical_segments=segments,pm_paths={pm:dict(nro_code='NRO',pm_code=pm,
        geometry=mapping(LineString([(0,0),(5,0),(10,0 if pm=='PM1'else 10)])),
        edge_ids=['S0','S1'if pm=='PM1'else'S2'],edge_directions=[1,1])for pm in ('PM1','PM2')})
    context={key:options[key]for key in ('record','policy','road')}
    assert api().audit_upstream_candidate(candidate,package,project,request,**context)['status']=='PASS'
    candidate['pm_paths']['PM1']['edge_ids'].reverse()
    with pytest.raises(ValueError,match='PHYSICAL_PATH_ORDER'):
        api().audit_upstream_candidate(candidate,package,project,request,**context)


def test_actual_formal_upstream_carriers_are_audited_after_noding(engine):
    package,project,request,options=case(engine,building=box(4,-1,6,1))
    result=api().generate_upstream_routes(package,project,request,**options);candidate=result['candidates'][0]
    package['planned_upstream_contract']=dict(parallel_groups={})
    for segment in candidate['physical_segments']:
        package['layers']['INFRASTRUCTURE'].append(dict(properties=dict(CODE=segment['id'],TYPE='SOUTERRAIN'),geometry=deepcopy(segment['geometry'])))
    for pm,path in candidate['pm_paths'].items():
        code='UP_'+pm;package['layers']['CABLE'].append(dict(properties=dict(CODE=code,TYPE_CABLE='TRANSPORT',MODE_POSE='SOUTERRAIN',ORIGINE='NRO',EXTREMITE=pm),geometry=deepcopy(path['geometry'])))
        package['planned_upstream_contract']['parallel_groups'][pm]=dict(nro_code='NRO',pm_code=pm,cable_codes=[code],infrastructure_codes=path['edge_ids'])
    context={key:options[key]for key in ('record','policy','road')}
    assert api().audit_upstream_physical_package(package,project,request,**context)['status']=='PASS'
    package['layers']['INFRASTRUCTURE'][0]['geometry']=mapping(LineString([(0,0),(10,0)]))
    with pytest.raises(ValueError,match='BUILDING_INTERIOR'):
        api().audit_upstream_physical_package(package,project,request,**context)


def test_reuse_weighted_nonplanar_graph_path_removes_loops_only_on_its_existing_linework(engine):
    package,project,request,options=case(engine)
    coordinates=[(0,0),(8,8),(0,8),(8,0),(10,0)]
    package['layers']['INFRASTRUCTURE']=[dict(properties=dict(CODE='R'+str(i),TYPE='SOUTERRAIN'),
        geometry=mapping(LineString([a,b])))for i,(a,b)in enumerate(zip(coordinates,coordinates[1:]))]
    options['seconds']=4.
    result=api().generate_upstream_routes(package,project,request,**options)
    reused=[c for c in result['candidates']if c['strategy'].startswith(('REUSE_WEIGHTED','SHARED_REUSE'))
        and c['pm_paths']['PM1']['length_m']>10.1]
    assert reused
    for candidate in reused:
        route=shape(candidate['pm_paths']['PM1']['geometry'])
        assert route.is_simple and route.difference(LineString(coordinates)).length<=1e-7
        assert candidate['pm_paths']['PM1']['loop_removal']['geometry_added_m']==0
