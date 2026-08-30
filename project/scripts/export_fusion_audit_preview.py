"""Create an isolated GeoPackage copy with Fusion audit attribute tables."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Iterable


_AUDIT_TABLES = {
    "AUDIT_PHYSICAL_CABLES": ("relations", "physical_cables"),
    "AUDIT_CARRIERS": ("relations", "carriers"),
    "AUDIT_COINCIDENCES": ("relations", "coincidences"),
    "AUDIT_RELATION_ISSUES": ("relations", "issues"),
    "AUDIT_FIELD_DECISIONS": ("field_decisions",),
    "AUDIT_FIBRE_ALLOCATIONS": ("fibre_allocations", "candidates"),
    "AUDIT_FIBRE_UNRESOLVED": ("fibre_allocations", "unresolved"),
}


def _nested(data: dict[str, Any], path: tuple[str, ...]) -> Any:
    value: Any = data
    for key in path:
        if not isinstance(value, dict):
            return []
        value = value.get(key, [])
    return value


def _records(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item if isinstance(item, dict) else {"value": item} for item in value]
    if isinstance(value, dict):
        return [
            {"category": key, "value": item}
            for key, items in sorted(value.items())
            for item in (items if isinstance(items, list) else [items])
        ]
    return []


def _write_audit_table(
    connection: sqlite3.Connection,
    table_name: str,
    rows: Iterable[dict[str, Any]],
) -> None:
    connection.execute(
        f'CREATE TABLE "{table_name}" ('
        "audit_id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "record_json TEXT NOT NULL)"
    )
    connection.executemany(
        f'INSERT INTO "{table_name}" (record_json) VALUES (?)',
        [(
            json.dumps(row, ensure_ascii=False, sort_keys=True, default=str),
        ) for row in rows],
    )
    connection.execute(
        "INSERT OR REPLACE INTO gpkg_contents "
        "(table_name, data_type, identifier, description, last_change, srs_id) "
        "VALUES (?, 'attributes', ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'), NULL)",
        (table_name, table_name, "CAD2GIS Fusion read-only audit records"),
    )


def export_preview(
    business_gpkg: str | Path,
    report_json: str | Path,
    output: str | Path,
) -> Path:
    """Copy a business GPKG and add audit-only non-spatial tables."""
    source = Path(business_gpkg).resolve()
    report_path = Path(report_json).resolve()
    destination = Path(output).resolve()
    if source == destination:
        raise ValueError("business_gpkg and output cannot be the same file")
    if not source.is_file():
        raise FileNotFoundError(source)
    if not report_path.is_file():
        raise FileNotFoundError(report_path)
    if destination.exists():
        raise FileExistsError(destination)

    report = json.loads(report_path.read_text(encoding="utf-8"))
    fusion = report.get("fusion_audit", {})
    if not isinstance(fusion, dict):
        raise ValueError("report fusion_audit must be an object")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    try:
        with sqlite3.connect(destination) as connection:
            for table_name, path in _AUDIT_TABLES.items():
                _write_audit_table(connection, table_name, _records(_nested(fusion, path)))
            _write_audit_table(
                connection,
                "AUDIT_CODE_DEPENDENCIES",
                _records(fusion.get("code_dependencies", {})),
            )
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--business-gpkg", required=True)
    parser.add_argument("--report-json", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    path = export_preview(args.business_gpkg, args.report_json, args.output)
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
