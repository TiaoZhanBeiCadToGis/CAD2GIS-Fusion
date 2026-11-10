"""Explicit upstream intent never weakens the default downstream reuse gate."""
from copy import deepcopy
import importlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from generic_project_import import read, write, sha
from test_generic_district_reuse import setup_case


def api():
    return importlib.import_module('generic_upstream_downstream_proposals')


def proposal_case(tmp_path):
    case=setup_case(tmp_path)
    current=case['fixed_directory'].parents[4]/'source-bundle/data/project-input.json'
    previous=case['source_job']/'source-bundle/data/project-input.json'
    original=dict(layers=dict(SITE=[dict(properties=dict(CODE='NRO',TYPE='NRO')),
        dict(properties=dict(CODE='PM1',TYPE='PM'))],CABLE=[]))
    old=read(previous);old.update(original=original,root_assignments={'B1':'PM1'})
    write(previous,old)
    new=deepcopy(old);new['settings'].update(source_upstream_policy='PRESERVE_PENDING_CONTEXT',plan_nro_upstream=True)
    write(current,new);case['project']=new
    return case


def fake_revalidation(monkeypatch,case,defect=None):
    import generic_district_reuse as reuse
    called=[]
    def run(command,**kwargs):
        called.append(command)
        assert '--require-downstream-proposal-contract' in command
        request=Path(command[command.index('--validate-district')+1])
        output=Path(command[command.index('--output')+1])
        result=dict(status='PASS',request_path=str(request),runtime_root=str(case['runtime_root']),
            validation_nonce=command[command.index('--validation-nonce')+1],
            current_runtime_physical_sha256=reuse._digest(reuse._runtime_pins(case['runtime_root'])),
            source_job_modified=False,full_project_replay_required=True,candidates=[
                dict(mode=mode,candidate='candidate-1',status='PASS',quote_recomputed=True,
                    tree_ground_and_roads_rechecked=True,source_fixed_points_rechecked=True,
                    frozen_network_building_contract_rechecked=True,upstream_contract_absent=True,
                    fixed_indoor_contract_rechecked=True,
                    old_candidate_is_not_final_global_candidate=True)for mode in ('COST','LENGTH')])
        result['well_optimizer_execution_guard']=dict(status='PASS',invocation_attempts=0,functions_restored=True,
            targets=[module+'.'+name for module,names in reuse.READ_ONLY_WELL_TARGETS.items()for name in names])
        if defect=='missing_goal':result['candidates'].pop()
        elif defect=='wrong_runtime':result['runtime_root']='another-runtime'
        elif defect=='stale_nonce':result['validation_nonce']='0'*32
        elif defect=='partial_check':result['candidates'][0]['quote_recomputed']=False
        elif defect=='well_called':result['well_optimizer_execution_guard']['invocation_attempts']=1
        elif defect=='guard_missing':result.pop('well_optimizer_execution_guard')
        elif defect=='functions_not_restored':result['well_optimizer_execution_guard']['functions_restored']=False
        elif defect=='fixed_not_checked':result['candidates'][0]['fixed_indoor_contract_rechecked']=False
        write(output,result)
        return SimpleNamespace(returncode=0,stdout='',stderr='')
    monkeypatch.setattr(reuse.subprocess,'run',run)
    return called


def call(case):
    case=dict(case);source=case.pop('source_job')
    return api().find_proposals_from_sources([source],**case)


def test_explicit_new_upstream_intent_requires_current_validation_and_separate_receipt(tmp_path,monkeypatch):
    case=proposal_case(tmp_path);called=fake_revalidation(monkeypatch,case)
    result=call(case)
    assert result['status']=='DOWNSTREAM_PROPOSALS_REVALIDATED_CURRENT_ENGINE'
    assert len(called)==1 and result['new_full_network_replay_required'] is True
    assert result['upstream_feasible_claimed'] is False
    assert api().verify_proposals(result)
    import generic_district_reuse as reuse
    with pytest.raises(ValueError,match='REUSE_RECEIPT_REQUIRED'):reuse.verify_receipt(result)
    with pytest.raises(ValueError):reuse.find_reusable_district(**case)


