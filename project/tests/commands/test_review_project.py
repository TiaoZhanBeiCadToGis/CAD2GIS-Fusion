from uuid import uuid4

import pytest

from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.v1_5 import CommandExecutionV1_5, CommandRequestV1_5
from cad2gis.design.review import ReviewError
from cad2gis.scene.service import SceneError
from tests.design.test_engineering_workspace_review import _workspace
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414 -- pytest fixture
)
from tests.design.test_review_execution_bridge import files
from tests.topology.test_assembly import uid


def service(tmp_path, eja02_design, *, path=None, hook=None):
    from cad2gis.commands.adapters.review import ReviewProjectService

    path = path or _workspace(tmp_path, eja02_design)
    return ReviewProjectService(
        path,
        IdentityBindings(uid(900), "synthetic-review-project"),
        actor_id="designer",
        allowed_channel="SCRIPT",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "review-previews",
        failure_hook=hook,
    )


def request(value, command="project.migrate_review", params=None):
    return CommandRequestV1_5(
        request_id=uuid4(),
        command_id=command,
        actor_id="designer",
        channel="SCRIPT",
        context=value.read_snapshot().context(),
        parameters=params or {},
    )


def execution(req, preview, **kwargs):
    values = {
        "execution_id": uuid4(),
        "request": req,
        "preview_id": preview.preview.preview_id,
        "diff_sha256": preview.preview.diff_sha256,
        "artifact_binding_sha256": preview.preview.artifact_binding_sha256,
        "approved_by": "designer",
        "approval_reason": "human logical review",
    }
    values.update(kwargs)
    return CommandExecutionV1_5(**values)


def migrate(value):
    req = request(value)
    preview = value.preview(req)
    result = value.execute(execution(req, preview))
    assert result.status == "SUCCEEDED"
    return result


def candidate(value):
    snapshot = value.read_snapshot()
    return next(
        x.fw_uuid
        for x in snapshot.package.objects
        if "legacy_candidate_id" in x.properties
        and x.object_type != "RELATION_CANDIDATE"
    )


def test_read_and_preview_do_not_migrate_repair_or_write_workspace(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design)
    original = files(value.workspace_path)
    assert value.read_snapshot().package.revision == 0
    req = request(value)
    preview = value.preview(req)
    assert preview.preview.requires_approval
    assert not value.store.path.exists()
    assert files(value.workspace_path) == original
    result = value.execute(execution(req, preview, approved_by=None))
    assert result.error.code == "APPROVAL_REQUIRED"
    assert not value.store.path.exists()


def test_migration_and_review_have_distinct_project_and_native_revisions(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design)
    original = migrate(value)
    assert original.receipt.revision_after == 1
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "checked logical candidate",
        },
    )
    preview = value.preview(req)
    exec_req = execution(req, preview)
    result = value.execute(exec_req)
    assert result.receipt.revision_before == 1 and result.receipt.revision_after == 2
    assert (
        result.data["native_revision_before"] == 0
        and result.data["native_revision_after"] == 1
    )
    assert value.execute(exec_req).to_record() == result.to_record()
    restarted = service(tmp_path, eja02_design, path=value.workspace_path)
    assert restarted.execute(exec_req).to_record() == result.to_record()
    assert restarted.result(exec_req.execution_id).to_record() == result.to_record()
    assert restarted.read_snapshot().package.revision == 2


