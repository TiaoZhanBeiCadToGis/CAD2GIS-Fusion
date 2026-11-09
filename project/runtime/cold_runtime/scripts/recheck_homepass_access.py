"""Recheck an explicit planning baseline and write a separate review workspace."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.design.gap_analysis import load_design_profile
from cad2gis.design.homepass_access_recheck import recheck_access_baseline
from cad2gis.design.input_package import load_design_input
from scripts.freeze_design_input import BUSINESS_LAYERS, freeze_design_input
from scripts.prepare_homepass_demand import _diagnose, sha256, write_json


def run_recheck(input_manifest, design_profile, output_dir):
    """Verify an immutable input; keep all original facts and all missing proofs."""
    manifest_path = Path(input_manifest).resolve(strict=True)
    policy_path = Path(design_profile).resolve(strict=True)
    output = Path(output_dir).resolve()
    if output.exists():
        raise FileExistsError(output)
    if output.is_relative_to(manifest_path.parent):
        raise ValueError("RECHECK_OUTPUT_MUST_BE_SEPARATE")
    manifest_pin, policy_pin = sha256(manifest_path), sha256(policy_path)
    source = load_design_input(manifest_path)
    pins = {str(item.path): item.sha256.lower() for item in source.manifest.files}
    pins[str(manifest_path)] = manifest_pin
    pins[str(policy_path)] = policy_pin
    if not all(sha256(Path(p)) == digest for p, digest in pins.items()):
        raise RuntimeError("RECHECK_SOURCE_CHANGED")
    revised, effective, report = recheck_access_baseline(source, load_design_profile(policy_path))
    output.mkdir(parents=True)
    gpkg = output / "design_input.gpkg"
    for name in BUSINESS_LAYERS:
        revised.layers[name].to_file(gpkg, layer=name, driver="GPKG")
    report_path = output / "baseline_recheck.json"
    write_json(report_path, report)
    effective_path = output / "effective_design_profile.yaml"
    effective_path.write_text(yaml.safe_dump(effective, allow_unicode=True, sort_keys=True), encoding="utf-8")
    source_evidence = output / "source_binding.json"
    write_json(source_evidence, {"source_files_sha256": pins,
        "input_manifest_sha256": pins[str(manifest_path)], "research_only": True,
        "geometry_modified": False, "original_fields_modified": False,
        "authority": report["authority"], "deployment_or_ports_confirmed": False})
    evidence_paths = [report_path, effective_path, source_evidence]
    for item in source.manifest.files:
        if item.path.name in {"demand_evidence.jsonl", "assumptions.json"}:
            target = output / item.path.name
            shutil.copyfile(item.path, target)
            evidence_paths.append(target)
    new_manifest = output / "design_input_manifest.json"
    manifest = freeze_design_input(gpkg, evidence_paths, None, None, new_manifest,
        conversion_run_id="homepass-recheck-" + report["proof_digest"][:20],
        rule_version=effective["rule_version"], freeze_status="PROVISIONAL",
        absence_reasons={name: source.manifest.absence_reasons.get(name, "NOT_PRESENT_IN_SOURCE") for name in BUSINESS_LAYERS if revised.layers[name].empty},
        profile={"name":"homepass_planned_completion_rechecked", "source_crs":source.manifest.raw.get("source_crs", "UNKNOWN"),
                 "crs_status":source.manifest.crs_status})
    for item in manifest["files"]:
        item["path"] = Path(item["path"]).name
    manifest["evidence_package_ref"] = [p.name for p in evidence_paths]
    manifest["research_scope"] = "PLANNED_COMPLETION_RECHECKED"
    manifest["access_recheck_proof_digest"] = report["proof_digest"]
    write_json(new_manifest, manifest)
    result = _diagnose(new_manifest, effective)
    result["qualified_cable_count"] = len(report["qualified_cables"])
    result["qualified_carrier_count"] = len(report["qualified_carriers"])
    result["unresolved_baseline_checks"] = report["unresolved"]
    result["source_unchanged"] = all(sha256(Path(p)) == digest for p, digest in pins.items())
    if not result["source_unchanged"]:
        raise RuntimeError("RECHECK_SOURCE_CHANGED")
    write_json(output / "design_preflight.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-manifest", required=True, type=Path)
    parser.add_argument("--design-profile", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    result = run_recheck(args.input_manifest, args.design_profile, args.output_dir)
    print(json.dumps({key:value for key,value in result.items() if key not in {"drop_results", "reader_issues"}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
