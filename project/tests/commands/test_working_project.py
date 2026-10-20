"""Actual working-copy transactions over the shared native project store."""

import hashlib
import importlib.util
from uuid import uuid4

import pytest

from cad2gis.commands.bindings import IdentityBindings
from cad2gis.scene.service import SceneError
from tests.commands.test_review_project import request
from tests.design.test_engineering_workspace_review import _workspace
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)
from tests.scene.test_table_conversion import row, table_service


def service(
    tmp_path, eja02_design, *, path=None, conversion=None, network=None, hook=None
):
    assert importlib.util.find_spec("cad2gis.commands.adapters.working") is not None, (
        "durable working-copy adapter is missing"
    )
    from cad2gis.commands.adapters.working import WorkingProjectService

    path = path or _workspace(tmp_path, eja02_design)
    bindings = (
        IdentityBindings(conversion.project_uuid, "working-project")
        if conversion
        else IdentityBindings(uuid4(), "working-project")
    )
    return WorkingProjectService(
        path,
        bindings,
        actor_id="designer",
        allowed_channel="SCRIPT",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "review-previews",
        conversion_service=conversion,
        network_service=network,
        failure_hook=hook,
        project_crs_confirmation={
            "project_crs": "EPSG:4326",
            "confirmed_by": "synthetic-fixture",
            "provenance_ref": "explicit-synthetic-workspace-crs",
            "evidence_digest": hashlib.sha256(
                (path / "facts/source_facts.gpkg").read_bytes()
            ).hexdigest(),
        },
    )


def req(value, command="project.migrate_review", params=None):
    from cad2gis.commands.v1_6 import CommandRequestV1_6

    return CommandRequestV1_6.model_validate(
        request(value, command, params).to_record() | {"contract_version": "1.6"}
    )


def execute(value, command, params):
    from cad2gis.commands.v1_6 import CommandExecutionV1_6

    r = req(value, command, params)
    preview = value.preview(r)
    assert preview.status == "PREVIEW", preview.to_record()
    e = CommandExecutionV1_6(
        execution_id=uuid4(),
        request=r,
        preview_id=preview.preview.preview_id,
        diff_sha256=preview.preview.diff_sha256,
        artifact_binding_sha256=preview.preview.artifact_binding_sha256,
        approved_by="designer",
        approval_reason="human logical review",
    )
    return value.execute(e), e, preview


def converted(tmp_path, eja02_design, *, input_row=None):
    conversion, source = table_service(tmp_path, [input_row or row(units="12")])
    value = service(tmp_path, eja02_design, conversion=conversion)
    # The registered conversion scene must be the persisted project scene.
    conversion.scene_uuid = value.read_snapshot().package.manifest.scene_uuid
    execute(value, "project.migrate_review", {})
    crs = value.read_snapshot().package.manifest.project_crs
    from pyproj import CRS

    preview = conversion.prepare(
        "table", source_epsg=3857, target_epsg=CRS(crs).to_epsg(), crs_confirmed=True
    )
    from cad2gis.commands.adapters.survey import _sha

    params = {
        "artifact_ref": str(preview.preview_id),
        "artifact_manifest_sha256": _sha(
            conversion.scratch_root
            / "previews"
            / str(preview.preview_id)
            / "conversion_bundle.json"
        ),
        "reason": "checked import",
    }
    return value, conversion, source, preview, params


def test_conversion_commit_keeps_uuid_source_and_replays_receipt(
    tmp_path, eja02_design
):
    value, _, source, converted_preview, params = converted(tmp_path, eja02_design)
    before = source.read_bytes()
    old = value.read_snapshot()
    result, e, preview = execute(value, "conversion.commit_working_copy", params)
    assert result.status == "SUCCEEDED", result.to_record()
    live = value.read_snapshot()
    imported = converted_preview.snapshot.package.objects[0]
    assert (
        next(
            x for x in live.package.objects if x.fw_uuid == imported.fw_uuid
        ).source_identity
        == imported.source_identity
    )
    assert live.package.revision == old.package.revision + 1
    assert source.read_bytes() == before
    assert live.context().scene_fingerprint == result.receipt.scene_fingerprint
    assert preview.preview.requires_approval
    assert value.execute(e) == result
    assert value._native().summary()["journal_event_count"] == 0
    assert value.result(e.execution_id) == result


