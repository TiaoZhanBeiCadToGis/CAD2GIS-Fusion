"""Approved multi-journal protection changes with one project publication point."""

from contextlib import ExitStack
from datetime import datetime, timezone
from uuid import UUID

from cad2gis.commands.execution_store import stored_request, stored_result
from cad2gis.commands.models import Change
from cad2gis.design.engineering_workspace_review import (
    EngineeringReviewPreview,
    EngineeringReviewSession,
    _file_digest,
)
from cad2gis.design.locking import interprocess_lock
from cad2gis.design.qgis_adapter import QgisReviewRequest
from cad2gis.design.staged_generation import with_stage_decisions
from cad2gis.design.stages import StageDecision
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError

from .incremental_artifacts import (
    GENERATION_COMMANDS,
    ensure_source_reviews_supported,
    source_pointer,
)
from .stage_unlock import active_record, proposal_digests
from .stage_working import (
    _stage_job,
    require_unlocked_options,
    review_decisions,
    working_impact,
)
from .staged_artifacts import open_job
from .survey import _sha
from .working_state import WorkingState, overlay, state_of


def _generations(host):
    result = []
    for row in host.store.records():
        if (row['state'] == 'COMPLETED' and row['result']['status'] == 'SUCCEEDED'
                and row['intent']['request']['command_id'] in GENERATION_COMMANDS):
            if row['plan'].get('native_semantic', {}).get('regeneration', {}).get('generator_contract') not in {'1.9', '1.10', '1.11'}:
                raise SceneError('CAPABILITY_UNAVAILABLE', reason='COORDINATED_LEGACY_GENERATION_ADAPTER_REQUIRED')
            source = host._generation_source(row['execution_id'])
            ensure_source_reviews_supported(source)
            result.append(source)
    return sorted(result, key=lambda x: x.record['execution_id'])


def _session(host, target, *, writable=False):
    if target['generation_execution_id'] is None:
        return host._native(write=writable)
    record = host.store.get(UUID(target['generation_execution_id']))
    if (record is None or record['state'] != 'COMPLETED' or record['result']['status'] != 'SUCCEEDED'
            or record['intent']['request']['context']['project_uuid'] != str(host.bindings.project_uuid)):
        raise SceneError('NOT_FOUND', reason='COMPLETED_GENERATION_REQUIRED')
    expected = record['plan']['native_semantic']['regeneration']
    return EngineeringReviewSession.open(host._generation_target(expected), writable=writable)


def _root_binding(native):
    return {'workspace_id': native.workspace.workspace_id,
            'business_digest': native.workspace.business_digest,
            'immutable_files': dict(native.workspace.manifest['files']),
            'immutable_inventory': _immutable_inventory(native.workspace.path),
            'journal_digest': native._journal_digest.lower(),
            'event_prefix_digest': fingerprint(native._events)}


def _immutable_inventory(root):
    """Seal all output bytes except the explicitly mutable review directory."""
    if root.is_symlink():
        raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_SOURCE_PATH_UNSAFE')
    result = {}
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root)
        if relative.parts[0] == 'review':
            continue
        if path.is_symlink():
            raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_SOURCE_PATH_UNSAFE')
        if path.is_file():
            if relative.as_posix() == 'workspace_manifest.json':
                manifest = _read_json(path)
                # Native review caches its state here after every journal write.
                result[relative.as_posix()] = fingerprint({
                    key: value for key, value in manifest.items() if key != 'workspace_state'
                })
            else:
                result[relative.as_posix()] = _sha(path)
    return result


def _source_pin(source):
    return {**source_pointer(source), 'immutable_inventory': _immutable_inventory(source.workspace.path)}


