"""Private, immutable scene preparations bound to the normal G3 approval."""

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID, uuid5

from cad2gis.design.locking import interprocess_lock
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import EngineeringPackage, Geometry, fingerprint
from cad2gis.scene.package import _json, _read_json, load_scene_package
from cad2gis.scene.service import (
    AdminConfirmation,
    ContextResource,
    CRSDecision,
    SceneError,
    SceneService,
)

from .scene_runtime import cancelled, check
from .scene_state import context_package, require_context_only
from .survey import _sha

SCENE_WRITES = frozenset(
    {
        "scene.define_aoi",
        "scene.import_context_data",
        "scene.fetch_roads",
        "scene.fetch_buildings",
        "scene.build_package",
    }
)


@dataclass(frozen=True)
class SceneCommandRegistration:
    resource_root: Path
    resources: tuple = ()
    mappings: dict = field(default_factory=dict)
    local_fetch_refs: dict = field(default_factory=dict)
    osm_provider: object = None
    ruleset_version: str = "LOCAL_CONTEXT_V1"
    max_features: int = 20_000


def safe_directory(path, *, create=False):
    path = Path(path).absolute()
    if any(p.is_symlink() or p.is_junction() for p in (path, *path.parents)):
        raise SceneError("INVALID_REQUEST", reason="SCENE_STORAGE_UNSAFE")
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path.resolve(strict=create)


def artifact_root(workspace, key):
    root = safe_directory(Path(workspace) / "review/scene_artifacts")
    return safe_directory(root / str(UUID(str(key))))


