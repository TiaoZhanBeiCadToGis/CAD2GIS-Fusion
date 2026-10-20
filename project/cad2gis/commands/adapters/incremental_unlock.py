"""One coordinated native release and working-layer publication."""

from datetime import datetime, timezone

from cad2gis.commands.execution_store import stored_request, stored_result
from cad2gis.commands.models import Change
from cad2gis.design.engineering_workspace_review import EngineeringReviewPreview
from cad2gis.design.locking import interprocess_lock
from cad2gis.design.qgis_adapter import QgisReviewRequest
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

from .working_state import WorkingState, overlay, state_of


def native_release_preview(host, native, params, snapshot):
    option, candidate = host._resolve(params["candidate_uuid"], snapshot)
    scenario = native.scenario(option)
    intent = QgisReviewRequest(
        scenario.scenario_id, candidate, "UNLOCK", host.actor_id, params["reason"],
        scenario.input_version, scenario.rule_version, lock_digest=params["lock_digest"],
    )
    return EngineeringReviewPreview(
        session_id=native.session_id, workspace_id=native.workspace.workspace_id,
        workspace_business_digest=native.workspace.business_digest, option_key=option,
        candidate_id=candidate, expected_revision=native._revision(option),
        journal_digest=native._journal_digest, request=intent.to_record(),
        transaction=native._service.preview(intent),
    )


def unlock_plan(host, req, snapshot, params):
    native = host._native()
    preview = native_release_preview(host, native, params, snapshot)
    option, candidate = preview.option_key, preview.candidate_id
    state = state_of(snapshot)
    known = {str(x.fw_uuid): x for x in (*snapshot.package.objects, *snapshot.package.topology)}
    for key, lock in state.locks.items():
        if key not in known or not isinstance(lock, dict) or lock.get("value_digest") != fingerprint(known[key]):
            raise SceneError("VERSION_CONFLICT", reason="MANUAL_LOCK_VALUE_CHANGED")
    target = str(params["candidate_uuid"])
    manual = state.locks.get(target)
    if manual is not None:
        if params["working_lock_digest"] is None:
            raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_CONFLICT")
        if fingerprint(manual) != params["working_lock_digest"]:
            raise SceneError("VERSION_CONFLICT", reason="MANUAL_LOCK_CHANGED")
        if manual.get("actor_id") != host.actor_id:
            raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_OWNER_CONFLICT")
    elif params["working_lock_digest"] is not None:
        raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_NOT_FOUND")
    option_uuid = str(host.bindings.resolve("option", option))
    if option_uuid in state.locks:
        raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_CONFLICT")
    old_lock = preview.transaction["before"]["metadata"]["staged_manual_locks"][candidate]
    relations = {x["candidate_id"] for x in preview.transaction["before"]["candidate_relations"]}
    affected = [str(host.bindings.resolve(
        "candidate-relation" if key in relations else "candidate", key, scope=option,
    )) for key in preview.transaction["affected_object_ids"]]
    if not set(affected) <= set(known):
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="UNLOCK_IMPACT_REFERENCE_ADAPTER_REQUIRED")
    state.locks.pop(target, None)
    state.dirty_uuids = sorted(set(state.dirty_uuids) | set(affected))
    state.stage_reviews.setdefault("lock_releases", []).append({
        "request_id": str(req.request_id), "candidate_uuid": target,
        "native_option": option, "native_candidate_id": candidate,
        "native_lock": old_lock, "working_lock": manual,
        "actor_id": host.actor_id, "reason": params["reason"],
    })
    semantic = {
        "working_state": state.to_record(), "requires_revalidation": True,
        "unlock": {
            "native_preview": preview.transaction, "native_event_count": len(native._events),
            "native_files": dict(native.workspace.manifest["files"]),
            "native_workspace_id": native.workspace.workspace_id,
            "native_business_digest": native.workspace.business_digest,
            "candidate_uuid": target, "option_key": option, "candidate_id": candidate,
            "released_lock_digest": params["lock_digest"], "working_lock_released": manual is not None,
        },
    }
    diff = [Change(
        operation="UPDATE", target={"fw_uuid": target, "object_type": known[target].object_type
                                    if hasattr(known[target], "object_type") else "TOPOLOGY_RELATION"},
        field="$persisted_lock", before={"native_lock": old_lock, "working_lock": manual},
        after={"native_lock": None, "working_lock": None,
               "affected_candidate_uuids": affected, "requires_revalidation": True},
    )]
    return semantic, diff


