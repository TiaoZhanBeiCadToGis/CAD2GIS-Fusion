"""Migrate downstream proposals for explicit new upstream or closed-zone work.

This does not authorize legacy byte-reuse, accept an upstream design, or inherit
any old global winner. All accepted old child candidates are revalidated by the
current engine before new whole-network resource and geometry replay.
"""
from copy import deepcopy
import ast
from pathlib import Path

import generic_district_reuse as reuse

STATUS='DOWNSTREAM_PROPOSALS_REVALIDATED_CURRENT_ENGINE'
_DORMANT_CORE_MODULES={
    'cad2gis/design/full_service_plan.py',
    'cad2gis/design/full_service_candidates.py',
    'cad2gis/design/design_service_zones.py',
}
_WELL_OPTIMIZER_MODULES={
    'cad2gis/design/goal_well_review.py',
    'cad2gis/design/shared_well_optimization.py',
}
_EQUIVALENT_PREPARATION_MODULES={
    'multisource_runtime/generic_candidate_constraints.py',
    'cad2gis/design/contiguous_service_zones.py',
}
_DEFAULT_ROOF_GUARD_MODULE='cad2gis/design/full_service_geometry.py'
_WHOLE_ONLY_MODULES={
    'multisource_runtime/generic_upstream_contract.py',
    'multisource_runtime/generic_upstream_routing.py',
    'multisource_runtime/generic_upstream_package.py',
    'multisource_runtime/generic_upstream_downstream_proposals.py',
    'cad2gis/design/contiguous_service_zones.py',
    'multisource_runtime/generic_replay_parallel.py',
}
_EXISTING_WHOLE_RELEASE_MODULES={
    'multisource_runtime/generic_upstream_package.py',
    'multisource_runtime/generic_upstream_downstream_proposals.py',
}
_BINDING_FUNCTIONS=('find_proposals_from_sources','verify_proposals','_require_contract_absent',
    '_validate_current_report','_normalized_project','_validate_intent','_only_reviewed_insertions')


def _validate_intent(project):
    from generic_upstream_contract import resolve_upstream_plan
    plan=resolve_upstream_plan(project)
    closed=project.get('settings',{}).get('service_zone_policy')=='CONTIGUOUS_CLOSED_REGION'
    if plan.get('enabled')is not True and not closed:
        raise ValueError('PROPOSAL_EXPLICIT_WHOLE_NETWORK_FEATURE_REQUIRED')
    return plan


def _normalized_project(value):
    value=deepcopy(value)
    settings=value.setdefault('settings',{})
    if type(settings.get('plan_nro_upstream',False))is not bool:
        raise ValueError('PROPOSAL_UPSTREAM_INTENT_MUST_BE_BOOLEAN')
    zone_policy=settings.get('service_zone_policy','OWNED_ASSET_FOOTPRINT')
    if type(zone_policy)is not str or zone_policy not in {'OWNED_ASSET_FOOTPRINT','CONTIGUOUS_CLOSED_REGION'}:
        raise ValueError('PROPOSAL_UNSUPPORTED_SERVICE_ZONE_POLICY')
    # These exact keys are consumed only by the new whole-project phase. All
    # demand, ground, root-assignment, price and search settings remain bound.
    settings.pop('plan_nro_upstream',None)
    settings.pop('pm_nro_assignments',None)
    settings.pop('service_zone_policy',None)
    return reuse._project_without_context_setting(value)


def _require_contract_absent(value,*,pre_well=False):
    # Even a declared None/empty contract is not the legacy downstream shape.
    if isinstance(value,dict)and 'planned_upstream_contract'in value:
        raise ValueError('PROPOSAL_CHILD_UPSTREAM_CONTRACT_DECLARED')
    if pre_well and isinstance(value,dict)and 'fixed_indoor_contract'in value:
        raise ValueError('PROPOSAL_CHILD_FIXED_INDOOR_CONTRACT_DECLARED')
    if isinstance(value,dict):
        physical=value.get('physical_design',{})
        if 'fixed_indoor_sidecar'in value or isinstance(physical,dict)and 'fixed_indoor_sidecar'in physical:
            raise ValueError('PROPOSAL_CHILD_FIXED_INDOOR_SIDECAR_DECLARED')
    zone=value.get('service_zone_design')if isinstance(value,dict)else None
    if isinstance(zone,dict)and zone.get('policy')=='CONTIGUOUS_CLOSED_REGION':
        raise ValueError('PROPOSAL_CHILD_CLOSED_ZONE_POLICY_ACTIVE')
    if isinstance(zone,dict)and zone.get('policy')=='OWNED_ASSET_FOOTPRINT':
        raise ValueError('PROPOSAL_CHILD_OWNED_ZONE_POLICY_ACTIVE')


