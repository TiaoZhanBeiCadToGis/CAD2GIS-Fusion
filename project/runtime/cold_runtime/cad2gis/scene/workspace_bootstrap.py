"""Trusted public-input bootstrap into the existing native workspace and host.

This is a domain creation entry point, not a shared scene WRITE handler. It
reuses the native generator/writer; later edits retain the existing G3 boundary.
"""

import shutil
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import Literal
from uuid import UUID, uuid4

from pydantic import StrictInt
from pyogrio.errors import DataLayerError, DataSourceError

from cad2gis.commands.adapters.survey import _sha, json_value, reject_hidden_assignment
from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.models import WireModel
from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import (
    load_engineering_workspace,
    write_engineering_workspace,
)
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.unified_pipeline import (
    UnifiedDesignRequest,
    run_unified_assisted_design,
)
from cad2gis.survey_scenarios import load_public_survey_input
from cad2gis.survey_scenarios.models import (
    ProjectedSurveyScenario,
    ScenarioError,
    TransformationRecord,
)

from .conversion_artifacts import freeze_artifacts, relative_file, verify_artifacts
from .importers import require_static_database
from .models import EIGHT_LAYERS, Digest, Text, fingerprint
from .package import _json, _read_json, load_scene_package
from .service import CRSDecision, SceneError, check_cancelled


class WorkspaceSurveyResource(WireModel):
    source_ref: Text
    path: Text
    project_id: Literal["EJA02-MRJ02"]
    random_seed: StrictInt = 301


class WorkspaceCreationPreview(WireModel):
    preview_id: UUID
    project_uuid: UUID
    scene_uuid: UUID
    source_ref: Text
    scope_digest: Digest
    input_digest: Digest
    artifact_digest: Digest
    source_sha256: Digest
    project_crs: Text
    premise_count: StrictInt
    demand_total: StrictInt
    option_keys: list[Text]
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"]
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False


def _safe_directory(value, *, exists=True):
    path = Path(value).absolute()
    if path.is_symlink() or any(p.is_symlink() for p in path.parents):
        raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_PATH_UNSAFE")
    result = path.resolve(strict=exists)
    if exists and not result.is_dir():
        raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_DIRECTORY_REQUIRED")
    return result


def _configuration(root):
    root = _safe_directory(root)
    files = {}
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_CONFIG_UNSAFE")
        if p.is_file() and p.suffix.casefold() in {".yaml", ".yml", ".json", ".csv"}:
            files[p.relative_to(root).as_posix()] = _sha(p)
    if not files:
        raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_CONFIG_REQUIRED")
    return files


def _copy_declared(root, destination, files, *, cancelled=None):
    """Copy the pinned dependency set rather than traversing a source folder."""
    for relative, expected in sorted(files.items()):
        check_cancelled(cancelled)
        original = relative_file(root, relative)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, target)
        if _sha(target) != expected:
            raise SceneError("VERSION_CONFLICT", reason="BOOTSTRAP_INPUT_CHANGED")


def _verify_staged(staged, approved):
    paths = list(staged.rglob("*"))
    actual = {p.relative_to(staged).as_posix() for p in paths if p.is_file()}
    if any(p.is_symlink() for p in paths) or actual != set(approved):
        raise SceneError("PREVIEW_MISMATCH", reason="BOOTSTRAP_COPY_CHANGED")
    for name, record in approved.items():
        path = relative_file(staged, name)
        if (
            path.stat().st_size != record["size_bytes"]
            or _sha(path) != record["sha256"]
        ):
            raise SceneError("PREVIEW_MISMATCH", reason="BOOTSTRAP_COPY_CHANGED")


