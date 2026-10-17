"""Catch partial shared releases, lost mixed origins and incomplete inverses."""

import json

import pytest

from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from tests.commands.test_incremental_review import locked_service
from tests.commands.test_planning_project import (
    approve,
    execute,
    generated,
    pbo_params,
    request,
    save_read,
    service,
)
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def test_coordinated_inventory_allows_only_native_manifest_state_cache(tmp_path):
    from cad2gis.commands.adapters.coordinated_locks import _immutable_inventory

    manifest = tmp_path / 'workspace_manifest.json'
    original = {'workspace_id': 'stable', 'workspace_state': 'GENERATED', 'files': {'facts.gpkg': 'sealed'}}
    manifest.write_text(json.dumps(original), encoding='utf-8')
    before = _immutable_inventory(tmp_path)
    manifest.write_text(json.dumps({**original, 'workspace_state': 'IN_REVIEW'}), encoding='utf-8')
    assert _immutable_inventory(tmp_path) == before
    manifest.write_text(json.dumps({**original, 'workspace_id': 'changed'}), encoding='utf-8')
    assert _immutable_inventory(tmp_path) != before


def shared_lock(value, *, working=False, relation=False):
    _, initial, _ = generated(value)
    params = pbo_params(value, initial.execution_id)
    if relation:
        source = value._generation_source(initial.execution_id)
        candidate = source.checkpoint.nodes['pbo'].candidate_relations[0]
        params['candidate_uuid'] = next(item['candidate_uuid'] for entries in source.binding['candidate_identity_map'].values()
                                        for key, item in entries.items() if key == candidate.candidate_id)
    execute(value, 'review.apply_stage_decision', {
        'generation_execution_id': str(initial.execution_id), 'candidate_uuid': params['candidate_uuid'],
        'stage_run_id': params['stage_run_id'], 'decision': 'LOCK',
        'reason': 'Original shared owner lock', 'apply_to_all_occurrences': True,
    })
    record = value.read_snapshot().source_binding['working_state']['stage_reviews']['decisions'][-1]
    if working:
        option = value._native().workspace.options[0].option_key
        root_key = str(value.bindings.resolve('candidate', record['decision']['candidate_id'], scope=option))
        execute(value, 'review.set_manual_lock', {'object_uuids': [root_key], 'locked': True,
                                               'reason': 'Independent working origin under shared stage protection'})
    _, materialized, _ = execute(value, 'design.regenerate_affected', {
        'base_execution_id': str(initial.execution_id), 'changed_stages': ['CARRIER_ROUTING'],
        'output_name': 'materialized', 'reason': 'Persist shared protection',
    })
    source = value._generation_source(materialized.execution_id)
    cid = record['decision']['candidate_id']
    key = next(item['candidate_uuid'] for entries in source.binding['candidate_identity_map'].values()
               for candidate, item in entries.items() if candidate == cid)
    assert all(cid in scene.metadata['staged_manual_locks'] for scene in source.reviewed.scenarios)
    proofs = ({key: fingerprint(lock) for key, lock in value.read_snapshot().source_binding['working_state']['locks'].items()}
              if working else {})
    return materialized, cid, {
        'generation_execution_id': str(materialized.execution_id), 'candidate_uuid': key,
        'lock_digest': fingerprint(record), 'apply_to_all_occurrences': True,
        'reason': 'Explicit release across all registered copies',
        'working_lock_digests': proofs,
    }, record


