import json

import pytest
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from tests.topology.test_changeset import change, setup


def service(tmp_path):
    from cad2gis.topology.impact_preview import ImpactPreviewService

    before, network, policy = setup()
    domain = ImpactPreviewService(
        project_uuid=before.package.manifest.project_uuid,
        scene_uuid=before.package.manifest.scene_uuid,
        actor_id="designer",
        sample_kind="SYNTHETIC_TEST",
        scratch_root=tmp_path / "impact",
        policies=[network],
        change_policies=[policy],
    )
    batch = {
        "version": "1.0",
        "base_fingerprint": fingerprint(before),
        "changes": [change()],
    }
    return domain, before, batch


def test_impact_worker_produces_pinned_deterministic_detached_preview(tmp_path):
    domain, before, batch = service(tmp_path)
    original = before.to_record()
    first = domain.prepare(before, "reviewed-network", batch)
    opened = domain.open(first.preview_id, before)
    second = domain.prepare(before, "reviewed-network", batch)
    assert first.business_digest == opened.business_digest == second.business_digest
    assert first.report.capacity_changes[0].after.status == "UNVERIFIABLE"
    assert before.to_record() == original
    assert not list((domain.scratch_root / "staging").iterdir())


@pytest.mark.parametrize("kind", ["source", "policy", "changeset", "report"])
def test_stale_or_tampered_impact_cannot_be_reopened(tmp_path, kind):
    domain, before, batch = service(tmp_path)
    result = domain.prepare(before, "reviewed-network", batch)
    if kind == "source":
        before.package.revision += 1
    elif kind == "policy":
        domain.change_policies["reviewed-network"].editable_properties.append("note")
    else:
        path = (
            domain.scratch_root / "previews" / str(result.preview_id) / (kind + ".json")
        )
        path.write_text(json.dumps({"invented": True}), encoding="utf-8")
    with pytest.raises(SceneError):
        domain.open(result.preview_id, before)


def test_failed_cancelled_and_timed_out_impact_never_publish(tmp_path):
    domain, before, batch = service(tmp_path)
    with pytest.raises(SceneError) as exc:
        domain.prepare(before, "reviewed-network", batch, cancelled=lambda: True)
    assert exc.value.code == "CANCELLED"
    with pytest.raises(SceneError) as exc:
        domain.prepare(before, "reviewed-network", batch, timeout_seconds=0.001)
    assert exc.value.code == "TIMEOUT"
    batch["changes"][0]["before"] = 999
    with pytest.raises(SceneError):
        domain.prepare(before, "reviewed-network", batch)
    assert not list((domain.scratch_root / "previews").iterdir())
    assert not list((domain.scratch_root / "staging").iterdir())
