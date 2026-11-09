"""Append-only optical installation compensation; never rewind the G3 journal."""

import json

from cad2gis.commands.execution_store import stored_result
from cad2gis.commands.models import Change
from cad2gis.scene.conversion_artifacts import relative_file, verify_artifacts
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError

from .optical_protection import protected_value
from .survey import _sha
from .working_state import WorkingState, overlay, state_of


def before_installation(host, record):
    """Read committed proof by its exact approval pin, not its expired grant."""
    intent = record["intent"]
    root = host._path(intent["preview_id"])
    pins = verify_artifacts(root)
    job = _read_json(relative_file(root, "job.json"))
    if (_sha(relative_file(root, "conversion_bundle.json")) != intent["artifact_binding_sha256"]
            or pins["metadata"] != {"artifact_kind": "REVIEW_PREVIEW", "preview_id": intent["preview_id"],
                                     "job_digest": fingerprint(job)}
            or job["request"] != intent["request"] or job["request_digest"] != fingerprint(intent["request"])
            or job["project_uuid"] != str(host.bindings.project_uuid)
            or job["actor_id"] != intent["request"]["actor_id"]
            or fingerprint(job["diff"]) != intent["diff_sha256"]
            or job["native_semantic"] != record["plan"]["native_semantic"]
            or len(job["diff"]) != 1 or job["diff"][0]["field"] != "$optical_current"):
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_UNDO_COMMITTED_PROOF_CHANGED")
    return WorkingState.model_validate(job["diff"][0]["before"])


def compensate(current, before, after, req):
    selected = after.stage_reviews.get("installed_optical")
    if not selected or current.stage_reviews.get("installed_optical") != selected:
        raise SceneError("VERSION_CONFLICT", reason="OPTICAL_UNDO_CURRENT_INSTALLATION_CHANGED")
    previous = before.stage_reviews.get("installed_optical")
    removed = set(selected["record_digests"])
    restored = set(previous["record_digests"]) if previous else set()
    records = {str(r.fw_uuid): r for r in [*current.objects, *current.topology]}
    if any(k not in records or fingerprint(records[k]) != v for k, v in selected["record_digests"].items()):
        raise SceneError("VERSION_CONFLICT", reason="OPTICAL_UNDO_OWNED_VALUE_CHANGED")
    desired = {str(r.fw_uuid): r for r in [*before.objects, *before.topology] if str(r.fw_uuid) in restored}
    if restored != desired.keys() or (restored - removed) & records.keys():
        raise SceneError("VERSION_CONFLICT", reason="OPTICAL_UNDO_RESTORE_COLLISION")

    def references(value):
        if isinstance(value, dict): return any(references(v) for v in value.values())
        if isinstance(value, list): return any(references(v) for v in value)
        return isinstance(value, str) and value in removed

    if any(references(row.to_record()) for key, row in records.items() if key not in removed):
        raise SceneError("VERSION_CONFLICT", reason="OPTICAL_UNDO_LATER_REFERENCE_CONFLICT")
    result = current.model_copy(deep=True)
    for key, lock in result.locks.items():
        if key not in removed: continue
        old, new = records[key], desired.get(key)
        if (new is None or fingerprint(old) != lock.get("value_digest")
                or protected_value(old) != protected_value(new)):
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_UNDO_LATER_LOCK_CONFLICT")
        result.locks[key] = {**lock, "value_digest": fingerprint(new), "optical_undo_rebound_by_request": str(req.request_id)}
    for name in ("objects", "topology", "evidence", "issues", "sources"):
        field = "source_uuid" if name == "sources" else "fw_uuid"
        def identities(selection, name=name):
            if not selection: return set()
            if name == "sources": return {selection["source_uuid"]}
            if name == "evidence": return set(selection["evidence_uuids"])
            if name == "issues": return set(selection["issue_uuids"])
            return set(selection["record_digests"])
        old_ids, new_ids = identities(selected), identities(previous)
        current_rows = getattr(result, name)
        expected_rows = {str(getattr(r, field)): r for r in getattr(after, name) if str(getattr(r, field)) in old_ids}
        actual_rows = {str(getattr(r, field)): r for r in current_rows if str(getattr(r, field)) in old_ids}
        if actual_rows != expected_rows:
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_UNDO_PROVENANCE_CHANGED")
        additions = [r.model_copy(deep=True) for r in getattr(before, name) if str(getattr(r, field)) in new_ids]
        kept = [r for r in current_rows if str(getattr(r, field)) not in old_ids]
        if {str(getattr(r, field)) for r in kept} & new_ids:
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_UNDO_RESTORE_COLLISION")
        setattr(result, name, kept + additions)
    if previous: result.stage_reviews["installed_optical"] = previous
    else: result.stage_reviews.pop("installed_optical", None)
    result.imports.pop("OPTICAL:" + selected["installation_request_id"], None)
    result.imports["OPTICAL_UNDO:" + str(req.request_id)] = {
        "installation_request_id": selected["installation_request_id"], "actor_id": req.actor_id,
        "construction_grade": False, "missing_items": ["ENGINEERING_GRADE_NOT_CERTIFIED"]}
    result.dirty_uuids = sorted(set(result.dirty_uuids) | removed | restored)
    result.recomputation = None
    return result