def test_old_preview_is_rejected_without_a_second_native_event(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    migrate(value)
    params = {
        "candidate_uuid": str(candidate(value)),
        "action": "ACCEPT",
        "reason": "checked",
    }
    req = request(value, "review.apply_decision", params)
    first, second = (
        value.preview(req),
        value.preview(request(value, "review.apply_decision", params)),
    )
    assert value.execute(execution(req, first)).status == "SUCCEEDED"
    stale_req = req.model_copy(update={"request_id": uuid4()})
    result = value.execute(execution(stale_req, second))
    assert result.error.code in {"REVISION_CONFLICT", "VERSION_CONFLICT"}
    assert value.store.project()["revision"] == 2


def test_crash_after_native_log_is_recovered_without_duplicate_review(
    tmp_path, eja02_design
):
    def fail(stage):
        if stage == "after_native_write":
            raise OSError("injected receipt failure")

    value = service(tmp_path, eja02_design, hook=fail)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "checked",
        },
    )
    exec_req = execution(req, value.preview(req))
    failed = value.execute(exec_req)
    assert failed.error.code == "TRANSACTION_FAILED" and failed.receipt is None
    assert value.store.get(exec_req.execution_id)["state"] == "PENDING"
    with pytest.raises(SceneError):
        value.read_snapshot()
    restarted = service(tmp_path, eja02_design, path=value.workspace_path)
    recovered = restarted.recover(exec_req.execution_id)
    assert recovered.status == "SUCCEEDED" and recovered.receipt.revision_after == 2
    assert restarted.result(exec_req.execution_id).to_record() == recovered.to_record()
    from cad2gis.design.engineering_workspace_review import (
        read_engineering_review_snapshot,
    )

    assert read_engineering_review_snapshot(value.workspace_path).event_count == 1


def test_modify_undo_keep_monotonic_revision_and_actual_patch(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    migrate(value)
    target = candidate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(target),
            "action": "MODIFY",
            "reason": "manual edit",
            "proposed_changes": {"attributes": {"design_note": "checked"}},
        },
    )
    result = value.execute(execution(req, value.preview(req)))
    assert result.status == "SUCCEEDED" and result.data["requires_revalidation"]
    obj = next(x for x in value.read_snapshot().package.objects if x.fw_uuid == target)
    assert obj.properties["design_note"] == "checked"
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(target),
            "action": "UNDO",
            "reason": "undo edit",
            "decision_id": result.data["decision_id"],
        },
    )
    undone = value.execute(execution(req, value.preview(req)))
    assert undone.receipt.revision_after == 3
    assert (
        "design_note"
        not in next(
            x for x in value.read_snapshot().package.objects if x.fw_uuid == target
        ).properties
    )


def test_agent_and_wrong_actor_are_denied_before_any_migration(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    req = request(value)
    req.channel = "AGENT"
    assert value.preview(req).error.code == "AGENT_FORBIDDEN"
    req.channel = "SCRIPT"
    req.actor_id = "other"
    assert value.preview(req).error.code == "AGENT_FORBIDDEN"
    assert not value.store.path.exists()


@pytest.mark.parametrize("operation", ["execute", "result", "recover"])
def test_completed_receipts_cannot_cross_registered_project_namespace(
    tmp_path, eja02_design, operation
):
    from cad2gis.commands.adapters.review import ReviewProjectService

    value = service(tmp_path, eja02_design)
    req = request(value)
    exec_req = execution(req, value.preview(req))
    assert value.execute(exec_req).status == "SUCCEEDED"
    foreign = ReviewProjectService(
        value.workspace_path,
        IdentityBindings(uid(901), "other-project"),
        actor_id="designer",
        allowed_channel="SCRIPT",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "foreign",
    )
    if operation == "execute":
        assert foreign.execute(exec_req).error.code == "CONTEXT_MISMATCH"
    else:
        with pytest.raises(SceneError) as exc:
            getattr(foreign, operation)(exec_req.execution_id)
        assert exc.value.code == "CONTEXT_MISMATCH"


def test_native_change_between_migration_guard_and_commit_requires_new_preview(
    tmp_path, eja02_design, monkeypatch
):
    from cad2gis.design.engineering_workspace_review import EngineeringReviewSession

    value = service(tmp_path, eja02_design)
    req = request(value)
    exec_req = execution(req, value.preview(req))
    original = value._migrate

    def changed(*args, **kwargs):
        native = EngineeringReviewSession.open(value.workspace_path)
        option = native.options()[0]
        proposal = native.scenario(option).candidate_objects[0].candidate_id
        native.apply_decision(
            native.preview_decision(
                option,
                proposal,
                "ACCEPT",
                actor="other",
                reason="external native review",
            )
        )
        return original(*args, **kwargs)

    monkeypatch.setattr(value, "_migrate", changed)
    result = value.execute(exec_req)
    assert result.status == "FAILED" and result.error.code == "VERSION_CONFLICT"
    assert not value.store.path.exists()


def approve(value):
    target = candidate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(target),
            "action": "ACCEPT",
            "reason": "logical approval",
        },
    )
    result = value.execute(execution(req, value.preview(req)))
    assert result.status == "SUCCEEDED"
    return target


