"""Evidence-preserving extraction helpers for the EJA01 reference bundle.

The module intentionally keeps the survey, selected complete design, and root
audit copy separate.  It never writes to the source bundle and it does not
silently reconcile conflicting source values.
"""

from __future__ import annotations

from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np


LAYER_NAMES = (
    "SITE",
    "BOITE",
    "PTECH",
    "IMB",
    "CABLE",
    "INFRASTRUCTURE",
    "ZPM",
    "ZNRO",
)


def _paths(source_root: Path) -> dict[str, Path]:
    root = Path(source_root).resolve()
    return {
        "source_root": root,
        "survey_shape": root
        / "场勘设计图"
        / "场勘设计图"
        / "Plan_de_récolement"
        / "Shape",
        "design_shape": root / "完整设计图" / "Plan_de_récolement" / "Shape",
        "audit_shape": root / "Plan_de_récolement" / "Shape",
        "optical_root": root
        / "Plan_de_récolement"
        / "EJA01_Livrables-optiques",
    }


def _require_source_tree(paths: dict[str, Path]) -> None:
    missing = [str(path) for path in paths.values() if not path.exists()]
    if missing:
        raise FileNotFoundError("Missing EJA01 source paths: " + "; ".join(missing))


def _digest(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return None if np.isnan(value) else value
    if isinstance(value, np.generic):
        return _json_value(value.item())
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if hasattr(value, "wkt"):
        return value.wkt
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return str(value)


def _read_layer(shape_dir: Path, layer_name: str) -> gpd.GeoDataFrame:
    path = shape_dir / f"{layer_name}.shp"
    if not path.exists():
        raise FileNotFoundError(path)
    return gpd.read_file(path)


def _records(frame: gpd.GeoDataFrame) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    crs = frame.crs.to_string() if frame.crs else None
    for _, row in frame.iterrows():
        record = {column: _json_value(row[column]) for column in frame.columns}
        record["_crs"] = crs
        result.append(record)
    return result


def inventory_sources(source_root: Path) -> dict[str, Any]:
    """Return deterministic paths, workbook list, hashes, and schema variants."""

    paths = _paths(source_root)
    _require_source_tree(paths)

    relevant_suffixes = {".shp", ".shx", ".dbf", ".prj", ".cpg", ".xlsx"}
    files = sorted(
        (
            path
            for path in paths["source_root"].rglob("*")
            if path.is_file() and path.suffix.lower() in relevant_suffixes
        ),
        key=lambda path: str(path.relative_to(paths["source_root"])).casefold(),
    )
    file_entries = [
        {
            "path": str(path.resolve()),
            "relative_path": str(path.relative_to(paths["source_root"])),
            "size_bytes": path.stat().st_size,
            "sha256": _digest(path),
        }
        for path in files
    ]
    workbooks = [entry for entry in file_entries if entry["relative_path"].lower().endswith(".xlsx")]

    variants = []
    for role in ("design_shape", "audit_shape"):
        zpm = _read_layer(paths[role], "ZPM")
        for field_name in ("REF_PM", "REF_SRO"):
            if field_name in zpm.columns:
                variants.append(
                    {
                        "source_role": role,
                        "path": str((paths[role] / "ZPM.shp").resolve()),
                        "field_name": field_name,
                    }
                )

    return {
        "source_root": str(paths["source_root"]),
        "selected_paths": {
            key: str(value)
            for key, value in paths.items()
            if key != "source_root"
        },
        "files": file_entries,
        "optical_workbooks": workbooks,
        "zpm_field_variants": variants,
    }


def _demand(frame: gpd.GeoDataFrame) -> dict[str, int]:
    residential = int(frame["NB_LOC_RES"].fillna(0).sum())
    business = int(frame["NB_LOC_PRO"].fillna(0).sum())
    total = int(frame["NB_LOC_TOT"].fillna(0).sum())
    return {
        "residential": residential,
        "business": business,
        "total": total,
    }


def extract_control_totals(source_root: Path) -> dict[str, Any]:
    """Extract the frozen survey and complete-design control totals."""

    paths = _paths(source_root)
    _require_source_tree(paths)

    survey_imbs = _read_layer(paths["survey_shape"], "IMB")
    design_imbs = _read_layer(paths["design_shape"], "IMB")
    survey_layers = {
        layer: len(_read_layer(paths["survey_shape"], layer))
        for layer in ("SITE", "IMB")
    }
    design_layers = {
        layer: len(_read_layer(paths["design_shape"], layer))
        for layer in LAYER_NAMES
    }
    return {
        "survey": {"layers": survey_layers, "demand": _demand(survey_imbs)},
        "design": {"layers": design_layers, "demand": _demand(design_imbs)},
    }


def build_base_model(source_root: Path) -> dict[str, Any]:
    """Load all GIS records and inventory metadata into a JSON-safe model."""

    paths = _paths(source_root)
    _require_source_tree(paths)
    records: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for role, path_key in (
        ("survey", "survey_shape"),
        ("design", "design_shape"),
        ("audit", "audit_shape"),
    ):
        records[role] = {
            layer: _records(_read_layer(paths[path_key], layer))
            for layer in LAYER_NAMES
        }
    return {
        "inventory": inventory_sources(source_root),
        "controls": extract_control_totals(source_root),
        "records": records,
    }
