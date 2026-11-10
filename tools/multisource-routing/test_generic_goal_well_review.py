"""Transactional 5m/8m chamber review against real engine dependencies."""
from copy import deepcopy
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from shapely.geometry import Point,mapping

from generic_project_import import DEFAULT_PRICES
from generic_engine_config import configure_catalogue
from test_design_metric_context import engine


def service_case(engine,explicit=False):
    engine('design_metric_context').set_metric_crs('EPSG:32748')
    filename=Path(__file__).resolve().parents[2]/'.worktrees/g0-contracts-20261014/project/tests/design/test_export_plan_facade.py'
    spec=importlib.util.spec_from_file_location('_real_well_fixture',filename)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    package,physical,_,profile,_=module.facade_case.__wrapped__()
    package=deepcopy(package);package['crs']='EPSG:32748'
    physical=deepcopy(physical);physical.update(metric_crs='EPSG:32748',
        cost=dict(civil_base=5100.,technical_points=18150.,chamber_amortization=0.),
        policy=dict(max_span_m=100.),counts={'CHAMBRE':3,'IMMEUBLE':1},civil_m=15.)
    pbo=package['layers']['BOITE'][0]['properties']['CODE'];imb=package['layers']['IMB'][0]['properties']['CODE']
    package['full_service_contract']=dict(entry_references={imb:pbo},source_service_locations_preserved=False,
        pm_selection=[dict(price=100.)])
    package['physical_design']=physical
    if explicit:
        catalogue=deepcopy(DEFAULT_PRICES);catalogue['currency']='EUR'
        catalogue['infrastructure']['SOUTERRAIN']=2.
        catalogue['ptech'].update(CHAMBRE=10.,IMMEUBLE=2.)
        catalogue['cable']['12']=3.
        package['cost_policy']=configure_catalogue(catalogue)['cost_policy']
        profile['price_catalog']=catalogue
    return package,profile


def test_legacy_no_callback_still_replays_real_merge(engine):
    review=engine('goal_well_review');package,profile=service_case(engine)
    before=deepcopy(package)
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
                                         seconds=10,maxpairs=6)
    assert package==before
    assert audit['accepted_count']==1
    assert len(result['layers']['PTECH'])==3
    assert result['layers']['SITE']==before['layers']['SITE']
    assert result['layers']['IMB']==before['layers']['IMB']


def test_callback_rejects_candidate_before_accepting_and_retains_parent(engine):
    review=engine('goal_well_review');package,profile=service_case(engine)
    before=deepcopy(package);calls=[]
    def gate(proposed):
        calls.append(len(proposed['layers']['PTECH']))
        raise ValueError('TEST_PRIVATE_ENTRY_CONSTRAINT')
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6,candidate_validator=gate)
    assert calls and all(value==3 for value in calls)
    assert audit['accepted_count']==0
    assert result['layers']==before['layers']
    assert any(row['status']=='REJECTED'and row['reason']=='TEST_PRIVATE_ENTRY_CONSTRAINT'for row in audit['pairs'])


@pytest.mark.parametrize('rejection', [False,{'status':'FAIL','reason':'NONPUBLIC_ROUTE'},'BLOCKED',{}])
def test_explicit_callback_rejection_is_not_treated_as_approval(engine,rejection):
    review=engine('goal_well_review');package,profile=service_case(engine)
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6,candidate_validator=lambda proposed:rejection)
    assert audit['accepted_count']==0
    assert result['layers']==package['layers']
    assert any('GOAL_WELL_CANDIDATE_VALIDATOR_REJECTED'in row.get('reason','')for row in audit['pairs'])


def test_fixed_imb_is_checked_after_callback_and_never_accepted_changed(engine):
    review=engine('goal_well_review');package,profile=service_case(engine)
    def gate(proposed):
        proposed['layers']['IMB'][0]['geometry']=mapping(Point(500010,3700006))
        return {'status':'PASS'}
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6,candidate_validator=gate)
    assert audit['accepted_count']==0
    assert result['layers']==package['layers']
    assert any('GOAL_WELL_FIXED_IMB_CHANGED'in row.get('reason','')for row in audit['pairs'])


