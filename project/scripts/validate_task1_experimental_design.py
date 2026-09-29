"""Read-only comparison of archive-pinned Task 1 survey and complete SHP samples.

The complete drawing is a separate reference. It is never merged into the
survey input or represented as an official CAD-to-GIS conversion job.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from types import MappingProxyType
import sys

import geopandas as gpd
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cad2gis.design.experimental import build_experimental_completion_scenario
from cad2gis.design.gap_analysis import analyze_engineering_gaps, load_design_profile
from cad2gis.design.input_package import (
    DesignInputManifest, DesignInputPackage, EvidenceIndex, FrozenInputFile,
)


ARCHIVE_SHA256 = {
    "survey": "D8940045F528F5AB79A95FFEAC7C0E610E3EF87B3266C607F60F26D8F732B860",
    "complete": "50F9C17CB3A8DF3A2A52ED82163693B8AAB73D9C2A329329CD33AFAA6AE26788",
}
LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _empty_layer(crs: str | None) -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        pd.DataFrame({"CODE": pd.Series(dtype="object")}),
        geometry=gpd.GeoSeries([], crs=crs), crs=crs,
    )


def _load_stage(directory: Path, archive: Path, stage: str) -> DesignInputPackage:
    directory = Path(directory).resolve(strict=True)
    archive = Path(archive).resolve(strict=True)
    if not directory.is_dir() or not archive.is_file():
        raise ValueError("STAGE_INPUT_INVALID")
    actual = _sha256(archive)
    if actual != ARCHIVE_SHA256[stage]:
        raise ValueError(f"ARCHIVE_SHA256_MISMATCH: {stage}")
    matches: dict[str, Path] = {}
    for path in directory.rglob("*.shp"):
        layer = path.stem.upper()
        if layer in LAYERS:
            if layer in matches:
                raise ValueError(f"DUPLICATE_LAYER: {layer}")
            matches[layer] = path
    if not all(name in matches for name in ("IMB", "SITE")):
        raise ValueError("STAGE_INPUT_INVALID: IMB and SITE are required")
    loaded = {name: gpd.read_file(path) for name, path in matches.items()}
    recorded_crs = {str(frame.crs) for frame in loaded.values() if frame.crs is not None}
    complete_crs = len(recorded_crs) == 1 and all(frame.crs is not None for frame in loaded.values())
    output_crs = next(iter(recorded_crs)) if complete_crs else None
    layers = {name: loaded.get(name, _empty_layer(output_crs)) for name in LAYERS}
    counts = {name: len(frame) for name, frame in layers.items()}
    manifest = DesignInputManifest(
        path=directory / "external-probe-only.json",
        manifest_schema_version="1.0", freeze_status="PROBE_ONLY",
        conversion_run_id=f"PROBE-{stage.upper()}-{actual[:16]}",
        rule_version="EXTERNAL_SHP_PROBE_ONLY",
        project_profile="external-task1-probe", output_crs=output_crs,
        crs_status="OUTPUT_CRS_RECORDED" if complete_crs else "UNVERIFIED",
        layer_counts=MappingProxyType(counts),
        absence_reasons=MappingProxyType({
            name: "NOT_PRESENT_IN_STAGE_SAMPLE" for name, count in counts.items() if count == 0
        }),
        evidence_package_ref=(), unresolved_items=(),
        files=(FrozenInputFile(
            role="SOURCE_ARCHIVE", reference=archive.name, path=archive,
            sha256=actual, size_bytes=archive.stat().st_size,
        ),),
        raw=MappingProxyType({}), extensions=MappingProxyType({"source_scope": stage}),
    )
    return DesignInputPackage(
        manifest=manifest, layers=MappingProxyType(layers), relations=(),
        evidence_index=EvidenceIndex(
            by_role=MappingProxyType({}), by_reference=MappingProxyType({}),
        ),
        issues=(),
    )


def _summarize(package: DesignInputPackage, stage: str) -> dict:
    profile = load_design_profile()
    inventory = analyze_engineering_gaps(package, profile)
    scenario = build_experimental_completion_scenario(package, inventory, profile)
    endpoints = Counter(item.attributes["proposed_endpoint"].split(":", 1)[0]
                        for item in scenario.candidate_objects)
    routes = Counter(item.extensions["route_basis"] for item in scenario.candidate_objects)
    risks = Counter(flag for item in scenario.candidate_objects
                    for flag in item.extensions["risk_flags"])
    bpe_values = [str(value).strip() for value in package.layers["IMB"].get("BPE_CODE", [])
                  if pd.notna(value) and str(value).strip()]
    return {
        "source_scope": "SURVEY_ONLY" if stage == "survey" else "COMPLETE_REFERENCE_ONLY",
        "archive_sha256": package.manifest.files[0].sha256,
        "archive_role": "SOURCE_ARCHIVE",
        "layer_counts": dict(package.manifest.layer_counts),
        "recorded_output_crs": package.manifest.output_crs,
        "crs_status": package.manifest.crs_status,
        "spatial_status": scenario.spatial_status.value,
        "unique_bpe_references": len(set(bpe_values)),
        "proposed_lines": len(scenario.candidate_objects),
        "endpoint_classes": dict(endpoints),
        "route_basis": dict(routes),
        "risk_classes": dict(risks),
        "blocked_premises": scenario.metadata["blocked_premises"],
        "qualification": "PROBE_ONLY / NOT_ENGINEERING_APPROVED",
    }


def validate_task1(
    survey_dir: Path, complete_dir: Path, survey_archive: Path, complete_archive: Path,
) -> dict:
    survey = _load_stage(survey_dir, survey_archive, "survey")
    complete = _load_stage(complete_dir, complete_archive, "complete")
    return {"survey": _summarize(survey, "survey"), "complete": _summarize(complete, "complete")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--survey-dir", required=True, type=Path)
    parser.add_argument("--complete-dir", required=True, type=Path)
    parser.add_argument("--survey-archive", required=True, type=Path)
    parser.add_argument("--complete-archive", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(validate_task1(
        args.survey_dir, args.complete_dir, args.survey_archive, args.complete_archive,
    ), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
