import importlib.util,json
from pathlib import Path
import pytest

spec=importlib.util.spec_from_file_location('project_job_builder',Path(__file__).with_name('prepare_project_job.py'))
builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)

def request(tmp_path,pid):
    out=tmp_path/'job';out.mkdir();data=tmp_path/'data';data.mkdir();fixed=data/'fixed';fixed.mkdir()
    (fixed/'source-profile.json').write_text('{}','utf8')
    return {'output_directory':str(out),'runtime_root':str(tmp_path/'runtime'),'stage_request_directory':str(out/'requests'),
            'job_mode':'PREPARE','manifest':{'project_id':pid,'data_directory':str(data),'config':{'base_inputs':str(fixed),
            'latest_interpretation':'latest.json','google_source':{}},'model_config':{'models':{}}}}

def test_plan_fresh_request_preserves_portals_and_multiple_full_cost_candidates(tmp_path):
    r=request(tmp_path,'Plan');builder.build(r)
    result=json.loads((Path(r['stage_request_directory'])/'solver.json').read_text('utf8'))
    assert result['source_portal_bugfix'] is True
    assert result['variant']=='TWO'
    assert {s['tree_strategy'] for s in result['candidate_specs'].values()} >= {'ROOT','COST_INCREMENTAL','LENGTH_SHARE'}
    assert result['archive_replay_limit']>=2
    assert result['timeouts']['screen']==240
    assert result['timeouts']['choose']>=150

def test_eja_fresh_request_uses_distinct_orders_and_real_refinement_budgets(tmp_path):
    r=request(tmp_path,'EJA02');builder.build(r)
    result=json.loads((Path(r['stage_request_directory'])/'solver.json').read_text('utf8'))
    assert result['partition_orders']>=2
    assert result['diverse_orders'] is True
    assert result['exchange_proposals_per_pass']>=64
    assert result['budgets']['exchange_seconds']>=8
    assert result['budgets']['group_seconds']==.03
    assert result['budgets']['refine_seconds']<=240
    assert result['courtyard_entry_search']['enabled'] is True
    assert len(result['courtyard_entry_search']['groups'])==2
    assert all('COURTYARD_NEAR' in result['guides'][mode] and 'COURTYARD_SHARED' in result['guides'][mode]
               for mode in ['COST','LENGTH'])


def test_selected_primary_image_is_used_for_analysis_and_native_preview(tmp_path):
    r=request(tmp_path,'Plan');r['manifest']['config']['primary_provider']='Google';builder.build(r)
    directory=Path(r['stage_request_directory'])
    assert json.loads((directory/'surfaces.json').read_text('utf8'))['primary_provider']=='Google'
    assert json.loads((directory/'export.json').read_text('utf8'))['primary_provider']=='Google'


def test_primitive_reference_request_uses_baseline_and_current_contract(tmp_path):
    r=request(tmp_path,'Plan');r['manifest']['config'].update(surface_model='PRIMITIVES',reference_surface_directory='reference-base',maximum_shared_boundary_entries_per_group=3)
    builder.build(r);stage=Path(r['stage_request_directory'])
    value=json.loads((stage/'primitive_surfaces.json').read_text('utf8'))
    assert value['input_directory']=='reference-base'
    assert Path(value['output_directory'])==Path(r['output_directory'])/'prepared'
    assert Path(value['contract_path'])==Path(r['runtime_root'])/'config/plan_constraints_20261105.json'
    solver=json.loads((stage/'solver.json').read_text('utf8'))
    assert solver['variant']=='THREE' and solver['maximum_shared_boundary_entries_per_group']==3


def test_plan_joint_review_reaches_primitive_with_selected_image(tmp_path):
    r=request(tmp_path,'Plan');r['manifest']['config'].update(surface_model='PRIMITIVES',reference_surface_directory='reference-base',primary_provider='Esri',footprint_shape_policy='REFERENCE_POLYGON',road_building_review_config={'provider':'Esri','node_updates':[]})
    builder.build(r)
    value=json.loads((Path(r['stage_request_directory'])/'primitive_surfaces.json').read_text('utf8'))
    assert value['road_reference_review']['provider']=='Esri'
    assert value['primary_provider']=='Esri'
    assert value['shape_policy']=='REFERENCE_POLYGON'


@pytest.mark.parametrize('pid,default',[('Plan',True),('EJA02',False)])
def test_shared_entry_permission_reaches_primitive_and_solver(tmp_path,pid,default):
    r=request(tmp_path,pid);r['manifest']['config'].update(surface_model='PRIMITIVES',reference_surface_directory='reference-base')
    for option in (default,not default):
        r['manifest']['config']['allow_shared_boundary_entry']=option
        builder.build(r);stage=Path(r['stage_request_directory'])
        for name in ('primitive_surfaces','solver'):
            assert json.loads((stage/(name+'.json')).read_text('utf8'))['allow_shared_boundary_entry'] is option


def test_three_class_stage_is_solver_input_and_does_not_mutate_building_stage(tmp_path):
    r=request(tmp_path,'EJA02');r['manifest']['config'].update(three_class_config={'enabled':True},osm_roads='roads.geojson')
    builder.build(r);stage=Path(r['stage_request_directory']);out=Path(r['output_directory'])
    boundary=json.loads((stage/'boundary_regularization.json').read_text('utf8'))
    assert Path(boundary['output_directory'])==out/'surfaces-boundary'
    value=json.loads((stage/'three_class_surfaces.json').read_text('utf8'))
    assert Path(value['baseline_directory'])==out/'surfaces-boundary'
    assert Path(value['output_directory'])==out/'prepared'
    assert value['osm_roads_file']=='roads.geojson'
    assert json.loads((stage/'solver.json').read_text('utf8'))['surface_directory']==str(out/'prepared')


