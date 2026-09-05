"""Portable, read-only SYNTHETIC_TEST bundle verifier (copied as selfcheck.py).

Only the standard library is imported before the entire inventory is checked.
Hashes detect accidental changes; an unsigned manifest is not an authenticity
signature. Review journals describe automated rehearsal, never human approval.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import socket
import stat
import sys

RUNTIME_SOURCES = (
    "cad2gis/__init__.py",
    "cad2gis/design/__init__.py",
    "cad2gis/design/models.py",
    "cad2gis/design/input_package.py",
    "cad2gis/design/constraints.py",
    "cad2gis/design/scoring.py",
    "cad2gis/design/review.py",
    "cad2gis/design/writers.py",
    "cad2gis/design/metrics.py",
    "cad2gis/design/qgis_adapter.py",
    "scripts/freeze_design_input.py",
    "qgis_plugin/cad2gis_design/__init__.py",
    "qgis_plugin/cad2gis_design/plugin.py",
    "qgis_plugin/cad2gis_design/dock.py",
    "qgis_plugin/cad2gis_design/metadata.txt",
)
GUIDES = ("智能设计演示操作手册.md", "智能设计失败案例与边界说明.md")
PACKAGES = ("option-a", "option-b", "relative")
MANIFEST = "bundle_manifest.json"


def fingerprint(path):
    data = path.read_bytes()
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _safe_name(name):
    _require(isinstance(name, str) and bool(name), "Empty/non-string path")
    path = PurePosixPath(name)
    _require(not path.is_absolute() and "\\" not in name and ":" not in name
             and path.as_posix() == name
             and all(part not in ("", ".", "..") and part == part.rstrip(" .")
                     for part in name.split("/")), f"Unsafe relative path: {name}")
    return path


def _no_link(path):
    info = path.lstat()
    _require(not stat.S_ISLNK(info.st_mode)
             and not (getattr(info, "st_file_attributes", 0) &
                      getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)),
             f"Symlink/reparse link forbidden: {path.name}")


def _inventory(root):
    files, directories = set(), set()
    pending = [root]
    while pending:
        parent = pending.pop()
        for child in parent.iterdir():
            _no_link(child)
            name = child.relative_to(root).as_posix()
            _safe_name(name)
            if child.is_dir():
                directories.add(name)
                pending.append(child)
            else:
                _require(child.is_file(), f"Non-regular file: {name}")
                files.add(name)
    return files, directories


def verify_bundle(directory):
    root = Path(directory).absolute()
    for parent in (root, *root.parents):
        _no_link(parent)
    root = root.resolve(strict=True)
    files, directories = _inventory(root)

    def unique(pairs):
        result = {}
        for key, value in pairs:
            _require(key not in result, f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    manifest = json.loads((root / MANIFEST).read_text(encoding="utf-8"),
                          object_pairs_hook=unique)
    _require(isinstance(manifest, dict), "Manifest must be an object")
    _require(set(manifest) == {"schema_version", "sample_kind", "publication_status",
                              "source_revision", "source_dirty", "demo_version",
                              "runtime_source_whitelist", "dependencies", "files"},
             "Unknown manifest fields")
    _require(manifest["schema_version"] == "1.0" and
             manifest["sample_kind"] == "SYNTHETIC_TEST" and
             manifest["publication_status"] == "NOT_PUBLISHED" and
             manifest["demo_version"] == "synthetic-review-v1", "Manifest identity mismatch")
    _require(isinstance(manifest["source_revision"], str) and
             re.fullmatch(r"[0-9a-f]{40}", manifest["source_revision"]) is not None,
             "Invalid source revision")
    _require(type(manifest["source_dirty"]) is bool, "Invalid source dirty flag")
    _require(manifest["runtime_source_whitelist"] == sorted(RUNTIME_SOURCES),
             "Runtime whitelist mismatch")
    _require(isinstance(manifest["dependencies"], dict), "Invalid dependency declaration")
    recorded = manifest["files"]
    _require(isinstance(recorded, dict), "Invalid file inventory")
    expected = {"selfcheck.py", "launch_qgis.py",
                *("docs/" + name for name in GUIDES),
                *("runtime/project/" + name for name in RUNTIME_SOURCES),
                *(f"candidates/{package}/{name}" for package in PACKAGES for name in
                  ("run_manifest.json", "design_summary.json", "proposed_design.gpkg"))}
    for name in recorded:
        _safe_name(name)
    _require(set(recorded) == expected, "Manifest payload whitelist mismatch")
    expected_dirs = {parent.as_posix() for name in expected
                     for parent in PurePosixPath(name).parents if str(parent) != "."}
    _require(files == expected | {MANIFEST}, "Missing or extra bundle files")
    _require(directories == expected_dirs, "Missing or extra bundle directories")
    for name, digest in recorded.items():
        _require(isinstance(digest, dict) and set(digest) == {"size", "sha256"}
                 and type(digest["size"]) is int and digest["size"] >= 0
                 and isinstance(digest["sha256"], str)
                 and re.fullmatch(r"[0-9a-f]{64}", digest["sha256"]) is not None,
                 f"Invalid fingerprint: {name}")
        _require(fingerprint(root / name) == digest, f"Hash/size mismatch: {name}")
    return manifest


@contextmanager
def offline_sockets():
    """Deny Python socket networking in this process; restore on leaving."""
    def denied(*args, **kwargs):
        raise OSError("SYNTHETIC_TEST offline socket connection denied")

    targets = [(socket.socket, name) for name in ("connect", "connect_ex", "sendto")]
    targets += [(socket, "create_connection"), (socket, "getaddrinfo")]
    original = [(owner, name, getattr(owner, name)) for owner, name in targets]
    proj_network = os.environ.get("PROJ_NETWORK")
    try:
        for owner, name in targets:
            setattr(owner, name, denied)
        os.environ["PROJ_NETWORK"] = "OFF"
        yield
    finally:
        for owner, name, value in original:
            setattr(owner, name, value)
        if proj_network is None:
            os.environ.pop("PROJ_NETWORK", None)
        else:
            os.environ["PROJ_NETWORK"] = proj_network


def activate_runtime(root):
    """Reject mixed CAD2GIS imports instead of reloading live QGIS state."""
    runtime = Path(root).resolve() / "runtime/project"
    sys.dont_write_bytecode = True
    if str(runtime) not in sys.path:
        sys.path.insert(0, str(runtime))
    for name, module in tuple(sys.modules.items()):
        if name.split(".")[0] not in {"cad2gis", "scripts", "qgis_plugin"}:
            continue
        source = getattr(module, "__file__", None)
        # Namespace packages can legitimately include unrelated site-packages
        # directories. Concrete modules must still come from this bundle.
        paths = list(getattr(module, "__path__", []))
        owned = (Path(source).resolve().is_relative_to(runtime) if source else
                 any(Path(path).resolve().is_relative_to(runtime) for path in paths))
        _require(owned,
                 f"Mixed runtime module {name}; restart a clean QGIS/Python session")
    return runtime


def _exercise(package):
    from cad2gis.design.qgis_adapter import QgisReviewRequest
    from cad2gis.design.review import ReviewError, ReviewService

    scenario = package.scenarios[0]
    sid = scenario.scenario_id
    service = ReviewService(package.scenarios, alternatives=package.alternatives)
    baseline = service.scenario(sid).to_record()

    def request(action, cid="box", **kwargs):
        return QgisReviewRequest(
            scenario_id=sid, candidate_id=cid, action=action,
            actor="SYNTHETIC_TEST_AUTOMATION", reason="Automated rehearsal; not human approval",
            expected_input_version=scenario.input_version,
            expected_rule_version=scenario.rule_version, **kwargs)

    def rejected(intent, expected):
        before, revision = service.scenario(sid).to_record(), service.revision(sid)
        try:
            service.apply(intent, expected_revision=revision)
        except ReviewError as exc:
            _require(expected in str(exc), f"Unexpected rejection: {exc}")
        else:
            raise ValueError(f"Expected rejection for {intent.candidate_id}")
        _require(service.scenario(sid).to_record() == before and
                 service.revision(sid) == revision, "Rejected action changed session")

    rejected(request("ACCEPT", "choices"), "AMBIGUOUS")
    rejected(request("ACCEPT", "null-parameters"), "Blocking hard constraint")
    _require(all(c.code is None and c.attributes["CAPACITE"] is None and
                 c.attributes["construction_parameters"] is None
                 for c in scenario.candidate_objects), "Synthetic unknowns must remain NULL")
    for action, status, kwargs in (
        ("ACCEPT", "APPROVED", {}),
        ("MODIFY", "REVIEWED", {"proposed_changes": {
            "attributes": {"demo_note": "SYNTHETIC_TEST manual rehearsal"},
            "proposed_geometry_wkb": scenario.candidate_objects[1].proposed_geometry.wkb_hex}}),
        ("REJECT", "REJECTED", {}),
        ("NEEDS_INFORMATION", "NEEDS_INFORMATION", {
            "missing_information": ["Unsigned construction parameters"],
            "responsible_role": "SYNTHETIC_TEST_ROLE"}),
    ):
        intent = request(action, **kwargs)
        preview = service.preview(intent)
        _require(service.scenario(sid).to_record() == baseline, "Preview changed scenario")
        event = service.apply(intent, expected_revision=service.revision(sid))
        changed = service.scenario(sid).candidate_objects[0]
        _require(changed.design_status.value == status, f"Wrong state after {action}")
        _require(event["after"] == preview["after"], "Preview/apply mismatch")
        if action in {"MODIFY", "REJECT"}:
            _require("link" in event["invalidated_candidate_ids"], "Topology impact lost")
        if action == "MODIFY":
            rejected(request("ACCEPT"), "revalidation")
        service.apply(request("UNDO", decision_id=event["decision_id"]),
                      expected_revision=service.revision(sid))
        _require(service.scenario(sid).to_record() == baseline,
                 "UNDO did not restore full scenario/geometry/constraints")
    return {"scenario_id": sid, "spatial_status": scenario.spatial_status.value,
            "full_undo": True, "ambiguity_rejected": True, "null_rejected": True,
            "history": service.history(sid)}


def selfcheck(root):
    manifest = verify_bundle(root)
    root = Path(root).resolve()
    manifest_before = fingerprint(root / MANIFEST)
    runtime = activate_runtime(root)
    with offline_sockets():
        # A real attempted socket connection is rejected before any network I/O.
        try:
            with socket.socket() as probe:
                probe.connect(("127.0.0.1", 9))
        except OSError as exc:
            _require("offline socket" in str(exc), "Socket guard probe failed")
        else:
            raise ValueError("Socket guard did not deny connection")
        from cad2gis.design.writers import load_candidate_package
        from qgis_plugin.cad2gis_design.plugin import ReviewSession
        packages = [load_candidate_package(root / "candidates" / name) for name in PACKAGES]
        _require(all(p.sample_kind == "SYNTHETIC_TEST" and len(p.scenarios) == 1
                     for p in packages), "Unexpected sample packages")
        relative = ReviewSession()
        relative.load(root / "candidates/relative")
        _require(relative.payload()["map_allowed"] is False and packages[2].output_crs is None,
                 "RELATIVE_SPACE must not be georeferenced")
        cases = [_exercise(p) for p in packages]
        activate_runtime(root)  # Check concrete dependency origins after import too.
    _require(verify_bundle(root) == manifest and fingerprint(root / MANIFEST) == manifest_before,
             "Selfcheck modified bundle input")
    return {"ok": True, "sample_kind": "SYNTHETIC_TEST", "publication_status": "NOT_PUBLISHED",
            "offline_socket_guard": True, "runtime_root": str(runtime),
            "source_revision": manifest["source_revision"],
            "counts": {"packages": 3, "scenarios": 3,
                       "objects": sum(len(p.scenarios[0].candidate_objects) for p in packages),
                       "relations": sum(len(p.scenarios[0].candidate_relations) for p in packages),
                       "actions": sum(len(c["history"]) // 2 for c in cases),
                       "undos": sum(len(c["history"]) // 2 for c in cases)},
            "cases": cases, "errors": [],
            "not_checked": ["SOURCE_FACT_TRUTH", "GIS_SIGNOFF", "REAL_ALGORITHM",
                            "QGIS_GUI", "PUBLICATION", "EXTERNAL_REFERENCES"]}


def main():
    try:
        result = selfcheck(Path(__file__).absolute().parent)
    except Exception as exc:
        result = {"ok": False, "sample_kind": "SYNTHETIC_TEST",
                  "publication_status": "NOT_PUBLISHED", "errors": [str(exc)]}
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