def _check_pin(host, pointer, *, journal_mutated=False):
    """Check sealed bytes without re-executing/decoding approved algorithm payloads."""
    row = host.store.get(UUID(pointer['execution_id']))
    if (row is None or row['state'] != 'COMPLETED' or row['result']['status'] != 'SUCCEEDED'
            or row['intent']['request']['context']['project_uuid'] != str(host.bindings.project_uuid)):
        raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_INSPECTED_SOURCE_CHANGED')
    expected = row['plan']['native_semantic']['regeneration']
    for name in ('generation_ref', 'generation_manifest_sha256', 'generation_digest', 'checkpoint_digest'):
        if expected[name] != pointer[name]:
            raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_INSPECTED_SOURCE_CHANGED')
    # The job manifest seals the typed checkpoint and every exact input artifact.
    open_job(host, expected['generation_ref'], expected['generation_manifest_sha256'])
    path = host._generation_target(expected)
    if _immutable_inventory(path) != pointer['immutable_inventory']:
        raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_INSPECTED_SOURCE_CHANGED')
    review = path / 'review'
    journal = review / 'review_journal.jsonl'
    if review.is_symlink() or journal.is_symlink():
        raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_SOURCE_PATH_UNSAFE')
    if not journal_mutated and _file_digest(journal).lower() != pointer['native_journal_digest'].lower():
        raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_INSPECTED_SOURCE_CHANGED')
    return path


def _preview(native, option, request):
    return EngineeringReviewPreview(
        session_id=native.session_id, workspace_id=native.workspace.workspace_id,
        workspace_business_digest=native.workspace.business_digest, option_key=option,
        candidate_id=request.candidate_id, expected_revision=native._revision(option),
        journal_digest=native._journal_digest, request=request.to_record(),
        transaction=native._service.preview(request),
    )


def _target(native, generation, option, candidate, request):
    preview = _preview(native, option, request)
    scene = native.scenario(option)
    proposal = next(x for x in (*scene.candidate_objects, *scene.candidate_relations) if x.candidate_id == candidate)
    return {
        'generation_execution_id': generation, 'option_key': option, 'candidate_id': candidate,
        'object_type': getattr(proposal, 'feature_type', 'TOPOLOGY_RELATION'),
        'workspace_id': native.workspace.workspace_id, 'business_digest': native.workspace.business_digest,
        'immutable_files': dict(native.workspace.manifest['files']),
        'base_event_count': len(native._events), 'event_prefix_digest': fingerprint(native._events),
        'journal_before': native._journal_digest, 'request': request.to_record(),
        'preview': preview.transaction,
    }


def _diff(host, target, candidate_uuid):
    before = target['preview']['before']['metadata'].get('staged_manual_locks', {}).get(target['candidate_id'])
    after = target['preview']['after']['metadata'].get('staged_manual_locks', {}).get(target['candidate_id'])
    return Change(
        operation='UPDATE', target={'fw_uuid': candidate_uuid, 'object_type': target['object_type']},
        field='$persisted_lock', before={'generation_execution_id': target['generation_execution_id'],
                                         'option_key': target['option_key'], 'lock': before},
        after={'generation_execution_id': target['generation_execution_id'],
               'option_key': target['option_key'], 'lock': after, 'requires_revalidation': True},
    )