@pytest.mark.parametrize('defect',['ground','price','demand','setting','typed','contract','null_contract'])
def test_changed_physical_inputs_and_existing_upstream_contract_cannot_migrate(tmp_path,monkeypatch,defect):
    case=proposal_case(tmp_path);fake_revalidation(monkeypatch,case)
    current=case['fixed_directory'].parents[4]/'source-bundle/data/project-input.json'
    if defect=='ground':case['project']['surfaces']['ground'].append(3)
    elif defect=='price':case['project']['price_catalog']['currency']='EUR'
    elif defect=='setting':case['project']['settings']['max_pm_outlets']=7
    elif defect=='demand':write(case['fixed_directory']/'buildings.json',{'B1':{'units':9,'pm_code':'PM1'}})
    elif defect=='typed':write(case['fixed_directory']/'buildings.json',{'B1':{'units':8.0,'pm_code':'PM1'}})
    else:
        path=case['source_job']/'assignment-variants/BASELINE/districts/PM_1/solve/replays/COST/candidate-1/design-records.json'
        value=read(path);value['planned_upstream_contract']=None if defect=='null_contract'else{}
        write(path,value)
    write(current,case['project'])
    with pytest.raises(ValueError):call(case)


@pytest.mark.parametrize('defect',['missing_goal','wrong_runtime','stale_nonce','partial_check',
    'well_called','guard_missing','functions_not_restored','fixed_not_checked'])
def test_current_validation_report_must_cover_every_accepted_goal_and_exact_runtime(tmp_path,monkeypatch,defect):
    case=proposal_case(tmp_path);fake_revalidation(monkeypatch,case,defect)
    with pytest.raises(ValueError):call(case)


def test_proposal_receipt_detects_source_and_current_runtime_changes(tmp_path,monkeypatch):
    case=proposal_case(tmp_path);fake_revalidation(monkeypatch,case);result=call(case)
    (case['runtime_root']/'multisource_runtime/eja_solver.py').write_text('# changed','utf8')
    with pytest.raises(ValueError,match='RUNTIME_CHANGED'):api().verify_proposals(result)


def test_proposal_inline_report_is_bound_to_pinned_actual_validation_file(tmp_path,monkeypatch):
    case=proposal_case(tmp_path);fake_revalidation(monkeypatch,case);result=call(case)
    result['current_engine_revalidation']['candidates'][0]['quote_recomputed']=False
    with pytest.raises(ValueError,match='VALIDATION'):api().verify_proposals(result)


def test_current_validation_cannot_write_inside_the_old_source_job(tmp_path,monkeypatch):
    case=proposal_case(tmp_path)
    write(case['source_job']/'source-bundle/data/project-input.json',case['project'])
    case['fixed_directory']=case['source_job']/'assignment-variants/BASELINE/districts/PM_1/fixed-inputs'
    called=fake_revalidation(monkeypatch,case)
    with pytest.raises(ValueError,match='CURRENT_INPUTS_MUST_BE_SEPARATE'):call(case)
    assert not called


def test_all_named_source_jobs_are_protected_before_fallback_selection(tmp_path,monkeypatch):
    for name in ('first','second'):(tmp_path/name).mkdir()
    case=proposal_case(tmp_path/'first');other=proposal_case(tmp_path/'second')
    write(case['source_job']/'source-bundle/data/project-input.json',case['project'])
    case['fixed_directory']=case['source_job']/'assignment-variants/BASELINE/districts/PM_1/fixed-inputs'
    called=fake_revalidation(monkeypatch,case)
    kwargs={k:v for k,v in case.items()if k!='source_job'}
    with pytest.raises(ValueError,match='CURRENT_INPUTS_MUST_BE_SEPARATE'):
        api().find_proposals_from_sources([other['source_job'],case['source_job']],**kwargs)
    assert not called


def test_only_the_reviewed_whole_service_zone_policy_can_change(tmp_path,monkeypatch):
    case=proposal_case(tmp_path);fake_revalidation(monkeypatch,case)
    case['project']['settings']['service_zone_policy']='CONTIGUOUS_CLOSED_REGION'
    write(case['fixed_directory'].parents[4]/'source-bundle/data/project-input.json',case['project'])
    result=call(case)
    assert result['status']=='DOWNSTREAM_PROPOSALS_REVALIDATED_CURRENT_ENGINE'
    assert 'service_zone_policy'in result['source_settings_exemption']
    import generic_district_reuse as reuse
    with pytest.raises(ValueError):reuse.find_reusable_district(**case)


