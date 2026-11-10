"""Priced parallel upstream bundles enter the ordinary eight-layer strict quote."""
from copy import deepcopy
import importlib
import importlib.util
import json
import pytest
from shapely.geometry import Point,LineString,box,mapping,shape
from test_design_metric_context import engine
from generic_project_import import DEFAULT_PRICES


def upstream():
    assert importlib.util.find_spec('generic_upstream_package')is not None,'generated upstream package module missing'
    return importlib.import_module('generic_upstream_package')


def baseline(engine,capacity=12):
    schema=engine('eight_layer_output').load_schema();layers={k:[]for k in schema}
    x,y=500000.,9000000.
    def row(layer,code,geometry,**props):
        values=dict.fromkeys(schema[layer]);values.update(CODE=code,**props)
        return dict(geometry=mapping(geometry),properties=values)
    layers['SITE']=[row('SITE','NRO',Point(x-10,y),TYPE='NRO',REF_NRO='SOURCE-NRO-ALIAS'),row('SITE','PM',Point(x,y),TYPE='PM')]
    layers['PTECH']=[row('PTECH','PT0',Point(x,y),TYPE='CHAMBRE',NB_BOITIERS=0),row('PTECH','PT1',Point(x+10,y),TYPE='CHAMBRE',NB_BOITIERS=1)]
    layers['BOITE']=[row('BOITE','PBO',Point(x+10,y),TYPE='PBO',CAPACITE=capacity,NB_LOGEMENT=12,NB_FIBRE_UTIL=0,CODE_PTC='PT1',CABLE_AMONT='DOWN',REF_PM='PM',MODE_POSE='CHAMBRE')]
    layers['IMB']=[row('IMB','IMB',Point(x+10,y),BPE_CODE='PBO',NB_LOC_TOT=12)]
    layers['INFRASTRUCTURE']=[row('INFRASTRUCTURE','DI',LineString([(x,y),(x+10,y)]),ORIGINE='PT0',EXTREMITE='PT1',TYPE='SOUTERRAIN',LONGUEUR=10.)]
    layers['CABLE']=[row('CABLE','DOWN',LineString([(x,y),(x+10,y)]),ORIGINE='PM',EXTREMITE='PBO',CAPACITE=capacity,REF_PM='PM',TYPE_CABLE='DISTRIBUTION',MODE_POSE='SOUTERRAIN',LONGUEUR=10.,CODE_INFRA='DI',NB_FIBRE_UTIL=0,NB_FIBRE_DISP=capacity)]
    rel=[dict(premise_code='IMB',pbo_code='PBO',allocated_units=12,allocations={'explicit':12},service_capacity=12,reserve=0)]
    value=dict(crs='EPSG:32748',schema=schema,layers=layers,source_totals=dict(premises=1,units=12),absence_reasons=dict(ZNRO='NO_SOURCE_ZNRO'),
        relationships=dict(premise_pbo=rel,cable_infrastructure=[dict(cable_code='DOWN',infrastructure_code='DI',order=0)],model_codes=[dict(layer=k,code=r['properties']['CODE'],model_id=r['properties']['CODE'])for k,rs in layers.items()for r in rs],boite_support=[dict(boite_code='PBO',ptech_code='PT1',basis='GENERATED_DESIGN',installation_confirmed=False)]),
        association_expectations=dict(premise_pbo=deepcopy(rel),cable_paths={'DOWN':['DI']}),field_evidence=[],
        design_scope=dict(kind='PROJECT_DISTRIBUTION',source_znro=[]),full_service_contract=dict(entry_references={'IMB':'PBO'},source_service_locations_preserved=False,pm_selection=[dict(code='PM',capacity=256,price=35000.,pbo_ports=12)]),
        physical_design=dict(counts={'CHAMBRE':2},civil_m=10.,cost={}))
    profile=dict(metric_crs='EPSG:32748',source_properties={},project_values={},value_domain_profile='morocco')
    value,_=engine('design_service_zones').build_service_zones(value,box(x-20,y-20,x+30,y+20),boundary_crs=value['crs'],boundary_basis='DECLARED_TEST_SCOPE',source_refs=['TEST_EXPLICIT_SCOPE'],metric_crs='EPSG:32748')
    value=engine('design_field_convergence').enrich_design_fields(value,profile)
    return value,profile