def release_plan(host, req, snapshot, params):
    state = state_of(snapshot)
    selected = None
    origin = None
    selected_option = None
    if params['generation_execution_id'] is not None:
        selected = host._generation_source(params['generation_execution_id'])
        ensure_source_reviews_supported(selected)
        matches = [(option, cid) for option, entries in selected.binding['candidate_identity_map'].items()
                   for cid, item in entries.items() if item['candidate_uuid'] == params['candidate_uuid']]
        if len(matches) != 1:
            raise SceneError('NOT_FOUND', reason='GENERATED_STAGE_CANDIDATE_REQUIRED')
        _, candidate = matches[0]
        checkpoint = with_stage_decisions(selected.checkpoint, decisions=review_decisions(host, selected.checkpoint, snapshot))
        origin = active_record(checkpoint, snapshot, candidate)
        if origin is None:
            raise SceneError('INVALID_REQUEST', reason='STAGE_LOCK_NOT_FOUND')
        if fingerprint(origin) != params['lock_digest']:
            raise SceneError('VERSION_CONFLICT', reason='STAGE_LOCK_CHANGED')
        if origin['decision']['actor'] != host.actor_id:
            raise SceneError('INVALID_REQUEST', reason='REVIEW_LOCK_OWNER_CONFLICT')
        if proposal_digests(selected, candidate) != origin['proposal_digests']:
            raise SceneError('VERSION_CONFLICT', reason='STAGE_LOCK_VALUE_CHANGED')
    else:
        selected_option, candidate = host._resolve(params['candidate_uuid'], snapshot)
        lock = host._native().scenario(selected_option).metadata.get('staged_manual_locks', {}).get(candidate)
        if lock is None or fingerprint(lock) != params['lock_digest']:
            raise SceneError('VERSION_CONFLICT', reason='PERSISTED_LOCK_CHANGED')
        origin = {'native_lock': lock, 'native_option': selected_option}
    sources = _generations(host)
    native = host._native()
    option_keys = {selected_option} if selected_option is not None else {
        option for option, entries in selected.binding['candidate_identity_map'].items()
        if candidate in entries
    }
    require_unlocked_options(host, snapshot, option_keys)
    targets = []
    references = {}
    workspaces = [(None, native, None)] + [
        (source.record['execution_id'], EngineeringReviewSession.open(source.workspace.path, writable=False), source)
        for source in sources
    ]
    for generation, session, source in workspaces:
        for option in session.workspace.options:
            if selected_option is not None and option.option_key != selected_option:
                continue
            scene = session.scenario(option.option_key)
            lock = scene.metadata.get('staged_manual_locks', {}).get(candidate)
            if lock is None:
                continue
            if selected is not None:
                digest = fingerprint(origin['decision'])
                native_origin = lock.get('native_origin_lock', lock)
                if lock.get('decision_digest') != digest and native_origin.get('decision_digest') != digest:
                    raise SceneError('CAPABILITY_UNAVAILABLE', reason='COORDINATED_LOCK_ORIGIN_CONFLICT')
            else:
                native_origin = lock.get('native_origin_lock', lock)
                if native_origin != origin['native_lock']:
                    raise SceneError('CAPABILITY_UNAVAILABLE', reason='COORDINATED_LOCK_ORIGIN_CONFLICT')
            if lock.get('actor') != host.actor_id:
                raise SceneError('INVALID_REQUEST', reason='REVIEW_LOCK_OWNER_CONFLICT')
            request = QgisReviewRequest(scene.scenario_id, candidate, 'UNLOCK', host.actor_id, params['reason'],
                                        scene.input_version, scene.rule_version, lock_digest=fingerprint(lock))
            target = _target(session, generation, option.option_key, candidate, request)
            targets.append(target)
            references[(generation, option.option_key)] = (
                source.binding['candidate_identity_map'][option.option_key][candidate]['candidate_uuid']
                if source else str(host.bindings.resolve('candidate-relation' if any(
                    x.candidate_id == candidate for x in scene.candidate_relations
                ) else 'candidate', candidate, scope=option.option_key))
            )
    working = {}
    known = {str(x.fw_uuid): x for x in (*snapshot.package.objects, *snapshot.package.topology)}
    for key, lock in state.locks.items():
        try:
            _option, cid = host._resolve(key, snapshot)
        except SceneError:
            continue
        if cid != candidate or selected_option is not None and _option != selected_option:
            continue
        if key not in known or lock.get('value_digest') != fingerprint(known[key]):
            raise SceneError('VERSION_CONFLICT', reason='MANUAL_LOCK_VALUE_CHANGED')
        if lock.get('actor_id') != host.actor_id:
            raise SceneError('INVALID_REQUEST', reason='MANUAL_LOCK_OWNER_CONFLICT')
        working[key] = lock
    if {key: fingerprint(lock) for key, lock in working.items()} != params['working_lock_digests']:
        raise SceneError('VERSION_CONFLICT', reason='COORDINATED_WORKING_PROOFS_REQUIRED')
    if not targets and selected is None:
        raise SceneError('INVALID_REQUEST', reason='PERSISTED_LOCK_NOT_FOUND')
    for key in working:
        state.locks.pop(key)
    touched = set(working)
    if selected:
        touched.update(working_impact(host, selected, snapshot, candidate))
        job = _stage_job(host, req, snapshot, {
            **params, 'stage_run_id': origin['decision']['stage_run_id'], 'decision': 'ACCEPT',
        }, selected, candidate)
        decision = StageDecision.from_record(job['decision'])
        with_stage_decisions(checkpoint, decisions=[decision])
        state.stage_reviews.setdefault('decisions', []).append({
            'request_id': str(req.request_id), 'generation_execution_id': params['generation_execution_id'],
            'source': job['source'], 'decision': decision.to_record(),
            'information': {'missing_information': [], 'responsible_role': None},
            'resolution_evidence_uuids': [], 'affected_candidate_uuids': sorted(references.values()),
            'business_input_digest': selected.checkpoint.input_binding,
            'proposal_digests': proposal_digests(selected, candidate), 'affected_working_uuids': sorted(touched),
            'released_stage_lock_digest': params['lock_digest'],
        })
    for target in targets:
        if target['generation_execution_id'] is None:
            touched.add(references[(None, target['option_key'])])
    state.dirty_uuids = sorted(set(state.dirty_uuids) | touched)
    control = {
        'operation': 'RELEASE', 'request_id': str(req.request_id), 'actor': host.actor_id,
        'candidate_id': candidate, 'original_lock': origin, 'working_locks': working,
        'targets': targets, 'inspected_sources': [_source_pin(x) for x in sources],
        'root_binding': _root_binding(native),
        'candidate_uuid': params['candidate_uuid'], 'references': [
            {'generation_execution_id': key[0], 'option_key': key[1], 'candidate_uuid': value}
            for key, value in references.items()
        ],
    }
    state.stage_reviews.setdefault('coordinated_releases', []).append({
        'request_id': str(req.request_id), 'actor': host.actor_id, 'reason': params['reason'],
        'original_lock': origin, 'working_locks': working,
    })
    diffs = [_diff(host, target, references[(target['generation_execution_id'], target['option_key'])]) for target in targets]
    diffs.append(Change(operation='UPDATE', target={'fw_uuid': host.bindings.project_uuid, 'object_type': 'PROJECT'},
                        field='$working_protection', before=state_of(snapshot).to_record(), after=state.to_record()))
    return {'working_state': state.to_record(), 'coordinated_locks': control, 'requires_revalidation': True}, diffs