def test_materialized_shared_release_and_inverse_restore_original_protection(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    materialized, cid, params, original = shared_lock(value)
    before = [scene.metadata['staged_manual_locks'][cid]
              for scene in value._generation_source(materialized.execution_id).reviewed.scenarios]
    released, release, preview = execute(value, 'review.release_locks', params)
    assert len([x for x in preview.preview.diff if x.field == '$persisted_lock']) == 3
    assert released.data['released_native_lock_count'] == 3
    assert all(cid not in scene.metadata.get('staged_manual_locks', {})
               for scene in value._generation_source(materialized.execution_id).reviewed.scenarios)
    reopened = service(tmp_path, eja02_design, old=value)
    result, _undo, preview = execute(reopened, 'review.undo_lock_release', {
        'release_execution_id': str(release.execution_id), 'reason': 'Restore original protection',
    })
    assert result.receipt.revision_after == released.receipt.revision_after + 1
    assert len([x for x in preview.preview.diff if x.field == '$persisted_lock']) == 3
    assert [scene.metadata['staged_manual_locks'][cid]
            for scene in reopened._generation_source(materialized.execution_id).reviewed.scenarios] == before
    assert original in reopened.read_snapshot().source_binding['working_state']['stage_reviews']['decisions']
    bad = ReviewCommandProvider(service=reopened).preview(request(reopened, 'review.undo_lock_release', {
        'release_execution_id': str(release.execution_id), 'reason': 'Cannot undo twice',
    }))
    assert bad.status == 'FAILED'


@pytest.mark.parametrize('undo', [False, True])
def test_partial_shared_release_recovers_exactly_once_in_new_host(tmp_path, eja02_design, undo):
    value = service(tmp_path, eja02_design)
    materialized, cid, params, _ = shared_lock(value)
    if undo:
        _, release, _ = execute(value, 'review.release_locks', params)
        intent, _ = approve(value, 'review.undo_lock_release', {
            'release_execution_id': str(release.execution_id), 'reason': 'Fault-tested inverse',
        })
    else:
        intent, _ = approve(value, 'review.release_locks', params)
    revision = value.store.project()['revision']

    def crash(point):
        if point == 'after_coordinated_native_write':
            raise OSError('Injected partial materialized release')

    value.failure_hook = crash
    failed = value.execute(intent)
    assert failed.status == 'FAILED'
    assert value.store.get(intent.execution_id)['state'] == 'PENDING'
    with pytest.raises(SceneError):
        value.read_snapshot()
    reopened = service(tmp_path, eja02_design, old=value)
    result = reopened.execute(intent)
    assert result.status == 'SUCCEEDED', result.to_record()
    assert reopened.execute(intent) == result
    assert reopened.store.project()['revision'] == revision + 1
    source = reopened._generation_source(materialized.execution_id)
    assert source.reviewed.event_count == (6 if undo else 3)
    assert all((cid in scene.metadata.get('staged_manual_locks', {})) == undo for scene in source.reviewed.scenarios)


def test_root_and_materialized_mixed_origins_release_and_undo_together(tmp_path, eja02_design):
    old, key, option, cid, native_lock = locked_service(tmp_path, eja02_design)
    value = service(tmp_path, eja02_design, old=old)
    execute(value, 'review.set_manual_lock', {'object_uuids': [key], 'locked': True, 'reason': 'Working origin'})
    manual = value.read_snapshot().source_binding['working_state']['locks'][key]
    _, generation, _ = execute(value, 'design.regenerate_working_copy', {'output_name': 'mixed', 'reason': 'Mixed copy'})
    native_before = [scene.metadata.get('staged_manual_locks', {}).get(cid)
                     for scene in value._generation_source(generation.execution_id).reviewed.scenarios]
    released, release, _ = execute(value, 'review.release_locks', {
        'candidate_uuid': key, 'lock_digest': fingerprint(native_lock),
        'working_lock_digests': {key: fingerprint(manual)}, 'apply_to_all_occurrences': True,
        'reason': 'Explicit native and working origins',
    })
    assert released.data['released_native_lock_count'] == 2
    assert key not in value.read_snapshot().source_binding['working_state']['locks']
    execute(value, 'review.undo_lock_release', {'release_execution_id': str(release.execution_id), 'reason': 'Full inverse'})
    assert value._native().scenario(option).metadata['staged_manual_locks'][cid] == native_lock
    assert value.read_snapshot().source_binding['working_state']['locks'][key] == manual
    assert [scene.metadata.get('staged_manual_locks', {}).get(cid)
            for scene in value._generation_source(generation.execution_id).reviewed.scenarios] == native_before


def test_intervening_project_write_prevents_inverse_overwriting_new_state(tmp_path, eja02_design):
    old, key, _, _, native_lock = locked_service(tmp_path, eja02_design)
    value = service(tmp_path, eja02_design, old=old)
    _, release, _ = execute(value, 'review.release_locks', {
        'candidate_uuid': key, 'lock_digest': fingerprint(native_lock),
        'apply_to_all_occurrences': True, 'reason': 'Original release',
    })
    execute(value, 'review.set_manual_lock', {'object_uuids': [key], 'locked': True, 'reason': 'New protection'})
    before = value.read_snapshot().context()
    result = ReviewCommandProvider(service=value).preview(request(value, 'review.undo_lock_release', {
        'release_execution_id': str(release.execution_id), 'reason': 'Stale inverse',
    }))
    assert result.status == 'FAILED'
    assert value.read_snapshot().context() == before


def test_legacy_stage_release_cannot_skip_new_materializations(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, _, params, _ = shared_lock(value)
    before = value.read_snapshot().context()
    result = ReviewCommandProvider(service=value).preview(request(value, 'review.unlock_persisted', {
        key: item for key, item in params.items() if key != 'working_lock_digests'
    }))
    assert result.status == 'FAILED', 'old stage-only release must not ignore 1.10 materializations'
    assert value.read_snapshot().context() == before


def test_bounded_proof_reader_exposes_original_native_and_working_origins(tmp_path, eja02_design):
    old, key, _, _, native_lock = locked_service(tmp_path, eja02_design)
    value = service(tmp_path, eja02_design, old=old)
    execute(value, 'review.set_manual_lock', {'object_uuids': [key], 'locked': True, 'reason': 'Independent origin'})
    manual = value.read_snapshot().source_binding['working_state']['locks'][key]
    result = ReviewCommandProvider(service=value).request(request(value, 'review.read_lock_proofs', {'candidate_uuid': key}))
    assert result.status == 'SUCCEEDED', result.to_record()
    assert result.data['lock_digest'] == fingerprint(native_lock)
    assert result.data['working_lock_digests'] == {key: fingerprint(manual)}
    assert result.data['native_candidate_id']
    save_read(value, result)


def test_option_lock_cannot_be_bypassed_by_candidate_release(tmp_path, eja02_design):
    old, key, option, _, native_lock = locked_service(tmp_path, eja02_design)
    value = service(tmp_path, eja02_design, old=old)
    execute(value, 'review.set_manual_lock', {'object_uuids': [str(value.bindings.resolve('option', option))],
                                           'locked': True, 'reason': 'Protect complete option'})
    before = value.read_snapshot().context()
    result = ReviewCommandProvider(service=value).preview(request(value, 'review.release_locks', {
        'candidate_uuid': key, 'lock_digest': fingerprint(native_lock),
        'apply_to_all_occurrences': True, 'reason': 'Candidate release cannot clear option protection',
    }))
    assert result.status == 'FAILED'
    assert value.read_snapshot().context() == before


@pytest.mark.parametrize('relation', [False, True])
def test_unmaterialized_stage_unlock_alias_preserves_all_containing_option_locks(tmp_path, eja02_design, relation):
    value = service(tmp_path, eja02_design)
    _, initial, _ = generated(value)
    params = pbo_params(value, initial.execution_id)
    source = value._generation_source(initial.execution_id)
    if relation:
        candidate = source.checkpoint.nodes['pbo'].candidate_relations[0].candidate_id
        params['candidate_uuid'] = next(item['candidate_uuid'] for entries in source.binding['candidate_identity_map'].values()
                                        for cid, item in entries.items() if cid == candidate)
    execute(value, 'review.apply_stage_decision', {
        'generation_execution_id': str(initial.execution_id), 'candidate_uuid': params['candidate_uuid'],
        'stage_run_id': params['stage_run_id'], 'decision': 'LOCK',
        'reason': 'Original unmaterialized shared protection', 'apply_to_all_occurrences': True,
    })
    origin = value.read_snapshot().source_binding['working_state']['stage_reviews']['decisions'][-1]
    # Protect another containing option, not just the selected occurrence.
    selected_option = next(option for option, entries in source.binding['candidate_identity_map'].items()
                           if any(item['candidate_uuid'] == params['candidate_uuid'] for item in entries.values()))
    protected_option = next(option for option in source.binding['candidate_identity_map'] if option != selected_option)
    execute(value, 'review.set_manual_lock', {
        'object_uuids': [str(value.bindings.resolve('option', protected_option))],
        'locked': True, 'reason': 'Protect a different shared occurrence option',
    })
    before = value.read_snapshot()
    for command in ('review.release_locks', 'review.unlock_persisted'):
        result = ReviewCommandProvider(service=value).preview(request(value, command, {
            'generation_execution_id': str(initial.execution_id), 'candidate_uuid': params['candidate_uuid'],
            'lock_digest': fingerprint(origin), 'apply_to_all_occurrences': True,
            'reason': 'Every entry point must preserve containing option protection',
        }))
        assert result.status == 'FAILED', (command, result.to_record())
        assert result.error.details['reason'] == 'MANUAL_OPTION_LOCK_CONFLICT'
        after = value.read_snapshot()
        assert after.context() == before.context()
        assert after.source_binding['working_state'] == before.source_binding['working_state']


def test_partial_generated_release_refuses_unmanaged_root_journal_drift(tmp_path, eja02_design):
    from cad2gis.design.engineering_workspace_review import EngineeringReviewSession

    value = service(tmp_path, eja02_design)
    materialized, _, params, _ = shared_lock(value)
    intent, _ = approve(value, 'review.release_locks', params)

    def crash(point):
        if point == 'after_coordinated_native_write':
            raise OSError('Partial release before external root review')

    value.failure_hook = crash
    assert value.execute(intent).status == 'FAILED'
    root = EngineeringReviewSession.open(value.workspace_path)
    option = root.workspace.options[0]
    candidate = option.scenario.candidate_objects[0]
    root.apply_decision(root.preview_decision(option.option_key, candidate.candidate_id, 'REJECT',
                                              actor=value.actor_id, reason='Independent native drift'))
    reopened = service(tmp_path, eja02_design, old=value)
    result = reopened.execute(intent)
    assert result.status == 'FAILED', 'partial recovery must retain the approved root journal context'
    assert reopened.store.get(intent.execution_id)['state'] == 'PENDING'
    assert reopened._generation_source(materialized.execution_id).reviewed.event_count == 1


def test_completed_generation_cannot_forget_coordinated_journal_tail(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    materialized, _, params, _ = shared_lock(value)
    execute(value, 'review.release_locks', params)
    source = value._generation_source(materialized.execution_id)
    journal = source.workspace.path / 'review/review_journal.jsonl'
    journal.write_bytes(b''.join(journal.read_bytes().splitlines(keepends=True)[:-1]))
    with pytest.raises(SceneError):
        value._generation_source(materialized.execution_id)


def test_materialized_shared_and_working_origins_restore_as_full_mixed_records(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    materialized, cid, params, _ = shared_lock(value, working=True)
    before = [scene.metadata['staged_manual_locks'][cid]
              for scene in value._generation_source(materialized.execution_id).reviewed.scenarios]
    manual = value.read_snapshot().source_binding['working_state']['locks']
    assert sum('working_lock_source' in lock and 'native_origin_lock' in lock for lock in before) == 1
    result, release, _ = execute(value, 'review.release_locks', params)
    assert result.data['released_working_lock_count'] == 1
    execute(value, 'review.undo_lock_release', {'release_execution_id': str(release.execution_id), 'reason': 'Restore all origins'})
    assert value.read_snapshot().source_binding['working_state']['locks'] == manual
    assert [scene.metadata['staged_manual_locks'][cid]
            for scene in value._generation_source(materialized.execution_id).reviewed.scenarios] == before


def test_all_copy_release_does_not_silently_ignore_registered_legacy_generation(tmp_path, eja02_design):
    from tests.commands.test_staged_project import execute as legacy_execute
    from tests.commands.test_staged_project import service as legacy_service

    old, key, _, _, native_lock = locked_service(tmp_path, eja02_design)
    legacy = legacy_service(tmp_path, eja02_design, old=old)
    legacy_execute(legacy, 'design.regenerate_working_copy', {'output_name': 'legacy', 'reason': 'Older registered copy'})
    value = service(tmp_path, eja02_design, old=old)
    before = value.read_snapshot().context()
    result = ReviewCommandProvider(service=value).preview(request(value, 'review.release_locks', {
        'candidate_uuid': key, 'lock_digest': fingerprint(native_lock), 'apply_to_all_occurrences': True,
        'reason': 'Cannot omit legacy scope that lacks an adapter',
    }))
    assert result.status == 'FAILED'
    assert value.read_snapshot().context() == before


def test_relation_lock_diff_uses_relation_identity_through_release_and_inverse(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, _, params, _ = shared_lock(value, relation=True)
    _, release, preview = execute(value, 'review.release_locks', params)
    assert {x.target.object_type for x in preview.preview.diff if x.field == '$persisted_lock'} == {'TOPOLOGY_RELATION'}
    _, _, inverse = execute(value, 'review.undo_lock_release', {
        'release_execution_id': str(release.execution_id), 'reason': 'Restore service relation protection',
    })
    assert {x.target.object_type for x in inverse.preview.diff if x.field == '$persisted_lock'} == {'TOPOLOGY_RELATION'}
