import json

import pytest
from cad2gis.scene.service import SceneError


def api():
    from cad2gis.scene.conversion_artifacts import freeze_artifacts, verify_artifacts

    return freeze_artifacts, verify_artifacts


def test_freeze_pins_every_byte_and_preserves_metadata(tmp_path):
    (tmp_path / "native").mkdir()
    (tmp_path / "native" / "report.json").write_text('{"future":7}')
    metadata = {"sample_kind": "SYNTHETIC_TEST", "vendor": {"unknown": "kept"}}
    value = api()[0](tmp_path, metadata)
    assert value["metadata"] == metadata
    assert api()[1](tmp_path) == value
    assert value["files"][0]["path"] == "native/report.json"
    assert value["files"][0]["size_bytes"] == 12
    (tmp_path / "native" / "report.json").write_text('{"future":8}')
    with pytest.raises(SceneError, match="IMPORT_FAILED"):
        api()[1](tmp_path)


def test_unlisted_file_and_active_database_are_refused(tmp_path):
    (tmp_path / "a.gpkg").write_bytes(b"test")
    api()[0](tmp_path, {})
    (tmp_path / "a.gpkg-wal").write_bytes(b"active")
    with pytest.raises(SceneError):
        api()[1](tmp_path)
    with pytest.raises(SceneError):
        api()[0](tmp_path, {})


@pytest.mark.parametrize("path", ["../outside", "D:/outside", "/outside", "a\\b"])
def test_manifest_escape_refused(tmp_path, path):
    (tmp_path / "a").write_bytes(b"a")
    api()[0](tmp_path, {})
    manifest = tmp_path / "conversion_bundle.json"
    value = json.loads(manifest.read_text())
    value["files"][0]["path"] = path
    manifest.write_text(json.dumps(value))
    with pytest.raises(SceneError):
        api()[1](tmp_path)
