# -*- coding: utf-8 -*-
"""Compile GIS-reviewed spreadsheets into versioned regression truth."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List

from openpyxl import load_workbook

from .exceptions import ProjectProfileError


LAYER_BY_STANDARD_CODE = {
    "4101011": "IMB",
    "4102011": "SITE",
    "4103011": "BOITE",
    "4104011": "PTECH",
    "4105011": "BOITE",
    "4203011": "CABLE",
    "4204011": "INFRASTRUCTURE",
    "4304011": "ZPM",
    "4305011": "ZNRO",
}


@dataclass
class CompilationResult:
    records: List[Dict[str, Any]]
    summary: Dict[str, int]


def compile_locked_workbook(
    country: str, path: Path, overrides: Dict[str, Dict[str, Any]],
) -> CompilationResult:
    source = Path(path).resolve()
    wb = load_workbook(source, read_only=True, data_only=True)
    records: List[Dict[str, Any]] = []
    seen: set[str] = set()
    seen_object_rows: set[tuple[str, str]] = set()
    summary = {
        "accepted_objects": 0,
        "excluded_objects": 0,
        "accepted_candidates": 0,
        "excluded_candidates": 0,
        "verified_topology": 0,
        "known_incorrect_topology": 0,
        "unresolved_topology": 0,
    }

    for sheet_name, accepted_key, excluded_key in (
        ("业务对象", "accepted_objects", "excluded_objects"),
        ("待复核候选", "accepted_candidates", "excluded_candidates"),
    ):
        if sheet_name not in wb.sheetnames:
            continue
        for row_number, row in _rows(wb[sheet_name]):
            status = _integer(row.get("IS_CORRECT"))
            if status != 1:
                summary[excluded_key] += 1
                continue
            standard_code = _clean(row.get("STANDARD_CODE"))
            layer = LAYER_BY_STANDARD_CODE.get(standard_code, "")
            handle = _clean(row.get("HANDLE"))
            if not layer or not handle:
                raise ProjectProfileError(
                    f"{country} {sheet_name} 第 {row_number} 行缺少可用 HANDLE/标准图层"
                )
            row_identity = (sheet_name, handle)
            if row_identity in seen_object_rows and sheet_name == "业务对象":
                raise ProjectProfileError(f"重复真值定位: {country}|{sheet_name}|{handle}")
            seen_object_rows.add(row_identity)
            stable_key = f"{country}|object|{layer}|{handle}"
            if stable_key in seen:
                raise ProjectProfileError(f"重复真值定位: {stable_key}")
            record = {
                "record_type": "object",
                "country": country,
                "stable_key": stable_key,
                "source_handle": handle,
                "expected_layer": layer,
                "expected_standard_code": standard_code,
                "expected_geometry_type": _clean(row.get("GEOMETRY_TYPE")) or None,
                "expected_geometry_wkt": _clean(row.get("GEOMETRY_WKT")) or None,
                "expected_code": None,
                "suggested_code": _clean(row.get("CODE_回填")) or None,
                "review_status": "VERIFIED",
                "note": _clean(row.get("NOTE")) or None,
                "evidence": _clean(row.get("EVIDENCE")) or None,
                "provenance": {
                    "workbook": source.name,
                    "sheet": sheet_name,
                    "row": row_number,
                    "is_correct": status,
                },
            }
            override = overrides.get(f"{country}|{sheet_name}|{handle}")
            if override:
                record["original_review"] = {
                    "expected_layer": record["expected_layer"],
                    "expected_standard_code": record["expected_standard_code"],
                    "suggested_code": record["suggested_code"],
                }
                record["expected_layer"] = override["expected_layer"]
                record["expected_standard_code"] = override["expected_standard_code"]
                record["expected_code"] = override.get("expected_code")
                record["override_reason"] = override["reason"]
                record["stable_key"] = (
                    f"{country}|object|{record['expected_layer']}|{handle}"
                )
            if record["stable_key"] in seen:
                raise ProjectProfileError(f"重复真值定位: {record['stable_key']}")
            seen.add(record["stable_key"])
            records.append(record)
            summary[accepted_key] += 1

    if "拓扑" in wb.sheetnames:
        for row_number, row in _rows(wb["拓扑"]):
            status = _integer(row.get("IS_CORRECT"))
            if status == 2:
                summary["unresolved_topology"] += 1
                continue
            if status not in {0, 1}:
                continue
            handle = _clean(row.get("HANDLE"))
            if not handle:
                raise ProjectProfileError(f"{country} 拓扑第 {row_number} 行缺少 HANDLE")
            stable_key = f"{country}|topology|{handle}"
            if stable_key in seen:
                raise ProjectProfileError(f"重复真值定位: {stable_key}")
            record = {
                "record_type": "topology",
                "country": country,
                "stable_key": stable_key,
                "source_handle": handle,
                "asset_type": _clean(row.get("类型")) or None,
                "connection_type": _clean(row.get("连接类型")) or None,
                "connection_status": _clean(row.get("连接状态")) or None,
                "topology_evidence": _clean(row.get("证据")) or None,
                "review_status": "VERIFIED" if status == 1 else "KNOWN_INCORRECT",
                "expected_connection": _clean(row.get("连接对象")) or None if status == 1 else None,
                "forbidden_connection": _clean(row.get("连接对象")) or None if status == 0 else None,
                "correction_note": _clean(row.get("NOTE")) or None,
                "provenance": {
                    "workbook": source.name,
                    "sheet": "拓扑",
                    "row": row_number,
                    "is_correct": status,
                },
            }
            records.append(record)
            seen.add(stable_key)
            summary["verified_topology" if status == 1 else "known_incorrect_topology"] += 1

    summary["record_count"] = len(records)
    return CompilationResult(records, summary)


def _rows(ws):
    values = list(ws.iter_rows(values_only=True))
    if not values:
        return
    headers = [str(value or "").strip() for value in values[0]]
    for row_number, values_row in enumerate(values[1:], start=2):
        row = {headers[index]: value for index, value in enumerate(values_row) if index < len(headers)}
        if any(value is not None and str(value).strip() for value in values_row):
            yield row_number, row


def _clean(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return "" if text in {"", "22"} else text


def _integer(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def write_ground_truth_version(
    country: str,
    version: str,
    source_workbook: Path,
    result: CompilationResult,
    output_root: Path,
) -> Dict[str, Any]:
    source = Path(source_workbook).resolve()
    version_dir = Path(output_root) / country / version
    version_dir.mkdir(parents=True, exist_ok=True)
    objects_path = version_dir / "objects.jsonl"
    rendered_records = "".join(
        json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
        for record in result.records
    )
    objects_path.write_text(rendered_records, encoding="utf-8")
    manifest = {
        "country": country,
        "version": version,
        "created_on": date.today().isoformat(),
        "source_workbook": source.name,
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "record_count": len(result.records),
        "summary": result.summary,
        "objects_file": objects_path.name,
    }
    (version_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest
