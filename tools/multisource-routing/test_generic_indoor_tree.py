"""Source branching and conservative downstream-port replay regressions."""
from copy import deepcopy
import importlib
from pathlib import Path

import networkx as nx
import pytest
from pyproj import Transformer
from shapely.geometry import Point, LineString, mapping, shape
from shapely.ops import transform

import generic_project_model as model
from generic_project_import import create_project, read
from generic_source_contract import freeze_input_contract, validate_input_contract
from test_design_metric_context import engine
from test_generic_project_import import payload, RUNTIME


def branch():
    points={'P0':(1,1),'P1':(4,4),'P2':(7,1)}
    planning=dict(crs='EPSG:32748',layers=dict(CABLE=[]))
    for start,end in [('P0','P1'),('P0','P2')]:
        planning['layers']['CABLE'].append(dict(properties=dict(CODE=start+end,
            ORIGINE=start,EXTREMITE=end,MODE_POSE='IMMEUBLE'),
            geometry=mapping(LineString([points[start],points[end]]))))
    buildings=dict(B=dict(entry_node='entry:B',units=3,ports=48,
        source_pbo_codes=['P0','P1','P2'],slots=[dict(source_pbo_codes=[code],
        units=1,capacity=capacity,geometry=mapping(Point(points[code])))
        for code,capacity in zip(['P0','P1','P2'],[12,24,12])]))
    return planning,buildings


def test_source_branch_becomes_exact_private_edges_without_synthetic_slot_chain():
    planning,buildings=branch();before=deepcopy(buildings)
    actual=model._indoor_paths(planning,buildings,'EPSG:32748')['B']
    assert [(r['from_slot'],r['to_slot'])for r in actual['private_riser_edges']]==[(0,1),(0,2)]
    assert [r['geometry']for r in actual['private_riser_edges']]==[r['geometry']for r in planning['layers']['CABLE']]
    assert actual['riser_geometries']==[]
    assert buildings==before


def test_source_tree_cannot_reverse_explicit_entry_direction():
    planning,buildings=branch()
    planning['layers']['CABLE'][0]['properties'].update(ORIGINE='P1',EXTREMITE='P0')
    with pytest.raises(ValueError,match='OWNED_PBO_ROOTED_TREE_REQUIRED:B'):
        model._indoor_paths(planning,buildings,'EPSG:32748')


def _ready_branch(tmp_path):
    request=payload(tmp_path,1)
    request['layers']['SITE'][0]['properties']['COMMENT']='Imported source comment'
    request['field_evidence']=[dict(layer='SITE',code='PM1',field='COMMENT',value='Imported source comment',
        basis='SURVEY_FACT',source_refs=['CAD_HANDLE:AB8'],rule_id='PROVIDED_EVIDENCE',confidence=.9,scope='OBJECT',review_status='SOURCE_DECLARED')]
    transform_source=Transformer.from_crs('EPSG:32748','EPSG:4326',always_xy=True).transform
    request['layers']['IMB'][0]['properties']['NB_LOC_TOT']=3
    p0=request['layers']['BOITE'][0]
    for code,x,y in [('P2',500023,9200021),('P3',500021,9200023)]:
        p=deepcopy(p0);p['properties']['CODE']=code
        p['geometry']=mapping(transform(transform_source,Point(x,y)))
        request['layers']['BOITE'].append(p)
        request['service_bindings'].append(dict(imb_code='B1',pbo_code=code,pm_code='PM1',allocated_units=1))
    request['service_bindings'][0]['allocated_units']=1
    result=create_project(request,RUNTIME)
    assert result['status']=='READY',result
    project=read(result['input_path']);original=project['original'];original['metric_crs']=project['metric_crs']
    for slot,capacity in zip(project['buildings']['B1']['slots'],[12,24,12]):slot['capacity']=capacity
    project['buildings']['B1']['ports']=48
    points={r['properties']['CODE']:r['geometry']for key in ['IMB','BOITE']for r in original['layers'][key]}
    for start,end in [('P1','P2'),('P1','P3'),('P2','B1')]:
        geometry=dict(type='LineString',coordinates=[points[start]['coordinates'],points[end]['coordinates']])
        name=start+'-'+end
        original['layers']['CABLE'].append(dict(properties=dict(CODE=name,ORIGINE=start,
            EXTREMITE=end,MODE_POSE='IMMEUBLE',CODE_INFRA='I-'+name),geometry=geometry))
        original['layers']['INFRASTRUCTURE'].append(dict(properties=dict(CODE='I-'+name,
            ORIGINE=start,EXTREMITE=end,TYPE='IMMEUBLE'),geometry=deepcopy(geometry)))
    return project