def _public_request(manifest, resource, config_root, generated_at):
    """Never load full designs, evaluation truth, or correspondence tables."""
    from pyproj import CRS

    public = load_public_survey_input(manifest)
    roles = {x["role"]: x["path"] for x in public.manifest["files"]}
    gpkg = relative_file(manifest.parent, roles["PUBLIC_GIS"])
    require_static_database(gpkg)
    for name, frame in public.layers.items():
        for _, row in frame.iterrows():
            reject_hidden_assignment(
                name,
                {
                    str(k): json_value(v)
                    for k, v in row.items()
                    if k != frame.geometry.name
                },
            )
    declared = {
        CRS.from_user_input(f.crs).to_string()
        for f in public.layers.values()
        if f.crs is not None
    }
    if len(declared) != 1 or any(
        f.crs is None for f in public.layers.values() if not f.empty
    ):
        raise SceneError("CRS_REQUIRED", reason="BOOTSTRAP_PUBLIC_CRS_REQUIRED")
    transformations = ()
    if "PUBLIC_TRANSFORMATIONS" in roles:
        values = _read_json(
            relative_file(manifest.parent, roles["PUBLIC_TRANSFORMATIONS"])
        )
        transformations = tuple(
            TransformationRecord(
                **(x | {"parameters": tuple(tuple(p) for p in x.get("parameters", ()))})
            )
            for x in values
        )
    masks = tuple(
        sorted(
            set((public.survey_context or {}).get("masked_fields", ()))
            | {"IMB.BPE_CODE"}
        )
    )
    scenario = ProjectedSurveyScenario(
        scenario_id=public.scenario_id,
        profile_id=public.profile_id,
        random_seed=resource.random_seed,
        public_layers=MappingProxyType(
            {k: public.layers[k].copy(deep=True) for k in EIGHT_LAYERS}
        ),
        hidden_layers=MappingProxyType(
            {k: public.layers[k].iloc[0:0].copy(deep=True) for k in EIGHT_LAYERS}
        ),
        evidence=public.evidence,
        correspondences=(),
        masked_fields=masks,
        source_fingerprints=MappingProxyType(
            {"PUBLIC_SURVEY_GPKG": _sha(gpkg).upper()}
        ),
        semantic_digest=public.semantic_digest,
        transformations=transformations,
    )
    return (
        UnifiedDesignRequest(resource.project_id, scenario, config_root, generated_at),
        gpkg,
        next(iter(declared)),
    )


def _scene_binding(path, *, project_uuid, scene_uuid, sample_kind, crs):
    from pyproj import CRS

    loaded = load_scene_package(path)
    manifest = loaded.package.manifest
    if (manifest.project_uuid, manifest.scene_uuid, manifest.sample_kind) != (
        project_uuid,
        scene_uuid,
        sample_kind,
    ):
        raise SceneError("CONTEXT_MISMATCH", reason="BOOTSTRAP_SCENE_SCOPE_MISMATCH")
    if (
        not manifest.crs_confirmed
        or not manifest.project_crs
        or not CRS.from_user_input(manifest.project_crs).equals(
            CRS.from_user_input(crs)
        )
    ):
        raise SceneError("CRS_REQUIRED", reason="BOOTSTRAP_SCENE_CRS_MISMATCH")
    return {
        "manifest_sha256": _sha(Path(path) / "scene_manifest.json"),
        "business_digest": loaded.business_digest,
    }


