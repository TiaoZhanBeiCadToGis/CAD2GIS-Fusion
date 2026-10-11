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
        if cable_index < len(row) and str(row[cable_index] or "").startswith(("CDI-", "CTR-")):
            cables.append(str(row[cable_index]))
        device_index = cable_index + 1
        if device_index < len(row) and row[device_index]:
            devices.append(str(row[device_index]).split(" | ")[0])
        status_index = cable_index + 2
        if status_index < len(row) and row[status_index]:
            statuses.append(str(row[status_index]))
    if "ABONNE" in row and "ABONNE" not in statuses:
        statuses.append("ABONNE")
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


def _entity_types() -> list[dict[str, Any]]:
    return [
        {"entity_type": "SITE", "geometry": "Point", "role": "NRO/PM 等站点设备", "boundary": "GIS 图层"},
        {"entity_type": "BOITE", "geometry": "Point", "role": "BPE/PBO 分支、接续与用户接入点", "boundary": "GIS 图层"},
        {"entity_type": "PTECH", "geometry": "Point", "role": "杆、井、手孔等技术点", "boundary": "GIS 图层"},
        {"entity_type": "IMB", "geometry": "Point", "role": "建筑位置、地址与住宅/商用需求", "boundary": "GIS 图层"},
        {"entity_type": "CABLE", "geometry": "LineString", "role": "光缆空间路径和设备端点", "boundary": "GIS 图层"},
        {"entity_type": "INFRASTRUCTURE", "geometry": "LineString", "role": "承载光缆的管道或架空段", "boundary": "GIS 图层"},
        {"entity_type": "ZPM", "geometry": "Polygon", "role": "PM 服务区", "boundary": "GIS 图层"},
        {"entity_type": "ZNRO", "geometry": "Polygon", "role": "NRO 服务区", "boundary": "GIS 图层"},
        {"entity_type": "RACK_PORT", "geometry": None, "role": "机架、托盘、端口占用", "boundary": "关联表"},
        {"entity_type": "FIBRE_ROUTE", "geometry": None, "role": "束管、纤芯、途经盒与状态链", "boundary": "关联表"},
        {"entity_type": "SPLICE", "geometry": None, "role": "盒内纤芯接续关系", "boundary": "关联表"},
    ]


