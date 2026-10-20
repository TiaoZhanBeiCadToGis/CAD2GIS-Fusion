"""Installing real managed generations changes readers, never Root facts/audit."""

import importlib.util
import json
from uuid import uuid4

import pytest

from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from tests.commands.test_planning_project import service as planning_service
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def service(tmp_path, eja02_design, old=None):
    assert importlib.util.find_spec("cad2gis.commands.adapters.current_design"), (
        "current design installation missing"
    )
    from cad2gis.commands.adapters.current_design import CurrentDesignProjectService

    old = old or planning_service(tmp_path, eja02_design)
    return CurrentDesignProjectService(
        old.workspace_path,
        old.bindings,
        actor_id=old.actor_id,
        allowed_channel=old.allowed_channel,
        sample_kind=old.sample_kind,
        scratch_root=old.scratch_root,
        export_root=old.export_root,
        conversion_service=old.conversion_service,
        network_service=old.network_service,
        impact_service=old.impact_service,
        project_crs_confirmation=old.project_crs_confirmation,
        generation_template=old.generation_template,
        generation_root=old.generation_root,
    )


def request(host, command, params):
    return host.request_type(
        request_id=uuid4(),
        command_id=command,
        actor_id=host.actor_id,
        channel=host.allowed_channel,
        context=host.read_snapshot().context(),
        parameters=params,
    )


def approve(host, command, params):
    req = request(host, command, params)
    result = ReviewCommandProvider(service=host).preview(req)
    if result.status != "PREVIEW":
        (host.scratch_root / "current_preview_failure.json").write_text(
            json.dumps(result.to_record(), ensure_ascii=False), encoding="utf-8"
        )
    assert result.status == "PREVIEW", (
        result.error.to_record() if result.error else result.to_record()
    )
    return host.execution_type(
        execution_id=uuid4(),
        request=req,
        preview_id=result.preview.preview_id,
        diff_sha256=result.preview.diff_sha256,
        artifact_binding_sha256=result.preview.artifact_binding_sha256,
        approved_by=host.actor_id,
        approval_reason="Approve exact current design",
    ), result


def execute(host, command, params):
    intent, preview = approve(host, command, params)
    result = host.execute(intent)
    assert result.status == "SUCCEEDED", result.to_record()
    assert host.execute(intent) == result
    assert (
        result.receipt.scene_fingerprint
        == host.read_snapshot().context().scene_fingerprint
    )
    path = host.scratch_root / "current_wire_examples.json"
    examples = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    examples.append(
        {
            "preview": preview.to_record(),
            "execution": intent.to_record(),
            "result": result.to_record(),
        }
    )
    path.write_text(
        json.dumps(examples, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return intent, result, preview


def test_install_rebinds_real_readers_preserves_facts_and_reopens(
    tmp_path, eja02_design
):
    host = service(tmp_path, eja02_design)
    execute(host, "project.migrate_review", {})
    original = host.read_snapshot()
    facts = {
        str(x.fw_uuid): fingerprint(x)
        for x in original.package.objects
        if x.state == "FACT"
    }
    source_bytes = host._native().workspace.source_gpkg.read_bytes()
    generation, _, _ = execute(
        host,
        "design.regenerate_working_copy",
        {"output_name": "current", "reason": "New current research"},
    )
    source = host._generation_source(generation.execution_id)
    generated_ids = {
        row["candidate_uuid"]
        for entries in source.binding["candidate_identity_map"].values()
        for row in entries.values()
    }
    old_request = request(host, "selection.inspect", {})
    installation, result, preview = execute(
        host,
        "design.install_generation",
        {
            "generation_execution_id": str(generation.execution_id),
            "reason": "Choose reviewed research copy",
        },
    )
    assert any(x.field == "$current_design" for x in preview.preview.diff)
    current = host.read_snapshot()
    assert current.context().project_uuid == original.context().project_uuid
    assert current.context().scene_uuid == original.context().scene_uuid
    assert {
        str(x.fw_uuid): fingerprint(x)
        for x in current.package.objects
        if x.state == "FACT"
    } == facts
    assert generated_ids <= {
        str(x.fw_uuid) for x in [*current.package.objects, *current.package.topology]
    }
    assert host._native().workspace.source_gpkg.read_bytes() == source_bytes
    assert host.store.path.parent.parent == host.workspace_path
    assert result.data["requires_revalidation"] is True
    assert result.data["identity_links"]
    stale = ReviewCommandProvider(service=host).request(old_request)
    assert stale.status == "FAILED" and stale.error.code == "REVISION_CONFLICT"
    reopened = service(tmp_path, eja02_design, old=host)
    assert reopened.read_snapshot().context() == current.context()
    read = ReviewCommandProvider(service=reopened).request(
        request(reopened, "design.read_current", {})
    )
    assert read.status == "SUCCEEDED" and read.data["generation_execution_id"] == str(
        generation.execution_id
    )
    assert read.data["installation_execution_id"] == str(installation.execution_id)
    assert read.data["report_status"] == "REQUIRED"
    old_host = planning_service(tmp_path, eja02_design, old=host)
    with pytest.raises(SceneError) as exc:
        old_host.read_snapshot()
    assert exc.value.details["reason"] == "CURRENT_DESIGN_ADAPTER_REQUIRED"


def test_current_install_failure_recovers_without_switching_root(
    tmp_path, eja02_design
):
    host = service(tmp_path, eja02_design)
    execute(host, "project.migrate_review", {})
    generation, _, _ = execute(
        host,
        "design.regenerate_working_copy",
        {"output_name": "recover", "reason": "Recoverable choice"},
    )
    intent, _ = approve(
        host,
        "design.install_generation",
        {"generation_execution_id": str(generation.execution_id), "reason": "Choose"},
    )

    def fail(point):
        if point == "after_native_write":
            raise OSError("simulated interruption")

    host.failure_hook = fail
    assert host.execute(intent).status == "FAILED"
    reopened = service(tmp_path, eja02_design, old=host)
    with pytest.raises(SceneError):
        reopened.read_snapshot()
    recovered = reopened.recover(intent.execution_id)
    assert recovered.status == "SUCCEEDED", recovered.to_record()
    assert reopened.execute(intent) == recovered
    assert reopened.workspace_path == host.workspace_path
    assert reopened.read_snapshot().source_binding["current_design"][
        "generation_execution_id"
    ] == str(generation.execution_id)
