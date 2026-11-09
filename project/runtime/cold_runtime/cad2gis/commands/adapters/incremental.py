"""Opt-in 1.9 stage review and checkpoint-backed managed regeneration."""

import json

from cad2gis.commands.models import Change, Page
from cad2gis.commands.v1_9 import (
    GENERATION_READ_COMMANDS,
    INCREMENTAL_PARAMETERS,
    CommandExecutionV1_9,
    CommandPreviewV1_9,
    CommandReceiptV1_9,
    CommandRequestV1_9,
    CommandResultV1_9,
    GenerationReadData,
)
from cad2gis.design.staged_generation import effective_input_binding, producer_binding
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

from .generation_input import bindings_for, project_working_input
from .incremental_artifacts import (
    GENERATION_COMMANDS,
    check_source_pointer,
    open_generation,
    prepare_incremental_job,
    reconstruct_incremental,
    source_pointer,
    source_reviews_require_adapter,
)
from .incremental_unlock import finish_unlock, prepare_transaction, unlock_plan
from .stage_unlock import stage_unlock_plan
from .stage_working import (
    generation_rows,
    review_contexts,
    review_decisions,
    stage_plan,
    stage_publication_guard,
)
from .staged import StagedProjectService
from .staged_artifacts import open_job, registration
from .working_state import state_of