class SceneCommandAdapter:
    def __init__(self, registration, host):
        if not isinstance(registration, SceneCommandRegistration):
            raise SceneError("INVALID_REQUEST", reason="SCENE_REGISTRATION_REQUIRED")
        self.host = host
        self.root = safe_directory(registration.resource_root)
        workspace = safe_directory(host.workspace_path)
        if self.root.is_relative_to(workspace) or workspace.is_relative_to(self.root):
            raise SceneError("INVALID_REQUEST", reason="SCENE_SOURCE_STORAGE_OVERLAP")
        resources = [
            ContextResource.model_validate(x.to_record())
            for x in registration.resources
        ]
        self.resources = {x.source_ref: x for x in resources}
        if len(self.resources) != len(resources) or len(
            {x.source_id for x in resources}
        ) != len(resources):
            raise SceneError("INVALID_REQUEST", reason="DUPLICATE_SCENE_RESOURCE")
        self.mappings = {
            key: dict(value) for key, value in registration.mappings.items()
        }
        if set(self.mappings) != set(self.resources) or any(
            not isinstance(k, str) or not isinstance(v, str)
            for mapping in self.mappings.values()
            for k, v in mapping.items()
        ):
            raise SceneError(
                "INVALID_REQUEST", reason="SCENE_MAPPING_REGISTRATION_REQUIRED"
            )
        self.local = dict(registration.local_fetch_refs)
        if any(
            role not in {"roads", "buildings"}
            or ref not in self.resources
            or self.resources[ref].role != role
            for role, ref in self.local.items()
        ):
            raise SceneError(
                "INVALID_REQUEST", reason="SCENE_FETCH_REGISTRATION_INVALID"
            )
        if (
            type(registration.max_features) is not int
            or not 1 <= registration.max_features <= 20_000
        ):
            raise SceneError("INVALID_REQUEST", reason="SCENE_FEATURE_LIMIT_INVALID")
        self.ruleset, self.max_features = (
            registration.ruleset_version,
            registration.max_features,
        )
        self.osm = registration.osm_provider

    def binding(self):
        return fingerprint(
            {
                "root": str(self.root),
                "resources": {k: v.to_record() for k, v in self.resources.items()},
                "mappings": self.mappings,
                "local_fetch_refs": self.local,
                "ruleset": self.ruleset,
                "max_features": self.max_features,
                "osm": {"root": str(self.osm.root), "endpoint": self.osm.endpoint}
                if self.osm
                else None,
            }
        )

    def service(self, snapshot, root, resources):
        manifest = snapshot.package.manifest
        if not manifest.crs_confirmed or not manifest.project_crs:
            raise SceneError("CRS_REQUIRED")
        return SceneService(
            manifest.project_uuid,
            manifest.scene_uuid,
            root,
            resources,
            project_crs=manifest.project_crs,
            sample_kind=manifest.sample_kind,
            actor_id=self.host.actor_id,
            aoi=manifest.aoi,
            ruleset_version=self.ruleset,
            max_features=self.max_features,
        )

    def validate(self, key, expected_sha, req=None, snapshot=None):
        check()
        path = artifact_root(self.host.workspace_path, key)
        if _sha(relative_file(path, "conversion_bundle.json")) != expected_sha:
            raise SceneError("PREVIEW_MISMATCH", reason="SCENE_PREPARATION_CHANGED")
        verify_artifacts(path)
        job = _read_json(relative_file(path, "job.json"))
        if job["registration_digest"] != self.binding():
            raise SceneError("VERSION_CONFLICT", reason="SCENE_REGISTRATION_CHANGED")
        if req is not None and job["request_digest"] != fingerprint(req):
            raise SceneError("PREVIEW_MISMATCH")
        if snapshot is not None and job["before_digest"] != fingerprint(
            context_package(snapshot)
        ):
            raise SceneError("VERSION_CONFLICT", reason="SCENE_CHANGED_AFTER_PREVIEW")
        dependency = job.get("live_input")
        if dependency is not None:
            resource = (
                self.resources[dependency["source_ref"]]
                if dependency["provider"] == "LOCAL"
                else ContextResource.model_validate(dependency["resource"])
            )
            root = self.root if dependency["provider"] == "LOCAL" else self.osm.root
            service = self.service(snapshot, root, [resource])
            _, _, files = service.source_files(resource.source_ref)
            if {p.name: _sha(p) for p in files} != dependency["hashes"]:
                raise SceneError("VERSION_CONFLICT", reason="SCENE_SOURCE_CHANGED")
        check()
        return job

    def plan(self, req, snapshot, params):
        key = uuid5(
            self.host.bindings.project_uuid, "scene-command:" + str(req.request_id)
        )
        path = artifact_root(self.host.workspace_path, key)
        with interprocess_lock(path):
            if not path.exists():
                safe_directory(path, create=True)
                try:
                    job = self._prepare(path, key, req, snapshot, params)
                    _json(path / "job.json", job)
                    freeze_artifacts(
                        path,
                        {"kind": "SCENE_COMMAND", "request_digest": fingerprint(req)},
                    )
                except BaseException:
                    shutil.rmtree(path)
                    raise
            sha = _sha(relative_file(path, "conversion_bundle.json"))
            job = self.validate(key, sha, req, snapshot)
        return job["after"], {"artifact_ref": str(key), "artifact_manifest_sha256": sha}

    def _prepare(self, path, key, req, snapshot, params):
        from .working_state import state_of

        before = context_package(snapshot)
        previous = state_of(snapshot).scene_context
        after = {
            "package": before.to_record(),
            "snapshots": dict(previous.get("snapshots", {})) if previous else {},
        }
        if (
            previous is None
            and before.manifest.sources
            and req.command_id != "scene.define_aoi"
        ):
            from .scene_adoption import adopt

            after["snapshots"] = adopt(self, path, key, before)
        dependency = None
        if req.command_id == "scene.define_aoi":
            from pyproj import CRS
            from shapely.geometry import shape

            aoi = Geometry.model_validate(params["aoi"])
            geometry = shape(aoi.to_record())
            if (
                aoi.type not in {"Polygon", "MultiPolygon"}
                or geometry.is_empty
                or not geometry.is_valid
                or geometry.area <= 0
            ):
                raise SceneError("INVALID_REQUEST", reason="AOI_POLYGON_REQUIRED")
            if not CRS.from_user_input(params["crs"]).equals(
                CRS.from_user_input(before.manifest.project_crs)
            ):
                raise SceneError("CRS_REQUIRED", reason="AOI_CRS_MISMATCH")
            manifest = before.manifest.model_copy(deep=True)
            manifest.aoi, manifest.sources, manifest.admin_areas = aoi, [], []
            manifest.admin_confirmation = None
            manifest.missing_items = [
                "CONTEXT_REIMPORT_REQUIRED",
                "ADMIN_AREA_UNAVAILABLE",
                "SCENE_PACKAGE_NOT_BUILT",
            ]
            after = {
                "package": EngineeringPackage(manifest=manifest).to_record(),
                "snapshots": {},
            }
        elif req.command_id == "scene.build_package":
            if params.get("mapping_ref") is not None:
                raise SceneError(
                    "CAPABILITY_UNAVAILABLE", reason="SCENE_MAPPING_REF_NOT_REGISTERED"
                )
            after = self._build(path, key, snapshot, after, params)
        else:
            provider = "LOCAL"
            if req.command_id.startswith("scene.fetch_"):
                role = "roads" if req.command_id == "scene.fetch_roads" else "buildings"
                provider = params["provider"]
                ref = self.local.get(role) if provider == "LOCAL" else None
                if provider == "LOCAL" and ref is None:
                    raise SceneError(
                        "CAPABILITY_UNAVAILABLE",
                        reason="LOCAL_FETCH_SOURCE_NOT_REGISTERED",
                    )
            else:
                role, ref = params["role"], params["source_ref"]
            if provider == "OSM":
                from .scene_osm import acquire

                root, resource, mapping = acquire(self, snapshot, role)
                ref = resource.source_ref
            else:
                resource = self.resources.get(ref)
                if resource is None:
                    raise SceneError("INVALID_REQUEST", reason="SOURCE_REF_UNKNOWN")
                root, mapping = self.root, self.mappings[ref]
            service = self.service(snapshot, root, [resource])
            preview = service.prepare_context(
                ref,
                role,
                mapping,
                CRSDecision(project_crs=service.project_crs, confirmed=True),
                cancelled=cancelled,
            )
            built = service.build_scene_package(
                [preview], path / "source", cancelled=cancelled
            )
            # Replace this context source only; engineering source UUID overlap
            # is rejected by the detached overlay before any G3 publication.
            source_id = str(preview.source.source_uuid)
            old_ids = {
                x.fw_uuid for x in before.context if str(x.source_uuid) == source_id
            }
            old_ids |= {
                x.fw_uuid
                for x in before.manifest.admin_areas
                if str(x.source_uuid) == source_id
            }
            merged = before.to_record()
            incoming = built.package.to_record()
            merged["context"] = [
                x for x in merged["context"] if x["source_uuid"] != source_id
            ] + incoming["context"]
            merged["evidence"] = [
                x for x in merged["evidence"] if x["source_uuid"] != source_id
            ] + incoming["evidence"]
            merged["issues"] = [
                x
                for x in merged["issues"]
                if not set(x["object_uuids"]) & {str(y) for y in old_ids}
            ] + incoming["issues"]
            manifest = merged["manifest"]
            manifest["sources"] = [
                x for x in manifest["sources"] if x["source_uuid"] != source_id
            ] + incoming["manifest"]["sources"]
            manifest["admin_areas"] = [
                x for x in manifest["admin_areas"] if x["source_uuid"] != source_id
            ] + incoming["manifest"]["admin_areas"]
            manifest["admin_confirmation"] = None
            for area in manifest["admin_areas"]:
                area["confirmed"] = False
            manifest["missing_items"] = sorted(
                (
                    set(manifest["missing_items"])
                    | set(incoming["manifest"]["missing_items"])
                    | {"SCENE_PACKAGE_NOT_BUILT"}
                )
                - {"CONTEXT_REIMPORT_REQUIRED"}
            )
            if manifest["admin_areas"]:
                manifest["missing_items"] = sorted(
                    (set(manifest["missing_items"]) - {"ADMIN_AREA_UNAVAILABLE"})
                    | {"ADMIN_CONFIRMATION_REQUIRED"}
                )
            after["package"] = require_context_only(merged).to_record()
            after["snapshots"][source_id] = {
                "artifact_ref": str(key),
                "manifest_sha256": _sha(built.path / "scene_manifest.json"),
                "resource": resource.to_record(),
                "mapping": mapping,
            }
            dependency = {
                "provider": provider,
                "source_ref": ref,
                "hashes": preview.file_hashes,
                "resource": resource.to_record(),
            }
        return {
            "request_digest": fingerprint(req),
            "registration_digest": self.binding(),
            "before_digest": fingerprint(before),
            "after": after,
            "live_input": dependency,
        }

    def _build(self, path, key, snapshot, state, params):
        package = require_context_only(state["package"])
        source_ids = [str(x) for x in params["source_uuids"]]
        if len(source_ids) != len(set(source_ids)):
            raise SceneError(
                "INVALID_REQUEST", reason="DUPLICATE_SCENE_SOURCE_SELECTION"
            )
        selected = set(source_ids) or {
            str(x.source_uuid) for x in package.manifest.sources
        }
        if not selected or not selected <= {
            str(x.source_uuid) for x in package.manifest.sources
        }:
            raise SceneError("NOT_FOUND", reason="SCENE_SOURCE_SELECTION_INVALID")
        inputs = path / "inputs"
        resources, mappings, decisions = [], {}, {}
        for source_id in sorted(selected):
            saved = state["snapshots"].get(source_id)
            if saved is None:
                raise SceneError(
                    "CAPABILITY_UNAVAILABLE", reason="SCENE_SNAPSHOT_ADOPTION_REQUIRED"
                )
            subdir = saved.get("package_subdir", "source")
            if subdir not in {"source", "baseline"}:
                raise SceneError(
                    "INVALID_REQUEST", reason="SCENE_SNAPSHOT_REFERENCE_UNSAFE"
                )
            origin = (
                artifact_root(self.host.workspace_path, saved["artifact_ref"]) / subdir
            )
            if (
                _sha(relative_file(origin, "scene_manifest.json"))
                != saved["manifest_sha256"]
            ):
                raise SceneError(
                    "VERSION_CONFLICT", reason="SCENE_SOURCE_SNAPSHOT_CHANGED"
                )
            loaded = load_scene_package(origin)
            declaration = _read_json(origin / "scene_manifest.json")
            prefix = "sources/" + source_id + "/"
            for name in declaration["files"]:
                check()
                if name.startswith(prefix):
                    target = inputs / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(relative_file(origin, name), target)
                    if _sha(target) != declaration["files"][name]["sha256"]:
                        raise SceneError(
                            "VERSION_CONFLICT", reason="SCENE_SOURCE_COPY_CHANGED"
                        )
            resource = ContextResource.model_validate(saved["resource"])
            source = next(
                x
                for x in loaded.package.manifest.sources
                if str(x.source_uuid) == source_id
            )
            resource.path = prefix + source.source_name
            resources.append(resource)
            mappings[resource.source_ref] = saved["mapping"]
            # Original files intentionally retain their undeclared source CRS.
            # Reuse the decision pinned in the verified source package; the
            # service rechecks its project CRS, confirmation and source conflict.
            decisions[resource.source_ref] = CRSDecision.model_validate(
                source.crs_decision
            )
        service = self.service(snapshot, inputs, resources)
        previews = [
            service.prepare_context(
                x.source_ref,
                x.role,
                mappings[x.source_ref],
                decisions[x.source_ref],
                cancelled=cancelled,
            )
            for x in resources
        ]
        confirmation = (
            AdminConfirmation(
                admin_area_uuid=params["admin_area_uuid"],
                actor_id=self.host.actor_id,
                confirmed=True,
                reason="Explicit approved scene.build_package selection",
            )
            if params["confirm_admin"]
            else None
        )
        built = service.build_scene_package(
            previews,
            path / "source",
            admin_confirmation=confirmation,
            cancelled=cancelled,
        )
        return {
            "package": built.package.to_record(),
            "snapshots": {
                source_id: {
                    **state["snapshots"][source_id],
                    "artifact_ref": str(key),
                    "package_subdir": "source",
                    "manifest_sha256": _sha(built.path / "scene_manifest.json"),
                }
                for source_id in sorted(selected)
            },
            "built_artifact_ref": str(key),
            "built_manifest_sha256": _sha(built.path / "scene_manifest.json"),
        }