@pytest.mark.parametrize('join_x',[500010,500005])
def test_shared_civil_has_one_real_carrier_and_preserves_downstream_cable(engine,join_x):
    engine('design_metric_context').set_metric_crs('EPSG:32748');value,profile=baseline(engine)
    candidate=route();coords=[(499990,9000000),(499990,9000005),(join_x,9000005),(join_x,9000000),(500000,9000000)]
    candidate['pm_paths']['PM'].update(geometry=mapping(LineString(coords)),edge_ids=['A','B','C','D'])
    candidate['physical_segments']=[dict(id=code,geometry=mapping(LineString([a,b])),owners=['PM'],mode='SOUTERRAIN')for code,a,b in zip(['A','B','C','D'],coords,coords[1:])]
    out,audit=upstream().build_upstream_package(value,candidate,DEFAULT_PRICES,profile=profile,engine=engine)
    from shapely.ops import unary_union
    lines=[shape(r['geometry'])for r in out['layers']['INFRASTRUCTURE']]
    assert sum(g.length for g in lines)==pytest.approx(unary_union(lines).length,abs=1e-7)
    old=value['layers']['CABLE'][0];new=next(r for r in out['layers']['CABLE']if r['properties']['CODE']=='DOWN')
    assert new['geometry']==old['geometry']and new['properties']['LONGUEUR']==old['properties']['LONGUEUR']
    transport=next(iter(out['planned_upstream_contract']['parallel_groups'].values()))
    assert set(transport['infrastructure_codes'])&set(out['association_expectations']['cable_paths']['DOWN'])
    if join_x==500005:
        assert len(out['association_expectations']['cable_paths']['DOWN'])==2
        assert any(shape(row['geometry']).distance(Point(join_x,9000000))<1e-8 for row in out['layers']['PTECH'])
    assert engine('full_service_candidates').verify_and_quote(out)['status']=='PASS'


def test_parallel_members_are_checked_by_real_strict_quote(engine):
    engine('design_metric_context').set_metric_crs('EPSG:32748');value,profile=baseline(engine,24)
    out,_=upstream().build_upstream_package(value,route(),DEFAULT_PRICES,profile=profile,engine=engine,bundle_choice={'PM':[12,12]})
    assert len(next(iter(out['planned_upstream_contract']['parallel_groups'].values()))['cable_codes'])==2
    assert engine('full_service_candidates').verify_and_quote(out)['status']=='PASS'
    out.pop('planned_upstream_contract')
    with pytest.raises(ValueError,match='PARALLEL_OPTICAL_PARENT'):
        engine('full_service_candidates').verify_and_quote(out)


def test_existing_maximum_pull_span_adds_priced_wells_without_new_optical_splices(engine):
    engine('design_metric_context').set_metric_crs('EPSG:32748');value,profile=baseline(engine)
    value['physical_design']['policy']={'max_pull_span_m':4.}
    out,audit=upstream().build_upstream_package(value,route(),DEFAULT_PRICES,profile=profile,engine=engine)
    paths=next(iter(out['planned_upstream_contract']['parallel_groups'].values()))['infrastructure_codes']
    index={r['properties']['CODE']:r for r in out['layers']['INFRASTRUCTURE']}
    assert max(index[code]['properties']['LONGUEUR']for code in paths)<=4.+1e-7
    assert len(out['layers']['CABLE'])==len(value['layers']['CABLE'])+1
    assert audit['added_known_cost_components']['ptech']>=3*6000.


def route():
    return dict(candidate_id='synthetic-explicit-public-path',metric_crs='EPSG:32748',nro_code='NRO',
        pm_paths={'PM':dict(ref_nro='NRO',ref_pm='PM',geometry=mapping(LineString([(499990,9000000),(500000,9000000)])),edge_ids=['UP'])},
        physical_segments=[dict(id='UP',geometry=mapping(LineString([(499990,9000000),(500000,9000000)])),owners=['PM'],mode='SOUTERRAIN')],
        geometric_audit={'status':'PASS','basis':'SYNTHETIC_DECLARED_PATH_NOT_REAL_SURVEY'})


def test_catalogue_bundle_choices_are_real_priced_and_different_by_objective():
    module=upstream()
    for demand,cost,n,length_n in [(708,408.,3,3),(564,320.,2,2),(672,400.,4,3),(600,348.,3,3)]:
        choices=module.bundle_options(demand,DEFAULT_PRICES)
        cheapest=min(choices,key=lambda r:(r['unit_price_per_m'],r['cable_count']))
        shortest=min(choices,key=lambda r:(r['cable_count'],r['unit_price_per_m']))
        assert cheapest['unit_price_per_m']==cost and cheapest['cable_count']==n
        assert shortest['cable_count']==length_n
        assert all(set(r['capacities'])<={12,24,48,72,144,288}and r['total_capacity']>=demand for r in choices)
    with pytest.raises(ValueError,match='UPSTREAM_CABLE_CATALOG'):
        module.bundle_options(700,dict(DEFAULT_PRICES,cable={'576':300.}))
    reversed_prices=deepcopy(DEFAULT_PRICES);reversed_prices['cable']={key:1000./float(value)for key,value in DEFAULT_PRICES['cable'].items()}
    key=lambda r:(r['cable_count'],r['total_capacity'],r['capacities'])
    assert min(module.bundle_options(672,DEFAULT_PRICES),key=key)['capacities']==min(module.bundle_options(672,reversed_prices),key=key)['capacities']