@pytest.mark.parametrize(
    "stage", ["after_reserve", "after_native_write", "before_receipt"]
)
def test_working_commit_recovers_each_publication_window(tmp_path, eja02_design, stage):
    value, _, _, converted_preview, params = converted(tmp_path, eja02_design)

    def fail(current):
        if current == stage:
            raise OSError("crash")

    value.failure_hook = fail
    result, e, _ = execute(value, "conversion.commit_working_copy", params)
    assert result.error.code == "TRANSACTION_FAILED"
    with pytest.raises(SceneError):
        value.read_snapshot()
    value.failure_hook = None
    recovered = value.recover(e.execution_id)
    assert recovered.status == "SUCCEEDED"
    assert value.recover(e.execution_id) == recovered
    assert (
        sum(
            x.fw_uuid == converted_preview.snapshot.package.objects[0].fw_uuid
            for x in value.read_snapshot().package.objects
        )
        == 1
    )


def test_conversion_changed_source_rejected_before_reserve(tmp_path, eja02_design):
    value, _, source, _, params = converted(tmp_path, eja02_design)
    source.write_text(
        source.read_text().replace("BUILDING-01", "CHANGED"), encoding="utf-8"
    )
    preview = value.preview(req(value, "conversion.commit_working_copy", params))
    assert preview.status == "FAILED"
    assert value.store.project()["revision"] == 1


def test_working_contract_is_explicit_and_old_assets_remain_unchanged():
    assert importlib.util.find_spec("cad2gis.commands.v1_6") is not None, (
        "wire 1.6 missing"
    )
    from cad2gis.commands.v1_6 import descriptors

    rows = {x.command_id: x for x in descriptors()}
    for key in (
        "conversion.commit_working_copy",
        "topology.apply_candidates",
        "review.set_manual_lock",
        "design.recompute_affected",
    ):
        assert rows[key].risk == "WRITE" and rows[key].agent_exposure == "NONE"


def network_project(tmp_path, eja02_design):
    """A native workspace plus explicitly synthetic structured source facts."""
    from cad2gis.commands.real import ReadSnapshot
    from cad2gis.topology.assembly import AssemblyRules
    from cad2gis.topology.preview import NetworkPolicy, NetworkPreviewService
    from tests.topology.test_issues import input_package, rules

    value = service(tmp_path, eja02_design)
    original_source = value._source
    facts = input_package()

    def source():
        snapshot = original_source()
        for name in ("objects", "topology", "evidence", "issues"):
            getattr(snapshot.package, name).extend(
                getattr(facts.model_copy(deep=True), name)
            )
        snapshot.package.manifest.sources.extend(
            facts.model_copy(deep=True).manifest.sources
        )
        snapshot.source_binding["synthetic_network_fixture"] = (
            "explicit test-only structured facts"
        )
        return ReadSnapshot.model_validate(snapshot.to_record())

    value._source = source
    snapshot = value.read_snapshot()
    value.network_service = NetworkPreviewService(
        project_uuid=snapshot.package.manifest.project_uuid,
        scene_uuid=snapshot.package.manifest.scene_uuid,
        actor_id="designer",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "network-preview",
        policies=[
            NetworkPolicy(
                policy_ref="reviewed-network",
                assembly_rules=AssemblyRules(
                    version="test",
                    connection_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
                    root_uuids=rules().root_uuids,
                ),
                issue_rules=rules(),
            )
        ],
    )
    execute(value, "project.migrate_review", {})
    return value


