"""Explicit CSV point mapping with stable row identities and retained unknowns."""

import json
import math
import re

from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.models import ValidationSummary
from cad2gis.commands.payloads import CadAuditData
from cad2gis.commands.real import ReadSnapshot

from .models import (
    EngineeringObject,
    EngineeringPackage,
    EvidenceRecord,
    Geometry,
    IssueRecord,
    SceneManifest,
    SourceRecord,
    VersionSet,
)
from .service import SceneError
from .table_reader import read_table


def normalized_value(raw, field, cell):
    if cell.get("data_type") == "f":
        return None
    if field in {"households", "floors", "capacity"}:
        if type(raw) is int and raw >= 0:
            return raw
        if type(raw) is float and math.isfinite(raw) and raw >= 0 and raw.is_integer():
            return int(raw)
        if isinstance(raw, str) and re.fullmatch(r"[0-9]+", raw.strip()):
            return int(raw.strip())
        return None
    return raw.strip() or None if isinstance(raw, str) else None


def project_table(root, job, *, write=True):
    from pyproj import Transformer

    resource = job.resource
    bindings = IdentityBindings(
        job.project_uuid, resource.dataset_id + ":" + str(resource.source_id)
    )
    transform = Transformer.from_crs(job.source_epsg, job.target_epsg, always_xy=True)
    objects, evidence, issues, raw_rows = [], [], [], []
    seen = set()
    headers, table_rows = read_table(root / "input" / resource.path, resource)
    if (
        len(set(headers)) != len(headers)
        or not headers
        or not {
            resource.identity_field,
            resource.x_field,
            resource.y_field,
            *resource.mapping.values(),
        }
        <= set(headers)
    ):
        raise SceneError("IMPORT_FAILED", reason="TABLE_COLUMNS_INVALID")
    for index, (row, cells) in enumerate(table_rows):
        if index >= 20000 or None in row:
            raise SceneError("IMPORT_FAILED", reason="TABLE_ROWS_INVALID")
        key = row[resource.identity_field]
        if (
            cells.get(resource.identity_field, {}).get("data_type") in {"f", "e", "b"}
            or not isinstance(key, str)
            or not key.strip()
            or key in seen
        ):
            raise SceneError("IMPORT_FAILED", reason="TABLE_IDENTITY_AMBIGUOUS")
        seen.add(key)
        try:
            if any(
                type(row[field]) is bool
                or cells.get(field, {}).get("data_type") in {"f", "e", "b"}
                for field in (resource.x_field, resource.y_field)
            ):
                raise ValueError("coordinate cell is not a scalar number")
            sx, sy = float(row[resource.x_field]), float(row[resource.y_field])
            x, y = transform.transform(sx, sy, errcheck=True)
            if not all(math.isfinite(v) for v in (sx, sy, x, y)):
                raise ValueError("nonfinite coordinate")
        except (ValueError, TypeError, OverflowError) as exc:
            raise SceneError(
                "IMPORT_FAILED", reason="TABLE_COORDINATES_UNKNOWN"
            ) from exc
        uid = bindings.resolve("TABLE_ROW", key, scope=resource.object_type)
        normalized, ev_ids = {}, []
        for field, column in resource.mapping.items():
            raw = row[column]
            value = normalized_value(raw, field, cells.get(column, {}))
            if field in {"households", "floors", "capacity"} and value is None:
                issues.append(
                    IssueRecord(
                        fw_uuid=bindings.resolve("ISSUE", json.dumps([key, field])),
                        rule_id="TABLE_NUMERIC_VALUE_UNKNOWN",
                        severity="WARNING",
                        object_uuids=[uid],
                        blocks_publication=False,
                        message_key="conversion.table_numeric_value_unknown",
                        field=field,
                        raw_value=raw,
                    )
                )
            normalized[field] = value
            eid = bindings.resolve("EVIDENCE", json.dumps([key, field]))
            ev_ids.append(eid)
            evidence.append(
                EvidenceRecord(
                    fw_uuid=eid,
                    object_uuid=uid,
                    source_uuid=resource.source_id,
                    source_entity_id=key,
                    field_name=field,
                    raw_value=raw,
                    normalized_value=value,
                    grade="SOURCE_STRUCTURED" if value is not None else "UNKNOWN",
                    rule_id="EXPLICIT_TABLE_MAPPING",
                    rule_version=job.config_digest,
                    confirmed=False,
                )
            )
        objects.append(
            EngineeringObject(
                fw_uuid=uid,
                object_type=resource.object_type,
                state="DERIVED",
                code=normalized.get("code"),
                source_identity=bindings.identity(
                    "TABLE_ROW", key, scope=resource.object_type
                ),
                geometry=Geometry(type="Point", coordinates=[x, y]),
                evidence_uuids=ev_ids,
                properties={
                    "source_row_key": key,
                    "raw_fields": row,
                    "normalized_fields": normalized,
                    "source_cells": cells,
                    "source_geometry": {
                        "coordinates": [sx, sy],
                        "crs": f"EPSG:{job.source_epsg}",
                    },
                },
            )
        )
        raw_rows.append({"source_row_key": key, "fields": row, "source_cells": cells})
    losses = [
        "CAD_AUDIT_NOT_APPLICABLE",
        "TABLE_POINT_MAPPING_ONLY",
        "ENGINEERING_RULES_NOT_CERTIFIED",
        "SOURCE_FIELD_MEANINGS_NOT_HUMAN_CONFIRMED",
    ]
    if issues:
        losses.append("TABLE_NUMERIC_VALUES_UNKNOWN")
    source = SourceRecord(
        source_uuid=resource.source_id,
        identity=bindings.identity("SOURCE", str(resource.source_id)),
        sha256=job.source_sha256,
        license=resource.license,
        captured_at=resource.captured_at,
        source_crs=f"EPSG:{job.source_epsg}",
        project_crs=f"EPSG:{job.target_epsg}",
        object_count=len(objects),
        confirmed=False,
        transformation="EXPLICIT_CSV_MAPPING",
        field_mapping=resource.mapping,
    )
    manifest = SceneManifest(
        project_uuid=job.project_uuid,
        scene_uuid=job.scene_uuid,
        versions=VersionSet(
            ruleset=job.config_digest,
            source_profile=job.config_digest,
            producer=job.engine_digest,
        ),
        sample_kind=job.sample_kind,
        project_crs=source.project_crs,
        crs_confirmed=True,
        input_role=resource.input_role,
        package_scope="CONVERSION_PREVIEW",
        sources=[source],
        missing_items=losses,
    )
    snapshot = ReadSnapshot(
        package=EngineeringPackage(
            manifest=manifest, objects=objects, evidence=evidence, issues=issues
        ),
        cad_audit=CadAuditData(
            audit_status="UNVERIFIABLE",
            losses=losses,
            physical_partition_confirmed=False,
        ),
        mapping_status="UNVERIFIABLE",
        project_validation=ValidationSummary(
            status="UNVERIFIABLE", issue_uuids=[x.fw_uuid for x in issues]
        ),
        project_missing_items=losses,
        design_missing_items=losses,
        source_binding={
            "source_sha256": job.source_sha256,
            "config_digest": job.config_digest,
            "engine_digest": job.engine_digest,
        },
    )
    if not write:
        return snapshot
    native = root / "native"
    native.mkdir()
    (native / "table_rows.json").write_text(
        json.dumps(raw_rows, ensure_ascii=False), encoding="utf-8"
    )
    (native / "conversion_manifest.json").write_text(
        json.dumps(
            {
                "conversion_kind": resource.kind,
                "mapping": resource.mapping,
                "source_sha256": job.source_sha256,
                "source_epsg": job.source_epsg,
                "target_epsg": job.target_epsg,
                "rows": len(raw_rows),
                "publication_status": "STAGING",
            }
        ),
        encoding="utf-8",
    )
    return snapshot
