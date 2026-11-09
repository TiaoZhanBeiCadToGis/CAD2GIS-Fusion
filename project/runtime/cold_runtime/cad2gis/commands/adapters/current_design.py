"""Current proposal installation through the Root managed publication point."""

from cad2gis.commands.models import Change
from cad2gis.commands.v1_11 import (
    CommandExecutionV1_11,
    CommandPreviewV1_11,
    CommandReceiptV1_11,
    CommandRequestV1_11,
    CommandResultV1_11,
    InstallGenerationParameters,
)
from cad2gis.scene.service import SceneError

from .current_inputs import check_install_inputs
from .current_projection import project_source, rebind_locks
from .current_reports import report_status
from .incremental_artifacts import check_source_pointer, source_pointer
from .planning import PlanningProjectService
from .working_state import state_of


class CurrentDesignProjectService(PlanningProjectService):
    supports_current_design = True
    request_type = CommandRequestV1_11
    execution_type = CommandExecutionV1_11
    preview_type = CommandPreviewV1_11
    receipt_type = CommandReceiptV1_11
    result_type = CommandResultV1_11
    review_commands = PlanningProjectService.review_commands | {
        "design.install_generation"
    }
    write_commands = PlanningProjectService.write_commands | {
        "design.install_generation"
    }
    read_commands = PlanningProjectService.read_commands | {"design.read_current"}

    def __init__(self, *args, planning_policies=(), **kwargs):
        from cad2gis.commands.planning_models import PlanningPolicy

        super().__init__(*args, **kwargs)
        policies = [
            PlanningPolicy.model_validate(x.to_record()) for x in planning_policies
        ]
        if len({x.policy_ref for x in policies}) != len(policies):
            raise ValueError("duplicate registered planning policy")
        self.planning_policies = {x.policy_ref: x for x in policies}
        previous = self.context_bindings
        from cad2gis.scene.models import fingerprint

        self.context_bindings = lambda: {
            **previous(),
            "current_copy_contract": "1.11",
            "planning_policies": {
                key: fingerprint(value)
                for key, value in sorted(self.planning_policies.items())
            },
        }

    @property
    def preview_commands(self):
        return {"topology.propose_network"} if self.planning_policies else set()

    def preview(self, request, *, cancelled=None, ttl_seconds=900):
        req = None
        try:
            req = self.request_type.model_validate(
                request.to_record() if hasattr(request, "to_record") else request
            )
            if req.command_id == "topology.propose_network":
                from .planning_preview import preview

                return preview(self, req, cancelled=cancelled, ttl_seconds=ttl_seconds)
            return super().preview(req, cancelled=cancelled, ttl_seconds=ttl_seconds)
        except (ValueError, TypeError, OSError) as exc:
            return self._fail(req, exc)

    def _source(self):
        source = super()._source()
        state = self._working_state(self.store.project())
        selected = state.stage_reviews.get("installed_generation") if state else None
        return project_source(self, source, selected) if selected else source

    def _active_generation(self):
        state = self._working_state(self.store.project())
        selected = state.stage_reviews.get("installed_generation") if state else None
        return (
            self._generation_source(selected["generation_execution_id"])
            if selected
            else None
        )

    def _generation_bindings(self):
        from cad2gis.commands.bindings import IdentityBindings

        source = self._active_generation()
        return (
            IdentityBindings(self.bindings.project_uuid, source.binding["dataset_id"])
            if source
            else self.bindings
        )

    def _generation_workspace(self):
        from dataclasses import replace

        source = self._active_generation()
        if source is None:
            return super()._generation_workspace()
        scenarios = {row.scenario_id: row for row in source.reviewed.scenarios}
        return replace(
            source.workspace,
            options=tuple(
                replace(option, scenario=scenarios[option.scenario.scenario_id])
                for option in source.workspace.options
            ),
        )

    def _view(self, source, project, audits):
        state = self._working_state(project)
        selected = state.stage_reviews.get("installed_generation") if state else None
        current = source.source_binding.get("current_design", {})
        if selected and (
            current.get("generation_execution_id")
            != selected["generation_execution_id"]
            or current.get("installation_request_id")
            != selected["installation_request_id"]
        ):
            source = project_source(self, super()._source(), selected)
        result = super()._view(source, project, audits)
        if selected:
            status = report_status(
                state,
                result.package,
                self._engine(),
                self.network_service.policies if self.network_service else {},
            )
            result.source_binding["current_design"].update(
                report_status=status, requires_revalidation=status != "CURRENT"
            )
        return result

    def _is_extension(self, command):
        return command == "design.install_generation" or super()._is_extension(command)

    def _params(self, req):
        if req.command_id == "design.install_generation":
            return InstallGenerationParameters.model_validate(
                req.parameters
            ).to_record()
        return super()._params(req)

    def _extension_plan(self, req, snapshot, params):
        if req.command_id != "design.install_generation":
            if (
                state_of(snapshot).stage_reviews.get("installed_generation")
                and req.command_id == "review.apply_batch"
            ):
                raise SceneError(
                    "CAPABILITY_UNAVAILABLE",
                    reason="CURRENT_NATIVE_REVIEW_ADAPTER_REQUIRED",
                )
            semantic, diff = super()._extension_plan(req, snapshot, params)
            if req.command_id == "design.recompute_affected":
                selected = state_of(snapshot).stage_reviews.get("installed_generation")
                if selected:
                    semantic["working_state"]["recomputation"][
                        "current_generation_execution_id"
                    ] = selected["generation_execution_id"]
            return semantic, diff
        source = self._generation_source(params["generation_execution_id"])
        source.checkpoint.verify_current()
        inputs = check_install_inputs(self, source, snapshot)
        state = state_of(snapshot).model_copy(deep=True)
        selected = {
            "generation_execution_id": params["generation_execution_id"],
            "source": source_pointer(source),
            "installation_request_id": str(req.request_id),
            "identity_links": [],
            "actor_id": req.actor_id,
            "reason": params["reason"],
        }
        projected = project_source(self, snapshot, selected, generation=source)
        selected["identity_links"] = rebind_locks(
            snapshot, projected, state, effective_locks=inputs.locks
        )
        state.stage_reviews["installed_generation"] = selected
        state.dirty_uuids = sorted(
            {
                str(x.fw_uuid)
                for x in [*projected.package.objects, *projected.package.topology]
            }
        )
        semantic = {
            "working_state": state.to_record(),
            "installation": selected,
            "requires_revalidation": True,
        }
        return semantic, [
            Change(
                operation="UPDATE",
                target={
                    "fw_uuid": self.bindings.project_uuid,
                    "object_type": "PROJECT",
                },
                field="$current_design",
                before=state_of(snapshot).stage_reviews.get("installed_generation"),
                after=selected,
            )
        ]

    def _extension_publication_guard(self, record, project):
        selected = record["plan"]["native_semantic"].get("installation")
        if selected:
            check_source_pointer(self, selected["source"])
        return super()._extension_publication_guard(record, project)

    def _extension_data(self, record, state, source, data):
        data = super()._extension_data(record, state, source, data)
        selected = record["plan"]["native_semantic"].get("installation")
        if selected:
            data.update(
                generation_execution_id=selected["generation_execution_id"],
                identity_links=selected["identity_links"],
                requires_revalidation=True,
            )
        return data

    def _native_preview(self, native, params, snapshot):
        if state_of(snapshot).stage_reviews.get("installed_generation"):
            raise SceneError(
                "CAPABILITY_UNAVAILABLE",
                reason="CURRENT_NATIVE_REVIEW_ADAPTER_REQUIRED",
            )
        return super()._native_preview(native, params, snapshot)

    def read_generation(self, request):
        req = None
        try:
            req = self.request_type.model_validate(request)
            if req.command_id != "design.read_current":
                return super().read_generation(request)
            if (
                req.actor_id != self.actor_id
                or req.channel != self.allowed_channel
                or req.parameters
            ):
                raise SceneError("AGENT_FORBIDDEN")
            snapshot = self.read_snapshot()
            self._guard(req, snapshot)
            selected = state_of(snapshot).stage_reviews.get("installed_generation")
            installed = next(
                (
                    row["execution_id"]
                    for row in self.store.records()
                    if selected
                    and row["intent"]["request"]["request_id"]
                    == selected["installation_request_id"]
                ),
                None,
            )
            data = {
                "generation_execution_id": selected["generation_execution_id"]
                if selected
                else None,
                "installation_execution_id": installed,
                "generation_digest": selected["source"]["generation_digest"]
                if selected
                else None,
                "identity_links": selected["identity_links"] if selected else [],
                "report_status": snapshot.source_binding.get("current_design", {}).get(
                    "report_status", "NOT_REQUESTED"
                ),
                "requires_revalidation": snapshot.source_binding.get(
                    "current_design", {}
                ).get("requires_revalidation", False),
                "publication_status": "NOT_PUBLISHED",
                "construction_grade": False,
            }
            self._guard(req, self.read_snapshot())
            return self.result_type(
                request_id=req.request_id,
                command_id=req.command_id,
                status="SUCCEEDED",
                data=data,
                provenance="REAL",
                sample_kind=self.sample_kind,
                input_role="WORKING_DESIGN",
            )
        except (ValueError, TypeError, OSError) as exc:
            return self._fail(req, exc)