def undo_plan(host, req, snapshot, params):
    released = host.store.get(UUID(params['release_execution_id']))
    if (released is None or released['state'] != 'COMPLETED' or released['result']['status'] != 'SUCCEEDED'
            or released['intent']['request']['command_id'] != 'review.release_locks'
            or released['intent']['request']['actor_id'] != host.actor_id):
        raise SceneError('INVALID_REQUEST', reason='COORDINATED_RELEASE_REQUIRED')
    if released['result']['receipt']['revision_after'] != snapshot.package.revision:
        raise SceneError('REVISION_CONFLICT', reason='COORDINATED_UNDO_MUST_BE_LATEST')
    original = released['plan']['native_semantic']['coordinated_locks']
    state = state_of(snapshot)
    if original['request_id'] in state.stage_reviews.get('undone_release_requests', []):
        raise SceneError('INVALID_REQUEST', reason='COORDINATED_RELEASE_ALREADY_UNDONE')
    validate_all(host, released, complete=True)
    targets = []
    for old in released['plan']['prepared_extension_transaction']['targets']:
        session = _session(host, old)
        scene = session.scenario(old['option_key'])
        request = QgisReviewRequest(scene.scenario_id, old['candidate_id'], 'UNDO', host.actor_id,
                                    params['reason'], scene.input_version, scene.rule_version,
                                    decision_id=old['transaction']['decision_id'])
        targets.append(_target(session, old['generation_execution_id'], old['option_key'], old['candidate_id'], request))
    for key, lock in original['working_locks'].items():
        if key in state.locks:
            raise SceneError('VERSION_CONFLICT', reason='COORDINATED_WORKING_LOCK_CHANGED')
        state.locks[key] = lock
    state.stage_reviews.setdefault('undone_release_requests', []).append(original['request_id'])
    state.stage_reviews.setdefault('coordinated_undos', []).append({
        'request_id': str(req.request_id), 'release_execution_id': params['release_execution_id'],
        'actor': host.actor_id, 'reason': params['reason'],
    })
    control = {**original, 'operation': 'UNDO_RELEASE', 'request_id': str(req.request_id),
               'targets': targets, 'release_execution_id': params['release_execution_id'],
               'root_binding': _root_binding(host._native()),
               'inspected_sources': [_source_pin(x) for x in _generations(host)]}
    references = {(x['generation_execution_id'], x['option_key']): x['candidate_uuid'] for x in original['references']}
    diffs = [_diff(host, target, references[(target['generation_execution_id'], target['option_key'])]) for target in targets]
    diffs.append(Change(operation='UPDATE', target={'fw_uuid': host.bindings.project_uuid, 'object_type': 'PROJECT'},
                        field='$working_protection', before=state_of(snapshot).to_record(), after=state.to_record()))
    return {'working_state': state.to_record(), 'coordinated_locks': control, 'requires_revalidation': True}, diffs


