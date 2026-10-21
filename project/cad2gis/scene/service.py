"""Project-registered local context imports; raw facts are never overwritten."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, JsonValue, StrictBool

from cad2gis.commands.adapters.survey import (
    _sha,
    geometry_record,
    json_value,
    reject_hidden_assignment,
)
from cad2gis.commands.models import WireModel
from cad2gis.commands.real import SnapshotError

from .models import (
    AdminAreaRecord,
    ContextFeature,
    EvidenceRecord,
    Geometry,
    IssueRecord,
    SourceIdentity,
    SourceRecord,
    Text,
    fingerprint,
    stable_uuid,
)

Role = Literal["roads", "buildings", "admin"]


class SceneError(ValueError):
    def __init__(self, code, **details):
        self.code, self.details = code, details
        super().__init__(code)


def check_cancelled(cancelled):
    if cancelled is not None and cancelled():
        raise SceneError("CANCELLED")


class ContextResource(WireModel):
    source_ref: Text
    source_id: UUID
    path: Text
    role: Role
    identity_field: Text
    input_role: Literal["PUBLIC_CONTEXT"]
    layer: Text | None = None
    license: Text = "NOT_RECORDED"
    captured_at: Text = "NOT_RECORDED"
    attachments: list[Text] = Field(default_factory=list)
    acquisition: dict[str, JsonValue] = Field(default_factory=dict)
    missing_items: list[Text] = Field(default_factory=list)
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"] | None = None


class CRSDecision(WireModel):
    project_crs: Text
    source_crs: Text | None = None
    confirmed: StrictBool = False


class ContextImportPreview(WireModel):
    preview_id: UUID
    project_uuid: UUID
    scene_uuid: UUID
    ruleset_version: Text
    scope_fingerprint: Text
    resource_fingerprint: Text
    source_ref: Text
    source: SourceRecord
    file_hashes: dict[str, str]
    mapping: dict[str, str]
    crs_decision: CRSDecision
    features: list[ContextFeature]
    admin_areas: list[AdminAreaRecord] = Field(default_factory=list)
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    issues: list[IssueRecord] = Field(default_factory=list)
    missing_items: list[Text] = Field(default_factory=list)
    can_import: StrictBool


class AdminConfirmation(WireModel):
    admin_area_uuid: UUID
    actor_id: Text
    confirmed: StrictBool
    reason: Text


def _path_identity(path: Path) -> Path:
    """Compare resolved Windows paths independently of their I/O prefix."""
    import os

    value = str(path)
    if os.name == "nt":
        if value.startswith("\\\\?\\UNC\\"):
            value = "\\\\" + value[8:]
        elif value.startswith("\\\\?\\"):
            value = value[4:]
    return Path(value)


class SceneService:
    def __init__(
        self,
        project_uuid: UUID,
        scene_uuid: UUID,
        resource_root: Path,
        resources: list[ContextResource],
        *,
        project_crs: str,
        sample_kind: Literal["REAL", "SYNTHETIC_TEST"],
        actor_id: str,
        aoi: Geometry | None = None,
        ruleset_version="LOCAL_CONTEXT_V1",
        max_features=20_000,
        scratch_root: Path | None = None,
    ):
        from pyproj import CRS

        if not isinstance(project_uuid, UUID) or not isinstance(scene_uuid, UUID):
            raise TypeError("assigned project and scene UUIDs required")
        if not actor_id or sample_kind not in {"REAL", "SYNTHETIC_TEST"}:
            raise ValueError("trusted actor and sample classification required")
        self.project_uuid, self.scene_uuid = project_uuid, scene_uuid
        self.root = Path(resource_root)
        if self.root.is_symlink() or not self.root.is_dir():
            raise SceneError("INVALID_REQUEST", reason="RESOURCE_ROOT_UNSAFE")
        self.root = self.root.resolve(strict=True)
        self.scratch_root = (
            Path(scratch_root).absolute() if scratch_root is not None else None
        )
        if self.scratch_root is not None:
            if (
                self.scratch_root.is_symlink()
                or _path_identity(self.scratch_root.resolve()).is_relative_to(
                    _path_identity(self.root))
            ):
                raise ValueError("scratch directory must be outside registered sources")
            self.scratch_root.mkdir(parents=True, exist_ok=True)
            self.scratch_root = self.scratch_root.resolve(strict=True)
        self.resources = {
            x.source_ref: ContextResource.model_validate(x.to_record())
            for x in resources
        }
        if len(self.resources) != len(resources) or len(
            {x.source_id for x in resources}
        ) != len(resources):
            raise ValueError("duplicate registered resource identity")
        self.project_crs = CRS.from_user_input(project_crs).to_string()
        self.sample_kind, self.actor_id = sample_kind, actor_id
        self.aoi = (
            Geometry.model_validate(
                aoi.to_record() if isinstance(aoi, Geometry) else aoi
            )
            if aoi is not None
            else None
        )
        if self.aoi is not None and self.aoi.type not in {"Polygon", "MultiPolygon"}:
            raise ValueError("AOI must be a polygon in project CRS")
        self.ruleset_version, self.max_features = ruleset_version, max_features
        self._issued = {}

    def scope_fingerprint(self):
        return fingerprint(
            {
                "project": str(self.project_uuid),
                "scene": str(self.scene_uuid),
                "project_crs": self.project_crs,
                "sample_kind": self.sample_kind,
                "actor": self.actor_id,
                "ruleset": self.ruleset_version,
                "aoi": self.aoi.to_record() if self.aoi else None,
            }
        )

    def source_files(self, source_ref):
        resource = self.resources.get(source_ref)
        if resource is None:
            raise SceneError("INVALID_REQUEST", reason="SOURCE_REF_UNKNOWN")
        relative = Path(resource.path)
        if relative.anchor or relative.drive or relative.root or ".." in relative.parts:
            raise SceneError("INVALID_REQUEST", reason="PUBLIC_REFERENCE_UNSAFE")
        path = self.root / relative
        if not path.is_relative_to(self.root):
            raise SceneError("INVALID_REQUEST", reason="PUBLIC_REFERENCE_UNSAFE")
        current = path
        while current != self.root:
            if current.parent == current:
                raise SceneError("INVALID_REQUEST", reason="PUBLIC_REFERENCE_UNSAFE")
            if current.is_symlink():
                raise SceneError("INVALID_REQUEST", reason="PUBLIC_REFERENCE_UNSAFE")
            current = current.parent
        if any(x.casefold() in {"hidden_truth", "ground_truth"} for x in path.parts):
            raise SceneError("INVALID_REQUEST", reason="PUBLIC_REFERENCE_UNSAFE")
        try:
            path = path.resolve(strict=True)
            path.relative_to(self.root)
        except (OSError, ValueError) as exc:
            raise SceneError("IMPORT_FAILED", reason="SOURCE_UNAVAILABLE") from exc
        if path.suffix.lower() not in {".gpkg", ".shp"}:
            raise SceneError("IMPORT_FAILED", reason="UNSUPPORTED_LOCAL_FORMAT")
        files = (
            [path]
            if path.suffix.lower() == ".gpkg"
            else sorted(
                p
                for p in path.parent.glob(path.stem + ".*")
                if p.suffix.lower() in {".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix"}
            )
        )
        for name in resource.attachments:
            if (
                Path(name).name != name
                or any(x in name for x in ("/", "\\", ":"))
                or Path(name).suffix.lower() not in {".json", ".txt"}
                or name in {p.name for p in files}
            ):
                raise SceneError("INVALID_REQUEST", reason="SOURCE_ATTACHMENT_UNSAFE")
            files.append(path.parent / name)
        if any(p.is_symlink() or not p.is_file() for p in files):
            raise SceneError("INVALID_REQUEST", reason="PUBLIC_REFERENCE_UNSAFE")
        return resource, path, files

    def prepare_context(
        self, source_ref, role, mapping, crs_decision, *, cancelled=None
    ):
        from pyogrio.errors import DataLayerError, DataSourceError
        from pyproj import CRS
        from shapely.geometry import shape

        from .importers import read_verified_frame

        try:
            check_cancelled(cancelled)
            resource, path, files = self.source_files(source_ref)
            if resource.role != role:
                raise SceneError("INVALID_REQUEST", reason="RESOURCE_ROLE_MISMATCH")
            if (
                resource.sample_kind is not None
                and resource.sample_kind != self.sample_kind
            ):
                raise SceneError(
                    "INVALID_REQUEST", reason="SOURCE_SAMPLE_KIND_MISMATCH"
                )
            if not isinstance(mapping, dict) or "source_properties" in mapping:
                raise SceneError("INVALID_REQUEST", reason="RESERVED_MAPPING_TARGET")
            decision = CRSDecision.model_validate(crs_decision.to_record())
            if not CRS.from_user_input(decision.project_crs).equals(
                CRS.from_user_input(self.project_crs)
            ):
                raise SceneError("CONTEXT_MISMATCH", reason="PROJECT_CRS_MISMATCH")
            before = {p.name: _sha(p) for p in files}
            frame, layer = read_verified_frame(
                resource,
                path,
                files,
                before,
                max_features=self.max_features,
                cancelled=cancelled,
                scratch_root=self.scratch_root,
            )
            if frame.empty or len(frame) > self.max_features:
                raise SceneError(
                    "IMPORT_FAILED", reason="SOURCE_FEATURE_LIMIT_OR_EMPTY"
                )
            for field in [resource.identity_field, *mapping.values()]:
                if field not in frame.columns or field == frame.geometry.name:
                    raise SceneError("INVALID_REQUEST", reason="MAPPING_FIELD_MISSING")
            raw_crs = frame.crs.to_string() if frame.crs else None
            source_crs = (
                CRS.from_user_input(decision.source_crs)
                if decision.source_crs
                else frame.crs
            )
            if (
                frame.crs is not None
                and decision.source_crs
                and not frame.crs.equals(source_crs)
            ):
                raise SceneError("CRS_REQUIRED", reason="SOURCE_CRS_CONFLICT")
            usable = decision.confirmed and source_crs is not None
            normalized = (
                frame.set_crs(source_crs, allow_override=True).to_crs(self.project_crs)
                if usable
                else None
            )
            missing = [] if usable else ["CRS_UNCONFIRMED"]
            missing.extend(resource.missing_items)
            if resource.license == "NOT_RECORDED":
                missing.append("SOURCE_LICENSE_NOT_RECORDED")
            identity = SourceIdentity(
                provider="local-context",
                dataset_id=str(self.project_uuid),
                native_id=str(resource.source_id),
            )
            source_uuid = stable_uuid(identity)
            source = SourceRecord(
                source_uuid=source_uuid,
                identity=identity,
                sha256=before[path.name],
                license=resource.license,
                captured_at=resource.captured_at,
                source_crs=raw_crs,
                project_crs=self.project_crs,
                query=f"layer:{layer or path.stem}",
                object_count=len(frame),
                transformation="LOCAL_CONTEXT_NORMALIZATION_V1",
                confirmed=False,
                source_ref=source_ref,
                source_name=path.name,
                source_files=before,
                identity_field=resource.identity_field,
                layer=layer,
                role=role,
                crs_decision=decision.to_record(),
                crs_actor_id=self.actor_id,
                **(
                    {"acquisition": resource.acquisition}
                    if resource.acquisition
                    else {}
                ),
            )
            features, evidence, admin_areas = [], [], []
            identifiers = set()
            aoi = shape(self.aoi.to_record()) if self.aoi else None

            def feature_uuid(native_id, stage):
                return stable_uuid(
                    SourceIdentity(
                        provider="local-context.feature",
                        dataset_id=json.dumps(
                            [str(self.project_uuid), str(resource.source_id)]
                        ),
                        native_id=json.dumps([native_id, stage], ensure_ascii=False),
                    )
                )

            for index, (_, row) in enumerate(frame.iterrows()):
                check_cancelled(cancelled)
                props = {
                    str(k): json_value(v)
                    for k, v in row.items()
                    if k != frame.geometry.name
                }
                native_value = props[resource.identity_field]
                if (
                    native_value is None
                    or isinstance(native_value, (dict, list, bool))
                    or (isinstance(native_value, str) and not native_value.strip())
                ):
                    raise SceneError("INVALID_REQUEST", reason="SOURCE_ID_MISSING")
                native_id = json.dumps(native_value, ensure_ascii=False)
                if native_id in identifiers:
                    raise SceneError("INVALID_REQUEST", reason="DUPLICATE_SOURCE_ID")
                identifiers.add(native_id)
                if role == "buildings" or (layer or "").upper() == "IMB":
                    reject_hidden_assignment("IMB", props)
                geometry = geometry_record(row.geometry)
                if geometry is None:
                    raise SceneError("IMPORT_FAILED", reason="SOURCE_GEOMETRY_MISSING")
                if not row.geometry.is_valid:
                    raise SceneError("IMPORT_FAILED", reason="SOURCE_GEOMETRY_INVALID")
                allowed = {
                    "roads": {"LineString", "MultiLineString"},
                    "buildings": {"Point", "MultiPoint", "Polygon", "MultiPolygon"},
                    "admin": {"Polygon", "MultiPolygon"},
                }[role]
                if geometry.type not in allowed:
                    raise SceneError("INVALID_REQUEST", reason="GEOMETRY_ROLE_MISMATCH")
                raw_uuid = feature_uuid(native_id, "RAW")
                features.append(
                    ContextFeature(
                        fw_uuid=raw_uuid,
                        source_uuid=source_uuid,
                        native_id=native_id,
                        role=role,
                        stage="RAW",
                        geometry=geometry,
                        crs=raw_crs,
                        properties=props,
                    )
                )
                if normalized is None:
                    continue
                normalized_geometry = normalized.geometry.iloc[index]
                if normalized_geometry.is_empty or not normalized_geometry.is_valid:
                    raise SceneError(
                        "IMPORT_FAILED", reason="NORMALIZED_GEOMETRY_INVALID"
                    )
                if aoi is not None and not normalized_geometry.intersects(aoi):
                    continue
                canonical = {target: props[field] for target, field in mapping.items()}
                target_uuid = feature_uuid(native_id, "NORMALIZED")
                feature = ContextFeature(
                    fw_uuid=target_uuid,
                    source_uuid=source_uuid,
                    native_id=native_id,
                    role=role,
                    stage="NORMALIZED",
                    geometry=geometry_record(normalized_geometry),
                    crs=self.project_crs,
                    properties={**canonical, "source_properties": props},
                    normalization_rule=self.ruleset_version,
                    raw_feature_uuid=str(raw_uuid),
                )
                features.append(feature)
                for target, field in sorted(mapping.items()):
                    ev_uuid = feature_uuid(native_id, "EVIDENCE:" + target)
                    evidence.append(
                        EvidenceRecord(
                            fw_uuid=ev_uuid,
                            object_uuid=target_uuid,
                            source_uuid=source_uuid,
                            source_entity_id=native_id,
                            field_name=target,
                            raw_value=props[field],
                            normalized_value=canonical[target],
                            grade="SOURCE_STRUCTURED",
                            rule_id="LOCAL_CONTEXT_FIELD_MAPPING",
                            rule_version=self.ruleset_version,
                            confirmed=False,
                            source_field=field,
                        )
                    )
                if role == "admin":
                    name = canonical.get("admin_name")
                    if not isinstance(name, str) or not name.strip():
                        raise SceneError("INVALID_REQUEST", reason="ADMIN_NAME_MISSING")
                    level = canonical.get("admin_level")
                    level = (
                        level
                        if isinstance(level, int)
                        and not isinstance(level, bool)
                        and level >= 0
                        else None
                    )
                    admin_areas.append(
                        AdminAreaRecord(
                            fw_uuid=feature_uuid(native_id, "ADMIN_AREA"),
                            source_uuid=source_uuid,
                            original_name=name,
                            official_code=str(canonical["admin_code"])
                            if canonical.get("admin_code") is not None
                            else None,
                            level=level,
                            geometry=feature.geometry,
                            confirmed=False,
                            derived_from_context_uuid=str(target_uuid),
                        )
                    )
            if before != {p.name: _sha(p) for p in files}:
                raise SceneError(
                    "VERSION_CONFLICT", reason="SOURCE_CHANGED_DURING_PREVIEW"
                )
            if (
                usable
                and aoi is not None
                and not any(x.stage == "NORMALIZED" for x in features)
            ):
                missing.append("NO_CONTEXT_FEATURES_IN_AOI")
            issues = []
            for index, left in enumerate(admin_areas):
                for right in admin_areas[index + 1 :]:
                    if (
                        shape(left.geometry.to_record())
                        .intersection(shape(right.geometry.to_record()))
                        .area
                        > 0
                    ):
                        issues.append(
                            IssueRecord(
                                fw_uuid=feature_uuid(
                                    str(left.fw_uuid) + str(right.fw_uuid),
                                    "ADMIN_OVERLAP",
                                ),
                                rule_id="ADMIN_BOUNDARY_OVERLAP",
                                severity="WARNING",
                                object_uuids=[left.fw_uuid, right.fw_uuid],
                                blocks_publication=False,
                                message_key="scene.admin.boundary_overlap",
                            )
                        )
            preview = ContextImportPreview(
                preview_id=uuid4(),
                project_uuid=self.project_uuid,
                scene_uuid=self.scene_uuid,
                ruleset_version=self.ruleset_version,
                scope_fingerprint=self.scope_fingerprint(),
                resource_fingerprint=fingerprint(resource),
                source_ref=source_ref,
                source=source,
                file_hashes=before,
                mapping=mapping,
                crs_decision=decision,
                features=features,
                evidence=evidence,
                admin_areas=admin_areas,
                issues=issues,
                missing_items=missing,
                can_import=usable,
            )
            self._issued[preview.preview_id] = fingerprint(preview)
            return preview
        except SceneError:
            raise
        except SnapshotError as exc:
            raise SceneError(exc.error.code, **exc.error.details) from exc
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            DataLayerError,
            DataSourceError,
        ) as exc:
            raise SceneError(
                "IMPORT_FAILED", reason="LOCAL_CONTEXT_IMPORT_INVALID"
            ) from exc

    def build_scene_package(
        self, previews, output_dir, *, admin_confirmation=None, cancelled=None
    ):
        from .package import build_scene_package

        return build_scene_package(
            self,
            previews,
            output_dir,
            admin_confirmation=admin_confirmation,
            cancelled=cancelled,
        )
