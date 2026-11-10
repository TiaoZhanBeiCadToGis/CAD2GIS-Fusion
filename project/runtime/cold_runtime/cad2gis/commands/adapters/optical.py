"""Explicit optical current-copy operations over the existing shared G3 store."""

from contextvars import ContextVar

from cad2gis.commands.execution_store import stored_result
from cad2gis.commands.v1_13 import (
    CommandExecutionV1_13,
    CommandPreviewV1_13,
    CommandReceiptV1_13,
    CommandRequestV1_13,
    CommandResultV1_13,
    OpticalCurrentData,
    OpticalInstallParameters,
    OpticalUndoParameters,
)
from cad2gis.design.locking import InterprocessLockError
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError, check_cancelled

from .echo import EchoProjectService
from .optical_artifacts import OpticalRegistration, open_optical, preview_optical
from .optical_current import current_source, install_plan
from .optical_protection import guard_changes
from .working_state import state_of

_EXECUTION_CANCELLATION = ContextVar("optical_execution_cancellation", default=None)


class OpticalProjectService(EchoProjectService):
    supports_optical_working = True
    request_type = CommandRequestV1_13
    execution_type = CommandExecutionV1_13
    preview_type = CommandPreviewV1_13
    receipt_type = CommandReceiptV1_13
    result_type = CommandResultV1_13
    review_commands = EchoProjectService.review_commands | {"design.install_optical", "design.undo_optical_installation"}
    write_commands = EchoProjectService.write_commands | {"design.install_optical", "design.undo_optical_installation"}
    read_commands = EchoProjectService.read_commands | {"design.read_optical_current"}

    def __init__(self, *args, optical_policies=(), **kwargs):
        super().__init__(*args, **kwargs)
        policies = [OpticalRegistration.model_validate(r.to_record() if hasattr(r, "to_record") else r)
                    for r in optical_policies]
        if len({r.policy_ref for r in policies}) != len(policies) or any(r.carrier_policy_ref not in self.echo_policies for r in policies):
            raise ValueError("OPTICAL_REGISTERED_CARRIER_POLICY_REQUIRED")
        self.optical_policies = {r.policy_ref: r for r in policies}
        previous = self.context_bindings
        self.context_bindings = lambda: {**previous(), "optical_contract": "1.13",
            "optical_policies": {key: fingerprint(row) for key, row in sorted(self.optical_policies.items())}}

    @property
    def preview_commands(self):
        return super().preview_commands | ({"design.propose_optical"} if self.optical_policies else set())

    def preview(self, request, *, cancelled=None, ttl_seconds=900):
        req = None
        try:
            req = self.request_type.model_validate(request.to_record() if hasattr(request, "to_record") else request)
            if req.command_id == "design.propose_optical":
                return preview_optical(self, req, cancelled=cancelled, ttl_seconds=ttl_seconds)
            return super().preview(req, cancelled=cancelled, ttl_seconds=ttl_seconds)
        except InterprocessLockError:
            return self._fail(req, SceneError("CANCELLED" if cancelled and cancelled() else "TIMEOUT"))
        except (ValueError, TypeError, OSError, KeyError) as exc:
            if str(exc) == "CANCELLED":
                exc = SceneError("CANCELLED")
            return self._fail(req, exc)

    def _view(self, source, project, audits):
        state = self._working_state(project)
        selected = state.stage_reviews.get("installed_optical") if state else None
        return super()._view(current_source(source, selected) if selected else source, project, audits)

    def _is_extension(self, command):
        return command in {"design.install_optical", "design.undo_optical_installation"} or super()._is_extension(command)

    def _params(self, req):
        if req.command_id == "design.undo_optical_installation":
            return OpticalUndoParameters.model_validate(req.parameters).to_record()
        if req.command_id == "design.install_optical":
            return OpticalInstallParameters.model_validate(req.parameters).to_record()
        return super()._params(req)

    def _extension_plan(self, req, snapshot, params):
        if req.command_id == "design.undo_optical_installation":
            from .optical_undo import undo_plan

            self._check_optical_cancellation()
            return undo_plan(self, req, snapshot, params)
        if req.command_id == "design.install_optical":
            _, layer, sha = open_optical(self, params["artifact_ref"], snapshot,
                                         expected_sha=params["artifact_manifest_sha256"])
            if layer.solution_digest != params["solution_digest"]:
                raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_EXACT_SOLUTION_REQUIRED")
            return install_plan(self, req, snapshot, params, layer, sha)
        if state_of(snapshot).stage_reviews.get("installed_optical") and req.command_id not in {
            "review.set_manual_lock", "design.recompute_affected", "design.apply_changeset",
        }:
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_CURRENT_OPERATION_ADAPTER_REQUIRED")
        return super()._extension_plan(req, snapshot, params)

    def _native_preview(self, native, params, snapshot):
        if state_of(snapshot).stage_reviews.get("installed_optical"):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_NATIVE_REVIEW_ADAPTER_REQUIRED")
        return super()._native_preview(native, params, snapshot)

    def _changeset(self, req, snapshot, params, state):
        before = state.model_copy(deep=True)
        state, data = super()._changeset(req, snapshot, params, state)
        guard_changes(before, state)
        return state, data

    def execute(self, execution, *, cancelled=None):
        token = _EXECUTION_CANCELLATION.set((self, cancelled))
        try:
            return super().execute(execution, cancelled=cancelled)
        finally:
            _EXECUTION_CANCELLATION.reset(token)

    def _check_optical_cancellation(self):
        active = _EXECUTION_CANCELLATION.get()
        if active is not None and active[0] is self:
            check_cancelled(active[1])

    def _extension_publication_guard(self, record, project):
        if record["plan"]["native_semantic"].get("optical_undo"):
            self._check_optical_cancellation()
        entry = record["plan"]["native_semantic"].get("optical_installation")
        if entry:
            self._check_optical_cancellation()
            source = self._unapplied_context(record, project)
            audits = [self._audit(stored_result(row["result"]), row["intent"]) for row in self.store.records()]
            before = self._view(source, project, audits)
            open_optical(self, entry["artifact_ref"], before, expected_sha=entry["artifact_manifest_sha256"])
            self._check_optical_cancellation()
        return super()._extension_publication_guard(record, project)

    def _extension_data(self, record, state, source, data):
        data = super()._extension_data(record, state, source, data)
        undo = record["plan"]["native_semantic"].get("optical_undo")
        if undo:
            data.update(undo)
        entry = record["plan"]["native_semantic"].get("optical_installation")
        if entry:
            data.update({k: v for k, v in entry.items() if k != "artifact_manifest_sha256"})
            data["missing_items"] = sorted(set(data["missing_items"]) | set(state.stage_reviews["installed_optical"]["missing_items"]))
        return data

    def read_generation(self, request):
        req = None
        try:
            req = self.request_type.model_validate(request)
            if req.command_id != "design.read_optical_current":
                return super().read_generation(request)
            if req.actor_id != self.actor_id or req.channel != self.allowed_channel or req.parameters:
                raise SceneError("AGENT_FORBIDDEN")
            snapshot = self.read_snapshot()
            self._guard(req, snapshot)
            selected = state_of(snapshot).stage_reviews.get("installed_optical")
            installation = next((r["execution_id"] for r in self.store.records()
                if selected and r["intent"]["request"]["request_id"] == selected["installation_request_id"]), None)
            data = OpticalCurrentData(
                installation_request_id=selected["installation_request_id"] if selected else None,
                installation_execution_id=installation, artifact_ref=selected["artifact_ref"] if selected else None,
                solution_digest=selected["solution_digest"] if selected else None,
                identity_map=selected["identity_map"] if selected else {},
                report_status="REQUIRED" if selected else "NOT_REQUESTED")
            self._guard(req, self.read_snapshot())
            return self.result_type(request_id=req.request_id, command_id=req.command_id, status="SUCCEEDED",
                data=data.to_record(), provenance="REAL", sample_kind=self.sample_kind, input_role="WORKING_DESIGN")
        except (ValueError, TypeError, OSError) as exc:
            return self._fail(req, exc)
