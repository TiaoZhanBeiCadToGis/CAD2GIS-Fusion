import threading
from uuid import UUID

import pytest
from cad2gis.scene.service import SceneError
from tests.scene.test_conversion_bridge import prepare, service


@pytest.mark.parametrize(
    "change", ["evidence", "readiness", "rules", "source_binding", "losses", "issues"]
)
def test_repinned_snapshot_cannot_invent_source_claims(tmp_path, small_dxf, change):
    import hashlib
    import json

    from cad2gis.commands.real import ReadSnapshot
    from cad2gis.scene.models import fingerprint

    value, _ = service(tmp_path, small_dxf)
    result = prepare(value)
    root = value.scratch_root / "previews" / str(result.preview_id)
    path = root / "snapshot.json"
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    if change == "evidence":
        if snapshot["package"]["evidence"]:
            snapshot["package"]["evidence"][0]["normalized_value"] = (
                "ALTERED_SOURCE_CLAIM"
            )
        else:
            snapshot["package"]["evidence"].append(
                {
                    "fw_uuid": str(UUID(int=999999)),
                    "object_uuid": snapshot["package"]["objects"][0]["fw_uuid"],
                    "source_uuid": snapshot["package"]["manifest"]["sources"][0][
                        "source_uuid"
                    ],
                    "source_entity_id": "NOT_IN_SOURCE",
                    "field_name": "households",
                    "raw_value": "NR",
                    "normalized_value": 999,
                    "grade": "SOURCE_STRUCTURED",
                    "rule_id": "FAKE_RULE",
                    "rule_version": "1",
                    "confirmed": False,
                }
            )
    elif change == "readiness":
        for name in ("project_validation", "design_validation"):
            snapshot[name] = {"status": "PASS", "issue_uuids": [], "blocking_count": 0}
        snapshot["project_missing_items"] = snapshot["design_missing_items"] = []
    elif change == "rules":
        snapshot["package"]["manifest"]["versions"]["ruleset"] = "FORGED_RULES"
    elif change == "source_binding":
        snapshot["source_binding"]["config_digest"] = "0" * 64
    elif change == "losses":
        for name in ("project_missing_items", "design_missing_items"):
            snapshot[name] = []
        snapshot["cad_audit"]["losses"] = []
        snapshot["package"]["manifest"]["missing_items"] = []
    else:
        snapshot["package"]["issues"] = []
        for name in ("project_validation", "design_validation"):
            snapshot[name] = {
                "status": "UNVERIFIABLE",
                "issue_uuids": [],
                "blocking_count": 0,
            }
    snapshot = ReadSnapshot.model_validate(snapshot).to_record()
    path.write_text(json.dumps(snapshot), encoding="utf-8")
    manifest_path = root / "conversion_bundle.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["metadata"]["business_digest"] = fingerprint(snapshot)
    pin = next(x for x in manifest["files"] if x["path"] == "snapshot.json")
    pin.update(
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        size_bytes=path.stat().st_size,
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(SceneError):
        value.open(result.preview_id)


def test_shared_scratch_cannot_discard_another_projects_preview(tmp_path, small_dxf):
    from cad2gis.scene.conversion_bridge import ConversionService

    owner, _ = service(tmp_path, small_dxf)
    result = prepare(owner)
    other = ConversionService(
        project_uuid=UUID(int=9001),
        scene_uuid=UUID(int=9002),
        resource_root=owner.resource_root,
        resources=list(owner.resources.values()),
        scratch_root=owner.scratch_root,
        actor_id="other-designer",
        sample_kind="SYNTHETIC_TEST",
    )
    with pytest.raises(SceneError) as exc:
        other.discard(result.preview_id)
    assert exc.value.code == "CONTEXT_MISMATCH"
    assert owner.open(result.preview_id).business_digest == result.business_digest


def test_cancel_during_readback_never_publishes(tmp_path, small_dxf, monkeypatch):
    import cad2gis.scene.conversion_projection as projection

    value, _ = service(tmp_path, small_dxf)
    cancelled = threading.Event()
    original = projection.verify_projection

    def checking(*args):
        original(*args)
        cancelled.set()

    monkeypatch.setattr(projection, "verify_projection", checking)
    with pytest.raises(SceneError) as exc:
        prepare(value, cancelled=cancelled.is_set)
    assert exc.value.code == "CANCELLED"
    assert not list((value.scratch_root / "previews").iterdir())


def test_source_change_during_readback_never_publishes(
    tmp_path, small_dxf, monkeypatch
):
    import cad2gis.scene.conversion_projection as projection

    value, source = service(tmp_path, small_dxf)
    original = projection.verify_projection

    def checking(*args):
        original(*args)
        source.write_bytes(source.read_bytes() + b"\n")

    monkeypatch.setattr(projection, "verify_projection", checking)
    with pytest.raises(SceneError) as exc:
        prepare(value)
    assert exc.value.code == "VERSION_CONFLICT"
    assert not list((value.scratch_root / "previews").iterdir())
