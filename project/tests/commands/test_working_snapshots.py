"""Complete immutable working snapshots and non-overwriting registered exports."""

import hashlib
import importlib.util
import json
from pathlib import Path
from uuid import uuid4

import pytest

from cad2gis.commands.adapters.working_state import WorkingState, overlay
from cad2gis.commands.models import CommandRequest, ValidationSummary
from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import (
    EngineeringObject,
    EngineeringPackage,
    IssueRecord,
    ReviewRecord,
    fingerprint,
)
from cad2gis.scene.service import SceneError
from tests.topology.test_assembly import package, uid


def snapshot_api():
    assert (
        importlib.util.find_spec("cad2gis.commands.adapters.working_snapshots")
        is not None
    ), "complete snapshot adapter missing"
    from cad2gis.commands.adapters import working_snapshots

    return working_snapshots


def example():
    value = ReadSnapshot(package=package())
    state = WorkingState(
        objects=[
            EngineeringObject(
                fw_uuid=uid(901),
                object_type="IMB",
                state="CANDIDATE",
                properties={"raw_fields": {"unknown": "NR"}},
            )
        ],
        locks={
            str(uid(4)): {
                "actor_id": "designer",
                "reason": "preserve",
                "value_digest": fingerprint(value.package.objects[-1]),
            }
        },
        dirty_uuids=[str(uid(901))],
        imports={
            "audit": {
                "identity_mappings": [
                    {
                        "source_uuid": str(uid(902)),
                        "target_uuid": str(uid(4)),
                        "source_object": {"raw": "preserved"},
                    }
                ]
            }
        },
    )
    value = overlay(value, state)
    value.package.revision = 6
    value.package.receipt_uuids = [uid(903)]
    request = CommandRequest(
        request_id=uuid4(),
        command_id="working.freeze_snapshot",
        actor_id="designer",
        channel="SCRIPT",
        context=value.context(),
        parameters={"reason": "logical checkpoint"},
    )
    return value, request


def test_snapshot_preserves_every_typed_table_working_audit_and_failing_status():
    api = snapshot_api()
    value, request = example()
    before = value.to_record()
    frozen = api.make_snapshot(request, value)
    restored = api.verify_snapshot(frozen)
    assert restored.to_record() == before
    assert frozen["input_revision"] == 6
    assert len(frozen["content_digest"]) == 64
    assert (
        frozen["content_digest"] == api.make_snapshot(request, value)["content_digest"]
    )
    assert frozen["approval_state"] == "NOT_ENGINEERING_APPROVED"
    assert (
        frozen["publication_status"] == "NOT_PUBLISHED"
        and frozen["construction_grade"] is False
    )
    assert frozen["snapshot_ref"] == api.make_snapshot(request, value)["snapshot_ref"]
    value.package.objects[0].code = "CHANGED_LATER"
    assert (
        api.make_snapshot(
            request.model_copy(
                update={"request_id": uuid4(), "context": value.context()}
            ),
            value,
        )["content_digest"]
        != frozen["content_digest"]
    )
    assert api.verify_snapshot(frozen).package.objects[0].code != "CHANGED_LATER"
    assert frozen["payload"] == before


