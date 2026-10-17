"""The common host exposes evidence-gated previews without mutating design."""

import hashlib
import json

import pytest

from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.scene.models import fingerprint
from tests.commands.test_current_design import request, service
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


@pytest.mark.parametrize("channel", ["SCRIPT", "AGENT"])
def test_g2_sealed_preview_is_repeatable_bound_and_has_no_write_authority(
    tmp_path, eja02_design, channel
):
    host = service(tmp_path, eja02_design)
    host.allowed_channel = channel
    from cad2gis.commands.planning_models import PlanningPolicy

    host.planning_policies = {
        "project": PlanningPolicy(
            policy_ref="project",
            version="test/1",
            provenance_ref="project:expert",
            confirmed=True,
        )
    }
    provider = ReviewCommandProvider(service=host)
    before = fingerprint(host.read_snapshot())
    req = request(
        host, "topology.propose_network", {"policy_ref": "project", "levels": ["L3"]}
    )
    result = provider.preview(req)
    assert result.status == "PREVIEW", result.to_record()
    assert result.preview.requires_approval is False and result.preview.diff == []
    assert result.data["candidates"] == []
    assert "L3_CAPACITY_AND_SERVICE_EVIDENCE_REQUIRED" in result.data["missing_items"]
    assert result.receipt is None and result.data["construction_grade"] is False
    assert provider.preview(req) == result
    assert fingerprint(host.read_snapshot()) == before
    assert any(x.command_id == "topology.propose_network" for x in provider.describe())
    root = host.scratch_root / "planning_previews" / str(result.preview.preview_id)
    job_path = root / "job.json"
    job = json.loads(job_path.read_text(encoding="utf-8"))
    job["data"]["missing_items"] = []
    job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    bundle_path = root / "conversion_bundle.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    pin = next(x for x in bundle["files"] if x["path"] == "job.json")
    pin.update(
        sha256=hashlib.sha256(job_path.read_bytes()).hexdigest(),
        size_bytes=job_path.stat().st_size,
    )
    bundle["metadata"]["job_digest"] = fingerprint(job)
    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
    repinned = provider.preview(req)
    assert repinned.status == "FAILED" and repinned.error.code == "PREVIEW_MISMATCH"
    original = host.planning_policies["project"]
    host.planning_policies["project"] = original.model_copy(
        update={"version": "test/2"}
    )
    stale = provider.preview(req)
    assert stale.status == "FAILED" and stale.error.code == "VERSION_CONFLICT"


@pytest.mark.parametrize("channel", ["SCRIPT", "AGENT"])
def test_g2_declared_crs_requirement_is_enforced_for_every_channel(
    tmp_path, eja02_design, channel
):
    from cad2gis.commands.planning_models import PlanningPolicy

    host = service(tmp_path, eja02_design)
    host.allowed_channel = channel
    host.project_crs_confirmation = None
    host.planning_policies = {
        "project": PlanningPolicy(
            policy_ref="project",
            version="test",
            provenance_ref="project:expert",
            confirmed=True,
        )
    }
    req = request(
        host, "topology.propose_network", {"policy_ref": "project", "levels": ["L3"]}
    )
    result = ReviewCommandProvider(service=host).preview(req)
    assert result.status == "FAILED" and result.error.code == "CRS_REQUIRED"
