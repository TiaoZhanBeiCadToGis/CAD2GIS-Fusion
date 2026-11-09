"""Post-configured indoor routes remain immutable, priced, and fully audited."""
from copy import deepcopy
import pytest
from shapely.geometry import Point,LineString,mapping
from test_design_metric_context import engine
from test_generic_goal_well_review import service_case


def configured(engine,explicit=True):
    value,profile=service_case(engine,explicit)
    value=deepcopy(value);profile=deepcopy(profile)
    value['layers']['IMB'][0]['geometry']=mapping(Point(500009,3700005))
    pbo=value['layers']['BOITE'][0]['properties']['CODE'];imb=value['layers']['IMB'][0]['properties']['CODE'];pt=value['layers']['BOITE'][0]['properties']['CODE_PTC']
    for rel in value['relationships']['premise_pbo']:rel['source_pbo_code']=pbo
    value['association_expectations']['premise_pbo']=deepcopy(value['relationships']['premise_pbo'])
    value.pop('field_convergence',None);value.pop('quality',None)
    value=engine('design_field_convergence').enrich_design_fields(value,profile)
    source={'crs':value['crs'],'layers':{role:[]for role in value['layers']}}
    for role in('SITE','BOITE','IMB'):source['layers'][role]=deepcopy(value['layers'][role])
    geom=mapping(LineString([value['layers']['BOITE'][0]['geometry']['coordinates'],value['layers']['IMB'][0]['geometry']['coordinates']]))
    source['layers']['CABLE']=[dict(properties=dict(CODE='SOURCE-END',ORIGINE=pbo,EXTREMITE=imb,CODE_INFRA='SOURCE-INF',MODE_POSE='IMMEUBLE'),geometry=geom)]
    source['layers']['INFRASTRUCTURE']=[dict(properties=dict(CODE='SOURCE-INF',ORIGINE=pt,EXTREMITE=imb,TYPE='IMMEUBLE'),geometry=deepcopy(geom))]
    output,audit=engine('fixed_indoor_survey').configure_fixed_indoor(value,source,profile,
        resource_policy=dict(fibres_per_unit=1,reserve_fraction=0,max_parallel_cables=1,use_downstream_ports=True),mode='COST')
    return output,profile


def frozen(package):
    members={code for link in package['fixed_indoor_contract']['links']for code in link['member_codes']}
    carriers={link['carrier_code']for link in package['fixed_indoor_contract']['links']}
    return dict(cables=[deepcopy(r)for r in package['layers']['CABLE']if r['properties']['CODE']in members],
        infrastructure=[deepcopy(r)for r in package['layers']['INFRASTRUCTURE']if r['properties']['CODE']in carriers],
        paths={code:deepcopy(package['association_expectations']['cable_paths'][code])for code in members},
        relations=[deepcopy(r)for r in package['relationships']['cable_infrastructure']if r['cable_code']in members],
        evidence=[deepcopy(e)for e in package['field_evidence']if e['layer']=='CABLE'and e['code']in members or e['layer']=='INFRASTRUCTURE'and e['code']in carriers])


def test_real_imb_terminal_noop_keeps_all_business_rows_refs_and_price(engine):
    value,profile=configured(engine);before=deepcopy(value);review=engine('goal_well_review')
    quoted=engine('full_service_candidates').verify_and_quote(value)
    physical=review._physical(value,quoted)
    assert len(physical['points'])==len(value['layers']['PTECH'])
    assert len(physical['fixed_indoor_sidecar']['cables'])==1
    assert len(review._pairs(value,physical))>0
    output,audit=review.review_goal_wells(value,'COST',dict(roofs=[],pavement=None),profile,seconds=10,maxpairs=0)
    assert value==before and output['layers']==before['layers']
    assert frozen(output)==frozen(before)
    assert audit['selected_quote']['cost_components']==quoted['cost_components']
    assert audit['pending_pair_count']==audit['initial_pair_count']>0
    assert audit['fixed_indoor_sidecar']['all_real_ptech_in_review_scope']is True
    assert 'all_real_ptech_reviewed'not in audit['fixed_indoor_sidecar']