def test_freeze_uses_approved_candidates_and_one_unified_revision(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design)
    migrate(value)
    target = approve(value)
    req = request(
        value,
        "draft.freeze",
        {"candidate_uuids": [str(target)], "reason": "freeze reviewed logical draft"},
    )
    original = files(value.workspace_path)
    preview = value.preview(req)
    assert preview.status == "PREVIEW", preview.to_record()
    assert files(value.workspace_path) == original
    assert preview.preview.diff[0].target.object_type == "DESIGN_DRAFT"
    execute = execution(req, preview)
    result = value.execute(execute)
    assert result.status == "SUCCEEDED", result.to_record()
    assert result.receipt.revision_before == 2 and result.receipt.revision_after == 3
    assert result.data["publication_status"] == "NOT_PUBLISHED"
    assert not result.data["construction_grade"]
    assert value._native().summary()["journal_event_count"] == 1
    assert len(list((value.workspace_path / "versions").glob("DRAFT-*"))) == 1
    assert value.execute(execute).to_record() == result.to_record()
    assert value.read_snapshot().package.revision == 3


def test_freeze_does_not_accept_unreviewed_or_duplicate_candidates(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design)
    migrate(value)
    target = candidate(value)
    req = request(
        value, "draft.freeze", {"candidate_uuids": [str(target)], "reason": "freeze"}
    )
    assert value.preview(req).status == "FAILED"
    approve(value)
    req = request(
        value,
        "draft.freeze",
        {"candidate_uuids": [str(target), str(target)], "reason": "freeze"},
    )
    assert value.preview(req).status == "FAILED"
    assert not list((value.workspace_path / "versions").glob("DRAFT-*"))


def test_draft_created_before_receipt_recovers_without_duplicate_version(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design)
    migrate(value)
    target = approve(value)
    req = request(
        value, "draft.freeze", {"candidate_uuids": [str(target)], "reason": "freeze"}
    )
    preview = value.preview(req)
    assert preview.status == "PREVIEW", preview.to_record()
    execute = execution(req, preview)

    def fail(stage):
        if stage == "after_native_write":
            raise OSError("injected draft write interruption")

    value.failure_hook = fail
    result = value.execute(execute)
    assert result.error.code == "TRANSACTION_FAILED"
    assert len(list((value.workspace_path / "versions").glob("DRAFT-*"))) == 1
    restarted = service(tmp_path, eja02_design, path=value.workspace_path)
    result = restarted.recover(execute.execution_id)
    assert result.status == "SUCCEEDED"
    assert result.receipt.revision_after == 3
    assert len(list((value.workspace_path / "versions").glob("DRAFT-*"))) == 1
    assert restarted._native().summary()["journal_event_count"] == 1


def test_review_provider_uses_one_context_for_read_preview_and_execution(
    tmp_path, eja02_design
):
    from cad2gis.commands.review import ReviewCommandProvider

    value = service(tmp_path, eja02_design)
    provider = ReviewCommandProvider(service=value)
    commands = {x.command_id for x in provider.describe()}
    assert {
        "project.migrate_review",
        "review.apply_decision",
        "draft.freeze",
    } <= commands
    req = request(value)
    assert provider.context() == req.context
    result = provider.execute(execution(req, provider.preview(req)))
    assert result.status == "SUCCEEDED"
    assert provider.context().revision == 1
    read = request(value, "project.check_readiness")
    assert provider.request(read).status == "SUCCEEDED"
    assert provider.result(result.receipt.execution_id) == result


