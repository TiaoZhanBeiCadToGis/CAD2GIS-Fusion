"""Atomic, hash-verified persistence for versioned fibre topology packages."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Mapping, Sequence

from .models import (
    Cable,
    CableTube,
    ClaimEvidence,
    ConnectionState,
    CorridorMember,
    CorridorSegment,
    CorridorSegmentMember,
    EvidenceRef,
    Fibre,
    FibreEndpoint,
    NodeEvent,
    QualityIssue,
    RelationStatus,
    Route,
    RouteMember,
    RouteStatus,
    ServiceState,
    Splice,
    Termination,
    TopologyDataset,
)


PACKAGE_FILES = {
    "fibre_topology.gpkg",
    "fibre_topology.json",
    "quality_report.json",
}
PACKAGE_ENTRIES = PACKAGE_FILES | {"manifest.json"}


class TopologyPackageError(RuntimeError):
    pass


@dataclass(frozen=True)
class TopologyPackage:
    directory: Path
    dataset: TopologyDataset
    manifest: Mapping[str, Any]
    quality_issues: tuple[QualityIssue, ...]
    fingerprint: str
    compatibility_warnings: tuple[str, ...] = ()


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _write_json(path: Path, value: Any) -> None:
    path.write_text(_canonical_json(value) + "\n", encoding="utf-8")


def _hash_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _record_id(record: Mapping[str, Any]) -> str:
    for key in (
        "dataset_id",
        "cable_code",
        "fibre_id",
        "endpoint_id",
        "splice_id",
        "termination_id",
        "event_id",
        "route_id",
        "evidence_id",
        "issue_id",
    ):
        if key in record:
            return str(record[key])
    return sha256(_canonical_json(record).encode("utf-8")).hexdigest()


def _table_records(record: Mapping[str, Any]) -> dict[str, list[Mapping[str, Any]]]:
    node_rows = [
        {"node_code": code, "attributes": attributes}
        for code, attributes in record.get("node_attributes", {}).items()
    ]
    return {
        "ft_dataset": [record],
        "ft_cable": list(record.get("cables", [])),
        "ft_cable_tube": list(record.get("tubes", [])),
        "ft_fibre": list(record.get("fibres", [])),
        "ft_fibre_endpoint": list(record.get("endpoints", [])),
        "ft_splice": list(record.get("splices", [])),
        "ft_termination": list(record.get("terminations", [])),
        "ft_node_event": list(record.get("node_events", [])),
        "ft_route": list(record.get("routes", [])),
        "ft_route_member": list(record.get("route_members", [])),
        "ft_corridor_member": list(record.get("corridor_members", [])),
        "ft_corridor_segment": list(record.get("corridor_segments", [])),
        "ft_corridor_segment_member": list(
            record.get("corridor_segment_members", [])
        ),
        "ft_evidence": list(record.get("evidence", [])),
        "ft_claim_evidence": list(record.get("claim_evidence", [])),
        "ft_quality_issue": list(record.get("issues", [])),
        "ft_node_attribute": node_rows,
    }


def _write_gpkg(path: Path, dataset_record: Mapping[str, Any]) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA application_id = 1196444487")
        connection.execute("PRAGMA user_version = 10400")
        connection.execute(
            """
            CREATE TABLE gpkg_spatial_ref_sys (
              srs_name TEXT NOT NULL,
              srs_id INTEGER NOT NULL PRIMARY KEY,
              organization TEXT NOT NULL,
              organization_coordsys_id INTEGER NOT NULL,
              definition TEXT NOT NULL,
              description TEXT
            )
            """
        )
        connection.executemany(
            "INSERT INTO gpkg_spatial_ref_sys VALUES (?, ?, ?, ?, ?, ?)",
            (
                ("Undefined Cartesian", -1, "NONE", -1, "undefined", "undefined"),
                ("Undefined Geographic", 0, "NONE", 0, "undefined", "undefined"),
                ("WGS 84", 4326, "EPSG", 4326, "EPSG:4326", "longitude/latitude"),
            ),
        )
        connection.execute(
            """
            CREATE TABLE gpkg_contents (
              table_name TEXT NOT NULL PRIMARY KEY,
              data_type TEXT NOT NULL,
              identifier TEXT UNIQUE,
              description TEXT DEFAULT '',
              last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
              min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
              srs_id INTEGER
            )
            """
        )
        for table_name, records in _table_records(dataset_record).items():
            connection.execute(
                f'CREATE TABLE "{table_name}" (record_id TEXT PRIMARY KEY, record_json TEXT NOT NULL)'
            )
            rows = sorted(
                ((_record_id(record), _canonical_json(record)) for record in records),
                key=lambda item: (item[0], item[1]),
            )
            for ordinal, (record_id, record_json) in enumerate(rows):
                unique_id = record_id
                if connection.execute(
                    f'SELECT 1 FROM "{table_name}" WHERE record_id = ?', (unique_id,)
                ).fetchone():
                    unique_id = f"{record_id}:{ordinal}"
                connection.execute(
                    f'INSERT INTO "{table_name}" VALUES (?, ?)',
                    (unique_id, record_json),
                )
            connection.execute(
                "INSERT INTO gpkg_contents (table_name, data_type, identifier, srs_id) VALUES (?, 'attributes', ?, NULL)",
                (table_name, table_name),
            )
        connection.commit()


def _quality_issue_from_record(record: Mapping[str, Any]) -> QualityIssue:
    return QualityIssue(
        issue_id=record["issue_id"],
        code=record["code"],
        severity=record["severity"],
        object_kind=record["object_kind"],
        object_id=record["object_id"],
        message=record["message"],
        evidence_ids=tuple(record.get("evidence_ids", ())),
        context=record.get("context", {}),
    )


def _dataset_from_record(record: Mapping[str, Any]) -> TopologyDataset:
    fibres = tuple(
        Fibre(
            **{
                **item,
                "service_state": ServiceState(item["service_state"]),
                "connection_state": ConnectionState(item["connection_state"]),
                "certainty": RelationStatus(item["certainty"]),
            }
        )
        for item in record.get("fibres", ())
    )
    return TopologyDataset(
        dataset_id=record["dataset_id"],
        schema_version=record["schema_version"],
        project_code=record["project_code"],
        source_digest=record["source_digest"],
        publication_status=record.get("publication_status", "NOT_PUBLISHED"),
        cables=tuple(Cable(**item) for item in record.get("cables", ())),
        tubes=tuple(
            CableTube(
                **{**item, "status": RelationStatus(item["status"])}
            )
            for item in record.get("tubes", ())
        ),
        fibres=fibres,
        endpoints=tuple(
            FibreEndpoint(
                **{**item, "status": RelationStatus(item["status"])}
            )
            for item in record.get("endpoints", ())
        ),
        splices=tuple(
            Splice(**{**item, "status": RelationStatus(item["status"])})
            for item in record.get("splices", ())
        ),
        terminations=tuple(
            Termination(**{**item, "status": RelationStatus(item["status"])})
            for item in record.get("terminations", ())
        ),
        node_events=tuple(
            NodeEvent(**{**item, "status": RelationStatus(item["status"])})
            for item in record.get("node_events", ())
        ),
        routes=tuple(
            Route(
                **{
                    **item,
                    "status": RouteStatus(item["status"]),
                    "member_ids": tuple(item.get("member_ids", ())),
                }
            )
            for item in record.get("routes", ())
        ),
        route_members=tuple(
            RouteMember(**item) for item in record.get("route_members", ())
        ),
        corridor_members=tuple(
            CorridorMember(**item) for item in record.get("corridor_members", ())
        ),
        corridor_segments=tuple(
            CorridorSegment(
                **{**item, "status": RelationStatus(item["status"])}
            )
            for item in record.get("corridor_segments", ())
        ),
        corridor_segment_members=tuple(
            CorridorSegmentMember(**item)
            for item in record.get("corridor_segment_members", ())
        ),
        evidence=tuple(EvidenceRef(**item) for item in record.get("evidence", ())),
        claim_evidence=tuple(
            ClaimEvidence(**item) for item in record.get("claim_evidence", ())
        ),
        issues=tuple(
            _quality_issue_from_record(item) for item in record.get("issues", ())
        ),
        node_attributes=record.get("node_attributes", {}),
    )


def write_topology_package(
    dataset: TopologyDataset,
    destination: Path,
    *,
    quality_issues: Sequence[QualityIssue] = (),
) -> Mapping[str, Any]:
    destination = Path(destination)
    if destination.exists() or destination.is_symlink():
        raise TopologyPackageError("DESTINATION_EXISTS")
    destination.parent.mkdir(parents=True, exist_ok=True)
    dataset_record = dataset.to_record()
    quality_records = [
        {
            "issue_id": item.issue_id,
            "code": item.code,
            "severity": item.severity,
            "object_kind": item.object_kind,
            "object_id": item.object_id,
            "message": item.message,
            "evidence_ids": list(item.evidence_ids),
            "context": dict(item.context),
        }
        for item in (tuple(quality_issues) or dataset.issues)
    ]
    with TemporaryDirectory(
        prefix=f".{destination.name}.tmp-", dir=destination.parent
    ) as temporary_name:
        temporary = Path(temporary_name)
        _write_json(temporary / "fibre_topology.json", dataset_record)
        _write_json(temporary / "quality_report.json", quality_records)
        _write_gpkg(temporary / "fibre_topology.gpkg", dataset_record)
        file_entries = {
            name: {
                "sha256": _hash_file(temporary / name),
                "size": (temporary / name).stat().st_size,
            }
            for name in sorted(PACKAGE_FILES)
        }
        manifest = {
            "manifest_version": "1.0",
            "dataset_id": dataset.dataset_id,
            "schema_version": dataset.schema_version,
            "project_code": dataset.project_code,
            "source_digest": dataset.source_digest,
            "publication_status": dataset.publication_status,
            "files": file_entries,
        }
        _write_json(temporary / "manifest.json", manifest)
        os.replace(temporary, destination)
    return manifest


def _safe_package_directory(directory: Path) -> Path:
    directory = Path(directory)
    if directory.is_symlink():
        raise TopologyPackageError("UNSAFE_SYMLINK")
    if not directory.is_dir():
        raise TopologyPackageError("PACKAGE_NOT_FOUND")
    entries = {item.name for item in directory.iterdir()}
    unexpected = entries - PACKAGE_ENTRIES
    missing = PACKAGE_ENTRIES - entries
    if unexpected:
        raise TopologyPackageError(f"UNEXPECTED_FILE:{sorted(unexpected)[0]}")
    if missing:
        raise TopologyPackageError(f"MISSING_FILE:{sorted(missing)[0]}")
    for item in directory.iterdir():
        if item.is_symlink() or not item.is_file():
            raise TopologyPackageError(f"UNSAFE_PACKAGE_ENTRY:{item.name}")
    return directory.resolve(strict=True)


def load_topology_package(directory: Path) -> TopologyPackage:
    resolved = _safe_package_directory(Path(directory))
    try:
        manifest = json.loads((resolved / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TopologyPackageError("INVALID_MANIFEST") from exc
    if set(manifest.get("files", {})) != PACKAGE_FILES:
        raise TopologyPackageError("INVALID_MANIFEST_FILES")
    for name in sorted(PACKAGE_FILES):
        expected = manifest["files"][name].get("sha256")
        if not expected or _hash_file(resolved / name) != expected:
            raise TopologyPackageError(f"HASH_MISMATCH:{name}")
    try:
        dataset_record = json.loads(
            (resolved / "fibre_topology.json").read_text(encoding="utf-8")
        )
        quality_records = json.loads(
            (resolved / "quality_report.json").read_text(encoding="utf-8")
        )
        with closing(
            sqlite3.connect(
                f"file:{(resolved / 'fibre_topology.gpkg').as_posix()}?mode=ro",
                uri=True,
            )
        ) as connection:
            row = connection.execute(
                "SELECT record_json FROM ft_dataset WHERE record_id = ?",
                (dataset_record["dataset_id"],),
            ).fetchone()
    except (OSError, json.JSONDecodeError, sqlite3.Error, KeyError) as exc:
        raise TopologyPackageError("INVALID_PACKAGE_CONTENT") from exc
    if row is None or json.loads(row[0]) != dataset_record:
        raise TopologyPackageError("GPKG_JSON_MISMATCH")
    try:
        dataset = _dataset_from_record(dataset_record)
        quality_issues = tuple(
            _quality_issue_from_record(item) for item in quality_records
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise TopologyPackageError("INVALID_DATASET_SCHEMA") from exc
    if dataset.dataset_id != manifest.get("dataset_id"):
        raise TopologyPackageError("DATASET_ID_MISMATCH")
    compatibility_warnings = ()
    if (
        "corridor_segments" not in dataset_record
        or "corridor_segment_members" not in dataset_record
    ):
        compatibility_warnings = ("CORRIDOR_SEGMENTS_UNAVAILABLE",)
    return TopologyPackage(
        directory=resolved,
        dataset=dataset,
        manifest=manifest,
        quality_issues=quality_issues,
        fingerprint=_hash_file(resolved / "manifest.json"),
        compatibility_warnings=compatibility_warnings,
    )
