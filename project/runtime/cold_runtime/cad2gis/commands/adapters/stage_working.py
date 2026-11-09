"""Durable stage intent overlays bound to a completed generation."""

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from cad2gis.commands.models import Change
from cad2gis.design.locking import interprocess_lock
from cad2gis.design.models import Scenario
from cad2gis.design.qgis_adapter import QgisReviewRequest
from cad2gis.design.review import ReviewService
from cad2gis.design.stage_decisions import project_stage_decisions
from cad2gis.design.staged_generation import (
    effective_input_binding,
    with_stage_decisions,
)
from cad2gis.design.stages import StageDecision
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError

from .generation_input import bindings_for, project_working_input
from .incremental_artifacts import (
    check_source_pointer,
    ensure_source_reviews_supported,
    source_pointer,
    source_reviews_require_adapter,
)
from .working_state import state_of


def require_unlocked_options(host, snapshot, option_keys):
    locks = state_of(snapshot).locks
    keys = set(option_keys)
    identities = {str(host.bindings.resolve('option', key)) for key in keys}
    identities.update(str(row.fw_uuid) for row in snapshot.package.objects
        if row.object_type == 'DESIGN_OPTION' and row.properties.get('option_key') in keys)
    if identities & locks.keys():
        raise SceneError('INVALID_REQUEST', reason='MANUAL_OPTION_LOCK_CONFLICT')


def records(snapshot):
    value = state_of(snapshot).stage_reviews.get("decisions", [])
    if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
        raise SceneError("VERSION_CONFLICT", reason="STAGE_REVIEW_STATE_INVALID")
    return value


def checkpoint_runs(checkpoint):
    native = checkpoint.result.native_result
    return tuple(native.common_stage_runs) + tuple(run for option in native.options for run in option.stage_runs)


def review_decisions(host, previous, snapshot, *, for_read=False):
    undone = set(state_of(snapshot).stage_reviews.get('undone_release_requests', []))
    incoming = [StageDecision.from_record(x["decision"]) for x in records(snapshot)
                if x['request_id'] not in undone]
    if previous is None:
        if incoming:
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="STAGED_REVIEW_BASE_REQUIRED")
        return ()
    known = {(x.stage_run_id, candidate) for x in checkpoint_runs(previous) for candidate in x.candidate_ids}
    archived = {fingerprint(x.to_record()) for x in previous.superseded_decisions}
    result = []
    for decision in incoming:
        if (decision.stage_run_id, decision.candidate_id) in known:
            result.append(decision)
        elif fingerprint(decision.to_record()) not in archived and not for_read:
            raise SceneError("VERSION_CONFLICT", reason="STAGED_REVIEW_BASE_CONFLICT")
    return tuple(result)


def review_contexts(checkpoint, snapshot, fallback):
    available = dict(fallback)
    for record in records(snapshot):
        decision = StageDecision.from_record(record["decision"])
        if decision.decision.value == "NEEDS_INFORMATION":
            available[fingerprint(decision.to_record())] = record["information"]
    latest = {}
    for decision in checkpoint.decisions:
        latest[(decision.stage_run_id, decision.candidate_id)] = decision
    result = {}
    for decision in latest.values():
        if decision.decision.value == "NEEDS_INFORMATION":
            key = fingerprint(decision.to_record())
            if key not in available:
                raise SceneError("CAPABILITY_UNAVAILABLE", reason="REGENERATION_STAGE_INFORMATION_CONTEXT_REQUIRED")
            result[key] = available[key]
    return result


def _target(source, params):
    matches = [(option, candidate) for option, entries in source.binding["candidate_identity_map"].items()
               for candidate, item in entries.items() if item["candidate_uuid"] == str(params["candidate_uuid"])]
    if len(matches) != 1:
        raise SceneError("NOT_FOUND", reason="GENERATED_STAGE_CANDIDATE_REQUIRED")
    option, candidate = matches[0]
    branch = next(x for x in source.checkpoint.result.native_result.options if x.objective == option)
    runs = (*source.checkpoint.result.native_result.common_stage_runs, *branch.stage_runs)
    if not any(x.stage_run_id == params["stage_run_id"] and candidate in x.candidate_ids for x in runs):
        raise SceneError("NOT_FOUND", reason="EXACT_STAGE_REFERENCE_REQUIRED")
    return option, candidate


