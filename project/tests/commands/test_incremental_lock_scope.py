"""Scoped native protections and explicit releases of unmaterialized stage locks."""


from cad2gis.commands.review import ReviewCommandProvider
from tests.commands.test_incremental_review import (
    execute,
    generated,
    locked_service,
    read_generation,
    request,
    service,
    stage_params,
)
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def test_stage_lock_cannot_be_released_by_generic_accept(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    params = stage_params(value, initial.execution_id, 'LOCK')
    execute(value, 'review.apply_stage_decision', params)
    denied = ReviewCommandProvider(service=value).preview(request(value, 'review.apply_stage_decision', {
        **params, 'decision': 'ACCEPT', 'reason': 'Generic acceptance is not explicit protection release',
    }))
    assert denied.status == 'FAILED'
    assert denied.error.details['reason'] == 'STAGE_LOCK_EXPLICIT_RELEASE_REQUIRED'


def test_unmaterialized_stage_lock_release_survives_restart_and_partial_generation(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    params = stage_params(value, initial.execution_id, 'LOCK')
    execute(value, 'review.apply_stage_decision', params)
    row = read_generation(value, initial.execution_id, candidate_uuid=params['candidate_uuid']).data['items'][0]
    assert row['lock_origin'] == 'STAGE_REVIEW'
    proof = row['persisted_lock_digest']
    release = {
        'generation_execution_id': str(initial.execution_id), 'candidate_uuid': params['candidate_uuid'],
        'lock_digest': proof, 'reason': 'Original owner releases all checkpoint occurrences',
        'apply_to_all_occurrences': True,
    }
    wrong = ReviewCommandProvider(service=value).preview(request(value, 'review.unlock_persisted', {
        **release, 'lock_digest': '0' * 64,
    }))
    assert wrong.status == 'FAILED' and wrong.error.details['reason'] == 'STAGE_LOCK_CHANGED'
    other = service(tmp_path, eja02_design, old=value, actor='another-designer')
    denied = ReviewCommandProvider(service=other).preview(request(other, 'review.unlock_persisted', release))
    assert denied.status == 'FAILED' and denied.error.details['reason'] == 'REVIEW_LOCK_OWNER_CONFLICT'
    value = service(tmp_path, eja02_design, old=value)
    result, _, _ = execute(value, 'review.unlock_persisted', release)
    assert result.data['released_lock_digest'] == proof
    assert result.data['requires_revalidation'] is True
    row = read_generation(value, initial.execution_id, candidate_uuid=params['candidate_uuid']).data['items'][0]
    assert row['persisted_lock_digest'] is None
    next_result, execution, _ = execute(value, 'design.regenerate_affected', {
        'base_execution_id': str(initial.execution_id), 'changed_stages': ['CARRIER_ROUTING'],
        'output_name': 'released_partial', 'reason': 'Released locks must not return from the checkpoint',
    })
    assert next_result.data['executed_stages'] == ['CARRIER_ROUTING', 'CABLE_CAPACITY', 'FINAL_REVIEW']
    for option in value.generated_workspace(execution.execution_id).options:
        assert params['candidate_uuid'] not in option.scenario.metadata.get('staged_manual_locks', {})
        assert not option.scenario.metadata.get('staged_manual_locks')
    execute(value, 'review.apply_stage_decision', params)
    relocked = read_generation(value, initial.execution_id, candidate_uuid=params['candidate_uuid']).data['items'][0]
    assert relocked['persisted_lock_digest'] != proof
    stale = ReviewCommandProvider(service=value).preview(request(value, 'review.unlock_persisted', release))
    assert stale.status == 'FAILED' and stale.error.details['reason'] == 'STAGE_LOCK_CHANGED'


def test_one_option_persisted_lock_is_not_broadened_to_all_generated_options(tmp_path, eja02_design):
    value, _, option_key, candidate, _ = locked_service(tmp_path, eja02_design)
    _, execution, _ = execute(value, 'design.regenerate_working_copy', {
        'output_name': 'scoped_locked_copy', 'reason': 'Preserve exact persisted option scope',
    })
    workspace = value.generated_workspace(execution.execution_id)
    for option in workspace.options:
        assert (candidate in option.scenario.metadata.get('staged_manual_locks', {})) == (option.option_key == option_key)


def test_repeated_needs_information_cannot_rewrite_original_missing_facts(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    params = stage_params(value, initial.execution_id, 'NEEDS_INFORMATION',
                          missing_information=['Duct capacity inspection'], responsible_role='SITE_ENGINEER')
    first, _, _ = execute(value, 'review.apply_stage_decision', params)
    changed = ReviewCommandProvider(service=value).preview(request(value, 'review.apply_stage_decision', {
        **params, 'missing_information': ['Unrelated missing data'],
    }))
    assert changed.status == 'FAILED' and changed.error.details['reason'] == 'STAGE_INFORMATION_INTENT_CHANGED'
    output = read_generation(value, initial.execution_id, candidate_uuid=params['candidate_uuid'])
    row = output.data['items'][0]
    assert row['missing_information'] == params['missing_information']
    assert row['stage_decision'] == first.data['stage_decision']


def test_one_option_working_candidate_lock_keeps_scope_and_original_proof(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    execute(value, 'project.migrate_review', {})
    result, _ = eja02_design
    run = next(x for x in result.native_result.common_stage_runs if x.stage.value == 'PBO_PLANNING')
    option_key = value._native().options()[0]
    candidate = next(x.candidate_id for x in value._native().scenario(option_key).candidate_objects
                     if x.candidate_id in run.candidate_ids)
    key = str(value.bindings.resolve('candidate', candidate, scope=option_key))
    execute(value, 'review.set_manual_lock', {'object_uuids': [key], 'locked': True, 'reason': 'Keep only this option placement'})
    proof = value.read_snapshot().source_binding['working_state']['locks'][key]
    _, execution, _ = execute(value, 'design.regenerate_working_copy', {
        'output_name': 'working_scoped_copy', 'reason': 'Preserve exact working candidate protection',
    })
    workspace = value.generated_workspace(execution.execution_id)
    for option in workspace.options:
        locks = option.scenario.metadata.get('staged_manual_locks', {})
        assert (candidate in locks) == (option.option_key == option_key)
        if candidate in locks:
            assert locks[candidate]['working_lock_source']['lock'] == proof


def test_materialized_stage_lock_cannot_be_released_through_an_older_source(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    params = stage_params(value, initial.execution_id, 'LOCK')
    execute(value, 'review.apply_stage_decision', params)
    row = read_generation(value, initial.execution_id, candidate_uuid=params['candidate_uuid']).data['items'][0]
    proof = row['persisted_lock_digest']
    execute(value, 'design.regenerate_affected', {
        'base_execution_id': str(initial.execution_id), 'changed_stages': ['CARRIER_ROUTING'],
        'output_name': 'materialized_stage_lock', 'reason': 'Persist the approved stage protection',
    })
    result = ReviewCommandProvider(service=value).preview(request(value, 'review.unlock_persisted', {
        'generation_execution_id': str(initial.execution_id), 'candidate_uuid': params['candidate_uuid'],
        'lock_digest': proof, 'apply_to_all_occurrences': True,
        'reason': 'Older source must not bypass a now-materialized protection',
    }))
    assert result.status == 'FAILED' and result.error.details['reason'] == 'STAGE_MATERIALIZED_LOCK_RELEASE_ADAPTER_REQUIRED'


def test_new_shared_stage_lock_does_not_overwrite_an_independent_native_origin(tmp_path, eja02_design):
    value, _, option_key, candidate, _ = locked_service(tmp_path, eja02_design)
    _, initial, _ = execute(value, 'design.regenerate_working_copy', {
        'output_name': 'independent_native_source', 'reason': 'Keep original single-option protection',
    })
    source = value._generation_source(initial.execution_id)
    candidate_uuid = source.binding['candidate_identity_map'][option_key][candidate]['candidate_uuid']
    output = read_generation(value, initial.execution_id, option_key=option_key,
                             candidate_uuid=candidate_uuid, stage='PBO_PLANNING', limit=1)
    assert output.page.total == len(output.data['items']) == 1
    row = output.data['items'][0]
    assert row['native_candidate_id'] == candidate
    params = {
        'generation_execution_id': str(initial.execution_id), 'candidate_uuid': row['candidate_uuid'],
        'stage_run_id': next(x['stage_run_id'] for x in row['stage_runs'] if x['stage'] == 'PBO_PLANNING'),
        'decision': 'LOCK', 'reason': 'Separate global origin must not replace the native origin',
        'apply_to_all_occurrences': True,
    }
    result = ReviewCommandProvider(service=value).preview(request(value, 'review.apply_stage_decision', params))
    assert result.status == 'FAILED' and result.error.details['reason'] == 'STAGE_NATIVE_LOCK_SCOPE_ADAPTER_REQUIRED'