def prepare_transaction(host, req, snapshot, params, semantic):
    native = host._native()
    preview = native_release_preview(host, native, params, snapshot)
    if preview.transaction != semantic["unlock"]["native_preview"]:
        raise SceneError("PREVIEW_MISMATCH")
    return native.prepare_transaction(preview)


def _exact_current(host, record, transaction):
    expected = record["plan"]["native_semantic"]["unlock"]
    native = host._native()
    matches = [x for x in native._events if x["transaction"]["decision_id"] == transaction["decision_id"]]
    if (
        len(matches) != 1 or matches[0]["transaction"] != transaction
        or len(native._events) != expected["native_event_count"] + 1
        or native._events[-1] != matches[0]
        or dict(native.workspace.manifest["files"]) != expected["native_files"]
        or native.workspace.workspace_id != expected["native_workspace_id"]
        or native.workspace.business_digest != expected["native_business_digest"]
    ):
        raise SceneError("TRANSACTION_FAILED", reason="UNLOCK_RECOVERY_CONFLICT")
    host._pending_parent(record, host.workspace_path)
    return native


def finish_unlock(host, record):
    plan = record["plan"]
    project = host.store.project()
    if project is None:
        raise SceneError("TRANSACTION_FAILED", reason="PROJECT_MIGRATION_REQUIRED")
    transaction = plan["prepared_extension_transaction"]
    expected = plan["native_semantic"]["unlock"]
    native = host._native()
    present = any(x["transaction"]["decision_id"] == transaction["decision_id"] for x in native._events)
    if not present:
        if (
            native.summary()["journal_digest"].lower() != plan["journal_before"]
            or len(native._events) != expected["native_event_count"]
            or dict(native.workspace.manifest["files"]) != expected["native_files"]
            or native.workspace.workspace_id != expected["native_workspace_id"]
            or native.workspace.business_digest != expected["native_business_digest"]
        ):
            raise SceneError("TRANSACTION_FAILED", reason="UNLOCK_NATIVE_DRIFT")
        try:
            if datetime.fromisoformat(plan["expires_at"]) <= datetime.now(timezone.utc):
                raise SceneError("PREVIEW_EXPIRED")
            if plan["engine_digest"] != host._engine():
                raise SceneError("VERSION_CONFLICT", reason="REVIEW_ENGINE_CHANGED")
            source = host._unapplied_context(record, project)
            audits = [host._audit(stored_result(x["result"]), x["intent"]) for x in host.store.records()]
            snapshot = host._view(source, project, audits)
            req = stored_request(record["intent"]["request"])
            semantic, _ = unlock_plan(host, req, snapshot, plan["params"])
            if semantic != plan["native_semantic"]:
                raise SceneError("PREVIEW_MISMATCH")
            native = host._native(write=True)
            preview = native_release_preview(host, native, plan["params"], snapshot)

            def guard():
                if host.failure_hook:
                    host.failure_hook("before_native_publish")
                host._publishing_parent(record, project, host.workspace_path)

            native._apply_decision(preview, prepared_transaction=transaction, publication_guard=guard)
        except SceneError as exc:
            return host._context_failure(record, project, exc)
        if host.failure_hook:
            host.failure_hook("after_native_write")
    with interprocess_lock(native._journal_path):
        _exact_current(host, record, transaction)
        if host.failure_hook:
            host.failure_hook("before_receipt")
        native = _exact_current(host, record, transaction)
        source = host._source()
        state = WorkingState.model_validate(plan["native_semantic"]["working_state"])
        status = host._recompute_status(state, overlay(source, state).package, host._engine())
        data = {
            "working_digest": fingerprint(state), "affected_object_count": len(state.dirty_uuids),
            "locked_object_count": len(state.locks), "recompute_status": status,
            "missing_items": ["ENGINEERING_GRADE_NOT_CERTIFIED"], "requires_revalidation": True,
            "candidate_uuid": expected["candidate_uuid"], "released_lock_digest": expected["released_lock_digest"],
            "working_lock_released": expected["working_lock_released"],
            "released_scope": "REGISTERED_NATIVE",
            "decision_id": transaction["decision_id"], "native_option_key": expected["option_key"],
            "native_revision_before": transaction["revision_before"], "native_revision_after": transaction["revision_after"],
        }
        result = host._result(record, project, native._journal_digest.lower(), data, source=source)
        _exact_current(host, record, transaction)
        host.store.complete(record["execution_id"], result, native._journal_digest.lower())
        return result
