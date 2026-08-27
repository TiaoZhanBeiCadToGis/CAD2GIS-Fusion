# -*- coding: utf-8 -*-
"""Run fast or full Morocco/Indonesia locked-sample regression."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import pyogrio

from cad2gis.regression_validator import STATUSES, validate_locked_records


def write_report_bundle(
    results: dict,
    output_dir: Path,
    blocking_countries: set[str] | None = None,
) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    totals = {status: 0 for status in STATUSES}
    for country, result in sorted(results.items()):
        (output_dir / f"{country}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        for status in STATUSES:
            totals[status] += int(result.get("summary", {}).get(status, 0))
    blocking_countries = set(results) if blocking_countries is None else set(blocking_countries)
    blocking_ready = all(
        result["summary"]["REGRESSION"] == 0
        and result["summary"]["DATA_ERROR"] == 0
        for country, result in results.items()
        if country in blocking_countries
    )
    summary = {
        "ready": blocking_ready,
        "blocking_countries": sorted(blocking_countries),
        "totals": totals,
        "countries": {
            country: {
                "ready": result["ready"],
                "blocking": country in blocking_countries,
                "summary": result["summary"],
            }
            for country, result in sorted(results.items())
        },
    }
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    lines = ["# Locked-sample regression", "", f"Overall ready: **{summary['ready']}**", ""]
    lines.extend(["| Country | Gate | PASS | REGRESSION | UNREVIEWED | DATA_ERROR |", "|---|---|---:|---:|---:|---:|"])
    for country, result in sorted(results.items()):
        counts = result["summary"]
        lines.append(
            f"| {country} | {'blocking' if country in blocking_countries else 'diagnostic only'} | "
            f"{counts['PASS']} | {counts['REGRESSION']} | "
            f"{counts['UNREVIEWED']} | {counts['DATA_ERROR']} |"
        )
    failures = [
        (country, detail)
        for country, result in sorted(results.items())
        for detail in result["details"]
        if detail["status"] in {"REGRESSION", "DATA_ERROR"}
    ]
    if failures:
        lines.extend(["", "## Failures", ""])
        lines.extend(
            f"- `{country}` `{detail['stable_key']}`: {detail['message']}"
            for country, detail in failures
        )
    (output_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def load_truth(path: Path) -> list[dict]:
    return [
        json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def load_gpkg_features(path: Path) -> dict[str, list[dict]]:
    layers = [str(row[0]) for row in pyogrio.list_layers(path)]
    result = {}
    for layer in layers:
        frame = gpd.read_file(path, layer=layer)
        result[layer.upper()] = [row.to_dict() for _, row in frame.iterrows()]
    return result


def discover_gpkg(directory: Path) -> Path:
    matches = sorted(Path(directory).glob("*.gpkg"))
    if len(matches) != 1:
        raise FileNotFoundError(f"Expected one GeoPackage in {directory}, found {len(matches)}")
    return matches[0]


def select_regression_evidence_gpkg(delivery_gpkg: Path) -> Path:
    """Return the audit sidecar used for evidence matching when it exists.

    Formal delivery GeoPackages deliberately exclude HANDLE and other internal
    provenance fields.  Locked-sample matching still needs those fields, so a
    sibling ``audit/*-audit.gpkg`` is preferred.  Falling back to the delivery
    file preserves compatibility with legacy outputs that predate sidecars.
    """
    delivery_gpkg = Path(delivery_gpkg)
    audit_dir = delivery_gpkg.parent.parent / "audit"
    expected = audit_dir / f"{delivery_gpkg.stem}-audit.gpkg"
    if expected.is_file():
        return expected
    matches = sorted(audit_dir.glob("*.gpkg")) if audit_dir.is_dir() else []
    if len(matches) == 1:
        return matches[0]
    return delivery_gpkg


def build_rebuild_command(
    project: Path,
    python_executable: str,
    country: str,
    profile: dict,
    rebuild_dir: Path,
) -> list[str]:
    """Build the auditable full-regression command from versioned profile data."""
    command = [
        str(python_executable), "-m", "cad2gis",
        "-i", str(project / profile["fixed_cad"]),
        "-o", str(rebuild_dir),
        "-f", "gpkg",
        "--config-dir", str(project / "config"),
    ]
    if profile.get("source_epsg") is not None:
        command.extend(["--source-epsg", str(profile["source_epsg"])])
    if profile.get("target_epsg") is not None:
        command.extend(["--target-epsg", str(profile["target_epsg"])])
    if profile.get("project_profile"):
        command.extend(["--project-profile", str(project / profile["project_profile"])])
    return command


def main() -> int:
    project = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("fast", "full"), default="fast")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--morocco-gpkg", type=Path)
    parser.add_argument("--indonesia-gpkg", type=Path)
    parser.add_argument(
        "--include-indonesia-diagnostic", action="store_true",
        help="report the deferred Indonesia sample without making it a release gate",
    )
    args = parser.parse_args()
    args.output = args.output.resolve()
    profiles = json.loads((project / "config/regression_profiles.json").read_text(encoding="utf-8"))
    if args.mode == "full":
        rebuild_dir = args.output / "rebuild" / "morocco"
        command = build_rebuild_command(project, sys.executable, "morocco", profiles["morocco"], rebuild_dir)
        started = datetime.now(timezone.utc).isoformat()
        subprocess.run(command, cwd=project, check=True)
        args.morocco_gpkg = discover_gpkg(rebuild_dir / "gpkg")
        (args.output / "rebuild_command.json").write_text(
            json.dumps({"started_utc": started, "command": command}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    gpkg_paths = {
        "morocco": args.morocco_gpkg or discover_gpkg(project / profiles["morocco"]["current_output"]),
    }
    if args.include_indonesia_diagnostic:
        gpkg_paths["indonesia"] = (
            args.indonesia_gpkg
            or discover_gpkg(project / profiles["indonesia"]["current_output"])
        )
    results = {}
    for country, gpkg in gpkg_paths.items():
        evidence_gpkg = select_regression_evidence_gpkg(gpkg)
        truth = load_truth(project / f"data/ground_truth/{country}/v1/objects.jsonl")
        results[country] = validate_locked_records(truth, load_gpkg_features(evidence_gpkg))
        results[country]["delivery_gpkg"] = str(Path(gpkg).resolve())
        results[country]["evidence_gpkg"] = str(Path(evidence_gpkg).resolve())
    summary = write_report_bundle(results, args.output, blocking_countries={"morocco"})
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
