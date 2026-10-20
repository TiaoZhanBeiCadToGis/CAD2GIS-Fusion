"""Real versioned stage review, owner releases and restart-safe partial runs."""

import importlib.util
from dataclasses import replace
from uuid import uuid4

import pytest

from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from tests.commands.test_staged_project import service as staged_service
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def service(tmp_path, eja02_design, *, old=None, path=None, actor=None):
    assert importlib.util.find_spec("cad2gis.commands.adapters.incremental"), (
        "managed incremental review adapter missing"
    )
    from cad2gis.commands.adapters.incremental import IncrementalProjectService

    old = old or staged_service(tmp_path, eja02_design)
    return IncrementalProjectService(
        path or old.workspace_path, old.bindings, actor_id=actor or old.actor_id,
        allowed_channel=old.allowed_channel, sample_kind=old.sample_kind,
        scratch_root=old.scratch_root, export_root=old.export_root,
        conversion_service=old.conversion_service, network_service=old.network_service,
        impact_service=old.impact_service, project_crs_confirmation=old.project_crs_confirmation,
        generation_template=old.generation_template, generation_root=old.generation_root,
    )


def request(value, command, params):
    from cad2gis.commands.v1_9 import CommandRequestV1_9

    return CommandRequestV1_9(request_id=uuid4(), command_id=command,
                             actor_id=value.actor_id, channel=value.allowed_channel,
                             context=value.read_snapshot().context(), parameters=params)


def approve(value, command, params):
    from cad2gis.commands.v1_9 import CommandExecutionV1_9

    req = request(value, command, params)
    preview = ReviewCommandProvider(service=value).preview(req)
    assert preview.status == "PREVIEW", preview.error.to_record() if preview.error else preview.to_record()
    execution = CommandExecutionV1_9(
        execution_id=uuid4(), request=req, preview_id=preview.preview.preview_id,
        diff_sha256=preview.preview.diff_sha256,
        artifact_binding_sha256=preview.preview.artifact_binding_sha256,
        approved_by=value.actor_id, approval_reason="Exact isolated research approval",
    )
    return execution, preview


def execute(value, command, params):
    execution, preview = approve(value, command, params)
    result = value.execute(execution)
    assert result.status == "SUCCEEDED", result.error.to_record() if result.error else result.to_record()
    assert value.execute(execution) == result
    assert result.receipt.scene_fingerprint == value.read_snapshot().context().scene_fingerprint
    return result, execution, preview


def generated(value):
    execute(value, "project.migrate_review", {})
    result, execution, _ = execute(value, "design.regenerate_working_copy", {
        "output_name": "initial_copy", "reason": "Effective initial generation",
    })
    return result, execution


def read_generation(value, execution_id, **filters):
    result = ReviewCommandProvider(service=value).request(request(value, "design.read_generation", {
        "generation_execution_id": str(execution_id), **filters,
    }))
    assert result.status == "SUCCEEDED", result.to_record()
    return result


def stage_params(value, execution_id, decision, **changes):
    result = read_generation(value, execution_id, stage="PBO_PLANNING", limit=1)
    item = result.data["items"][0]
    run = next(x for x in item["stage_runs"] if x["stage"] == "PBO_PLANNING")
    return {
        "generation_execution_id": str(execution_id), "candidate_uuid": item["candidate_uuid"],
        "stage_run_id": run["stage_run_id"], "decision": decision,
        "reason": "Explicit original stage decision", "apply_to_all_occurrences": True,
        **changes,
    }


def locked_service(tmp_path, eja02_design):
    from cad2gis.design.engineering_workspace import write_engineering_workspace
    from cad2gis.design.engineering_workspace_adapter import build_engineering_options
    from cad2gis.design.stages import AssistedDesignStage
    from tests.design.workspace_source_fixture import bind_public_source

    old = staged_service(tmp_path, eja02_design)
    original = old._native().workspace
    result, _ = eja02_design
    result = bind_public_source(replace(result, request=old.generation_template), original.source_gpkg)
    options = build_engineering_options(result, old.scoring_policy)
    run = next(x for x in result.native_result.common_stage_runs
               if x.stage is AssistedDesignStage.PBO_PLANNING)
    candidate = next(x for x in options[0].scenario.candidate_objects if x.candidate_id in run.candidate_ids)
    lock = {"actor": old.actor_id, "reason": "Verified original persisted lock",
            "stage_run_id": run.stage_run_id, "value_digest": fingerprint(candidate.to_record())}
    options[0].scenario.metadata["staged_manual_locks"] = {candidate.candidate_id: lock}
    workspace = write_engineering_workspace(
        result, options, original.source_gpkg, tmp_path / "locked_workspace",
        output_crs=original.output_crs, generated_at=result.request.generated_at,
    )
    value = service(tmp_path, eja02_design, old=old, path=workspace.path)
    execute(value, "project.migrate_review", {})
    option = options[0].candidate_package.option_key
    key = value.bindings.resolve("candidate", candidate.candidate_id, scope=option)
    return value, str(key), option, candidate.candidate_id, lock


