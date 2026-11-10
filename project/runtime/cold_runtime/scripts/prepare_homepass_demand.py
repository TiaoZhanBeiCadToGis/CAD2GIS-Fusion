"""Prepare explicit synthetic activation inputs; never draw missing drop paths.

Example: python scripts/prepare_homepass_demand.py --source-gpkg source.gpkg
--output-dir NEW_DIRECTORY --design-profile config/design_profiles/gorontalo_dmph.yaml
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import geopandas as gpd
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.design.drop_routing import generate_drop_scenario
from cad2gis.design.gap_analysis import (
    analyze_engineering_gaps,
    load_design_profile,
)
from cad2gis.design.gaps import GapKind
from cad2gis.design.input_package import load_design_input
from cad2gis.survey_scenarios.homepass_activation import (
    RULE,
    activation_demands,
    new_design_layers,
)
from scripts.freeze_design_input import (
    BUSINESS_LAYERS,
    freeze_design_input,
)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _identity(row):
    value = getattr(row, "CODE", None)
    code = "" if value is None or pd.isna(value) else str(value).strip()
    return "IMB:" + (code or str(row.HANDLE).strip())


def _diagnose(manifest, profile):
    package = load_design_input(manifest)
    inventory = analyze_engineering_gaps(package, profile)
    active = package.layers["IMB"].loc[package.layers["IMB"].NB_LOC_TOT.gt(0)]
    ids = {_identity(row) for row in active.itertuples()}
    relevant = [gap for gap in inventory.gaps if ids.intersection(gap.object_ids)]
    selected = [gap.gap_id for gap in relevant if gap.kind is GapKind.UNCONNECTED_PREMISE]
    scenario = generate_drop_scenario(package, inventory, selected, profile)
    blockers = Counter(x for row in scenario.metadata["blocked_gaps"] for x in row["blocking_inputs"])
    write_json(manifest.parent / "gap_inventory.json", inventory.to_record())
    write_json(manifest.parent / "candidate_records.json", scenario.to_record())
    rows = [{
        "CANDIDATE_ID": candidate.candidate_id,
        "PREMISE": candidate.attributes["premise"],
        "SERVICE_BOITE": candidate.attributes["service_boite"],
        "STATUS": "NEEDS_ENGINEERING_REVIEW", "REVIEW_REQUIRED": 1,
        "DEMAND_STATUS": "SYNTHETIC", "CONSTRUCTION_GRADE": 0,
        "LENGTH_M": candidate.extensions["route_length_m"],
        "PENDING": ",".join(sorted({x.rule_id for x in candidate.constraint_results if x.status.value != "PASS"})),
        "geometry": candidate.proposed_geometry,
    } for candidate in scenario.candidate_objects]
    columns = ["CANDIDATE_ID", "PREMISE", "SERVICE_BOITE", "STATUS", "REVIEW_REQUIRED",
               "DEMAND_STATUS", "CONSTRUCTION_GRADE", "LENGTH_M", "PENDING", "geometry"]
    gpd.GeoDataFrame(rows, columns=columns, geometry="geometry", crs=package.layers["IMB"].crs).to_file(
        manifest.parent / "drop_candidates.gpkg", layer="CUSTOMER_DROP_CANDIDATE", driver="GPKG",
    )
    gaps_by_premise = {key: gap for gap in relevant for key in gap.object_ids if key.startswith("IMB:")}
    blocked = {row["gap_id"]: row["blocking_inputs"] for row in scenario.metadata["blocked_gaps"]}
    candidates = {row.attributes["premise"]: row for row in scenario.candidate_objects}
    with (manifest.parent / "connection_register.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["OBJECT_ID", "HANDLE", "REQUESTED_UNITS", "STATUS", "CANDIDATE_ID", "PENDING"])
        writer.writeheader()
        for row in package.layers["IMB"].itertuples():
            key = _identity(row)
            gap, candidate = gaps_by_premise.get(key), candidates.get(key)
            pending = []
            if not row.NB_LOC_TOT:
                status = "NO_CURRENT_ORDER"
            elif candidate is not None:
                status = "CANDIDATE_NEEDS_ENGINEERING_REVIEW"
                pending = sorted({x.rule_id for x in candidate.constraint_results if x.status.value != "PASS"})
                pending.append("ROUTE_PERMISSION_AND_DEPLOYMENT_REVIEW")
            elif gap is not None and gap.kind is GapKind.UNRESOLVED_SERVICE_RELATION:
                status = "NEEDS_SERVICE_ASSIGNMENT"
                pending = list(gap.blocking_inputs)
            else:
                status = "BLOCKED"
                pending = blocked.get(gap.gap_id, list(gap.blocking_inputs)) if gap else ["CONNECTION_EVIDENCE_REQUIRED"]
            writer.writerow({"OBJECT_ID": key, "HANDLE": row.HANDLE, "REQUESTED_UNITS": int(row.NB_LOC_TOT),
                             "STATUS": status, "CANDIDATE_ID": candidate.candidate_id if candidate else "",
                             "PENDING": ",".join(pending)})
    return {
        "reader": "cad2gis.design.input_package.load_design_input",
        "reader_loaded": True,
        "reader_issues": [{"code": x.code, "layer": x.layer} for x in package.issues],
        "spatial_status": inventory.spatial_status.value,
        "all_premise_count": len(package.layers["IMB"]),
        "active_premise_count": len(active),
        "active_gap_counts": dict(Counter(x.kind.value for x in relevant)),
        "all_gap_counts": dict(inventory.counts),
        "selected_drop_gap_count": len(selected),
        "generated_drop_candidate_count": len(scenario.candidate_objects),
        "blocked_drop_count": len(scenario.metadata["blocked_gaps"]),
        "drop_blockers": dict(blockers),
        "drop_results": scenario.metadata["blocked_gaps"],
        "candidate_constraint_statuses": dict(Counter(
            result.status.value for candidate in scenario.candidate_objects
            for result in candidate.constraint_results
        )),
        "construction_grade": False,
        "approved_or_installed": False,
    }


def build_bundle(source_gpkg, output_dir, *, percentages=(30, 60, 100), design_profile=None):
    """Write six independent GPKG inputs and actually read/check each one.

    The source is the user's supplied planning baseline, not a claim of deployed
    plant. The new-design branch is isolated by attribute whitelist and empty
    route/device layers. No hidden truth is copied into that branch.
    """
    source = Path(source_gpkg).resolve(strict=True)
    output = Path(output_dir).resolve()
    if output.exists():
        raise FileExistsError(output)
    if source.is_relative_to(output):
        raise ValueError("OUTPUT_MUST_BE_SEPARATE_FROM_SOURCE")
    before = sha256(source)
    layers = {name: gpd.read_file(source, layer=name) for name in BUSINESS_LAYERS}
    prepared = [(rate, activation_demands(layers["IMB"], rate)) for rate in percentages]
    if not prepared or len({rate for rate, _ in prepared}) != len(prepared):
        raise ValueError("ACTIVATION_RATES_EMPTY_OR_DUPLICATED")
    profile = load_design_profile(design_profile)
    output.mkdir(parents=True)
    summary = {
        "source_gpkg": str(source), "source_sha256": before,
        "rule": RULE, "seed": 20261023, "construction_grade": False,
        "scenarios": [],
    }
    for rate, demand in prepared:
        scenario_root = output / f"activation_{rate:03d}"
        scenario_root.mkdir()
        # Keep the order sheet public: exact identity/coordinates + new demand,
        # not the original service-area or CAD evidence containing old answers.
        public = new_design_layers({**layers, "IMB": demand})
        csv_fields = [name for name in public["IMB"] if name != "geometry"]
        register = public["IMB"][csv_fields].copy()
        register["POINT_X"] = demand.geometry.x
        register["POINT_Y"] = demand.geometry.y
        register.to_csv(scenario_root / "demand_register.csv", index=False, encoding="utf-8-sig")
        assumptions = {
            "scenario_id": scenario_root.name, "premise_model": "HOMEPASS_FAT",
            "demand_status": "SYNTHETIC", "active_percent": int(rate),
            "active_count": int(demand.NB_LOC_TOT.sum()), "potential_count": len(demand),
            "seed": 20261023, "rule": RULE,
            "selection": "SHA256(seed:immutable_HANDLE), global round-half-up; nested activation sets",
            "meaning": "One simulated service order per selected Homepass; no floors/extra households invented",
            "new_design": "SITE and IMB only; old FAT/service areas/cables and nested audit fields withheld",
            "planned_completion": "Original drawing FAT/cable/service relations are explicit fixed planning baseline; NOT greenfield evaluation",
            "source_sha256": before,
            "pending": ["FDT/FAT deployment status", "spare ports and current utilisation", "legal continuous household drop paths", "crossing permission and physical access", "optical budget, fibres, splitters and loss", "actual customer activation and premise survey"],
            "crs": str(demand.crs), "crs_authority": "SOURCE_GPKG_CRS_DECLARATION_ONLY",
            "review_required": True, "construction_grade": False,
        }
        write_json(scenario_root / "assumptions.json", assumptions)
        # Completion deliberately retains ALL baseline network evidence,
        # including any profile-specific warning fields that could block use.
        # Only superseded premise demand ledgers are removed; new per-field
        # SYNTHETIC evidence is written below, bound to the source hash.
        completion = {name: frame.copy(deep=True) for name, frame in layers.items()}
        completion["IMB"] = demand.drop(columns=[
            name for name in ("FIELD_EVIDENCE_JSON", "FIELD_PROVENANCE") if name in demand
        ]).copy()
        modes = []
        for mode, frames in (("new_design", public), ("planned_completion", completion)):
            target = scenario_root / mode
            target.mkdir()
            gpkg = target / "design_input.gpkg"
            for name in BUSINESS_LAYERS:
                frames[name].to_file(gpkg, layer=name, driver="GPKG")
            records = []
            for row in demand.itertuples():
                for name in ("NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"):
                    records.append({
                        "layer": "IMB", "object_handle": row.HANDLE, "field": name,
                        "value": int(getattr(row, name)), "status": "SYNTHETIC",
                        "source_value": int(getattr(row, "SOURCE_" + name)),
                        "source_sha256": before, "rule": RULE,
                        "review_required": True,
                    })
            evidence = target / "demand_evidence.jsonl"
            evidence.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8")
            # Copy local assumptions so frozen manifests remain portable and
            # cannot expose the sibling completion branch to new-design input.
            write_json(target / "assumptions.json", {**assumptions, "input_mode": mode})
            manifest_path = target / "design_input_manifest.json"
            manifest = freeze_design_input(
                gpkg, [evidence, target / "assumptions.json"], None, None, manifest_path,
                conversion_run_id=f"homepass-{mode}-{rate}-{before[:12]}",
                rule_version=profile["rule_version"],
                absence_reasons={name: "NOT_YET_DESIGNED" for name in BUSINESS_LAYERS if frames[name].empty},
                freeze_status="PROVISIONAL",
                profile={"name": "homepass_synthetic_activation", "source_crs": str(demand.crs),
                         "crs_status": "OUTPUT_CRS_RECORDED"},
            )
            for record in manifest["files"]:
                record["path"] = Path(record["path"]).name
            manifest["evidence_package_ref"] = [evidence.name, "assumptions.json"]
            manifest["research_scope"] = mode
            manifest["demand_authority"] = "SYNTHETIC"
            write_json(manifest_path, manifest)
            diagnosis = _diagnose(manifest_path, profile)
            write_json(target / "design_preflight.json", diagnosis)
            modes.append({"mode": mode, "path": target.relative_to(output).as_posix(), **{key: diagnosis[key] for key in ("active_gap_counts", "generated_drop_candidate_count", "blocked_drop_count", "drop_blockers")}})
        summary["scenarios"].append({"percent": int(rate), "active_count": int(demand.NB_LOC_TOT.sum()), "modes": modes})
    summary["source_unchanged"] = before == sha256(source)
    if not summary["source_unchanged"]:
        raise RuntimeError("SOURCE_CHANGED")
    write_json(output / "verification.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-gpkg", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--design-profile", type=Path)
    args = parser.parse_args()
    print(json.dumps(build_bundle(args.source_gpkg, args.output_dir, design_profile=args.design_profile), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
