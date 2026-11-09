from copy import deepcopy
import json
from pathlib import Path
import pytest
from generic_project_import import read, write, sha


def api():
    import generic_district_reuse
    return generic_district_reuse


def setup_case(tmp_path):
    old=tmp_path/'old-job';new=tmp_path/'new-job';old.mkdir();new.mkdir()
    project=dict(project_id='CAMPUS',metric_crs='EPSG:32748',original={'x':1},
        settings=dict(confirmed_inputs=True,source_upstream_policy='STRICT_VERIFIED'),
        price_catalog={'currency':'MAD'},surfaces={'ground':[1,2]},groups=[])
    write(old/'source-bundle/data/project-input.json',project)
    pending=deepcopy(project);pending['settings']['source_upstream_policy']='PRESERVE_PENDING_CONTEXT'
    write(new/'source-bundle/data/project-input.json',pending)
    write(old/'run-status.json',dict(status='CANCELLED',run_id='retained-real-inputs'))
    oldruntime=tmp_path/'old-runtime';newruntime=tmp_path/'new-runtime'
    for runtime in [oldruntime,newruntime]:
        p=runtime/'multisource_runtime/eja_solver.py';p.parent.mkdir(parents=True);p.write_text('# same solver','utf8')
    child=old/'assignment-variants/BASELINE/districts/PM_1';fixed=child/'fixed-inputs';solve=child/'solve'
    newfixed=new/'assignment-variants/BASELINE/districts/PM_1/fixed-inputs'
    values={'buildings':{'B1':{'units':8,'pm_code':'PM1'}},'original-records':{'crs':'EPSG:4326','layers':{}},
        'source-contract':{'strict':True},'source-profile':{'metric_crs':'EPSG:32748'},
        'schema-bootstrap':{'layers':{}},'design-surfaces':{'crs':'EPSG:32748','layers':{}},
        'surface-admission':{'status':'ADMITTED_RESEARCH','blocking_reasons':[]}}
    for name,value in values.items():write(fixed/(name+'.json'),value);write(newfixed/(name+'.json'),value)
    write(newfixed/'source-profile.json',dict(values['source-profile'],source_upstream_policy='PRESERVE_PENDING_CONTEXT'))
    request=dict(root_code='PM1',engine_root=str(oldruntime),input_directory=str(fixed),output_directory=str(solve),
        surface_admission_file=str(fixed/'surface-admission.json'))
    write(child/'request.json',request)
    write(solve/'graph/input-pins.json',{str(p.resolve()):sha(p)for p in fixed.glob('*.json')})
    for mode in ['COST','LENGTH']:
        folder=solve/'replays'/mode/'candidate-1'
        write(folder/'network.json',{'districts':[{'pm_code':'PM1'}]})
        write(folder/'design-records.json',{'layers':{}})
        write(folder/'solver-proof.json',dict(status='PASS',geometry_rechecked=True))
        write(folder/'accounting.json',dict(total_cost=10.,length_objective_m=20.,currency='MAD'))
        write(solve/'replays'/mode/'ledger.json',[dict(status='PASS',candidate='candidate-1',mode=mode,directory=str(folder))])
    return dict(source_job=old,project=pending,fixed_directory=newfixed,root_code='PM1',
        assignment_id='BASELINE',runtime_root=newruntime)


def test_reuse_requires_same_inputs_but_allows_explicit_global_scope_change(tmp_path):
    case=setup_case(tmp_path);result=api().find_reusable_district(**case)
    assert result['status']=='REUSABLE_DOWNSTREAM_ONLY'
    assert result['full_global_replay_required'] is True
    assert result['source_job_modified'] is False
    assert result['both_goals_have_accepted_replay'] is True
    assert Path(result['request_path']).is_file()
    api().verify_receipt(result)


@pytest.mark.parametrize('mutation',['demand','ground','price','running','partial_goal','stale_pin','engine','artifact','attribute_type'])
def test_reuse_rejects_changed_or_incomplete_inputs(tmp_path,mutation):
    case=setup_case(tmp_path);old=case['source_job'];fixed=case['fixed_directory']
    if mutation=='demand':write(fixed/'buildings.json',{'B1':{'units':9,'pm_code':'PM1'}})
    elif mutation=='ground':case['project']['surfaces']['ground']=[2,3]
    elif mutation=='price':case['project']['price_catalog']['currency']='EUR'
    elif mutation=='running':write(old/'run-status.json',{'status':'RUNNING'})
    elif mutation=='partial_goal':write(old/'assignment-variants/BASELINE/districts/PM_1/solve/replays/LENGTH/ledger.json',[])
    elif mutation=='stale_pin':write(old/'assignment-variants/BASELINE/districts/PM_1/fixed-inputs/buildings.json',{'changed':True})
    elif mutation=='engine':(case['runtime_root']/'multisource_runtime/eja_solver.py').write_text('# changed geometry solver','utf8')
    elif mutation=='artifact':write(old/'assignment-variants/BASELINE/districts/PM_1/solve/replays/COST/candidate-1/solver-proof.json',{'status':'FAILED'})
    elif mutation=='attribute_type':write(fixed/'buildings.json',{'B1':{'units':8.0,'pm_code':'PM1'}})
    with pytest.raises(ValueError):api().find_reusable_district(**case)


