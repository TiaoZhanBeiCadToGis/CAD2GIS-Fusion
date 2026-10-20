"""ECHO candidates use the shared human-approved WorkingState transaction."""

import importlib
import json

import pytest

from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from tests.commands.test_current_design import execute, request
from tests.commands.test_current_design import service as current_service
from tests.design.test_echo_projection import policy_record
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def service(tmp_path, eja02_design, old=None):
    try:
        module = importlib.import_module("cad2gis.commands.adapters.echo")
    except ModuleNotFoundError:
        pytest.fail("ECHO command host missing")
    from cad2gis.design.echo.projection import EchoResearchPolicy

    old = old or current_service(tmp_path, eja02_design)
    root = (
        next(iter(old.echo_policies.values())).root_uuid
        if hasattr(old, "echo_policies")
        else next(
            x.fw_uuid
            for x in old.read_snapshot().package.objects
            if x.object_type == "SITE" and x.state == "FACT"
        )
    )
    policy = policy_record(root)
    policy.update(
        metric_crs="EPSG:26191",
        device_specs=[{"spec_id": "research256", "capacity": 256, "cost": 5.0}],
        corridor_specs=[{"spec_id": "research1024", "capacity": 1024, "cost": 0.1}],
    )
    return module.EchoProjectService(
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
        echo_policies=[EchoResearchPolicy.model_validate(policy)],
    )


def proposed(host):
    req = request(
        host,
        "design.propose_echo",
        {"policy_ref": "test:echo", "count": 3, "time_limit_seconds": 30},
    )
    result = ReviewCommandProvider(service=host).preview(req)
    assert result.status == "PREVIEW", (
        result.error.to_record() if result.error else result.to_record()
    )
    assert len(result.data["portfolio"]["solutions"]) == 3
    return req, result


def transfer_params(result):
    return {
        "artifact_ref": result.data["artifact_ref"],
        "artifact_manifest_sha256": result.data["artifact_manifest_sha256"],
        "structure_digest": result.data["portfolio"]["solutions"][0][
            "structure_digest"
        ],
        "reason": "Review research candidate transfer",
    }