@pytest.mark.parametrize('value',[None,False,'FILL_ALL','OWNED'])
def test_zone_policy_exemption_rejects_unknown_or_untyped_values(value):
    project=dict(settings=dict(service_zone_policy=value))
    with pytest.raises(ValueError,match='SERVICE_ZONE_POLICY'):api()._normalized_project(project)


def test_explicit_contiguous_zone_only_can_revalidate_a_source_with_no_nro(tmp_path,monkeypatch):
    case=setup_case(tmp_path);fake_revalidation(monkeypatch,case)
    case['project']['settings']['service_zone_policy']='CONTIGUOUS_CLOSED_REGION'
    write(case['fixed_directory'].parents[4]/'source-bundle/data/project-input.json',case['project'])
    result=call(case)
    assert result['status']=='DOWNSTREAM_PROPOSALS_REVALIDATED_CURRENT_ENGINE'
    assert result['upstream_feasible_claimed'] is False
    assert api().verify_proposals(result)


@pytest.mark.parametrize('policy',[None,'OWNED_ASSET_FOOTPRINT'])
def test_no_new_feature_does_not_authorize_proposal_migration(tmp_path,monkeypatch,policy):
    case=setup_case(tmp_path);fake_revalidation(monkeypatch,case)
    if policy:case['project']['settings']['service_zone_policy']=policy
    write(case['fixed_directory'].parents[4]/'source-bundle/data/project-input.json',case['project'])
    with pytest.raises(ValueError,match='EXPLICIT'):call(case)


def test_zone_only_intent_does_not_exempt_other_search_settings(tmp_path,monkeypatch):
    case=setup_case(tmp_path);fake_revalidation(monkeypatch,case)
    case['project']['settings'].update(service_zone_policy='CONTIGUOUS_CLOSED_REGION',search={'new_budget':100})
    write(case['fixed_directory'].parents[4]/'source-bundle/data/project-input.json',case['project'])
    with pytest.raises(ValueError,match='PROJECT_DEMAND_GROUND_OWNERSHIP_OR_PRICES_CHANGED'):call(case)


@pytest.mark.parametrize('policy,diagnostic',[
    ('CONTIGUOUS_CLOSED_REGION','CHILD_CLOSED_ZONE_POLICY_ACTIVE'),
    ('OWNED_ASSET_FOOTPRINT','CHILD_OWNED_ZONE_POLICY_ACTIVE'),
])
def test_new_whole_zone_dispatcher_must_be_dormant_in_old_children(tmp_path,monkeypatch,policy,diagnostic):
    case=proposal_case(tmp_path);fake_revalidation(monkeypatch,case)
    path=case['source_job']/'assignment-variants/BASELINE/districts/PM_1/solve/replays/COST/candidate-1/design-records.json'
    value=read(path);value['service_zone_design']={'policy':policy};write(path,value)
    with pytest.raises(ValueError,match=diagnostic):call(case)


def test_only_exact_reviewed_ast_insertions_can_be_normalized():
    before='def check(p):\n    return p\n'
    statement="if p.get('planned_upstream_contract') is not None:\n    validate(p)"
    after="def check(p):\n    if p.get('planned_upstream_contract') is not None:\n        validate(p)\n    return p\n"
    edits=[dict(function='check',statement=statement)]
    assert api()._only_reviewed_insertions(before,after,edits)
    assert not api()._only_reviewed_insertions(before,after.replace('return p','return {}'),edits)
    assert not api()._only_reviewed_insertions(before,after.replace('validate(p)','validate_other(p)'),edits)
    assert not api()._only_reviewed_insertions(before,after,edits+edits)


