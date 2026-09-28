import zipfile

import pytest

from scripts.check_release import is_forbidden_generated_path, release_capability_errors


def test_release_check_allows_tracked_canonical_deliveries():
    assert not is_forbidden_generated_path(
        "project/data/output/final/Indonesia/gpkg/current.gpkg"
    )
    assert not is_forbidden_generated_path(
        "project/data/output/final/Morocco/Shape/CABLE.qml"
    )


def test_release_check_still_rejects_runtime_and_design_outputs():
    assert is_forbidden_generated_path(
        "project/data/output/final/Indonesia/design/gap_inventory.json"
    )
    assert is_forbidden_generated_path("project/data/output/run-123/result.gpkg")
    assert is_forbidden_generated_path("project/data/temp/task/result.json")
    assert is_forbidden_generated_path("web/dist/index.html")


def _write_zip(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)


def _complete_plugin_members():
    return {
        "tracenet_cad2gis/engine/qgis_plugin/cad2gis_design/fibre_dock.py": b"dock",
        "tracenet_cad2gis/engine/qgis_plugin/cad2gis_design/fibre_adapter.py": b"adapter",
        "tracenet_cad2gis/engine/cad2gis/fibre_topology/__init__.py": b"topology",
    }


def _complete_web_members():
    return {
        "FiberWeave/web/dist/index.html": b"<main>FiberWeave</main>",
        "FiberWeave/web/dist/assets/app.js": (
            b"const route='/topology/'; const wizard='topology-project-wizard';"
        ),
    }


@pytest.mark.parametrize(
    ("missing", "expected"),
    [
        (
            "tracenet_cad2gis/engine/qgis_plugin/cad2gis_design/fibre_dock.py",
            "fibre_dock.py",
        ),
        (
            "tracenet_cad2gis/engine/qgis_plugin/cad2gis_design/fibre_adapter.py",
            "fibre_adapter.py",
        ),
        (
            "tracenet_cad2gis/engine/cad2gis/fibre_topology/__init__.py",
            "shared topology package",
        ),
    ],
)
def test_release_capability_gate_rejects_missing_plugin_topology_members(
    tmp_path, missing, expected
):
    plugin = tmp_path / "plugin.zip"
    web = tmp_path / "web.zip"
    members = _complete_plugin_members()
    members.pop(missing)
    _write_zip(plugin, members)
    _write_zip(web, _complete_web_members())

    assert any(expected in item for item in release_capability_errors(plugin, web))


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"const wizard='topology-project-wizard';", "topology route"),
        (b"const route='/topology/';", "topology project wizard"),
    ],
)
def test_release_capability_gate_rejects_missing_web_topology_entry(
    tmp_path, payload, expected
):
    plugin = tmp_path / "plugin.zip"
    web = tmp_path / "web.zip"
    _write_zip(plugin, _complete_plugin_members())
    members = _complete_web_members()
    members["FiberWeave/web/dist/assets/app.js"] = payload
    _write_zip(web, members)

    assert any(expected in item for item in release_capability_errors(plugin, web))
