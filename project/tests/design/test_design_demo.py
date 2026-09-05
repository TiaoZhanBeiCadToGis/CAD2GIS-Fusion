"""Offline demo contract: real packages, moved runtime, hostile manifests."""
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

PROJECT = Path(__file__).resolve().parents[2]
BUILDER = PROJECT / "scripts/build_design_demo.py"


def run_script(script, *args, cwd=None):
    return subprocess.run([sys.executable, "-X", "utf8", "-I", "-B", str(script), *map(str, args)],
                          cwd=cwd, capture_output=True, text=True, encoding="utf-8")


def inventory(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("demo-build") / "bundle"
    result = run_script(BUILDER, "--output", root)
    assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(result.stdout)["ok"] is True
    return root


def test_builder_cli_available_and_outputs_three_real_packages(tmp_path):
    assert BUILDER.is_file(), "Task2 builder is missing"
    target = tmp_path / "new bundle"
    result = run_script(BUILDER, "--output", target)
    assert result.returncode == 0, result.stderr + result.stdout
    from cad2gis.design.writers import load_candidate_package
    packages = [load_candidate_package(target / "candidates" / name)
                for name in ("option-a", "option-b", "relative")]
    a, b, relative = (p.scenarios[0] for p in packages)
    assert a.mode.value == b.mode.value == "COMPLETION"
    assert a.metadata["synthetic_objective"] != b.metadata["synthetic_objective"]
    assert a.candidate_relations[0].target_object_id == "box"
    assert b.candidate_relations[0].target_object_id == "other"
    assert a.candidate_objects[0].proposed_geometry != b.candidate_objects[0].proposed_geometry
    assert relative.spatial_status.value == "RELATIVE_SPACE"
    assert packages[2].output_crs is None
    for package in packages:
        assert package.sample_kind == "SYNTHETIC_TEST"
        assert package.manifest["publication_status"] == "NOT_PUBLISHED"
        scenario = package.scenarios[0]
        assert package.alternatives[scenario.scenario_id]["choices"] == ["box", "other"]
        for obj in scenario.candidate_objects:
            assert obj.code is None and obj.attributes["CAPACITE"] is None
            assert obj.attributes["construction_parameters"] is None
            assert obj.original_geometry is not None and obj.proposed_geometry is not None


def test_relocated_offline_selfcheck_is_readonly_and_uses_bundled_sources(built, tmp_path):
    moved = tmp_path / "搬移 空格" / "审核演示"
    moved.parent.mkdir()
    shutil.copytree(built, moved)
    before = inventory(moved)
    result = run_script(moved / "selfcheck.py", cwd=tmp_path)
    assert result.returncode == 0, result.stderr + result.stdout
    report = json.loads(result.stdout)
    assert report["ok"] and report["offline_socket_guard"]
    assert report["sample_kind"] == "SYNTHETIC_TEST"
    assert report["publication_status"] == "NOT_PUBLISHED"
    assert report["counts"] == {"packages": 3, "scenarios": 3, "objects": 12,
                                 "relations": 3, "actions": 12, "undos": 12}
    assert report["runtime_root"] == str(moved / "runtime/project")
    for case in report["cases"]:
        assert case["full_undo"] and case["ambiguity_rejected"] and case["null_rejected"]
        assert [event["action"] for event in case["history"]] == [
            "ACCEPT", "UNDO", "MODIFY", "UNDO", "REJECT", "UNDO",
            "NEEDS_INFORMATION", "UNDO"]
        assert all(event["actor"] == "SYNTHETIC_TEST_AUTOMATION" for event in case["history"])
    assert inventory(moved) == before


def test_runtime_whitelist_excludes_repository_and_data(built):
    expected = {"cad2gis/__init__.py", "scripts/freeze_design_input.py",
                *["cad2gis/design/" + name + ".py" for name in (
                    "__init__", "models", "input_package", "constraints", "scoring",
                    "review", "writers", "metrics", "qgis_adapter")],
                *["qgis_plugin/cad2gis_design/" + name for name in (
                    "__init__.py", "plugin.py", "dock.py", "metadata.txt")]}
    root = built / "runtime/project"
    assert set(inventory(root)) == expected
    for name in expected:
        assert (root / name).read_bytes() == (PROJECT / name).read_bytes()
    manifest = json.loads((built / "bundle_manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "1.0"
    assert len(manifest["source_revision"]) == 40
    assert manifest["runtime_source_whitelist"] == sorted(expected)
    assert "geopandas" in manifest["dependencies"]["build_versions"]


@pytest.mark.parametrize("existing", ["directory", "file"])
def test_existing_target_never_overwritten(tmp_path, existing):
    target = tmp_path / "occupied"
    if existing == "directory":
        target.mkdir()
        (target / "keep").write_text("keep")
    else:
        target.write_text("keep")
    before = inventory(tmp_path)
    result = run_script(BUILDER, "--output", target)
    assert result.returncode == 1
    assert json.loads(result.stdout)["ok"] is False
    assert inventory(tmp_path) == before


def test_final_path_rejected_without_creating_parent(tmp_path):
    result = run_script(BUILDER, "--output", tmp_path / "FiNaL" / "demo")
    assert result.returncode == 1 and not list(tmp_path.iterdir())


@pytest.mark.parametrize("damage", ["tamper", "missing", "extra", "extra-directory",
                                    "traversal", "absolute", "backslash", "duplicate-key",
                                    "unlisted-runtime", "manifest-sample"])
def test_selfcheck_rejects_unsafe_or_changed_bundle(built, tmp_path, damage):
    target = tmp_path / "bundle"
    shutil.copytree(built, target)
    manifest_path = target / "bundle_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    victim = target / "candidates/option-a/design_summary.json"
    if damage == "tamper":
        victim.write_bytes(victim.read_bytes() + b" ")
    elif damage == "missing":
        victim.unlink()
    elif damage == "extra":
        (target / "unlisted.txt").write_text("extra")
    elif damage == "extra-directory":
        (target / "unexpected").mkdir()
    elif damage == "duplicate-key":
        manifest_path.write_text('{"schema_version":"1.0",' +
                                 manifest_path.read_text(encoding="utf-8")[1:], encoding="utf-8")
    else:
        if damage == "manifest-sample":
            manifest["sample_kind"] = "REAL_CASE"
        elif damage == "unlisted-runtime":
            manifest["files"].pop("runtime/project/cad2gis/design/review.py")
        else:
            name = {"traversal": "../outside", "absolute": "C:/outside",
                    "backslash": "runtime\\outside"}[damage]
            manifest["files"][name] = {"size": 0, "sha256": "0" * 64}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    before = inventory(target)
    result = run_script(target / "selfcheck.py", cwd=tmp_path)
    assert result.returncode == 1, result.stdout
    assert not json.loads(result.stdout)["ok"]
    assert inventory(target) == before


def test_failure_cleans_only_owned_temporary_directory(tmp_path, monkeypatch):
    api = importlib.import_module("scripts.build_design_demo")
    keep = tmp_path / ".design-demo-unrelated"
    keep.mkdir()
    (keep / "keep").write_text("keep")
    def fail(*args, **kwargs):
        raise RuntimeError("injected selfcheck failure")
    monkeypatch.setattr(api, "verify_staged_bundle", fail)
    with pytest.raises(RuntimeError, match="injected"):
        api.build_demo(tmp_path / "demo")
    assert list(tmp_path.iterdir()) == [keep]
    assert (keep / "keep").read_text() == "keep"


def test_link_rejected_before_traversal(built, tmp_path):
    target = tmp_path / "bundle"
    shutil.copytree(built, target)
    link = target / "linked-runtime"
    if os.name == "nt":
        # Junctions do not need Windows symlink privileges.
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link),
                                 str(target / "runtime")], capture_output=True)
        assert result.returncode == 0, result.stderr
    else:
        link.symlink_to(target / "runtime", target_is_directory=True)
    result = run_script(target / "selfcheck.py")
    assert result.returncode == 1
    assert "link" in json.loads(result.stdout)["errors"][0].lower()