def test_semantic_hoist_requires_exact_unique_ordered_statement_and_expression_reversal():
    before='def check(geometry):\n    def validate(value):\n        return geometry.buffer(.001).covers(value)\n    return validate\n'
    after='def check(geometry):\n    prepared=geometry.buffer(.001)\n    def validate(value):\n        return prepared.covers(value)\n    return validate\n'
    operations=[dict(operation='remove_statement',function='check',statement='prepared=geometry.buffer(.001)'),
        dict(operation='replace_expression',function='check',current='prepared',previous='geometry.buffer(.001)')]
    assert api()._only_reviewed_transformations(before,after,operations)
    assert not api()._only_reviewed_transformations(before,after.replace('prepared.covers(value)','prepared.union(prepared).covers(value)'),operations)
    assert not api()._only_reviewed_transformations(before,after.replace('return validate','return None'),operations)
    assert not api()._only_reviewed_transformations(before,after,operations+operations)
    assert not api()._only_reviewed_transformations(before,after,[dict(operations[0],function='other'),operations[1]])
    assert not api()._only_reviewed_transformations(before,after,[dict(operation='ignore_function',function='check')])


def test_empty_roofs_signature_default_is_precisely_reversible_without_changing_default_quote_body():
    before='def canonical_line_union(lines):\n    return lines\n'
    after='def canonical_line_union(lines,*,building_roofs=()):\n    if building_roofs:\n        return guarded(lines,building_roofs)\n    return lines\n'
    operations=[dict(operation='remove_statement',function='canonical_line_union',statement='if building_roofs:\n    return guarded(lines,building_roofs)'),
        dict(operation='remove_kwonly_parameter',function='canonical_line_union',argument='building_roofs',default='()')]
    assert api()._only_reviewed_transformations(before,after,operations)
    assert not api()._only_reviewed_transformations(before,after.replace('return lines','return changed(lines)'),operations)
    assert not api()._only_reviewed_transformations(before,after.replace('building_roofs=()','building_roofs=None'),operations)
    assert not api()._only_reviewed_transformations(before,after.replace('building_roofs=()','building_roofs=activate()'),
        [operations[0],dict(operations[1],default='activate()')])
    assert not api()._only_reviewed_transformations(before,after.replace('building_roofs=()','building_roofs=[]'),
        [operations[0],dict(operations[1],default='[]')])


@pytest.mark.parametrize('relative,kind',[
    ('multisource_runtime/generic_candidate_constraints.py','EXACT_SEMANTIC_PREPARATION_REVERSE_AST_NO_PASS_CACHE'),
    ('cad2gis/design/contiguous_service_zones.py','EXACT_SEMANTIC_PREPARATION_REVERSE_AST_NO_PASS_CACHE'),
])
def test_semantic_preparation_registry_is_exact_pair_bound_and_never_default_byte_reuse(tmp_path,monkeypatch,relative,kind):
    import generic_district_reuse as reuse
    old=tmp_path/'old';new=tmp_path/'new';before='def check(x):\n    return x.buffer(.001)\n';after='def check(x):\n    prepared=x.buffer(.001)\n    return prepared\n'
    for root,text in((old,before),(new,after)):
        path=root/relative;path.parent.mkdir(parents=True);path.write_text(text,'utf8')
    pair=(sha(old/relative),sha(new/relative));operations=[dict(operation='remove_statement',function='check',statement='prepared=x.buffer(.001)'),
        dict(operation='replace_expression',function='check',current='prepared',previous='x.buffer(.001)')]
    monkeypatch.setattr(reuse,'REVIEWED_EQUIVALENT_PREPARATION_TRANSFORMS',{relative:{pair:operations}})
    result=api()._compare_runtimes(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)
    assert result['changed_modules'][relative]['kind']==kind
    assert relative not in reuse.ASSEMBLY_ONLY_FILES
    with pytest.raises(ValueError):reuse._runtime_comparison(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)
    (new/relative).write_text(after+'\n# unreviewed byte','utf8')
    with pytest.raises(ValueError):api()._compare_runtimes(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)


