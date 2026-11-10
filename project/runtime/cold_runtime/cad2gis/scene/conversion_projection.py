"""Detached evidence projection and actual eight-layer GIS readback."""

import json
import math
from pathlib import Path

from cad2gis.commands.adapters.survey import geometry_record, json_value
from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.payloads import CadAuditData
from cad2gis.commands.real import ReadSnapshot

from .models import (
    EIGHT_LAYERS,
    EngineeringObject,
    EngineeringPackage,
    EvidenceRecord,
    IssueRecord,
    SceneManifest,
    SourceRecord,
    VersionSet,
    fingerprint,
)
from .service import SceneError


def native_json(value):
    if isinstance(value, dict):
        return {str(k): native_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [native_json(x) for x in value]
    return json_value(value)


def cad_field_evidence(properties, layer, handle, bindings, job):
    """Derive the complete detached ledger from preserved native field decisions."""
    history = properties.get("FIELD_EVIDENCE_JSON")
    if not history:
        return []
    history = json.loads(history) if isinstance(history, str) else history
    if not isinstance(history, list) or any(not isinstance(x, dict) for x in history):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_EVIDENCE_INVALID")
    current = {}
    for item in history:
        if item.get("decision_status") == "ACCEPTED":
            if item["field"] in current:
                raise SceneError(
                    "IMPORT_FAILED", reason="CONVERSION_EVIDENCE_AMBIGUOUS"
                )
            current[item["field"]] = item
    return [
        EvidenceRecord(
            fw_uuid=bindings.resolve("EVIDENCE", json.dumps([layer, handle, field])),
            object_uuid=bindings.resolve(layer, handle),
            source_uuid=job.resource.source_id,
            source_entity_id=handle,
            field_name=field,
            raw_value=item.get("raw_value"),
            normalized_value=item.get("value"),
            grade=item.get("evidence_level") or "UNKNOWN",
            confidence=item.get("confidence"),
            rule_id=item.get("rule_id") or "NOT_RECORDED",
            rule_version=job.config_digest,
            confirmed=False,
            native_evidence=item,
        )
        for field, item in sorted(current.items())
    ]


def conversion_issue(bindings, rule, handle, *, blocking=False, detail=None):
    return IssueRecord(
        fw_uuid=bindings.resolve(
            "ISSUE", json.dumps([rule, handle, detail], sort_keys=True)
        ),
        rule_id=rule,
        severity="BLOCKER" if blocking else "WARNING",
        blocks_publication=blocking,
        object_uuids=[],
        message_key="conversion." + rule.lower(),
        native_detail=detail,
    )


def project_conversion(ctx, request):
    from cad2gis.network_postprocessor import (
        BUSINESS_LAYER_BY_CODE,
        NON_PHYSICAL_ROLES,
        clean_business_features,
    )

    bindings = IdentityBindings(
        request.project_uuid,
        request.resource.dataset_id + ":" + str(request.resource.source_id),
    )
    source_id = request.resource.source_id
    geodata = (ctx.stats.get("crs_detection") or {}).get("embedded_geodata") or {}
    local_grid = bool(geodata.get("requires_local_grid_transform"))
    grid_transform = ctx.stats.get("geodata_transform")
    if local_grid:
        matrix = (grid_transform or {}).get("matrix")
        if (
            not (grid_transform or {}).get("applied")
            or not isinstance(matrix, list)
            or len(matrix) != 6
            or not all(type(x) in {int, float} and math.isfinite(x) for x in matrix)
            or matrix[0] * matrix[3] - matrix[1] * matrix[2] == 0
            or grid_transform.get("source_epsg") != ctx.source_epsg
        ):
            raise SceneError("CRS_REQUIRED", reason="LOCAL_GRID_TRANSFORM_NOT_VERIFIED")
    objects, evidence, issues, quarantined = [], [], [], []
    losses = {
        "DWG_DXF_FIDELITY_NOT_EVALUATED",
        "ENGINEERING_RULES_NOT_CERTIFIED",
        "PHYSICAL_PARTITION_NOT_HUMAN_CONFIRMED",
        "TOPOLOGY_RELATIONS_NOT_NORMALIZED",
    }
    if Path(request.resource.path).suffix.casefold() == ".dwg":
        losses.add("EXTERNAL_CONVERTER_VERSION_NOT_RECORDED")
    source_name = Path(request.resource.path).name

    def properties(feature):
        value = native_json(feature.to_geojson_properties())
        value["SOURCE_FILE"] = source_name
        return value

    def issue(rule, handle, *, blocking=False, detail=None):
        issues.append(
            conversion_issue(bindings, rule, handle, blocking=blocking, detail=detail)
        )

    seen = set()
    for feature in clean_business_features(ctx.gis_features):
        layer = (
            BUSINESS_LAYER_BY_CODE.get(feature.standard_code) or feature.layer.upper()
        )
        props = properties(feature)
        attrs = json.loads(feature.block_attrs_json or "{}")
        role = str(attrs.get("layout_role") or props.get("LAYOUT_ROLE") or "").upper()
        if layer not in EIGHT_LAYERS or role in NON_PHYSICAL_ROLES:
            quarantined.append(
                {
                    "handle": feature.handle,
                    "role": role,
                    "properties": props,
                    "geometry": geometry_record(feature.geometry).to_record()
                    if geometry_record(feature.geometry)
                    else None,
                }
            )
            losses.add("NON_PHYSICAL_BUSINESS_RECORD")
            issue(
                "NON_PHYSICAL_BUSINESS_RECORD",
                feature.handle,
                blocking=True,
                detail={"role": role},
            )
            continue
        key = (layer, feature.handle)
        if not feature.handle or key in seen:
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_HANDLE_AMBIGUOUS")
        seen.add(key)
        uid = bindings.resolve(layer, feature.handle)
        geom = geometry_record(feature.geometry)
        if geom is None:
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_GEOMETRY_MISSING")
        field_evidence = cad_field_evidence(
            props, layer, feature.handle, bindings, request
        )
        evidence.extend(field_evidence)
        ev_ids = [x.fw_uuid for x in field_evidence]
        if not props.get("FIELD_EVIDENCE_JSON"):
            losses.add("FIELD_EVIDENCE_NOT_RECORDED")
        if not props.get("CODE"):
            issue("BUSINESS_CODE_UNKNOWN", feature.handle)
        objects.append(
            EngineeringObject(
                fw_uuid=uid,
                object_type=layer,
                state="DERIVED",
                code=props.get("CODE") or None,
                source_identity=bindings.identity(layer, feature.handle),
                geometry=geom,
                evidence_uuids=ev_ids,
                properties={
                    "source_handle": feature.handle,
                    "native_properties": props,
                },
            )
        )
    # Nonbusiness entities and source text remain in the native bundle and source inventory.
    for item in ctx.stats.get("validation_items", []):
        issue(
            item.get("rule_id") or "CONVERTER_FINDING",
            item.get("handle"),
            blocking=item.get("severity") in {"ERROR", "BLOCKER"},
            detail=native_json(item),
        )
    for kind, count in (
        ctx.stats.get("entity_inventory", {}).get("unsupported", {}).items()
    ):
        if count:
            losses.add(f"UNSUPPORTED_ENTITY:{kind}:{count}")
    source = SourceRecord(
        source_uuid=source_id,
        identity=bindings.identity("SOURCE", str(source_id)),
        sha256=request.source_sha256,
        license=request.resource.license,
        captured_at=request.resource.captured_at,
        source_crs=None if local_grid else f"EPSG:{ctx.source_epsg}",
        project_crs=f"EPSG:{ctx.target_epsg or ctx.source_epsg}",
        confirmed=False,
        object_count=len(objects),
        transformation="CAD_PIPELINE_DERIVED",
        declared_crs=f"EPSG:{ctx.source_epsg}",
        coordinate_space="LOCAL_GRID" if local_grid else "DECLARED_SOURCE_CRS",
        embedded_geodata=native_json(geodata),
        geodata_transform=native_json(grid_transform),
    )
    objects.sort(key=lambda x: str(x.fw_uuid))
    evidence.sort(key=lambda x: str(x.fw_uuid))
    issues.sort(key=lambda x: str(x.fw_uuid))
    quarantined.sort(key=fingerprint)
    blocking = sum(x.blocks_publication for x in issues)
    from cad2gis.commands.models import ValidationSummary

    validation = ValidationSummary(
        status="FAIL" if blocking else "UNVERIFIABLE",
        blocking_count=blocking,
        issue_uuids=[x.fw_uuid for x in issues],
    )
    manifest = SceneManifest(
        project_uuid=request.project_uuid,
        scene_uuid=request.scene_uuid,
        versions=VersionSet(
            ruleset=request.config_digest,
            producer=request.engine_digest,
            source_profile=request.config_digest,
        ),
        sample_kind=request.sample_kind,
        project_crs=source.project_crs,
        crs_confirmed=True,
        sources=[source],
        input_role=request.resource.input_role,
        package_scope="CONVERSION_PREVIEW",
        missing_items=sorted(losses),
        quarantine=quarantined,
    )
    return ReadSnapshot(
        package=EngineeringPackage(
            manifest=manifest, objects=objects, evidence=evidence, issues=issues
        ),
        cad_audit=CadAuditData(
            audit_status=validation.status,
            losses=sorted(losses),
            physical_partition_confirmed=False,
        ),
        mapping_status=validation.status,
        project_validation=validation,
        design_validation=validation,
        project_missing_items=sorted(losses),
        design_missing_items=sorted(losses),
        source_binding={
            "source_sha256": request.source_sha256,
            "config_digest": request.config_digest,
            "engine_digest": request.engine_digest,
        },
    )


def write_projection(snapshot, path):
    import geopandas as gpd
    from shapely.geometry import shape

    for layer in EIGHT_LAYERS:
        rows = [x for x in snapshot.package.objects if x.object_type == layer]
        frame = gpd.GeoDataFrame(
            {
                "fw_uuid": [str(x.fw_uuid) for x in rows],
                "record_json": [
                    json.dumps(x.to_record(), sort_keys=True) for x in rows
                ],
            },
            geometry=[shape(x.geometry.to_record()) for x in rows],
            crs=snapshot.package.manifest.project_crs,
        )
        frame.to_file(path, layer=layer, driver="GPKG")


def verify_projection(snapshot, path):
    import pyogrio
    from pyproj import CRS
    from shapely.geometry import shape

    if {x[0] for x in pyogrio.list_layers(path)} != set(EIGHT_LAYERS):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_LAYERS_MISMATCH")
    for layer in EIGHT_LAYERS:
        frame = pyogrio.read_dataframe(path, layer=layer)
        expected = {
            str(x.fw_uuid): x
            for x in snapshot.package.objects
            if x.object_type == layer
        }
        if frame.crs is None or not frame.crs.equals(
            CRS(snapshot.package.manifest.project_crs)
        ):
            raise SceneError("CRS_REQUIRED")
        if len(frame) != len(expected) or set(frame.fw_uuid) != set(expected):
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_ROWS_MISMATCH")
        for _, row in frame.iterrows():
            obj = expected[row.fw_uuid]
            if fingerprint(json.loads(row.record_json)) != fingerprint(obj) or (
                not row.geometry.equals_exact(shape(obj.geometry.to_record()), 0)
            ):
                raise SceneError(
                    "IMPORT_FAILED", reason="CONVERSION_ROUNDTRIP_MISMATCH"
                )


def verify_native_projection(snapshot, root, job):
    import geopandas as gpd
    import pyogrio
    from pyproj import CRS
    from shapely.geometry import shape

    from cad2gis.output_writer import _apply_morocco_template_schema

    from .conversion_artifacts import relative_file
    from .package import _read_json

    native_manifest = _read_json(relative_file(root, "native/conversion_manifest.json"))
    if (
        native_manifest.get("contract_version") != "1.0"
        or native_manifest.get("source", {}).get("sha256", "").lower()
        != job.source_sha256
    ):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_NATIVE_MANIFEST_MISMATCH")
    path = relative_file(root, "native/gpkg/" + Path(job.resource.path).stem + ".gpkg")
    if {x[0] for x in pyogrio.list_layers(path)} != set(EIGHT_LAYERS):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_NATIVE_LAYERS_MISMATCH")
    for layer in EIGHT_LAYERS:
        frame = pyogrio.read_dataframe(path, layer=layer)
        if frame.crs is None or not frame.crs.equals(CRS.from_epsg(job.target_epsg)):
            raise SceneError("CRS_REQUIRED")
        expected = {
            x.properties["source_handle"]: x
            for x in snapshot.package.objects
            if x.object_type == layer
        }
        formatted = {}
        if expected:
            # Reuse the pure native writer policy (including derived review
            # comments); never overwrite original projected properties.
            original_objects = list(expected.values())
            expected_frame = gpd.GeoDataFrame(
                [obj.properties["native_properties"] for obj in original_objects],
                geometry=[shape(obj.geometry.to_record()) for obj in original_objects],
                crs=f"EPSG:{job.target_epsg}",
            )
            expected_frame = _apply_morocco_template_schema(expected_frame, layer)
            formatted = {
                obj.properties["source_handle"]: expected_frame.iloc[index]
                for index, obj in enumerate(original_objects)
            }
        quarantined = {
            x["handle"] for x in getattr(snapshot.package.manifest, "quarantine", [])
        }
        if (len(frame) and "HANDLE" not in frame) or len(frame) != len(expected) + sum(
            str(row.get("HANDLE")) in quarantined for _, row in frame.iterrows()
        ):
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_NATIVE_ROWS_MISMATCH")
        seen = set()
        for _, row in frame.iterrows():
            handle = row["HANDLE"]
            if handle in quarantined:
                continue
            if handle in seen or handle not in expected:
                raise SceneError(
                    "IMPORT_FAILED", reason="CONVERSION_NATIVE_ROWS_MISMATCH"
                )
            seen.add(handle)
            obj = expected[handle]
            if not row.geometry.equals_exact(shape(obj.geometry.to_record()), 0):
                raise SceneError(
                    "IMPORT_FAILED", reason="CONVERSION_NATIVE_GEOMETRY_MISMATCH"
                )
            for field in obj.properties["native_properties"]:
                value = native_json(formatted[handle][field])
                if field not in row:
                    raise SceneError(
                        "IMPORT_FAILED", reason="CONVERSION_NATIVE_FIELD_MISSING"
                    )
                actual = json_value(row[field])
                if field == "SOURCE_FILE" and isinstance(actual, str):
                    actual = Path(actual).name
                if isinstance(value, (dict, list)) and isinstance(actual, str):
                    actual = json.loads(actual)
                if (
                    type(value) is bool
                    and isinstance(actual, str)
                    and actual in {"True", "False"}
                ):
                    # GDAL stringifies mixed bool/text object columns; the
                    # original typed value remains in native_properties.
                    actual = actual == "True"
                if actual != value and not (
                    actual in (None, "") and value in (None, "")
                ):
                    raise SceneError(
                        "IMPORT_FAILED",
                        reason="CONVERSION_NATIVE_FIELD_MISMATCH",
                        field=field,
                    )


def verify_cad_derivation(snapshot, root, job):
    """Check detached claims against the checked native ledger and audit report."""
    from cad2gis.commands.models import ValidationSummary

    from .conversion_artifacts import relative_file
    from .package import _read_json

    bindings = IdentityBindings(
        job.project_uuid, job.resource.dataset_id + ":" + str(job.resource.source_id)
    )
    report = _read_json(
        relative_file(root, "native/" + Path(job.resource.path).stem + "_report.json")
    )
    if (report["crs"]["source_epsg"], report["crs"]["target_epsg"]) != (
        job.source_epsg,
        job.target_epsg,
    ):
        raise SceneError("CRS_REQUIRED")
    expected_evidence, issues = [], []
    losses = {
        "DWG_DXF_FIDELITY_NOT_EVALUATED",
        "ENGINEERING_RULES_NOT_CERTIFIED",
        "PHYSICAL_PARTITION_NOT_HUMAN_CONFIRMED",
        "TOPOLOGY_RELATIONS_NOT_NORMALIZED",
    }
    if Path(job.resource.path).suffix.casefold() == ".dwg":
        losses.add("EXTERNAL_CONVERTER_VERSION_NOT_RECORDED")
    for obj in snapshot.package.objects:
        props, handle = (
            obj.properties["native_properties"],
            obj.properties["source_handle"],
        )
        derived = cad_field_evidence(props, obj.object_type, handle, bindings, job)
        if obj.evidence_uuids != [x.fw_uuid for x in derived]:
            raise SceneError(
                "IMPORT_FAILED", reason="CONVERSION_EVIDENCE_DERIVATION_MISMATCH"
            )
        expected_evidence.extend(derived)
        if not props.get("FIELD_EVIDENCE_JSON"):
            losses.add("FIELD_EVIDENCE_NOT_RECORDED")
        if not props.get("CODE"):
            issues.append(conversion_issue(bindings, "BUSINESS_CODE_UNKNOWN", handle))
    if sorted(expected_evidence, key=lambda x: str(x.fw_uuid)) != snapshot.package.evidence:
        raise SceneError(
            "IMPORT_FAILED", reason="CONVERSION_EVIDENCE_DERIVATION_MISMATCH"
        )
    for row in snapshot.package.manifest.quarantine:
        losses.add("NON_PHYSICAL_BUSINESS_RECORD")
        issues.append(
            conversion_issue(
                bindings,
                "NON_PHYSICAL_BUSINESS_RECORD",
                row["handle"],
                blocking=True,
                detail={"role": row["role"]},
            )
        )
    for item in report["findings"]:
        issues.append(
            conversion_issue(
                bindings,
                item.get("rule_id") or "CONVERTER_FINDING",
                item.get("handle"),
                blocking=item.get("severity") in {"ERROR", "BLOCKER"},
                detail=native_json(item),
            )
        )
    for kind, count in report["entity_inventory"]["unsupported"].items():
        if count:
            losses.add(f"UNSUPPORTED_ENTITY:{kind}:{count}")
    issues.sort(key=lambda x: str(x.fw_uuid))
    blocking = sum(x.blocks_publication for x in issues)
    validation = ValidationSummary(
        status="FAIL" if blocking else "UNVERIFIABLE",
        blocking_count=blocking,
        issue_uuids=[x.fw_uuid for x in issues],
    )
    losses = sorted(losses)
    audit = CadAuditData(
        audit_status=validation.status,
        losses=losses,
        physical_partition_confirmed=False,
    )
    if (
        issues != snapshot.package.issues
        or snapshot.project_validation != validation
        or snapshot.design_validation != validation
        or snapshot.mapping_status != validation.status
        or snapshot.cad_audit != audit
        or snapshot.project_missing_items != losses
        or snapshot.design_missing_items != losses
        or snapshot.package.manifest.missing_items != losses
    ):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_AUDIT_DERIVATION_MISMATCH")
    source = snapshot.package.manifest.sources[0]
    geodata = (report["crs"].get("detected") or {}).get("embedded_geodata") or {}
    local_grid = bool(geodata.get("requires_local_grid_transform"))
    if (
        source.source_crs != (None if local_grid else f"EPSG:{job.source_epsg}")
        or source.declared_crs != f"EPSG:{job.source_epsg}"
        or source.coordinate_space
        != ("LOCAL_GRID" if local_grid else "DECLARED_SOURCE_CRS")
        or source.embedded_geodata != geodata
        or source.geodata_transform != (report.get("coordinate_transform") or None)
        or source.transformation != "CAD_PIPELINE_DERIVED"
    ):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_SOURCE_MISMATCH")


def validate_preview_scope(snapshot, job):
    manifest = snapshot.package.manifest
    expected_manifest = (
        job.project_uuid,
        job.scene_uuid,
        job.sample_kind,
        job.resource.input_role,
        "CONVERSION_PREVIEW",
        f"EPSG:{job.target_epsg}",
    )
    if (
        manifest.project_uuid,
        manifest.scene_uuid,
        manifest.sample_kind,
        getattr(manifest, "input_role", None),
        getattr(manifest, "package_scope", None),
        manifest.project_crs,
    ) != expected_manifest:
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_SCOPE_MISMATCH")
    if (
        manifest.frozen
        or not manifest.crs_confirmed
        or snapshot.package.revision != 0
        or snapshot.candidates is not None
        or snapshot.rich_candidates is not None
        or snapshot.native_topology is not None
        or any(
            getattr(snapshot.package, name)
            for name in (
                "context",
                "planning",
                "topology",
                "carriers",
                "ports",
                "fibres",
                "splices",
                "reviews",
                "receipt_uuids",
            )
        )
    ):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_SCOPE_MISMATCH")
    if (
        snapshot.cad_audit is None
        or snapshot.cad_audit.audit_status == "PASS"
        or snapshot.cad_audit.physical_partition_confirmed
        or snapshot.mapping_status == "PASS"
        or snapshot.project_validation.status == "PASS"
        or snapshot.design_validation.status == "PASS"
        or any(x.confirmed for x in snapshot.package.evidence)
    ):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_APPROVAL_FORBIDDEN")
    if len(manifest.sources) != 1 or (
        manifest.sources[0].source_uuid,
        manifest.sources[0].sha256,
        manifest.sources[0].license,
        manifest.sources[0].captured_at,
    ) != (
        job.resource.source_id,
        job.source_sha256,
        job.resource.license,
        job.resource.captured_at,
    ):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_SOURCE_MISMATCH")
    bindings = IdentityBindings(
        job.project_uuid, job.resource.dataset_id + ":" + str(job.resource.source_id)
    )
    if (
        manifest.versions
        != VersionSet(
            ruleset=job.config_digest,
            producer=job.engine_digest,
            source_profile=job.config_digest,
        )
        or snapshot.source_binding
        != {
            "source_sha256": job.source_sha256,
            "config_digest": job.config_digest,
            "engine_digest": job.engine_digest,
        }
        or manifest.sources[0].confirmed
        or manifest.sources[0].object_count != len(snapshot.package.objects)
        or manifest.sources[0].project_crs != manifest.project_crs
        or manifest.sources[0].identity
        != bindings.identity("SOURCE", str(job.resource.source_id))
    ):
        raise SceneError("IMPORT_FAILED", reason="CONVERSION_SOURCE_MISMATCH")
    for obj in snapshot.package.objects:
        key = (
            obj.properties.get("source_handle")
            if job.resource.kind == "CAD"
            else obj.properties.get("source_row_key")
        )
        kind, scope = (
            (obj.object_type, "")
            if job.resource.kind == "CAD"
            else ("TABLE_ROW", job.resource.object_type)
        )
        if (
            obj.state != "DERIVED"
            or obj.object_type not in EIGHT_LAYERS
            or not key
            or obj.fw_uuid != bindings.resolve(kind, key, scope=scope)
            or obj.source_identity != bindings.identity(kind, key, scope=scope)
        ):
            raise SceneError("IMPORT_FAILED", reason="CONVERSION_IDENTITY_MISMATCH")
