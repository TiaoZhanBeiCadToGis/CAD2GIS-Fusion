"""Isolated persistence and map serialization for experimental design."""

from __future__ import annotations

from pathlib import Path
from collections.abc import Sequence
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, mapping

from .gaps import GapInventory
from .experimental import EXPERIMENTAL_COMPLETION_RULE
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
    if scenario.metadata.get("generation_rule") != EXPERIMENTAL_COMPLETION_RULE:
        raise ValueError("STALE_SCENARIO")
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
        "output_crs": package.manifest.output_crs if scenario.spatial_status.value == "GEOREFERENCED" else None,
        "recorded_output_crs": package.manifest.output_crs,
        "context": _feature_collection(context),
        "proposals": _feature_collection(proposals),
    }


def validate_experimental_selection(
    scenario: Scenario, selected_candidate_ids: Sequence[str],
) -> list[Any]:
    """Reject a whole batch if any line is untrusted or outside this scenario."""

    ids = selected_candidate_ids
    if (
        isinstance(ids, (str, bytes)) or not isinstance(ids, Sequence)
        or not ids or any(not isinstance(item, str) or not item.strip() for item in ids)
        or len(ids) != len(set(ids))
    ):
        raise ValueError("EXPERIMENTAL_SELECTION_INVALID")
    available = {candidate.candidate_id: candidate for candidate in scenario.candidate_objects}
    if any(item not in available for item in ids):
        raise ValueError("EXPERIMENTAL_SELECTION_INVALID")
    chosen = [available[item] for item in ids]
    for candidate in chosen:
        geom = candidate.proposed_geometry
        if (
            candidate.scenario_id != scenario.scenario_id
            or candidate.extensions.get("experimental") is not True
            or candidate.code is not None
            or not isinstance(geom, LineString)
            or geom.is_empty or not geom.is_valid or geom.length <= 0
            or not all(math.isfinite(value) for point in geom.coords for value in point)
        ):
            raise ValueError("EXPERIMENTAL_SELECTION_INVALID")
    return chosen


def experimental_draft_root(root: Path) -> Path:
    return Path(root) / "design" / "experimental" / "drafts"


def experimental_revision(root: Path) -> int:
    drafts = experimental_draft_root(root)
    if drafts.is_symlink():
        raise ValueError("EXPERIMENTAL_DRAFT_ROOT_INVALID")
    if not drafts.exists():
        return 0
    if not drafts.is_dir():
        raise ValueError("EXPERIMENTAL_DRAFT_ROOT_INVALID")
    return len([item for item in drafts.iterdir() if item.name.startswith("DRAFT-") and item.is_dir()])