def test_default_roof_guard_transition_keeps_default_quote_callable_and_old_byte_gate_closed(tmp_path,monkeypatch):
    import generic_district_reuse as reuse
    relative='cad2gis/design/full_service_geometry.py';old=tmp_path/'old';new=tmp_path/'new'
    before='def canonical_line_union(lines):\n    return lines\n'
    after='def canonical_line_union(lines,*,building_roofs=()):\n    if building_roofs:\n        return guarded(lines,building_roofs)\n    return lines\n'
    for root,text in((old,before),(new,after)):
        path=root/relative;path.parent.mkdir(parents=True);path.write_text(text,'utf8')
    pair=(sha(old/relative),sha(new/relative));operations=[dict(operation='remove_statement',function='canonical_line_union',statement='if building_roofs:\n    return guarded(lines,building_roofs)'),
        dict(operation='remove_kwonly_parameter',function='canonical_line_union',argument='building_roofs',default='()')]
    monkeypatch.setattr(reuse,'REVIEWED_DEFAULT_ROOF_GUARD_TRANSFORMS',{relative:{pair:operations}})
    result=api()._compare_runtimes(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)
    assert result['changed_modules'][relative]['kind']=='EXACT_EMPTY_ROOFS_DEFAULT_PATH_REVERSE_AST_NONEMPTY_FRESH_GENERATION_REQUIRED'
    original={};current={};exec(before,original);exec(after,current)
    assert original['canonical_line_union']([1,2])==current['canonical_line_union']([1,2])
    assert relative not in reuse.ASSEMBLY_ONLY_FILES
    with pytest.raises(ValueError):reuse._runtime_comparison(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)


@pytest.mark.parametrize('relative',[
    'multisource_runtime/generic_upstream_package.py',
    'multisource_runtime/generic_upstream_downstream_proposals.py',
])
def test_existing_rc2_whole_feature_upgrade_requires_exact_release_and_unchanged_binding_functions(tmp_path,monkeypatch,relative):
    import generic_district_reuse as reuse
    old=tmp_path/'old';new=tmp_path/'new'
    bindings=('find_proposals_from_sources','verify_proposals','_require_contract_absent',
        '_validate_current_report','_normalized_project','_validate_intent','_only_reviewed_insertions')
    before='\n'.join('def '+name+'(value):\n    return value\n'for name in bindings)
    after=before+'\ndef fresh_whole_generation(value):\n    return value\n'
    for root,text in((old,before),(new,after)):
        path=root/relative;path.parent.mkdir(parents=True);path.write_text(text,'utf8')
    pair=(sha(old/relative),sha(new/relative))
    monkeypatch.setattr(reuse,'REVIEWED_UPSTREAM_WHOLE_MODULE_ADDITIONS',{relative:pair[1]})
    monkeypatch.setattr(reuse,'REVIEWED_WHOLE_FEATURE_RELEASES',{relative:{pair}})
    result=api()._compare_runtimes(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)
    assert result['changed_modules'][relative]['kind']=='EXACT_REVIEWED_EXISTING_WHOLE_FEATURE_RELEASE'
    with pytest.raises(ValueError):reuse._runtime_comparison(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)
    if relative.endswith('generic_upstream_downstream_proposals.py'):
        (new/relative).write_text(after.replace('def verify_proposals(value):\n    return value','def verify_proposals(value):\n    return True'),'utf8')
        changed=(pair[0],sha(new/relative));monkeypatch.setattr(reuse,'REVIEWED_UPSTREAM_WHOLE_MODULE_ADDITIONS',{relative:changed[1]})
        monkeypatch.setattr(reuse,'REVIEWED_WHOLE_FEATURE_RELEASES',{relative:{changed}})
        with pytest.raises(ValueError,match='BINDING_VALIDATION_CHANGED'):
            api()._compare_runtimes(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)


@pytest.mark.parametrize('relative',[
    'multisource_runtime/generic_upstream_contract.py',
    'multisource_runtime/generic_upstream_routing.py',
    'multisource_runtime/generic_upstream_package.py',
    'multisource_runtime/generic_upstream_downstream_proposals.py',
    'multisource_runtime/generic_replay_parallel.py',
    'cad2gis/design/contiguous_service_zones.py',
])
def test_registered_whole_feature_bytes_match_the_reviewed_current_sources(relative):
    import generic_district_reuse as reuse
    root=Path(__file__).parent
    path=(root/'engine_overrides'/Path(relative).name if relative.startswith('cad2gis/')
        else root/Path(relative).name)
    assert sha(path)==reuse.REVIEWED_UPSTREAM_WHOLE_MODULE_ADDITIONS[relative]
    assert relative not in reuse.ASSEMBLY_ONLY_FILES