def test_fresh_generation_exposes_bound_paginated_stage_candidates(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    result, execution = generated(value)
    assert "INPUT_AUDIT" in result.data["executed_stages"]
    first = read_generation(value, execution.execution_id, limit=1)
    second = read_generation(value, execution.execution_id, offset=1, limit=1)
    assert first.page.next_offset == 1 and first.page.total > 1
    assert len(first.data["items"]) == len(second.data["items"]) == 1
    assert first.data["items"][0]["candidate_uuid"] != second.data["items"][0]["candidate_uuid"]
    assert first.data["checkpoint_digest"] == result.data["checkpoint_digest"]
    assert first.data["publication_status"] == "NOT_PUBLISHED"


def test_restart_and_audit_only_lock_change_keep_actual_upstream_cache(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    first, initial = generated(value)
    fact = next(x for x in value.read_snapshot().package.objects
                if x.object_type == "IMB" and x.state == "FACT")
    execute(value, "review.set_manual_lock", {
        "object_uuids": [str(fact.fw_uuid)], "locked": True, "reason": "Keep surveyed fact",
    })
    reopened = service(tmp_path, eja02_design, old=value)
    assert reopened._generation_cache == {}
    result, execution, _ = execute(reopened, "design.regenerate_affected", {
        "base_execution_id": str(initial.execution_id), "changed_stages": ["CARRIER_ROUTING"],
        "output_name": "partial_copy", "reason": "Only downstream routing changes",
    })
    assert result.data["executed_stages"] == ["CARRIER_ROUTING", "CABLE_CAPACITY", "FINAL_REVIEW"]
    assert result.data["business_input_digest"] == first.data["business_input_digest"]
    assert result.data["effective_input_digest"] != first.data["effective_input_digest"]
    assert result.data["locked_object_count"] == 1
    assert reopened.generated_workspace(execution.execution_id).options


def test_stage_rejection_is_durable_and_visible_without_approving_native_output(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    params = stage_params(value, initial.execution_id, "REJECT")
    result, _, _ = execute(value, "review.apply_stage_decision", params)
    assert result.data["stage_decision"]["decision"] == "REJECT"
    assert len(result.data["affected_candidate_uuids"]) == 3
    reopened = service(tmp_path, eja02_design, old=value)
    output = read_generation(reopened, initial.execution_id, candidate_uuid=params["candidate_uuid"])
    assert output.data["items"][0]["design_status"] == "REJECTED"
    assert not reopened._native()._events
    bad = ReviewCommandProvider(service=reopened).preview(request(reopened, "review.apply_stage_decision", {
        **params, "decision": "ACCEPT",
    }))
    assert bad.status == "FAILED"
    assert bad.error.details["reason"] == "STAGE_DECISION_TRANSITION_INVALID"


def test_information_blocks_downstream_until_explicit_resolution_then_reuses_cache(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    params = stage_params(value, initial.execution_id, "NEEDS_INFORMATION",
                          missing_information=["Duct capacity inspection"], responsible_role="SITE_ENGINEER")
    execute(value, "review.apply_stage_decision", params)
    blocked = ReviewCommandProvider(service=value).preview(request(value, "design.regenerate_affected", {
        "base_execution_id": str(initial.execution_id), "changed_stages": ["CARRIER_ROUTING"],
        "output_name": "blocked_copy", "reason": "Do not skip missing information",
    }))
    assert blocked.status == "FAILED"
    assert blocked.error.details["reason"] == "STAGED_RECOMPUTE_BLOCKED"
    missing = {**params, "decision": "ACCEPT", "missing_information": [], "responsible_role": None}
    denied = ReviewCommandProvider(service=value).preview(request(value, "review.apply_stage_decision", missing))
    assert denied.status == "FAILED" and denied.error.details["reason"] == "STAGE_RESOLUTION_EVIDENCE_REQUIRED"
    evidence = value.read_snapshot().package.evidence[0]
    execute(value, "review.apply_stage_decision", {
        **missing, "resolution_evidence_uuids": [str(evidence.fw_uuid)],
        "reason": "Review the cited evidence for research continuation; retain its original grade",
    })
    result, _, _ = execute(value, "design.regenerate_affected", {
        "base_execution_id": str(initial.execution_id), "changed_stages": ["CARRIER_ROUTING"],
        "output_name": "resolved_partial", "reason": "Resume explicitly resolved stage",
    })
    assert result.data["executed_stages"] == ["CARRIER_ROUTING", "CABLE_CAPACITY", "FINAL_REVIEW"]
    assert result.data["construction_grade"] is False


def test_old_host_refuses_stage_working_state_it_cannot_enforce(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    execute(value, "review.apply_stage_decision", stage_params(value, initial.execution_id, "REJECT"))
    old = staged_service(tmp_path, eja02_design, old=value)
    with pytest.raises(SceneError) as error:
        old.read_snapshot()
    assert error.value.details["reason"] == "STAGE_REVIEW_ADAPTER_REQUIRED"


def test_unresolved_generated_candidate_uuid_cannot_record_a_stage_choice(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    _, initial = generated(value)
    params = stage_params(value, initial.execution_id, "REJECT", candidate_uuid=str(uuid4()))
    before = value.store.project()["revision"]
    result = ReviewCommandProvider(service=value).preview(request(value, "review.apply_stage_decision", params))
    assert result.status == "FAILED" and result.error.code == "NOT_FOUND"
    assert value.store.project()["revision"] == before


@pytest.mark.parametrize("window", ["after_native_write", "before_receipt"])
def test_unlock_both_lock_layers_recovers_exactly_after_native_publication(tmp_path, eja02_design, window):
    value, key, option, candidate, lock = locked_service(tmp_path, eja02_design)
    execute(value, "review.set_manual_lock", {"object_uuids": [key], "locked": True, "reason": "Second protection"})
    state_lock = value.read_snapshot().source_binding["working_state"]["locks"][key]
    params = {"candidate_uuid": key, "lock_digest": fingerprint(lock), "reason": "Explicit original-owner release"}
    rejected = ReviewCommandProvider(service=value).preview(request(value, "review.unlock_persisted", params))
    assert rejected.status == "FAILED" and rejected.error.details["reason"] == "MANUAL_LOCK_CONFLICT"
    params["working_lock_digest"] = fingerprint(state_lock)
    execution, _ = approve(value, "review.unlock_persisted", params)
    value.failure_hook = lambda stage: (_ for _ in ()).throw(OSError("interrupted")) if stage == window else None
    failed = value.execute(execution)
    assert failed.data["execution_state"] == "PENDING_RECOVERY"
    with pytest.raises(SceneError):
        value.read_snapshot()
    reopened = service(tmp_path, eja02_design, old=value)
    result = reopened.recover(execution.execution_id)
    assert result.status == "SUCCEEDED", result.to_record()
    assert reopened.execute(execution) == result
    assert result.receipt.revision_before == 2 and result.receipt.revision_after == 3
    assert result.data["requires_revalidation"] is True
    assert candidate not in reopened._native().scenario(option).metadata["staged_manual_locks"]
    assert key not in reopened.read_snapshot().source_binding["working_state"]["locks"]
    assert len(reopened._native()._events) == 1


def test_original_lock_owner_is_required_by_managed_unlock(tmp_path, eja02_design):
    value, key, _, _, lock = locked_service(tmp_path, eja02_design)
    another = service(tmp_path, eja02_design, old=value, actor="another-designer")
    result = ReviewCommandProvider(service=another).preview(request(another, "review.unlock_persisted", {
        "candidate_uuid": key, "lock_digest": fingerprint(lock), "reason": "Cannot release another owner",
    }))
    assert result.status == "FAILED" and result.error.details["reason"] == "REVIEW_LOCK_OWNER_CONFLICT"
    assert another.store.project()["revision"] == 1


def test_changed_lock_proof_is_rejected_before_managed_reservation(tmp_path, eja02_design):
    value, key, _, _, _ = locked_service(tmp_path, eja02_design)
    result = ReviewCommandProvider(service=value).preview(request(value, "review.unlock_persisted", {
        "candidate_uuid": key, "lock_digest": "0" * 64, "reason": "Do not silently rebind source",
    }))
    assert result.status == "FAILED" and result.error.details["reason"] == "REVIEW_LOCK_CHANGED"
    assert value.store.records(pending=True) == []
