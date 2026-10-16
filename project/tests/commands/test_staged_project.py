"""Actual negotiated G3 generation and atomic native-batch recovery."""

import importlib.util
from uuid import uuid4

import pytest

from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.scene.service import SceneError
from tests.commands.test_working_archive import archive_service
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)
from tests.design.test_staged_generation import request as template_request


def service(tmp_path, eja02_design, *, old=None, ready=False):
    assert importlib.util.find_spec("cad2gis.commands.adapters.staged"), (
        "managed staged adapter missing"
    )
    from cad2gis.commands.adapters.staged import StagedProjectService

    if old is None:
        if not ready:
            from dataclasses import replace

            import pyogrio

            from cad2gis.design.engineering_workspace import write_engineering_workspace
            from tests.commands.test_working_project import service as working_service
            from tests.design.workspace_source_fixture import bind_public_source

            result, options = eja02_design
            template = template_request()
            source = tmp_path / "public.gpkg"
            for name, frame in template.scenario.public_layers.items():
                pyogrio.write_dataframe(frame, source, layer=name, driver="GPKG")
            result = bind_public_source(replace(result, request=template), source)
            path = write_engineering_workspace(
                result,
                options,
                source,
                tmp_path / "workspace",
                output_crs=str(template.scenario.public_layers["IMB"].crs),
                generated_at=template.generated_at,
            ).path
            old = working_service(tmp_path, eja02_design, path=path)
            old.project_crs_confirmation = old.project_crs_confirmation.model_copy(
                update={"project_crs": str(template.scenario.public_layers["IMB"].crs)}
            )
            export_root = tmp_path / "exports"
            export_root.mkdir()
            old.export_root = export_root
        else:
            old = archive_service(tmp_path, eja02_design)
    output = tmp_path / "generated"
    output.mkdir(exist_ok=True)
    return StagedProjectService(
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
        generation_template=template_request(),
        generation_root=output,
    )


def request(value, command, params):
    from cad2gis.commands.v1_8 import CommandRequestV1_8

    return CommandRequestV1_8(
        request_id=uuid4(),
        command_id=command,
        actor_id=value.actor_id,
        channel=value.allowed_channel,
        context=value.read_snapshot().context(),
        parameters=params,
    )


def approve(value, command, params):
    from cad2gis.commands.v1_8 import CommandExecutionV1_8

    provider = ReviewCommandProvider(service=value)
    req = request(value, command, params)
    preview = provider.preview(req)
    assert preview.status == "PREVIEW", preview.to_record()
    execution = CommandExecutionV1_8(
        execution_id=uuid4(),
        request=req,
        preview_id=preview.preview.preview_id,
        diff_sha256=preview.preview.diff_sha256,
        artifact_binding_sha256=preview.preview.artifact_binding_sha256,
        approved_by=value.actor_id,
        approval_reason="Explicit isolated logical approval",
    )
    return execution, preview


def execute(value, command, params):
    execution, preview = approve(value, command, params)
    result = value.execute(execution)
    assert result.status == "SUCCEEDED", result.to_record()
    assert value.execute(execution) == result
    assert (
        result.receipt.scene_fingerprint
        == value.read_snapshot().context().scene_fingerprint
    )
    return result, execution, preview


def batch_params(value):
    option = value._native().options()[0]
    refs = [
        x
        for x in value.read_snapshot().package.objects
        if x.properties.get("option_key") == option
        and x.properties.get("legacy_candidate_id")
    ][:2]
    assert len(refs) == 2
    return {
        "intents": [
            {
                "candidate_uuid": str(x.fw_uuid),
                "action": "NEEDS_INFORMATION",
                "missing_information": ["Confirmed engineering evidence"],
                "responsible_role": "DESIGN_ENGINEER",
            }
            for x in refs
        ],
        "reason": "Review complete ordered batch",
    }


def test_version_18_explicit_generation_and_batch_contracts():
    assert importlib.util.find_spec("cad2gis.commands.v1_8"), "wire1.8 missing"
    from cad2gis.commands.v1_8 import descriptors

    rows = {x.command_id: x for x in descriptors()}
    for name in ("design.regenerate_working_copy", "review.apply_batch"):
        assert rows[name].contract_version == "1.8"
        assert rows[name].risk == "WRITE" and rows[name].agent_exposure == "NONE"