def _only_reviewed_insertions(before,after,edits):
    """Remove exact reviewed statements, then compare the complete module AST."""
    previous=ast.parse(before);current=ast.parse(after);seen=set()
    for edit in edits:
        function=edit.get('function');parsed=ast.parse(edit['statement']).body
        if len(parsed)!=1:return False
        expected=ast.dump(parsed[0],include_attributes=False);key=(function,expected)
        if key in seen:return False
        seen.add(key)
        if 'definition_name'in edit:
            helper=parsed[0]
            if (function is not None or not isinstance(helper,ast.FunctionDef)or
                edit['definition_name']!=helper.name or helper.decorator_list or
                helper.returns is not None or helper.args.defaults or
                any(value is not None for value in helper.args.kw_defaults)or
                getattr(helper,'type_params',[])):
                return False
            arguments=[*helper.args.posonlyargs,*helper.args.args,*helper.args.kwonlyargs,
                *([helper.args.vararg]if helper.args.vararg else []),
                *([helper.args.kwarg]if helper.args.kwarg else [])]
            if any(argument.annotation is not None for argument in arguments):return False
            # Definitions may only be removed from module scope, exactly once.
            # Their entire body/signature is registered; no nested definition
            # or module-executed default/decorator/annotation is exempted.
            matches=[node for node in current.body if ast.dump(node,include_attributes=False)==expected]
            if len(matches)!=1:return False
            current.body.remove(matches[0])
            continue
        if function is None:
            if not isinstance(parsed[0],(ast.Import,ast.ImportFrom)):return False
            scopes=[current]
        else:
            scopes=[node for node in current.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))and node.name==function]
        if len(scopes)!=1:return False
        count=0
        class Remove(ast.NodeTransformer):
            def visit(self,node):
                nonlocal count
                if isinstance(node,ast.stmt)and ast.dump(node,include_attributes=False)==expected:
                    count+=1
                    return None
                return super().visit(node)
        scope=scopes[0]
        # Visit its statements without allowing an edit to delete the function
        # wrapper, its signature, decorators, defaults, or any sibling function.
        scope.body=[result for node in scope.body if (result:=Remove().visit(node))is not None]
        if count!=1:return False
    return bool(edits)and ast.dump(previous,include_attributes=False)==ast.dump(current,include_attributes=False)


def _only_reviewed_transformations(before,after,operations):
    """Reverse exact, ordered edits and require the complete previous AST.

    This proves a registered transformation only. It never declares a package
    feasible, changes the ordinary byte gate, or supplies a generic exemption.
    """
    previous=ast.parse(before);current=ast.parse(after);seen=set()
    for operation in operations:
        kind=operation.get('operation');function=operation.get('function')
        fields={'operation','function'}
        if kind=='remove_statement':fields|={'statement','definition_name'}
        elif kind=='replace_expression':fields|={'current','previous'}
        elif kind=='remove_kwonly_parameter':fields|={'argument','default'}
        else:return False
        if set(operation)-fields:return False
        if function is None:scopes=[current]
        else:scopes=[node for node in current.body if isinstance(node,ast.FunctionDef)and node.name==function]
        if len(scopes)!=1:return False
        scope=scopes[0]
        if kind=='remove_statement':
            parsed=ast.parse(operation['statement']).body
            if len(parsed)!=1:return False
            expected=ast.dump(parsed[0],include_attributes=False);key=(kind,function,expected)
            if key in seen:return False
            seen.add(key);prior=ast.unparse(current);count=0
            class Remove(ast.NodeTransformer):
                def visit(self,node):
                    nonlocal count
                    if isinstance(node,ast.stmt)and ast.dump(node,include_attributes=False)==expected:
                        count+=1;return None
                    return super().visit(node)
            scope.body=[result for node in scope.body if(result:=Remove().visit(node))is not None]
            edit={k:v for k,v in operation.items()if k!='operation'}
            # Reuse the original strict removal policy, including pure unique
            # module helper definitions and named-function body boundaries.
            if count!=1 or not _only_reviewed_insertions(ast.unparse(current),prior,[edit]):return False
        elif kind=='replace_expression':
            if function is None:return False
            expected=ast.dump(ast.parse(operation['current'],mode='eval').body,include_attributes=False)
            replacement=ast.parse(operation['previous'],mode='eval').body
            key=(kind,function,expected,ast.dump(replacement,include_attributes=False))
            if key in seen or expected==key[-1]:return False
            seen.add(key);count=0
            class Replace(ast.NodeTransformer):
                def visit(self,node):
                    nonlocal count
                    if isinstance(node,ast.expr)and ast.dump(node,include_attributes=False)==expected:
                        count+=1;return deepcopy(replacement)
                    return super().visit(node)
            scope.body=[Replace().visit(node)for node in scope.body]
            if count!=1:return False
        else:
            # Only the explicitly reviewed immutable empty-roofs default may
            # be removed. No positional/default/decorator effects are ignored.
            if function is None or operation['argument']!='building_roofs':return False
            empty=ast.parse('()',mode='eval').body
            if ast.dump(ast.parse(operation['default'],mode='eval').body,include_attributes=False)!=ast.dump(empty,include_attributes=False):return False
            matches=[i for i,arg in enumerate(scope.args.kwonlyargs)if arg.arg=='building_roofs']
            key=(kind,function,'building_roofs')
            if key in seen or len(matches)!=1:return False
            seen.add(key);index=matches[0];argument=scope.args.kwonlyargs[index];default=scope.args.kw_defaults[index]
            if argument.annotation is not None or default is None or ast.dump(default,include_attributes=False)!=ast.dump(empty,include_attributes=False):return False
            scope.args.kwonlyargs.pop(index);scope.args.kw_defaults.pop(index)
    return bool(operations)and ast.dump(previous,include_attributes=False)==ast.dump(current,include_attributes=False)


