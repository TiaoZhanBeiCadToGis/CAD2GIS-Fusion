from copy import deepcopy
import pytest
from shapely.geometry import box,Point,LineString,mapping
from test_design_metric_context import engine


def row(code,geometry,**properties):return dict(properties=dict(CODE=code,**properties),geometry=mapping(geometry))


def scenario():
    entry=LineString([(8,5),(11,5)])
    package=dict(crs='EPSG:32748',layers=dict(
        SITE=[row('PM',Point(1,5),TYPE='PM')],IMB=[row('B',Point(12,5),NB_LOC_TOT=2)],
        BOITE=[row('P',Point(11,5),TYPE='PBO',REF_PM='PM')],PTECH=[],
        CABLE=[row('C',LineString([(1,5),(8,5),(11,5)]),MODE_POSE='SOUTERRAIN',TYPE_CABLE='DISTRIBUTION',ORIGINE='PM',EXTREMITE='P')],
        INFRASTRUCTURE=[row('I',LineString([(1,5),(8,5),(11,5)]),TYPE='SOUTERRAIN')],ZPM=[],ZNRO=[]),
        relationships=dict(premise_pbo=[dict(premise_code='B',pbo_code='P')]),
        full_service_contract=dict(entry_references={'B':'P'}))
    record=dict(crs='EPSG:32748',layers=dict(buildings=[row('B',box(10,3,14,7))]),routing_policy=dict(allow_shared_boundary_entry=False))
    return package,record,box(0,0,20,10).difference(box(10,3,14,7)),entry


def validator(package,record,ground,entry,**kwargs):
    from generic_candidate_constraints import build_candidate_validator
    return build_candidate_validator(package,record,public_allowed=ground,road_validator=lambda g:True,
        private_lines=[entry],**kwargs)


def test_exact_source_private_entry_is_permitted_without_opening_other_building_interior():
    package,record,ground,entry=scenario()
    assert validator(package,record,ground,entry)(deepcopy(package))['status']=='PASS'


def test_new_well_chord_outside_ground_is_rejected_before_acceptance():
    package,record,ground,entry=scenario();candidate=deepcopy(package)
    candidate['layers']['INFRASTRUCTURE'][0]['geometry']=mapping(LineString([(1,5),(12,8),(11,5)]))
    with pytest.raises(ValueError,match='OUTSIDE_ADMITTED'):validator(package,record,ground,entry)(candidate)


def test_long_facade_run_allows_nanometre_roundtrip_but_rejects_submillimetre_shortcut():
    package,record,ground,entry=scenario();building=box(0,3,14,7)
    record['layers']['buildings'][0]['geometry']=mapping(building)
    ground=box(-2,0,20,10).difference(building)
    def boundary_run(depth):
        result=deepcopy(package);line=LineString([(-1,3+depth),(13,3+depth)])
        result['layers']['CABLE'][0]['geometry']=mapping(line)
        result['layers']['CABLE'][0]['properties']['EXTREMITE']='OTHER_BOX'
        result['layers']['INFRASTRUCTURE'][0]['geometry']=mapping(line)
        return result
    baseline=boundary_run(.000000001)
    assert validator(baseline,record,ground,entry)(deepcopy(baseline))['status']=='PASS'
    with pytest.raises(ValueError,match='OUTSIDE_ADMITTED|PUBLIC_BUILDING_TRANSIT'):
        validator(baseline,record,ground,entry)(boundary_run(.00045))


def test_private_entry_cannot_be_reused_as_public_building_transit():
    package,record,ground,entry=scenario();candidate=deepcopy(package)
    candidate['layers']['CABLE'][0]['properties']['EXTREMITE']='OTHER_BOX'
    with pytest.raises(ValueError,match='PUBLIC_BUILDING_TRANSIT'):validator(package,record,ground,entry)(candidate)


def test_source_indoor_geometry_cannot_be_changed_by_well_optimization():
    package,record,ground,entry=scenario()
    package['layers']['INFRASTRUCTURE'].append(row('INDOOR',LineString([(11,5),(12,5)]),TYPE='IMMEUBLE'))
    candidate=deepcopy(package);candidate['layers']['INFRASTRUCTURE'][-1]['geometry']=mapping(LineString([(11,5),(13,5),(12,5)]))
    with pytest.raises(ValueError,match='PROTECTED_ROUTE'):validator(package,record,ground,entry)(candidate)