def committed_scene_package(workspace, bindings, execution_id, actor_id):
    from cad2gis.commands.execution_store import ExecutionStore

    store = ExecutionStore(Path(workspace) / "review/command_execution.sqlite")
    project = store.project()
    if project is None or project["identity_namespace_digest"] != fingerprint(
        [
            str(bindings.project_uuid),
            bindings.dataset_id,
        ]
    ):
        raise SceneError("CONTEXT_MISMATCH")
    record = store.get(UUID(str(execution_id)))
    if (
        record is None
        or record["state"] != "COMPLETED"
        or record["result"]["status"] != "SUCCEEDED"
    ):
        raise SceneError("NOT_FOUND")
    req = record["intent"]["request"]
    if (req["command_id"], req["actor_id"], req["context"]["project_uuid"]) != (
        "scene.build_package",
        actor_id,
        str(bindings.project_uuid),
    ):
        raise SceneError("CONTEXT_MISMATCH")
    entry = record["plan"]["native_semantic"]["scene_preparation"]
    root = artifact_root(workspace, entry["artifact_ref"])
    if (
        _sha(relative_file(root, "conversion_bundle.json"))
        != entry["artifact_manifest_sha256"]
    ):
        raise SceneError("VERSION_CONFLICT", reason="SCENE_PACKAGE_CHANGED")
    verify_artifacts(root)
    result = load_scene_package(root / "source")
    if (result.package.manifest.project_uuid, result.package.manifest.scene_uuid) != (
        bindings.project_uuid,
        UUID(req["context"]["scene_uuid"]),
    ):
        raise SceneError("CONTEXT_MISMATCH")
    return result
