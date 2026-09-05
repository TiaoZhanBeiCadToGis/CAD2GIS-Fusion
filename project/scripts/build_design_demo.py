"""Build a new portable SYNTHETIC_TEST review rehearsal, without QGIS/network."""
import argparse
import importlib.metadata
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))
from scripts.design_demo_runtime import (  # noqa: E402
    GUIDES, MANIFEST, PACKAGES, RUNTIME_SOURCES, fingerprint, offline_sockets, _no_link,
)

LAUNCHER = '''"""Run in QGIS console with an explicit __file__; no permanent installation."""
from pathlib import Path
import runpy
import sys

_bundle = Path(__file__).absolute().parent
sys.dont_write_bytecode = True
_runtime_api = runpy.run_path(str(_bundle / "selfcheck.py"))
_runtime_api["verify_bundle"](_bundle)
_runtime_api["activate_runtime"](_bundle)
from qgis_plugin.cad2gis_design.plugin import DesignReviewPlugin
_runtime_api["activate_runtime"](_bundle)

if globals().get("demo_plugin") is not None:
    raise RuntimeError("Unload the existing demo_plugin before launching again")
demo_plugin = DesignReviewPlugin(iface)
try:
    demo_plugin.initGui()
    demo_plugin.run()
    if not demo_plugin.dock.load_package(_bundle / "candidates/option-a"):
        raise RuntimeError("Failed to load synthetic option-a")
except Exception:
    demo_plugin.unload()
    demo_plugin = None
    raise
# Actor/reason remain empty: actual manual reviewer supplies both in the Dock.
'''


def _write_json(path, value):
    with path.open("x", encoding="utf-8") as output:
        json.dump(value, output, ensure_ascii=False, allow_nan=False, indent=2)


def _make_package(directory, name):
    from shapely.geometry import Point
    from cad2gis.design.models import (
        CandidateObject, CandidateRelation, ConstraintResult, Scenario, ScoreBreakdown,
    )
    from cad2gis.design.writers import write_candidate_package

    sid = "synthetic-" + name
    objective = ("Synthetic completion toward box via direct link" if name != "option-b"
                 else "Synthetic completion toward other via alternate branch")

    def common(cid):
        return dict(scenario_id=sid, candidate_id=cid, candidate_kind="DESIGN_CANDIDATE",
                    source_objects=["SYNTHETIC_TEST/source/" + cid],
                    generation_rule="SYNTHETIC_TEST_FIXED_FIXTURE",
                    design_reason=objective + "; hand-authored rehearsal, no engineering recommendation",
                    input_version="synthetic-input-v1", rule_version="synthetic-rule-v1",
                    confidence=0.5, constraint_results=[ConstraintResult(
                        "SYNTHETIC_REVIEW_FLOW", "PASS", True, candidate_ids=[cid],
                        message="Only the synthetic review-flow precondition; no business signoff",
                        details={"sample_kind": "SYNTHETIC_TEST", "source_verified": False})])

    objects = []
    for index, cid in enumerate(("box", "other", "choices", "null-parameters")):
        obj = CandidateObject(
            **common(cid), feature_type="BOITE", original_geometry=Point(index + 1, 2),
            proposed_geometry=Point(index + 1, 3 if name != "option-b" else 5),
            attributes={"CAPACITE": None, "construction_parameters": None},
            extensions={"sample_kind": "SYNTHETIC_TEST", "publication_status": "NOT_PUBLISHED"})
        if cid == "null-parameters":
            obj.constraint_results = [ConstraintResult(
                "SYNTHETIC_CONSTRUCTION_PARAMETERS", "UNVERIFIABLE", True,
                candidate_ids=[cid], message="Construction parameters are NULL; cannot accept")]
        objects.append(obj)
    relation = CandidateRelation(**common("link"), relation_type="SYNTHETIC_LINK",
                                 source_object_id="box",
                                 target_object_id="other" if name == "option-b" else "box")
    # option-a's external source makes its topology a source-to-box completion;
    # option-b is box-to-other. Explicit IDs describe fixtures, not real assets.
    if name != "option-b":
        relation.source_object_id = "SYNTHETIC_TEST/source/root"
    scenario = Scenario(
        scenario_id=sid, mode="COMPLETION",
        spatial_status="RELATIVE_SPACE" if name == "relative" else "GEOREFERENCED",
        input_version="synthetic-input-v1", rule_version="synthetic-rule-v1",
        input_manifest_ref="SYNTHETIC_TEST/declared-fixture-only", profile="SYNTHETIC_TEST",
        candidate_objects=objects, candidate_relations=[relation],
        metadata={"sample_kind": "SYNTHETIC_TEST", "publication_status": "NOT_PUBLISHED",
                  "synthetic_objective": objective, "algorithm_executed": False,
                  "crs_note": "EPSG:4326 assigned only to invented demo coordinates; no real CRS inferred",
                  "source_truth": "NOT_CHECKED", "business_signoff": "NOT_CHECKED"})
    evidence = {sid: {c.candidate_id: [{"sample_kind": "SYNTHETIC_TEST",
                                      "reference": c.source_objects[0],
                                      "note": "Hand-authored fixture; not a real fact/evidence signature"}]
                      for c in [*objects, relation]}}
    write_candidate_package(
        [scenario], directory, sample_kind="SYNTHETIC_TEST",
        output_crs=None if name == "relative" else "EPSG:4326", evidence=evidence,
        scores={sid: ScoreBreakdown(components={"cost": None, "coverage": None}, eligible=False,
                                   ineligible_reasons=["Unsigned parameters; no engineering scoring"])},
        alternatives={sid: {"choices": ["box", "other"]}})