def test_branch_survives_real_adapter_and_fixed_indoor_replay(tmp_path,engine):
    adapter=engine('goal_network_adapter');survey=engine('fixed_indoor_survey')
    project=_ready_branch(tmp_path)
    prepared=model.prepare_project_model(project,RUNTIME)
    tf=Transformer.from_crs('EPSG:4326','EPSG:32748',always_xy=True).transform
    root=transform(tf,shape(project['original']['layers']['SITE'][0]['geometry']))
    entry=shape(prepared['buildings']['B1']['slots'][0]['geometry'])
    line=LineString([root,entry]);target='entry:B1'
    network=dict(metric_crs=project['metric_crs'],mode='COST',candidate_id='branch',districts=[dict(
        pm_code='PM1',root='root',points={'root':mapping(root),target:mapping(entry)},
        edges=[dict(from_node='root',to_node=target,geometry=mapping(line),length_m=line.length)],
        topology=dict(status='PASS',devices={},links=[dict(from_node='root',to_node=target,
            capacity=48,path_nodes=['root',target])]),buildings=prepared['buildings'],straightening=[])])
    package,_=adapter.adapt_goal_network(prepared['seed'],prepared['original'],prepared['profile'],network)
    source_comment=next(e for e in package['field_evidence']if(e['layer'],e['code'],e['field'])==('SITE','PM1','COMMENT'))
    assert source_comment['basis']=='SURVEY_FACT'and source_comment['source_refs']==['CAD_HANDLE:AB8']
    package,audit=survey.configure_fixed_indoor(package,prepared['planning'],prepared['profile'],
        resource_policy=dict(fibres_per_unit=1,reserve_fraction=0,max_parallel_cables=1,use_downstream_ports=True))
    links={r['source_cable_code']:r for r in package['fixed_indoor_contract']['links']}
    assert set(links)=={'P1-P2','P1-P3','P2-B1'}
    assert links['P1-P2']['required_fibres']==24
    assert links['P1-P3']['required_fibres']==12
    assert links['P2-B1']['required_fibres']==3
    cables={r['properties']['CODE']:r for r in package['layers']['CABLE']}
    assert cables[links['P1-P2']['member_codes'][0]]['properties']['CAPACITE']==24
    for source in prepared['original']['layers']['CABLE']:
        assert cables[links[source['properties']['CODE']]['member_codes'][0]]['geometry']==source['geometry']
    contract=engine('fixed_indoor_contract')
    assert contract.validate_fixed_indoor_contract(package)['status']=='PASS'
    broken=deepcopy(package)
    key=links['P1-P2']['member_codes'][0]
    next(r for r in broken['layers']['CABLE']if r['properties']['CODE']==key)['properties']['CAPACITE']=12
    with pytest.raises(ValueError,match='INDOOR_CARRIER_CAPACITY_INSUFFICIENT'):
        contract.validate_fixed_indoor_contract(broken)


def test_private_tree_changes_are_frozen_input_binding_changes(tmp_path):
    project=_ready_branch(tmp_path)
    models=model._indoor_paths(project['original'],project['buildings'],project['metric_crs'])
    frozen=freeze_input_contract(project['original'],models,project['metric_crs'])
    models['B1']['private_riser_edges'][0]['to_slot']=2
    with pytest.raises(ValueError,match='FROZEN_MODEL_BINDINGS_CHANGED'):
        validate_input_contract(project['original'],models,frozen)