def _source_guard(host, snapshot):
    from .optical_artifacts import artifact_root, registration
    from .optical_committed import _attested_job, current_carrier

    state = state_of(snapshot)
    selected = state.stage_reviews.get("installed_optical")
    if not selected: return
    job = _attested_job(host, artifact_root(host, selected["artifact_ref"]),
        selected["artifact_manifest_sha256"], selected["actor_id"], "OPTICAL_WORKING_PREVIEW")
    # Unrelated working locks are preserved byte-for-byte by compensation.
    state.locks = {k: v for k, v in state.locks.items() if k in selected["record_digests"]}
    snapshot = snapshot.model_copy(deep=True)
    snapshot.source_binding["working_state"] = state.to_record()
    policy = registration(host, job["params"]["optical_policy_ref"])
    _, projection, baseline, basis = current_carrier(host, snapshot, policy)
    if basis.get("local_regeneration"):
        raise SceneError("VERSION_CONFLICT", reason="OPTICAL_UNDO_SOURCE_CHANGED")
    from cad2gis.design.echo.optical_models import OpticalProblem, OpticalSolution
    from cad2gis.design.echo.optical_projection import build_optical_problem
    from cad2gis.design.echo.optical_verify import verify_optical

    problem = OpticalProblem.model_validate(job["problem"])
    expected = build_optical_problem(projection, baseline, policy.rules, fixed_branches=problem.fixed_branches,
        fixed_cables=problem.fixed_cables, fixed_cable_loads=problem.fixed_cable_loads)
    if (fingerprint(policy) != job["rules_digest"] or expected.to_record() != problem.to_record()
            or verify_optical(problem, OpticalSolution.model_validate(job["result"]["solution"])).status != "PASS"):
        raise SceneError("VERSION_CONFLICT", reason="OPTICAL_UNDO_RULES_OR_SOLUTION_CHANGED")


def undo_plan(host, req, snapshot, params):
    from .optical_current import current_source

    matches = [r for r in host.store.records() if r["execution_id"] == params["installation_execution_id"]]
    if len(matches) != 1:
        raise SceneError("NOT_FOUND", reason="OPTICAL_UNDO_COMPLETED_INSTALLATION_REQUIRED")
    record = matches[0]
    original = record["intent"]["request"]
    if (record["state"] != "COMPLETED" or original["command_id"] != "design.install_optical"
            or stored_result(record["result"]).status != "SUCCEEDED"):
        raise SceneError("INVALID_REQUEST", reason="OPTICAL_UNDO_COMPLETED_INSTALLATION_REQUIRED")
    if original["actor_id"] != req.actor_id:
        raise SceneError("AGENT_FORBIDDEN", reason="OPTICAL_UNDO_INSTALLER_REQUIRED")
    _source_guard(host, snapshot)
    current = state_of(snapshot)
    before = before_installation(host, record)
    after = WorkingState.model_validate(record["plan"]["native_semantic"]["working_state"])
    state = compensate(current, before, after, req)
    encoded = state.to_record()
    if len(json.dumps(encoded, allow_nan=False).encode("utf-8")) > 24 * 1024 * 1024:
        raise SceneError("INVALID_REQUEST", reason="WORKING_STATE_SIZE_LIMIT")
    previous = state.stage_reviews.get("installed_optical")
    restored = overlay(current_source(host._source(), previous) if previous else host._source(), state)
    _source_guard(host, restored)
    semantic = {"working_state": encoded, "requires_revalidation": True,
        "optical_undo": {"installation_execution_id": params["installation_execution_id"],
            "restored_installation_request_id": previous["installation_request_id"] if previous else None}}
    return semantic, [Change(operation="UPDATE", target={"fw_uuid": host.bindings.project_uuid,
        "object_type": "PROJECT"}, field="$optical_current", before=current.to_record(), after=encoded)]
