"""Read frozen eight-layer conversion evidence; never rerun or approve CAD."""

import json
import shutil
import tempfile
from pathlib import Path

from cad2gis.commands.models import ValidationSummary
from cad2gis.commands.payloads import CadAuditData
from cad2gis.commands.real import ReadSnapshot, SnapshotError
from cad2gis.scene.models import (
    EIGHT_LAYERS,
    EngineeringObject,
    EngineeringPackage,
    EvidenceRecord,
    IssueRecord,
    SceneManifest,
    SourceRecord,
    TopologyRelation,
    VersionSet,
)

from .survey import _sha, geometry_record, json_value


def read_frozen_conversion_snapshot(
    manifest_path,
    bindings,
    *,
    resource_root,
    sample_kind,
    input_role,
    crs_confirmed=False,
    scratch_root=None,
):
    import pyogrio
    from pyogrio.errors import DataLayerError, DataSourceError
    from pyproj import CRS

    from cad2gis.design.input_package import DesignInputError, load_design_input
    from cad2gis.network_postprocessor import NON_PHYSICAL_ROLES
    from cad2gis.scene.importers import require_static_database
    from cad2gis.scene.package import _json, _read_json
    from cad2gis.scene.service import SceneError

    try:
        if input_role != "EXISTING_NETWORK_REVIEW" or sample_kind not in {
            "REAL",
            "SYNTHETIC_TEST",
        }:
            raise SnapshotError(
                "INVALID_REQUEST", reason="CONVERSION_REVIEW_ROLE_REQUIRED"
            )
        root = Path(resource_root).resolve(strict=True)
        path = Path(manifest_path)
        if path.is_symlink() or not path.resolve(strict=True).is_relative_to(root):
            raise SnapshotError("INVALID_REQUEST", reason="CONVERSION_REFERENCE_UNSAFE")
        before = _sha(path)
        raw = _read_json(path)
        originals = {}
        for record in raw["files"]:
            relative = Path(record["path"])
            if (
                relative.anchor
                or ".." in relative.parts
                or "\\" in record["path"]
                or ":" in record["path"]
                or any(
                    x.casefold() in {"hidden_truth", "ground_truth"}
                    for x in relative.parts
                )
            ):
                raise SnapshotError(
                    "INVALID_REQUEST", reason="CONVERSION_REFERENCE_UNSAFE"
                )
            original = root / relative
            current = original
            while current != root:
                if current.is_symlink():
                    raise SnapshotError(
                        "INVALID_REQUEST", reason="CONVERSION_REFERENCE_UNSAFE"
                    )
                current = current.parent
            if not original.resolve(strict=True).is_relative_to(root):
                raise SnapshotError(
                    "INVALID_REQUEST", reason="CONVERSION_REFERENCE_UNSAFE"
                )
            require_static_database(original)
            if _sha(original).upper() != record["sha256"].upper() or (
                record.get("size_bytes") is not None
                and original.stat().st_size != record["size_bytes"]
            ):
                raise SnapshotError(
                    "INVALID_REQUEST", reason="CONVERSION_SOURCE_HASH_MISMATCH"
                )
            if record["role"] in originals:
                raise SnapshotError(
                    "INVALID_REQUEST", reason="CONVERSION_FILE_ROLE_AMBIGUOUS"
                )
            originals[record["role"]] = (record, original)
        if not {"GPKG", "AUDIT_GPKG", "REPORT"} <= originals.keys():
            raise SnapshotError(
                "CAPABILITY_UNAVAILABLE", reason="RICH_CONVERSION_EVIDENCE_REQUIRED"
            )
        if scratch_root is not None:
            scratch_root = Path(scratch_root)
            if scratch_root.is_symlink():
                raise SnapshotError(
                    "INVALID_REQUEST", reason="CONVERSION_SCRATCH_UNSAFE"
                )
            scratch_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix="fw-conversion-read-", dir=scratch_root
        ) as temporary:
            copied = Path(temporary)
            for record, original in originals.values():
                target = copied / record["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, target)
                if _sha(target).upper() != record["sha256"].upper():
                    raise SnapshotError(
                        "VERSION_CONFLICT", reason="CONVERSION_CHANGED_DURING_COPY"
                    )
            _json(copied / "input_manifest.json", raw)
            native = load_design_input(copied / "input_manifest.json")
            audit_path = copied / originals["AUDIT_GPKG"][0]["path"]
            report = _read_json(copied / originals["REPORT"][0]["path"])
            if {str(x[0]) for x in pyogrio.list_layers(audit_path)} != set(
                EIGHT_LAYERS
            ):
                raise SnapshotError(
                    "INVALID_REQUEST", reason="CONVERSION_AUDIT_LAYERS_INVALID"
                )
            audit_frames = {
                layer: pyogrio.read_dataframe(audit_path, layer=layer)
                for layer in EIGHT_LAYERS
            }
            output_crs = native.manifest.output_crs
            if crs_confirmed and not output_crs:
                raise SnapshotError("CRS_REQUIRED")
            for layer, frame in audit_frames.items():
                if len(frame) and (
                    frame.crs is None
                    or not output_crs
                    or not frame.crs.equals(CRS.from_user_input(output_crs))
                ):
                    raise SnapshotError(
                        "CRS_REQUIRED", reason="CONVERSION_AUDIT_CRS_MISMATCH"
                    )
            sources = []
            for role, (record, original) in sorted(originals.items()):
                sources.append(
                    SourceRecord(
                        source_uuid=bindings.resolve("SOURCE", role),
                        identity=bindings.identity("SOURCE", role),
                        sha256=record["sha256"].lower(),
                        license="NOT_RECORDED",
                        captured_at="NOT_RECORDED",
                        source_crs=output_crs
                        if role in {"GPKG", "AUDIT_GPKG"}
                        else None,
                        project_crs=output_crs,
                        query="artifact-role:" + role,
                        object_count=sum(len(x) for x in native.layers.values())
                        if role == "GPKG"
                        else sum(len(x) for x in audit_frames.values())
                        if role == "AUDIT_GPKG"
                        else 0,
                        confirmed=False,
                        artifact_role=role,
                        source_name=original.name,
                        declared_source_crs=raw.get("source_crs")
                        if role == "SOURCE_DWG"
                        else None,
                    )
                )
            losses = {
                "DWG_DXF_FIDELITY_NOT_EVALUATED",
                "ENGINEERING_RULES_NOT_EVALUATED",
                "PHYSICAL_PARTITION_NOT_HUMAN_CONFIRMED",
            }
            for field, label in (
                ("converter_version", "CONVERTER_VERSION_NOT_RECORDED"),
                ("direction_evidence_ref", "DIRECTION_EVIDENCE_NOT_RECORDED"),
                ("geometry_history_ref", "GEOMETRY_HISTORY_NOT_RECORDED"),
            ):
                if not raw.get(field) or "NOT_RECORDED" in str(raw[field]):
                    losses.add(label)
            if not raw.get("design_profile_digest"):
                losses.add("DESIGN_PROFILE_DIGEST_NOT_RECORDED")
            for kind, count in (
                report.get("entity_inventory", {}).get("unsupported", {}).items()
            ):
                if count:
                    losses.add(f"UNSUPPORTED_ENTITY:{kind}:{count}")
            objects, evidence, issues, quarantine = [], [], [], []
            code_ids = {}
            audit_source = bindings.resolve("SOURCE", "AUDIT_GPKG")

            def issue(rule, *, target=None, detail=None, blocking=False):
                key = json.dumps(
                    [rule, str(target) if target else None, detail],
                    ensure_ascii=False,
                    sort_keys=True,
                )
                issues.append(
                    IssueRecord(
                        fw_uuid=bindings.resolve("ISSUE", key),
                        rule_id=rule,
                        severity="BLOCKER" if blocking else "WARNING",
                        object_uuids=[target] if target else [],
                        blocks_publication=blocking,
                        message_key="conversion." + rule.lower(),
                        native_detail=detail,
                    )
                )

            for layer in EIGHT_LAYERS:
                audit = audit_frames[layer]
                formal = native.layers[layer]
                if len(audit) != len(formal) or (
                    len(audit) and ("HANDLE" not in audit or "CODE" not in audit)
                ):
                    raise SnapshotError(
                        "INVALID_REQUEST",
                        reason="CONVERSION_AUDIT_IDENTITY_UNAVAILABLE",
                    )
                audit_by_code = {}
                audit_geometry = {}
                handles = set()
                for _, row in audit.iterrows():
                    props = {
                        str(k): json_value(v)
                        for k, v in row.items()
                        if k != audit.geometry.name
                    }
                    code, handle = props.get("CODE"), props.get("HANDLE")
                    if (
                        not isinstance(handle, str)
                        or not handle.strip()
                        or handle in handles
                        or not isinstance(code, str)
                        or not code.strip()
                        or code in audit_by_code
                    ):
                        raise SnapshotError(
                            "INVALID_REQUEST",
                            reason="CONVERSION_AUDIT_IDENTITY_AMBIGUOUS",
                        )
                    handles.add(handle)
                    audit_by_code[code] = props
                    audit_geometry[code] = row.geometry
                for _, row in formal.iterrows():
                    props = {
                        str(k): json_value(v)
                        for k, v in row.items()
                        if k != formal.geometry.name
                    }
                    native_props = audit_by_code.get(props.get("CODE"))
                    if native_props is None:
                        raise SnapshotError(
                            "INVALID_REQUEST", reason="CONVERSION_AUDIT_LINK_MISSING"
                        )
                    handle = native_props["HANDLE"]
                    attrs = native_props.get("BLOCK_ATTRS") or "{}"
                    attrs = json.loads(attrs) if isinstance(attrs, str) else attrs
                    role = str(
                        attrs.get("layout_role")
                        or native_props.get("LAYOUT_ROLE")
                        or ""
                    ).upper()
                    if role in NON_PHYSICAL_ROLES:
                        quarantine.append(
                            {
                                "layer": layer,
                                "handle": handle,
                                "role": role,
                                "properties": native_props,
                                "geometry": geometry_record(row.geometry).to_record()
                                if geometry_record(row.geometry)
                                else None,
                            }
                        )
                        losses.add(f"NON_PHYSICAL_BUSINESS_RECORD:{layer}:{handle}")
                        issue(
                            "NON_PHYSICAL_BUSINESS_RECORD",
                            detail={"layer": layer, "handle": handle, "role": role},
                            blocking=True,
                        )
                        continue
                    uid = bindings.resolve(layer, handle)
                    source_geometry = audit_geometry[props["CODE"]]
                    if source_geometry is None or not source_geometry.equals(
                        row.geometry
                    ):
                        issue(
                            "AUDIT_FORMAL_GEOMETRY_MISMATCH",
                            target=uid,
                            detail={"layer": layer, "handle": handle},
                            blocking=True,
                        )
                    ev_ids = []
                    history = native_props.get("FIELD_EVIDENCE_JSON")
                    if history:
                        history = (
                            json.loads(history) if isinstance(history, str) else history
                        )
                        if not isinstance(history, list):
                            raise SnapshotError(
                                "INVALID_REQUEST",
                                reason="CONVERSION_FIELD_EVIDENCE_INVALID",
                            )
                        current_fields = {}
                        for item in history:
                            if item.get("decision_status") == "ACCEPTED":
                                field = item["field"]
                                if field in current_fields:
                                    raise SnapshotError(
                                        "INVALID_REQUEST",
                                        reason="CONVERSION_FIELD_EVIDENCE_AMBIGUOUS",
                                    )
                                current_fields[field] = item
                        for field, item in sorted(current_fields.items()):
                            ev_id = bindings.resolve(
                                "EVIDENCE", json.dumps([layer, handle, field])
                            )
                            ev_ids.append(ev_id)
                            value = item.get("value")
                            evidence.append(
                                EvidenceRecord(
                                    fw_uuid=ev_id,
                                    object_uuid=uid,
                                    source_uuid=audit_source,
                                    source_entity_id=handle,
                                    field_name=field,
                                    raw_value=item.get("raw_value"),
                                    normalized_value=value,
                                    grade=item.get("evidence_level") or "UNKNOWN",
                                    confidence=item.get("confidence"),
                                    rule_id=item.get("rule_id") or "NOT_RECORDED",
                                    rule_version=native.manifest.rule_version,
                                    confirmed=False,
                                    native_evidence=item,
                                )
                            )
                            if field in props and props[field] != value:
                                issue(
                                    "FIELD_EVIDENCE_VALUE_CONFLICT",
                                    target=uid,
                                    detail={"field": field},
                                    blocking=True,
                                )
                    else:
                        losses.add("FIELD_EVIDENCE_NOT_RECORDED")
                    geometry = geometry_record(row.geometry)
                    if geometry is None:
                        raise SnapshotError(
                            "INVALID_REQUEST", reason="CONVERSION_GEOMETRY_MISSING"
                        )
                    objects.append(
                        EngineeringObject(
                            fw_uuid=uid,
                            object_type=layer,
                            state="DERIVED",
                            code=props.get("CODE"),
                            source_identity=bindings.identity(layer, handle),
                            geometry=geometry,
                            evidence_uuids=ev_ids,
                            properties={
                                "formal_properties": props,
                                "audit_properties": native_props,
                                "audit_geometry": geometry_record(
                                    source_geometry
                                ).to_record()
                                if geometry_record(source_geometry)
                                else None,
                                "source_handle": handle,
                            },
                        )
                    )
                    code_ids[layer, props.get("CODE")] = uid
            for item in native.issues:
                detail = {
                    "layer": item.layer,
                    "object_reference": item.object_reference,
                    "evidence_reference": item.evidence_reference,
                    "context": dict(item.context),
                }
                target = code_ids.get((item.layer, item.object_reference))
                issue(
                    item.code,
                    target=target,
                    detail=detail,
                    blocking=item.severity in {"ERROR", "BLOCKING", "BLOCKER"},
                )
            for finding in report.get("findings", []):
                if finding.get("severity") in {"ERROR", "BLOCKER"}:
                    issue("CONVERTER_REPORTED_ERROR", detail=finding, blocking=True)
            relations = []
            for item in native.relations:
                left = code_ids.get((item.source_layer, item.source_code))
                right = code_ids.get((item.target_layer, item.target_object_code))
                if left is None or right is None:
                    continue
                relation_id = bindings.resolve(
                    "RELATION",
                    json.dumps(
                        [item.rule_id, str(left), str(right), item.target_field]
                    ),
                )
                relations.append(
                    TopologyRelation(
                        fw_uuid=relation_id,
                        from_uuid=left,
                        to_uuid=right,
                        relation_type=item.relation_type,
                        state="DERIVED",
                        native_confirmation=item.confirmation_status,
                        native_resolution=item.resolution_status,
                        rule_version=item.rule_version,
                    )
                )
            # Native diagnostics may repeat the same classification/context.
            issues = list({x.fw_uuid: x for x in issues}.values())
            blockers = sum(x.blocks_publication for x in issues)
            status = "FAIL" if blockers else "UNVERIFIABLE"
            package = EngineeringPackage(
                manifest=SceneManifest(
                    project_uuid=bindings.project_uuid,
                    scene_uuid=bindings.resolve("SCENE", "conversion-review"),
                    versions=VersionSet(
                        ruleset=native.manifest.rule_version,
                        producer="FiberWeave-Conversion-Read-1.0",
                        source_profile=native.manifest.project_profile,
                    ),
                    sample_kind=sample_kind,
                    project_crs=output_crs,
                    crs_confirmed=crs_confirmed,
                    sources=sources,
                    missing_items=sorted(losses),
                    input_role=input_role,
                    scope="CONVERSION_REVIEW",
                    quarantined_records=quarantine,
                    conversion_audit={
                        "checked": [
                            "BUNDLE_HASHES",
                            "EIGHT_LAYERS",
                            "AUDIT_HANDLE_LINK",
                        ],
                        "not_checked": ["DWG_DXF_FIDELITY", "ENGINEERING_APPROVAL"],
                    },
                ),
                objects=sorted(objects, key=lambda x: str(x.fw_uuid)),
                evidence=sorted(evidence, key=lambda x: str(x.fw_uuid)),
                issues=sorted(issues, key=lambda x: str(x.fw_uuid)),
                topology=relations,
            )
            snapshot = ReadSnapshot(
                package=package,
                cad_audit=CadAuditData(
                    audit_status=status,
                    losses=sorted(losses),
                    physical_partition_confirmed=False,
                ),
                mapping_status=status,
                project_validation=ValidationSummary(
                    status=status,
                    blocking_count=blockers,
                    issue_uuids=[x.fw_uuid for x in issues],
                ),
                design_validation=ValidationSummary(
                    status=status,
                    blocking_count=blockers,
                    issue_uuids=[x.fw_uuid for x in issues],
                ),
                project_missing_items=sorted(losses),
                design_missing_items=sorted(losses),
                source_binding={
                    "kind": "FROZEN_CONVERSION_REVIEW",
                    "manifest_sha256": before,
                    "native_manifest": raw,
                    "native_report": report,
                },
            )
        if before != _sha(path) or any(
            _sha(original).upper() != record["sha256"].upper()
            for record, original in originals.values()
        ):
            raise SnapshotError(
                "VERSION_CONFLICT", reason="CONVERSION_CHANGED_DURING_READ"
            )
        return snapshot
    except SnapshotError:
        raise
    except SceneError as exc:
        raise SnapshotError(exc.code, **exc.details) from exc
    except DesignInputError as exc:
        raise SnapshotError("INVALID_REQUEST", native_code=exc.code) from exc
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        DataLayerError,
        DataSourceError,
    ) as exc:
        raise SnapshotError(
            "INVALID_REQUEST", reason="CONVERSION_INPUT_INVALID"
        ) from exc