def test_registered_pure_helper_definition_is_removed_only_as_one_exact_top_level_definition():
    before='def check(p):\n    return p\n'
    helper="def _sidecar(package):\n    if not package.get('fixed_indoor_contract'):\n        return None\n    return package['fixed_indoor_contract']\n"
    after=helper+'\n'+before
    edit=dict(function=None,definition_name='_sidecar',statement=helper)
    assert api()._only_reviewed_insertions(before,after,[edit])
    assert not api()._only_reviewed_insertions(before,after,[dict(function=None,statement=helper)])
    assert not api()._only_reviewed_insertions(before,after,[dict(edit,definition_name='another')])
    assert not api()._only_reviewed_insertions(before,after.replace('return None','return {}'),[edit])
    assert not api()._only_reviewed_insertions(before,helper+after,[edit])
    assert not api()._only_reviewed_insertions(before,after.replace('def check(p):','def check(p=None):'),[edit])
    nested='def check(p):\n'+''.join('    '+line+'\n' for line in helper.splitlines())+'    return p\n'
    assert not api()._only_reviewed_insertions(before,nested,[edit])


@pytest.mark.parametrize('helper',[
    'def _sidecar(p=activate()):\n    return p\n',
    'def _sidecar(*, p=activate()):\n    return p\n',
    'def _sidecar(p=None):\n    return p\n',
    '@activate\ndef _sidecar(p):\n    return p\n',
    'def _sidecar(p: activate()):\n    return p\n',
    'def _sidecar(p) -> activate():\n    return p\n',
    'async def _sidecar(p):\n    return p\n',
])
def test_helper_definition_registration_cannot_authorize_module_execution_side_effects(helper):
    before='def check(p):\n    return p\n'
    assert not api()._only_reviewed_insertions(before,helper+'\n'+before,
        [dict(function=None,definition_name='_sidecar',statement=helper)])


@pytest.mark.parametrize('declared',[None,{},dict(links=[])])
def test_pre_well_fixed_indoor_contract_must_be_absent_even_if_empty(declared):
    with pytest.raises(ValueError,match='CHILD_FIXED_INDOOR_CONTRACT_DECLARED'):
        api()._require_contract_absent(dict(fixed_indoor_contract=declared),pre_well=True)


def test_final_package_may_declare_indoor_contract_but_not_pre_well_network():
    value=dict(fixed_indoor_contract=dict(links=[dict(source_cable_code='SOURCE')]))
    api()._require_contract_absent(value)
    with pytest.raises(ValueError,match='CHILD_FIXED_INDOOR_CONTRACT_DECLARED'):
        api()._require_contract_absent(value,pre_well=True)


@pytest.mark.parametrize('container',[None,'physical_design'])
@pytest.mark.parametrize('declared',[None,{},dict(links=[])])
def test_fixed_indoor_physical_sidecar_must_be_absent_for_dormant_well_migration(container,declared):
    value=dict(fixed_indoor_sidecar=declared)
    if container:value={container:value}
    with pytest.raises(ValueError,match='CHILD_FIXED_INDOOR_SIDECAR_DECLARED'):
        api()._require_contract_absent(value)


@pytest.mark.parametrize('member',['network.json'])
def test_old_accepted_candidates_with_indoor_contract_cannot_use_dormant_migration(tmp_path,monkeypatch,member):
    case=proposal_case(tmp_path);called=fake_revalidation(monkeypatch,case)
    path=case['source_job']/('assignment-variants/BASELINE/districts/PM_1/solve/replays/COST/candidate-1/'+member)
    value=read(path);value['fixed_indoor_contract']={};write(path,value)
    with pytest.raises(ValueError,match='CHILD_FIXED_INDOOR_CONTRACT_DECLARED'):call(case)
    assert not called