def test_explicit_eur_catalogue_uses_complete_components_without_reserve(engine):
    review=engine('goal_well_review');package,profile=service_case(engine,explicit=True)
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6,candidate_validator=lambda proposed:{'status':'PASS'})
    accepted=next(row for row in audit['pairs']if row['status']=='ACCEPTED')
    assert accepted['objective_before'][0]==pytest.approx(497.)
    assert accepted['objective_after'][0]==pytest.approx(487.)
    assert accepted['optimizer_quote']['cost_components']['civil']==pytest.approx(30.)
    assert accepted['optimizer_quote']['cost_components']['ptech']==pytest.approx(22.)
    assert accepted['optimizer_quote']['cost_components']['cable']==pytest.approx(45.)
    assert audit['currency']=='EUR'
    assert audit['cost_objective_basis']=='SUM_COMPLETE_COST_COMPONENTS_NO_CONTINGENCY'
    assert result['layers']['IMB']==package['layers']['IMB']


def test_pair_inventory_is_metric_eight_metres_five_first_chambers_only(engine):
    review=engine('goal_well_review')
    physical=dict(points={key:dict(type=kind,geometry=mapping(Point(500000+x,9000000)))
        for key,x,kind in [('A',0,'CHAMBRE'),('B',5,'CHAMBRE'),('C',8,'CHAMBRE'),
                           ('D',8.01,'CHAMBRE'),('Indoor',1,'IMMEUBLE')]})
    package=dict(relationships=dict(model_codes=[dict(layer='PTECH',model_id=key,code=key)
        for key in physical['points']]))
    pairs=review._pairs(package,physical)
    assert any(row['model_ids']==['A','C']and row['distance_m']==8. for row in pairs)
    assert not any(row['model_ids']==['A','D']for row in pairs)
    assert all('Indoor'not in row['model_ids']for row in pairs)
    assert [row['priority']for row in pairs]==sorted([row['priority']for row in pairs],reverse=True)


def test_pair_budget_is_pending_review_and_not_completed_pass(engine):
    review=engine('goal_well_review');package,profile=service_case(engine)
    result,audit=review.review_goal_wells(package,'LENGTH',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=0)
    assert audit['safety_status']=='PASS'
    assert audit['review_complete'] is False
    assert audit['pending_pair_count']==audit['initial_pair_count']>0
    assert audit['status']!='PASS'
    assert result['layers']==package['layers']


def test_zero_near_pairs_is_complete_without_automatic_merge(engine):
    review=engine('goal_well_review');package,profile=service_case(engine)
    for record in package['layers']['PTECH']:
        record['properties']['TYPE']='IMMEUBLE'
    # Rebuild actual field convergence and physical metadata after changing
    # this fixture's declared support class; no topology or geometry changes.
    package.pop('field_convergence',None);package.pop('quality',None)
    package=engine('design_field_convergence').enrich_design_fields(package,profile)
    package['physical_design']['counts']={'IMMEUBLE':4}
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6)
    assert audit['initial_pair_count']==0
    assert audit['pending_pair_count']==0
    assert audit['review_complete'] is True
    assert audit['status']=='PASS'
    assert result['layers']==package['layers']


def test_provided_source_transport_cannot_be_changed_by_candidate_transaction(engine):
    review=engine('goal_well_review');package,profile=service_case(engine)
    def gate(proposed):
        cable=next(row for row in proposed['layers']['CABLE']if row['properties']['TYPE_CABLE']=='TRANSPORT')
        coordinates=list(cable['geometry']['coordinates'])
        coordinates.insert(1,(500000.02,3700002.5))
        cable['geometry']['coordinates']=coordinates
        return {'status':'PASS'}
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6,candidate_validator=gate)
    assert audit['accepted_count']==0
    assert result['layers']==package['layers']
    assert any('GOAL_WELL_FIXED_SOURCE_ROUTE_CHANGED'in row.get('reason','')for row in audit['pairs'])


def test_provided_source_indoor_carriers_are_not_retired_for_near_chambers(engine):
    review=engine('goal_well_review');package,profile=service_case(engine)
    cable=next(row for row in package['layers']['CABLE']if row['properties']['TYPE_CABLE']=='DISTRIBUTION')
    cable['properties']['MODE_POSE']='COLONNE MONTANTE'
    cable['properties']['TYPE_CABLE']=None
    carriers=package['association_expectations']['cable_paths'][cable['properties']['CODE']]
    for row in package['layers']['INFRASTRUCTURE']:
        if row['properties']['CODE']in carriers:
            row['properties']['TYPE']='COLONNE MONTANTE';row['properties']['TYPE_LOG']=None
    package.pop('field_convergence',None);package.pop('quality',None)
    package=engine('design_field_convergence').enrich_design_fields(package,profile)
    before=deepcopy(package)
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6,candidate_validator=lambda proposed:True)
    assert result['layers']==before['layers']
    assert audit['accepted_count']==0
    assert any('GOAL_WELL_FIXED_SOURCE_ROUTE'in row.get('reason','')for row in audit['pairs'])