def test_complete_snapshot_keeps_context_carriers_ports_fibres_splices_reviews_and_unknown_fields():
    api = snapshot_api()
    path = Path(__file__).resolve().parents[2] / "cad2gis/commands/fixtures/normal.json"
    fixture = json.loads(path.read_text(encoding="utf-8"))
    value = ReadSnapshot(
        package=EngineeringPackage.model_validate(fixture["package"]),
        candidates=fixture["candidates"],
    )
    candidate = value.candidates[0].candidate_uuid
    value.package.receipt_uuids.append(uid(991))
    value.package.reviews.append(
        ReviewRecord(
            fw_uuid=uid(990),
            candidate_uuid=candidate,
            action="NEEDS_INFORMATION",
            actor_id="designer",
            reason="keep missing evidence",
            revision_before=0,
            revision_after=1,
            receipt_uuid=uid(991),
        )
    )
    value.package.issues.append(
        IssueRecord(
            fw_uuid=uid(992),
            rule_id="MISSING_ENGINEERING_EVIDENCE",
            severity="BLOCKER",
            object_uuids=[candidate],
            blocks_publication=True,
            message_key="missing",
        )
    )
    value.design_validation = ValidationSummary(
        status="FAIL", blocking_count=1, issue_uuids=[uid(992)]
    )
    value.package.objects[0].__pydantic_extra__["future_vendor_field"] = {
        "mode": "UNKNOWN"
    }
    value = ReadSnapshot.model_validate(value.to_record())
    for name in (
        "context",
        "planning",
        "topology",
        "carriers",
        "ports",
        "fibres",
        "splices",
        "evidence",
        "issues",
        "reviews",
    ):
        assert getattr(value.package, name)
    req = CommandRequest(
        request_id=uuid4(),
        command_id="working.freeze_snapshot",
        actor_id="designer",
        channel="SCRIPT",
        context=value.context(),
        parameters={"reason": "all tables"},
    )
    restored = api.verify_snapshot(api.make_snapshot(req, value))
    assert restored.to_record() == value.to_record()


@pytest.mark.parametrize("field", ["payload", "context", "authority"])
def test_snapshot_refuses_tampered_content_context_and_false_authority(field):
    api = snapshot_api()
    value, request = example()
    frozen = api.make_snapshot(request, value)
    if field == "payload":
        frozen["payload"]["package"]["objects"][0]["code"] = "TAMPERED"
    elif field == "context":
        frozen["frozen_context"]["revision"] += 1
    else:
        frozen["construction_grade"] = True
    with pytest.raises((SceneError, ValueError)):
        api.verify_snapshot(frozen)


def test_export_roundtrip_uses_receipt_sha_and_never_overwrites(tmp_path):
    api = snapshot_api()
    value, request = example()
    frozen = api.make_snapshot(request, value)
    payload = api.export_bytes(frozen, uuid4())
    root = tmp_path / "exports"
    root.mkdir()
    sha = api.publish_export(root, "checked.json", payload)
    restored = api.load_export(root / "checked.json", expected_sha256=sha)
    assert restored.to_record() == value.to_record()
    with pytest.raises(SceneError):
        api.publish_export(root, "checked.json", payload)
    assert (root / "checked.json").read_bytes() == payload
    changed = json.loads(payload)
    changed["snapshot"]["payload"]["package"]["objects"][0]["code"] = "REPLACED"
    (root / "checked.json").write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(SceneError):
        api.load_export(root / "checked.json", expected_sha256=sha)


def test_export_parses_the_same_bytes_as_the_receipt_checksum(tmp_path, monkeypatch):
    api = snapshot_api()
    value, request = example()
    original = api.export_bytes(api.make_snapshot(request, value), uuid4())
    value.package.objects[0].code = "REPLACEMENT"
    replacement_request = request.model_copy(
        update={"request_id": uuid4(), "context": value.context()}
    )
    replacement = api.export_bytes(
        api.make_snapshot(replacement_request, value), uuid4()
    )
    path = tmp_path / "pinned.json"
    path.write_bytes(original)
    read_text = Path.read_text

    def swapped_read_text(current, *args, **kwargs):
        if current == path:
            return replacement.decode("utf-8")
        return read_text(current, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", swapped_read_text)
    restored = api.load_export(
        path, expected_sha256=hashlib.sha256(original).hexdigest()
    )
    assert restored.package.objects[0].code != "REPLACEMENT"


@pytest.mark.parametrize(
    "name",
    [
        "../escape.json",
        "C:/escape.json",
        "nested/file.json",
        "CON.json",
        "NUL.json",
        "file.json.",
        ".hidden.json",
        "file.txt",
    ],
)
def test_export_refuses_unsafe_or_non_json_names_without_writing(tmp_path, name):
    api = snapshot_api()
    value, request = example()
    payload = api.export_bytes(api.make_snapshot(request, value), uuid4())
    with pytest.raises(SceneError):
        api.publish_export(tmp_path, name, payload)
    assert not list(tmp_path.iterdir())
