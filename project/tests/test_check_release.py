import zipfile
from pathlib import Path

import pytest
from scripts.check_release import is_forbidden_generated_path, package_payload, release_capability_errors
from cad2gis.version import __version__

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_package_parity_accepts_git_newlines_without_relaxing_evidence_hashes():
    assert package_payload("project/scripts/run.py", b"print(1)\r\n") == b"print(1)\n"
    assert package_payload("project/scripts/run.py", b"print(2)\r\n") != b"print(1)\n"
    for path in ("project/data/gallery/proof.json", "project/data/reference/proof.json",
                 "project/docs/evidence/proof.json", "project/data/output/final/map.shp"):
        assert package_payload(path, b"source\r\n") == b"source\r\n"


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


def test_plugin_builder_allows_one_explicit_python_runtime_for_all_python_steps():
    script = (PROJECT_ROOT / "scripts" / "build_qgis_plugin.ps1").read_text(
        encoding="utf-8"
    )
    assert "[string]$PythonExecutable = 'python'" in script
    assert script.count("& $PythonExecutable -c") == 2
    assert "& python -c" not in script


def _write_zip(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)


def _complete_plugin_members():
    return {
        "fiberweave/__init__.py": b"def classFactory(iface):\n    return object()\n",
        "fiberweave/metadata.txt": f"[general]\nversion={__version__}\nexperimental={'True' if '-' in __version__ else 'False'}\n".encode(),
        "fiberweave/plugin.py": "FiberWeave 智能设计工作台（预览）".encode(),
        "fiberweave/engine/qgis_plugin/cad2gis_design/fibre_dock.py": b"dock",
        "fiberweave/engine/qgis_plugin/cad2gis_design/fibre_adapter.py": b"adapter",
        "fiberweave/engine/qgis_plugin/cad2gis_design/engineering_dock.py": b"engineering dock",
        "fiberweave/engine/qgis_plugin/cad2gis_design/engineering_adapter.py": b"engineering adapter",
        "fiberweave/engine/cad2gis/fibre_topology/__init__.py": b"topology",
        "fiberweave/engine/cad2gis/design/engineering_workspace.py": b"workspace",
        "fiberweave/engine/cad2gis/design/engineering_workspace_gpkg.py": b"gpkg",
        "fiberweave/engine/cad2gis/design/engineering_workspace_review.py": b"review",
        "fiberweave/engine/cad2gis/design/engineering_workspace_versioning.py": b"versioning",
        "fiberweave/engine/config/design/eja02_candidate_scoring_v1.yaml": b"policy",
    }


def _complete_web_members():
    return {
        "FiberWeave/web/dist/index.html": b"<main>FiberWeave</main>",
        "FiberWeave/web/dist/assets/app.js": (
            b"const route='/topology/'; const wizard='topology-project-wizard';"
        ),
    }


@pytest.mark.parametrize("entry", [None, b"# empty entry\n", b"def classFactory(:\n"])
def test_release_gate_rejects_namespace_or_invalid_plugin_entry(tmp_path, entry):
    members = _complete_plugin_members()
    if entry is None:
        members.pop("fiberweave/__init__.py")
    else:
        members["fiberweave/__init__.py"] = entry
    plugin = tmp_path / "plugin.zip"
    web = tmp_path / "web.zip"
    _write_zip(plugin, members)
    _write_zip(web, _complete_web_members())
    assert "Plugin root classFactory entry is missing or invalid" in release_capability_errors(plugin, web)


@pytest.mark.parametrize(
    ("missing", "expected"),
    [
        (
            "fiberweave/engine/qgis_plugin/cad2gis_design/fibre_dock.py",
            "fibre_dock.py",
        ),
        (
            "fiberweave/engine/qgis_plugin/cad2gis_design/fibre_adapter.py",
            "fibre_adapter.py",
        ),
        (
            "fiberweave/engine/cad2gis/fibre_topology/__init__.py",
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
    ("missing", "expected"),
    [
        (
            "fiberweave/engine/qgis_plugin/cad2gis_design/engineering_dock.py",
            "engineering_dock.py",
        ),
        (
            "fiberweave/engine/qgis_plugin/cad2gis_design/engineering_adapter.py",
            "engineering_adapter.py",
        ),
        (
            "fiberweave/engine/cad2gis/design/engineering_workspace.py",
            "engineering workspace core",
        ),
        (
            "fiberweave/engine/cad2gis/design/engineering_workspace_gpkg.py",
            "engineering workspace GeoPackage",
        ),
        (
            "fiberweave/engine/cad2gis/design/engineering_workspace_review.py",
            "engineering workspace review",
        ),
        (
            "fiberweave/engine/cad2gis/design/engineering_workspace_versioning.py",
            "engineering workspace versioning",
        ),
        (
            "fiberweave/engine/config/design/eja02_candidate_scoring_v1.yaml",
            "EJA02 scoring policy",
        ),
    ],
)
def test_release_capability_gate_rejects_missing_engineering_workspace_members(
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
    ("member", "payload", "expected"),
    [
        (
            "fiberweave/metadata.txt",
            b"[general]\nversion=1.0.0\nexperimental=False\n",
            "host metadata",
        ),
        (
            "fiberweave/plugin.py",
            b"no workbench menu marker",
            "workbench menu",
        ),
    ],
)
def test_release_capability_gate_rejects_wrong_preview_identity(
    tmp_path, member, payload, expected
):
    plugin = tmp_path / "plugin.zip"
    web = tmp_path / "web.zip"
    members = _complete_plugin_members()
    members[member] = payload
    _write_zip(plugin, members)
    _write_zip(web, _complete_web_members())

    assert any(expected in item for item in release_capability_errors(plugin, web))


def test_release_capability_gate_rejects_nested_qgis_metadata(tmp_path):
    plugin = tmp_path / "plugin.zip"
    web = tmp_path / "web.zip"
    members = _complete_plugin_members()
    members[
        "fiberweave/engine/qgis_plugin/cad2gis_design/metadata.txt"
    ] = f"[general]\nversion={__version__}\nexperimental={'True' if '-' in __version__ else 'False'}\n".encode()
    _write_zip(plugin, members)
    _write_zip(web, _complete_web_members())

    assert any(
        "exactly one root metadata.txt" in item
        for item in release_capability_errors(plugin, web)
    )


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
