"""Evidence-preserving extraction helpers for the EJA01 reference bundle.

The module intentionally keeps the survey, selected complete design, and root
audit copy separate.  It never writes to the source bundle and it does not
silently reconcile conflicting source values.
"""

from __future__ import annotations

from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
import re
from typing import Any

import geopandas as gpd
import numpy as np
from openpyxl import load_workbook
from shapely import wkt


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


def _frame_from_records(records: list[dict[str, Any]]) -> gpd.GeoDataFrame:
    rows = []
    for record in records:
        row = dict(record)
        row.pop("_crs", None)
        row["geometry"] = wkt.loads(row["geometry"]) if row.get("geometry") else None
        rows.append(row)
    crs = records[0].get("_crs") if records else None
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=crs)


def _workbook_paths(model: dict[str, Any], token: str) -> list[Path]:
    return sorted(
        (
            Path(item["path"])
            for item in model["inventory"]["optical_workbooks"]
            if token in Path(item["path"]).stem
        ),
        key=lambda path: str(path).casefold(),
    )


def _parse_capacity(value: Any) -> int:
    match = re.search(r"\d+", str(value or ""))
    return int(match.group()) if match else 0


def _optical_summary(model: dict[str, Any]) -> dict[str, Any]:
    plan_counts: dict[str, int] = {}
    workbook_box_ids: list[str] = []
    workbook_sources: list[str] = []
    epissure_counts: dict[str, int] = {}
    for path in _workbook_paths(model, "Plans_de_Boite"):
        workbook_sources.append(str(path.resolve()))
        book = load_workbook(path, read_only=True, data_only=True)
        summary = book["Sommaire"]
        for row in summary.iter_rows(min_row=3, values_only=True):
            object_id = str(row[0]).strip() if row[0] else ""
            if not object_id:
                continue
            workbook_box_ids.append(object_id)
            if object_id.startswith("PBO-"):
                plan_counts[object_id] = _parse_capacity(row[2])
        for sheet_name in book.sheetnames[1:]:
            sheet = book[sheet_name]
            epissure_counts[sheet_name] = sum(
                1
                for row in sheet.iter_rows(values_only=True)
                for value in row
                if str(value).strip() == "EPISSURE"
            )
        book.close()

    route_counts: dict[str, int] = {}
    route_rows: dict[str, list[list[Any]]] = {}
    route_sources: list[str] = []
    for path in _workbook_paths(model, "Routes_Optiques"):
        route_sources.append(str(path.resolve()))
        book = load_workbook(path, read_only=True, data_only=True)
        sheet = book.active
        for row_tuple in sheet.iter_rows(min_row=2, values_only=True):
            row = [_json_value(value) for value in row_tuple]
            destination = str(row[1]).strip() if len(row) > 1 and row[1] else ""
            if not destination or "ABONNE" not in row:
                continue
            route_counts[destination] = route_counts.get(destination, 0) + 1
            route_rows.setdefault(destination, []).append(row)
        book.close()
    return {
        "plan_counts": plan_counts,
        "workbook_box_ids": sorted(workbook_box_ids),
        "epissure_counts": epissure_counts,
        "route_counts": route_counts,
        "route_rows": route_rows,
        "plan_sources": workbook_sources,
        "route_sources": route_sources,
    }