def test_manual_block_still_rejects_well_proposal_in_southern_utm():
    package,record,ground,entry=scenario()
    record['manual_revision']=dict(passage_blocks=[row('BLOCK',LineString([(5,4),(5,6)]),action='BLOCK')])
    with pytest.raises(ValueError,match='MANUAL_BLOCK'):validator(package,record,ground,entry)(deepcopy(package))


def test_fixed_pm_can_leave_its_host_only_on_the_frozen_legal_lead():
    package,record,ground,entry=scenario();host=box(0,4,2,6);lead=LineString([(1,5),(3,5)])
    record['layers']['buildings'].append(row('PM_HOST',host));ground=ground.difference(host).union(lead)
    check=validator(package,record,ground,entry,frozen_pm_leads={'PM':[lead]})
    assert check(deepcopy(package))['status']=='PASS'
    changed=deepcopy(package);changed['layers']['CABLE'][0]['geometry']=mapping(LineString([(1,5),(1,5.5),(3,5),(11,5)]))
    with pytest.raises(ValueError,match='PUBLIC_BUILDING_TRANSIT'):check(changed)


def test_well_proposal_keeps_explicit_group_entry_quota():
    package,record,ground,entry=scenario();candidate=deepcopy(package)
    for index,y in enumerate([2,8]):candidate['layers']['INFRASTRUCTURE'].append(row('I'+str(index),LineString([(1,y),(8,y)]),TYPE='SOUTERRAIN'))
    groups=[dict(id='G',region=mapping(box(3,0,9,10)),maximum_entries=2,unrestricted_openings=[],region_basis='DECLARED')]
    with pytest.raises(ValueError,match='GROUP_ENTRY_LIMIT'):validator(package,record,ground,entry,group_contracts=groups)(candidate)


def test_actual_well_stage_receives_hard_constraint_callback(engine,monkeypatch):
    module=engine('goal_well_review');observed={};package,record,ground,entry=scenario()
    def review(package,mode,raw,profile,**kwargs):
        observed.update(kwargs);assert kwargs['candidate_validator'](package)['status']=='PASS'
        return deepcopy(package),dict(status='PASS',review_complete=True,pending_pair_count=0)
    monkeypatch.setattr(module,'review_goal_wells',review)
    from generic_candidate_constraints import review_candidate_wells
    result,audit=review_candidate_wells(package,'COST',{}, {},record=record,public_allowed=ground,
        road_validator=lambda g:True,private_lines=[entry],seconds=17,maxpairs=4)
    assert observed['seconds']==17 and observed['maxpairs']==4
    assert audit['accepted_geometry_constraints']['status']=='PASS'
    assert result['layers']==package['layers']
    assert result['goal_well_review']['integration_stage']=='BEFORE_FIXED_INDOOR_CONFIGURATION_AND_FINAL_SELECTION'


def test_real_well_merge_passes_the_complete_generic_geometry_gate(engine):
    from test_generic_goal_well_review import service_case
    from generic_candidate_constraints import review_candidate_wells
    from shapely.geometry import shape
    from shapely.ops import unary_union
    package,profile=service_case(engine,explicit=True)
    ground=unary_union([shape(row['geometry'])for rows in package['layers'].values()for row in rows if row.get('geometry')]).envelope.buffer(10)
    record=dict(crs='EPSG:32748',layers=dict(buildings=[]),routing_policy=dict(allow_shared_boundary_entry=False))
    result,audit=review_candidate_wells(package,'COST',dict(roofs=[],pavement=None),profile,
        record=record,public_allowed=ground,road_validator=lambda line:True,seconds=10,maxpairs=6)
    assert audit['initial_pair_count']>0
    assert audit['accepted_count']==1
    assert audit['accepted_geometry_constraints']['status']=='PASS'
    assert len(result['layers']['PTECH'])<len(package['layers']['PTECH'])