def test_final_accepted_contract_is_currently_revalidated_without_inheriting_old_well_pass(tmp_path,monkeypatch):
    case=proposal_case(tmp_path);fake_revalidation(monkeypatch,case)
    path=case['source_job']/'assignment-variants/BASELINE/districts/PM_1/solve/replays/COST/candidate-1/design-records.json'
    value=read(path);value['fixed_indoor_contract']=dict(links=[dict(source_cable_code='SOURCE')]);write(path,value)
    result=call(case)
    assert result['current_engine_revalidation']['well_optimizer_execution_guard']['functions_restored']is True
    assert result['current_whole_project_well_review_required']is True


def test_readonly_well_sentinel_restores_every_function_after_success_and_exception():
    import generic_district_reuse as reuse
    modules={module:SimpleNamespace(**{name:(lambda:None)for name in names})for module,names in reuse.READ_ONLY_WELL_TARGETS.items()}
    original={(module,name):getattr(modules[module],name)for module,names in reuse.READ_ONLY_WELL_TARGETS.items()for name in names}
    solver=SimpleNamespace(module=modules.__getitem__)
    with reuse._read_only_well_sentinel(solver)as proof:pass
    assert proof['functions_restored']is True and proof['invocation_attempts']==0
    for (module,name),function in original.items():assert getattr(modules[module],name)is function
    with pytest.raises(RuntimeError,match='external failure'):
        with reuse._read_only_well_sentinel(solver):raise RuntimeError('external failure')
    for (module,name),function in original.items():assert getattr(modules[module],name)is function


@pytest.mark.parametrize('module,name',[
    ('goal_well_review','review_goal_wells'),('goal_well_review','_physical'),
    ('shared_well_optimization','optimize_shared_wells'),
    ('shared_well_optimization','package_from_shared_wells'),
    ('shared_well_optimization','immutable_indoor_sidecar'),
])
def test_readonly_well_sentinel_rejects_even_caught_attempts_and_restores(module,name):
    import generic_district_reuse as reuse
    modules={key:SimpleNamespace(**{slot:(lambda:None)for slot in names})for key,names in reuse.READ_ONLY_WELL_TARGETS.items()}
    original=getattr(modules[module],name)
    with pytest.raises(ValueError,match='WELL_OPTIMIZATION_EXECUTED'):
        with reuse._read_only_well_sentinel(SimpleNamespace(module=modules.__getitem__)):
            try:getattr(modules[module],name)()
            except ValueError:pass
    assert getattr(modules[module],name)is original


def test_proposal_revalidation_wrapper_enforces_sentinel_around_the_real_readonly_phase(tmp_path,monkeypatch):
    import sys
    import generic_district_reuse as reuse
    modules={module:SimpleNamespace(**{name:(lambda:None)for name in names})for module,names in reuse.READ_ONLY_WELL_TARGETS.items()}
    solver=SimpleNamespace(module=modules.__getitem__,engine=lambda child:None)
    monkeypatch.setitem(sys.modules,'eja_solver',solver)
    request=tmp_path/'request.json';write(request,{})
    def readonly(*args,**kwargs):
        modules['shared_well_optimization'].immutable_indoor_sidecar()
    monkeypatch.setattr(reuse,'_revalidate_district',readonly)
    with pytest.raises(ValueError,match='WELL_OPTIMIZATION_EXECUTED'):
        reuse.revalidate_district(request,tmp_path,require_downstream_proposal_contract=True)
    # The ordinary public entry point remains outside this feature's sentinel.
    assert reuse.revalidate_district(request,tmp_path)is None


@pytest.mark.parametrize('relative',[
    'cad2gis/design/goal_well_review.py','cad2gis/design/shared_well_optimization.py'])
