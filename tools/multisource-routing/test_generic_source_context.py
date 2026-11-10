"""Pending source context preserves facts without admitting an upstream design."""
from copy import deepcopy

import pytest
from shapely.geometry import Point,LineString,mapping

import generic_source_context as api
from test_design_metric_context import engine


def feature(code,geometry,**values):
    return dict(type='Feature',properties=dict(CODE=code,**values),geometry=mapping(geometry))


def source():
    layers={key:[]for key in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO')}
    layers['SITE']=[feature('N',Point(0,0),TYPE='NRO'),feature('PM',Point(10,0),TYPE='PM')]
    layers['BOITE']=[feature('UP',Point(2,0),TYPE='BPE',CODE_PTC='T1'),
        feature('P',Point(11,1),TYPE='PBO',CODE_PTC='SHARED')]
    layers['PTECH']=[feature(c,Point(i,0),TYPE='CHAMBRE')for i,c in enumerate(['T1','T2','SHARED'])]
    layers['IMB']=[feature('B',Point(12,1),NB_LOC_TOT=4)]
    layers['CABLE']=[feature('UP_C',LineString([(0,0),(2,0),(10,0)]),TYPE_CABLE='TRANSPORT',MODE_POSE='SOUTERRAIN',
        ORIGINE='N',EXTREMITE='PM',CODE_INFRA='UP_I',LONGUEUR=10.0037,CAPACITE=144,
        COMMENT='',ZERO=0,BOOL=False,MISSING=None),
        feature('IN_C',LineString([(11,1),(12,1)]),TYPE_CABLE='RACCORDEMENT',MODE_POSE='IMMEUBLE',
            ORIGINE='P',EXTREMITE='B',CODE_INFRA='IN_I',LONGUEUR=1)]
    layers['INFRASTRUCTURE']=[feature('UP_I',LineString([(0,0),(2,0)]),TYPE='SOUTERRAIN',ORIGINE='T1',EXTREMITE='SHARED',LONGUEUR=2.00074),
        feature('IN_I',LineString([(11,1),(12,1)]),TYPE='IMMEUBLE',ORIGINE='SHARED',EXTREMITE='B',LONGUEUR=1)]
    return dict(crs='EPSG:32629',layers=layers)


def test_pending_context_retains_all_source_values_and_only_explicit_upstream_closure():
    original=source();before=deepcopy(original)
    context=api.build_source_context(original,'EPSG:32629','PRESERVE_PENDING_CONTEXT',active_pbo_codes=['P'])
    assert original==before and context['original_records']==before
    assert context['layers']['CABLE']==[before['layers']['CABLE'][0]]
    assert context['layers']['INFRASTRUCTURE']==[before['layers']['INFRASTRUCTURE'][0]]
    assert context['layers']['CABLE'][0]['properties']['LONGUEUR']==10.0037
    assert context['layers']['CABLE'][0]['properties']['BOOL']is False
    assert context['excluded_design_codes']['SITE']==[]
    assert 'SHARED'not in context['excluded_design_codes']['PTECH']
    assert context['excluded_from_design_estimate']is True
    assert context['upstream_connectivity_verified']is False
    assert context['source_quantities']['cables'][0]['source_declared_longueur']==10.0037
    assert context['source_quantities']['cables'][0]['metric_geometry_m']==10
    assert context['source_reference_accounting']['verified_total_cost']is None
    assert api.validate_source_context(context,original)['status']=='PASS'


def test_default_strict_keeps_upstream_in_design_and_unknown_policy_fails():
    context=api.build_source_context(source(),'EPSG:32629')
    assert context['policy']=='STRICT_VERIFIED'
    assert not context['excluded_from_design_estimate']
    assert all(not codes for codes in context['excluded_design_codes'].values())
    with pytest.raises(ValueError,match='SOURCE_UPSTREAM_POLICY'):
        api.build_source_context(source(),'EPSG:32629','AUTO_SKIP_FAILED_SOURCE')


@pytest.mark.parametrize('defect',['deleted_context_row','changed_length','changed_geometry','changed_full_source','changed_policy','removed_active_pbos','wrong_active_pbos'])
def test_context_is_rebound_to_external_original_not_just_a_self_hash(defect):
    original=source();context=api.build_source_context(original,'EPSG:32629','PRESERVE_PENDING_CONTEXT')
    if defect=='deleted_context_row':context['layers']['CABLE']=[]
    elif defect=='changed_length':context['layers']['CABLE'][0]['properties']['LONGUEUR']=10
    elif defect=='changed_geometry':context['layers']['CABLE'][0]['geometry']['coordinates']=[(0,1),(2,0),(10,0)]
    elif defect=='changed_full_source':context['original_records']['layers']['CABLE'][0]['properties']['BOOL']=0
    elif defect=='changed_policy':context['policy']='STRICT_VERIFIED'
    elif defect=='removed_active_pbos':context['active_pbo_codes']=[]
    elif defect=='wrong_active_pbos':context['active_pbo_codes']=['UP']
    with pytest.raises(ValueError,match='SOURCE_UPSTREAM_CONTEXT_CHANGED'):
        api.validate_source_context(context,original,policy='PRESERVE_PENDING_CONTEXT')


def test_missing_carrier_is_pending_not_inferred_and_source_indoor_is_never_excluded():
    original=source();original['layers']['CABLE'][0]['properties']['CODE_INFRA']='UNKNOWN'
    context=api.build_source_context(original,'EPSG:32629','PRESERVE_PENDING_CONTEXT')
    assert context['layers']['INFRASTRUCTURE']==[]
    assert 'IN_C'not in context['excluded_design_codes']['CABLE']
    assert 'IN_I'not in context['excluded_design_codes']['INFRASTRUCTURE']
    assert any(row['code']=='SOURCE_UPSTREAM_MISSING_EXPLICIT_CARRIER'for row in context['pending_issues'])


def test_explicit_source_indoor_endpoints_and_carrier_cannot_be_removed_as_upstream():
    original=source()
    original['layers']['CABLE'][0]['properties']['EXTREMITE']='UP'
    original['layers']['CABLE'][1]['properties'].update(ORIGINE='UP',CODE_INFRA='UP_I')
    context=api.build_source_context(original,'EPSG:32629',api.PENDING)
    assert 'UP'not in context['excluded_design_codes']['BOITE']
    assert 'UP_I'not in context['excluded_design_codes']['INFRASTRUCTURE']
    assert 'T1'not in context['excluded_design_codes']['PTECH']


def imported_transport_project(tmp_path,policy,upstream_carrier='UP_I'):
    from test_generic_project_import import payload,RUNTIME
    from generic_project_import import create_project,read
    from pyproj import Transformer
    from shapely.ops import transform
    request=payload(tmp_path,1);request['settings']['source_upstream_policy']=policy
    tf=Transformer.from_crs(request['metric_crs'],request['crs'],always_xy=True).transform
    n=transform(tf,Point(499980,9200000));end=request['layers']['SITE'][0]['geometry']['coordinates']
    request['layers']['SITE'].append(feature('NRO',n,TYPE='NRO'))
    request['layers']['PTECH']=[feature('UP_T1',n,TYPE='CHAMBRE'),
        feature('UP_T2',transform(tf,Point(499982,9200000)),TYPE='CHAMBRE')]
    request['layers']['INFRASTRUCTURE']=[feature(upstream_carrier,transform(tf,LineString([(499980,9200000),(499982,9200000)])),
        TYPE='SOUTERRAIN',ORIGINE='UP_T1',EXTREMITE='UP_T2',LONGUEUR=2)]
    request['layers']['CABLE']=[feature('UP_C',LineString([n.coords[0],end]),TYPE_CABLE='TRANSPORT',MODE_POSE='SOUTERRAIN',
        ORIGINE='NRO',EXTREMITE='PM1',CODE_INFRA=upstream_carrier,CAPACITE=144,LONGUEUR=999)]
    result=create_project(request,RUNTIME)
    assert result['status']=='READY',result
    return read(result['input_path'])


def test_pending_model_excludes_incomplete_upstream_but_keeps_all_frozen_source(tmp_path,engine):
    from test_generic_project_import import RUNTIME
    from generic_project_import import read
    from generic_project_model import prepare_project_model,write_solver_inputs
    project=imported_transport_project(tmp_path,api.PENDING);before=deepcopy(project)
    model=prepare_project_model(project,RUNTIME)
    assert model['seed']['layers']['CABLE']==[]
    assert model['seed']['layers']['INFRASTRUCTURE']==[]
    assert len(model['seed']['layers']['SITE'])==2
    assert model['original']['layers']['CABLE']==before['original']['layers']['CABLE']
    assert model['source_context']['layers']['CABLE']==before['original']['layers']['CABLE']
    assert model['seed']['source_upstream_context']['excluded_from_design_estimate']is True
    assert project==before
    write_solver_inputs(tmp_path/'fixed',model)
    context=read(tmp_path/'fixed/source-upstream-context.json')
    assert api.validate_source_context(context,read(tmp_path/'fixed/original-records.json'),policy=api.PENDING)['status']=='PASS'


def test_no_transport_district_business_inputs_are_unchanged_for_safe_reuse(tmp_path,engine):
    from test_generic_project_import import RUNTIME
    from generic_project_model import prepare_project_model,subset_for_root,write_solver_inputs
    pending=imported_transport_project(tmp_path,api.PENDING);strict=deepcopy(pending)
    strict['settings']['source_upstream_policy']=api.STRICT
    strict_model=prepare_project_model(strict,RUNTIME);pending_model=prepare_project_model(pending,RUNTIME)
    assert strict_model['seed']['layers']['CABLE'][0]['properties']['LONGUEUR']==999
    left=subset_for_root(strict_model,strict,'PM1',RUNTIME)
    right=subset_for_root(pending_model,pending,'PM1',RUNTIME)
    for key in ['seed','original','contract','buildings','planning','surfaces','indoor_audit']:
        assert left[key]==right[key],key
    assert right.get('source_context')is None
    lp=deepcopy(left['profile']);rp=deepcopy(right['profile'])
    lp.pop('source_upstream_policy');rp.pop('source_upstream_policy')
    assert lp==rp
    write_solver_inputs(tmp_path/'district',right)
    assert not(tmp_path/'district/source-upstream-context.json').exists()


@pytest.mark.parametrize('upstream_carrier',['UP_I','UNF-INF-0002'])
def test_pending_downstream_candidate_uses_the_unmodified_strict_engine_quote(tmp_path,engine,upstream_carrier):
    from test_generic_project_import import RUNTIME
    from generic_project_model import prepare_project_model
    from pyproj import Transformer
    from shapely.geometry import shape
    from shapely.ops import transform
    project=imported_transport_project(tmp_path,api.PENDING,upstream_carrier);model=prepare_project_model(project,RUNTIME)
    tf=Transformer.from_crs(project['original']['crs'],project['metric_crs'],always_xy=True).transform
    root=transform(tf,shape(project['original']['layers']['SITE'][0]['geometry']))
    entry=shape(model['buildings']['B1']['slots'][0]['geometry']);line=LineString([root,entry]);target='entry:B1'
    network=dict(metric_crs=project['metric_crs'],mode='COST',candidate_id='pending-scope',districts=[dict(
        pm_code='PM1',root='root',points={'root':mapping(root),target:mapping(entry)},
        edges=[dict(from_node='root',to_node=target,geometry=mapping(line),length_m=line.length)],
        topology=dict(status='PASS',devices={},links=[dict(from_node='root',to_node=target,
            capacity=12,path_nodes=['root',target])]),buildings=model['buildings'],straightening=[])])
    package,_=engine('goal_network_adapter').adapt_goal_network(model['seed'],model['original'],model['profile'],network)
    package,_=engine('fixed_indoor_survey').configure_fixed_indoor(package,model['planning'],model['profile'],
        resource_policy=dict(fibres_per_unit=1,reserve_fraction=0,max_parallel_cables=1,use_downstream_ports=True))
    quote=engine('full_service_candidates').verify_and_quote(package)
    assert quote['status']=='PASS' and quote['households']==5
    assert {row['properties']['CODE']for row in package['layers']['SITE']}=={'PM1','NRO'}
    assert not any(row['properties']['CODE']=='UP_C'for row in package['layers']['CABLE'])
    assert package['source_upstream_context']['excluded_from_design_estimate']is True
    for layer,codes in model['source_context']['excluded_design_codes'].items():
        assert not set(codes)&{row['properties']['CODE']for row in package['layers'][layer]}
    tampered=deepcopy(package)
    tampered['layers']['CABLE'][0]['properties']['LONGUEUR']+=1
    with pytest.raises(ValueError):engine('full_service_candidates').verify_and_quote(tampered)


def test_global_scope_is_bound_to_context_and_reused_receipt_is_rechecked(tmp_path,engine):
    from test_generic_project_import import RUNTIME
    from generic_project_model import prepare_project_model,write_solver_inputs
    from generic_project_import import write,sha
    import generic_project_replay as replay
    project=imported_transport_project(tmp_path,api.PENDING);model=prepare_project_model(project,RUNTIME)
    folder=tmp_path/'fixed';write_solver_inputs(folder,model)
    old=tmp_path/'old-network.json';write(old,{'old':'verified downstream artifact'})
    request=dict(project=project,fixed_input_directory=str(folder),
        fixed_files_sha256={p.name:sha(p)for p in folder.glob('*.json')},root_requests_sha256={},
        reused_districts=[dict(status='REUSABLE_DOWNSTREAM_ONLY',files_sha256={str(old):sha(old)})])
    replay.verify_inputs(request)
    context,metadata,audit=replay.source_context_for_replay(request,model['original'],model['seed'],model['profile'])
    assert metadata['design_scope']==api.PENDING_SCOPE
    assert audit['status']=='PASS'
    wrong=deepcopy(model['seed']);wrong['source_upstream_context']['context_sha256']='0'*64
    with pytest.raises(ValueError,match='SOURCE_UPSTREAM_CONTEXT'):
        replay.source_context_for_replay(request,model['original'],wrong,model['profile'])
    write(old,{'old':'mutated'})
    with pytest.raises(ValueError,match='REUSE_ARTIFACT_CHANGED'):replay.verify_inputs(request)
