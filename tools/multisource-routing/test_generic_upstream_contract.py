from copy import deepcopy

import pytest

import generic_upstream_contract as api


def project(nros=('N',)):
    return dict(settings=dict(plan_nro_upstream=True,source_upstream_policy='PRESERVE_PENDING_CONTEXT'),
        root_assignments={'B1':'PM1','B2':'PM2'},original=dict(layers=dict(
            SITE=[dict(properties=dict(CODE=c,TYPE='NRO'))for c in nros]+
                 [dict(properties=dict(CODE=c,TYPE='PM'))for c in ('PM1','PM2')],CABLE=[])))


def test_opt_in_single_nro_complete_mapping_and_source_unchanged():
    value=project();before=deepcopy(value)
    plan=api.resolve_upstream_plan(value)
    assert plan['pm_nro_assignments']=={'PM1':'N','PM2':'N'}
    assert plan['mapping_basis']=='SINGLE_FIXED_NRO'
    assert value==before
    assert api.estimate_scope(value,{'design_scope':'OLD_DOWNSTREAM'})==api.PLANNED_SCOPE


def test_disabled_keeps_source_policy_separate():
    value=project(());value['settings'].pop('plan_nro_upstream')
    assert api.resolve_upstream_plan(value)['enabled']is False
    assert api.estimate_scope(value,{'design_scope':'OLD_DOWNSTREAM'})=='OLD_DOWNSTREAM'
    assert api.estimate_scope(value,None)=='FULL_NETWORK_STRICT'


@pytest.mark.parametrize('defect',['no_nro','multi_nro_missing','incomplete','unknown_pm','unknown_nro','not_boolean','strict_source_transport'])
def test_incomplete_or_ambiguous_planning_fails_closed(defect):
    value=project()
    if defect=='no_nro':value=project(())
    elif defect=='multi_nro_missing':value=project(('N','N2'))
    elif defect=='incomplete':value['settings']['pm_nro_assignments']={'PM1':'N'}
    elif defect=='unknown_pm':value['settings']['pm_nro_assignments']={'PM1':'N','PM2':'N','X':'N'}
    elif defect=='unknown_nro':value['settings']['pm_nro_assignments']={'PM1':'X','PM2':'N'}
    elif defect=='not_boolean':value['settings']['plan_nro_upstream']='yes'
    elif defect=='strict_source_transport':
        value['settings']['source_upstream_policy']='STRICT_VERIFIED'
        value['original']['layers']['CABLE']=[dict(properties=dict(TYPE_CABLE='TRANSPORT'))]
    with pytest.raises(ValueError,match='UPSTREAM'):
        api.resolve_upstream_plan(value)


def test_multiple_nro_uses_explicit_complete_map_never_nearest():
    value=project(('N','N2'));value['settings']['pm_nro_assignments']={'PM1':'N2','PM2':'N'}
    assert api.resolve_upstream_plan(value)['pm_nro_assignments']==value['settings']['pm_nro_assignments']
    assert api.resolve_upstream_plan(value)['mapping_basis']=='EXPLICIT_PM_NRO_ASSIGNMENTS'