def test_process_audit_denies_network_and_selfcheck_bundle_writes(tmp_path):
    target = tmp_path / "离线 构建"
    guard = '''
import os, pathlib, runpy, sys
script, target, mode = sys.argv[1:]
root = pathlib.Path(target).resolve()
def audit(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise RuntimeError("Test audit hook denies network")
    if mode != "readonly":
        return
    if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        path, textmode, flags = args
        if pathlib.Path(os.fsdecode(path)).resolve().is_relative_to(root):
            if (flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)):
                raise RuntimeError("Test audit hook denies bundle write")
    if event in {"os.remove", "os.rmdir", "os.mkdir", "os.rename", "os.chmod"}:
        for path in args[:2] if event == "os.rename" else args[:1]:
            if isinstance(path, (str, bytes, os.PathLike)):
                if pathlib.Path(os.fsdecode(path)).resolve().is_relative_to(root):
                    raise RuntimeError("Test audit hook denies bundle mutation")
sys.addaudithook(audit)
sys.argv = [script, "--output", target] if mode == "build" else [script]
runpy.run_path(script, run_name="__main__")
'''
    for script, mode in ((BUILDER, "build"), (target / "selfcheck.py", "readonly")):
        result = subprocess.run([sys.executable, "-X", "utf8", "-I", "-B", "-c", guard,
                                 str(script), str(target), mode], cwd=tmp_path,
                                capture_output=True, text=True, encoding="utf-8")
        assert result.returncode == 0, result.stdout + result.stderr
        assert json.loads(result.stdout)["ok"]