def test_capacity_checker_rejects_declared_parallel_upstream_shortage(engine):
    nodes={'N':dict(kind='NRO'),'P':dict(kind='PM')}
    edges=[dict(code='A',origin='N',end='P',capacity=288,minimum_required_fibres=288,parallel_group='UP',upstream_requirement=True),dict(code='B',origin='N',end='P',capacity=288,minimum_required_fibres=420,parallel_group='UP',upstream_requirement=True)]
    result=engine('full_service_plan').capacity_check(nodes,edges)
    assert result['status']=='FAIL'and any(r['reason']=='UPSTREAM_CAPACITY'for r in result['errors'])
    edges.append(dict(code='C',origin='N',end='P',capacity=144,minimum_required_fibres=0,parallel_group='UP',upstream_requirement=True))
    assert engine('full_service_plan').capacity_check(nodes,edges)['status']=='PASS'


def test_formal_upstream_keeps_old_rows_and_enters_real_strict_quote(engine):
    context=engine('design_metric_context');context.set_metric_crs('EPSG:32748')
    value,profile=baseline(engine);before=deepcopy(value)
    old_quote=engine('full_service_candidates').verify_and_quote(value)
    module=upstream();out,audit=module.build_upstream_package(value,route(),DEFAULT_PRICES,profile=profile,engine=engine,mode='COST')
    assert value==before
    assert audit['status']=='PASS'
    for layer,rows in value['layers'].items():
        if layer=='INFRASTRUCTURE':continue  # Explicit physical noding transaction.
        bycode={r['properties']['CODE']:r for r in out['layers'][layer]}
        for row in rows:
            actual=deepcopy(bycode[row['properties']['CODE']]);expected=deepcopy(row)
            if layer=='CABLE':actual['properties'].pop('CODE_INFRA');expected['properties'].pop('CODE_INFRA')
            assert actual==expected
    quote=engine('full_service_candidates').verify_and_quote(out)
    assert quote['status']=='PASS'and quote['cable_m']==old_quote['cable_m']+10
    assert quote['cost_components']['cable']==old_quote['cost_components']['cable']+220
    assert quote['cost_components']['civil']==old_quote['cost_components']['civil']+3400
    assert out['layers']['SITE']==value['layers']['SITE']
    assert out['planned_upstream_contract']['nro_hardware_availability_verified']is False
    assert 'nro_hardware'in audit['pending_required_items']


@pytest.mark.parametrize('defect',['capacity','membership','endpoint','path','old_source','duplicate_group'])
def test_upstream_contract_cannot_borrow_or_fabricate_capacity(engine,defect):
    engine('design_metric_context').set_metric_crs('EPSG:32748');value,profile=baseline(engine)
    module=upstream();out,_=module.build_upstream_package(value,route(),DEFAULT_PRICES,profile=profile,engine=engine)
    contract=out['planned_upstream_contract'];group=next(iter(contract['parallel_groups'].values()));code=group['cable_codes'][0]
    cable=next(r for r in out['layers']['CABLE']if r['properties']['CODE']==code)
    if defect=='capacity':cable['properties']['CAPACITE']=1
    if defect=='membership':group['cable_codes']=[]
    if defect=='endpoint':cable['properties']['ORIGINE']='PM'
    if defect=='path':out['association_expectations']['cable_paths'][code]=['DI']
    if defect=='old_source':out['layers']['SITE'][0]['properties']['TYPE']='PM'
    if defect=='duplicate_group':contract['parallel_groups']['DUP']=deepcopy(group)
    with pytest.raises(ValueError,match='UPSTREAM_'):
        module.validate_upstream_package(out)

