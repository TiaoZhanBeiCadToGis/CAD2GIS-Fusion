import hashlib
import json
from uuid import uuid4

import pytest

from tests.topology.test_preview import service


def provider(tmp_path, channel="SCRIPT"):
    from cad2gis.commands.network import NetworkCommandProvider

    domain, snapshot = service(tmp_path)
    return (
        NetworkCommandProvider(
            lambda: snapshot,
            service=domain,
            allowed_channel=channel,
            actor_id="designer",
        ),
        domain,
        snapshot,
    )


def request(value, **changes):
    from cad2gis.commands.v1_4 import CommandRequestV1_4

    fields = {
        "request_id": uuid4(),
        "command_id": "topology.assemble_preview",
        "actor_id": "designer",
        "channel": value._channel,
        "context": value.context(),
        "parameters": {"policy_ref": "reviewed-network"},
    }
    fields.update(changes)
    return CommandRequestV1_4(**fields)


def test_cached_readback_rechecks_current_revision(tmp_path, monkeypatch):
    value, domain, snapshot = provider(tmp_path)
    req = request(value)
    assert value.preview(req).status == "PREVIEW"
    original = domain.open

    def changing(*args, **kwargs):
        result = original(*args, **kwargs)
        snapshot.package.revision += 1
        return result

    monkeypatch.setattr(domain, "open", changing)
    result = value.preview(req)
    assert result.status == "FAILED" and result.error.code == "REVISION_CONFLICT"


def test_cached_readback_obeys_cancel_during_validation(tmp_path, monkeypatch):
    value, domain, _ = provider(tmp_path)
    req = request(value)
    assert value.preview(req).status == "PREVIEW"
    state = {"cancelled": False}
    original = domain._open

    def cancelling(*args, **kwargs):
        state["cancelled"] = True
        return original(*args, **kwargs)

    monkeypatch.setattr(domain, "_open", cancelling)
    result = value.preview(req, cancelled=lambda: state["cancelled"])
    assert result.status == "CANCELLED" and result.error.code == "CANCELLED"


@pytest.mark.parametrize("channel", ["SCRIPT", "QGIS", "AGENT"])
def test_channels_execute_real_preview_and_inherited_reads(tmp_path, channel):
    from cad2gis.commands.v1_4 import NetworkPreviewData

    value, domain, snapshot = provider(tmp_path, channel)
    before = snapshot.to_record()
    req = request(value)
    result = value.preview(req)
    assert result.status == "PREVIEW", result.error
    data = NetworkPreviewData.model_validate(result.data)
    assert data.object_count == 5 and data.l0_candidate_count == 1
    assert data.capacity_checks[0].status == "PASS"
    assert data.publication_status == "NOT_PUBLISHED"
    assert result.preview.contract_version == "1.4" and result.receipt is None
    assert result.provenance == "REAL" and result.sample_kind == "SYNTHETIC_TEST"
    assert result.preview.requires_approval is False
    assert value.preview(req).to_record() == result.to_record()
    assert (
        domain.open(result.preview.preview_id, value._load()).business_digest
        == data.business_digest
    )
    assert snapshot.to_record() == before
    read = value.request(
        request(value, command_id="project.check_readiness", parameters={})
    )
    assert read.status == "SUCCEEDED" and not read.data["ready"]
    assert value.execute({}).status == "FAILED" and value.result(uuid4()) is None


def test_l0_generation_returns_unapplied_candidates_and_real_labels(tmp_path):
    value, _, snapshot = provider(tmp_path)
    original = snapshot.package.to_record()
    result = value.preview(request(value, command_id="gap.generate_candidates"))
    assert result.status == "PREVIEW", result.error
    candidate = result.data["l0_candidates"][0]
    assert candidate["state"] == "CANDIDATE" and candidate["automation_level"] == "L0"
    assert candidate["requires_human_review"] is True
    assert snapshot.package.to_record() == original


@pytest.mark.parametrize(
    "parameters",
    [
        {"policy_ref": "reviewed-network", "path": "C:/private"},
        {"policy_ref": "reviewed-network", "automation_level": "L2"},
        {"policy_ref": "not-registered"},
    ],
)
def test_request_cannot_supply_paths_rules_or_higher_automation(tmp_path, parameters):
    value, domain, _ = provider(tmp_path)
    result = value.preview(request(value, parameters=parameters))
    assert result.status == "FAILED" and result.error.code == "INVALID_REQUEST"
    assert not list((domain.scratch_root / "previews").iterdir())


def test_actor_and_channel_are_authorized_before_loader_io(tmp_path, monkeypatch):
    value, _, _ = provider(tmp_path)
    req = request(value, actor_id="attacker")
    monkeypatch.setattr(value, "_loader", lambda: pytest.fail("unauthorized I/O"))
    assert value.preview(req).error.code == "AGENT_FORBIDDEN"