def _same_binding_validation_functions(before,after):
    previous=ast.parse(before);current=ast.parse(after)
    for name in _BINDING_FUNCTIONS:
        old=[node for node in previous.body if isinstance(node,ast.FunctionDef)and node.name==name]
        new=[node for node in current.body if isinstance(node,ast.FunctionDef)and node.name==name]
        if len(old)!=1 or len(new)!=1 or ast.dump(old[0],include_attributes=False)!=ast.dump(new[0],include_attributes=False):return False
    return True


def _compare_runtimes(old,new,oldcode,newcode,*,no_source_context):
    old=Path(old);new=Path(new)
    changed={key for key in set(oldcode)|set(newcode)if oldcode.get(key)!=newcode.get(key)}
    reviewed={}
    for relative in sorted(changed):
        pair=(oldcode.get(relative),newcode.get(relative))
        before=old/relative;after=new/relative
        if relative in _EQUIVALENT_PREPARATION_MODULES|{_DEFAULT_ROOF_GUARD_MODULE}:
            registry=(reuse.REVIEWED_DEFAULT_ROOF_GUARD_TRANSFORMS if relative==_DEFAULT_ROOF_GUARD_MODULE
                else reuse.REVIEWED_EQUIVALENT_PREPARATION_TRANSFORMS)
            operations=registry.get(relative,{}).get(pair)
            if operations is not None:
                if not before.is_file()or not after.is_file()or reuse.sha(before)!=pair[0]or reuse.sha(after)!=pair[1]:
                    raise ValueError('PROPOSAL_REVIEWED_RUNTIME_BYTES_CHANGED')
                if not _only_reviewed_transformations(before.read_text('utf-8-sig'),after.read_text('utf-8-sig'),operations):
                    raise ValueError('PROPOSAL_EXACT_REVERSE_AST_CHANGED')
                kind=('EXACT_EMPTY_ROOFS_DEFAULT_PATH_REVERSE_AST_NONEMPTY_FRESH_GENERATION_REQUIRED'
                    if relative==_DEFAULT_ROOF_GUARD_MODULE else 'EXACT_SEMANTIC_PREPARATION_REVERSE_AST_NO_PASS_CACHE')
                reviewed[relative]=dict(old_sha256=pair[0],new_sha256=pair[1],kind=kind,
                    full_module_ast_equal_after_exact_reviewed_reverse=True,current_actual_validation_required=True)
        if relative in reviewed:continue
        if relative in _DORMANT_CORE_MODULES|_WELL_OPTIMIZER_MODULES:
            registry=(reuse.REVIEWED_WELL_OPTIMIZER_INSERTIONS if relative in _WELL_OPTIMIZER_MODULES
                else reuse.REVIEWED_UPSTREAM_DORMANT_INSERTIONS)
            edits=registry.get(relative,{}).get(pair)
            if edits is None:continue
            if not before.is_file()or not after.is_file()or reuse.sha(before)!=pair[0]or reuse.sha(after)!=pair[1]:
                raise ValueError('PROPOSAL_REVIEWED_RUNTIME_BYTES_CHANGED')
            if not _only_reviewed_insertions(before.read_text('utf-8-sig'),after.read_text('utf-8-sig'),edits):
                raise ValueError('PROPOSAL_DORMANT_UPSTREAM_AST_CHANGED')
            kind=('EXACT_REVIEWED_WELL_OPTIMIZER_INSERTIONS_READ_ONLY_CALLS_FORBIDDEN'
                if relative in _WELL_OPTIMIZER_MODULES else 'EXACT_DORMANT_UPSTREAM_INSERTIONS')
            reviewed[relative]=dict(old_sha256=pair[0],new_sha256=pair[1],kind=kind,
                full_module_ast_equal_after_exact_reviewed_insertions_removed=True)
        elif relative in _WHOLE_ONLY_MODULES:
            expected=reuse.REVIEWED_UPSTREAM_WHOLE_MODULE_ADDITIONS.get(relative)
            if expected is None or pair[1]!=expected:continue
            if pair[0]is not None:
                if relative not in _EXISTING_WHOLE_RELEASE_MODULES or pair not in reuse.REVIEWED_WHOLE_FEATURE_RELEASES.get(relative,set()):continue
                if not before.is_file()or not after.is_file()or reuse.sha(before)!=pair[0]or reuse.sha(after)!=pair[1]:
                    raise ValueError('PROPOSAL_WHOLE_FEATURE_RELEASE_BYTES_CHANGED')
                binding_unchanged=None
                if relative.endswith('/generic_upstream_downstream_proposals.py'):
                    binding_unchanged=_same_binding_validation_functions(before.read_text('utf-8-sig'),after.read_text('utf-8-sig'))
                    if not binding_unchanged:raise ValueError('PROPOSAL_BINDING_VALIDATION_CHANGED')
                reviewed[relative]=dict(old_sha256=pair[0],new_sha256=pair[1],
                    kind='EXACT_REVIEWED_EXISTING_WHOLE_FEATURE_RELEASE',
                    binding_validation_functions_ast_unchanged=binding_unchanged,
                    planned_upstream_contract_absence_required=True,current_full_revalidation_required=True)
                continue
            if before.exists()or not after.is_file()or reuse.sha(after)!=expected:
                raise ValueError('PROPOSAL_WHOLE_ONLY_MODULE_BYTES_CHANGED')
            reviewed[relative]=dict(old_sha256=None,new_sha256=expected,kind='EXACT_NEW_WHOLE_PROJECT_ONLY_MODULE')
    # Preserve the original exact zone-release and dormant namespace checks.
    # All remaining geometry, routing, capacity, price and configuration bytes
    # must still pass that original gate; no ASSEMBLY exclusion is added.
    legacy=reuse._runtime_comparison(old,new,
        {k:v for k,v in oldcode.items()if k not in reviewed},
        {k:v for k,v in newcode.items()if k not in reviewed},no_source_context=no_source_context)
    for relative in changed-set(reviewed):
        reviewed[relative]=dict(old_sha256=oldcode.get(relative),new_sha256=newcode.get(relative),
            kind='ORIGINAL_EXACT_REVIEWED_COMPATIBILITY',original_gate=legacy)
    return dict(status='EXPLICIT_UPSTREAM_DOWNSTREAM_PROPOSAL_MIGRATION',changed_modules=reviewed,
        original_runtime_comparison=legacy,current_engine_revalidation_required=True,
        full_project_replay_required=True,upstream_contract_absent_in_all_child_inputs_and_packages=True,
        closed_zone_policy_absent_in_all_child_inputs_and_packages=True,
        owned_zone_policy_absent_in_all_child_inputs_and_packages=True,
        pre_well_inputs_and_networks_have_no_fixed_indoor_contract=True,
        final_fixed_indoor_contract_requires_current_revalidation=True,
        read_only_well_optimizer_execution_forbidden=True,current_whole_project_well_review_required=True,
        all_unregistered_runtime_differences_rejected=True,
        current_geometry_capacity_fixed_source_and_quote_revalidation_required=True)