def experimental_draft_preview(root: Path, scenario: Scenario, ids: Sequence[str]) -> dict[str, Any]:
    chosen = validate_experimental_selection(scenario, ids)
    risk_counts: dict[str, int] = {}
    endpoint_basis_counts: dict[str, int] = {}
    for candidate in chosen:
        basis = candidate.extensions.get("endpoint_basis", "UNVERIFIED")
        endpoint_basis_counts[basis] = endpoint_basis_counts.get(basis, 0) + 1
        for flag in candidate.extensions.get("risk_flags", []):
            risk_counts[flag] = risk_counts.get(flag, 0) + 1
    return {
        "scenario_id": scenario.scenario_id,
        "selected_candidate_ids": list(ids),
        "selected_count": len(chosen),
        "source_gpkg_sha256": scenario.metadata["source_gpkg_sha256"],
        "revision": experimental_revision(root),
        "risk_counts": risk_counts,
        "endpoint_basis_counts": endpoint_basis_counts,
        "blocked_premises": list(scenario.metadata.get("blocked_premises") or []),
        "status": "EXPERIMENTAL",
        "engineering_approval": "NOT_ENGINEERING_APPROVED",
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def build_experimental_qgz(directory: Path, source_gpkg: Path) -> tuple[bool, str]:
    """Build with a separately configured PyQGIS interpreter when available."""

    qgis_python = _qgis_python()
    if qgis_python is None:
        return False, "PyQGIS interpreter is not configured"
    script = Path(__file__).resolve().parents[2] / "scripts" / "build_experimental_qgis.py"
    try:
        completed = subprocess.run(
            [str(qgis_python), str(script), str(directory), str(source_gpkg)],
            capture_output=True, text=True, timeout=90, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    output = directory / "proposal.qgz"
    if completed.returncode != 0 or not output.is_file():
        detail = (completed.stderr or completed.stdout or "no output").strip()[:450]
        return False, f"QGIS exit {completed.returncode}: {detail}"
    return True, "QGZ created and reopened"


def _qgis_python() -> Path | None:
    configured = os.environ.get("CAD2GIS_QGIS_PYTHON", "").strip()
    if configured:
        selected = Path(configured)
        return selected if selected.is_file() else None
    roots = [Path(os.environ.get("OSGEO4W_ROOT", ""))] if os.environ.get("OSGEO4W_ROOT") else []
    if os.name == "nt":
        roots.extend(Path(drive) for drive in ("C:/", "D:/") if Path(drive).is_dir())
    for root in roots:
        candidates = [root / "bin" / "python-qgis-ltr.bat"]
        candidates.extend(sorted(root.glob("QGIS */bin/python-qgis-ltr.bat"), reverse=True))
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    return None


def write_experimental_draft(
    root: Path, source_gpkg: Path, package: DesignInputPackage, scenario: Scenario,
    ids: Sequence[str], *, actor: str, reason: str,
) -> dict[str, Any]:
    """Stage selected geometry and publish one immutable experimental directory."""

    preview = experimental_draft_preview(root, scenario, ids)
    selected = validate_experimental_selection(scenario, ids)
    if not isinstance(actor, str) or not actor.strip() or not isinstance(reason, str) or not reason.strip():
        raise ValueError("EXPERIMENTAL_AUDIT_INVALID")
    drafts = experimental_draft_root(root)
    drafts.mkdir(parents=True, exist_ok=True)
    revision = preview["revision"]
    batch_id = f"DRAFT-{revision + 1:06d}-{hashlib.sha256((scenario.scenario_id + '|'.join(ids)).encode()).hexdigest()[:12].upper()}"
    target = drafts / batch_id
    if target.exists():
        raise ValueError("EXPERIMENTAL_REVISION_CONFLICT")
    stage = Path(tempfile.mkdtemp(prefix=".staging-", dir=drafts))
    try:
        features = [
            {"type": "Feature", "geometry": mapping(candidate.proposed_geometry), "properties": {
                "candidate_id": candidate.candidate_id,
                "premise": candidate.attributes["premise"],
                "proposed_endpoint": candidate.attributes["proposed_endpoint"],
                "route_basis": candidate.extensions["route_basis"],
                "risk_flags": candidate.extensions["risk_flags"],
            }} for candidate in selected
        ]
        (stage / "proposals.geojson").write_text(
            json.dumps(_feature_collection(features), ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        frame = gpd.GeoDataFrame([{
            "candidate_id": item.candidate_id,
            "premise": item.attributes["premise"],
            "proposed_endpoint": item.attributes["proposed_endpoint"],
            "route_basis": item.extensions["route_basis"],
            "risk_flags": ",".join(item.extensions["risk_flags"]),
            "geometry": item.proposed_geometry,
        } for item in selected], geometry="geometry", crs=(
            package.manifest.output_crs if scenario.spatial_status.value == "GEOREFERENCED" else None
        ))
        frame.to_file(stage / "proposals.gpkg", layer="DESIGN_PROPOSAL", driver="GPKG")
        qgz_status = "UNAVAILABLE"
        qgz_message = "PyQGIS not configured"
        copied_source = stage / "source_facts.gpkg"
        shutil.copyfile(source_gpkg, copied_source)
        if _sha256(copied_source) != preview["source_gpkg_sha256"]:
            raise ValueError("SOURCE_FACTS_CHANGED")
        if _qgis_python() is not None:
            success, qgz_message = build_experimental_qgz(stage, copied_source)
            if success and (stage / "proposal.qgz").is_file():
                qgz_status = "CREATED"
            else:
                (stage / "proposal.qgz").unlink(missing_ok=True)
        files = {
            item.name: {"path": item.name, "sha256": _sha256(item)}
            for item in sorted(stage.iterdir()) if item.is_file()
        }
        manifest = {
            "schema_version": "1.0", "draft_id": batch_id,
            "status": "EXPERIMENTAL", "engineering_approval": "NOT_ENGINEERING_APPROVED",
            "scenario_id": scenario.scenario_id,
            "selected_candidate_ids": list(ids), "selected_count": len(selected),
            "actor": actor.strip(), "reason": reason.strip(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source_gpkg_sha256": preview["source_gpkg_sha256"],
            "spatial_status": scenario.spatial_status.value,
            "recorded_output_crs": package.manifest.output_crs,
            "source_gpkg_reference": str(source_gpkg.relative_to(root).as_posix()),
            "input_version": scenario.input_version, "rule_version": scenario.rule_version,
            "revision": revision + 1, "risk_counts": preview["risk_counts"],
            "qgz_status": qgz_status, "qgz_message": qgz_message,
            "files": files,
        }
        (stage / "audit.json").write_text(
            json.dumps({
                "draft_id": batch_id, "scenario_id": scenario.scenario_id,
                "selected_candidate_ids": list(ids), "actor": actor.strip(),
                "reason": reason.strip(), "created_at": manifest["created_at"],
                "source_gpkg_sha256": preview["source_gpkg_sha256"],
                "risk_counts": preview["risk_counts"],
                "status": "EXPERIMENTAL", "engineering_approval": "NOT_ENGINEERING_APPROVED",
            }, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
        )
        files["audit.json"] = {"path": "audit.json", "sha256": _sha256(stage / "audit.json")}
        (stage / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
        )
        if _sha256(source_gpkg) != preview["source_gpkg_sha256"]:
            raise ValueError("SOURCE_FACTS_CHANGED")
        os.rename(stage, target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return {**manifest, "path": target.relative_to(root).as_posix()}


def _load_draft_manifest(root: Path, draft_id: str) -> tuple[Path, dict[str, Any]]:
    if not isinstance(draft_id, str) or not re.fullmatch(r"DRAFT-[0-9]{6}-[0-9A-F]{12}", draft_id):
        raise ValueError("DRAFT_ID_INVALID")
    directory = experimental_draft_root(root) / draft_id
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("DRAFT_NOT_FOUND")
    try:
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("EXPERIMENTAL_DRAFT_INVALID") from exc
    if manifest.get("draft_id") != draft_id or manifest.get("status") != "EXPERIMENTAL":
        raise ValueError("EXPERIMENTAL_DRAFT_INVALID")
    return directory, manifest


def list_experimental_drafts(root: Path) -> list[dict[str, Any]]:
    drafts = experimental_draft_root(root)
    if drafts.is_symlink():
        raise ValueError("EXPERIMENTAL_DRAFT_ROOT_INVALID")
    if not drafts.exists():
        return []
    if not drafts.is_dir():
        raise ValueError("EXPERIMENTAL_DRAFT_ROOT_INVALID")
    summaries = []
    for directory in sorted(drafts.iterdir()):
        if not directory.name.startswith("DRAFT-"):
            continue
        _, manifest = _load_draft_manifest(root, directory.name)
        summaries.append({
            "draft_id": manifest["draft_id"], "path": directory.relative_to(root).as_posix(),
            "scenario_id": manifest["scenario_id"], "selected_count": manifest["selected_count"],
            "created_at": manifest["created_at"], "status": manifest["status"],
            "source_gpkg_sha256": manifest["source_gpkg_sha256"],
            "qgz_status": manifest.get("qgz_status"), "qgz_message": manifest.get("qgz_message"),
            "files": manifest.get("files", {}),
        })
    return summaries


def experimental_draft_map_payload(root: Path, draft_id: str) -> dict[str, Any]:
    """Reopen the exact copied eight-layer facts plus only selected draft lines."""

    directory, manifest = _load_draft_manifest(root, draft_id)
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise ValueError("EXPERIMENTAL_DRAFT_INVALID")
    for name in ("source_facts.gpkg", "proposals.geojson", "proposals.gpkg", "audit.json"):
        path = directory / name
        expected = files.get(name)
        if path.is_symlink() or not path.is_file() or not isinstance(expected, dict) or _sha256(path) != expected.get("sha256"):
            raise ValueError("EXPERIMENTAL_DRAFT_INVALID")
    if _sha256(directory / "source_facts.gpkg") != manifest.get("source_gpkg_sha256"):
        raise ValueError("EXPERIMENTAL_DRAFT_INVALID")
    try:
        proposals = json.loads((directory / "proposals.geojson").read_text(encoding="utf-8"))
        if proposals.get("type") != "FeatureCollection":
            raise ValueError("proposal GeoJSON is not a FeatureCollection")
        ids = [item["properties"]["candidate_id"] for item in proposals["features"]]
        if ids != manifest["selected_candidate_ids"]:
            raise ValueError("proposal selection differs from manifest")
        context = []
        for name in CONTEXT_LAYERS:
            for _, feature in gpd.read_file(directory / "source_facts.gpkg", layer=name).iterrows():
                geometry = feature.geometry
                if geometry is None or geometry.is_empty or not geometry.is_valid:
                    continue
                label = _label(feature.get("CODE")) or _label(feature.get("HANDLE"))
                context.append({
                    "type": "Feature", "geometry": mapping(geometry),
                    "properties": {"layer": name, "object_id": f"{name}:{label}" if label else None},
                })
    except (OSError, TypeError, KeyError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("EXPERIMENTAL_DRAFT_INVALID") from exc
    return {
        "draft_id": draft_id, "status": "EXPERIMENTAL",
        "source_gpkg_sha256": manifest["source_gpkg_sha256"],
        "spatial_status": manifest["spatial_status"],
        "output_crs": manifest["recorded_output_crs"] if manifest["spatial_status"] == "GEOREFERENCED" else None,
        "recorded_output_crs": manifest["recorded_output_crs"],
        "context": _feature_collection(context), "proposals": proposals,
    }


__all__ = [
    "CONTEXT_LAYERS", "experimental_map_payload", "load_experimental_scenario",
    "persist_experimental_scenario", "validate_experimental_selection",
    "experimental_draft_preview", "write_experimental_draft", "build_experimental_qgz",
    "experimental_draft_map_payload", "list_experimental_drafts",
]