def topology_params(value):
    from cad2gis.commands.adapters.survey import _sha

    preview = value.network_service.prepare(value.read_snapshot(), "reviewed-network")
    assert preview.network.proposed_relations
    params = {
        "artifact_ref": str(preview.preview_id),
        "artifact_manifest_sha256": _sha(
            value.network_service.scratch_root
            / "previews"
            / str(preview.preview_id)
            / "conversion_bundle.json"
        ),
        "policy_ref": "reviewed-network",
        "candidate_uuids": [str(preview.network.proposed_relations[0].fw_uuid)],
        "reason": "checked endpoint drawing",
    }
    return preview, params


def test_exact_l0_approval_adds_human_proof_without_changing_source_evidence(
    tmp_path, eja02_design
):
    from cad2gis.topology.assembly import build_network_snapshot

    value = network_project(tmp_path, eja02_design)
    preview, params = topology_params(value)
    old_evidence = {
        x.fw_uuid: x.to_record() for x in value.read_snapshot().package.evidence
    }
    result, _, _ = execute(value, "topology.apply_candidates", params)
    assert result.status == "SUCCEEDED", result.to_record()
    live = value.read_snapshot()
    key = preview.network.proposed_relations[0].fw_uuid
    relation = next(x for x in live.package.topology if x.fw_uuid == key)
    assert relation.state == "CONFIRMED"
    assert all(
        next(x for x in live.package.evidence if x.fw_uuid == k).to_record() == v
        for k, v in old_evidence.items()
    )
    proof = next(
        x
        for x in live.package.evidence
        if x.object_uuid == key and x.grade == "HUMAN_CONFIRMED"
    )
    assert proof.raw_value["reason"] == params["reason"]
    network = build_network_snapshot(
        live.package, value.network_service.policies["reviewed-network"].assembly_rules
    )
    assert key in network.confirmed_relation_uuids
    assert result.receipt.scene_fingerprint == live.context().scene_fingerprint


def test_manual_lock_blocks_native_modify_until_explicit_audited_unlock(
    tmp_path, eja02_design
):
    from tests.commands.test_review_project import candidate

    value = service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    target = str(candidate(value))
    result, _, _ = execute(
        value,
        "review.set_manual_lock",
        {
            "object_uuids": [target],
            "locked": True,
            "reason": "designer reserves this candidate",
        },
    )
    assert result.status == "SUCCEEDED"
    blocked = value.preview(
        req(
            value,
            "review.apply_decision",
            {
                "candidate_uuid": target,
                "action": "MODIFY",
                "reason": "change",
                "proposed_changes": {"attributes": {"design_note": "changed"}},
            },
        )
    )
    assert blocked.error.details["reason"] == "MANUAL_LOCK_CONFLICT"
    unlock, _, _ = execute(
        value,
        "review.set_manual_lock",
        {"object_uuids": [target], "locked": False, "reason": "ready for revision"},
    )
    assert unlock.status == "SUCCEEDED"
    result, _, _ = execute(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": target,
            "action": "MODIFY",
            "reason": "change",
            "proposed_changes": {"attributes": {"design_note": "changed"}},
        },
    )
    assert result.status == "SUCCEEDED" and result.data["requires_revalidation"]


def test_recompute_evaluates_locked_objects_and_preserves_unknowns(
    tmp_path, eja02_design
):
    from tests.topology.test_assembly import uid

    value = network_project(tmp_path, eja02_design)
    target = str(uid(2))
    locked, _, _ = execute(
        value,
        "review.set_manual_lock",
        {"object_uuids": [target], "locked": True, "reason": "keep box placement"},
    )
    assert locked.status == "SUCCEEDED"
    before = next(
        x.to_record()
        for x in value.read_snapshot().package.objects
        if str(x.fw_uuid) == target
    )
    result, _, _ = execute(
        value,
        "design.recompute_affected",
        {
            "policy_ref": "reviewed-network",
            "changed_object_uuids": [target],
            "reason": "check existing design",
        },
    )
    assert result.status == "SUCCEEDED", result.to_record()
    assert result.data["recompute_status"] == "UNVERIFIABLE"
    live = value.read_snapshot()
    report = live.source_binding["working_state"]["recomputation"]
    assert target in report["preserved_locked_uuids"]
    assert report["inventory"]["capacity_checks"]
    assert "ENGINEERING_GRADE_NOT_CERTIFIED" in result.data["missing_items"]
    assert (
        next(x.to_record() for x in live.package.objects if str(x.fw_uuid) == target)
        == before
    )