def test_exact_reviewed_well_insertions_are_classified_as_phase_bound_not_final_package_dormant(tmp_path,monkeypatch,relative):
    import generic_district_reuse as reuse
    old=tmp_path/'old';new=tmp_path/'new'
    before='def check(p):\n    return p\n'
    helper='def _sidecar(p):\n    return p.get("fixed_indoor_contract")\n'
    inserted='sidecar = _sidecar(p)'
    after=helper+'\ndef check(p):\n    '+inserted+'\n    return p\n'
    for folder,source in((old,before),(new,after)):
        target=folder/relative;target.parent.mkdir(parents=True);target.write_text(source,'utf8')
    pair=(sha(old/relative),sha(new/relative))
    edits=[dict(function=None,definition_name='_sidecar',statement=helper),dict(function='check',statement=inserted)]
    monkeypatch.setattr(reuse,'REVIEWED_WELL_OPTIMIZER_INSERTIONS',{relative:{pair:edits}})
    result=api()._compare_runtimes(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)
    assert result['changed_modules'][relative]['kind']=='EXACT_REVIEWED_WELL_OPTIMIZER_INSERTIONS_READ_ONLY_CALLS_FORBIDDEN'
    assert result['current_whole_project_well_review_required']is True
    with pytest.raises(ValueError,match='REUSE_ROUTING_OR_CONSTRAINT_RUNTIME_CHANGED'):
        reuse._runtime_comparison(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)
    assert relative not in reuse.ASSEMBLY_ONLY_FILES


@pytest.mark.parametrize('defect',[None,'other_solver','wrong_hash','active_change'])
def test_runtime_changes_require_exact_module_pair_and_full_dormant_ast_proof(tmp_path,monkeypatch,defect):
    case=proposal_case(tmp_path);module=api();import generic_district_reuse as reuse
    old=tmp_path/'old-runtime';new=case['runtime_root'];relative='cad2gis/design/full_service_candidates.py'
    before='def check(p):\n    return p\n';statement="if p.get('planned_upstream_contract') is not None:\n    validate(p)"
    after="def check(p):\n    if p.get('planned_upstream_contract') is not None:\n        validate(p)\n    return p\n"
    for root,text in [(old,before),(new,after)]:
        path=root/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(text,'utf8')
    pair=(sha(old/relative),sha(new/relative))
    monkeypatch.setattr(reuse,'REVIEWED_UPSTREAM_DORMANT_INSERTIONS',{relative:{pair:[dict(function='check',statement=statement)]}})
    if defect=='other_solver':(new/'multisource_runtime/eja_solver.py').write_text('# physical change','utf8')
    elif defect=='wrong_hash':(new/relative).write_text(after+'\n# unreviewed byte','utf8')
    elif defect=='active_change':
        (new/relative).write_text(after.replace('return p','return {}'),'utf8')
        changed=(pair[0],sha(new/relative))
        monkeypatch.setattr(reuse,'REVIEWED_UPSTREAM_DORMANT_INSERTIONS',{relative:{changed:[dict(function='check',statement=statement)]}})
    if defect:
        with pytest.raises(ValueError):module._compare_runtimes(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)
    else:
        result=module._compare_runtimes(old,new,reuse._runtime_pins(old),reuse._runtime_pins(new),no_source_context=True)
        assert result['current_engine_revalidation_required'] is True


def test_unregistered_new_whole_module_is_rejected(tmp_path):
    case=proposal_case(tmp_path);root=case['runtime_root'];path=root/'multisource_runtime/generic_upstream_package.py'
    path.write_text('# new but not reviewed','utf8')
    import generic_district_reuse as reuse
    with pytest.raises(ValueError):api()._compare_runtimes(tmp_path/'old-runtime',root,
        reuse._runtime_pins(tmp_path/'old-runtime'),reuse._runtime_pins(root),no_source_context=True)


@pytest.mark.parametrize('altered',[False,True])
def test_added_whole_module_requires_reviewed_exact_sha(tmp_path,monkeypatch,altered):
    case=proposal_case(tmp_path);root=case['runtime_root'];relative='multisource_runtime/generic_upstream_package.py'
    path=root/relative;path.write_text("FORMAT='WHOLE_PROJECT_ONLY'\n",'utf8')
    import generic_district_reuse as reuse
    monkeypatch.setattr(reuse,'REVIEWED_UPSTREAM_WHOLE_MODULE_ADDITIONS',{relative:sha(path)})
    if altered:path.write_text("FORMAT='UNREVIEWED'\n",'utf8')
    args=(tmp_path/'old-runtime',root,reuse._runtime_pins(tmp_path/'old-runtime'),reuse._runtime_pins(root))
    if altered:
        with pytest.raises(ValueError):api()._compare_runtimes(*args,no_source_context=True)
    else:assert api()._compare_runtimes(*args,no_source_context=True)['current_engine_revalidation_required'] is True