def test_reuse_receipt_detects_later_artifact_mutation(tmp_path):
    case=setup_case(tmp_path);result=api().find_reusable_district(**case)
    target=next(Path(p)for p in result['files_sha256']if Path(p).name=='network.json')
    write(target,{'modified':True})
    with pytest.raises(ValueError,match='REUSE_ARTIFACT_CHANGED'):api().verify_receipt(result)


def test_old_implicit_group_frame_may_be_made_explicit_only_in_same_metric_crs(tmp_path):
    case=setup_case(tmp_path);old=case['source_job'];p=old/'source-bundle/data/project-input.json'
    previous=read(p);previous['groups']=[{'id':'G','buildings':['B1']}];write(p,previous)
    case['project']['groups']=[{'id':'G','buildings':['B1'],'geometry_crs':'EPSG:32748'}]
    current=case['fixed_directory'].parents[4]/'source-bundle/data/project-input.json';write(current,case['project'])
    assert api().find_reusable_district(**case)['status']=='REUSABLE_DOWNSTREAM_ONLY'
    case['project']['groups'][0]['geometry_crs']='EPSG:4326';write(current,case['project'])
    with pytest.raises(ValueError,match='PROJECT_DEMAND_GROUND_OWNERSHIP_OR_PRICES_CHANGED'):
        api().find_reusable_district(**case)


def test_reuse_only_rebases_verified_project_input_provenance(tmp_path):
    case=setup_case(tmp_path);old=case['source_job'];oldinput=old/'source-bundle/data/project-input.json'
    newinput=case['fixed_directory'].parents[4]/'source-bundle/data/project-input.json'
    # The stored files identify different snapshots only because the explicit
    # upstream scope changed; raw geometry/ownership/prices must still agree.
    assert newinput.is_file()
    oldref=dict(provider='IMPORTED_VECTOR_PROJECT_INPUT',path=str(oldinput),sha256=sha(oldinput),hash_scope='FILE_BYTES')
    newref=dict(provider='IMPORTED_VECTOR_PROJECT_INPUT',path=str(newinput),sha256=sha(newinput),hash_scope='FILE_BYTES')
    previous=old/'assignment-variants/BASELINE/districts/PM_1/fixed-inputs/design-surfaces.json'
    value={'crs':'EPSG:32748','layers':{'buildings':[{'source_refs':[oldref]}]}}
    write(previous,value);write(case['fixed_directory']/'design-surfaces.json',dict(value,layers={'buildings':[{'source_refs':[newref]}]}))
    pins=old/'assignment-variants/BASELINE/districts/PM_1/solve/graph/input-pins.json'
    data=read(pins);data[str(previous.resolve())]=sha(previous);write(pins,data)
    assert api().find_reusable_district(**case)['status']=='REUSABLE_DOWNSTREAM_ONLY'
    changed=read(case['fixed_directory']/'design-surfaces.json');changed['layers']['buildings'][0]['source_refs'][0]['sha256']='f'*64
    write(case['fixed_directory']/'design-surfaces.json',changed)
    with pytest.raises(ValueError):api().find_reusable_district(**case)


def test_prepared_snapshot_alias_requires_its_own_bytes_and_complete_project_equivalence(tmp_path):
    case=setup_case(tmp_path);old=case['source_job'];oldinput=old/'source-bundle/data/project-input.json'
    current=case['fixed_directory'].parents[4]/'source-bundle/data/project-input.json'
    alias=tmp_path/'older-prepared-job/source-bundle/data/project-input.json';write(alias,read(oldinput))
    previous=old/'assignment-variants/BASELINE/districts/PM_1/fixed-inputs/design-surfaces.json'
    def ref(path):return dict(provider='IMPORTED_VECTOR_PROJECT_INPUT',path=str(path),sha256=sha(path),hash_scope='FILE_BYTES')
    write(previous,{'source_refs':[ref(alias)]})
    write(case['fixed_directory']/'design-surfaces.json',{'source_refs':[ref(current)]})
    pins=old/'assignment-variants/BASELINE/districts/PM_1/solve/graph/input-pins.json';data=read(pins)
    data[str(previous.resolve())]=sha(previous);write(pins,data)
    result=api().find_reusable_district(**case)
    assert str(alias.resolve())in result['files_sha256']
    wrong=read(alias);wrong['original']['x']=99;write(alias,wrong)
    write(previous,{'source_refs':[ref(alias)]});data[str(previous.resolve())]=sha(previous);write(pins,data)
    with pytest.raises(ValueError):api().find_reusable_district(**case)