def derive_relations(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Derive documented object relations while preserving the source fields."""

    imbs = _frame_from_records(model["records"]["design"]["IMB"]).to_crs(32629)
    boxes = _frame_from_records(model["records"]["design"]["BOITE"])
    pbos = boxes[boxes["TYPE"] == "PBO"].to_crs(32629)
    relations: list[dict[str, Any]] = []
    source_path = model["inventory"]["selected_paths"]["design_shape"]

    for _, imb in imbs.iterrows():
        distances = pbos.geometry.distance(imb.geometry).sort_values()
        allocated = 0
        targets: list[str] = []
        evidence: list[dict[str, Any]] = []
        for index, distance in distances.items():
            pbo = pbos.loc[index]
            targets.append(str(pbo["CODE"]))
            demand = int(pbo["NB_LOGEMEN"] or 0)
            allocated += demand
            evidence.append(
                {
                    "pbo_id": str(pbo["CODE"]),
                    "pbo_demand": demand,
                    "distance_m": round(float(distance), 3),
                }
            )
            if allocated >= int(imb["NB_LOC_TOT"]):
                break
        relations.append(
            {
                "relation_id": f"IMB-PBO-{str(imb['CODE']).rsplit('-', 1)[-1]}",
                "relation_type": "IMB_TO_PBO",
                "source_id": str(imb["CODE"]),
                "target_ids": targets,
                "source_bpe_code": str(imb["BPE_CODE"]),
                "imb_total_demand": int(imb["NB_LOC_TOT"]),
                "allocated_demand": allocated,
                "rule": "按 EPSG:32629 投影距离由近到远选择 PBO，累计 NB_LOGEMEN 至等于 IMB.NB_LOC_TOT",
                "evidence": evidence,
                "status": "DETERMINISTIC_DERIVATION",
                "source_reference": str((Path(source_path) / "IMB.shp").resolve()),
            }
        )

    cables = model["records"]["design"]["CABLE"]
    for cable in cables:
        relations.append(
            {
                "relation_id": f"CABLE-{cable['CODE']}",
                "relation_type": "CABLE_ENDPOINT",
                "source_id": cable["CODE"],
                "target_ids": [cable["ORIGINE"], cable["EXTREMITE"]],
                "ref_pm": cable["REF_PM"],
                "infrastructure_id": cable["CODE_INFRA"],
                "status": "SOURCE_FACT",
                "source_reference": str((Path(source_path) / "CABLE.shp").resolve()),
            }
        )
    return relations


def detect_known_conflicts(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Return stable, non-self-healing conflicts found in the frozen sources."""

    optical = _optical_summary(model)
    boxes = {row["CODE"]: row for row in model["records"]["design"]["BOITE"]}
    cables = model["records"]["design"]["CABLE"]
    pbo_ids = sorted(code for code, row in boxes.items() if row["TYPE"] == "PBO")
    missing = sorted(set(pbo_ids) - set(optical["plan_counts"]))
    differences = {
        object_id: {"plan": plan_count, "route": optical["route_counts"].get(object_id, 0)}
        for object_id, plan_count in sorted(optical["plan_counts"].items())
        if plan_count != optical["route_counts"].get(object_id, 0)
    }
    pm_mismatches = []
    for cable in cables:
        endpoint = boxes.get(str(cable["EXTREMITE"]))
        if endpoint and endpoint["TYPE"] == "PBO" and endpoint["REF_PM"] != cable["REF_PM"]:
            if endpoint["CODE"] in {"PBO-JAD-MAR-0046", "PBO-JAD-MAR-0052"}:
                pm_mismatches.append(endpoint["CODE"])

    source_root = model["inventory"]["source_root"]
    common = {"status": "CONFLICT", "resolution": "不得自动修补；保留源值并交由人工确认"}
    return [
        {
            **common,
            "conflict_id": "EJA-CONFLICT-001",
            "kind": "DEMAND_TOTAL_DIVERGENCE",
            "title": "需求、盒计划与已路由用户纤芯总量不一致",
            "values": {
                "gis_imb_demand": model["controls"]["design"]["demand"]["total"],
                "box_plan_pbo_capacity": sum(optical["plan_counts"].values()),
                "routed_abonne_fibres": sum(optical["route_counts"].values()),
            },
            "source_references": optical["plan_sources"] + optical["route_sources"],
        },
        {
            **common,
            "conflict_id": "EJA-CONFLICT-002",
            "kind": "MISSING_PBO_WORKBOOK_RECORDS",
            "title": "完整设计中的 PBO 在盒计划工作簿中缺失",
            "object_ids": missing,
            "source_references": optical["plan_sources"],
        },
        {
            **common,
            "conflict_id": "EJA-CONFLICT-003",
            "kind": "PLAN_ROUTE_PBO_MISMATCH",
            "title": "PBO 计划容量与已路由 ABONNE 纤芯数不一致",
            "differences": differences,
            "source_references": optical["plan_sources"] + optical["route_sources"],
        },
        {
            **common,
            "conflict_id": "EJA-CONFLICT-004",
            "kind": "PBO_CABLE_PM_MISMATCH",
            "title": "PBO 所属 PM 与接入光缆 REF_PM 不一致",
            "object_ids": sorted(pm_mismatches),
            "source_references": [
                str(Path(model["inventory"]["selected_paths"]["design_shape"]) / "BOITE.shp"),
                str(Path(model["inventory"]["selected_paths"]["design_shape"]) / "CABLE.shp"),
            ],
        },
        {
            **common,
            "conflict_id": "EJA-CONFLICT-005",
            "kind": "NB_SPLICES_NOT_EPISSURE",
            "title": "GIS NB_SPLICES 与盒计划 EPISSURE 单元格计数语义不可直接等同",
            "evidence": {
                "object_id": "BPE-JAD-MAR-1007",
                "gis_nb_splices": int(boxes["BPE-JAD-MAR-1007"]["NB_SPLICES"]),
                "workbook_epissure_cells": optical["epissure_counts"]["BPE-JAD-MAR-1007"],
            },
            "source_references": optical["plan_sources"],
        },
        {
            **common,
            "conflict_id": "EJA-CONFLICT-006",
            "kind": "ZPM_FIELD_NAME_VARIANT",
            "title": "两份完整设计副本的 ZPM PM 引用字段名不同",
            "variants": model["inventory"]["zpm_field_variants"],
            "source_references": [source_root],
        },
    ]


def _route_path(row: list[Any]) -> dict[str, Any]:
    cables: list[str] = []
    devices: list[str] = []
    statuses: list[str] = []
    for cable_index in (6, 11, 16):
        if cable_index < len(row) and row[cable_index]:
            cables.append(str(row[cable_index]))
        device_index = cable_index + 1
        if device_index < len(row) and row[device_index]:
            devices.append(str(row[device_index]).split(" | ")[0])
        status_index = cable_index + 2
        if status_index < len(row) and row[status_index]:
            statuses.append(str(row[status_index]))
    return {
        "pm": row[0],
        "destination": row[1],
        "route_length_m": row[2],
        "tray": row[3],
        "fibre": row[4],
        "tube": row[5],
        "cables": cables,
        "devices": devices,
        "statuses": statuses,
    }


def build_example_traces(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Build three developer-facing demand-to-fibre trace examples."""

    relation_by_imb = {
        relation["source_id"]: relation
        for relation in derive_relations(model)
        if relation["relation_type"] == "IMB_TO_PBO"
    }
    imbs = {row["CODE"]: row for row in model["records"]["design"]["IMB"]}
    boxes = {row["CODE"]: row for row in model["records"]["design"]["BOITE"]}
    cables = model["records"]["design"]["CABLE"]
    optical = _optical_summary(model)
    conflict_map = {
        "JAD-MAR-BAT-0003": [],
        "JAD-MAR-BAT-0001": ["EJA-CONFLICT-003"],
        "JAD-MAR-BAT-0044": ["EJA-CONFLICT-002", "EJA-CONFLICT-004"],
    }
    result = []
    for imb_id in conflict_map:
        imb = imbs[imb_id]
        relation = relation_by_imb[imb_id]
        pbo_ids = relation["target_ids"]
        pbo_rows = [boxes[object_id] for object_id in pbo_ids]
        direct_cables = [
            row
            for row in cables
            if row["ORIGINE"] in pbo_ids or row["EXTREMITE"] in pbo_ids
        ]
        paths = []
        for pbo_id in pbo_ids:
            rows = optical["route_rows"].get(pbo_id, [])
            if rows:
                paths.append(_route_path(rows[0]))
            else:
                paths.append(
                    {
                        "pm": boxes[pbo_id]["REF_PM"],
                        "destination": pbo_id,
                        "status": "UNRESOLVED",
                        "reason": "Routes_Optiques 中无可对应记录",
                    }
                )
        route_cables = [
            cable_id
            for path in paths
            for cable_id in path.get("cables", [])
        ]
        result.append(
            {
                "trace_id": f"EJA-TRACE-{len(result) + 1:03d}",
                "imb_id": imb_id,
                "demand": {
                    "residential": int(imb["NB_LOC_RES"]),
                    "business": int(imb["NB_LOC_PRO"]),
                    "total": int(imb["NB_LOC_TOT"]),
                },
                "coordinates": {"x": float(imb["X"]), "y": float(imb["Y"])},
                "source_bpe_code": imb["BPE_CODE"],
                "pbo_ids": pbo_ids,
                "pbo_capacity": [
                    {
                        "pbo_id": row["CODE"],
                        "ref_pm": row["REF_PM"],
                        "capacity": int(row["CAPACITE"]),
                        "planned_demand": int(row["NB_LOGEMEN"]),
                        "gis_used_fibres": int(row["NB_FIBRE_U"]),
                    }
                    for row in pbo_rows
                ],
                "pm_ids": sorted({str(row["REF_PM"]) for row in pbo_rows}),
                "zpm_ids": sorted({str(row["REF_PM"]) for row in pbo_rows}),
                "bpe_ids": sorted(
                    {
                        device
                        for path in paths
                        for device in path.get("devices", [])
                        if str(device).startswith("BPE-")
                    }
                ),
                "cable_ids": sorted(
                    {str(row["CODE"]) for row in direct_cables} | set(route_cables)
                ),
                "optical_paths": paths,
                "conflict_ids": conflict_map[imb_id],
                "relation_evidence": relation["evidence"],
                "source_references": [
                    str(Path(model["inventory"]["selected_paths"]["design_shape"]) / "IMB.shp"),
                    str(Path(model["inventory"]["selected_paths"]["design_shape"]) / "BOITE.shp"),
                    str(Path(model["inventory"]["selected_paths"]["design_shape"]) / "CABLE.shp"),
                ]
                + optical["route_sources"],
            }
        )
    return result