@pytest.mark.parametrize('defect',[None,'source_znro','source_value_type','site','route','relationship','undeclared','undeclared_zpm_only','invalid_zone','contract'])
def test_explicit_zone_callback_preserves_source_facts_and_rebinds_only_formal_zone(engine,defect,monkeypatch):
    engine('design_metric_context').set_metric_crs('EPSG:32748')
    value,profile=baseline(engine)
    # The source snapshot and formal generated zone are separate facts.
    source_props=dict.fromkeys(value['schema']['ZNRO']);source_props.update(CODE='OBSERVED',REF_NRO='SOURCE-NRO-ALIAS')
    source=dict(geometry=mapping(box(499980,8999980,500030,9000020)),properties=source_props)
    value['design_scope']['source_znro']=[deepcopy(source)]
    value['layers']['ZNRO']=[deepcopy(source)]
    value['relationships']['model_codes'].append(dict(layer='ZNRO',code='OBSERVED',model_id='SOURCE_OBSERVED_ZNRO'))
    value.pop('field_convergence');value.pop('quality',None)
    value=engine('design_field_convergence').enrich_design_fields(value,profile)
    real_zone=engine('design_service_zones');real_validate=real_zone.validate_service_zones;calls=[]
    def controlled_zone_validator(package):
        if package.get('service_zone_design',{}).get('policy')=='CONTIGUOUS_CLOSED_REGION':
            calls.append('strict-new-zone')
            if defect=='invalid_zone':raise ValueError('NEW_ZONE_STRICT_REJECTED')
            # This mock isolates callback authorization, not the new zone
            # geometry algorithm (owned by its independent module/tests).
            return {'status':'PASS'}
        return real_validate(package)
    monkeypatch.setattr(real_zone,'validate_service_zones',controlled_zone_validator)
    monkeypatch.setattr(engine('full_service_candidates'),'validate_service_zones',controlled_zone_validator)
    def callback(package):
        out=deepcopy(package)
        schema=out['schema']['ZNRO'];props=dict.fromkeys(schema);props.update(CODE='PLANNED',REF_NRO='SOURCE-NRO-ALIAS')
        out['layers']['ZNRO']=[dict(properties=props,geometry=mapping(box(499989,8999999,500011,9000001)))]
        out['service_zone_design']['policy']='CONTIGUOUS_CLOSED_REGION'
        out['service_zone_update_transaction']={'allowed_changed_layers':['ZPM','ZNRO']}
        if defect=='source_znro':out['design_scope']['source_znro'][0]['geometry']=mapping(box(0,0,1,1))
        if defect=='source_value_type':
            geometry=json.loads(json.dumps(source['geometry']));xy=geometry['coordinates'][0][0];xy[0]=int(xy[0])
            out['design_scope']['source_znro'][0]['geometry']=geometry
        if defect=='site':out['layers']['SITE'][0]['properties']['REF_NRO']='TAMPERED'
        if defect=='route':out['layers']['CABLE'][0]['properties']['LONGUEUR']=11.
        if defect=='relationship':out['relationships']['premise_pbo'][0]['allocations']={'tampered':12}
        if defect=='undeclared':out['service_zone_update_transaction'].pop('allowed_changed_layers')
        if defect=='undeclared_zpm_only':
            out['layers']['ZNRO']=deepcopy(package['layers']['ZNRO'])
            out['service_zone_update_transaction'].pop('allowed_changed_layers')
        if defect=='contract':out['planned_upstream_contract']['requirements']['PM']=1
        if defect is None:
            out.pop('field_convergence');out.pop('quality',None)
            out=engine('design_field_convergence').enrich_design_fields(out,profile)
        return out,{'status':'PASS','policy':'CONTIGUOUS_CLOSED_REGION'}
    if defect:
        with pytest.raises(ValueError,match='UPSTREAM_|NEW_ZONE_STRICT_REJECTED'):
            upstream().build_upstream_package(value,route(),DEFAULT_PRICES,profile=profile,engine=engine,finalize_package=callback)
    else:
        out,audit=upstream().build_upstream_package(value,route(),DEFAULT_PRICES,profile=profile,engine=engine,finalize_package=callback)
        assert calls and out['design_scope']['source_znro']==[source]
        assert set(out['planned_upstream_contract']['protected_existing_rows']['ZNRO'])=={'PLANNED'}
        assert upstream().validate_upstream_package(out)['status']=='PASS'
        geometry=json.loads(json.dumps(source['geometry']));xy=geometry['coordinates'][0][0];xy[0]=int(xy[0])
        out['design_scope']['source_znro'][0]['geometry']=geometry
        with pytest.raises(ValueError,match='UPSTREAM_SOURCE_ZNRO_CHANGED'):upstream().validate_upstream_package(out)

def test_contiguous_closed_regions_cannot_skip_final_zone_rebuild(engine,monkeypatch):
    engine('design_metric_context').set_metric_crs('EPSG:32748');value,profile=baseline(engine)
    value['service_zone_design']['policy']='CONTIGUOUS_CLOSED_REGION'
    # Isolate dispatch from the independent new-zone geometry implementation.
    monkeypatch.setattr(engine('design_service_zones'),'validate_service_zones',lambda package:{'status':'PASS'})
    monkeypatch.setattr(engine('full_service_candidates'),'validate_service_zones',lambda package:{'status':'PASS'})
    with pytest.raises(ValueError,match='UPSTREAM_.*ZONES_REBUILD_REQUIRED'):
        upstream().build_upstream_package(value,route(),DEFAULT_PRICES,profile=profile,engine=engine)