@pytest.mark.parametrize(
    "action,extras",
    [
        ("REJECT", {}),
        (
            "NEEDS_INFORMATION",
            {
                "missing_information": ["road crossing permit"],
                "responsible_role": "designer",
            },
        ),
    ],
)
def test_reject_and_missing_information_are_real_native_transitions(
    tmp_path, eja02_design, action, extras
):
    value = service(tmp_path, eja02_design)
    migrate(value)
    target = candidate(value)
    req = request(
        value,
        "review.apply_decision",
        dict(
            candidate_uuid=str(target), action=action, reason="human review", **extras
        ),
    )
    preview = value.preview(req)
    assert preview.status == "PREVIEW", preview.to_record()
    result = value.execute(execution(req, preview))
    assert result.status == "SUCCEEDED", result.to_record()
    assert value._native()._events[-1]["transaction"]["request"]["action"] == action
    assert value.read_snapshot().package.revision == 2


def test_pending_before_append_recovers_exact_reserved_transaction(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "review",
        },
    )
    execute = execution(req, value.preview(req))

    def fail(stage):
        if stage == "after_reserve":
            raise OSError("injected reservation interruption")

    value.failure_hook = fail
    assert value.execute(execute).data["execution_state"] == "PENDING_RECOVERY"
    assert value._native().summary()["journal_event_count"] == 0
    original = value.store.get(execute.execution_id)["plan"]["prepared_transaction"]
    restarted = service(tmp_path, eja02_design, path=value.workspace_path)
    result = restarted.recover(execute.execution_id)
    assert result.status == "SUCCEEDED"
    assert restarted._native()._events[-1]["transaction"] == original
    assert restarted.execute(execute).to_record() == result.to_record()


def test_same_execution_different_approval_intent_is_conflict(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "review",
        },
    )
    execute = execution(req, value.preview(req))
    assert value.execute(execute).status == "SUCCEEDED"
    changed = execute.model_copy(update={"approval_reason": "different authorization"})
    assert value.execute(changed).error.code == "IDEMPOTENCY_CONFLICT"
    assert value._native().summary()["journal_event_count"] == 1


def test_two_sessions_only_one_old_revision_can_commit(tmp_path, eja02_design):
    from concurrent.futures import ThreadPoolExecutor

    value = service(tmp_path, eja02_design)
    migrate(value)
    second = service(tmp_path / "session2", eja02_design, path=value.workspace_path)
    params = {
        "candidate_uuid": str(candidate(value)),
        "action": "ACCEPT",
        "reason": "review",
    }
    first = request(value, "review.apply_decision", params)
    other = request(second, "review.apply_decision", params)
    a, b = (
        execution(first, value.preview(first)),
        execution(other, second.preview(other)),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(value.execute, a), pool.submit(second.execute, b)]
        results = [job.result() for job in jobs]
    assert sorted(x.status for x in results) == ["FAILED", "SUCCEEDED"]
    assert (
        next(x for x in results if x.status == "FAILED").error.code
        == "REVISION_CONFLICT"
    )
    assert value._native().summary()["journal_event_count"] == 1
    assert value.read_snapshot().package.revision == 2


def test_rule_change_and_cancel_reject_without_native_writes(
    tmp_path, eja02_design, monkeypatch
):
    value = service(tmp_path, eja02_design)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "review",
        },
    )
    execute = execution(req, value.preview(req))
    original = files(value.workspace_path)
    assert value.execute(execute, cancelled=lambda: True).error.code == "CANCELLED"
    assert files(value.workspace_path) == original
    monkeypatch.setattr(value, "_engine", lambda: "f" * 64)
    assert value.execute(execute).error.code == "VERSION_CONFLICT"
    assert files(value.workspace_path) == original