def verify_staged_bundle(staged):
    result = subprocess.run([sys.executable, "-X", "utf8", "-I", "-B", str(staged / "selfcheck.py")],
                            cwd=staged.parent, capture_output=True, text=True, encoding="utf-8")
    try:
        report = json.loads(result.stdout)
    except ValueError as exc:
        raise RuntimeError(f"Selfcheck emitted invalid JSON: {result.stderr}") from exc
    if result.returncode != 0 or not report.get("ok"):
        raise RuntimeError(f"Selfcheck failed: {report.get('errors')}; {result.stderr}")
    return report


def build_demo(output):
    target = Path(output).absolute()
    if "final" in {p.casefold().rstrip(" .") for p in target.parts}:
        raise ValueError("SYNTHETIC_TEST output must never be under final")
    for parent in (target, *target.parents):
        if parent.exists() or parent.is_symlink():
            _no_link(parent)
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Output already exists: {target}")
    target = target.resolve()
    if not target.parent.is_dir():
        raise ValueError("Output parent must already exist")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=PROJECT,
                                       text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=PROJECT).strip())
    # TemporaryDirectory owns exactly this random sibling; never remove target or
    # search/delete pre-existing temporary-looking names on failure.
    with tempfile.TemporaryDirectory(prefix=".design-demo-", dir=target.parent) as temp:
        owned = Path(temp).resolve()
        staged = owned / "bundle"
        staged.mkdir()
        with offline_sockets():
            for name in PACKAGES:
                _make_package(staged / "candidates" / name, name)
            for name in RUNTIME_SOURCES:
                source = PROJECT / name
                _no_link(source)
                destination = staged / "runtime/project" / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
            for name in GUIDES:
                destination = staged / "docs" / name
                destination.parent.mkdir(exist_ok=True)
                shutil.copyfile(PROJECT / "docs/competition" / name, destination)
            shutil.copyfile(Path(__file__).with_name("design_demo_runtime.py"), staged / "selfcheck.py")
            with (staged / "launch_qgis.py").open("x", encoding="utf-8") as stream:
                stream.write(LAUNCHER)
            dependencies = {
                "python": ">=3.10; use dependencies built for the running Python ABI and platform",
                "qgis": ">=3.44 (GUI only); target verification environment 3.44.13",
                "requirements": {"shapely": ">=2.0", "pyproj": ">=3.6", "geopandas": ">=1.0",
                                 "pandas": ">=2.0", "pyogrio": ">=0.7", "PyYAML": ">=6.0",
                                 "numpy": ">=1.26"},
                "build_python": sys.version.split()[0],
                "build_versions": {name: importlib.metadata.version(name) for name in
                                   ("shapely", "pyproj", "geopandas", "pandas", "pyogrio", "PyYAML", "numpy")},
                "note": "Libraries are not bundled/installed. Match QGIS Python ABI; use clean session."}
            _write_json(staged / MANIFEST, {
                "schema_version": "1.0", "sample_kind": "SYNTHETIC_TEST",
                "publication_status": "NOT_PUBLISHED", "demo_version": "synthetic-review-v1",
                "source_revision": revision, "source_dirty": dirty,
                "runtime_source_whitelist": sorted(RUNTIME_SOURCES), "dependencies": dependencies,
                "files": {p.relative_to(staged).as_posix(): fingerprint(p)
                          for p in sorted(staged.rglob("*")) if p.is_file()}})
            report = verify_staged_bundle(staged)
        if target.exists() or target.is_symlink():
            raise FileExistsError(f"Output appeared during build: {target}")
        staged.rename(target)
    return {"ok": True, "output": str(target), "sample_kind": "SYNTHETIC_TEST",
            "publication_status": "NOT_PUBLISHED", "source_revision": revision,
            "counts": report["counts"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        result = build_demo(args.output)
    except Exception as exc:
        result = {"ok": False, "sample_kind": "SYNTHETIC_TEST",
                  "publication_status": "NOT_PUBLISHED", "errors": [str(exc)]}
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
