"""Trusted pre-survey scene registration, without a fabricated native design.

The immutable baseline is a scene source adapter for the existing G3 store.
AOI and imports still require the ordinary exact preview and approval.
"""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import UUID

from cad2gis.commands.adapters.review import ReviewProjectService
from cad2gis.commands.adapters.scene_artifacts import (
    SceneCommandRegistration,
    committed_scene_package,
    safe_directory,
)
from cad2gis.commands.adapters.scene_commands import SceneCommandMixin
from cad2gis.commands.adapters.survey import _sha
from cad2gis.commands.adapters.working import WorkingProjectService
from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.client import ClientError, CommandClient
from cad2gis.commands.real import ReadSnapshot
from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.commands.v1_12 import (
    CommandExecutionV1_12,
    CommandPreviewV1_12,
    CommandReceiptV1_12,
    CommandRequestV1_12,
    CommandResultV1_12,
)

from .models import EngineeringPackage, SceneManifest, VersionSet, fingerprint
from .package import _json, _read_json
from .service import CRSDecision, SceneError, check_cancelled


class SceneOnlyProjectService(SceneCommandMixin, WorkingProjectService):
    request_type = CommandRequestV1_12
    execution_type = CommandExecutionV1_12
    preview_type = CommandPreviewV1_12
    receipt_type = CommandReceiptV1_12
    result_type = CommandResultV1_12
    review_commands = frozenset({"project.migrate_review"})
    write_commands = review_commands

    def __init__(self, *args, baseline_digest, scene_uuid, **kwargs):
        self.baseline_digest = baseline_digest
        self.scene_uuid = scene_uuid
        super().__init__(*args, **kwargs)

    def _baseline(self):
        path = self.workspace_path / "scene_host.json"
        if path.is_symlink() or _sha(path) != self.baseline_digest:
            raise SceneError("VERSION_CONFLICT", reason="SCENE_BASELINE_CHANGED")
        data = _read_json(path)
        if (data["project_uuid"], data["dataset_id"], data["sample_kind"]) != (
            str(self.bindings.project_uuid), self.bindings.dataset_id, self.sample_kind
        ):
            raise SceneError("CONTEXT_MISMATCH")
        from cad2gis.commands.adapters.scene_state import require_context_only

        package = require_context_only(data["package"])
        if (data["scene_uuid"], package.manifest.project_uuid,
            package.manifest.scene_uuid, package.manifest.sample_kind) != (
            str(self.scene_uuid), self.bindings.project_uuid, self.scene_uuid, self.sample_kind
        ):
            raise SceneError("CONTEXT_MISMATCH")
        return data

    def _source(self):
        data = self._baseline()
        package = EngineeringPackage.model_validate(data["package"])
        return ReadSnapshot(
            package=package,
            project_missing_items=["PUBLIC_SURVEY_REQUIRED"],
            design_missing_items=["PUBLIC_SURVEY_REQUIRED", "ENGINEERING_CANDIDATES_REQUIRED"],
            source_binding={
                "scene_host_baseline": self.baseline_digest,
                "scene_missing_items": package.manifest.missing_items,
            },
        )

    def _native(self, *, write=False):
        # This is explicitly a source/journal adapter, never an engineering
        # review session. Only migration and WORKING scene operations reach it.
        data = self._baseline()
        digest = fingerprint(data)
        return SimpleNamespace(
            workspace=SimpleNamespace(business_digest=digest),
            _journal_path=self.workspace_path / "review/scene_baseline",
            summary=lambda: {
                "journal_digest": fingerprint(["SCENE_BASELINE", digest]),
                "journal_event_count": 0, "revisions": {},
            },
        )

    @staticmethod
    def _engine():
        return ReviewProjectService._engine()


@dataclass(frozen=True)
class SceneHostRegistration:
    workspace_path: Path
    bindings: IdentityBindings
    sample_kind: str
    baseline_digest: str
    scene_registration: SceneCommandRegistration
    scene_uuid: UUID

    def open(self, *, actor_id, channel, contract_version="1.12", recovery_only=False):
        if contract_version != "1.12":
            raise ClientError("VERSION_CONFLICT", supported=["1.12"])
        if (not isinstance(actor_id, str) or not actor_id.strip()
            or channel not in {"QGIS", "SCRIPT", "AGENT"}):
            raise ClientError("INVALID_REQUEST", reason="TRUSTED_CLIENT_IDENTITY_REQUIRED")
        if type(recovery_only) is not bool:
            raise ClientError("INVALID_REQUEST", reason="RECOVERY_MODE_REQUIRED")
        if recovery_only and channel == "AGENT":
            raise ClientError("AGENT_FORBIDDEN")
        safe_directory(self.workspace_path)
        service = SceneOnlyProjectService(
            self.workspace_path, self.bindings, actor_id=actor_id,
            allowed_channel=channel, sample_kind=self.sample_kind,
            scratch_root=self.workspace_path / "review/scene_previews",
            baseline_digest=self.baseline_digest,
            scene_uuid=self.scene_uuid,
            scene_registration=self.scene_registration,
        )
        provider = service if recovery_only else ReviewCommandProvider(service=service)
        return CommandClient(provider, actor_id=actor_id, channel=channel,
                             contract_version=contract_version, recovery_only=recovery_only)

    def scene_package(self, execution_id, *, actor_id):
        return committed_scene_package(self.workspace_path, self.bindings, execution_id, actor_id)