def test_manual_revision_prepare_uses_checked_apply_instead_of_rebuilding_imagery(tmp_path):
    r=request(tmp_path,'EJA02');r['job_request']={'manual_revision_directory':str(tmp_path/'revision')}
    builder.build(r);stage=Path(r['stage_request_directory']);out=Path(r['output_directory'])
    value=json.loads((stage/'manual_revision_apply.json').read_text('utf8'))
    assert value['action']=='APPLY_VALIDATED'
    assert value['manual_revision_directory']==str(tmp_path/'revision')
    assert Path(value['output_directory'])==out/'prepared'


def test_plan_b_initializer_is_before_reconstruction_and_never_reapplied(tmp_path):
    r=request(tmp_path,'Plan');r['manifest']['config'].update(three_class_config={'enabled':True},plan_ground_footprint_config={'enabled':True})
    builder.build(r);stage=Path(r['stage_request_directory']);out=Path(r['output_directory'])
    init=json.loads((stage/'boundary_regularization.json').read_text('utf8'))
    ground=json.loads((stage/'plan_ground_footprints.json').read_text('utf8'))
    assert Path(init['output_directory'])==out/'surfaces-b-direction-seed'
    assert init['boundary_regularization_config']['generic']['enabled'] is False
    assert ground['input_directory']==init['output_directory']
    assert Path(ground['output_directory'])==out/'surfaces-boundary'


def test_reviewed_road_contract_is_forwarded_to_surface_generation(tmp_path):
    r=request(tmp_path,'Plan')
    review={'accepted_research_assumptions':True,'patches':[{'id':'VISIBLE-ROAD'}]}
    r['manifest']['config']['road_review_config']=review
    builder.build(r)
    assert json.loads((Path(r['stage_request_directory'])/'surfaces.json').read_text('utf8'))['road_review']==review


@pytest.mark.parametrize('pid', ['Plan', 'EJA02'])
@pytest.mark.parametrize('reviewed', [False, True])
def test_boundary_request_targets_final_prepared_and_preserves_explicit_policy(tmp_path, pid, reviewed):
    r=request(tmp_path,pid);data=Path(r['manifest']['data_directory']);out=Path(r['output_directory'])
    policy={'generic':{'max_deviation_m':.25},'visual_reference_policy':'CORRIGIBLE_VISUAL_FOOTPRINTS',
            'source_refs':[{'path':'${DATA_ROOT}/reference.json'}],
            'explicit_shared_boundaries':[{'method':'PERPENDICULAR_OUTER_FRONTAGE','owners':['0008','0009']}]}
    config=data/'boundary-policy.json';config.write_text(json.dumps(policy),'utf8')
    r['manifest']['config']['boundary_regularization_config']=str(config)
    if reviewed:r['manifest']['config']['research_patch_config']={'confirmed':True,'patches':[{'id':'reviewed'}]}
    builder.build(r);stage=Path(r['stage_request_directory'])
    regularize=json.loads((stage/'boundary_regularization.json').read_text('utf8'))
    assert regularize['project_id']==pid
    assert Path(regularize['input_directory'])==out/('surfaces-reviewed' if reviewed else 'surfaces-raw')
    assert Path(regularize['output_directory'])==out/'prepared'
    assert Path(regularize['buildings_file'])==out/'fixed-inputs/buildings.json'
    actual=regularize['boundary_regularization_config']
    assert actual['enabled'] is True and actual['generic']=={'enabled':True,'max_deviation_m':.25}
    assert actual['source_refs'][0]['path']==str(data.resolve()).replace('\\','/')+'/reference.json'
    assert actual['explicit_shared_boundaries']==policy['explicit_shared_boundaries']
    assert json.loads(config.read_text('utf8'))==policy
    for name in ['solver','export']:
        payload=json.loads((stage/(name+'.json')).read_text('utf8'))
        assert Path(payload['surface_directory' if name=='solver' else 'prepared_directory'])==out/'prepared'
    patch=json.loads((stage/'research_review.json').read_text('utf8'))
    assert Path(patch['output_directory'])==out/'surfaces-reviewed'


def test_default_boundary_stage_is_enabled_and_explicit_disable_remains_in_request(tmp_path):
    r=request(tmp_path,'Plan');builder.build(r);stage=Path(r['stage_request_directory'])
    value=json.loads((stage/'boundary_regularization.json').read_text('utf8'))
    assert value['boundary_regularization_config']['enabled'] is True
    assert value['boundary_regularization_config']['generic']=={'enabled':True,'max_deviation_m':.5}
    r['manifest']['config']['boundary_regularization_config']={'enabled':False}
    builder.build(r)
    value=json.loads((stage/'boundary_regularization.json').read_text('utf8'))
    assert value['boundary_regularization_config']['enabled'] is False


def test_solve_builder_clones_frozen_prepared_without_reprocessing(tmp_path):
    r=request(tmp_path,'EJA02');prior=tmp_path/'prior';prior.mkdir();original=b'{"status":"PREPARED","immutable":true}'
    (prior/'prepared-proof.json').write_bytes(original)
    r.update(job_mode='SOLVE',prepared_directory=str(prior));builder.build(r)
    out=Path(r['output_directory'])
    assert (prior/'prepared-proof.json').read_bytes()==original
    assert (out/'prepared/prepared-proof.json').read_bytes()==original
    result=json.loads((Path(r['stage_request_directory'])/'solver.json').read_text('utf8'))
    assert Path(result['surface_directory'])==out/'prepared'
