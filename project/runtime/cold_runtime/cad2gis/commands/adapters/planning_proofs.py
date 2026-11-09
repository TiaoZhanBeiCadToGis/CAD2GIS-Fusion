"""Bounded read-only original protection proofs for the negotiated controls."""

from cad2gis.commands.v1_10 import LockProofData, LockProofParameters
from cad2gis.design.staged_generation import with_stage_decisions
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

from .incremental_artifacts import check_source_pointer, source_pointer
from .stage_unlock import active_record
from .stage_working import review_decisions
from .working_state import state_of


def read_proofs(host, request):
    req = None
    try:
        req = host.request_type.model_validate(request)
        if req.actor_id != host.actor_id or req.channel != host.allowed_channel:
            raise SceneError('AGENT_FORBIDDEN')
        params = LockProofParameters.model_validate(req.parameters).to_record()
        snapshot = host.read_snapshot()
        host._guard(req, snapshot)
        source = None
        pointer = None
        original = None
        native_lock = None
        selected_option = None
        if params['generation_execution_id'] is not None:
            source = host._generation_source(params['generation_execution_id'])
            pointer = source_pointer(source)
            matches = [(option, candidate) for option, entries in source.binding['candidate_identity_map'].items()
                       for candidate, identity in entries.items() if identity['candidate_uuid'] == params['candidate_uuid']]
            if len(matches) != 1:
                raise SceneError('NOT_FOUND', reason='GENERATED_STAGE_CANDIDATE_REQUIRED')
            option, candidate = matches[0]
            checkpoint = with_stage_decisions(source.checkpoint, decisions=review_decisions(
                host, source.checkpoint, snapshot, for_read=True,
            ))
            original = active_record(checkpoint, snapshot, candidate)
            scene_id = next(x.scenario.scenario_id for x in source.workspace.options if x.option_key == option)
            scene = next(x for x in source.reviewed.scenarios if x.scenario_id == scene_id)
            native_lock = scene.metadata.get('staged_manual_locks', {}).get(candidate)
        else:
            selected_option, candidate = host._resolve(params['candidate_uuid'], snapshot)
            native_lock = host._native().scenario(selected_option).metadata.get('staged_manual_locks', {}).get(candidate)
        state = state_of(snapshot)
        working = {}
        for key, lock in state.locks.items():
            try:
                option, cid = host._resolve(key, snapshot)
            except SceneError:
                continue
            if cid == candidate and (selected_option is None or selected_option == option):
                working[key] = fingerprint(lock)
        if len(working) > 100:
            raise SceneError('CAPABILITY_UNAVAILABLE', reason='LOCK_PROOF_SCOPE_LIMIT')
        proof = original if source else native_lock
        owner = original['decision']['actor'] if original else native_lock.get('actor') if native_lock else None
        data = LockProofData(
            candidate_uuid=params['candidate_uuid'], generation_execution_id=params['generation_execution_id'],
            native_candidate_id=candidate, lock_digest=fingerprint(proof) if proof else None,
            native_lock_digest=fingerprint(native_lock) if native_lock else None,
            working_lock_digests=working, lock_owner=owner,
            coordinated_release_supported=proof is not None,
        )
        if pointer:
            check_source_pointer(host, pointer)
        host._guard(req, host.read_snapshot())
        return host.result_type(request_id=req.request_id, command_id=req.command_id, status='SUCCEEDED',
                                data=data.to_record(), provenance='REAL', sample_kind=host.sample_kind,
                                input_role='WORKING_DESIGN')
    except (ValueError, TypeError, OSError) as exc:
        return host._fail(req, exc)
