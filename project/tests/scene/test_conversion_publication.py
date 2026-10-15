import threading
from uuid import UUID

import pytest
from cad2gis.scene.service import SceneError
from tests.scene.test_conversion_bridge import prepare, service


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