class WorkspaceBootstrapService:
    """Owner-registered sources and outputs; request parameters never choose paths."""

    def __init__(
        self,
        project_uuid,
        dataset_id,
        resource_root,
        resources,
        *,
        config_root,
        scratch_root,
        workspace_root,
        actor_id,
        allowed_channel,
        sample_kind,
        scene_package=None,
        scene_uuid=None,
        generated_at=None,
    ):
        if allowed_channel == "AGENT":
            raise SceneError("AGENT_FORBIDDEN")
        if (
            allowed_channel not in {"QGIS", "SCRIPT"}
            or not isinstance(actor_id, str)
            or not actor_id.strip()
        ):
            raise SceneError("INVALID_REQUEST", reason="TRUSTED_CREATOR_REQUIRED")
        self.bindings = IdentityBindings(project_uuid, dataset_id, scene_uuid=scene_uuid)
        if sample_kind not in {"REAL", "SYNTHETIC_TEST"}:
            raise SceneError("INVALID_REQUEST", reason="SAMPLE_KIND_REQUIRED")
        self.root = _safe_directory(resource_root)
        self.config_root = _safe_directory(config_root)
        self.scratch_root = _safe_directory(scratch_root, exists=False)
        self.workspace_root = _safe_directory(workspace_root, exists=False)
        self.scene_package = (
            _safe_directory(scene_package) if scene_package is not None else None
        )
        outputs = [self.scratch_root, self.workspace_root]
        sources = [self.root, self.config_root] + (
            [self.scene_package] if self.scene_package else []
        )
        if any(
            a.is_relative_to(b) or b.is_relative_to(a) for a in outputs for b in sources
        ) or any(
            a.is_relative_to(b) or b.is_relative_to(a)
            for i, a in enumerate(outputs)
            for b in outputs[i + 1 :]
        ):
            raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_STORAGE_OVERLAP")
        self.resources = {
            r.source_ref: WorkspaceSurveyResource.model_validate(r.to_record())
            for r in resources
        }
        if len(self.resources) != len(resources):
            raise SceneError("INVALID_REQUEST", reason="DUPLICATE_SOURCE_REF")
        self.project_uuid, self.dataset_id = project_uuid, dataset_id
        self.actor_id, self.allowed_channel, self.sample_kind = (
            actor_id,
            allowed_channel,
            sample_kind,
        )
        self.generated_at = generated_at or datetime.now(timezone.utc)
        if self.generated_at.tzinfo is None or self.generated_at.utcoffset() is None:
            raise SceneError("INVALID_REQUEST", reason="TIMEZONE_REQUIRED")
        self._issued = {}

    def _scope(self, configuration=None):
        return fingerprint(
            {
                "project_uuid": str(self.project_uuid),
                "dataset_id": self.dataset_id,
                "assigned_scene_uuid": str(self.bindings.scene_uuid) if self.bindings.scene_uuid else None,
                "sources": {k: v.to_record() for k, v in self.resources.items()},
                "resource_root": str(self.root),
                "config_root": str(self.config_root),
                "configuration": _configuration(self.config_root)
                if configuration is None
                else configuration,
                "scratch_root": str(self.scratch_root),
                "workspace_root": str(self.workspace_root),
                "actor": self.actor_id,
                "channel": self.allowed_channel,
                "sample_kind": self.sample_kind,
                "scene_package": str(self.scene_package)
                if self.scene_package
                else None,
                "generated_at": self.generated_at.isoformat(),
            }
        )

    def _inputs(self, source_ref):
        resource = self.resources.get(source_ref)
        if resource is None:
            raise SceneError("INVALID_REQUEST", reason="SOURCE_REF_UNKNOWN")
        manifest = relative_file(self.root, resource.path)
        if any(
            p.casefold() in {"hidden_truth", "ground_truth"} for p in manifest.parts
        ):
            raise SceneError("INVALID_REQUEST", reason="PUBLIC_REFERENCE_UNSAFE")
        record = _read_json(manifest)
        if not isinstance(record, dict) or not isinstance(record.get("files"), list):
            raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_MANIFEST_INVALID")
        files = {resource.path: _sha(manifest)}
        roles = set()
        for item in record["files"]:
            if not isinstance(item, dict):
                raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_MANIFEST_INVALID")
            role = item.get("role")
            if (
                not isinstance(role, str)
                or not role.startswith("PUBLIC_")
                or any(x in role.upper() for x in ("HIDDEN", "TRUTH"))
                or role in roles
            ):
                raise SceneError("INVALID_REQUEST", reason="PUBLIC_ROLE_INVALID")
            roles.add(role)
            p = relative_file(manifest.parent, item["path"])
            if any(x.casefold() in {"hidden_truth", "ground_truth"} for x in p.parts):
                raise SceneError("INVALID_REQUEST", reason="PUBLIC_REFERENCE_UNSAFE")
            actual = _sha(p)
            if actual.upper() != item.get("sha256") or p.stat().st_size != item.get(
                "size"
            ):
                raise SceneError("VERSION_CONFLICT", reason="BOOTSTRAP_SOURCE_CHANGED")
            files[p.relative_to(self.root).as_posix()] = actual
        if not {"PUBLIC_GIS", "PUBLIC_EVIDENCE"} <= roles:
            raise SceneError(
                "INVALID_REQUEST", reason="BOOTSTRAP_PUBLIC_PAYLOAD_REQUIRED"
            )
        return resource, manifest, files

    def prepare(self, source_ref, crs_decision, *, cancelled=None):
        job = None
        try:
            check_cancelled(cancelled)
            decision = CRSDecision.model_validate(crs_decision.to_record())
            if not decision.confirmed:
                raise SceneError("CRS_REQUIRED")
            configuration = _configuration(self.config_root)
            scope = self._scope(configuration)
            resource, _manifest, files = self._inputs(source_ref)
            self.scratch_root.mkdir(parents=True, exist_ok=True)
            key = uuid4()
            job = self.scratch_root / str(key)
            job.mkdir()
            inputs = job / "inputs"
            inputs.mkdir()
            # Snapshot only declared public payloads, never sibling truth folders.
            _copy_declared(self.root, inputs, files, cancelled=cancelled)
            private_config = job / "config"
            _copy_declared(
                self.config_root, private_config, configuration, cancelled=cancelled
            )
            request, gpkg, crs = _public_request(
                inputs / resource.path, resource, private_config, self.generated_at
            )
            from pyproj import CRS

            if not CRS.from_user_input(decision.project_crs).equals(
                CRS.from_user_input(crs)
            ):
                raise SceneError(
                    "CRS_REQUIRED", reason="BOOTSTRAP_CRS_CONFIRMATION_MISMATCH"
                )
            if decision.source_crs and not CRS.from_user_input(
                decision.source_crs
            ).equals(CRS.from_user_input(crs)):
                raise SceneError("CRS_REQUIRED", reason="BOOTSTRAP_SOURCE_CRS_MISMATCH")
            scene_uuid = self.bindings.resolve("scene", request.scenario.scenario_id)
            scene_info = (
                _scene_binding(
                    self.scene_package,
                    project_uuid=self.project_uuid,
                    scene_uuid=scene_uuid,
                    sample_kind=self.sample_kind,
                    crs=crs,
                )
                if self.scene_package
                else None
            )
            check_cancelled(cancelled)
            result = run_unified_assisted_design(request)
            check_cancelled(cancelled)
            if not result.option_count:
                raise SceneError(
                    "CAPABILITY_UNAVAILABLE",
                    reason="BOOTSTRAP_GENERATION_BLOCKED",
                    missing_items=list(result.blocked_reason_codes),
                )
            options = build_engineering_options(
                result,
                load_candidate_scoring_policy(
                    private_config / "design/eja02_candidate_scoring_v1.yaml"
                ),
            )
            workspace = job / "workspace"
            write_engineering_workspace(
                result,
                options,
                gpkg,
                workspace,
                output_crs=crs,
                generated_at=self.generated_at,
            )
            bootstrap = workspace / "bootstrap"
            bootstrap.mkdir()
            shutil.move(str(inputs), str(bootstrap / "inputs"))
            shutil.move(str(private_config), str(bootstrap / "config"))
            if self.scene_package:
                scene_manifest = _read_json(
                    relative_file(self.scene_package, "scene_manifest.json")
                )
                scene_files = {
                    name: record["sha256"]
                    for name, record in scene_manifest["files"].items()
                }
                scene_files["scene_manifest.json"] = scene_info["manifest_sha256"]
                _copy_declared(
                    self.scene_package,
                    bootstrap / "scene",
                    scene_files,
                    cancelled=cancelled,
                )
                copied = _scene_binding(
                    bootstrap / "scene",
                    project_uuid=self.project_uuid,
                    scene_uuid=scene_uuid,
                    sample_kind=self.sample_kind,
                    crs=crs,
                )
                if copied != scene_info:
                    raise SceneError(
                        "VERSION_CONFLICT", reason="BOOTSTRAP_SCENE_CHANGED"
                    )
            _json(
                bootstrap / "creation.json",
                {
                    "format_version": "1.0",
                    "preview_id": str(key),
                    "project_uuid": str(self.project_uuid),
                    "dataset_id": self.dataset_id,
                    "scene_uuid": str(scene_uuid),
                    "resource": resource.to_record(),
                    "source_ref": source_ref,
                    "sample_kind": self.sample_kind,
                    "actor_id": self.actor_id,
                    "generated_at": self.generated_at.isoformat(),
                    "project_crs": crs,
                    "scene": scene_info,
                    "publication_status": "NOT_PUBLISHED",
                    "construction_grade": False,
                },
            )
            freeze_artifacts(
                bootstrap,
                {
                    "purpose": "PUBLIC_WORKSPACE_BOOTSTRAP",
                    "project_uuid": str(self.project_uuid),
                    "dataset_id": self.dataset_id,
                },
            )
            freeze_artifacts(
                job,
                {
                    "purpose": "PUBLIC_WORKSPACE_CREATION_PREVIEW",
                    "preview_id": str(key),
                },
            )
            check_cancelled(cancelled)
            if scope != self._scope() or files != self._inputs(source_ref)[2]:
                raise SceneError("VERSION_CONFLICT", reason="BOOTSTRAP_INPUT_CHANGED")
            preview = WorkspaceCreationPreview(
                preview_id=key,
                project_uuid=self.project_uuid,
                scene_uuid=scene_uuid,
                source_ref=source_ref,
                scope_digest=scope,
                input_digest=fingerprint(files),
                artifact_digest=_sha(job / "conversion_bundle.json"),
                source_sha256=_sha(workspace / "facts/source_facts.gpkg"),
                project_crs=crs,
                premise_count=len(request.scenario.public_layers["IMB"]),
                demand_total=int(
                    request.scenario.public_layers["IMB"]["NB_LOC_TOT"].sum()
                ),
                option_keys=[
                    x.option_key for x in load_engineering_workspace(workspace).options
                ],
                sample_kind=self.sample_kind,
            )
            self._issued[key] = fingerprint(preview)
            return preview
        except SceneError:
            if job is not None:
                self._discard(job)
            raise
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            ScenarioError,
            DataLayerError,
            DataSourceError,
        ) as exc:
            if job is not None:
                self._discard(job)
            raise SceneError(
                "IMPORT_FAILED", reason="BOOTSTRAP_PREPARATION_FAILED"
            ) from exc

    def _discard(self, job):
        job = Path(job)
        if job.is_symlink() or job.parent.resolve() != self.scratch_root.resolve():
            raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_PATH_UNSAFE")
        if job.exists():
            shutil.rmtree(job)

    def create(self, preview, *, approved_by, reason, cancelled=None):
        try:
            check_cancelled(cancelled)
            if (
                approved_by != self.actor_id
                or not isinstance(reason, str)
                or not reason.strip()
            ):
                raise SceneError("APPROVAL_REQUIRED")
            preview = WorkspaceCreationPreview.model_validate(preview.to_record())
            if self._issued.get(preview.preview_id) != fingerprint(preview):
                raise SceneError("PREVIEW_MISMATCH")
            if (
                preview.scope_digest != self._scope()
                or preview.input_digest
                != fingerprint(self._inputs(preview.source_ref)[2])
            ):
                raise SceneError("VERSION_CONFLICT", reason="BOOTSTRAP_INPUT_CHANGED")
            workspace = relative_file(
                self.scratch_root,
                f"{preview.preview_id}/workspace/workspace_manifest.json",
            ).parent
            job = workspace.parent
            bootstrap = workspace / "bootstrap"
            if (
                _sha(relative_file(job, "conversion_bundle.json"))
                != preview.artifact_digest
            ):
                raise SceneError("PREVIEW_MISMATCH", reason="BOOTSTRAP_PREVIEW_CHANGED")
            try:
                pins = verify_artifacts(job)
            except SceneError as exc:
                raise SceneError(
                    "PREVIEW_MISMATCH", reason="BOOTSTRAP_PREVIEW_CHANGED"
                ) from exc
            load_engineering_workspace(workspace)
            creation = _read_json(relative_file(bootstrap, "creation.json"))
            if (
                creation["scene"] is not None
                and _scene_binding(
                    self.scene_package,
                    project_uuid=self.project_uuid,
                    scene_uuid=preview.scene_uuid,
                    sample_kind=self.sample_kind,
                    crs=preview.project_crs,
                )
                != creation["scene"]
            ):
                raise SceneError("VERSION_CONFLICT", reason="BOOTSTRAP_SCENE_CHANGED")
            root = _safe_directory(self.workspace_root, exists=False)
            destination = root / str(self.project_uuid)
            if destination.exists() or destination.is_symlink():
                raise SceneError("TRANSACTION_FAILED", reason="DESTINATION_EXISTS")
            root.mkdir(parents=True, exist_ok=True)
            approved = {
                item["path"].removeprefix("workspace/"): item
                for item in pins["files"]
                if item["path"].startswith("workspace/")
            }
            with TemporaryDirectory(prefix=".bootstrap-", dir=root) as temporary:
                staged = Path(temporary) / "workspace"
                shutil.copytree(workspace, staged)
                _verify_staged(staged, approved)
                # Reopen all native records and lineage before the publication point.
                registration = open_created_project(
                    staged,
                    project_uuid=self.project_uuid,
                    dataset_id=self.dataset_id,
                    runtime_root=root / "runtime" / str(self.project_uuid),
                )
                registration.open(
                    actor_id=self.actor_id, channel=self.allowed_channel
                ).refresh()
                _verify_staged(staged, approved)
                check_cancelled(cancelled)
                if (
                    preview.scope_digest != self._scope()
                    or preview.input_digest
                    != fingerprint(self._inputs(preview.source_ref)[2])
                ):
                    raise SceneError(
                        "VERSION_CONFLICT", reason="BOOTSTRAP_INPUT_CHANGED"
                    )
                if (
                    creation["scene"] is not None
                    and _scene_binding(
                        self.scene_package,
                        project_uuid=self.project_uuid,
                        scene_uuid=preview.scene_uuid,
                        sample_kind=self.sample_kind,
                        crs=preview.project_crs,
                    )
                    != creation["scene"]
                ):
                    raise SceneError(
                        "VERSION_CONFLICT", reason="BOOTSTRAP_SCENE_CHANGED"
                    )
                # Construct the relocated value before commit; do not report a
                # post-commit read failure as though creation never happened.
                committed = replace(
                    registration,
                    workspace_path=destination,
                    generation_template=replace(
                        registration.generation_template,
                        config_root=destination / "bootstrap/config",
                    ),
                    context_scene_path=destination / "bootstrap/scene"
                    if registration.context_scene_path
                    else None,
                    public_survey_manifest_path=destination
                    / "bootstrap/inputs"
                    / creation["resource"]["path"],
                )
                check_cancelled(cancelled)
                staged.rename(destination)
            return committed
        except SceneError:
            raise
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            ScenarioError,
            DataLayerError,
            DataSourceError,
        ) as exc:
            raise SceneError(
                "TRANSACTION_FAILED", reason="BOOTSTRAP_CREATION_FAILED"
            ) from exc