def test_explicit_catalogue_does_not_modify_shared_legacy_optimizer_globals(engine):
    review=engine('goal_well_review');shared=engine('shared_well_optimization')
    package,profile=service_case(engine,explicit=True)
    before=deepcopy((shared.PRICES,shared.POINT_PRICES))
    review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6,candidate_validator=lambda proposed:True)
    assert (shared.PRICES,shared.POINT_PRICES)==before


def test_incompatible_proposal_identity_retains_parent_before_transaction_commit(engine,monkeypatch):
    review=engine('goal_well_review');package,profile=service_case(engine)
    native_physical=review._physical
    def physical(proposed,quote):
        if len(proposed['layers']['PTECH'])<len(package['layers']['PTECH']):
            raise ValueError('TEST_POST_REPLAY_IDENTITY_INCOMPATIBLE')
        return native_physical(proposed,quote)
    monkeypatch.setattr(review,'_physical',physical)
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6,candidate_validator=lambda proposed:True)
    assert audit['accepted_count']==0
    assert result['layers']==package['layers']
    assert result['relationships']==package['relationships']
    assert any(row['status']=='REJECTED'and row.get('reason')=='TEST_POST_REPLAY_IDENTITY_INCOMPATIBLE'for row in audit['pairs'])


def test_real_enumeration_budget_is_pending_instead_of_completed_review(engine,monkeypatch):
    review=engine('goal_well_review');package,profile=service_case(engine)
    native=review.optimize_shared_wells
    def limited(*args,**kwargs):
        kwargs['max_enumerations']=1
        return native(*args,**kwargs)
    monkeypatch.setattr(review,'optimize_shared_wells',limited)
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6)
    assert audit['review_complete'] is False
    assert audit['pending_pair_count']>0
    assert 'ENUMERATION_BUDGET'in audit['pending_reason_counts']
    assert result['layers']==package['layers']


def test_expired_pair_review_marks_time_pending_without_touching_baseline(engine,monkeypatch):
    review=engine('goal_well_review');package,profile=service_case(engine)
    tick=iter([0.])
    monkeypatch.setattr(review,'time',SimpleNamespace(monotonic=lambda:next(tick,2.)))
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=1,maxpairs=6)
    assert audit['review_complete'] is False
    assert audit['pending_pair_count']==audit['initial_pair_count']
    assert set(audit['pending_reason_counts'])=={'TIME_BUDGET'}
    assert result['layers']==package['layers']


@pytest.mark.parametrize('with_callback',[False,True])
def test_pairs_retired_by_real_accepted_merge_are_resolved_not_pending(engine,with_callback):
    review=engine('goal_well_review');package,profile=service_case(engine)
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6,candidate_validator=(lambda proposed:True)if with_callback else None)
    assert audit['accepted_count']==1
    assert any(row.get('resolved')is True for row in audit['pairs'])
    if with_callback:assert any(row['status']=='NOT_APPLICABLE_RETIRED'for row in audit['pairs'])
    else:assert all(row['status']in{'ACCEPTED','REJECTED','BOUNDED'}for row in audit['pairs'])
    assert audit['pending_pair_count']==0
    assert audit['review_complete'] is True


@pytest.mark.parametrize('metric',['EPSG:4326','EPSG:2263'])
def test_review_rejects_non_metre_physical_projection(engine,metric):
    review=engine('goal_well_review');package,profile=service_case(engine)
    package['physical_design']['metric_crs']=metric
    with pytest.raises(ValueError,match='METRIC_CRS'):
        review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
                                seconds=10,maxpairs=0)


def test_review_uses_declared_metric_and_restores_callers_metric_context(engine):
    review=engine('goal_well_review');package,profile=service_case(engine)
    context=engine('design_metric_context')
    context.set_metric_crs('EPSG:32629')
    result,audit=review.review_goal_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        seconds=10,maxpairs=6)
    assert result['physical_design']['metric_crs']=='EPSG:32748'
    assert audit['metric_crs']=='EPSG:32748'
    assert context.metric_crs()=='EPSG:32629'