def prepare_transactions(host, semantic):
    targets = []
    for target in semantic['coordinated_locks']['targets']:
        session = _session(host, target)
        request = QgisReviewRequest(**target['request'])
        preview = _preview(session, target['option_key'], request)
        if preview.transaction != target['preview']:
            raise SceneError('PREVIEW_MISMATCH')
        targets.append({**target, 'transaction': session.prepare_transaction(preview)})
    return {'targets': targets}


def known_generation_events(host, generation_execution_id, workspace):
    authorized = {}
    expected_groups = []
    for row in (*host.store.records(), *host.store.records(pending=True)):
        if row['state'] == 'COMPLETED' and row['result']['status'] != 'SUCCEEDED':
            continue
        if 'coordinated_locks' not in row['plan'].get('native_semantic', {}):
            continue
        group = [target for target in row['plan'].get('prepared_extension_transaction', {}).get('targets', [])
                 if target['generation_execution_id'] == generation_execution_id]
        if group:
            expected_groups.append((row['state'], group))
            for target in group:
                authorized[target['transaction']['decision_id']] = target
    if not authorized:
        return 0
    native = EngineeringReviewSession.open(workspace.path, writable=False)
    for state, group in expected_groups:
        base = group[0]['base_event_count']
        if fingerprint(native._events[:base]) != group[0]['event_prefix_digest'] or len(native._events) < base:
            raise SceneError('VERSION_CONFLICT', reason='COORDINATED_GENERATION_EVENT_CHANGED')
        available = native._events[base:base + len(group)]
        if state == 'COMPLETED' and len(available) != len(group) or any(
            event['transaction'] != target['transaction'] or event['option_key'] != target['option_key']
            for event, target in zip(available, group)
        ):
            raise SceneError('VERSION_CONFLICT', reason='COORDINATED_GENERATION_EVENT_CHANGED')
    count = 0
    for event in native._events:
        target = authorized.get(event['transaction']['decision_id'])
        if target is not None:
            if (event['transaction'] != target['transaction'] or event['option_key'] != target['option_key']
                    or workspace.workspace_id != target['workspace_id']
                    or workspace.business_digest != target['business_digest']
                    or dict(workspace.manifest['files']) != target['immutable_files']):
                raise SceneError('VERSION_CONFLICT', reason='COORDINATED_GENERATION_EVENT_CHANGED')
            count += 1
    return count


def validate_all(host, record, *, complete=False):
    control = record['plan']['native_semantic']['coordinated_locks']
    targets = record['plan']['prepared_extension_transaction']['targets']
    groups = {}
    for target in targets:
        groups.setdefault(target['generation_execution_id'], []).append(target)
    root = _root_binding(host._native())
    ignored = {'journal_digest', 'event_prefix_digest'} if None in groups else set()
    if ({key: value for key, value in root.items() if key not in ignored}
            != {key: value for key, value in control['root_binding'].items() if key not in ignored}):
        raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_ROOT_CHANGED')
    counts = {}
    for generation, group in groups.items():
        first = group[0]
        native = _session(host, first)
        base = first['base_event_count']
        if (native.workspace.workspace_id != first['workspace_id']
                or native.workspace.business_digest != first['business_digest']
                or dict(native.workspace.manifest['files']) != first['immutable_files']
                or fingerprint(native._events[:base]) != first['event_prefix_digest']):
            raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_SOURCE_CHANGED')
        actual = native._events[base:]
        if len(native._events) < base or len(actual) > len(group) or any(
            event['transaction'] != target['transaction'] or event['option_key'] != target['option_key']
            for event, target in zip(actual, group)
        ) or complete and len(actual) != len(group):
            raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_RECOVERY_CONFLICT')
        if not actual and native._journal_digest != first['journal_before']:
            raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_JOURNAL_CHANGED')
        counts[generation] = len(actual)
    for pointer in control['inspected_sources']:
        _check_pin(host, pointer, journal_mutated=pointer['execution_id'] in groups)
    return groups, counts