def test_native_external_write_requires_explicit_reconciliation(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "review",
        },
    )
    execute = execution(req, value.preview(req))
    native = value._native(write=True)
    option = native.options()[0]
    target = native.scenario(option).candidate_objects[0].candidate_id
    native.apply_decision(
        native.preview_decision(
            option, target, "ACCEPT", actor="external", reason="legacy independent edit"
        )
    )
    result = value.execute(execute)
    assert result.error.code == "VERSION_CONFLICT"
    assert value.store.get(execute.execution_id) is None
    assert value._native().summary()["journal_event_count"] == 1


def test_tampered_preview_cannot_write(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "review",
        },
    )
    preview = value.preview(req)
    path = value.previews / str(preview.preview.preview_id) / "job.json"
    path.write_bytes(path.read_bytes() + b" ")
    result = value.execute(execution(req, preview))
    assert result.status == "FAILED"
    assert value._native().summary()["journal_event_count"] == 0
    assert value.store.project()["revision"] == 1


def test_tampered_draft_during_recovery_stays_blocked(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    migrate(value)
    target = approve(value)
    req = request(
        value, "draft.freeze", {"candidate_uuids": [str(target)], "reason": "freeze"}
    )
    execute = execution(req, value.preview(req))

    def fail(stage):
        if stage == "after_native_write":
            raise OSError("injected after draft")

    value.failure_hook = fail
    assert value.execute(execute).error.code == "TRANSACTION_FAILED"
    draft = next((value.workspace_path / "versions").glob("DRAFT-*"))
    path = draft / "approved_candidates.json"
    path.write_text("{}", encoding="utf-8")
    restarted = service(tmp_path, eja02_design, path=value.workspace_path)
    with pytest.raises(ReviewError):
        restarted.recover(execute.execution_id)
    assert restarted.store.get(execute.execution_id)["state"] == "PENDING"
    assert restarted.store.project()["revision"] == 2


@pytest.mark.parametrize("method", ["execute", "result", "recover"])
def test_completed_receipts_cannot_cross_dataset_namespace(
    tmp_path, eja02_design, method
):
    from cad2gis.commands.adapters.review import ReviewProjectService

    value = service(tmp_path, eja02_design)
    req = request(value)
    execute = execution(req, value.preview(req))
    value.execute(execute)
    foreign = ReviewProjectService(
        value.workspace_path,
        IdentityBindings(uid(900), "other-dataset"),
        actor_id="designer",
        allowed_channel="SCRIPT",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "foreign-dataset",
    )
    if method == "execute":
        assert foreign.execute(execute).error.code == "CONTEXT_MISMATCH"
    else:
        with pytest.raises(SceneError) as exc:
            getattr(foreign, method)(execute.execution_id)
        assert exc.value.code == "CONTEXT_MISMATCH"


def test_native_edit_in_receipt_window_cannot_publish_a_success_receipt(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "review",
        },
    )
    execute = execution(req, value.preview(req))

    def external(stage):
        if stage == "before_receipt":
            native = value._native(write=True)
            option = native.options()[0]
            target = native.scenario(option).candidate_objects[1].candidate_id
            native.apply_decision(
                native.preview_decision(
                    option,
                    target,
                    "ACCEPT",
                    actor="external",
                    reason="competing native edit",
                )
            )

    value.failure_hook = external
    result = value.execute(execute)
    assert result.status == "FAILED", result.to_record()
    assert result.data["execution_state"] == "PENDING_RECOVERY"
    assert value.store.get(execute.execution_id)["state"] == "PENDING"
    assert value.store.project()["revision"] == 1