def test_context_changed_during_work_discards_result(tmp_path, monkeypatch):
    value, domain, snapshot = provider(tmp_path)
    req = request(value)
    original = domain.prepare

    def changing(*args, **kwargs):
        result = original(*args, **kwargs)
        snapshot.package.revision += 1
        return result

    monkeypatch.setattr(domain, "prepare", changing)
    result = value.preview(req)
    assert result.status == "FAILED" and result.error.code == "REVISION_CONFLICT"
    assert not list((domain.scratch_root / "previews").iterdir())


def test_cache_rejects_rebound_artifact_and_changed_intent(tmp_path):
    value, domain, _ = provider(tmp_path)
    req = request(value)
    result = value.preview(req)
    assert result.status == "PREVIEW", result.error
    changed = req.model_copy(
        update={"parameters": {"policy_ref": "reviewed-network", "timeout_seconds": 3}}
    )
    assert value.preview(changed).error.code == "IDEMPOTENCY_CONFLICT"
    root = domain.scratch_root / "previews" / str(result.preview.preview_id)
    log = root / "worker.log"
    log.write_bytes(log.read_bytes() + b"diagnostic only")
    manifest = root / "conversion_bundle.json"
    bundle = json.loads(manifest.read_text(encoding="utf-8"))
    pin = next(x for x in bundle["files"] if x["path"] == "worker.log")
    pin.update(
        sha256=hashlib.sha256(log.read_bytes()).hexdigest(),
        size_bytes=log.stat().st_size,
    )
    manifest.write_text(json.dumps(bundle), encoding="utf-8")
    assert value.preview(req).error.code == "PREVIEW_MISMATCH"


def test_policy_change_invalidates_context_and_cancellation_has_no_receipt(tmp_path):
    value, domain, _ = provider(tmp_path)
    req = request(value)
    domain.policies["reviewed-network"].issue_rules.version = "new"
    assert value.preview(req).error.code == "VERSION_CONFLICT"
    result = value.preview(request(value), cancelled=lambda: True)
    assert result.status == "CANCELLED" and result.error.code == "CANCELLED"
    assert result.receipt is None


def test_preview_rows_are_bounded_and_do_not_expose_private_diagnostic_fields(tmp_path):
    from cad2gis.scene.models import IssueRecord
    from tests.topology.test_assembly import uid

    value, _, snapshot = provider(tmp_path)
    snapshot.package.issues.extend(
        IssueRecord(
            fw_uuid=uid(10000 + index),
            rule_id="SOURCE_WARNING",
            severity="INFO",
            blocks_publication=False,
            message_key="source.warning",
            native_detail={"host_path": "D:/private/internal"},
        )
        for index in range(110)
    )
    result = value.preview(request(value))
    assert result.status == "PREVIEW", result.error
    assert len(result.data["issues"]) == 100 and result.data["issue_count"] > 100
    assert result.data["has_more"] is True
    assert "private" not in json.dumps(result.data)


@pytest.mark.parametrize(
    "level,start", [("OBJECT", 2), ("NETWORK", 3), ("EVIDENCE", 2), ("FIBRE", 3)]
)
def test_four_level_trace_read_uses_same_snapshot_and_ids(tmp_path, level, start):
    from tests.topology.test_assembly import uid

    value, _, snapshot = provider(tmp_path)
    before = snapshot.to_record()
    result = value.request(
        request(
            value,
            command_id="trace.run",
            parameters={
                "policy_ref": "reviewed-network",
                "start_uuid": str(uid(start)),
                "level": level,
            },
        )
    )
    assert result.status == "SUCCEEDED", result.error
    assert result.data["level"] == level and result.data["start_uuid"] == str(
        uid(start)
    )
    assert result.receipt is None and snapshot.to_record() == before
    if level == "FIBRE":
        assert result.data["status"] == "UNVERIFIABLE"


def test_object_trace_rejects_direction_and_unknown_policy(tmp_path):
    from tests.topology.test_assembly import uid

    value, _, _ = provider(tmp_path)
    params = {
        "policy_ref": "reviewed-network",
        "start_uuid": str(uid(2)),
        "level": "OBJECT",
        "direction": "UPSTREAM",
    }
    result = value.request(request(value, command_id="trace.run", parameters=params))
    assert result.status == "FAILED" and result.error.code == "INVALID_REQUEST"
    params.update(policy_ref="unknown", direction="BOTH")
    result = value.request(request(value, command_id="trace.run", parameters=params))
    assert result.status == "FAILED" and result.error.code == "INVALID_REQUEST"