def finish(host, record):
    project = host.store.project()
    if project is None:
        raise SceneError('TRANSACTION_FAILED', reason='PROJECT_MIGRATION_REQUIRED')
    host._pending_parent(record, host.workspace_path)
    groups, counts = validate_all(host, record)
    started = any(counts.values())
    if not started:
        try:
            if datetime.fromisoformat(record['plan']['expires_at']) <= datetime.now(timezone.utc):
                raise SceneError('PREVIEW_EXPIRED')
            if record['plan']['engine_digest'] != host._engine():
                raise SceneError('VERSION_CONFLICT', reason='REVIEW_ENGINE_CHANGED')
            source = host._unapplied_context(record, project)
            snapshot = host._view(source, project, [host._audit(stored_result(x['result']), x['intent']) for x in host.store.records()])
            semantic, _ = host._extension_plan(stored_request(record['intent']['request']), snapshot, record['plan']['params'])
            if semantic != record['plan']['native_semantic']:
                raise SceneError('PREVIEW_MISMATCH')
        except SceneError as exc:
            return host._context_failure(record, project, exc)
    for generation, group in groups.items():
        for target in group[counts[generation]:]:
            session = _session(host, target, writable=True)
            preview = _preview(session, target['option_key'], QgisReviewRequest(**target['request']))

            def guard():
                host._pending_parent(record, host.workspace_path)
                if host.store.project() != project:
                    raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_PROJECT_CHANGED')
                validate_all(host, record)
                if host.failure_hook:
                    host.failure_hook('before_coordinated_native_publish')

            session._apply_decision(preview, prepared_transaction=target['transaction'], publication_guard=guard)
            if host.failure_hook:
                host.failure_hook('after_coordinated_native_write')
    sessions = [host._native(), *(_session(host, group[0]) for group in groups.values())]
    sessions.extend(EngineeringReviewSession.open(
        host._generation_target(host.store.get(UUID(pointer['execution_id']))['plan']['native_semantic']['regeneration']),
        writable=False,
    ) for pointer in record['plan']['native_semantic']['coordinated_locks']['inspected_sources'])
    sessions = list({str(session._journal_path): session for session in sessions}.values())
    with ExitStack() as locks:
        for session in sorted(sessions, key=lambda x: str(x._journal_path)):
            locks.enter_context(interprocess_lock(session._journal_path))
        validate_all(host, record, complete=True)
        host._pending_parent(record, host.workspace_path)
        if host.store.project() != project:
            raise SceneError('TRANSACTION_FAILED', reason='COORDINATED_PROJECT_CHANGED')
        control = record['plan']['native_semantic']['coordinated_locks']
        state = WorkingState.model_validate(record['plan']['native_semantic']['working_state'])
        source = host._source()
        root = host._native()
        if host.failure_hook:
            host.failure_hook('before_receipt')
        result = host._result(record, project, root._journal_digest.lower(), {
            'working_digest': fingerprint(state), 'affected_object_count': len(state.dirty_uuids),
            'locked_object_count': len(state.locks), 'recompute_status': host._recompute_status(state, overlay(source, state).package, host._engine()),
            'missing_items': ['ENGINEERING_GRADE_NOT_CERTIFIED'], 'requires_revalidation': True,
            'coordinated_request_id': control['request_id'], 'released_native_lock_count': len(control['targets']),
            'released_working_lock_count': len(control['working_locks']), 'operation': control['operation'],
            'release_execution_id': control.get('release_execution_id'),
        }, source=source)
        validate_all(host, record, complete=True)
        host.store.complete(record['execution_id'], result, root._journal_digest.lower())
        return result