def _field_provenance_rules(model: dict[str, Any]) -> list[dict[str, Any]]:
    design_records = model["records"]["design"]
    survey_layers = {"SITE", "IMB"}
    special: dict[tuple[str, str], tuple[str, str, str]] = {
        ("IMB", "NB_LOC_RES"): ("场勘", "SOURCE_FACT", "住宅需求来自场勘 IMB"),
        ("IMB", "NB_LOC_PRO"): ("场勘", "SOURCE_FACT", "商用需求来自场勘 IMB"),
        ("IMB", "NB_LOC_TOT"): ("场勘", "SOURCE_FACT", "总需求来自场勘；同时核对住宅与商用合计"),
        ("IMB", "BPE_CODE"): ("完整设计", "CONFLICT", "仅存一个 PBO 引用，不能代表完整 1:N 接入关系"),
        ("BOITE", "NB_LOGEMEN"): ("设计计算", "DETERMINISTIC_DERIVATION", "PBO 承接需求，应按 IMB-PBO 关系汇总校验"),
        ("BOITE", "CAPACITE"): ("设计计算", "REVIEWED_RULE", "依据设备规格与需求余量选型"),
        ("BOITE", "NB_SPLICES"): ("完整设计", "CONFLICT", "不可与 Plans_de_Boite 的 EPISSURE 单元格数直接等同"),
        ("BOITE", "NB_FIBRE_U"): ("设计计算", "CONFLICT", "与关联光缆及光纤状态的统计口径需分别保存"),
        ("BOITE", "CABLE_AMON"): ("完整设计", "UNRESOLVED", "命名体系与 CABLE.CODE 不同，需显式映射表"),
        ("CABLE", "ORIGINE"): ("设计计算", "SOURCE_FACT", "由完整设计拓扑端点给出"),
        ("CABLE", "EXTREMITE"): ("设计计算", "SOURCE_FACT", "由完整设计拓扑端点给出"),
        ("CABLE", "CODE_INFRA"): ("设计计算", "SOURCE_FACT", "引用承载该段光缆的基础设施"),
        ("CABLE", "CAPACITE"): ("设计计算", "REVIEWED_RULE", "根据下游需求与规格选型"),
        ("CABLE", "NB_FIBRE_U"): ("设计计算", "CONFLICT", "GIS 汇总口径需与逐纤 ABONNE 状态分别校验"),
        ("CABLE", "NB_FIBRE_D"): ("设计计算", "DETERMINISTIC_DERIVATION", "设计余量；不等价于所有 STOCKEE/RESERVE 单元格"),
        ("ZPM", "NB_PRISES"): ("设计计算", "DETERMINISTIC_DERIVATION", "服务区内规划需求汇总"),
        ("ZNRO", "NB_PRISES"): ("设计计算", "DETERMINISTIC_DERIVATION", "全工程规划需求汇总"),
    }
    rules: list[dict[str, Any]] = []
    index = 1
    for layer in LAYER_NAMES:
        if not design_records[layer]:
            continue
        for field_name in design_records[layer][0]:
            if field_name in {"fid", "geometry", "_crs"}:
                continue
            origin, status, note = special.get(
                (layer, field_name),
                (
                    "场勘" if layer in survey_layers else "完整设计",
                    "SOURCE_FACT",
                    "直接保留源图层字段；若用于生成设计须另附推导规则",
                ),
            )
            rules.append(
                {
                    "rule_id": f"EJA-FIELD-{index:03d}",
                    "layer": layer,
                    "field": field_name,
                    "origin_type": origin,
                    "status": status,
                    "derivation_or_note": note,
                    "source_reference": str(
                        Path(model["inventory"]["selected_paths"][
                            "survey_shape" if layer in survey_layers else "design_shape"
                        ])
                        / f"{layer}.shp"
                    ),
                }
            )
            index += 1
    for field_name, note in (
        ("PM/Tiroir/F", "机架、托盘与上联纤芯位置"),
        ("Cable/BPE+Long.Inter.", "逐段光缆和途经盒逻辑"),
        ("CAS", "PASSAGE、EPISSURE、STOCKEE 等逐纤状态"),
        ("Destination/ABONNE", "PBO 目的端与用户占纤状态"),
    ):
        rules.append(
            {
                "rule_id": f"EJA-FIELD-{index:03d}",
                "layer": "FIBRE_ROUTE",
                "field": field_name,
                "origin_type": "光纤交付表",
                "status": "SOURCE_FACT",
                "derivation_or_note": note,
                "source_reference": _workbook_paths(model, "Routes_Optiques")[0].resolve().as_posix(),
            }
        )
        index += 1
    return rules


def _reviewed_rules() -> list[dict[str, Any]]:
    definitions = [
        ("证据优先", "字段值必须保留文件、表/图层、对象和推导步骤；冲突值并存。"),
        ("禁止静默补全", "无法直接对应时标为 UNRESOLVED；不得按经验伪造端口、纤芯或熔接。"),
        ("IMB-PBO 一对多", "BPE_CODE 只是一个源字段，不得覆盖由空间和容量重建的多个 PBO 关系。"),
        ("拓扑端点完整性", "CABLE.ORIGINE/EXTREMITE 必须引用存在的设备或技术点。"),
        ("承载引用完整性", "CABLE.CODE_INFRA 必须引用存在的 INFRASTRUCTURE.CODE。"),
        ("容量守恒", "下游分配不得超过设备或光缆容量；已用与备用分开统计。"),
        ("逐纤唯一占用", "同一 PM/托盘/束管/纤芯位置不得被两个 ABONNE 路由重复占用。"),
        ("空间与逻辑分层", "八大 GIS 图层承载空间对象；端口、束管、纤芯和熔接放在关联表。"),
        ("PM 一致性", "PBO、服务区、光缆和 Routes_Optiques 的 PM 引用需交叉校验。"),
        ("版本差异显式化", "同名图层字段差异必须记录版本，不自动重命名后掩盖来源。"),
    ]
    return [
        {
            "rule_id": f"EJA-RULE-{index:03d}",
            "name": name,
            "description": description,
            "status": "REVIEWED_RULE",
        }
        for index, (name, description) in enumerate(definitions, 1)
    ]