def _validate_current_report(report,request_path,runtime_root,newcode,accepted_records,nonce):
    if (report.get('status')!='PASS'or report.get('validation_nonce')!=nonce or
        Path(report.get('runtime_root','')).resolve()!=Path(runtime_root).resolve()or
        Path(report.get('request_path','')).resolve()!=Path(request_path).resolve()or
        report.get('current_runtime_physical_sha256')!=reuse._digest(newcode)or
        report.get('source_job_modified')is not False or report.get('full_project_replay_required')is not True):
        raise ValueError('PROPOSAL_CURRENT_VALIDATION_NOT_BOUND')
    guard=report.get('well_optimizer_execution_guard',{})
    targets=[module+'.'+name for module,names in reuse.READ_ONLY_WELL_TARGETS.items()for name in names]
    if (guard.get('status')!='PASS'or type(guard.get('invocation_attempts'))is not int or
        guard['invocation_attempts']!=0 or guard.get('functions_restored')is not True or guard.get('targets')!=targets):
        raise ValueError('PROPOSAL_READ_ONLY_WELL_EXECUTION_NOT_PROVEN')
    rows=report.get('candidates',[]);actual=[(r.get('mode'),r.get('candidate'))for r in rows]
    if len(actual)!=len(set(actual))or set(actual)!=set(accepted_records):
        raise ValueError('PROPOSAL_CURRENT_VALIDATION_CANDIDATE_COVERAGE')
    fields=['quote_recomputed','tree_ground_and_roads_rechecked','source_fixed_points_rechecked',
        'frozen_network_building_contract_rechecked','upstream_contract_absent','fixed_indoor_contract_rechecked',
        'old_candidate_is_not_final_global_candidate']
    if any(row.get('status')!='PASS'or any(row.get(key)is not True for key in fields)for row in rows):
        raise ValueError('PROPOSAL_CURRENT_ENGINEERING_REVALIDATION_REQUIRED')


