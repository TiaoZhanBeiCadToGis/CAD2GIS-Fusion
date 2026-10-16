"""Sealed sources and pure checkpoint reads remain exact across restart."""

from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.design.engineering_workspace_review import EngineeringReviewSession
from tests.commands.test_incremental_review import (
    approve,
    execute,
    generated,
    read_generation,
    request,
    service,
    stage_params,
)
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def test_read_and_approved_generation_restart_do_not_execute_algorithms(tmp_path, eja02_design, monkeypatch):
    value = service(tmp_path, eja02_design)
    execute(value, 'project.migrate_review', {})
    intent, _preview = approve(value, 'design.regenerate_working_copy', {
        'output_name': 'restart_copy', 'reason': 'The approved persisted checkpoint is the executable basis',
    })
    reopened = service(tmp_path, eja02_design, old=value)
    def forbid(*args, **kwargs):
        raise AssertionError('Approved checkpoint operation executed an algorithm')
    monkeypatch.setattr('cad2gis.design.staged_generation._generate_staged', forbid)
    result = reopened.execute(intent)
    assert result.status == 'SUCCEEDED', result.to_record()
    assert reopened.execute(intent) == result
    output = read_generation(reopened, intent.execution_id, limit=1)
    assert output.data['checkpoint_digest'] == result.data['checkpoint_digest']
    assert output.data['is_current_business_input'] is True


def test_stage_source_review_drift_at_receipt_boundary_does_not_commit_overlay(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    params = stage_params(value, initial.execution_id, 'REJECT')
    intent, _ = approve(value, 'review.apply_stage_decision', params)
    source = value._generation_source(initial.execution_id)
    def mutate(stage):
        if stage == 'before_receipt':
            value.failure_hook = None
            native = EngineeringReviewSession.open(source.workspace.path, writable=True)
            option = native.options()[0]
            candidate = source.binding['candidate_identity_map'][option]
            key = next(iter(candidate))
            native.select_option(option)
            preview = native.preview_decision(
                option, key, action='NEEDS_INFORMATION', actor=value.actor_id, reason='Concurrent source review',
                missing_information=['New site survey'], responsible_role='SITE_ENGINEER',
            )
            native.apply_decision(preview)
    before = value.store.project()['revision']
    value.failure_hook = mutate
    result = value.execute(intent)
    assert result.status == 'FAILED', result.to_record()
    assert result.error.details['reason'] == 'STAGED_SOURCE_REVIEW_CHANGED'
    assert value.store.project()['revision'] == before
    assert not value.read_snapshot().source_binding['working_state'].get('stage_reviews')


def test_partial_generation_source_drift_after_child_publication_stays_pending(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    intent, _ = approve(value, 'design.regenerate_affected', {
        'base_execution_id': str(initial.execution_id), 'changed_stages': ['CARRIER_ROUTING'],
        'output_name': 'source_drift_copy', 'reason': 'Source audit stays pinned through receipt',
    })
    source = value._generation_source(initial.execution_id)
    def mutate(stage):
        if stage == 'before_receipt':
            value.failure_hook = None
            native = EngineeringReviewSession.open(source.workspace.path, writable=True)
            option = native.options()[0]
            key = next(iter(source.binding['candidate_identity_map'][option]))
            native.apply_decision(native.preview_decision(
                option, key, 'NEEDS_INFORMATION', actor=value.actor_id, reason='Concurrent source review',
                missing_information=['Source changed'], responsible_role='SITE_ENGINEER',
            ))
    value.failure_hook = mutate
    result = value.execute(intent)
    assert result.status == 'FAILED' and result.data['execution_state'] == 'PENDING_RECOVERY', result.to_record()
    assert value.store.get(intent.execution_id)['state'] == 'PENDING'


def test_unadapted_native_review_of_generated_source_cannot_be_silently_discarded(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    source = value._generation_source(initial.execution_id)
    native = EngineeringReviewSession.open(source.workspace.path, writable=True)
    option = native.options()[0]
    key = next(iter(source.binding['candidate_identity_map'][option]))
    native.apply_decision(native.preview_decision(
        option, key, 'NEEDS_INFORMATION', actor=value.actor_id, reason='Source-specific missing fact',
        missing_information=['Field inspection'], responsible_role='SITE_ENGINEER',
    ))
    output = read_generation(value, initial.execution_id,
                             candidate_uuid=source.binding['candidate_identity_map'][option][key]['candidate_uuid'])
    assert output.data['native_review_adapter_required'] is True
    assert output.data['items'][0]['native_design_status'] == 'NEEDS_INFORMATION'
    assert output.data['items'][0]['design_status'] == 'NEEDS_INFORMATION'
    result = ReviewCommandProvider(service=value).preview(request(value, 'design.regenerate_affected', {
        'base_execution_id': str(initial.execution_id), 'changed_stages': ['CARRIER_ROUTING'],
        'output_name': 'unadapted_review', 'reason': 'Do not discard per-option source review',
    }))
    assert result.status == 'FAILED', result.to_record()
    assert result.error.details['reason'] == 'STAGED_SOURCE_NATIVE_REVIEW_ADAPTER_REQUIRED'


def test_stage_release_rechecks_every_inspected_generation_before_receipt(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    _, later, _ = execute(value, 'design.regenerate_affected', {
        'base_execution_id': str(initial.execution_id), 'changed_stages': ['CARRIER_ROUTING'],
        'output_name': 'earlier_unlocked_copy', 'reason': 'Create another inspected generation before locking',
    })
    params = stage_params(value, initial.execution_id, 'LOCK')
    execute(value, 'review.apply_stage_decision', params)
    row = read_generation(value, initial.execution_id, candidate_uuid=params['candidate_uuid']).data['items'][0]
    source = value._generation_source(later.execution_id)
    intent, _ = approve(value, 'review.unlock_persisted', {
        'generation_execution_id': str(initial.execution_id), 'candidate_uuid': params['candidate_uuid'],
        'lock_digest': row['persisted_lock_digest'], 'apply_to_all_occurrences': True,
        'reason': 'Pin all inspected copies through the final publication boundary',
    })
    def mutate(stage):
        if stage == 'before_receipt':
            value.failure_hook = None
            native = EngineeringReviewSession.open(source.workspace.path, writable=True)
            native.apply_decision(native.preview_decision(
                row['option_key'], row['native_candidate_id'], 'NEEDS_INFORMATION', actor=value.actor_id,
                reason='Concurrent change in another inspected copy', missing_information=['New inspection'],
                responsible_role='SITE_ENGINEER',
            ))
    before = value.store.project()['revision']
    value.failure_hook = mutate
    result = value.execute(intent)
    assert result.status == 'FAILED' and result.error.details['reason'] == 'STAGED_SOURCE_REVIEW_CHANGED', result.to_record()
    assert value.store.project()['revision'] == before
    state = value.read_snapshot().source_binding['working_state']['stage_reviews']
    assert state['decisions'][-1]['decision']['decision'] == 'LOCK'