def test_moved_qgis_launcher_loads_real_package_through_host_boundary(built, tmp_path):
    moved = tmp_path / "QGIS 控制台 空格"
    shutil.copytree(built, moved)
    # QGIS widgets belong to TL's GUI gate. Substitute only lifecycle methods;
    # execute the generated launcher, real plugin module and real ReviewSession.
    code = '''
import pathlib, runpy, sys
from types import SimpleNamespace
root = pathlib.Path(sys.argv[1])
api = runpy.run_path(str(root / "selfcheck.py"))
api["verify_bundle"](root)
api["activate_runtime"](root)
from qgis_plugin.cad2gis_design.plugin import DesignReviewPlugin, ReviewSession
session = ReviewSession()
DesignReviewPlugin.initGui = lambda self: None
DesignReviewPlugin.run = lambda self: setattr(self, "dock", SimpleNamespace(load_package=session.load))
launch = root / "launch_qgis.py"
namespace = {"__file__": str(launch), "__name__": "console_test", "iface": object()}
exec(compile(launch.read_text(encoding="utf-8"), str(launch), "exec"), namespace)
assert session.loaded and session.scenario_id == "synthetic-option-a"
assert session.snapshot()["sample_kind"] == "SYNTHETIC_TEST"
try:
    exec(compile(launch.read_text(encoding="utf-8"), str(launch), "exec"), namespace)
except RuntimeError as exc:
    assert "Unload" in str(exc)
else:
    raise AssertionError("Duplicate launcher accepted")
print("portable-launcher-PASS")
'''
    before = inventory(moved)
    result = subprocess.run([sys.executable, "-X", "utf8", "-I", "-B", "-c", code, str(moved)],
                            cwd=tmp_path, capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "portable-launcher-PASS"
    assert inventory(moved) == before


def test_failed_writer_cleans_staging_and_preserves_siblings(tmp_path, monkeypatch):
    api = importlib.import_module("scripts.build_design_demo")
    from cad2gis.design import writers
    keep = tmp_path / "keep.txt"
    keep.write_bytes(b"keep")
    def fail(*args, **kwargs):
        raise RuntimeError("injected writer failure")
    monkeypatch.setattr(writers, "write_candidate_package", fail)
    with pytest.raises(RuntimeError, match="writer failure"):
        api.build_demo(tmp_path / "demo")
    assert list(tmp_path.iterdir()) == [keep]
    assert keep.read_bytes() == b"keep"


def test_runtime_rejects_preimported_foreign_cad2gis(built, tmp_path):
    code = '''
import runpy, sys, types
foreign = types.ModuleType("cad2gis")
foreign.__file__ = sys.argv[2]
sys.modules["cad2gis"] = foreign
runpy.run_path(sys.argv[1], run_name="__main__")
'''
    result = subprocess.run([sys.executable, "-X", "utf8", "-I", "-B", "-c", code,
                             str(built / "selfcheck.py"), str(tmp_path / "foreign.py")],
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 1
    assert "Mixed runtime" in json.loads(result.stdout)["errors"][0]