def _stage_job(host, req, snapshot, params, source, candidate):
    parent = host.scratch_root / "stage_jobs"
    parent.mkdir(exist_ok=True)
    root = parent / str(req.request_id)
    if parent.is_symlink() or root.is_symlink():
        raise SceneError("INVALID_REQUEST", reason="STAGE_JOB_PATH_UNSAFE")
    with interprocess_lock(root):
        if root.exists():
            pins = verify_artifacts(root)
            job = _read_json(relative_file(root, "stage.json"))
            if pins["metadata"].get("job_digest") != fingerprint(job):
                raise SceneError("PREVIEW_MISMATCH", reason="STAGE_JOB_CHANGED")
            if job["request_digest"] != fingerprint(req) or job["snapshot_digest"] != fingerprint(snapshot):
                raise SceneError("IDEMPOTENCY_CONFLICT", reason="STAGE_REQUEST_CHANGED")
            if job["source"] != source_pointer(source):
                raise SceneError("VERSION_CONFLICT", reason="STAGED_SOURCE_REVIEW_CHANGED")
            return job
        decision = StageDecision(params["stage_run_id"], candidate, params["decision"],
                                 host.actor_id, params["reason"], datetime.now(timezone.utc))
        job = {"request_digest": fingerprint(req), "snapshot_digest": fingerprint(snapshot),
               "source": source_pointer(source), "decision": decision.to_record()}
        with TemporaryDirectory(prefix=".fw-stage-review-", dir=parent) as temporary:
            staging = Path(temporary) / "job"
            staging.mkdir()
            (staging / "stage.json").write_text(json.dumps(job, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            freeze_artifacts(staging, {"artifact_kind": "STAGE_REVIEW_INTENT", "job_digest": fingerprint(job)})
            staging.rename(root)
        return job


def stage_plan(host, req, snapshot, params):
    source = host._generation_source(params["generation_execution_id"])
    ensure_source_reviews_supported(source)
    _option, candidate = _target(source, params)
    state = state_of(snapshot)
    existing = review_decisions(host, source.checkpoint, snapshot)
    previous = with_stage_decisions(source.checkpoint, decisions=existing)
    prior = next((x for x in reversed(previous.decisions)
                  if (x.stage_run_id, x.candidate_id) == (params["stage_run_id"], candidate)), None)
    if params["decision"] == "LOCK":
        native_locks = [scene.metadata.get("staged_manual_locks", {}).get(candidate)
                        for scene in source.reviewed.scenarios
                        if candidate in scene.metadata.get("staged_manual_locks", {})]
        origin = fingerprint(prior.to_record()) if prior and prior.decision.value == "LOCK" else None
        if native_locks and (origin is None or any(lock.get("decision_digest") != origin for lock in native_locks)):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="STAGE_NATIVE_LOCK_SCOPE_ADAPTER_REQUIRED")
    if prior and prior.decision.value == "LOCK" and params["decision"] != "LOCK":
        raise SceneError("INVALID_REQUEST", reason="STAGE_LOCK_EXPLICIT_RELEASE_REQUIRED")
    if prior and prior.decision.value == "NEEDS_INFORMATION" and params["decision"] == "NEEDS_INFORMATION":
        proposed = StageDecision(params["stage_run_id"], candidate, params["decision"],
                                 host.actor_id, params["reason"], prior.decided_at)
        if proposed.business_digest == prior.business_digest:
            original = review_contexts(previous, snapshot, source.job["stage_decision_contexts"])[fingerprint(prior.to_record())]
            if original != {"missing_information": params["missing_information"], "responsible_role": params["responsible_role"]}:
                raise SceneError("INVALID_REQUEST", reason="STAGE_INFORMATION_INTENT_CHANGED")
    resolving = bool(prior and prior.decision.value == "NEEDS_INFORMATION" and params["decision"] == "ACCEPT")
    if not resolving:
        from .staged_artifacts import registration

        source.checkpoint.verify_current()
        if source.job["registration"] != registration(host.generation_template):
            raise SceneError("VERSION_CONFLICT", reason="STAGED_GENERATOR_CHANGED")
    if prior and prior.decision.value == "NEEDS_INFORMATION" and params["decision"] in {"ACCEPT", "LOCK"}:
        evidence = {str(x.fw_uuid): x for x in snapshot.package.evidence}
        if not params["resolution_evidence_uuids"]:
            raise SceneError("INVALID_REQUEST", reason="STAGE_RESOLUTION_EVIDENCE_REQUIRED")
        if not set(params["resolution_evidence_uuids"]) <= set(evidence):
            raise SceneError("NOT_FOUND", reason="STAGE_RESOLUTION_EVIDENCE_NOT_FOUND")
    projected = project_working_input(snapshot, host.generation_template, bindings=bindings_for(host),
                                     native_workspace=host._generation_workspace())
    if effective_input_binding(projected.request) != source.checkpoint.input_binding and not resolving:
        raise SceneError("VERSION_CONFLICT", reason="STAGED_CANDIDATE_STALE")
    if params["decision"] in {"REJECT", "NEEDS_INFORMATION"}:
        for scene in source.reviewed.scenarios:
            if any(x.candidate_id == candidate for x in (*scene.candidate_objects, *scene.candidate_relations)):
                ReviewService([scene]).preview(QgisReviewRequest(
                    scene.scenario_id, candidate, params["decision"], host.actor_id, params["reason"],
                    scene.input_version, scene.rule_version, missing_information=params["missing_information"],
                    responsible_role=params["responsible_role"],
                ))
    job = _stage_job(host, req, snapshot, params, source, candidate)
    proposed = StageDecision.from_record(job["decision"])
    reviewed = with_stage_decisions(previous, decisions=[proposed])
    decision = next(x for x in reversed(reviewed.decisions)
                    if (x.stage_run_id, x.candidate_id) == (proposed.stage_run_id, candidate))
    affected = sorted(item["candidate_uuid"] for entries in source.binding["candidate_identity_map"].values()
                      for key, item in entries.items() if key == candidate)
    from .stage_unlock import proposal_digests

    record = {
        "request_id": str(req.request_id), "generation_execution_id": params["generation_execution_id"],
        "source": job["source"], "decision": decision.to_record(),
        "information": {"missing_information": params["missing_information"], "responsible_role": params["responsible_role"]},
        "resolution_evidence_uuids": params["resolution_evidence_uuids"],
        "affected_candidate_uuids": affected, "business_input_digest": source.checkpoint.input_binding,
        "proposal_digests": proposal_digests(source, candidate),
        "affected_working_uuids": working_impact(host, source, snapshot, candidate),
    }
    old = state.to_record()
    state.stage_reviews.setdefault("decisions", []).append(record)
    fallback = dict(source.job["stage_decision_contexts"])
    if decision.decision.value == "NEEDS_INFORMATION":
        fallback[fingerprint(decision.to_record())] = record["information"]
    contexts = review_contexts(reviewed, snapshot, fallback)
    raw_options = tuple(replace(x, scenario=Scenario.from_record(source.raw_scenarios[x.option_key]))
                        for x in source.workspace.options)
    project_stage_decisions(reviewed, raw_options, contexts=contexts)
    state.dirty_uuids = sorted(set(state.dirty_uuids) | set(record["affected_working_uuids"]))
    semantic = {"working_state": state.to_record(), "requires_revalidation": True,
                "stage_review": record}
    diff = [Change(operation="UPDATE", target={"fw_uuid": host.bindings.project_uuid, "object_type": "PROJECT"},
                   field="$stage_review", before=old,
                   after={"stage_review": record, "affected_candidate_uuids": affected,
                          "working_state": state.to_record(), "scope": "ALL_OCCURRENCES"})]
    return semantic, diff


def stage_publication_guard(host, record):
    check_source_pointer(host, record["plan"]["native_semantic"]["stage_review"]["source"])


def working_impact(host, source, snapshot, candidate):
    known = {str(x.fw_uuid) for x in (*snapshot.package.objects, *snapshot.package.topology)}
    touched = set()
    for scope, entries in source.binding["candidate_identity_map"].items():
        for key, identity in entries.items():
            if key == candidate:
                touched.update(set(identity["source_uuids"]) & known)
                for kind in ("candidate", "candidate-relation"):
                    mapped = str(host.bindings.resolve(kind, candidate, scope=scope))
                    if mapped in known:
                        touched.add(mapped)
    if not touched:
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="STAGED_WORKING_IMPACT_REFERENCE_ADAPTER_REQUIRED")
    return sorted(touched)


