"""Strict GeoPackage projection for engineering workspace review records."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
from typing import Iterable, Mapping

from pyproj import CRS
from shapely import to_wkb
from shapely.geometry import LineString
from shapely.geometry.base import BaseGeometry

from .models import CandidateObject, CandidateRelation, Scenario


_APPLICATION_ID = 1196444487
_LAYERS = (
    "candidate_assignments",
    "candidate_boxes",
    "candidate_issues",
    "candidate_routes",
)


def _json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _digest(value: object) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest().upper()


def _srs(output_crs: str | None) -> tuple[int, list[tuple[object, ...]]]:
    rows: list[tuple[object, ...]] = [
        (-1, "Undefined Cartesian", "NONE", -1, "undefined"),
        (0, "Undefined Geographic", "NONE", 0, "undefined"),
        (4326, "WGS 84", "EPSG", 4326, CRS.from_epsg(4326).to_wkt("WKT1_GDAL")),
    ]
    if output_crs is None:
        return -1, rows
    crs = CRS.from_user_input(output_crs)
    epsg = crs.to_epsg()
    srs_id = epsg or 100000
    if srs_id not in {-1, 0, 4326}:
        rows.append(
            (
                srs_id,
                crs.name,
                "EPSG" if epsg else "NONE",
                srs_id,
                crs.to_wkt("WKT1_GDAL"),
            )
        )
    return srs_id, sorted(rows)


def _geometry_blob(geometry: BaseGeometry | None, srs_id: int) -> bytes | None:
    if geometry is None:
        return None
    body = to_wkb(geometry, flavor="iso", byte_order=1)
    return b"GP" + bytes((0, 17 if geometry.is_empty else 1)) + struct.pack(
        "<i", srs_id
    ) + body


def _candidate_geometry(candidate: CandidateObject) -> BaseGeometry | None:
    if candidate.proposed_geometry is not None:
        return candidate.proposed_geometry
    return candidate.original_geometry


def _record_digest(record: Mapping[str, object]) -> str:
    attributes = record.get("attributes", {})
    if isinstance(attributes, Mapping):
        for key in ("fact_digest", "relation_digest"):
            value = attributes.get(key)
            if isinstance(value, str) and len(value) == 64:
                return value.upper()
    return _digest(record)


def _common_row(
    *,
    stable_id: str,
    option_key: str,
    source_object_ids: Iterable[str],
    evidence_status: object,
    review_status: str,
    record: Mapping[str, object],
) -> tuple[object, ...]:
    return (
        stable_id,
        option_key,
        _json(sorted(set(source_object_ids))),
        (
            evidence_status
            if isinstance(evidence_status, str)
            else _json(evidence_status)
        ),
        review_status,
        _record_digest(record),
        _json(record),
    )


def _rows(
    scenarios: Iterable[Scenario],
    premise_geometries: Mapping[str, BaseGeometry],
    srs_id: int,
) -> dict[str, list[tuple[object, ...]]]:
    result = {layer: [] for layer in _LAYERS}
    for scenario in scenarios:
        option_key = str(scenario.metadata["option_key"])
        boxes = {
            candidate.candidate_id: candidate
            for candidate in scenario.candidate_objects
            if candidate.feature_type == "BOITE"
        }
        for candidate in scenario.candidate_objects:
            record = candidate.to_record()
            geometry = _candidate_geometry(candidate)
            common = _common_row(
                stable_id=candidate.candidate_id,
                option_key=option_key,
                source_object_ids=candidate.source_objects,
                evidence_status=candidate.attributes.get(
                    "evidence_status", "UNSPECIFIED"
                ),
                review_status=candidate.design_status.value,
                record=record,
            )
            if candidate.feature_type == "BOITE":
                result["candidate_boxes"].append(
                    (*common, _geometry_blob(geometry, srs_id))
                )
            elif candidate.feature_type == "CABLE" and geometry is not None:
                result["candidate_routes"].append(
                    (*common, _geometry_blob(geometry, srs_id))
                )
            if candidate.attributes.get("geometry_status") == "GEOMETRY_UNAVAILABLE":
                issue_record = {
                    "candidate_id": candidate.candidate_id,
                    "option_key": option_key,
                    "code": "GEOMETRY_UNAVAILABLE",
                    "source_record_digest": _record_digest(record),
                }
                issue_id = f"ISSUE:{candidate.candidate_id}:GEOMETRY_UNAVAILABLE"
                result["candidate_issues"].append(
                    _common_row(
                        stable_id=issue_id,
                        option_key=option_key,
                        source_object_ids=candidate.source_objects,
                        evidence_status="GEOMETRY_UNAVAILABLE",
                        review_status=candidate.design_status.value,
                        record=issue_record,
                    )
                )
            for constraint in candidate.constraint_results:
                if constraint.status.value == "PASS":
                    continue
                issue_record = {
                    "candidate_id": candidate.candidate_id,
                    "option_key": option_key,
                    "constraint": constraint.to_record(),
                    "source_record_digest": _record_digest(record),
                }
                issue_id = f"ISSUE:{candidate.candidate_id}:{constraint.rule_id}"
                result["candidate_issues"].append(
                    _common_row(
                        stable_id=issue_id,
                        option_key=option_key,
                        source_object_ids=candidate.source_objects,
                        evidence_status=constraint.status.value,
                        review_status=candidate.design_status.value,
                        record=issue_record,
                    )
                )
        for relation in scenario.candidate_relations:
            record = relation.to_record()
            premise_id = relation.target_object_id.removeprefix("IMB:")
            premise_geometry = premise_geometries.get(premise_id)
            box_geometry = (
                _candidate_geometry(boxes[relation.source_object_id])
                if relation.source_object_id in boxes
                else None
            )
            geometry = None
            if (
                premise_geometry is not None
                and box_geometry is not None
                and premise_geometry.geom_type == "Point"
                and box_geometry.geom_type == "Point"
            ):
                geometry = LineString(
                    [premise_geometry.coords[0], box_geometry.coords[0]]
                )
            common = _common_row(
                stable_id=relation.candidate_id,
                option_key=option_key,
                source_object_ids=relation.source_objects,
                evidence_status="LOGICAL_ASSOCIATION",
                review_status=relation.design_status.value,
                record=record,
            )
            result["candidate_assignments"].append(
                (*common, _geometry_blob(geometry, srs_id))
            )
    return {
        layer: sorted(rows, key=lambda row: (str(row[1]), str(row[0])))
        for layer, rows in result.items()
    }


def write_engineering_preview_gpkg(
    path: Path,
    scenarios: Iterable[Scenario],
    premise_geometries: Mapping[str, BaseGeometry],
    output_crs: str | None,
    *,
    generated_at: str,
) -> None:
    """Write the four fixed preview layers and close all handles before returning."""

    srs_id, references = _srs(output_crs)
    rows = _rows(scenarios, premise_geometries, srs_id)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(
            """
            PRAGMA application_id=1196444487;
            PRAGMA user_version=10300;
            CREATE TABLE gpkg_spatial_ref_sys (
                srs_name TEXT NOT NULL, srs_id INTEGER PRIMARY KEY,
                organization TEXT NOT NULL, organization_coordsys_id INTEGER NOT NULL,
                definition TEXT NOT NULL, description TEXT);
            CREATE TABLE gpkg_contents (
                table_name TEXT PRIMARY KEY, data_type TEXT NOT NULL,
                identifier TEXT UNIQUE, description TEXT DEFAULT '',
                last_change DATETIME NOT NULL, min_x DOUBLE, min_y DOUBLE,
                max_x DOUBLE, max_y DOUBLE, srs_id INTEGER);
            CREATE TABLE gpkg_geometry_columns (
                table_name TEXT NOT NULL, column_name TEXT NOT NULL,
                geometry_type_name TEXT NOT NULL, srs_id INTEGER NOT NULL,
                z TINYINT NOT NULL, m TINYINT NOT NULL,
                PRIMARY KEY (table_name, column_name));
            """
        )
        connection.executemany(
            "INSERT INTO gpkg_spatial_ref_sys"
            "(srs_id,srs_name,organization,organization_coordsys_id,definition) "
            "VALUES (?,?,?,?,?)",
            references,
        )
        for layer in _LAYERS:
            spatial = layer != "candidate_issues"
            geometry_column = ", geom GEOMETRY" if spatial else ""
            connection.execute(
                f"""CREATE TABLE {layer} (
                fid INTEGER PRIMARY KEY,
                stable_id TEXT NOT NULL,
                option_key TEXT NOT NULL,
                source_object_ids TEXT NOT NULL,
                evidence_status TEXT NOT NULL,
                review_status TEXT NOT NULL,
                record_digest TEXT NOT NULL,
                record_json TEXT NOT NULL
                {geometry_column},
                UNIQUE(option_key, stable_id))"""
            )
            connection.execute(
                "INSERT INTO gpkg_contents"
                "(table_name,data_type,identifier,last_change,srs_id) VALUES (?,?,?,?,?)",
                (
                    layer,
                    "features" if spatial else "attributes",
                    layer,
                    generated_at,
                    srs_id if spatial else None,
                ),
            )
            if spatial:
                geometry_type = {
                    "candidate_boxes": "POINT",
                    "candidate_routes": "LINESTRING",
                    "candidate_assignments": "LINESTRING",
                }[layer]
                connection.execute(
                    "INSERT INTO gpkg_geometry_columns VALUES (?,?,?,?,?,?)",
                    (layer, "geom", geometry_type, srs_id, 2, 2),
                )
            placeholders = ",".join("?" for _ in range(8 if spatial else 7))
            connection.executemany(
                f"INSERT INTO {layer} VALUES (NULL,{placeholders})", rows[layer]
            )


def verify_engineering_preview_gpkg(
    path: Path,
    scenarios: Iterable[Scenario],
    output_crs: str | None,
) -> None:
    """Cross-check stable records and CRS metadata against domain scenarios."""

    srs_id, _ = _srs(output_crs)
    expected = _rows(scenarios, {}, srs_id)
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            if connection.execute("PRAGMA application_id").fetchone()[0] != _APPLICATION_ID:
                raise ValueError("application id")
            layers = {
                row[0]
                for row in connection.execute(
                    "SELECT table_name FROM gpkg_contents"
                ).fetchall()
            }
            if layers != set(_LAYERS):
                raise ValueError("layer set")
            spatial_metadata = connection.execute(
                "SELECT table_name,srs_id FROM gpkg_geometry_columns ORDER BY table_name"
            ).fetchall()
            if spatial_metadata != [
                ("candidate_assignments", srs_id),
                ("candidate_boxes", srs_id),
                ("candidate_routes", srs_id),
            ]:
                raise ValueError("crs metadata")
            for layer in _LAYERS:
                actual = connection.execute(
                    f"SELECT stable_id,option_key,source_object_ids,evidence_status,"
                    f"review_status,record_digest,record_json FROM {layer} "
                    "ORDER BY option_key,stable_id"
                ).fetchall()
                expected_common = [row[:7] for row in expected[layer]]
                if actual != expected_common:
                    raise ValueError(f"domain crosscheck: {layer}")
    except sqlite3.Error as exc:
        raise ValueError("invalid engineering preview GeoPackage") from exc