def test_downstream_port_envelope_includes_target_and_descendants_legacy_unchanged(engine):
    contract=engine('fixed_indoor_contract')
    package=dict(layers=dict(IMB=[dict(properties=dict(CODE='B',NB_LOC_TOT=3))],
        BOITE=[dict(properties=dict(CODE=code,CAPACITE=capacity))for code,capacity in
               [('P0',12),('P1',24),('P2',12)]],
        CABLE=[dict(properties=dict(ORIGINE=a,EXTREMITE=b))for a,b in [('P0','P1'),('P1','P2')]]),
        relationships=dict(premise_pbo=[dict(premise_code='B',pbo_code=code)for code in ['P0','P1','P2']]),
        full_service_contract=dict(entry_references={'B':'P0'}))
    policy=dict(fibres_per_unit=1,reserve_fraction=0,max_parallel_cables=1)
    assert contract.indoor_required_fibres(package,'B','P1',policy)==3
    policy['use_downstream_ports']=True
    assert contract.indoor_required_fibres(package,'B','P1',policy)==36
    assert contract.indoor_required_fibres(package,'B','P2',policy)==12
    assert contract.indoor_required_fibres(package,'B','B',policy)==3
    policy['reserve_fraction']=.25
    assert contract.indoor_required_fibres(package,'B','P1',policy)==45


def test_legacy_adapter_chain_remains_supported_without_explicit_edges(tmp_path,engine):
    adapter=engine('goal_network_adapter')
    project=_ready_branch(tmp_path)
    # A genuine ordered source chain retains its legacy model representation.
    cable=project['original']['layers']['CABLE'][1]
    cable['properties'].update(ORIGINE='P2',EXTREMITE='P3')
    first=project['original']['layers']['BOITE'][1]['geometry']['coordinates']
    cable['geometry']['coordinates'][0]=deepcopy(first)
    carrier=project['original']['layers']['INFRASTRUCTURE'][1]
    carrier['properties'].update(ORIGINE='P2',EXTREMITE='P3')
    carrier['geometry']=deepcopy(cable['geometry'])
    prepared=model.prepare_project_model(project,RUNTIME)
    building=prepared['buildings']['B1']
    building['riser_geometries']=[edge['geometry']for edge in building.pop('private_riser_edges')]
    # bootstrap froze the explicit form; use a new consistent legacy baseline.
    prepared['seed']=model.bootstrap(prepared['original'],prepared['buildings'],prepared['scope'],
        prepared['seed']['schema'],prepared['profile'],RUNTIME,['LEGACY_CHAIN_REGRESSION'])
    project_coords=Transformer.from_crs('EPSG:4326','EPSG:32748',always_xy=True).transform
    root=transform(project_coords,shape(project['original']['layers']['SITE'][0]['geometry']))
    entry=shape(building['slots'][0]['geometry']);line=LineString([root,entry]);target='entry:B1'
    network=dict(metric_crs=project['metric_crs'],mode='COST',candidate_id='legacy',districts=[dict(
        pm_code='PM1',root='root',points={'root':mapping(root),target:mapping(entry)},
        edges=[dict(from_node='root',to_node=target,geometry=mapping(line),length_m=line.length)],
        topology=dict(status='PASS',devices={},links=[dict(from_node='root',to_node=target,
            capacity=48,path_nodes=['root',target])]),buildings=prepared['buildings'],straightening=[])])
    package,_=adapter.adapt_goal_network(prepared['seed'],prepared['original'],prepared['profile'],network)
    relationships=package['relationships']['premise_pbo']
    aliases={row['source_pbo_code']:row['pbo_code']for row in relationships}
    pairs={(r['properties']['ORIGINE'],r['properties']['EXTREMITE'])for r in package['layers']['CABLE']}
    assert (aliases['P1'],aliases['P2'])in pairs
    assert (aliases['P2'],aliases['P3'])in pairs


def _two_pm_network(tmp_path):
    result=create_project(payload(tmp_path,2,2),RUNTIME)
    assert result['status']=='READY',result
    project=read(result['input_path']);prepared=model.prepare_project_model(project,RUNTIME)
    projector=Transformer.from_crs('EPSG:4326',project['metric_crs'],always_xy=True).transform
    sites={r['properties']['CODE']:r for r in prepared['original']['layers']['SITE']}
    districts=[]
    for pm,imb in [('PM1','B1'),('PM2','B2')]:
        building=prepared['buildings'][imb]
        root=transform(projector,shape(sites[pm]['geometry']))
        entry=shape(building['slots'][0]['geometry']);target=building['entry_node'];line=LineString([root,entry])
        districts.append(dict(pm_code=pm,root='root',points={'root':mapping(root),target:mapping(entry)},
            edges=[dict(from_node='root',to_node=target,geometry=mapping(line),length_m=line.length)],
            topology=dict(status='PASS',devices={},links=[dict(from_node='root',to_node=target,
                capacity=12,path_nodes=['root',target])]),buildings={imb:deepcopy(building)},straightening=[]))
    return prepared,dict(metric_crs=project['metric_crs'],mode='COST',candidate_id='multiPM',districts=districts)


