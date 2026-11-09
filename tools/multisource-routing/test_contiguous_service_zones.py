"""Broad closed regions follow formal service domains, not narrow route masks."""
from copy import deepcopy

import pytest
from shapely.geometry import Point,LineString,box,mapping,shape
from shapely.ops import unary_union

from test_owned_asset_service_zones import fixture
from test_design_metric_context import engine


def api(engine):return engine('contiguous_service_zones')


def test_each_pm_and_nro_has_one_closed_hole_free_region_and_source_facts_stay_separate(engine):
    package,rows,options=fixture(engine,aliases=True);before=deepcopy(package)
    source_zpm=[dict(properties=dict(CODE='SOURCE_REFERENCE_ONLY',ZERO=0,BOOL=False),geometry=mapping(box(500010,9000050,500030,9000090)))]
    output,audit=api(engine).build_contiguous_service_zones(package,rows,source_zpm=source_zpm,**options)
    assert audit['policy']=='CONTIGUOUS_CLOSED_REGION'and audit['status']=='PASS'
    assert package==before
    for layer in ('ZPM','ZNRO'):
        assert output['layers'][layer]
        assert all(shape(row['geometry']).geom_type=='Polygon'and not shape(row['geometry']).interiors for row in output['layers'][layer])
    assert len(output['layers']['ZPM'])==2 and len(output['layers']['ZNRO'])==1
    assert sum(row['properties']['NB_PRISES']for row in output['layers']['ZPM'])==13
    parent=shape(output['layers']['ZNRO'][0]['geometry'])
    assert all(parent.covers(shape(row['geometry']))for row in output['layers']['ZPM'])
    assert parent.covers(Point(500150,9000150))
    assert output['design_scope']['source_znro']==before['design_scope']['source_znro']
    assert audit['source_zone_reference']['ZPM']==source_zpm
    assert audit['source_zone_reference']['ZNRO']==before['design_scope']['source_znro']
    assert audit['route_permission_created']is False
    assert audit['new_regions_are_generated_not_source_observations']is True
    assert all(output['layers'][key]==before['layers'][key]for key in before['layers']if key not in ('ZPM','ZNRO'))
    assert api(engine).validate_contiguous_service_zones(output,rows,source_zpm=source_zpm,**options)['status']=='PASS'
    assert engine('design_service_zones').validate_service_zones(output)['status']=='PASS'


def test_nro_parent_contains_full_new_upstream_without_turning_it_into_pm_service_land(engine):
    package,rows,options=fixture(engine)
    line=LineString([(500150,9000150),(500150,9000020),(500020,9000020)])
    package['layers']['CABLE'].append(dict(properties=dict(CODE='UP',TYPE_CABLE='TRANSPORT',ORIGINE='SOURCE_NRO',EXTREMITE='PM1',REF_PM='PM1',CODE_INFRA='UP_INF'),geometry=mapping(line)))
    package['layers']['INFRASTRUCTURE'].append(dict(properties=dict(CODE='UP_INF',TYPE='SOUTERRAIN',ORIGINE='UP_A',EXTREMITE='UP_B'),geometry=mapping(line)))
    for code,point in [('UP_A',Point(line.coords[0])),('UP_B',Point(line.coords[-1]))]:
        package['layers']['PTECH'].append(dict(properties=dict(CODE=code),geometry=mapping(point)))
    package['association_expectations']['cable_paths']['UP']=['UP_INF']
    package['relationships']['cable_infrastructure'].append(dict(cable_code='UP',infrastructure_code='UP_INF',order=0))
    package['planned_upstream_contract']=dict(parallel_groups={'PM1':dict(nro_code='SOURCE_NRO',pm_code='PM1',cable_codes=['UP'],infrastructure_codes=['UP_INF'])})
    output,audit=api(engine).build_contiguous_service_zones(package,rows,**options)
    assert shape(output['layers']['ZNRO'][0]['geometry']).covers(line)
    zones=unary_union([shape(row['geometry'])for row in output['layers']['ZPM']])
    assert not zones.covers(Point(500150,9000100))
    assert audit['generated_parent_domains'][0]['upstream_geometry_count']>0


def test_multiple_nro_domains_require_explicit_ownership_and_are_not_merged(engine):
    package,rows,options=fixture(engine)
    package['layers']['SITE'].append(dict(properties=dict(CODE='NRO2',TYPE='NRO'),geometry=mapping(Point(499950,9000150))))
    with pytest.raises(ValueError,match='NRO_DOMAIN_ASSIGNMENT_REQUIRED'):
        api(engine).build_contiguous_service_zones(package,rows,**options)
    package['planned_upstream_contract']=dict(parallel_groups={
        'PM1':dict(nro_code='SOURCE_NRO',pm_code='PM1',cable_codes=[],infrastructure_codes=[]),
        'PM2':dict(nro_code='NRO2',pm_code='PM2',cable_codes=[],infrastructure_codes=[])})
    output,audit=api(engine).build_contiguous_service_zones(package,rows,**options)
    assert len(output['layers']['ZNRO'])==2
    assert audit['pm_nro_domain_assignment']=={'PM1':'SOURCE_NRO','PM2':'NRO2'}


def test_missing_nro_site_uses_explicit_source_domain_without_inventing_a_station(engine):
    package,rows,options=fixture(engine)
    package['layers']['SITE']=[row for row in package['layers']['SITE']if row['properties']['TYPE']=='PM']
    package['design_scope']['source_znro'][0]['properties']['REF_NRO']='DECLARED_NRO_DOMAIN'
    package['layers']['ZNRO']=deepcopy(package['design_scope']['source_znro'])
    output,audit=api(engine).build_contiguous_service_zones(package,rows,**options)
    assert output['layers']['SITE']==package['layers']['SITE']
    assert len(output['layers']['ZNRO'])==1
    assert audit['generated_parent_domains'][0]['nro_site_available']is False