def test_locked_endpoint_cannot_receive_topology_write(tmp_path, eja02_design):
    value = network_project(tmp_path, eja02_design)
    preview, _ = topology_params(value)
    target = str(preview.network.proposed_relations[0].from_uuid)
    execute(
        value,
        "review.set_manual_lock",
        {"object_uuids": [target], "locked": True, "reason": "locked endpoint"},
    )
    _, params = topology_params(value)
    blocked = value.preview(req(value, "topology.apply_candidates", params))
    assert blocked.error.details["reason"] == "MANUAL_LOCK_CONFLICT"


def test_recompute_runs_actual_checks_without_unlocking_or_certifying(
    tmp_path, eja02_design
):
    from tests.topology.test_assembly import uid

    value = network_project(tmp_path, eja02_design)
    result, _, _ = execute(
        value,
        "design.recompute_affected",
        {
            "policy_ref": "reviewed-network",
            "changed_object_uuids": [str(uid(2))],
            "reason": "refresh constraints",
        },
    )
    assert result.status == "SUCCEEDED"
    report = value.read_snapshot().source_binding["working_state"]["recomputation"]
    assert report["inventory"]["capacity_checks"][0]["status"] == "PASS"
    assert report["status"] == "UNVERIFIABLE"
    assert result.data["construction_grade"] is False


def test_old_service_cannot_read_or_write_over_new_working_overlay(
    tmp_path, eja02_design
):
    from cad2gis.commands.adapters.review import ReviewProjectService

    value, _, _, _, params = converted(tmp_path, eja02_design)
    result, _, _ = execute(value, "conversion.commit_working_copy", params)
    assert result.status == "SUCCEEDED"
    old = ReviewProjectService(
        value.workspace_path,
        value.bindings,
        actor_id="designer",
        allowed_channel="SCRIPT",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "old-host",
    )
    with pytest.raises(SceneError, match="CAPABILITY_UNAVAILABLE"):
        old.read_snapshot()


def test_provider_negotiates_new_contract_and_shares_conversion_context(
    tmp_path, eja02_design
):
    from cad2gis.commands.review import ReviewCommandProvider

    value, conversion, _, _, params = converted(tmp_path, eja02_design)
    value.conversion_service = None
    provider = ReviewCommandProvider(service=value, conversion_service=conversion)
    assert provider.context() == value.read_snapshot().context()
    rows = {x.command_id: x for x in provider.describe()}
    assert rows["conversion.commit_working_copy"].contract_version == "1.6"
    assert rows["conversion.preview"].implementation == "REAL"
    r = req(value, "conversion.preview", {"source_ref": "table"})
    preview = provider.preview(r)
    assert preview.status == "PREVIEW" and preview.contract_version == "1.6"
    assert preview.preview.context == r.context
    committed, _, _ = execute(value, "conversion.commit_working_copy", params)
    assert committed.status == "SUCCEEDED"


def test_working_layer_cannot_be_silently_omitted_from_native_freeze(
    tmp_path, eja02_design
):
    from tests.commands.test_review_project import candidate

    value, _, _, _, params = converted(tmp_path, eja02_design)
    result, _, _ = execute(value, "conversion.commit_working_copy", params)
    assert result.status == "SUCCEEDED"
    target = str(candidate(value))
    accepted, _, _ = execute(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": target,
            "action": "ACCEPT",
            "reason": "checked native candidate",
        },
    )
    assert accepted.status == "SUCCEEDED"
    blocked = value.preview(
        req(
            value,
            "draft.freeze",
            {"candidate_uuids": [target], "reason": "freeze complete current design"},
        )
    )
    assert (
        blocked.status == "FAILED"
        and blocked.error.details["reason"] == "WORKING_DRAFT_FREEZE_ADAPTER_REQUIRED"
    )