def test_real_adapter_rejects_building_swap_between_two_real_pm(tmp_path,engine):
    adapter=engine('goal_network_adapter')
    prepared,network=_two_pm_network(tmp_path)
    # Keep frozen seed, source, model pm_code and every source point unchanged.
    # Only move each building payload to the other valid source PM district.
    projector=Transformer.from_crs('EPSG:4326','EPSG:32748',always_xy=True).transform
    sites={r['properties']['CODE']:r for r in prepared['original']['layers']['SITE']}
    for district,pm in zip(network['districts'],['PM2','PM1']):
        district['pm_code']=pm
        root=transform(projector,shape(sites[pm]['geometry']))
        district['points']['root']=mapping(root)
        edge=district['edges'][0];line=LineString([root,shape(district['points'][edge['to_node']])])
        edge.update(geometry=mapping(line),length_m=line.length)
    with pytest.raises(ValueError,match='GOAL_FROZEN_PM_ASSIGNMENT'):
        adapter.adapt_goal_network(prepared['seed'],prepared['original'],prepared['profile'],network)


@pytest.mark.parametrize('change', ['pbo_capacity','ports','private_geometry','riser_tree','source_pbo_codes'])
def test_real_adapter_rejects_changed_district_model_binding(tmp_path,engine,change):
    adapter=engine('goal_network_adapter')
    prepared,network=_two_pm_network(tmp_path)
    building=network['districts'][0]['buildings']['B1']
    if change=='pbo_capacity':
        building['slots'][0]['capacity']=24;building['ports']=24
        network['districts'][0]['topology']['links'][0]['capacity']=24
    elif change=='ports':building['ports']=24
    elif change=='private_geometry':building['slots'][0]['geometry']['coordinates'][0]+=.01
    elif change=='riser_tree':building['private_riser_edges']=[dict(from_slot=0,to_slot=0,geometry={})]
    elif change=='source_pbo_codes':building['source_pbo_codes']=['P2']
    with pytest.raises(ValueError,match='FROZEN_MODEL_BINDINGS_CHANGED|SOURCE_PBO_POSITION_CHANGED|BUILDING_DEMAND_ALLOCATION|BUILDING_PBO_BINDING_IDS'):
        adapter.adapt_goal_network(prepared['seed'],prepared['original'],prepared['profile'],network)


def test_real_adapter_accepts_full_two_pm_frozen_bindings(tmp_path,engine):
    adapter=engine('goal_network_adapter')
    prepared,network=_two_pm_network(tmp_path)
    package,_=adapter.adapt_goal_network(prepared['seed'],prepared['original'],prepared['profile'],network)
    assert {row['imb_code']:row['pm_code']for row in package['service_roles']['buildings']}=={'B1':'PM1','B2':'PM2'}


@pytest.mark.parametrize('change,diagnostic', [('duplicate_pm','GOAL_PM_DISTRICT_COVERAGE'),
    ('invent_pm','GOAL_PM_DISTRICT_COVERAGE'),('duplicate_building','GOAL_BUILDING_IDENTITY'),
    ('missing_building','SOURCE_IMB_BUILDING_IDS')])
def test_generic_district_roots_and_buildings_have_complete_unique_frozen_coverage(tmp_path,engine,change,diagnostic):
    adapter=engine('goal_network_adapter')
    prepared,network=_two_pm_network(tmp_path)
    if change=='duplicate_pm':network['districts'][1]['pm_code']='PM1'
    elif change=='invent_pm':network['districts'][1]['pm_code']='InventedPM'
    elif change=='duplicate_building':
        network['districts'][1]['buildings']['B1']=deepcopy(network['districts'][0]['buildings']['B1'])
    elif change=='missing_building':network['districts'][1]['buildings']={}
    with pytest.raises(ValueError,match=diagnostic):
        adapter.adapt_goal_network(prepared['seed'],prepared['original'],prepared['profile'],network)