@pytest.mark.parametrize('defect,expected',[('hole','SINGLE_CLOSED_POLYGON'),('drop','ASSET_COVERAGE'),
    ('foreign','FOREIGN_BUILDING'),('parent','PARENT_COVERAGE'),('demand','DEMAND_CONSERVATION'),
    ('source','SOURCE_ZNRO_CHANGED'),('external','FROZEN_INPUT_CHANGED')])
def test_external_validation_recomputes_ownership_complete_assets_and_generated_parents(engine,defect,expected):
    package,rows,options=fixture(engine);output,_=api(engine).build_contiguous_service_zones(package,rows,**options)
    first=output['layers']['ZPM'][0];g=shape(first['geometry'])
    if defect=='hole':first['geometry']=mapping(g.difference(box(500012,9000080,500013,9000081)))
    if defect=='drop':first['geometry']=mapping(box(500019,9000019,500021,9000021))
    if defect=='foreign':first['geometry']=mapping(g.convex_hull.union(box(500071,9000051,500072,9000052)).convex_hull)
    if defect=='parent':output['layers']['ZNRO'][0]['geometry']=mapping(box(500000,9000000,500001,9000001))
    if defect=='demand':first['properties']['NB_PRISES']+=1
    if defect=='source':output['design_scope']['source_znro'][0]['properties']['REF_NRO']='MUTATED'
    if defect=='external':rows[0]['geometry']=mapping(box(500010,9000050,500030,9000090))
    with pytest.raises(ValueError,match=expected):api(engine).validate_contiguous_service_zones(output,rows,**options)


def test_frozen_source_zone_values_do_not_treat_false_as_integer_zero(engine):
    package,rows,options=fixture(engine)
    package['design_scope']['source_znro'][0]['properties']['NB_PRISES']=0
    package['layers']['ZNRO']=deepcopy(package['design_scope']['source_znro'])
    output,_=api(engine).build_contiguous_service_zones(package,rows,**options)
    output['design_scope']['source_znro'][0]['properties']['NB_PRISES']=False
    with pytest.raises(ValueError,match='SOURCE_ZNRO_CHANGED'):
        api(engine).validate_contiguous_service_zones(output)


def test_repeated_validation_rechecks_delivered_geometry_and_physical_changes(engine):
    package,rows,options=fixture(engine)
    output,_=api(engine).build_contiguous_service_zones(package,rows,**options)
    assert api(engine).validate_contiguous_service_zones(output)['status']=='PASS'
    changed=deepcopy(output);changed['layers']['SITE'][0]['geometry']=mapping(Point(500019,9000020))
    with pytest.raises(ValueError,match='GENERATED_ENVELOPE_CHANGED|ASSET_COVERAGE|DOMAIN_REFERENCE'):
        api(engine).validate_contiguous_service_zones(changed)
    output['layers']['ZPM'][0]['properties']['NB_PRISES']+=1
    with pytest.raises(ValueError,match='DEMAND_CONSERVATION'):
        api(engine).validate_contiguous_service_zones(output)


def test_new_region_cannot_be_relabelled_as_an_existing_observed_asset(engine):
    package,rows,options=fixture(engine)
    output,_=api(engine).build_contiguous_service_zones(package,rows,**options)
    assert all(row['properties']['STATUT']=='EN PROJET'for layer in ('ZPM','ZNRO')for row in output['layers'][layer])
    output['layers']['ZNRO'][0]['properties']['STATUT']='EXISTANT'
    with pytest.raises(ValueError,match='GENERATED_STATUS_REQUIRED'):
        api(engine).validate_contiguous_service_zones(output)


def test_quote_audit_refresh_reuses_only_expected_construction_and_rechecks_actual_zone(engine,monkeypatch):
    module=api(engine);module._EXPECTED.clear();calls=[];original=module._derive_uncached
    def counted(*args,**kwargs):
        calls.append(1)
        return original(*args,**kwargs)
    monkeypatch.setattr(module,'_derive_uncached',counted)
    package,rows,options=fixture(engine)
    package['full_service_contract']={'entry_references':{},'verified_quote':{'total_cost':1}}
    output,_=module.build_contiguous_service_zones(package,rows,**options)
    before=deepcopy(output)
    output['full_service_contract']['verified_quote']={'total_cost':2,'audit_only':'REFRESHED'}
    assert module.validate_contiguous_service_zones(output)['status']=='PASS'
    assert len(calls)==1,'Quotation diagnostics do not change the expected service perimeter'
    assert output['layers']==before['layers']
    output['layers']['ZPM'][0]['properties']['NB_PRISES']+=1
    with pytest.raises(ValueError,match='DEMAND_CONSERVATION'):module.validate_contiguous_service_zones(output)
    assert len(calls)==1,'A cache hit must still validate the delivered zone'


def test_non_quote_contract_change_invalidates_expected_construction_cache(engine,monkeypatch):
    module=api(engine);module._EXPECTED.clear();calls=[];original=module._derive_uncached
    def counted(*args,**kwargs):
        calls.append(1)
        return original(*args,**kwargs)
    monkeypatch.setattr(module,'_derive_uncached',counted)
    package,rows,options=fixture(engine);package['full_service_contract']={'entry_references':{}}
    output,_=module.build_contiguous_service_zones(package,rows,**options)
    output['full_service_contract']['entry_references']['SOURCE1']='EXPLICIT_CHANGE'
    assert module.validate_contiguous_service_zones(output)['status']=='PASS'
    assert len(calls)==2,'Only the derived quotation diagnostic may be excluded from the construction key'