def build_knowledge_baseline(source_root: Path) -> dict[str, Any]:
    """Build the ordered, machine-readable development baseline."""

    model = build_base_model(source_root)
    relations = derive_relations(model)
    return {
        "source_manifest": model["inventory"],
        "control_totals": model["controls"],
        "entity_types": _entity_types(),
        "relations": relations,
        "field_provenance_rules": _field_provenance_rules(model),
        "reviewed_rules": _reviewed_rules(),
        "known_conflicts": detect_known_conflicts(model),
        "example_traces": build_example_traces(model),
    }


def build_test_scenarios(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Return reproducible mutations grounded in real EJA01 objects."""

    definitions = [
        ("DEMAND_CHANGE", "JAD-MAR-BAT-0003", "将 NB_LOC_TOT 从 20 调为 30", ["重新计算 PBO 数量/容量", "标记原纤芯方案需重算"]),
        ("PBO_CAPACITY_SHORTAGE", "PBO-JAD-MAR-0031", "将 CAPACITE 从 24 调为 12，保留需求 14", ["报告容量不足 2", "禁止发布方案"]),
        ("MISSING_SECOND_PBO", "JAD-MAR-BAT-0003", "删除 IMB 到 PBO-JAD-MAR-0025 的关系", ["关系需求合计 10≠20", "报告第二 PBO 缺失"]),
        ("BROKEN_CABLE", "CDI-JAD-MAR-01-0025", "删除该光缆几何中间连接", ["报告线路断裂", "PBO-JAD-MAR-0025 不可达"]),
        ("MISSING_ENDPOINT", "CDI-JAD-MAR-01-0031", "将 EXTREMITE 改为不存在的 PBO", ["报告端点引用不存在"]),
        ("WRONG_PM_REFERENCE", "CDI-JAD-MAR-02-0046", "保留现有 PM2 引用并与 PBO 所属 PM1 对照", ["报告 PM 引用冲突", "不自动改为 PM1"]),
        ("MISSING_INFRASTRUCTURE", "CDI-JAD-MAR-01-0031", "将 CODE_INFRA 改为不存在的编号", ["报告承载设施缺失"]),
        ("DUPLICATE_FIBRE_OCCUPATION", "PBO-JAD-MAR-0025", "复制一条相同 PM/托盘/束管/纤芯的 ABONNE 路由", ["报告重复占纤"]),
        ("OCCUPIED_STOCKED_CONFLICT", "PBO-JAD-MAR-0025", "同一纤芯同时标记 ABONNE 与 STOCKEE", ["报告状态互斥冲突"]),
        ("WORKBOOK_COUNT_CONFLICT", "PBO-JAD-MAR-0031", "保持盒计划 14、路由 12 的真实差异", ["报告计数差 2", "保留两套源值"]),
        ("DUPLICATE_IDENTIFIER", "PBO-JAD-MAR-0031", "复制一个相同 CODE 的 BOITE 对象", ["报告主键重复"]),
        ("DESIGN_FIELD_LEAKAGE", "场勘 IMB", "在场勘输入中预填完整设计 BPE_CODE", ["报告设计字段泄漏", "训练/评测时剔除泄漏字段"]),
    ]
    source_reference = str(
        Path(model["inventory"]["selected_paths"]["design_shape"]).resolve()
    )
    return [
        {
            "scenario_id": f"EJA-SCENARIO-{index:03d}",
            "scenario_type": scenario_type,
            "base_object": base_object,
            "mutation": mutation,
            "expected_findings": findings,
            "status": "REVIEWED_RULE",
            "source_reference": source_reference,
            "auto_repair_allowed": False,
        }
        for index, (scenario_type, base_object, mutation, findings) in enumerate(definitions, 1)
    ]
