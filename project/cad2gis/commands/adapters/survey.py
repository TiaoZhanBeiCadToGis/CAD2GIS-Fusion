"""Project a verified PUBLIC survey package into G0 without reading GT.

GeoPackage FIDs supply source identity within the explicitly assigned dataset.
Copies retain identity, while replacing/reordering source feature IDs requires
an explicit identity migration. CODE and paths are never the identity key.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Literal

from cad2gis.scene.models import (
    EIGHT_LAYERS,
    EngineeringObject,
    EngineeringPackage,
    EvidenceRecord,
    Geometry,
    IssueRecord,
    SceneManifest,
    SourceRecord,
    VersionSet,
)

from ..bindings import IdentityBindings
from ..models import ValidationSummary
from ..real import ReadSnapshot, SnapshotError


def json_value(value):
    """Normalize scalar GIS nulls/dates without inventing business values."""
    if value is None:
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, bytes):
        return {"binary_hex": value.hex()}
    # Pandas NA/NaT have no JSON representation; preserve explicit unknown.
    if str(value) in {"<NA>", "NaT"}:
        return None
    raise ValueError("unsupported GIS attribute value")


def geometry_record(value):
    if value is None or value.is_empty:
        return None
    return Geometry.model_validate(json.loads(json.dumps(value.__geo_interface__)))


def _sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def reject_hidden_assignment(layer, properties):
    """Check aliases without rewriting source column names or their values."""
    if layer == "IMB" and any(
        str(key).strip().upper() == "BPE_CODE"
        and value is not None
        and bool(str(value).strip())
        for key, value in properties.items()
    ):
        raise SnapshotError("INVALID_REQUEST", reason="PUBLIC_TRUTH_LEAKAGE")


def read_public_survey_snapshot(
    input_manifest: str | Path,
    bindings: IdentityBindings,
    *,
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"],
    ruleset_version: str,
    crs_confirmed: bool = False,
    source_license: str = "NOT_RECORDED",
) -> ReadSnapshot:
    import pyogrio
    from pyogrio.errors import DataLayerError, DataSourceError

    from cad2gis.survey_scenarios.models import ScenarioError
    from cad2gis.survey_scenarios.writers import load_public_survey_input

    path = Path(input_manifest)
    try:
        before = path.read_bytes()
        public = load_public_survey_input(path)
        if not re.fullmatch(
            r"1\.[0-9]+", str(public.manifest.get("schema_version", ""))
        ):
            raise SnapshotError("VERSION_CONFLICT", reason="PUBLIC_SCHEMA_UNSUPPORTED")
        records = public.manifest["files"]
        gis_record = next(x for x in records if x["role"] == "PUBLIC_GIS")
        gis_path = path.parent / gis_record["path"]
        available = {str(name) for name, _ in pyogrio.list_layers(gis_path)}
        layers = {
            name: pyogrio.read_dataframe(gis_path, layer=name, fid_as_index=True)
            for name in EIGHT_LAYERS
            if name in available
        }
        if not public.scenario_id.strip() or not public.profile_id.strip():
            raise SnapshotError("INVALID_REQUEST", reason="PUBLIC_SCOPE_MISSING")
        for name, frame in layers.items():
            for _, row in frame.iterrows():
                reject_hidden_assignment(
                    name,
                    {
                        key: json_value(value)
                        for key, value in row.items()
                        if key != frame.geometry.name
                    },
                )
        crs_values = {
            frame.crs.to_string()
            for frame in layers.values()
            if not frame.empty and frame.crs is not None
        }
        if len(crs_values) > 1:
            raise SnapshotError("CRS_REQUIRED", reason="MIXED_SOURCE_CRS")
        crs = next(iter(crs_values), None)
        if crs_confirmed and (
            crs is None
            or any(frame.crs is None for frame in layers.values() if not frame.empty)
        ):
            raise SnapshotError("CRS_REQUIRED")
        transformations = []
        for record in records:
            if record["role"] == "PUBLIC_TRANSFORMATIONS":
                transformations = json.loads(
                    (path.parent / record["path"]).read_text(encoding="utf-8")
                )
        assumed = {
            (x["layer"], x["object_code"])
            for x in transformations
            if "TEST_ASSUMPTION" in x.get("operation", "")
        }
        objects = []
        by_code = {}
        for layer, frame in layers.items():
            codes = [json_value(x) for x in frame.get("CODE", [])]
            if any(count > 1 for code, count in Counter(codes).items() if code):
                raise SnapshotError(
                    "INVALID_REQUEST", reason="DUPLICATE_SOURCE_CODE", layer=layer
                )
            for fid, row in frame.iterrows():
                properties = {
                    str(k): json_value(v)
                    for k, v in row.items()
                    if k != frame.geometry.name
                }
                code = properties.get("CODE")
                if code is not None and not isinstance(code, str):
                    raise SnapshotError(
                        "INVALID_REQUEST", reason="SOURCE_CODE_NOT_TEXT", layer=layer
                    )
                is_assumed = (layer, code) in assumed
                properties["input_role"] = (
                    "TEST_ASSUMPTION" if is_assumed else "PUBLIC_SOURCE"
                )
                native_id = f"fid:{fid}"
                obj = EngineeringObject(
                    fw_uuid=bindings.resolve(layer, native_id),
                    object_type=layer,
                    state="UNKNOWN" if is_assumed else "FACT",
                    code=code,
                    source_identity=bindings.identity(layer, native_id),
                    geometry=geometry_record(row.geometry),
                    properties=properties,
                )
                objects.append(obj)
                if code:
                    by_code[(layer, code)] = obj
        sources = [
            SourceRecord(
                source_uuid=bindings.resolve("source", x["role"]),
                identity=bindings.identity("source", x["role"]),
                sha256=str(x["sha256"]).lower(),
                license=source_license,
                captured_at="NOT_RECORDED",
                source_crs=crs,
                project_crs=crs,
                query=x["role"],
                object_count=len(objects) if x["role"] == "PUBLIC_GIS" else 0,
                transformation="PUBLIC_INPUT_PROJECTION",
                confirmed=False,
            )
            for x in records
        ]
        evidence_source = bindings.resolve("source", "PUBLIC_EVIDENCE")
        evidence = []
        for index, item in enumerate(public.evidence):
            obj = by_code.get((item.layer, item.object_code))
            if obj is None or item.visibility != "PUBLIC":
                continue
            raw = obj.properties.get(item.field)
            ev = EvidenceRecord(
                fw_uuid=bindings.resolve("evidence", str(index)),
                object_uuid=obj.fw_uuid,
                source_uuid=evidence_source,
                source_entity_id=f"{item.layer}:{item.object_code}",
                field_name=item.field,
                raw_value=raw,
                normalized_value=raw,
                grade="SOURCE_STRUCTURED"
                if item.status.value == "SOURCE"
                else "UNKNOWN",
                confidence=None,
                rule_id=item.rule_id,
                rule_version=ruleset_version,
                confirmed=False,
                legacy_status=item.status.value,
                source_ref=item.source_ref,
            )
            evidence.append(ev)
            obj.evidence_uuids.append(ev.fw_uuid)
        missing = ["ENGINEERING_RULES_NOT_EVALUATED"]
        if assumed:
            missing.append("RESOURCE_ASSUMPTIONS_UNCONFIRMED")
        if not crs_confirmed:
            missing.append("CRS_UNCONFIRMED")
        issues = []
        if not any(x.object_type == "SITE" for x in objects):
            issues.append(
                IssueRecord(
                    fw_uuid=bindings.resolve("issue", "ROOT_NODE_MISSING"),
                    rule_id="ROOT_NODE_MISSING",
                    severity="BLOCKER",
                    blocks_publication=True,
                    message_key="issue.root_node_missing",
                )
            )
            missing.append("ROOT_NODE_MISSING")
        manifest = SceneManifest(
            project_uuid=bindings.project_uuid,
            scene_uuid=bindings.resolve("scene", public.scenario_id),
            sample_kind=sample_kind,
            project_crs=crs,
            crs_confirmed=crs_confirmed,
            versions=VersionSet(
                ruleset=ruleset_version,
                producer="FiberWeave-G1-1.0",
                source_profile=public.profile_id,
            ),
            sources=sources,
            missing_items=missing,
            capabilities={
                "project.read": "READ",
                "objects.read": "READ",
                "issues.read": "READ",
                "scene.audit": "READ",
                "design.read": "READ",
                "validation.read": "READ",
            },
            input_role="PUBLIC_RESEARCH_INPUT",
            legacy_scenario_id=public.scenario_id,
        )
        package = EngineeringPackage(
            manifest=manifest, objects=objects, evidence=evidence, issues=issues
        )
        # Recheck after GIS/evidence reads to avoid combining different versions.
        if path.read_bytes() != before or any(
            _sha(path.parent / x["path"]) != str(x["sha256"]).lower() for x in records
        ):
            raise SnapshotError("VERSION_CONFLICT", reason="SOURCE_CHANGED_DURING_READ")
        return ReadSnapshot(
            package=package,
            project_validation=ValidationSummary(status="PASS"),
            design_validation=ValidationSummary(
                status="FAIL" if issues else "UNVERIFIABLE",
                blocking_count=len(issues),
                issue_uuids=[x.fw_uuid for x in issues],
            ),
            project_missing_items=[] if crs_confirmed else ["CRS_UNCONFIRMED"],
            design_missing_items=missing,
            source_binding={
                "public_manifest_sha256": hashlib.sha256(before).hexdigest(),
                "semantic_digest": public.semantic_digest,
            },
        )
    except SnapshotError:
        raise
    except ScenarioError as exc:
        raise SnapshotError("INVALID_REQUEST", reason=exc.code) from exc
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        StopIteration,
        DataLayerError,
        DataSourceError,
    ) as exc:
        raise SnapshotError("INVALID_REQUEST", reason="PUBLIC_INPUT_INVALID") from exc