def create_scene_host(workspace_path, bindings, *, scene_uuid, crs_decision,
                      sample_kind, actor_id, channel, scene_registration, cancelled=None):
    """Create an empty scene baseline at a trusted path; never import a source."""
    from pyproj import CRS

    check_cancelled(cancelled)
    if not isinstance(bindings, IdentityBindings) or not isinstance(scene_uuid, UUID):
        raise SceneError("INVALID_REQUEST", reason="ASSIGNED_SCENE_IDENTITY_REQUIRED")
    if channel == "AGENT":
        raise SceneError("AGENT_FORBIDDEN")
    if (not isinstance(actor_id, str) or not actor_id.strip()
        or channel not in {"QGIS", "SCRIPT"}
        or sample_kind not in {"REAL", "SYNTHETIC_TEST"}
        or not isinstance(scene_registration, SceneCommandRegistration)):
        raise SceneError("INVALID_REQUEST", reason="TRUSTED_SCENE_REGISTRATION_REQUIRED")
    decision = CRSDecision.model_validate(crs_decision.to_record())
    if not decision.confirmed:
        raise SceneError("CRS_REQUIRED")
    path = safe_directory(workspace_path)
    source = safe_directory(scene_registration.resource_root)
    if path.is_relative_to(source) or source.is_relative_to(path):
        raise SceneError("INVALID_REQUEST", reason="SCENE_SOURCE_STORAGE_OVERLAP")
    if path.exists():
        raise SceneError("INVALID_REQUEST", reason="SCENE_PROJECT_ALREADY_EXISTS")
    path.parent.mkdir(parents=True, exist_ok=True)
    package = EngineeringPackage(manifest=SceneManifest(
        project_uuid=bindings.project_uuid, scene_uuid=scene_uuid,
        versions=VersionSet(ruleset=scene_registration.ruleset_version,
                            producer="CAD2GIS-Fusion", source_profile="PRE_SURVEY_SCENE"),
        sample_kind=sample_kind, project_crs=CRS.from_user_input(decision.project_crs).to_string(),
        crs_confirmed=True, input_role="PUBLIC_CONTEXT", scope="CONTEXT_ONLY",
        missing_items=["AOI_REQUIRED", "ADMIN_AREA_UNAVAILABLE", "SCENE_PACKAGE_NOT_BUILT"],
        capabilities={"context.read": "READ", "engineering.write": "UNSUPPORTED"},
    ))
    record = {"project_uuid": str(bindings.project_uuid), "dataset_id": bindings.dataset_id,
              "scene_uuid": str(scene_uuid), "sample_kind": sample_kind, "actor_id": actor_id,
              "crs_decision": decision.to_record(), "package": package.to_record()}
    with TemporaryDirectory(prefix=".scene-host-", dir=path.parent) as temporary:
        staged = Path(temporary) / "project"
        staged.mkdir()
        _json(staged / "scene_host.json", record)
        host = SceneHostRegistration(staged, bindings, sample_kind,
                                     _sha(staged / "scene_host.json"), scene_registration, scene_uuid)
        # Validate complete registration before publishing even an empty root.
        host.open(actor_id=actor_id, channel=channel).refresh()
        check_cancelled(cancelled)
        staged.rename(path)
    return SceneHostRegistration(path, bindings, sample_kind, host.baseline_digest,
                                 scene_registration, scene_uuid)


def open_scene_host(workspace_path, bindings, *, scene_uuid, sample_kind, scene_registration):
    """Re-register saved data with externally assigned identity and resources."""
    if not isinstance(bindings, IdentityBindings) or not isinstance(scene_uuid, UUID):
        raise SceneError("INVALID_REQUEST", reason="ASSIGNED_SCENE_IDENTITY_REQUIRED")
    path = safe_directory(workspace_path)
    descriptor = path / "scene_host.json"
    if descriptor.is_symlink():
        raise SceneError("INVALID_REQUEST", reason="SCENE_STORAGE_UNSAFE")
    host = SceneHostRegistration(path, bindings, sample_kind, _sha(descriptor),
                                 scene_registration, scene_uuid)
    # Pure source validation; opening does not migrate or repair the G3 store.
    service = SceneOnlyProjectService(
        path, bindings, actor_id="registration-validator", allowed_channel="SCRIPT",
        sample_kind=sample_kind, scratch_root=path / "review/scene_previews",
        baseline_digest=host.baseline_digest, scene_uuid=scene_uuid,
        scene_registration=scene_registration,
    )
    source = service._source()
    project = service.store.project()
    if project is not None:
        if (project["project_uuid"], project["identity_namespace_digest"],
            project["scene_uuid"], project["sample_kind"]) != (
            str(bindings.project_uuid), fingerprint([str(bindings.project_uuid), bindings.dataset_id]),
            str(scene_uuid), sample_kind,
        ):
            raise SceneError("CONTEXT_MISMATCH")
        native = service._native()
        if (project["source_fingerprint"], project["journal_digest"], project["versions"]) != (
            native.workspace.business_digest, native.summary()["journal_digest"],
            source.package.manifest.versions.to_record(),
        ):
            raise SceneError("VERSION_CONFLICT", reason="SCENE_BASELINE_CHANGED")
    # Registration validates the immutable baseline, not the managed read view.
    # A pending command must remain reachable through recovery_only after a
    # process restart; ordinary open/read will continue to block until recovery.
    return host