@pytest.mark.parametrize('mutation',['dormant','other_code','active_context'])
def test_only_reviewed_dormant_namespace_reservation_can_change_engine_bytes(tmp_path,mutation):
    case=setup_case(tmp_path);oldruntime=tmp_path/'old-runtime'
    relative='cad2gis/design/fixed_indoor_survey.py'
    old='def configure_fixed_indoor(out, source):\n    used = set()\n    return used\n'
    branch="""    if (out.get('source_upstream_context') or {}).get('excluded_from_design_estimate') is True:
        used.update(props(row)['CODE'] for rows in source['layers'].values() for row in rows)
        used.update(identifier for codes in out['source_upstream_context'].get('excluded_design_codes',{}).values() for identifier in codes)
"""
    new=old.replace('    return used\n',branch+'    return used\n')
    a=oldruntime/relative;a.parent.mkdir(parents=True);a.write_text(old,'utf8')
    b=case['runtime_root']/relative;b.parent.mkdir(parents=True);b.write_text(new,'utf8')
    if mutation=='other_code':b.write_text(new.replace('return used','return set()'),'utf8')
    elif mutation=='active_context':
        p=case['source_job']/'assignment-variants/BASELINE/districts/PM_1/solve/replays/COST/candidate-1/design-records.json'
        write(p,{'layers':{},'source_upstream_context':{'excluded_from_design_estimate':True}})
    if mutation!='dormant':
        with pytest.raises(ValueError):api().find_reusable_district(**case)
    else:
        result=api().find_reusable_district(**case)
        extension=result['constraint_runtime_comparison']
        assert extension['status']=='DORMANT_CONTEXT_ID_RESERVATION_ONLY'
        assert extension['old_module_sha256']==sha(a)and extension['new_module_sha256']==sha(b)


@pytest.mark.parametrize('defect', [None, 'unreviewed_bytes', 'extra_capacity_change', 'missing_reviewed_module'])
def test_format_migration_is_release_hash_bound_not_a_whole_file_exemption(tmp_path, monkeypatch, defect):
    module = api()
    old = tmp_path/'old'; new = tmp_path/'new'
    relative = 'cad2gis/design/generic_service_zones.py'
    for root, value in [(old, '# reviewed polygon-only release'), (new, '# reviewed multipart release')]:
        target = root/relative; target.parent.mkdir(parents=True); target.write_text(value, 'utf8')
    before = {relative: sha(old/relative)}; after = {relative: sha(new/relative)}
    monkeypatch.setattr(module, 'REVIEWED_ZONE_GEOMETRY_RELEASES', {
        relative: {(before[relative], after[relative])}
    })
    if defect == 'unreviewed_bytes': after[relative] = 'f'*64
    elif defect == 'extra_capacity_change': after['cad2gis/design/optical_partition.py'] = 'e'*64
    elif defect == 'missing_reviewed_module': after.pop(relative)
    if defect:
        with pytest.raises(ValueError, match='RUNTIME_CHANGED'):
            module._runtime_comparison(old, new, before, after, no_source_context=True)
    else:
        result = module._runtime_comparison(old, new, before, after, no_source_context=True)
        assert result['status'] == 'REVIEWED_ZONE_GEOMETRY_RELEASE_ONLY'
        assert result['current_engine_revalidation_required'] is True
        assert result['full_project_replay_required'] is True
        assert result['changed_modules'][relative] == dict(old_sha256=before[relative], new_sha256=after[relative])


def test_multiple_reuse_sources_keep_all_existing_gates_and_fall_back_in_order(tmp_path):
    case = setup_case(tmp_path)
    original = case.pop('source_job')
    receipt = api().find_reusable_district_from_sources([tmp_path/'missing', original], **case)
    assert receipt['source_job'] == str(original.resolve())
    assert receipt['source_jobs_tried'][0]['status'] == 'NOT_REUSED'
    api().verify_receipt(receipt)
    with pytest.raises(ValueError, match='REUSE_SOURCE_LIST'):
        api().find_reusable_district_from_sources([], **case)
    write(case['fixed_directory']/'buildings.json', {'changed': True})
    with pytest.raises(ValueError, match='NO_REUSABLE_SOURCE'):
        api().find_reusable_district_from_sources([original], **case)


def test_format_release_table_cannot_exempt_a_capacity_or_routing_module(tmp_path,monkeypatch):
    module=api();old=tmp_path/'old';new=tmp_path/'new'
    relative='cad2gis/design/optical_partition.py'
    for root,text in [(old,'# old capacity'),(new,'# changed capacity')]:
        p=root/relative;p.parent.mkdir(parents=True);p.write_text(text,'utf8')
    before={relative:sha(old/relative)};after={relative:sha(new/relative)}
    monkeypatch.setattr(module,'REVIEWED_ZONE_GEOMETRY_RELEASES',{relative:{(before[relative],after[relative])}})
    with pytest.raises(ValueError,match='RUNTIME_CHANGED'):
        module._runtime_comparison(old,new,before,after,no_source_context=True)
