"""Isolated persistence and map serialization for experimental design."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
from shapely.geometry import mapping

from .gaps import GapInventory
from .input_package import DesignInputPackage
from .models import Scenario
from .writers import load_candidate_package, write_candidate_package


CONTEXT_LAYERS = ("SITE", "BOITE", "IMB", "CABLE", "INFRASTRUCTURE")


def _label(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        return ""
    return str(value).strip()


def _scenario_path(root: Path, scenario_id: str) -> Path:
    if (
        not isinstance(scenario_id, str)
        or not scenario_id.startswith("SCN-EXP-")
        or Path(scenario_id).name != scenario_id
        or any(char in scenario_id for char in ("/", "\\", ":"))
    ):
        raise ValueError("SCENARIO_ID_INVALID")
    return Path(root) / "design" / "experimental" / "scenarios" / scenario_id


def persist_experimental_scenario(root: Path, scenario: Scenario, output_crs: str | None) -> Path:
    """Create once or verify exact replay, never overwrite another scenario."""

    path = _scenario_path(root, scenario.scenario_id)
    if path.exists() or path.is_symlink():
        existing = load_candidate_package(path)
        if len(existing.scenarios) != 1 or existing.scenarios[0].to_record() != scenario.to_record():
            raise ValueError("SCENARIO_ID_CONFLICT")
    else:
        write_candidate_package(
            [scenario], path, sample_kind="REAL_CASE", output_crs=output_crs,
            evidence={}, scores={}, alternatives={},
        )
    return path


def load_experimental_scenario(root: Path, scenario_id: str, inventory: GapInventory) -> Scenario:
    path = _scenario_path(root, scenario_id)
    if not path.is_dir() or path.is_symlink():
        raise ValueError("SCENARIO_NOT_FOUND")
    loaded = load_candidate_package(path)
    if len(loaded.scenarios) != 1:
        raise ValueError("SCENARIO_PACKAGE_INVALID")
    scenario = loaded.scenarios[0]
    if scenario.scenario_id != scenario_id or scenario.metadata.get("experimental") is not True:
        raise ValueError("SCENARIO_PACKAGE_INVALID")
    if (
        scenario.input_version != inventory.input_version
        or scenario.rule_version != inventory.rule_version
        or scenario.metadata.get("source_gpkg_sha256") != inventory.source_gpkg_sha256
        or scenario.metadata.get("inventory_business_digest") != inventory.business_digest
        or scenario.metadata.get("profile_digest") != inventory.profile_digest
    ):
        raise ValueError("STALE_SCENARIO")
    return scenario


def _feature_collection(features: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": features}


def experimental_map_payload(package: DesignInputPackage, scenario: Scenario) -> dict[str, Any]:
    """Expose only geometries and labels needed for a review canvas."""

    context: list[dict[str, Any]] = []
    for layer in CONTEXT_LAYERS:
        for _, feature in package.layers[layer].iterrows():
            geom = feature.geometry
            if geom is None or geom.is_empty or not geom.is_valid:
                continue
            code = feature.get("CODE")
            handle = feature.get("HANDLE")
            label = _label(code) or _label(handle)
            context.append({
                "type": "Feature",
                "geometry": mapping(geom),
                "properties": {"layer": layer, "object_id": f"{layer}:{label}" if label else None},
            })
    proposals = [
        {
            "type": "Feature",
            "geometry": mapping(candidate.proposed_geometry),
            "properties": {
                "candidate_id": candidate.candidate_id,
                "premise": candidate.attributes["premise"],
                "proposed_endpoint": candidate.attributes["proposed_endpoint"],
                "route_basis": candidate.extensions["route_basis"],
                "risk_flags": list(candidate.extensions["risk_flags"]),
            },
        }
        for candidate in scenario.candidate_objects
        if candidate.proposed_geometry is not None
        and not candidate.proposed_geometry.is_empty
        and candidate.proposed_geometry.is_valid
    ]
    return {
        "scenario_id": scenario.scenario_id,
        "source_gpkg_sha256": scenario.metadata["source_gpkg_sha256"],
        "spatial_status": scenario.spatial_status.value,
        "output_crs": package.manifest.output_crs if scenario.spatial_status.value != "RELATIVE_SPACE" else None,
        "context": _feature_collection(context),
        "proposals": _feature_collection(proposals),
    }


__all__ = [
    "CONTEXT_LAYERS", "experimental_map_payload", "load_experimental_scenario",
    "persist_experimental_scenario",
]