def generation_rows(host, source, snapshot):
    from .stage_unlock import active_record

    decisions = review_decisions(host, source.checkpoint, snapshot, for_read=True)
    checkpoint = with_stage_decisions(source.checkpoint, decisions=decisions)
    contexts = review_contexts(checkpoint, snapshot, source.job["stage_decision_contexts"])
    raw_options = tuple(replace(x, scenario=Scenario.from_record(source.raw_scenarios[x.option_key]))
                        for x in source.workspace.options)
    options = project_stage_decisions(checkpoint, raw_options, contexts=contexts)
    scenes = {x.option_key: x.scenario for x in options}
    actual = {x.scenario_id: x for x in source.reviewed.scenarios}
    all_runs = checkpoint_runs(source.checkpoint)
    native_review_changed = source_reviews_require_adapter(source)
    rows = []
    for option, entries in source.binding["candidate_identity_map"].items():
        scenario = scenes[option]
        proposals = {x.candidate_id: x for x in (*scenario.candidate_objects, *scenario.candidate_relations)}
        source_scene = actual[scenario.scenario_id]
        source_candidates = {x.candidate_id: x for x in (*source_scene.candidate_objects, *source_scene.candidate_relations)}
        stage_choices = scenario.metadata.get("staged_review_choices", {})
        for candidate, identity in entries.items():
            proposal = proposals[candidate]
            choice = stage_choices.get(candidate, source_scene.metadata.get("staged_review_choices", {}).get(candidate))
            if choice is None:
                proposal = source_candidates[candidate]
            refs = {(x.stage_run_id, x.stage.value) for x in all_runs if candidate in x.candidate_ids}
            native_lock = source_scene.metadata.get("staged_manual_locks", {}).get(candidate)
            stage_lock = active_record(checkpoint, snapshot, candidate)
            design_status = proposal.design_status.value
            native_status = source_candidates[candidate].design_status.value
            if native_review_changed:
                statuses = {design_status, native_status}
                design_status = "REJECTED" if "REJECTED" in statuses else "NEEDS_INFORMATION" if "NEEDS_INFORMATION" in statuses else native_status
            rows.append({
                "candidate_uuid": identity["candidate_uuid"], "native_candidate_id": candidate,
                "option_key": option, "object_type": getattr(proposal, "feature_type", "TOPOLOGY_RELATION"),
                "stage_runs": [{"stage_run_id": key, "stage": stage} for key, stage in sorted(refs)],
                "design_status": design_status, "source_uuids": identity["source_uuids"],
                "unresolved_source_refs": identity["unresolved_source_refs"],
                "stage_decision": choice["decision"] if choice else None,
                "missing_information": choice["missing_information"] if choice else [],
                "responsible_role": choice["responsible_role"] if choice else None,
                "native_design_status": native_status,
                "lock_origin": "NATIVE" if native_lock is not None else "STAGE_REVIEW" if stage_lock else None,
                "persisted_lock_digest": fingerprint(native_lock) if native_lock is not None else fingerprint(stage_lock) if stage_lock else None,
            })
    return rows