def find_proposals_from_sources(sources,*,project,fixed_directory,root_code,assignment_id,runtime_root):
    """Return real old child requests only after every current-engine check."""
    _validate_intent(project)
    receipt=reuse.find_reusable_district_from_sources(sources,project=project,fixed_directory=fixed_directory,
        root_code=root_code,assignment_id=assignment_id,runtime_root=runtime_root,_upstream_proposal=True)
    if receipt.get('status')!=STATUS or receipt.get('current_engine_revalidation',{}).get('status')!='PASS':
        raise ValueError('PROPOSAL_CURRENT_ENGINE_REVALIDATION_REQUIRED')
    receipt.update(new_full_network_replay_required=True,upstream_feasible_claimed=False,
        prior_global_winner_inherited=False,runtime_root=str(Path(runtime_root).resolve()),
        current_whole_project_well_review_required=True,
        source_settings_exemption=['plan_nro_upstream','pm_nro_assignments','service_zone_policy'],
        source_fact_or_ground_or_capacity_or_price_exemption=False)
    verify_proposals(receipt)
    return receipt


def verify_proposals(receipt):
    if (receipt.get('status')!=STATUS or receipt.get('new_full_network_replay_required')is not True or
        receipt.get('current_whole_project_well_review_required')is not True or
        receipt.get('upstream_feasible_claimed')is not False or receipt.get('prior_global_winner_inherited')is not False or
        receipt.get('current_engine_revalidation',{}).get('status')!='PASS'):
        raise ValueError('DOWNSTREAM_PROPOSAL_RECEIPT_REQUIRED')
    # Reuse the original artifact pin checker without changing its accepted
    # public status or pretending this receipt passed the legacy byte gate.
    reuse.verify_receipt(dict(receipt,status='REUSABLE_DOWNSTREAM_ONLY'))
    runtime=reuse._runtime_pins(receipt['runtime_root'])
    if reuse._digest(runtime)!=receipt.get('new_constraint_runtime_sha256'):
        raise ValueError('PROPOSAL_CURRENT_RUNTIME_CHANGED')
    validation_file=receipt.get('current_engine_revalidation_file')
    if validation_file not in receipt['files_sha256']:
        raise ValueError('PROPOSAL_VALIDATION_FILE_NOT_PINNED')
    report=reuse.read(validation_file)
    if reuse._digest(report)!=reuse._digest(receipt['current_engine_revalidation']):
        raise ValueError('PROPOSAL_INLINE_VALIDATION_CHANGED')
    request=reuse.read(receipt['request_path']);records=[]
    for mode in ('COST','LENGTH'):
        ledger=reuse.read(Path(request['output_directory'])/'replays'/mode/'ledger.json')
        rows=[row for row in ledger if row.get('status')=='PASS']
        if len(rows)!=receipt['accepted_replays'].get(mode):raise ValueError('PROPOSAL_ACCEPTED_CANDIDATE_COVERAGE_CHANGED')
        records.extend((mode,row['candidate'])for row in rows)
    _validate_current_report(report,receipt['request_path'],receipt['runtime_root'],runtime,records,receipt.get('validation_nonce'))
    return True
