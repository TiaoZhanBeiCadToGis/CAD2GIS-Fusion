import threading

import pytest
from cad2gis.scene.service import SceneError
from tests.scene.test_conversion_bridge import prepare, service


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