class IncrementalProjectService(StagedProjectService):
    request_type = CommandRequestV1_9
    execution_type = CommandExecutionV1_9
    preview_type = CommandPreviewV1_9
    receipt_type = CommandReceiptV1_9
    result_type = CommandResultV1_9
    supports_stage_reviews = True
    review_commands = StagedProjectService.review_commands | set(INCREMENTAL_PARAMETERS)
    write_commands = StagedProjectService.write_commands | set(INCREMENTAL_PARAMETERS)
    read_commands = frozenset(GENERATION_READ_COMMANDS)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        previous = self.context_bindings
        self.context_bindings = lambda: {
            **previous(), "incremental_contract": {"version": "1.9", "checkpoint_codec": "1.0"},
        }

    def _generation_source(self, execution_id):
        return open_generation(self, execution_id)

    def generated_workspace(self, execution_id):
        return self._generation_source(execution_id).workspace

    def _review_decisions(self, previous, snapshot):
        return review_decisions(self, previous, snapshot)

    def _review_contexts(self, checkpoint, snapshot, fallback):
        return review_contexts(checkpoint, snapshot, fallback)

    def _reconstruct_incremental(self, root, job):
        return reconstruct_incremental(self, root, job)

    def _is_extension(self, command):
        return command in INCREMENTAL_PARAMETERS or super()._is_extension(command)

    def _params(self, req):
        if req.command_id in INCREMENTAL_PARAMETERS:
            return INCREMENTAL_PARAMETERS[req.command_id].model_validate(req.parameters).to_record()
        return super()._params(req)

    def _extension_plan(self, req, snapshot, params):
        if req.command_id in GENERATION_COMMANDS:
            state = state_of(snapshot)
            entry = prepare_incremental_job(self, req, snapshot, params)
            state.imports["generation:" + str(req.request_id)] = {
                **entry, "kind": "STAGED_GENERATION", "actor_id": self.actor_id,
                "reason": params["reason"], "missing_items": ["GENERATED_DESIGN_REVIEW_REQUIRED"],
            }
            semantic = {"working_state": state.to_record(), "regeneration": entry,
                        "requires_revalidation": True}
            diff = [Change(operation="ADD", target={"fw_uuid": req.request_id,
                           "object_type": "GENERATED_DESIGN_WORKSPACE"}, field="$record", before=None,
                           after={**entry, "publication_status": "NOT_PUBLISHED", "construction_grade": False})]
        elif req.command_id == "review.apply_stage_decision":
            semantic, diff = stage_plan(self, req, snapshot, params)
        elif req.command_id == "review.unlock_persisted":
            semantic, diff = (stage_unlock_plan(self, req, snapshot, params)
                              if params["generation_execution_id"] is not None
                              else unlock_plan(self, req, snapshot, params))
        else:
            return super()._extension_plan(req, snapshot, params)
        if len(json.dumps(semantic["working_state"], allow_nan=False).encode("utf-8")) > 24 * 1024 * 1024:
            raise SceneError("INVALID_REQUEST", reason="WORKING_STATE_SIZE_LIMIT")
        return semantic, diff

    def _prepare_extension_transaction(self, req, snapshot, params, semantic):
        if req.command_id == "review.unlock_persisted" and "unlock" in semantic:
            return prepare_transaction(self, req, snapshot, params, semantic)
        return super()._prepare_extension_transaction(req, snapshot, params, semantic)

    def _finish_extension(self, record):
        command = record["intent"]["request"]["command_id"]
        if command in GENERATION_COMMANDS:
            return self._finish_generation(record)
        if command == "review.unlock_persisted" and "unlock" in record["plan"]["native_semantic"]:
            return finish_unlock(self, record)
        return super()._finish_extension(record)

    def _extension_publication_guard(self, record, project):
        if record["intent"]["request"]["command_id"] == "review.apply_stage_decision":
            stage_publication_guard(self, record)
        released = record["plan"]["native_semantic"].get("stage_unlock")
        if released is not None:
            check_source_pointer(self, released["source"])
            for pointer in released.get("materialization_sources", []):
                check_source_pointer(self, pointer)
        entry = record["plan"]["native_semantic"].get("regeneration")
        if entry is not None and entry.get("generator_contract") in {"1.9", "1.10", "1.11"}:
            _, job, _ = open_job(self, entry["generation_ref"], entry["generation_manifest_sha256"])
            if job["base_source"] is not None:
                check_source_pointer(self, job["base_source"])
        return super()._extension_publication_guard(record, project)

    def _publishing_parent(self, record, project, path):
        super()._publishing_parent(record, project, path)
        entry = record["plan"]["native_semantic"].get("regeneration")
        if entry is not None and entry.get("generator_contract") in {"1.9", "1.10", "1.11"}:
            _, job, _ = open_job(self, entry["generation_ref"], entry["generation_manifest_sha256"])
            if job["base_source"] is not None:
                check_source_pointer(self, job["base_source"])

    def _extension_data(self, record, state, source, data):
        data = super()._extension_data(record, state, source, data)
        reviewed = record["plan"]["native_semantic"].get("stage_review")
        if reviewed is not None:
            data.update(
                generation_execution_id=reviewed["generation_execution_id"],
                stage_decision=reviewed["decision"], stage_decision_digest=fingerprint(reviewed["decision"]),
                affected_candidate_uuids=reviewed["affected_candidate_uuids"], requires_revalidation=True,
            )
        released = record["plan"]["native_semantic"].get("stage_unlock")
        if released is not None:
            data.update(
                candidate_uuid=released["candidate_uuid"], released_lock_digest=released["released_lock_digest"],
                working_lock_released=False, released_scope="GENERATED_STAGE",
                generation_execution_id=released["source"]["execution_id"],
                stage_decision=released["decision"], requires_revalidation=True,
            )
        return data

    def _result(self, record, project, journal, data, *, error=None, source=None):
        entry = record["plan"].get("native_semantic", {}).get("regeneration")
        if error is None and entry is not None and entry.get("generator_contract") in {"1.9", "1.10", "1.11"}:
            data = {**data, **{key: entry[key] for key in (
                "checkpoint_digest", "business_input_digest", "base_execution_id", "executed_stages",
                "stage_decision_count", "superseded_stage_decision_count",
            )}}
        return super()._result(record, project, journal, data, error=error, source=source)

    def read_generation(self, request):
        req = None
        try:
            req = self.request_type.model_validate(request)
            if req.command_id not in self.read_commands or req.actor_id != self.actor_id or req.channel != self.allowed_channel:
                raise SceneError("AGENT_FORBIDDEN")
            params = GENERATION_READ_COMMANDS[req.command_id].model_validate(req.parameters).to_record()
            snapshot = self.read_snapshot()
            self._guard(req, snapshot)
            source = self._generation_source(params["generation_execution_id"])
            pointer = source_pointer(source)
            rows = generation_rows(self, source, snapshot)
            if params["option_key"] is not None:
                rows = [x for x in rows if x["option_key"] == params["option_key"]]
            if params["candidate_uuid"] is not None:
                rows = [x for x in rows if x["candidate_uuid"] == params["candidate_uuid"]]
            for field in ("stage", "stage_run_id"):
                if params[field] is not None:
                    rows = [x for x in rows if any(y[field] == params[field] for y in x["stage_runs"])]
            rows.sort(key=lambda x: x["candidate_uuid"])
            offset, limit = params["offset"], params["limit"]
            end = offset + limit
            try:
                projected = project_working_input(snapshot, self.generation_template, bindings=bindings_for(self),
                                                 native_workspace=self._generation_workspace())
                current = (
                    effective_input_binding(projected.request) == source.checkpoint.input_binding
                    and producer_binding() == source.checkpoint.producer_digest
                    and registration(self.generation_template) == source.job["registration"]
                )
            except SceneError:
                current = False
            data = GenerationReadData(
                generation_execution_id=params["generation_execution_id"], generation_ref=source.job["generation_id"],
                generation_digest=source.job["generation_digest"], checkpoint_digest=source.checkpoint.content_digest,
                business_input_digest=source.checkpoint.input_binding, base_execution_id=source.job["base_execution_id"],
                executed_stages=source.job["executed_stages"], option_keys=sorted(x.option_key for x in source.workspace.options),
                items=rows[offset:end], is_current_business_input=current,
                native_review_adapter_required=source_reviews_require_adapter(source),
            )
            check_source_pointer(self, pointer)
            self._guard(req, self.read_snapshot())
            return self.result_type(request_id=req.request_id, command_id=req.command_id, status="SUCCEEDED",
                                    data=data.to_record(), page=Page(offset=offset, limit=limit, total=len(rows),
                                    next_offset=end if end < len(rows) else None), provenance="REAL",
                                    sample_kind=self.sample_kind, input_role="WORKING_DESIGN")
        except (ValueError, TypeError, OSError) as exc:
            return self._fail(req, exc)