def open_created_project(path, *, project_uuid, dataset_id, runtime_root):
    """Rebuild registration from local snapshots, with externally trusted identity."""
    from cad2gis.commands.adapters.working_state import ProjectCrsConfirmation
    from cad2gis.commands.host import ProjectHostRegistration

    try:
        root = _safe_directory(path)
        bootstrap = root / "bootstrap"
        pins = verify_artifacts(bootstrap)
        creation = _read_json(relative_file(bootstrap, "creation.json"))
        if (creation["project_uuid"], creation["dataset_id"]) != (
            str(project_uuid),
            dataset_id,
        ) or pins["metadata"] != {
            "purpose": "PUBLIC_WORKSPACE_BOOTSTRAP",
            "project_uuid": str(project_uuid),
            "dataset_id": dataset_id,
        }:
            raise SceneError("CONTEXT_MISMATCH", reason="BOOTSTRAP_IDENTITY_MISMATCH")
        if (
            creation["format_version"] != "1.0"
            or creation["publication_status"] != "NOT_PUBLISHED"
            or creation["construction_grade"] is not False
        ):
            raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_MANIFEST_INVALID")
        resource = WorkspaceSurveyResource.model_validate(creation["resource"])
        request, _, crs = _public_request(
            relative_file(bootstrap / "inputs", resource.path),
            resource,
            bootstrap / "config",
            datetime.fromisoformat(creation["generated_at"]),
        )
        workspace = load_engineering_workspace(root)
        if (
            workspace.project_id != request.project_id
            or workspace.scenario_id != request.scenario.scenario_id
            or workspace.output_crs != crs
        ):
            raise SceneError("CONTEXT_MISMATCH", reason="BOOTSTRAP_WORKSPACE_MISMATCH")
        bindings = IdentityBindings(project_uuid, dataset_id,
                                    scene_uuid=UUID(creation["scene_uuid"]) if creation.get("scene_uuid") else None)
        scene = bootstrap / "scene" if creation["scene"] else None
        if (
            scene
            and _scene_binding(
                scene,
                project_uuid=project_uuid,
                scene_uuid=bindings.resolve("scene", workspace.scenario_id),
                sample_kind=creation["sample_kind"],
                crs=crs,
            )
            != creation["scene"]
        ):
            raise SceneError("VERSION_CONFLICT", reason="BOOTSTRAP_SCENE_CHANGED")
        runtime = _safe_directory(runtime_root, exists=False)
        if runtime.is_relative_to(root) or root.is_relative_to(runtime):
            raise SceneError("INVALID_REQUEST", reason="BOOTSTRAP_RUNTIME_OVERLAP")
        for name in ["scratch", "exports", "generation"]:
            (runtime / name).mkdir(parents=True, exist_ok=True)
        return ProjectHostRegistration(
            workspace_path=root,
            bindings=bindings,
            sample_kind=creation["sample_kind"],
            scratch_root=runtime / "scratch",
            export_root=runtime / "exports",
            generation_root=runtime / "generation",
            generation_template=request,
            context_scene_path=scene,
            public_survey_manifest_path=bootstrap / "inputs" / resource.path,
            project_crs_confirmation=ProjectCrsConfirmation(
                project_crs=crs,
                confirmed_by=creation["actor_id"],
                provenance_ref="PUBLIC_WORKSPACE_BOOTSTRAP",
                evidence_digest=_sha(workspace.source_gpkg),
            ),
        )
    except SceneError:
        raise
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        ScenarioError,
        DataLayerError,
        DataSourceError,
    ) as exc:
        raise SceneError("IMPORT_FAILED", reason="BOOTSTRAP_REOPEN_FAILED") from exc