def test_combined_preview_and_review_provider_share_policy_context(
    tmp_path, eja02_design
):
    from cad2gis.commands.review import ReviewCommandProvider
    from cad2gis.topology.assembly import AssemblyRules
    from cad2gis.topology.change_models import ChangePolicy
    from cad2gis.topology.impact_preview import ImpactPreviewService
    from cad2gis.topology.issue_models import NetworkIssueRules
    from cad2gis.topology.preview import NetworkPolicy, NetworkPreviewService

    value = service(tmp_path, eja02_design)
    manifest = value.read_snapshot().package.manifest
    policy = NetworkPolicy(
        policy_ref="unconfirmed",
        assembly_rules=AssemblyRules(
            version="test", connection_types=["CABLE_ENDPOINT"]
        ),
        issue_rules=NetworkIssueRules(
            version="test", provenance_ref="SYNTHETIC_TEST", confirmed=False
        ),
    )
    args = {
        "project_uuid": manifest.project_uuid,
        "scene_uuid": manifest.scene_uuid,
        "actor_id": value.actor_id,
        "sample_kind": value.sample_kind,
        "policies": [policy],
    }
    network = NetworkPreviewService(**args, scratch_root=tmp_path / "network")
    impact = ImpactPreviewService(
        **args,
        scratch_root=tmp_path / "impact",
        change_policies=[
            ChangePolicy(
                policy_ref="unconfirmed",
                editable_properties=["design_note"],
                relation_types=["CABLE_ENDPOINT"],
            )
        ],
    )
    provider = ReviewCommandProvider(
        service=value, network_service=network, impact_service=impact
    )
    assert provider.context() == value.read_snapshot().context()
    migrate(value)
    target = candidate(value)
    req = request(
        value,
        "design.preview_impact",
        {
            "policy_ref": "unconfirmed",
            "changeset": {
                "version": "1.0",
                "base_fingerprint": provider.context().scene_fingerprint,
                "changes": [
                    {
                        "operation": "ADD",
                        "target": {"fw_uuid": str(target), "object_type": "BOITE"},
                        "field": "properties/design_note",
                        "before": None,
                        "after": "proposed",
                    }
                ],
            },
        },
    )
    result = provider.preview(req)
    assert result.status == "PREVIEW", result.to_record()
    assert result.receipt is None
    review = request(
        value,
        "review.apply_decision",
        {"candidate_uuid": str(target), "action": "ACCEPT", "reason": "review"},
    )
    preview = provider.preview(review)
    assert preview.status == "PREVIEW"
    impact.change_policies["unconfirmed"].editable_properties.append("another_note")
    assert provider.execute(execution(review, preview)).error.code == "VERSION_CONFLICT"
    assert value._native().summary()["journal_event_count"] == 0