def test_preview_does_not_write_and_exact_transfer_reopens(tmp_path, eja02_design):
    host = service(tmp_path, eja02_design)
    execute(host, "project.migrate_review", {})
    before = host.read_snapshot()
    facts = {
        str(x.fw_uuid): fingerprint(x)
        for x in before.package.objects
        if x.state == "FACT"
    }
    source_bytes = host._native().workspace.source_gpkg.read_bytes()
    records_before = host.store.records()
    req, preview = proposed(host)
    assert preview.preview.diff == [] and not preview.preview.requires_approval
    assert preview.receipt is None
    assert host.store.records() == records_before
    assert fingerprint(host.read_snapshot()) == fingerprint(before)
    assert ReviewCommandProvider(service=host).preview(req) == preview
    intent, result, transfer_preview = execute(
        host, "design.transfer_echo", transfer_params(preview)
    )
    assert result.data["construction_grade"] is False
    assert result.data["requires_revalidation"] is True
    after = host.read_snapshot()
    assert {
        str(x.fw_uuid): fingerprint(x)
        for x in after.package.objects
        if x.state == "FACT"
    } == facts
    additions = [
        x for x in after.package.objects if x.properties.get("echo_artifact_ref")
    ]
    assert additions and all(x.state == "CANDIDATE" for x in additions)
    assert host._native().workspace.source_gpkg.read_bytes() == source_bytes
    reopened = service(tmp_path, eja02_design, old=host)
    assert reopened.read_snapshot().context() == after.context()
    assert reopened.execute(intent) == result
    assert result.receipt.scene_fingerprint == after.context().scene_fingerprint
    old_host = current_service(tmp_path, eja02_design, old=host)
    with pytest.raises(SceneError, match="CAPABILITY_UNAVAILABLE"):
        old_host.read_snapshot()
    (host.scratch_root / "echo_examples.json").write_text(
        json.dumps(
            {
                "preview": preview.to_record(),
                "transfer_preview": transfer_preview.to_record(),
                "execution": intent.to_record(),
                "result": result.to_record(),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_agent_can_preview_but_cannot_transfer(tmp_path, eja02_design):
    host = service(tmp_path, eja02_design)
    host.allowed_channel = "AGENT"
    _, preview = proposed(host)
    req = request(host, "design.transfer_echo", transfer_params(preview))
    result = ReviewCommandProvider(service=host).preview(req)
    assert result.status == "FAILED" and result.error.code == "AGENT_FORBIDDEN"


def test_transfer_refuses_changed_manifest_or_policy(tmp_path, eja02_design):
    host = service(tmp_path, eja02_design)
    execute(host, "project.migrate_review", {})
    _, preview = proposed(host)
    params = transfer_params(preview)
    params["artifact_manifest_sha256"] = "f" * 64
    bad = ReviewCommandProvider(service=host).preview(
        request(host, "design.transfer_echo", params)
    )
    assert bad.status == "FAILED" and bad.error.code == "PREVIEW_MISMATCH"
    host.echo_policies["test:echo"].version = "changed"
    stale = ReviewCommandProvider(service=host).preview(
        request(host, "design.transfer_echo", transfer_params(preview))
    )
    assert stale.status == "FAILED" and stale.error.code == "VERSION_CONFLICT"


def test_pending_transfer_is_invisible_then_exact_recovery(tmp_path, eja02_design):
    host = service(tmp_path, eja02_design)
    execute(host, "project.migrate_review", {})
    _, preview = proposed(host)
    from tests.commands.test_current_design import approve

    intent, _ = approve(host, "design.transfer_echo", transfer_params(preview))
    before = host.read_snapshot().context()

    def fail(stage):
        if stage == "before_receipt":
            raise OSError("Injected ECHO transfer failure")

    host.failure_hook = fail
    failed = host.execute(intent)
    assert failed.status == "FAILED"
    assert host.store.get(intent.execution_id)["state"] == "PENDING"
    host.failure_hook = None
    with pytest.raises(SceneError, match="TRANSACTION_FAILED"):
        host.read_snapshot()
    assert host.store.project()["revision"] == before.revision
    reopened = service(tmp_path, eja02_design, old=host)
    recovered = reopened.recover(intent.execution_id)
    assert recovered.status == "SUCCEEDED", recovered.to_record()
    assert reopened.execute(intent) == recovered


def test_existing_working_lock_requires_explicit_adapter(tmp_path, eja02_design):
    host = service(tmp_path, eja02_design)
    execute(host, "project.migrate_review", {})
    target = next(x for x in host.read_snapshot().package.objects if x.state == "FACT")
    execute(
        host,
        "review.set_manual_lock",
        {
            "object_uuids": [str(target.fw_uuid)],
            "locked": True,
            "reason": "Preserve design input",
        },
    )
    req = request(host, "design.propose_echo", {"policy_ref": "test:echo"})
    result = ReviewCommandProvider(service=host).preview(req)
    assert (
        result.status == "FAILED"
        and result.error.details["reason"] == "ECHO_PROTECTED_DESIGN_ADAPTER_REQUIRED"
    )


def test_repinned_bundle_cannot_grant_itself_a_new_host_attestation(
    tmp_path, eja02_design
):
    import hashlib

    from cad2gis.commands.adapters.survey import _sha

    host = service(tmp_path, eja02_design)
    execute(host, "project.migrate_review", {})
    req, preview = proposed(host)
    root = host.scratch_root / "echo_previews" / preview.data["artifact_ref"]
    path = root / "job.json"
    job = json.loads(path.read_text(encoding="utf-8"))
    job["portfolio"]["solutions"][0]["total_cost"] = 0.0
    path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    manifest_path = root / "conversion_bundle.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["metadata"]["job_digest"] = fingerprint(job)
    pin = next(x for x in manifest["files"] if x["path"] == "job.json")
    pin.update(
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        size_bytes=path.stat().st_size,
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    params = transfer_params(preview)
    params["artifact_manifest_sha256"] = _sha(root / "conversion_bundle.json")
    response = ReviewCommandProvider(service=host).preview(
        request(host, "design.transfer_echo", params)
    )
    assert response.status == "FAILED" and response.error.code == "PREVIEW_MISMATCH"
    cached = ReviewCommandProvider(service=host).preview(req)
    assert cached.status == "FAILED" and cached.error.code == "PREVIEW_MISMATCH"
