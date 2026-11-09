"""Existing1.12 scene commands over the shared, exact-approved G3 store."""

from datetime import datetime, timedelta, timezone
from uuid import uuid5

from cad2gis.commands.models import Change, ValidationSummary
from cad2gis.commands.payloads import ExecutionData, ScenePreviewData
from cad2gis.commands.registry import PARAMETER_MODELS
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError, check_cancelled

from .echo import EchoProjectService
from .scene_artifacts import (  # noqa: F401
    SCENE_WRITES,
    SceneCommandAdapter,
    SceneCommandRegistration,
)
from .scene_runtime import cancellation_scope
from .scene_state import context_package
from .working_state import overlay, state_of


def scene_summary(package):
    return {
        "business_digest": fingerprint(package),
        "manifest": package.manifest.to_record(),
        "context_count": len(package.context),
        "evidence_count": len(package.evidence),
    }


class SceneCommandMixin:
    supports_scene_context = True

    def __init__(self, *args, scene_registration=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.scene_adapter = (
            SceneCommandAdapter(scene_registration, self)
            if scene_registration is not None
            else None
        )
        self.review_commands = self.review_commands | (
            SCENE_WRITES if self.scene_adapter else set()
        )
        self.write_commands = self.write_commands | (
            SCENE_WRITES if self.scene_adapter else set()
        )
        if self.scene_adapter is not None:
            previous = self.context_bindings
            self.context_bindings = lambda: {
                **previous(),
                "scene_command_registration": self.scene_adapter.binding(),
            }

    @property
    def preview_commands(self):
        return getattr(super(), "preview_commands", set()) | (
            {"scene.resolve_admin_area"} if self.scene_adapter else set()
        )

    def _with_context(self, source):
        selected = self._working_state(self.store.project())
        if selected is not None and selected.scene_context is not None:
            # The committed detached snapshot replaces the original location.
            # Public engineering observation evidence still needs its own adapter.
            if self.public_survey_manifest_path is not None:
                from .public_lineage import attach_public_survey_snapshot

                source = attach_public_survey_snapshot(
                    source, self.public_survey_manifest_path, self.bindings
                )
            return source
        return super()._with_context(source)

    def _params(self, req):
        if (
            req.command_id in SCENE_WRITES
            or req.command_id == "scene.resolve_admin_area"
        ):
            return (
                PARAMETER_MODELS[req.command_id]
                .model_validate(req.parameters)
                .to_record()
            )
        return super()._params(req)

    def _is_extension(self, command):
        return command in SCENE_WRITES or super()._is_extension(command)

    def _draft_plan(self, native, params, snapshot):
        plan = super()._draft_plan(native, params, snapshot)
        scene = self._draft_scene(snapshot)
        if scene is None:
            return plan
        from cad2gis.design.engineering_workspace_versioning import (
            prepare_engineering_draft,
        )

        return prepare_engineering_draft(
            native, plan["content_basis"]["selected_candidate_ids"],
            actor=self.actor_id, scene_package=scene,
        )

    def _draft_scene(self, snapshot):
        state = state_of(snapshot).scene_context
        if state is None and not context_package(snapshot).manifest.sources:
            return None
        if state is None or not state.get("built_artifact_ref"):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="SCENE_PACKAGE_BUILD_REQUIRED")
        from cad2gis.scene.conversion_artifacts import relative_file
        from cad2gis.scene.package import load_scene_package

        from .scene_artifacts import artifact_root
        from .survey import _sha

        path = artifact_root(self.workspace_path, state["built_artifact_ref"]) / "source"
        if _sha(relative_file(path, "scene_manifest.json")) != state["built_manifest_sha256"]:
            raise SceneError("VERSION_CONFLICT", reason="SCENE_DRAFT_SOURCE_CHANGED")
        loaded = load_scene_package(path)
        # The engineering view deliberately has engineering versions and
        # readiness, whereas the saved context container retains its own source
        # versions/capabilities. Pin the exact committed detached context, which
        # the ordinary overlay has already validated against this project.
        if fingerprint(loaded.package) != fingerprint(state["package"]):
            raise SceneError("VERSION_CONFLICT", reason="SCENE_DRAFT_CONTEXT_CHANGED")
        return path

    def _create_draft(self, native, expected, snapshot):
        scene = self._draft_scene(snapshot)
        if scene is None:
            return super()._create_draft(native, expected, snapshot)
        from cad2gis.design.engineering_workspace_versioning import (
            create_engineering_draft,
        )

        native.select_option(expected["content_basis"]["option_key"])
        return create_engineering_draft(
            native, expected["content_basis"]["selected_candidate_ids"],
            actor=self.actor_id, scene_package=scene,
        )

    def _draft_diff(self, semantic):
        result = super()._draft_diff(semantic)
        scene = semantic["content_basis"].get("context_scene")
        if scene is not None:
            result[0].after.update(context_scene_business_digest=scene["business_digest"],
                                   context_scene_uuid=scene["scene_uuid"],
                                   context_file_count=len(scene["files"]))
        return result

    def _extension_plan(self, req, snapshot, params):
        if req.command_id not in SCENE_WRITES:
            return super()._extension_plan(req, snapshot, params)
        if self.scene_adapter is None:
            raise SceneError(
                "CAPABILITY_UNAVAILABLE", reason="SCENE_ADAPTER_NOT_REGISTERED"
            )
        if snapshot.package.manifest.frozen:
            raise SceneError("PROJECT_FROZEN")
        before = context_package(snapshot)
        state = state_of(snapshot).model_copy(deep=True)
        state.scene_context, prepared = self.scene_adapter.plan(req, snapshot, params)
        projected = overlay(self._source(), state)
        after = context_package(projected)
        semantic = {
            "working_state": state.to_record(),
            "requires_revalidation": True,
            "scene_preparation": prepared,
        }
        diff = [
            Change(
                operation="UPDATE",
                target={"fw_uuid": req.context.scene_uuid, "object_type": "SCENE"},
                field="context_snapshot",
                before=scene_summary(before),
                after=scene_summary(after),
            )
        ]
        return semantic, diff

    def preview(self, request, *, cancelled=None, ttl_seconds=900):
        with cancellation_scope(cancelled):
            return self._scene_preview(
                request, cancelled=cancelled, ttl_seconds=ttl_seconds
            )

    def execute(self, execution, *, cancelled=None):
        with cancellation_scope(cancelled):
            return super().execute(execution, cancelled=cancelled)

    def _scene_preview(self, request, *, cancelled=None, ttl_seconds=900):
        req = None
        try:
            req = self.request_type.model_validate(
                request.to_record() if hasattr(request, "to_record") else request
            )
            if req.command_id == "scene.resolve_admin_area":
                return self._admin_preview(
                    req, cancelled=cancelled, ttl_seconds=ttl_seconds
                )
            result = super().preview(req, cancelled=cancelled, ttl_seconds=ttl_seconds)
            if req.command_id in SCENE_WRITES and result.status == "PREVIEW":
                job, _ = self._open_job(result.preview.preview_id)
                state = job["native_semantic"]["working_state"]["scene_context"]
                from cad2gis.scene.models import EngineeringPackage

                package = EngineeringPackage.model_validate(state["package"])
                result.data = self._preview_data(package, req.parameters)
            return result
        except (ValueError, TypeError, OSError, KeyError) as exc:
            return self._fail(req, exc)

    @staticmethod
    def _preview_data(package, parameters):
        return ScenePreviewData(
            candidates=[],
            algorithm_status="REAL",
            parameters=parameters,
            scene_manifest=package.manifest,
            context=package.context,
            import_status="READY",
        ).to_record()

    def _admin_preview(self, req, *, cancelled, ttl_seconds):
        if self.scene_adapter is None:
            raise SceneError("CAPABILITY_UNAVAILABLE")
        if (req.actor_id, req.channel, req.context.project_uuid) != (
            self.actor_id,
            self.allowed_channel,
            self.bindings.project_uuid,
        ):
            raise SceneError("AGENT_FORBIDDEN")
        check_cancelled(cancelled)
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
            raise SceneError("INVALID_REQUEST")
        snapshot = self.read_snapshot()
        self._guard(req, snapshot)
        params = self._params(req)
        package = context_package(snapshot).model_copy(deep=True)
        query = (params["query"] or "").casefold().strip()
        package.manifest.admin_areas = [
            x
            for x in package.manifest.admin_areas
            if query in x.original_name.casefold()
        ]
        check_cancelled(cancelled)
        self._guard(req, self.read_snapshot())
        preview = self.preview_type(
            preview_id=uuid5(req.request_id, "admin-resolution"),
            request_id=req.request_id,
            command_id=req.command_id,
            context=req.context,
            intent_sha256=fingerprint(req),
            diff_sha256=fingerprint([]),
            artifact_binding_sha256=fingerprint(package),
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds),
            requires_approval=False,
            diff=[],
            validation=ValidationSummary(status="UNVERIFIABLE"),
            provenance="REAL",
        )
        return self.result_type(
            request_id=req.request_id,
            command_id=req.command_id,
            status="PREVIEW",
            preview=preview,
            data=self._preview_data(package, params),
            provenance="REAL",
            sample_kind=self.sample_kind,
            input_role="PUBLIC_CONTEXT",
        )

    def _extension_publication_guard(self, record, project):
        entry = record["plan"]["native_semantic"].get("scene_preparation")
        if entry is not None:
            if self.scene_adapter is None:
                raise SceneError(
                    "CAPABILITY_UNAVAILABLE", reason="SCENE_ADAPTER_NOT_REGISTERED"
                )
            source = self._unapplied_context(record, project)
            from cad2gis.commands.execution_store import stored_request

            self.scene_adapter.validate(
                entry["artifact_ref"],
                entry["artifact_manifest_sha256"],
                stored_request(record["intent"]["request"]),
                self._view(source, project, []),
            )
        return super()._extension_publication_guard(record, project)

    def _result(self, record, project, journal, data, **kwargs):
        result = super()._result(record, project, journal, data, **kwargs)
        if (
            result.status == "SUCCEEDED"
            and record["intent"]["request"]["command_id"] in SCENE_WRITES
        ):
            # Keep the existing frozen scene execution schema, including its
            # two explicit write flags. Publication status remains in receipt.
            result.data = ExecutionData(
                simulated=False, domain_write_performed=True
            ).to_record()
        return result


class SceneProjectService(SceneCommandMixin, EchoProjectService):
    """Scene operations attached to an existing native engineering project."""
