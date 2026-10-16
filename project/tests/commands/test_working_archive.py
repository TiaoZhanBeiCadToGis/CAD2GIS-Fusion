"""Actual 1.7 provider mapping, full snapshot, export and recovery transactions."""

import importlib.util
import json
from uuid import uuid4

import pytest

from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from tests.commands.test_working_project import service
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)
from tests.scene.test_table_conversion import row, table_service


def archive_service(tmp_path, eja02_design, *, conversion=None):
    assert importlib.util.find_spec("cad2gis.commands.adapters.archive") is not None, (
        "archive transaction adapter missing"
    )
    from cad2gis.commands.adapters.archive import ArchiveProjectService

    old = service(tmp_path, eja02_design, conversion=conversion)
    export_root = tmp_path / "exports"
    export_root.mkdir()
    value = ArchiveProjectService(
        old.workspace_path,
        old.bindings,
        actor_id=old.actor_id,
        allowed_channel=old.allowed_channel,
        sample_kind=old.sample_kind,
        scratch_root=old.scratch_root,
        project_crs_confirmation=old.project_crs_confirmation,
        conversion_service=conversion,
        export_root=export_root,
    )
    return value


def request(value, command, params):
    from cad2gis.commands.v1_7 import CommandRequestV1_7

    return CommandRequestV1_7(
        request_id=uuid4(),
        command_id=command,
        actor_id=value.actor_id,
        channel=value.allowed_channel,
        context=value.read_snapshot().context(),
        parameters=params,
    )


def approve(value, command, params):
    from cad2gis.commands.review import ReviewCommandProvider
    from cad2gis.commands.v1_7 import CommandExecutionV1_7

    provider = ReviewCommandProvider(service=value)
    req = request(value, command, params)
    preview = provider.preview(req)
    assert preview.status == "PREVIEW", preview.to_record()
    intent = CommandExecutionV1_7(
        execution_id=uuid4(),
        request=req,
        preview_id=preview.preview.preview_id,
        diff_sha256=preview.preview.diff_sha256,
        artifact_binding_sha256=preview.preview.artifact_binding_sha256,
        approved_by=value.actor_id,
        approval_reason="Explicit isolated logical checkpoint approval",
    )
    return intent, preview


def execute(value, command, params):
    intent, preview = approve(value, command, params)
    result = value.execute(intent)
    assert result.status == "SUCCEEDED", result.to_record()
    assert value.execute(intent) == result
    assert (
        value.read_snapshot().context().scene_fingerprint
        == result.receipt.scene_fingerprint
    )
    return result, intent, preview


def mapped_project(tmp_path, eja02_design):
    conversion, source = table_service(tmp_path, [row(units="12")])
    value = archive_service(tmp_path, eja02_design, conversion=conversion)
    initial = value.read_snapshot()
    target = next(
        x for x in initial.package.objects if x.object_type == "IMB" and x.code
    )
    source.write_text(
        source.read_text().replace("BUILDING-01", target.code), encoding="utf-8"
    )
    conversion.scene_uuid = initial.package.manifest.scene_uuid
    execute(value, "project.migrate_review", {})
    from cad2gis.commands.review import ReviewCommandProvider

    provider = ReviewCommandProvider(service=value)
    preview = provider.preview(
        request(value, "conversion.preview", {"source_ref": "table"})
    )
    assert preview.status == "PREVIEW", preview.to_record()
    artifact = conversion.open(preview.data["artifact_ref"])
    params = {
        "artifact_ref": preview.data["artifact_ref"],
        "artifact_manifest_sha256": preview.data["artifact_manifest_sha256"],
        "reason": "Reference matching premise without overwriting native demand",
        "identity_mappings": [
            {
                "source_uuid": str(artifact.snapshot.package.objects[0].fw_uuid),
                "target_uuid": str(target.fw_uuid),
                "target_digest": fingerprint(target),
            }
        ],
    }
    return value, source, target, artifact, params