def test_upgraded_host_recovers_preexisting_1_5_native_reservation(
    tmp_path, eja02_design
):
    from cad2gis.commands.adapters.working import WorkingProjectService
    from tests.commands.test_review_project import candidate, execution, migrate
    from tests.commands.test_review_project import service as old_service

    old = old_service(tmp_path, eja02_design)
    migrate(old)
    r = request(
        old,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(old)),
            "action": "ACCEPT",
            "reason": "legacy pending approval",
        },
    )
    e = execution(r, old.preview(r))

    def fail(stage):
        if stage == "after_reserve":
            raise OSError("interrupted upgrade")

    old.failure_hook = fail
    assert old.execute(e).data["execution_state"] == "PENDING_RECOVERY"
    upgraded = WorkingProjectService(
        old.workspace_path,
        old.bindings,
        actor_id="designer",
        allowed_channel="SCRIPT",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "upgraded",
    )
    result = upgraded.recover(e.execution_id)
    assert result.status == "SUCCEEDED" and result.contract_version == "1.5"
    assert upgraded.result(e.execution_id) == result
    assert upgraded._native().summary()["journal_event_count"] == 1


def test_recompute_report_is_marked_stale_after_native_review_change(
    tmp_path, eja02_design
):
    from tests.commands.test_review_project import candidate
    from tests.topology.test_assembly import uid

    value = network_project(tmp_path, eja02_design)
    result, _, _ = execute(
        value,
        "design.recompute_affected",
        {
            "policy_ref": "reviewed-network",
            "changed_object_uuids": [str(uid(2))],
            "reason": "baseline constraints",
        },
    )
    assert result.status == "SUCCEEDED"
    native, _, _ = execute(
        value,
        "review.apply_decision",
        {
            "candidate_uuid": str(candidate(value)),
            "action": "MODIFY",
            "reason": "edited proposal",
            "proposed_changes": {"attributes": {"design_note": "updated"}},
        },
    )
    assert native.status == "SUCCEEDED"
    snapshot = value.read_snapshot()
    assert snapshot.source_binding["working_recompute_status"] == "REQUIRED"
    assert any(
        x.properties.get("review_status") == "REVIEWED"
        for x in snapshot.package.objects
    )
    assert any(
        x.to_record().get("legacy_details", {}).get("review_invalidation")
        for x in snapshot.package.issues
    )


def test_failed_reserved_working_write_does_not_publish_overlay(tmp_path, eja02_design):
    value, _, source, _, params = converted(tmp_path, eja02_design)

    def fail(stage):
        if stage == "after_reserve":
            raise OSError("stop before publication")

    value.failure_hook = fail
    pending, e, _ = execute(value, "conversion.commit_working_copy", params)
    assert pending.error.code == "TRANSACTION_FAILED"
    source.write_text(
        source.read_text().replace("BUILDING-01", "CHANGED"), encoding="utf-8"
    )
    value.failure_hook = None
    result = value.recover(e.execution_id)
    assert (
        result.status == "FAILED"
        and result.receipt.revision_before == result.receipt.revision_after == 1
    )
    assert (
        not value.read_snapshot()
        .source_binding.get("working_state", {})
        .get("imports", {})
    )


def test_all_working_writes_reject_agent_and_wrong_approval(tmp_path, eja02_design):
    from cad2gis.commands.v1_6 import CommandExecutionV1_6

    value = service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    from tests.commands.test_review_project import candidate

    r = req(
        value,
        "review.set_manual_lock",
        {"object_uuids": [str(candidate(value))], "locked": True, "reason": "reserve"},
    )
    preview = value.preview(r)
    execution = CommandExecutionV1_6(
        execution_id=uuid4(),
        request=r,
        preview_id=preview.preview.preview_id,
        diff_sha256=preview.preview.diff_sha256,
        artifact_binding_sha256=preview.preview.artifact_binding_sha256,
        approved_by="other",
        approval_reason="wrong actor",
    )
    assert value.execute(execution).error.code == "APPROVAL_REQUIRED"
    value.allowed_channel = "AGENT"
    agent_request = r.model_copy(update={"channel": "AGENT"})
    assert value.preview(agent_request).error.code == "AGENT_FORBIDDEN"
    assert value.store.project()["revision"] == 1