def test_expired_reserved_plan_without_native_write_gets_failure_receipt(
    tmp_path, eja02_design, monkeypatch
):
    from datetime import datetime, timedelta

    import cad2gis.commands.adapters.review as module

    value = service(tmp_path, eja02_design)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "review",
        },
    )
    execute = execution(req, value.preview(req))

    def fail(stage):
        if stage == "after_reserve":
            raise OSError("reserved only")

    value.failure_hook = fail
    assert value.execute(execute).data["execution_state"] == "PENDING_RECOVERY"

    class Future(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(hours=2)

    monkeypatch.setattr(module, "datetime", Future)
    value.failure_hook = None
    result = value.recover(execute.execution_id)
    assert result.error.code == "PREVIEW_EXPIRED" and result.receipt is not None
    assert result.receipt.revision_before == result.receipt.revision_after == 1
    assert value._native().summary()["journal_event_count"] == 0
    assert value.read_snapshot().package.revision == 1


def test_agent_can_preview_review_but_cannot_apply_or_migrate(tmp_path, eja02_design):
    from cad2gis.commands.adapters.review import ReviewProjectService

    value = service(tmp_path, eja02_design)
    migrate(value)
    target = candidate(value)
    original = files(value.workspace_path)
    agent = ReviewProjectService(
        value.workspace_path,
        IdentityBindings(uid(900), "synthetic-review-project"),
        actor_id="agent-preview",
        allowed_channel="AGENT",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "agent",
    )
    req = CommandRequestV1_5(
        request_id=uuid4(),
        command_id="review.preview_decision",
        actor_id="agent-preview",
        channel="AGENT",
        context=agent.read_snapshot().context(),
        parameters={
            "candidate_uuid": str(target),
            "action": "ACCEPT",
            "reason": "proposed logical review",
        },
    )
    preview = agent.preview(req)
    assert preview.status == "PREVIEW", preview.to_record()
    assert preview.preview.requires_approval
    apply = req.model_copy(update={"command_id": "review.apply_decision"})
    assert (
        agent.execute(execution(apply, preview, approved_by="agent-preview")).error.code
        == "AGENT_FORBIDDEN"
    )
    assert (
        agent.preview(
            req.model_copy(
                update={"command_id": "project.migrate_review", "parameters": {}}
            )
        ).error.code
        == "AGENT_FORBIDDEN"
    )
    assert files(value.workspace_path) == original


@pytest.mark.parametrize("kind", ["review", "draft"])
def test_unapplied_recovery_revalidates_policy_context(tmp_path, eja02_design, kind):
    value = service(tmp_path, eja02_design)
    binding = {"version": "approved"}
    value.context_bindings = lambda: {"registered_policy": binding["version"]}
    migrate(value)
    target = approve(value) if kind == "draft" else candidate(value)
    command = "draft.freeze" if kind == "draft" else "review.apply_decision"
    params = (
        {"candidate_uuids": [str(target)], "reason": "freeze"}
        if kind == "draft"
        else {"candidate_uuid": str(target), "action": "ACCEPT", "reason": "review"}
    )
    req = request(value, command, params)
    execute = execution(req, value.preview(req))
    before = value.store.project()["revision"]
    events = value._native().summary()["journal_event_count"]

    def fail(stage):
        if stage == "after_reserve":
            raise OSError("not applied yet")

    value.failure_hook = fail
    assert value.execute(execute).data["execution_state"] == "PENDING_RECOVERY"
    binding["version"] = "changed-policy"
    value.failure_hook = None
    result = value.recover(execute.execution_id)
    assert result.status == "FAILED" and result.error.code == "VERSION_CONFLICT", (
        result.to_record()
    )
    assert result.receipt.revision_before == result.receipt.revision_after == before
    assert value._native().summary()["journal_event_count"] == events
    assert not list((value.workspace_path / "versions").glob("DRAFT-*"))
    assert value.read_snapshot().package.revision == before


@pytest.mark.parametrize("kind", ["review", "draft"])
def test_written_recovery_finishes_exact_effect_after_policy_context_changes(
    tmp_path, eja02_design, kind
):
    value = service(tmp_path, eja02_design)
    binding = {"version": "approved"}
    value.context_bindings = lambda: {"registered_policy": binding["version"]}
    migrate(value)
    target = approve(value) if kind == "draft" else candidate(value)
    command = "draft.freeze" if kind == "draft" else "review.apply_decision"
    params = (
        {"candidate_uuids": [str(target)], "reason": "freeze"}
        if kind == "draft"
        else {"candidate_uuid": str(target), "action": "ACCEPT", "reason": "review"}
    )
    req = request(value, command, params)
    execute = execution(req, value.preview(req))

    def fail(stage):
        if stage == "after_native_write":
            raise OSError("applied before interruption")

    value.failure_hook = fail
    assert value.execute(execute).data["execution_state"] == "PENDING_RECOVERY"
    events = value._native().summary()["journal_event_count"]
    binding["version"] = "changed-policy"
    value.failure_hook = None
    result = value.recover(execute.execution_id)
    assert result.status == "SUCCEEDED", result.to_record()
    assert value._native().summary()["journal_event_count"] == events
    assert value.execute(execute).to_record() == result.to_record()


@pytest.mark.parametrize("method", ["execute", "result", "recover"])
def test_completed_receipts_cannot_cross_sample_kind(tmp_path, eja02_design, method):
    from cad2gis.commands.adapters.review import ReviewProjectService

    value = service(tmp_path, eja02_design)
    req = request(value)
    execute = execution(req, value.preview(req))
    value.execute(execute)
    foreign = ReviewProjectService(
        value.workspace_path,
        IdentityBindings(uid(900), "synthetic-review-project"),
        actor_id="designer",
        allowed_channel="SCRIPT",
        sample_kind="REAL",
        scratch_root=tmp_path / "foreign-sample",
    )
    if method == "execute":
        assert foreign.execute(execute).error.code == "CONTEXT_MISMATCH"
    else:
        with pytest.raises(SceneError) as exc:
            getattr(foreign, method)(execute.execution_id)
        assert exc.value.code == "CONTEXT_MISMATCH"


def test_pending_synthetic_transaction_cannot_recover_as_real(tmp_path, eja02_design):
    from cad2gis.commands.adapters.review import ReviewProjectService

    value = service(tmp_path, eja02_design)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "review",
        },
    )
    execute = execution(req, value.preview(req))

    def fail(stage):
        if stage == "after_reserve":
            raise OSError("reserved only")

    value.failure_hook = fail
    assert value.execute(execute).data["execution_state"] == "PENDING_RECOVERY"
    foreign = ReviewProjectService(
        value.workspace_path,
        IdentityBindings(uid(900), "synthetic-review-project"),
        actor_id="designer",
        allowed_channel="SCRIPT",
        sample_kind="REAL",
        scratch_root=tmp_path / "foreign-sample",
    )
    with pytest.raises(SceneError) as exc:
        foreign.recover(execute.execution_id)
    assert exc.value.code == "CONTEXT_MISMATCH"
    assert value._native().summary()["journal_event_count"] == 0
    assert value.store.get(execute.execution_id)["state"] == "PENDING"