def test_actual_mapping_snapshot_export_preserves_full_native_and_working_data(
    tmp_path, eja02_design
):
    value, source, target, artifact, params = mapped_project(tmp_path, eja02_design)
    from cad2gis.commands.adapters.working_snapshots import load_export

    original_bytes, canonical = source.read_bytes(), target.to_record()
    count = len(value.read_snapshot().package.objects)
    mapped, _, _ = execute(value, "conversion.commit_mapped_working_copy", params)
    current = value.read_snapshot()
    assert len(current.package.objects) == count
    assert (
        next(
            x for x in current.package.objects if x.fw_uuid == target.fw_uuid
        ).to_record()
        == canonical
    )
    assert mapped.data["identity_mapping_count"] == 1
    assert str(target.fw_uuid) in current.source_binding["working_state"]["dirty_uuids"]
    audit = current.source_binding["working_state"]["imports"][params["artifact_ref"]][
        "identity_mappings"
    ]
    assert audit[0]["source_object"] == artifact.snapshot.package.objects[0].to_record()
    assert (
        current.source_binding["working_state"]["imports"][params["artifact_ref"]][
            "original_conversion_package"
        ]
        == artifact.snapshot.package.to_record()
    )
    before = current.to_record()
    frozen, _, _ = execute(
        value,
        "working.freeze_snapshot",
        {"reason": "Complete logical checkpoint including unresolved observations"},
    )
    assert value.frozen_snapshot(frozen.data["snapshot_ref"]).to_record() == before
    record = value.frozen_record(frozen.data["snapshot_ref"])
    assert {
        x["result"]["receipt"]["receipt_id"] for x in record["execution_history"]
    } == set(before["package"]["receipt_uuids"])
    assert (
        record["native_journal"]["sha256"]
        == before["source_binding"]["journal_digest"].lower()
    )
    execute(
        value,
        "review.set_manual_lock",
        {
            "object_uuids": [str(target.fw_uuid)],
            "locked": True,
            "reason": "Preserve target after checkpoint",
        },
    )
    exported, intent, _ = execute(
        value,
        "working.export_snapshot",
        {
            "snapshot_ref": frozen.data["snapshot_ref"],
            "content_digest": frozen.data["content_digest"],
            "output_name": "checked.json",
            "reason": "Export exact older checkpoint",
        },
    )
    path = value.export_root / "checked.json"
    assert (
        load_export(path, expected_sha256=exported.data["file_sha256"]).to_record()
        == before
    )
    assert json.loads(path.read_text(encoding="utf-8"))["freeze_proof"]["result"][
        "receipt"
    ]["receipt_id"] == str(frozen.receipt.receipt_id)
    assert source.read_bytes() == original_bytes
    assert value._native().summary()["journal_event_count"] == 0
    assert (
        exported.data["publication_status"] == "NOT_PUBLISHED"
        and exported.data["construction_grade"] is False
    )
    stamp = path.stat().st_mtime_ns
    assert value.execute(intent) == exported and path.stat().st_mtime_ns == stamp
    collision = value.preview(
        request(
            value,
            "working.export_snapshot",
            {
                "snapshot_ref": frozen.data["snapshot_ref"],
                "content_digest": frozen.data["content_digest"],
                "output_name": "checked.json",
                "reason": "must not overwrite",
            },
        )
    )
    assert collision.status == "FAILED"
    assert value.read_snapshot().package.revision == exported.receipt.revision_after


@pytest.mark.parametrize(
    "stage", ["after_reserve", "after_native_write", "before_receipt"]
)
def test_export_recovers_reserved_and_published_windows_without_rewriting(
    tmp_path, eja02_design, stage
):
    value = archive_service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    frozen, _, _ = execute(
        value, "working.freeze_snapshot", {"reason": "Logical recovery fixture"}
    )
    intent, _ = approve(
        value,
        "working.export_snapshot",
        {
            "snapshot_ref": frozen.data["snapshot_ref"],
            "content_digest": frozen.data["content_digest"],
            "output_name": "recovered.json",
            "reason": "Check exact export recovery",
        },
    )

    def fail(current):
        if current == stage:
            raise OSError("explicit synthetic interruption")

    value.failure_hook = fail
    pending = value.execute(intent)
    assert pending.status == "FAILED" and pending.data.get("execution_state") == "PENDING_RECOVERY" and value.store.project()["revision"] == 2, pending.to_record()
    path = value.export_root / "recovered.json"
    stamp = path.stat().st_mtime_ns if path.exists() else None
    with pytest.raises(SceneError):
        value.read_snapshot()
    value.failure_hook = None
    result = value.recover(intent.execution_id)
    assert result.status == "SUCCEEDED" and result.receipt.revision_after == 3
    assert value.execute(intent) == result
    if stamp is not None:
        assert path.stat().st_mtime_ns == stamp
    assert value.frozen_snapshot(frozen.data["snapshot_ref"]).package.revision == 1