def test_conversion_commit_requires_registered_project_crs_confirmation(
    tmp_path, eja02_design
):
    value, _, _, _, params = converted(tmp_path, eja02_design)
    value.project_crs_confirmation = None
    preview = value.preview(req(value, "conversion.commit_working_copy", params))
    assert preview.status == "FAILED" and preview.error.code == "CRS_REQUIRED"


def test_conversion_duplicate_code_requires_explicit_identity_mapping(
    tmp_path, eja02_design
):
    value, _, _, _, params = converted(
        tmp_path, eja02_design, input_row=row(code="IMB-FIXTURE", units="12")
    )
    assert any(x.code == "IMB-FIXTURE" for x in value.read_snapshot().package.objects)
    preview = value.preview(req(value, "conversion.commit_working_copy", params))
    assert (
        preview.status == "FAILED"
        and preview.error.details["reason"] == "WORKING_CODE_IDENTITY_CONFLICT"
    )


def test_crs_confirmation_must_bind_actual_source_digest(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    value.project_crs_confirmation.evidence_digest = "b" * 64
    with pytest.raises(SceneError, match="CRS_REQUIRED"):
        value.read_snapshot()


def test_confirmed_crs_readiness_uses_native_admission_without_stale_missing_flag(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design)
    snapshot = value.read_snapshot()
    assert snapshot.package.manifest.crs_confirmed
    assert "CRS_UNCONFIRMED" not in snapshot.project_missing_items


def test_policy_change_in_working_receipt_window_cannot_commit_old_approval(
    tmp_path, eja02_design
):
    from tests.topology.test_assembly import uid

    value = network_project(tmp_path, eja02_design)

    def change(stage):
        if stage == "before_receipt":
            value.network_service.policies[
                "reviewed-network"
            ].issue_rules.version = "changed-in-receipt-window"

    value.failure_hook = change
    result, _, _ = execute(
        value,
        "review.set_manual_lock",
        {
            "object_uuids": [str(uid(2))],
            "locked": True,
            "reason": "must bind approval until publication",
        },
    )
    assert result.status == "FAILED" and result.error.code == "VERSION_CONFLICT"
    assert result.receipt.revision_after == result.receipt.revision_before == 1
    assert (
        not value.read_snapshot()
        .source_binding.get("working_state", {})
        .get("locks", {})
    )


def editing_services(value, tmp_path):
    from cad2gis.topology.assembly import AssemblyRules
    from cad2gis.topology.change_models import ChangePolicy
    from cad2gis.topology.impact_preview import ImpactPreviewService
    from cad2gis.topology.issue_models import NetworkIssueRules
    from cad2gis.topology.preview import NetworkPolicy, NetworkPreviewService

    manifest = value.read_snapshot().package.manifest
    policy = NetworkPolicy(
        policy_ref="working-edits",
        assembly_rules=AssemblyRules(
            version="working-edit-test",
            connection_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
        ),
        issue_rules=NetworkIssueRules(
            version="working-edit-test",
            provenance_ref="SYNTHETIC_UNCONFIRMED",
            confirmed=False,
        ),
    )
    kwargs = {
        "project_uuid": manifest.project_uuid,
        "scene_uuid": manifest.scene_uuid,
        "actor_id": value.actor_id,
        "sample_kind": value.sample_kind,
        "policies": [policy],
    }
    value.network_service = NetworkPreviewService(
        **kwargs, scratch_root=tmp_path / "editing-network"
    )
    value.impact_service = ImpactPreviewService(
        **kwargs,
        scratch_root=tmp_path / "editing-impact",
        change_policies=[
            ChangePolicy(
                policy_ref=policy.policy_ref,
                editable_properties=["design_note"],
                relation_types=["CABLE_ENDPOINT"],
            )
        ],
    )


def editing_params(value, target):
    from cad2gis.commands.adapters.survey import _sha

    snapshot = value.read_snapshot()
    obj = next(x for x in snapshot.package.objects if x.fw_uuid == target)
    change = {
        "version": "1.0",
        "base_fingerprint": snapshot.context().scene_fingerprint,
        "changes": [
            {
                "operation": "ADD",
                "target": {"fw_uuid": str(target), "object_type": obj.object_type},
                "field": "properties/design_note",
                "before": None,
                "after": "reviewed working edit",
            }
        ],
    }
    preview = value.impact_service.prepare(snapshot, "working-edits", change)
    return {
        "artifact_ref": str(preview.preview_id),
        "artifact_manifest_sha256": _sha(
            value.impact_service.scratch_root
            / "previews"
            / str(preview.preview_id)
            / "conversion_bundle.json"
        ),
        "policy_ref": "working-edits",
        "reason": "checked full change set and impact",
    }


def test_pinned_changeset_commit_edits_working_values_and_recomputes(
    tmp_path, eja02_design
):
    value, _, source, converted_preview, params = converted(tmp_path, eja02_design)
    assert (
        execute(value, "conversion.commit_working_copy", params)[0].status
        == "SUCCEEDED"
    )
    before = source.read_bytes()
    target = converted_preview.snapshot.package.objects[0].fw_uuid
    original = converted_preview.snapshot.package.objects[0]
    editing_services(value, tmp_path)
    edited, _, _ = execute(
        value, "design.apply_changeset", editing_params(value, target)
    )
    assert edited.status == "SUCCEEDED", edited.to_record()
    obj = next(x for x in value.read_snapshot().package.objects if x.fw_uuid == target)
    assert obj.properties["design_note"] == "reviewed working edit"
    assert obj.properties["raw_fields"] == original.properties["raw_fields"]
    assert obj.source_identity == original.source_identity
    assert source.read_bytes() == before
    checked, _, _ = execute(
        value,
        "design.recompute_affected",
        {
            "policy_ref": "working-edits",
            "changed_object_uuids": [str(target)],
            "reason": "recompute after edit",
        },
    )
    assert (
        checked.status == "SUCCEEDED"
        and checked.data["recompute_status"] == "UNVERIFIABLE"
    )
    assert not value.read_snapshot().source_binding["working_state"]["dirty_uuids"]
    assert value._native().summary()["journal_event_count"] == 0


@pytest.mark.parametrize("scope", ["locked", "native"])
def test_changeset_commit_cannot_bypass_manual_lock_or_native_review(
    tmp_path, eja02_design, scope
):
    from tests.commands.test_review_project import candidate

    value, _, _, converted_preview, params = converted(tmp_path, eja02_design)
    assert (
        execute(value, "conversion.commit_working_copy", params)[0].status
        == "SUCCEEDED"
    )
    target = converted_preview.snapshot.package.objects[0].fw_uuid
    editing_services(value, tmp_path)
    if scope == "locked":
        assert (
            execute(
                value,
                "review.set_manual_lock",
                {
                    "object_uuids": [str(target)],
                    "locked": True,
                    "reason": "protected working object",
                },
            )[0].status
            == "SUCCEEDED"
        )
    else:
        target = candidate(value)
    preview = value.preview(
        req(value, "design.apply_changeset", editing_params(value, target))
    )
    assert preview.status == "FAILED"
    expected = "MANUAL_LOCK_CONFLICT" if scope == "locked" else "NATIVE_REVIEW_REQUIRED"
    assert preview.error.code == (
        "INVALID_REQUEST" if scope == "locked" else "CAPABILITY_UNAVAILABLE"
    )
    assert preview.error.details.get("reason") == expected


def test_registered_impact_preview_is_available_in_unified_catalog(
    tmp_path, eja02_design
):
    from cad2gis.commands.review import ReviewCommandProvider

    value = service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    editing_services(value, tmp_path)
    provider = ReviewCommandProvider(service=value)
    rows = {x.command_id: x for x in provider.describe()}
    assert "design.preview_impact" in rows
    assert rows["design.preview_impact"].implementation == "REAL"
    assert provider.context() == value.read_snapshot().context()


def test_recompute_report_is_stale_after_engine_change(
    tmp_path, eja02_design, monkeypatch
):
    from tests.topology.test_assembly import uid

    value = network_project(tmp_path, eja02_design)
    result, _, _ = execute(
        value,
        "design.recompute_affected",
        {
            "policy_ref": "reviewed-network",
            "changed_object_uuids": [str(uid(2))],
            "reason": "baseline checks before engine update",
        },
    )
    assert result.status == "SUCCEEDED"
    monkeypatch.setattr(value, "_engine", lambda: "f" * 64)
    assert (
        value.read_snapshot().source_binding["working_recompute_status"] == "REQUIRED"
    )


@pytest.mark.parametrize("invalidation", ["engine", "policy", "native"])
def test_lock_receipt_preserves_recompute_freshness(
    tmp_path, eja02_design, monkeypatch, invalidation
):
    from tests.commands.test_review_project import candidate
    from tests.topology.test_assembly import uid

    value = network_project(tmp_path, eja02_design)
    checked, _, _ = execute(
        value,
        "design.recompute_affected",
        {
            "policy_ref": "reviewed-network",
            "changed_object_uuids": [str(uid(2))],
            "reason": "baseline before changing report dependencies",
        },
    )
    assert checked.status == "SUCCEEDED"
    if invalidation == "engine":
        monkeypatch.setattr(value, "_engine", lambda: "f" * 64)
    elif invalidation == "policy":
        value.network_service.policies["reviewed-network"].issue_rules.version = "new"
    else:
        changed, _, _ = execute(
            value,
            "review.apply_decision",
            {
                "candidate_uuid": str(candidate(value)),
                "action": "MODIFY",
                "reason": "new native input invalidates report",
                "proposed_changes": {"attributes": {"design_note": "new"}},
            },
        )
        assert changed.status == "SUCCEEDED"
    for locked in (True, False):
        result, _, _ = execute(
            value,
            "review.set_manual_lock",
            {"object_uuids": [str(uid(2))], "locked": locked, "reason": "review"},
        )
        assert result.status == "SUCCEEDED"
        assert result.data["recompute_status"] == "REQUIRED"
        assert result.data["requires_revalidation"]
        assert (
            value.read_snapshot().source_binding["working_recompute_status"]
            == "REQUIRED"
        )


def test_provider_only_network_registration_supports_recompute(tmp_path, eja02_design):
    from cad2gis.commands.review import ReviewCommandProvider
    from tests.topology.test_assembly import uid

    value = network_project(tmp_path, eja02_design)
    network = value.network_service
    value.network_service = None
    provider = ReviewCommandProvider(service=value, network_service=network)
    assert provider.context() == value.read_snapshot().context()
    result, _, _ = execute(
        value,
        "design.recompute_affected",
        {
            "policy_ref": "reviewed-network",
            "changed_object_uuids": [str(uid(2))],
            "reason": "host injected adapter through provider",
        },
    )
    assert result.status == "SUCCEEDED"


@pytest.mark.parametrize("adapter", ["conversion", "network", "impact"])
def test_provider_rejects_conflicting_adapter_registration(
    tmp_path, eja02_design, adapter
):
    from cad2gis.commands.review import ReviewCommandProvider

    value = service(tmp_path, eja02_design)
    setattr(value, adapter + "_service", object())
    with pytest.raises(ValueError, match="conflicting.*adapter"):
        ReviewCommandProvider(service=value, **{adapter + "_service": object()})