def test_managed_generation_publishes_new_native_copy_and_retains_original_state(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    before = value.read_snapshot()
    result, intent, _ = execute(
        value,
        "design.regenerate_working_copy",
        {"output_name": "regenerated", "reason": "Regenerate current effective input"},
    )
    assert result.receipt.revision_after == before.package.revision + 1
    assert result.data["option_count"] == 3
    child = value.generated_workspace(intent.execution_id)
    assert child.path == value.generation_root / "regenerated"
    assert (child.path / "working_input_binding.json").is_file()
    assert value._native().summary()["journal_event_count"] == 0
    assert {x.fw_uuid: x.to_record() for x in before.package.objects} == {
        x.fw_uuid: x.to_record() for x in value.read_snapshot().package.objects
    }


@pytest.mark.parametrize(
    "window", ["after_reserve", "after_native_write", "before_receipt"]
)
def test_generation_recovers_across_restart_without_republishing(
    tmp_path, eja02_design, window
):
    value = service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    intent, _ = approve(
        value,
        "design.regenerate_working_copy",
        {"output_name": "regenerated", "reason": "Recover exact approved generation"},
    )

    def fail(stage):
        if stage == window:
            raise OSError("simulated crash")

    value.failure_hook = fail
    result = value.execute(intent)
    assert result.data.get("execution_state") == "PENDING_RECOVERY", result.to_record()
    with pytest.raises(SceneError):
        value.read_snapshot()
    reopened = service(tmp_path, eja02_design, old=value)
    recovered = reopened.recover(intent.execution_id)
    assert recovered.status == "SUCCEEDED", recovered.to_record()
    assert reopened.recover(intent.execution_id) == recovered
    assert reopened.read_snapshot().package.revision == 2
    assert len(list(reopened.generation_root.iterdir())) == 1


def test_batch_uses_one_project_revision_and_keeps_all_native_transactions(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design, ready=True)
    execute(value, "project.migrate_review", {})
    params = batch_params(value)
    result, intent, _ = execute(value, "review.apply_batch", params)
    assert result.receipt.revision_before == 1 and result.receipt.revision_after == 2
    assert result.data["batch_transaction_count"] == 2
    assert value._native().summary()["journal_event_count"] == 2
    reopened = service(tmp_path, eja02_design, old=value)
    assert reopened.execute(intent) == result
    assert reopened.read_snapshot().package.revision == 2


@pytest.mark.parametrize(
    "window", ["after_reserve", "after_native_write", "before_receipt"]
)
def test_managed_batch_recovers_all_publication_windows(tmp_path, eja02_design, window):
    value = service(tmp_path, eja02_design, ready=True)
    execute(value, "project.migrate_review", {})
    intent, _ = approve(value, "review.apply_batch", batch_params(value))

    def fail(stage):
        if stage == window:
            raise OSError("simulated crash")

    value.failure_hook = fail
    result = value.execute(intent)
    assert result.data.get("execution_state") == "PENDING_RECOVERY", result.to_record()
    with pytest.raises(SceneError):
        value.read_snapshot()
    reopened = service(tmp_path, eja02_design, old=value)
    result = reopened.recover(intent.execution_id)
    assert result.status == "SUCCEEDED", result.to_record()
    assert reopened._native().summary()["journal_event_count"] == 2
    assert reopened.recover(intent.execution_id) == result
    assert reopened.read_snapshot().package.revision == 2


def test_batch_cannot_bypass_working_manual_lock(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design, ready=True)
    execute(value, "project.migrate_review", {})
    params = batch_params(value)
    execute(
        value,
        "review.set_manual_lock",
        {
            "object_uuids": [params["intents"][0]["candidate_uuid"]],
            "locked": True,
            "reason": "preserve manual choice",
        },
    )
    params["intents"][0] = {
        "candidate_uuid": params["intents"][0]["candidate_uuid"],
        "action": "REJECT",
    }
    result = value.preview(request(value, "review.apply_batch", params))
    assert result.status == "FAILED"
    assert value._native().summary()["journal_event_count"] == 0