def test_repinned_expiry_cannot_rebind_original_approved_artifact(
    tmp_path, eja02_design, monkeypatch
):
    import json
    from datetime import datetime, timedelta, timezone

    import cad2gis.commands.adapters.review as module
    from cad2gis.scene.conversion_artifacts import freeze_artifacts
    from cad2gis.scene.models import fingerprint

    value = service(tmp_path, eja02_design)
    migrate(value)
    req = request(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "ACCEPT",
            "reason": "review",
        },
    )
    preview = value.preview(req)
    execute = execution(req, preview)
    root = value.previews / str(preview.preview.preview_id)
    job = json.loads((root / "job.json").read_text(encoding="utf-8"))
    job["expires_at"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    (root / "job.json").write_text(json.dumps(job), encoding="utf-8")
    (root / "conversion_bundle.json").unlink()
    freeze_artifacts(
        root,
        {
            "artifact_kind": "REVIEW_PREVIEW",
            "preview_id": str(preview.preview.preview_id),
            "job_digest": fingerprint(job),
        },
    )

    class Future(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(hours=2)

    monkeypatch.setattr(module, "datetime", Future)
    result = value.execute(execute)
    assert result.status == "FAILED" and result.error.code == "PREVIEW_MISMATCH", (
        result.to_record()
    )
    assert value._native().summary()["journal_event_count"] == 0
    assert value.store.get(execute.execution_id) is None


def test_execution_requires_original_artifact_binding(tmp_path, eja02_design):
    from pydantic import ValidationError

    value = service(tmp_path, eja02_design)
    req = request(value)
    intent = execution(req, value.preview(req)).to_record()
    intent.pop("artifact_binding_sha256", None)
    with pytest.raises(ValidationError):
        CommandExecutionV1_5.model_validate(intent)