def test_snapshot_pending_is_not_visible_before_atomic_receipt_completion(
    tmp_path, eja02_design
):
    value = archive_service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    intent, _ = approve(
        value, "working.freeze_snapshot", {"reason": "Atomic snapshot publication"}
    )

    def fail(stage):
        if stage == "before_receipt":
            raise OSError("explicit synthetic interruption")

    value.failure_hook = fail
    pending = value.execute(intent)
    assert pending.status == "FAILED" and pending.data.get("execution_state") == "PENDING_RECOVERY"
    with pytest.raises(SceneError):
        value.frozen_snapshot(uuid4())
    value.failure_hook = None
    result = value.recover(intent.execution_id)
    assert result.status == "SUCCEEDED"
    assert value.frozen_snapshot(result.data["snapshot_ref"]).package.revision == 1


def test_export_receipt_refuses_replacement_in_final_publication_window(
    tmp_path, eja02_design
):
    value = archive_service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    frozen, _, _ = execute(
        value, "working.freeze_snapshot", {"reason": "Protected export checkpoint"}
    )
    intent, _ = approve(
        value,
        "working.export_snapshot",
        {
            "snapshot_ref": frozen.data["snapshot_ref"],
            "content_digest": frozen.data["content_digest"],
            "output_name": "protected.json",
            "reason": "Pinned artifact must survive receipt completion",
        },
    )
    path = value.export_root / "protected.json"

    def replace_file(stage):
        if stage == "before_receipt":
            path.write_bytes(b"external replacement must not be certified")

    value.failure_hook = replace_file
    pending = value.execute(intent)
    assert pending.status == "FAILED" and pending.data.get("execution_state") == "PENDING_RECOVERY"
    assert value.store.project()["revision"] == 2
    value.failure_hook = None
    with pytest.raises(SceneError):
        value.recover(intent.execution_id)
    assert path.read_bytes() == b"external replacement must not be certified"


def test_1_7_commands_are_human_only_and_existing_contracts_stay_frozen():
    assert importlib.util.find_spec("cad2gis.commands.v1_7") is not None, (
        "opt-in archive contract missing"
    )
    from cad2gis.commands.v1_7 import descriptors

    rows = {x.command_id: x for x in descriptors()}
    for key in (
        "conversion.commit_mapped_working_copy",
        "working.freeze_snapshot",
        "working.export_snapshot",
    ):
        assert rows[key].risk == "WRITE" and rows[key].agent_exposure == "NONE"
    assert rows["conversion.commit_working_copy"].contract_version == "1.7"


def test_archive_writes_cannot_be_authorized_by_agent_request_json(
    tmp_path, eja02_design
):
    value = archive_service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    from cad2gis.commands.v1_7 import CommandExecutionV1_7

    value.allowed_channel = "AGENT"
    for command in (
        "conversion.commit_mapped_working_copy",
        "working.freeze_snapshot",
        "working.export_snapshot",
    ):
        req = request(value, command, {"reason": "not human authority"})
        assert value.preview(req).error.code == "AGENT_FORBIDDEN"
        intent = CommandExecutionV1_7(
            execution_id=uuid4(),
            request=req,
            preview_id=uuid4(),
            diff_sha256="a" * 64,
            artifact_binding_sha256="b" * 64,
            approved_by=value.actor_id,
            approval_reason="JSON cannot grant authority",
        )
        assert value.execute(intent).error.code == "AGENT_FORBIDDEN"
    assert value.store.project()["revision"] == 1


def test_archive_host_recovers_original_1_6_working_reservation(tmp_path, eja02_design):
    assert importlib.util.find_spec("cad2gis.commands.adapters.archive") is not None, (
        "archive recovery adapter missing"
    )
    from cad2gis.commands.adapters.archive import ArchiveProjectService
    from tests.commands.test_working_project import converted
    from tests.commands.test_working_project import execute as execute6

    old, conversion, _, imported, params = converted(tmp_path, eja02_design)

    def fail(stage):
        if stage == "after_reserve":
            raise OSError("explicit old reservation")

    old.failure_hook = fail
    pending, intent, _ = execute6(old, "conversion.commit_working_copy", params)
    assert pending.status == "FAILED" and pending.data.get("execution_state") == "PENDING_RECOVERY"
    export_root = tmp_path / "exports"
    export_root.mkdir()
    value = ArchiveProjectService(
        old.workspace_path,
        old.bindings,
        actor_id=old.actor_id,
        allowed_channel=old.allowed_channel,
        sample_kind=old.sample_kind,
        scratch_root=old.scratch_root,
        project_crs_confirmation=old.project_crs_confirmation,
        conversion_service=conversion,
        export_root=export_root,
    )
    restored = value.recover(intent.execution_id)
    assert restored.status == "SUCCEEDED"
    assert restored.contract_version == restored.receipt.contract_version == "1.6"
    assert any(
        x.fw_uuid == imported.snapshot.package.objects[0].fw_uuid
        for x in value.read_snapshot().package.objects
    )
