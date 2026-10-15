"""Atomic, hash-checked offline containers for local context snapshots."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from cad2gis.commands.adapters.survey import _sha

from .models import EngineeringPackage, SceneManifest, VersionSet, fingerprint
from .service import ContextImportPreview, SceneError, check_cancelled


@dataclass(frozen=True)
class ScenePackageResult:
    path: Path
    package: EngineeringPackage
    business_digest: str


def business_digest(package):
    # Generation time belongs only to the outer container manifest. Actual
    # source capture time is provenance and must invalidate changed inputs.
    return fingerprint(package.to_record())


def _json(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            record, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _read_json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError("nonfinite JSON number")

    return json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=pairs,
        parse_constant=invalid,
    )


def _write_context(package, path):
    import geopandas as gpd
    from shapely.geometry import shape

    grouped = {}
    for feature in package.context:
        grouped.setdefault((feature.role, feature.stage, feature.crs), []).append(
            feature
        )
    layers = {}
    counts = {}
    for role, stage, crs in grouped:
        counts[role, stage] = counts.get((role, stage), 0) + 1
    for index, (key, features) in enumerate(
        sorted(grouped.items(), key=lambda x: str(x[0]))
    ):
        role, stage, crs = key
        name = f"context_{role}_{stage.lower()}" + (
            f"_{index}" if counts[role, stage] > 1 else ""
        )
        rows = [
            {
                "fw_uuid": str(x.fw_uuid),
                "source_uuid": str(x.source_uuid),
                "native_id": x.native_id,
                "role": x.role,
                "stage": x.stage,
                "crs_text": x.crs,
                "properties_json": json.dumps(
                    x.properties, ensure_ascii=False, sort_keys=True
                ),
                "normalization_rule": x.normalization_rule,
                "raw_feature_uuid": getattr(x, "raw_feature_uuid", None),
            }
            for x in features
        ]
        frame = gpd.GeoDataFrame(
            rows,
            geometry=[
                shape(x.geometry.to_record()) if x.geometry else None for x in features
            ],
            crs=crs,
        )
        frame.to_file(path, layer=name, driver="GPKG")
        layers[name] = [str(x.fw_uuid) for x in features]
    return layers


def build_scene_package(
    service, previews, output_dir, *, admin_confirmation=None, cancelled=None
):
    from .administration import cross_source_conflicts
    from .service import AdminConfirmation

    try:
        check_cancelled(cancelled)
        unique = {}
        for value in previews:
            preview = ContextImportPreview.model_validate(value.to_record())
            if service._issued.get(preview.preview_id) != fingerprint(preview):
                raise SceneError("PREVIEW_MISMATCH")
            if preview.scope_fingerprint != service.scope_fingerprint():
                raise SceneError("CONTEXT_MISMATCH")
            if (preview.project_uuid, preview.scene_uuid, preview.ruleset_version) != (
                service.project_uuid,
                service.scene_uuid,
                service.ruleset_version,
            ):
                raise SceneError("CONTEXT_MISMATCH")
            if not preview.can_import:
                raise SceneError("CRS_REQUIRED")
            resource, _, files = service.source_files(preview.source_ref)
            if preview.resource_fingerprint != fingerprint(resource):
                raise SceneError(
                    "VERSION_CONFLICT", reason="SOURCE_REGISTRY_CHANGED_AFTER_PREVIEW"
                )
            if {p.name: _sha(p) for p in files} != preview.file_hashes:
                raise SceneError(
                    "VERSION_CONFLICT", reason="SOURCE_CHANGED_AFTER_PREVIEW"
                )
            key = preview.source.source_uuid
            if key in unique and unique[key].model_dump(
                exclude={"preview_id"}
            ) != preview.model_dump(exclude={"preview_id"}):
                raise SceneError("VERSION_CONFLICT", reason="DUPLICATE_IMPORT_CONFLICT")
            unique[key] = preview
        if not unique:
            raise SceneError("INVALID_REQUEST", reason="NO_CONTEXT_INPUT")
        ordered = sorted(unique.values(), key=lambda x: str(x.source.source_uuid))
        missing = {x for preview in ordered for x in preview.missing_items}
        areas = [
            area.model_copy(deep=True)
            for preview in ordered
            for area in preview.admin_areas
        ]
        if admin_confirmation is not None:
            choice = AdminConfirmation.model_validate(admin_confirmation.to_record())
            if not choice.confirmed or choice.actor_id != service.actor_id:
                raise SceneError("INVALID_REQUEST", reason="ADMIN_CONFIRMATION_INVALID")
            selected = next(
                (x for x in areas if x.fw_uuid == choice.admin_area_uuid), None
            )
            if selected is None:
                raise SceneError("NOT_FOUND", reason="ADMIN_CANDIDATE_NOT_FOUND")
            selected.confirmed = True
        if areas and not any(x.confirmed for x in areas):
            missing.add("ADMIN_CONFIRMATION_REQUIRED")
        if not areas:
            missing.add("ADMIN_AREA_UNAVAILABLE")
        missing.add("ENGINEERING_WORKSPACE_NOT_CREATED")
        package = EngineeringPackage(
            manifest=SceneManifest(
                project_uuid=service.project_uuid,
                scene_uuid=service.scene_uuid,
                sample_kind=service.sample_kind,
                project_crs=service.project_crs,
                crs_confirmed=True,
                versions=VersionSet(
                    ruleset=service.ruleset_version,
                    producer="FiberWeave-Scene-1.0",
                    source_profile="local-context",
                ),
                aoi=service.aoi,
                sources=[x.source for x in ordered],
                admin_areas=sorted(areas, key=lambda x: str(x.fw_uuid)),
                missing_items=sorted(missing),
                input_role="PUBLIC_CONTEXT",
                scope="CONTEXT_ONLY",
                admin_confirmation=choice.to_record()
                if admin_confirmation is not None
                else None,
                capabilities={
                    "context.read": "READ",
                    "context.validate": "VALIDATE",
                    "engineering.write": "UNSUPPORTED",
                },
            ),
            context=sorted(
                [x for preview in ordered for x in preview.features],
                key=lambda x: str(x.fw_uuid),
            ),
            evidence=sorted(
                [x for preview in ordered for x in preview.evidence],
                key=lambda x: str(x.fw_uuid),
            ),
            issues=sorted(
                [x for preview in ordered for x in preview.issues]
                + cross_source_conflicts(areas, service.project_uuid),
                key=lambda x: str(x.fw_uuid),
            ),
        )
        digest = business_digest(package)
        destination = Path(output_dir).absolute()
        if destination.exists() or destination.is_symlink():
            raise SceneError("TRANSACTION_FAILED", reason="DESTINATION_EXISTS")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=".scene-build-", dir=destination.parent
        ) as temporary:
            root = Path(temporary) / "scene"
            root.mkdir()
            for preview in ordered:
                check_cancelled(cancelled)
                _, _, files = service.source_files(preview.source_ref)
                for original in files:
                    target = (
                        root
                        / "sources"
                        / str(preview.source.source_uuid)
                        / original.name
                    )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(original, target)
                    if _sha(target) != preview.file_hashes[original.name]:
                        raise SceneError(
                            "VERSION_CONFLICT", reason="SOURCE_CHANGED_DURING_COPY"
                        )
            layers = _write_context(package, root / "context.gpkg")
            _json(root / "scene.json", package.to_record())
            _json(
                root / "mapping/context.json",
                {x.source_ref: x.mapping for x in ordered},
            )
            _json(
                root / "rules/context.json",
                {
                    "ruleset": service.ruleset_version,
                    "normalization": "LOCAL_CONTEXT_NORMALIZATION_V1",
                    "aoi_policy": "INTERSECT_FILTER_WITHOUT_CLIPPING",
                },
            )
            _json(
                root / "evidence/context.json",
                [x.to_record() for x in package.evidence],
            )
            _json(
                root / "quality/context.json",
                {
                    "missing_items": sorted(missing),
                    "issues": [x.to_record() for x in package.issues],
                },
            )
            _json(
                root / "styles/context.json",
                {
                    "preferred_visibility": {"RAW": False, "NORMALIZED": True},
                    "renderer": "CONSUMER_DEFINED",
                },
            )
            files = {
                p.relative_to(root).as_posix(): {
                    "sha256": _sha(p),
                    "size": p.stat().st_size,
                }
                for p in root.rglob("*")
                if p.is_file()
            }
            _json(
                root / "scene_manifest.json",
                {
                    "format_version": "1.0",
                    "scope": "CONTEXT_ONLY",
                    "business_digest": digest,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "context_layers": layers,
                    "files": files,
                    "export_status": "COMPLETE_CONTEXT_ONLY",
                    "missing_items": sorted(missing),
                },
            )
            check_cancelled(cancelled)
            load_scene_package(root)
            for preview in ordered:
                _, _, originals = service.source_files(preview.source_ref)
                if {p.name: _sha(p) for p in originals} != preview.file_hashes:
                    raise SceneError(
                        "VERSION_CONFLICT", reason="SOURCE_CHANGED_DURING_BUILD"
                    )
            if destination.exists():
                raise SceneError("TRANSACTION_FAILED", reason="DESTINATION_EXISTS")
            os.rename(root, destination)
        return ScenePackageResult(destination, package, digest)
    except SceneError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SceneError("TRANSACTION_FAILED", reason="SCENE_BUILD_FAILED") from exc


def load_scene_package(directory):
    import pyogrio
    from pyogrio.errors import DataLayerError, DataSourceError
    from pyproj import CRS

    from cad2gis.commands.adapters.survey import geometry_record, json_value

    from .importers import require_static_database

    try:
        root = Path(directory)
        if root.is_symlink() or not root.is_dir():
            raise SceneError("IMPORT_FAILED", reason="SCENE_ROOT_UNSAFE")
        if (root / "scene_manifest.json").is_symlink():
            raise SceneError("INVALID_REQUEST", reason="SCENE_REFERENCE_UNSAFE")
        manifest = _read_json(root / "scene_manifest.json")
        if manifest.get("format_version") != "1.0":
            raise SceneError("VERSION_CONFLICT", reason="SCENE_FORMAT_UNSUPPORTED")
        required = {
            "scene.json",
            "context.gpkg",
            "mapping/context.json",
            "rules/context.json",
            "evidence/context.json",
            "quality/context.json",
            "styles/context.json",
        }
        if not required.issubset(manifest["files"]):
            raise SceneError(
                "INVALID_REQUEST", reason="SCENE_REQUIRED_ARTIFACT_MISSING"
            )
        for relative, record in manifest["files"].items():
            part = PurePosixPath(relative)
            if (
                part.is_absolute()
                or ".." in part.parts
                or "\\" in relative
                or ":" in relative
            ):
                raise SceneError("INVALID_REQUEST", reason="SCENE_REFERENCE_UNSAFE")
            path = root / relative
            current = path
            while current != root:
                if current.is_symlink():
                    raise SceneError("INVALID_REQUEST", reason="SCENE_REFERENCE_UNSAFE")
                current = current.parent
            if _sha(path) != record["sha256"] or path.stat().st_size != record["size"]:
                raise SceneError("INVALID_REQUEST", reason="SCENE_HASH_MISMATCH")
            require_static_database(path)
        package = EngineeringPackage.model_validate(_read_json(root / "scene.json"))
        if (
            manifest.get("scope") != "CONTEXT_ONLY"
            or manifest.get("export_status") != "COMPLETE_CONTEXT_ONLY"
            or getattr(package.manifest, "scope", None) != "CONTEXT_ONLY"
            or getattr(package.manifest, "input_role", None) != "PUBLIC_CONTEXT"
            or package.manifest.publication_status != "NOT_PUBLISHED"
            or package.manifest.frozen
            or any(
                getattr(package, name)
                for name in (
                    "objects",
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
            raise SceneError("INVALID_REQUEST", reason="SCENE_CONTEXT_SCOPE_MISMATCH")
        digest = business_digest(package)
        if digest != manifest["business_digest"]:
            raise SceneError("INVALID_REQUEST", reason="SCENE_BUSINESS_DIGEST_MISMATCH")
        expected = {str(x.fw_uuid): x for x in package.context}
        actual_layers = {str(x[0]) for x in pyogrio.list_layers(root / "context.gpkg")}
        if actual_layers != set(manifest["context_layers"]):
            raise SceneError("INVALID_REQUEST", reason="UNDECLARED_CONTEXT_LAYER")
        found = set()
        for layer, ids in manifest["context_layers"].items():
            frame = pyogrio.read_dataframe(root / "context.gpkg", layer=layer)
            if set(frame["fw_uuid"]) != set(ids):
                raise SceneError(
                    "INVALID_REQUEST", reason="SCENE_CONTEXT_LAYER_MISMATCH"
                )
            for _, row in frame.iterrows():
                key = row["fw_uuid"]
                original = expected.get(key)
                if original is None or key in found:
                    raise SceneError(
                        "INVALID_REQUEST", reason="SCENE_CONTEXT_REFERENCE_INVALID"
                    )
                found.add(key)
                if (original.crs is None) != (frame.crs is None) or (
                    original.crs is not None
                    and not frame.crs.equals(CRS.from_user_input(original.crs))
                ):
                    raise SceneError(
                        "INVALID_REQUEST", reason="SCENE_LAYER_CRS_MISMATCH"
                    )
                if original.stage == "NORMALIZED" and not CRS.from_user_input(
                    original.crs
                ).equals(CRS.from_user_input(package.manifest.project_crs)):
                    raise SceneError(
                        "INVALID_REQUEST", reason="SCENE_PROJECT_CRS_MISMATCH"
                    )
                if (
                    str(original.source_uuid) != row["source_uuid"]
                    or original.native_id != row["native_id"]
                    or original.properties != json.loads(row["properties_json"])
                    or original.geometry != geometry_record(row.geometry)
                ):
                    raise SceneError(
                        "INVALID_REQUEST", reason="SCENE_GPKG_JSON_MISMATCH"
                    )
                if (
                    original.crs != json_value(row["crs_text"])
                    or original.role != row["role"]
                    or original.stage != row["stage"]
                    or original.normalization_rule
                    != json_value(row["normalization_rule"])
                    or getattr(original, "raw_feature_uuid", None)
                    != json_value(row["raw_feature_uuid"])
                ):
                    raise SceneError(
                        "INVALID_REQUEST", reason="SCENE_CONTEXT_METADATA_MISMATCH"
                    )
                if original.stage == "NORMALIZED" and (
                    getattr(original, "raw_feature_uuid", None) not in expected
                    or expected[original.raw_feature_uuid].stage != "RAW"
                    or expected[original.raw_feature_uuid].source_uuid
                    != original.source_uuid
                    or expected[original.raw_feature_uuid].native_id
                    != original.native_id
                    or expected[original.raw_feature_uuid].role != original.role
                ):
                    raise SceneError(
                        "INVALID_REQUEST", reason="DANGLING_RAW_FEATURE_REFERENCE"
                    )
        if found != set(expected):
            raise SceneError("INVALID_REQUEST", reason="SCENE_CONTEXT_INCOMPLETE")
        _validate_lineage(root, package, manifest)
        if _read_json(root / "evidence/context.json") != [
            x.to_record() for x in package.evidence
        ]:
            raise SceneError(
                "INVALID_REQUEST", reason="SCENE_EVIDENCE_ARTIFACT_MISMATCH"
            )
        if _read_json(root / "quality/context.json") != {
            "missing_items": package.manifest.missing_items,
            "issues": [x.to_record() for x in package.issues],
        }:
            raise SceneError(
                "INVALID_REQUEST", reason="SCENE_QUALITY_ARTIFACT_MISMATCH"
            )
        if _read_json(root / "rules/context.json") != {
            "ruleset": package.manifest.versions.ruleset,
            "normalization": "LOCAL_CONTEXT_NORMALIZATION_V1",
            "aoi_policy": "INTERSECT_FILTER_WITHOUT_CLIPPING",
        }:
            raise SceneError("INVALID_REQUEST", reason="SCENE_RULES_ARTIFACT_MISMATCH")
        return ScenePackageResult(root, package, digest)
    except SceneError:
        raise
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        DataLayerError,
        DataSourceError,
    ) as exc:
        raise SceneError("IMPORT_FAILED", reason="SCENE_PACKAGE_INVALID") from exc


def _validate_lineage(root, package, manifest):
    import pyogrio
    from pyproj import CRS, Transformer
    from shapely.geometry import shape
    from shapely.ops import transform

    from cad2gis.commands.adapters.survey import geometry_record, json_value

    mappings = _read_json(root / "mapping/context.json")
    raw = {(x.source_uuid, x.native_id): x for x in package.context if x.stage == "RAW"}
    checked = set()
    for source in package.manifest.sources:
        for name, digest in source.source_files.items():
            if Path(name).name != name or any(x in name for x in ("/", "\\", ":")):
                raise SceneError("INVALID_REQUEST", reason="SOURCE_FILENAME_UNSAFE")
            relative = f"sources/{source.source_uuid}/{name}"
            if (
                relative not in manifest["files"]
                or manifest["files"][relative]["sha256"] != digest
            ):
                raise SceneError(
                    "INVALID_REQUEST", reason="SOURCE_LINEAGE_HASH_MISMATCH"
                )
        if source.source_files.get(source.source_name) != source.sha256:
            raise SceneError("INVALID_REQUEST", reason="SOURCE_LINEAGE_HASH_MISMATCH")
        path = root / "sources" / str(source.source_uuid) / source.source_name
        frame = pyogrio.read_dataframe(path, layer=source.layer)
        if len(frame) != source.object_count:
            raise SceneError("INVALID_REQUEST", reason="SOURCE_LINEAGE_COUNT_MISMATCH")
        for _, row in frame.iterrows():
            props = {
                str(k): json_value(v)
                for k, v in row.items()
                if k != frame.geometry.name
            }
            key = (
                source.source_uuid,
                json.dumps(props[source.identity_field], ensure_ascii=False),
            )
            feature = raw.get(key)
            if (
                feature is None
                or key in checked
                or feature.properties != props
                or feature.geometry != geometry_record(row.geometry)
            ):
                raise SceneError(
                    "INVALID_REQUEST", reason="RAW_SOURCE_LINEAGE_MISMATCH"
                )
            checked.add(key)
    if checked != set(raw):
        raise SceneError("INVALID_REQUEST", reason="RAW_SOURCE_LINEAGE_INCOMPLETE")
    sources = {x.source_uuid: x for x in package.manifest.sources}
    expected_evidence = set()
    evidence_by_field = {}
    for item in package.evidence:
        key = (item.object_uuid, item.field_name)
        if key in evidence_by_field:
            raise SceneError("INVALID_REQUEST", reason="DUPLICATE_FIELD_EVIDENCE")
        evidence_by_field[key] = item
    for feature in package.context:
        if feature.stage != "NORMALIZED":
            continue
        source = sources[feature.source_uuid]
        original = raw[(feature.source_uuid, feature.native_id)]
        expected_props = {
            target: original.properties[field]
            for target, field in mappings[source.source_ref].items()
        }
        expected_props["source_properties"] = original.properties
        for target, field in mappings[source.source_ref].items():
            key = (feature.fw_uuid, target)
            expected_evidence.add(key)
            item = evidence_by_field.get(key)
            if item is None or (
                item.source_uuid != feature.source_uuid
                or item.source_entity_id != feature.native_id
                or getattr(item, "source_field", None) != field
                or item.raw_value != original.properties[field]
                or item.normalized_value != feature.properties.get(target)
                or item.grade != "SOURCE_STRUCTURED"
                or item.rule_id != "LOCAL_CONTEXT_FIELD_MAPPING"
                or item.rule_version != package.manifest.versions.ruleset
                or item.confirmed
            ):
                raise SceneError(
                    "INVALID_REQUEST", reason="FIELD_EVIDENCE_LINEAGE_MISMATCH"
                )
        source_crs = source.crs_decision.get("source_crs") or original.crs
        geometry = shape(original.geometry.to_record())
        if not source_crs or not source.crs_decision["confirmed"]:
            raise SceneError("INVALID_REQUEST", reason="NORMALIZATION_CRS_UNCONFIRMED")
        if not CRS.from_user_input(source_crs).equals(CRS.from_user_input(feature.crs)):
            transformer = Transformer.from_crs(source_crs, feature.crs, always_xy=True)
            geometry = transform(transformer.transform, geometry)
        if (
            geometry_record(geometry) != feature.geometry
            or expected_props != feature.properties
        ):
            raise SceneError(
                "INVALID_REQUEST", reason="NORMALIZED_SOURCE_LINEAGE_MISMATCH"
            )
    if set(evidence_by_field) != expected_evidence:
        raise SceneError("INVALID_REQUEST", reason="FIELD_EVIDENCE_LINEAGE_INCOMPLETE")
