"""Build fixed, typed stage requests; manifests provide data, never commands."""
from pathlib import Path
import json,sys,shutil
def read(path):return json.loads(Path(path).read_text('utf8'))
def dump(path,value):Path(path).parent.mkdir(parents=True,exist_ok=True);Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf8')

def materialize_review(value,data):
    token='${DATA_ROOT}';root=str(data.resolve()).replace('\\','/')
    def walk(item):
        if isinstance(item,dict):return {k:walk(v) for k,v in item.items()}
        if isinstance(item,list):return [walk(v) for v in item]
        return item.replace(token,root) if isinstance(item,str) else item
    for index in (data/'review-evidence').glob('*.json'):
        # Source JSON references stay byte-identical unless explicitly templated.
        if token in index.read_text('utf8'):dump(index,walk(read(index)))
    return walk(value)
def build(request):
    out=Path(request['output_directory']);runtime=Path(request['runtime_root']);manifest=request['manifest'];config=manifest['config'];stage=Path(request['stage_request_directory']);pid=manifest['project_id'];fixed=out/'fixed-inputs';fixed.mkdir(exist_ok=True)
    shared=config.get('allow_shared_boundary_entry',pid=='Plan')
    if type(shared) is not bool:raise ValueError('SHARED_ENTRY_OPTION_REQUIRES_BOOLEAN')
    for file in Path(config['base_inputs']).glob('*.json'):shutil.copy2(file,fixed/file.name)
    dependency=dict(manifest.get('model_config',{}));incoming=request.get('dependency_config',{});dependency.update({k:v for k,v in incoming.items() if k!='models'})
    models=manifest.get('model_config',{}).get('models',{})
    for kind in ['BUILDING','ROAD']:
        models[kind]=dict(models.get(kind,{}),**incoming.get('models',{}).get(kind,{}))
    dependency['models']=models
    vision=out/'vision';google=config['google_source'];vr={'output_directory':str(vision),'google_source':google,'model_python':dependency.get('model_python',''),'models':models,'google_cache':config.get('google_cache',{})}
    dump(stage/'vision.json',vr)
    sources=[]
    for provider in ['Google','Esri']:
        root=vision/provider;sources.append({'provider':provider,'image_path':str(root/'imagery/source_imagery.jpg'),'image_metadata':str(root/'imagery/imagery-source.json'),'building_contract':str(root/'results/building_full/candidate_contract.json'),'road_contract':str(root/'results/road_full/candidate_contract.json')})
    raw=out/'surfaces-raw';reviewed=out/'surfaces-reviewed';prepared=out/'prepared'
    surface={'project_id':pid,'old_input_directory':str(fixed),'latest_interpretation_file':config['latest_interpretation'],'sources':sources,'osm_buildings_file':config.get('osm_buildings'),'osm_roads_file':config.get('osm_roads'),'output_directory':str(raw),'accepted_research_assumptions':True,'primary_provider':config.get('primary_provider','Esri' if pid=='Plan' else 'Google'),'fusion_policy':'PRIMARY_WITH_INTERPRETED_GROUND_AND_SECONDARY_COMPLEMENT','unknown_resolution_policy':'DIRECT_NEW_POSITIVE_EVIDENCE'}
    road_review=config.get('road_review_config',{})
    road_review=read(road_review) if isinstance(road_review,str) else road_review
    if not isinstance(road_review,dict):raise ValueError('ROAD_REVIEW_CONFIG_MUST_BE_OBJECT')
    if road_review:surface['road_review']=materialize_review(road_review,Path(manifest['data_directory']))
    surface['allow_shared_boundary_entry']=shared
    dump(stage/'surfaces.json',surface)
    patch_config=config.get('research_patch_config',{});patch_config=read(patch_config) if isinstance(patch_config,str) else patch_config
    patch_config=materialize_review(patch_config,Path(manifest['data_directory']))
    review_enabled=any(patch_config.get(key) is True for key in ('confirmed','user_accepted','accepted_research_assumptions')) and bool(patch_config.get('patches'))
    patch=patch_config.get('request',patch_config)
    patch=dict(patch,project_id=pid,baseline_directory=str(raw),output_directory=str(reviewed),accepted_research_assumptions=True)
    dump(stage/'research_review.json',patch)
    boundary_config=config.get('boundary_regularization_config',{})
    boundary_config=read(boundary_config) if isinstance(boundary_config,str) else boundary_config
    if not isinstance(boundary_config,dict):raise ValueError('BOUNDARY_REGULARIZATION_CONFIG_MUST_BE_OBJECT')
    boundary_config=materialize_review(boundary_config,Path(manifest['data_directory']))
    boundary_config=dict(boundary_config)
    boundary_config.setdefault('enabled',True)
    generic=boundary_config.get('generic',{})
    if not isinstance(generic,dict):raise ValueError('BOUNDARY_REGULARIZATION_GENERIC_MUST_BE_OBJECT')
    boundary_config['generic']=dict({'enabled':True,'max_deviation_m':.5},**generic)
    three_config=config.get('three_class_config',{})
    three_config=read(three_config) if isinstance(three_config,str) else three_config
    three_enabled=bool(three_config.get('enabled'))
    boundary_out=out/'surfaces-boundary' if three_enabled else prepared
    footprint_config=config.get('plan_ground_footprint_config',{})
    footprint_config=read(footprint_config) if isinstance(footprint_config,str) else footprint_config
    footprint_enabled=pid=='Plan' and bool(footprint_config.get('enabled'))
    dump(stage/'plan_ground_footprints.json',dict(project_id=pid,
        input_directory=str(out/'surfaces-b-direction-seed' if footprint_enabled else (reviewed if review_enabled else raw)),output_directory=str(boundary_out),
        buildings_file=str(fixed/'buildings.json'),config=footprint_config,accepted_research_assumptions=True))
    if footprint_enabled:boundary_config['generic']['enabled']=False
    dump(stage/'boundary_regularization.json',dict(project_id=pid,
        input_directory=str(reviewed if review_enabled else raw),output_directory=str(out/'surfaces-b-direction-seed' if footprint_enabled else boundary_out),
        buildings_file=str(fixed/'buildings.json'),boundary_regularization_config=boundary_config,
        allow_shared_boundary_entry=shared,accepted_research_assumptions=True))
    dump(stage/'three_class_surfaces.json',dict(project_id=pid,baseline_directory=str(boundary_out),
        output_directory=str(prepared),osm_roads_file=config.get('osm_roads'),config=three_config,allow_shared_boundary_entry=shared,
        accepted_research_assumptions=True))
    if config.get('surface_model')=='PRIMITIVES':
        if not config.get('reference_surface_directory'):raise ValueError('REFERENCE_SURFACE_DIRECTORY_REQUIRED')
        joint=config.get('road_building_review_config')
        if isinstance(joint,str):joint=read(joint)
        joint=materialize_review(joint,Path(manifest['data_directory'])) if joint else None
        dump(stage/'primitive_surfaces.json',dict(project_id=pid,input_directory=config['reference_surface_directory'],
            output_directory=str(prepared),osm_roads_file=config.get('osm_roads'),
            primary_provider=config.get('primary_provider','Esri' if pid=='Plan' else 'Google'),road_reference_review=joint,
            shape_policy=config.get('footprint_shape_policy','FIXED_PRIMITIVES'),
            primary_image_file=str(vision/config.get('primary_provider','Esri' if pid=='Plan' else 'Google')/'imagery/source_imagery.tif'),
            contract_path=str(runtime/'config/plan_constraints_20261105.json'),allow_shared_boundary_entry=shared,accepted_research_assumptions=True))
    manual=request.get('job_request',{}).get('manual_revision_directory')
    if manual:
        dump(stage/'manual_revision_apply.json',dict(action='APPLY_VALIDATED',project_id=pid,
            manual_revision_directory=manual,output_directory=str(prepared),allow_shared_boundary_entry=shared,accepted_research_assumptions=True))
    if request.get('job_mode')=='SOLVE':
        prior=Path(request['prepared_directory']);shutil.copytree(prior,prepared,dirs_exist_ok=True)
    solver={'engine_root':str(runtime),'input_directory':str(fixed),'output_directory':str(out/'solve'),'surface_directory':str(prepared),'surface_admission_file':str(prepared/'admission.json'),'contract_path':str(runtime/'config/plan_constraints_20261105.json'),'support_directory':str(runtime/'multisource_runtime/plan_support'),'group_counts':[4,5,6],'replay_limit':4,'partition_orders':2,'budgets':{'graph_seconds':240,'tree_seconds':45,'partition_seconds':90,'replay_seconds':120,'group_seconds':.012,'optical_seconds':1}}
    solver['allow_shared_boundary_entry']=shared
    if pid=='Plan':
        cap=config.get('maximum_shared_boundary_entries_per_group',2)
        if type(cap) is not int or cap not in (1,2,3):raise ValueError('INVALID_SHARED_ENTRY_LIMIT')
        solver.update(source_portal_bugfix=True,variant={1:'ONE',2:'TWO',3:'THREE'}[cap],maximum_shared_boundary_entries_per_group=cap,archive_replay_limit=3,
                      well_review_seconds=180,timeouts={'graph':240,'choose':150,'prepare':180,'screen':240,
                          'portfolio':240,'portfolio_review':240,'deliver':200},candidate_specs={
            'INCREMENTAL_CURRENT':{'assignment':'CURRENT','tree_strategy':'COST_INCREMENTAL','junction_seconds':30,'stage_guard':True},
            'ROOT_CURRENT':{'assignment':'CURRENT','tree_strategy':'ROOT','junction_seconds':30},
            'SHARED_LENGTH_CURRENT':{'assignment':'CURRENT','tree_strategy':'LENGTH_SHARE','junction_seconds':30}})
    # EJA kernel reads the current admitted geometry directly from fixed inputs.
    if pid=='EJA02':
        solver['input_directory']=str(out/'solver-inputs')
        # A trusted pre-graph hook in eja_solver copies the newly prepared surface.
        solver['prepared_fixed_input_directory']=str(fixed)
        # Interactive screening stays bounded; full accounting still selects winners.
        solver['guides']={'COST':['MST_NEAR','COST_SHARE'],'LENGTH':['MST_NEAR','LENGTH_SHARE']}
        from courtyard_entry_routing import DEFAULT_GROUPS
        solver['courtyard_entry_search']=config.get('courtyard_entry_search',dict(enabled=True,groups=DEFAULT_GROUPS))
        if solver['courtyard_entry_search'].get('enabled',True):
            for mode in ['COST','LENGTH']:
                solver['guides'][mode].extend(['COURTYARD_NEAR','COURTYARD_SINGLE_SHARED','COURTYARD_SHARED','COURTYARD_PAIRED_NEAR'])
        solver['partition_orders']=2
        solver['diverse_orders']=True
        solver['classify_support_prices']=True
        solver['exchange_proposals_per_pass']=64
        solver['exchange_passes']=4
        solver['budgets'].update(refine_seconds=240,feedback_seconds=3,junction_seconds=8,exchange_seconds=8,group_seconds=.03)
        solver['budgets']['replay_seconds']=70
    dump(stage/'solver.json',solver)
    export={'project_id':pid,'primary_provider':surface['primary_provider'],'output_directory':str(out),'prepared_directory':str(prepared),'surface_raw_directory':str(raw),'solver_directory':str(out/'solve'),'fixed_input_directory':str(fixed),'vision_directory':str(vision),'osm_reference_directory':str(Path(manifest['data_directory'])/'references'),'research_assumptions_accepted':True}
    dump(stage/'export.json',export)
    print(json.dumps({'status':'STAGE_REQUESTS_READY','project_id':pid,'directory':str(stage)}),flush=True)
if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf8')
    build(read(sys.argv[1]))