def test_public_well_merge_preserves_and_prices_complete_immutable_indoor_sidecar(engine):
    value,profile=configured(engine);before=deepcopy(value);review=engine('goal_well_review')
    original=engine('full_service_candidates').verify_and_quote(value)
    output,audit=review.review_goal_wells(value,'COST',dict(roofs=[],pavement=None),profile,seconds=15,maxpairs=6)
    assert value==before and audit['accepted_count']==1
    assert frozen(output)==frozen(before)
    actual=engine('full_service_candidates').verify_and_quote(output)
    accepted=next(row for row in audit['pairs']if row['status']=='ACCEPTED')
    assert accepted['optimizer_quote']['cost_components']==pytest.approx(actual['cost_components'])
    assert actual['cost_components']['civil']==original['cost_components']['civil']
    assert actual['cost_components']['cable']==original['cost_components']['cable']
    assert actual['cost_components']['ptech']==original['cost_components']['ptech']-10.
    assert actual['cable_m']==original['cable_m']


def test_sidecar_does_not_hide_new_intersection_with_fixed_indoor_geometry(engine):
    shared=engine('shared_well_optimization')
    parent=dict(points={'a':dict(geometry=mapping(Point(0,0))),'b':dict(geometry=mapping(Point(2,0))),'c':dict(geometry=mapping(Point(1,1)))},
        links=[dict(link_id='public',from_id='a',to_id='b',geometry=mapping(LineString([(0,0),(2,0)])))],
        fixed_indoor_sidecar=dict(links=[dict(link_id='fixed',from_id='c',to_id=('IMB','real-model'),geometry=mapping(LineString([(1,1),(1,2)])))]))
    candidate=deepcopy(parent);candidate['links'][0]['geometry']=mapping(LineString([(0,0),(1,1.5),(2,0)]))
    assert shared._new_contacts(candidate,parent)is False


def test_unknown_imb_endpoint_is_not_silently_turned_into_an_indoor_sidecar(engine):
    value,profile=configured(engine);quote=engine('full_service_candidates').verify_and_quote(value)
    value['fixed_indoor_contract']['links'][0]['member_codes']=['MISSING']
    with pytest.raises(ValueError,match='INDOOR_'):
        engine('goal_well_review')._physical(value,quote)


def test_frozen_support_move_is_rejected_before_export(engine):
    value,profile=configured(engine);review=engine('goal_well_review')
    physical=review._physical(value,engine('full_service_candidates').verify_and_quote(value))
    optimizer,exporter=review._workers(value,profile)
    candidate,_=optimizer(physical,value,roofs=[],pavement=None,review_groups=[],max_enumerations=1,straighten=False,
        fixed_costs={key:engine('full_service_candidates').verify_and_quote(value)['cost_components'][key]for key in('boxes','pm')})
    key=physical['fixed_indoor_sidecar']['protected_point_ids'][0]
    candidate['points'][key]['geometry']=mapping(Point(500010.1,3700005))
    with pytest.raises(ValueError,match='FIXED_INDOOR_SUPPORT_CHANGED'):exporter(value,physical,candidate,profile)


@pytest.mark.parametrize('defect',['path','member','carrier'])
def test_missing_sidecar_path_member_or_carrier_cannot_hide_costs(engine,defect):
    value,profile=configured(engine);review=engine('goal_well_review')
    physical=review._physical(value,engine('full_service_candidates').verify_and_quote(value))
    sidecar=physical['fixed_indoor_sidecar']
    if defect=='path':sidecar['paths'][next(iter(sidecar['paths']))]=[]
    if defect=='member':sidecar['cables'].pop(next(iter(sidecar['cables'])))
    if defect=='carrier':sidecar['infrastructure'].pop(next(iter(sidecar['infrastructure'])))
    with pytest.raises(ValueError,match='SIDECAR_CHANGED'):engine('shared_well_optimization')._routes(value,physical)
