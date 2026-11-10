"""Exact owner release for checkpoint locks not yet materialized in native files."""
from cad2gis.commands.models import Change
from cad2gis.design.models import Scenario
from cad2gis.design.staged_generation import with_stage_decisions
from cad2gis.design.stages import StageDecision
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

from .incremental_artifacts import (
    GENERATION_COMMANDS,
    ensure_source_reviews_supported,
    source_pointer,
)
from .stage_working import (
    _stage_job,
    _target,
    records,
    require_unlocked_options,
    review_decisions,
    working_impact,
)
from .working_state import state_of


def active_record(checkpoint, snapshot, candidate):
    latest = {}
    for decision in checkpoint.decisions:
        if decision.candidate_id == candidate:
            latest[decision.stage_run_id] = decision
    locks = [x for x in latest.values() if x.decision.value == 'LOCK']
    if len(locks) > 1:
        raise SceneError('CAPABILITY_UNAVAILABLE', reason='STAGE_LOCK_REFERENCE_AMBIGUOUS')
    if not locks:
        return None
    matches = [x for x in records(snapshot) if x['decision'] == locks[0].to_record()]
    if not matches:
        return None
    return matches[0]


def proposal_digests(source, candidate):
    result = {}
    for option, raw in source.raw_scenarios.items():
        scene = Scenario.from_record(raw)
        match = next((x for x in (*scene.candidate_objects, *scene.candidate_relations)
                      if x.candidate_id == candidate), None)
        if match is not None:
            result[option] = fingerprint(match.to_record())
    return result


def _unmaterialized_sources(host, selected, origin, candidate):
    digest = fingerprint(origin['decision'])
    pointers = []
    for record in host.store.records():
        if (
            record['state'] != 'COMPLETED' or record['result']['status'] != 'SUCCEEDED'
            or record['intent']['request']['command_id'] not in GENERATION_COMMANDS
        ):
            continue
        if record['plan']['native_semantic']['regeneration'].get('generator_contract') not in {'1.9', '1.10', '1.11'}:
            raise SceneError('CAPABILITY_UNAVAILABLE', reason='STAGE_LEGACY_GENERATION_ADAPTER_REQUIRED')
        source = selected if record['execution_id'] == selected.record['execution_id'] else host._generation_source(record['execution_id'])
        for scene in source.reviewed.scenarios:
            if scene.metadata.get('staged_manual_locks', {}).get(candidate, {}).get('decision_digest') == digest:
                raise SceneError('CAPABILITY_UNAVAILABLE', reason='STAGE_MATERIALIZED_LOCK_RELEASE_ADAPTER_REQUIRED')
        pointers.append(source_pointer(source))
    return sorted(pointers, key=lambda item: item['execution_id'])


def stage_unlock_plan(host, req, snapshot, params):
    source = host._generation_source(params['generation_execution_id'])
    ensure_source_reviews_supported(source)
    matches = [(option, candidate) for option, entries in source.binding['candidate_identity_map'].items()
               for candidate, identity in entries.items() if identity['candidate_uuid'] == params['candidate_uuid']]
    if len(matches) != 1:
        raise SceneError('NOT_FOUND', reason='GENERATED_STAGE_CANDIDATE_REQUIRED')
    _, candidate = matches[0]
    checkpoint = with_stage_decisions(source.checkpoint, decisions=review_decisions(host, source.checkpoint, snapshot))
    origin = active_record(checkpoint, snapshot, candidate)
    if origin is None:
        raise SceneError('INVALID_REQUEST', reason='STAGE_LOCK_NOT_FOUND')
    if fingerprint(origin) != params['lock_digest']:
        raise SceneError('VERSION_CONFLICT', reason='STAGE_LOCK_CHANGED')
    if origin['decision']['actor'] != host.actor_id:
        raise SceneError('INVALID_REQUEST', reason='REVIEW_LOCK_OWNER_CONFLICT')
    if proposal_digests(source, candidate) != origin['proposal_digests']:
        raise SceneError('VERSION_CONFLICT', reason='STAGE_LOCK_VALUE_CHANGED')
    require_unlocked_options(host, snapshot, (
        option for option, entries in source.binding['candidate_identity_map'].items()
        if candidate in entries
    ))
    materialization_sources = _unmaterialized_sources(host, source, origin, candidate)
    stage_params = {**params, 'stage_run_id': origin['decision']['stage_run_id'], 'decision': 'ACCEPT'}
    _target(source, stage_params)
    job = _stage_job(host, req, snapshot, stage_params, source, candidate)
    decision = StageDecision.from_record(job['decision'])
    with_stage_decisions(checkpoint, decisions=[decision])
    affected = sorted(item['candidate_uuid'] for entries in source.binding['candidate_identity_map'].values()
                      for key, item in entries.items() if key == candidate)
    state = state_of(snapshot)
    touched = working_impact(host, source, snapshot, candidate)
    state.dirty_uuids = sorted(set(state.dirty_uuids) | set(touched))
    review_record = {
        'request_id': str(req.request_id), 'generation_execution_id': params['generation_execution_id'],
        'source': job['source'], 'decision': decision.to_record(),
        'information': {'missing_information': [], 'responsible_role': None},
        'resolution_evidence_uuids': [], 'affected_candidate_uuids': affected,
        'business_input_digest': source.checkpoint.input_binding,
        'proposal_digests': proposal_digests(source, candidate),
        'released_stage_lock_digest': params['lock_digest'],
        'affected_working_uuids': touched,
    }
    state.stage_reviews.setdefault('decisions', []).append(review_record)
    release = {
        'kind': 'STAGE_REVIEW', 'request_id': str(req.request_id), 'source': source_pointer(source),
        'candidate_uuid': params['candidate_uuid'], 'released_lock_digest': params['lock_digest'],
        'original_lock': origin, 'decision': decision.to_record(),
        'materialization_sources': materialization_sources,
    }
    state.stage_reviews.setdefault('lock_releases', []).append(release)
    semantic = {'working_state': state.to_record(), 'requires_revalidation': True,
                'stage_unlock': release}
    diff = [Change(operation='UPDATE', target={'fw_uuid': host.bindings.project_uuid, 'object_type': 'PROJECT'},
                   field='$stage_lock', before={'lock': origin, 'lock_digest': params['lock_digest']},
                   after={'released_lock': release, 'affected_candidate_uuids': affected,
                          'working_state': state.to_record(), 'scope': 'ALL_OCCURRENCES'})]
    return semantic, diff
