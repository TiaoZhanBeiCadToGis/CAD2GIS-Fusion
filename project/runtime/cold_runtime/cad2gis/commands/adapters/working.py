"""Explicit conversion/L0 publication over the shared G3 execution transaction."""

import json
from datetime import datetime, timezone
from uuid import uuid5

from cad2gis.commands.execution_store import stored_request, stored_result
from cad2gis.commands.models import Change
from cad2gis.commands.v1_6 import (
    WORKING_PARAMETERS,
    CommandExecutionV1_6,
    CommandPreviewV1_6,
    CommandReceiptV1_6,
    CommandRequestV1_6,
    CommandResultV1_6,
)
from cad2gis.design.locking import interprocess_lock
from cad2gis.scene.conversion_artifacts import relative_file
from cad2gis.scene.models import (
    EvidenceRecord,
    SourceIdentity,
    SourceRecord,
    fingerprint,
)
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError
from cad2gis.topology.change_models import ChangeSet

from .review import REVIEW_COMMANDS, WRITE_COMMANDS, ReviewProjectService
from .survey import _sha
from .working_changes import plan_working_changes
from .working_operations import evaluation_basis, plan_lock, plan_recompute
from .working_state import ProjectCrsConfirmation, WorkingState, overlay, state_of
from .workspace import read_workspace_snapshot


class WorkingProjectService(ReviewProjectService):
    supports_working_state = True
    request_type = CommandRequestV1_6
    execution_type = CommandExecutionV1_6
    preview_type = CommandPreviewV1_6
    receipt_type = CommandReceiptV1_6
    result_type = CommandResultV1_6
    review_commands = REVIEW_COMMANDS | set(WORKING_PARAMETERS)
    write_commands = WRITE_COMMANDS | set(WORKING_PARAMETERS)

    def __init__(
        self,
        *args,
        conversion_service=None,
        network_service=None,
        impact_service=None,
        project_crs_confirmation=None,
        context_scene_path=None,
        public_survey_manifest_path=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.conversion_service = conversion_service
        self.network_service = network_service
        self.impact_service = impact_service
        self.context_scene_path = context_scene_path
        self.public_survey_manifest_path = public_survey_manifest_path
        self.project_crs_confirmation = (
            ProjectCrsConfirmation.model_validate(
                project_crs_confirmation.to_record()
                if isinstance(project_crs_confirmation, ProjectCrsConfirmation)
                else project_crs_confirmation
            )
            if project_crs_confirmation is not None
            else None
        )
        previous = self.context_bindings

        def context():
            value = previous() if previous else {}
            if self.conversion_service is not None:
                value = {
                    **value,
                    "conversion_inputs": {
                        key: self.conversion_service.input_binding(key)
                        for key in sorted(self.conversion_service.resources)
                    },
                }
            if self.network_service is not None:
                value = {
                    **value,
                    "network_policies": {
                        key: self.network_service.policy_binding(key)
                        for key in sorted(self.network_service.policies)
                    },
                }
            if self.impact_service is not None:
                value = {
                    **value,
                    "impact_policies": {
                        key: self.impact_service.policy_binding(key)
                        for key in sorted(self.impact_service.policies)
                    },
                }
            return value

        self.context_bindings = context

    def _source(self):
        confirmation = self.project_crs_confirmation
        if confirmation is None:
            return self._with_context(super()._source())
        confirmation = ProjectCrsConfirmation.model_validate(confirmation.to_record())
        source = read_workspace_snapshot(
            self.workspace_path,
            self.bindings,
            sample_kind=self.sample_kind,
            crs_confirmed=True,
        )
        if (
            confirmation.project_crs != source.package.manifest.project_crs
            or not source.package.manifest.crs_confirmed
            or not source.package.manifest.sources
            or confirmation.evidence_digest != source.package.manifest.sources[0].sha256
        ):
            raise SceneError("CRS_REQUIRED", reason="PROJECT_CRS_CONFIRMATION_MISMATCH")
        source.source_binding["project_crs_confirmation"] = confirmation.to_record()
        return self._with_context(source)

    def _with_context(self, source):
        if self.public_survey_manifest_path is not None:
            from .public_lineage import attach_public_survey_snapshot

            source = attach_public_survey_snapshot(source, self.public_survey_manifest_path, self.bindings)
        if self.context_scene_path is None:
            return source
        from .scene import attach_scene_snapshot

        return attach_scene_snapshot(source, self.context_scene_path)

    def _draft_plan(self, native, params, snapshot):
        state = state_of(snapshot)
        if state.objects or state.topology or state.imports:
            raise SceneError(
                "CAPABILITY_UNAVAILABLE", reason="WORKING_DRAFT_FREEZE_ADAPTER_REQUIRED"
            )
        return super()._draft_plan(native, params, snapshot)

    def _is_extension(self, command):
        return command in WORKING_PARAMETERS

    def _params(self, req):
        if self._is_extension(req.command_id):
            return (
                WORKING_PARAMETERS[req.command_id]
                .model_validate(req.parameters)
                .to_record()
            )
        return super()._params(req)

    def _working_state(self, project):
        if project is None:
            return None
        rows = self.store.records() + self.store.records(pending=True)
        selected = []
        for row in rows:
            plan = row["plan"]
            if plan.get("operation") != "WORKING":
                continue
            revision = plan["revision_before"] + 1
            committed = (
                row["state"] == "COMPLETED"
                and stored_result(row["result"]).status == "SUCCEEDED"
            )
            prospective = row["state"] == "PENDING" and revision == project["revision"]
            if revision <= project["revision"] and (committed or prospective):
                selected.append((revision, plan["native_semantic"]["working_state"]))
        if selected:
            return WorkingState.model_validate(max(selected, key=lambda x: x[0])[1])
        return None

    def _view(self, source, project, audits):
        selected = self._working_state(project)
        result = super()._view(
            overlay(source, selected) if selected is not None else source,
            project,
            audits,
        )
        state = state_of(result)
        if state.recomputation is not None:
            result.source_binding["working_recompute_status"] = self._recompute_status(
                state, result.package, result.source_binding["review_engine"]
            )
        return result

    def _recompute_status(self, state, package, engine_digest):
        if state.dirty_uuids:
            return "REQUIRED"
        report = state.recomputation
        if report is None:
            return "NOT_REQUESTED"
        policy = (
            self.network_service.policies.get(report["policy_ref"])
            if self.network_service
            else None
        )
        stale = (
            report["input_basis"] != evaluation_basis(package)
            or policy is None
            or report["policy_digest"] != fingerprint(policy.canonical_record())
            or report.get("engine_digest") != engine_digest
        )
        return "REQUIRED" if stale else report["status"]

    def _native_preview(self, native, params, snapshot):
        proposed = super()._native_preview(native, params, snapshot)
        locked = set(state_of(snapshot).locks)
        changed = {
            str(x.target.fw_uuid)
            for x in self._diff(proposed.transaction, proposed.option_key, snapshot)
        }
        if locked & changed:
            raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_CONFLICT")
        return proposed

    def _host(self, service, snapshot):
        if service is None:
            raise SceneError(
                "CAPABILITY_UNAVAILABLE", reason="WORKING_ADAPTER_NOT_REGISTERED"
            )
        manifest = snapshot.package.manifest
        if not manifest.crs_confirmed:
            raise SceneError("CRS_REQUIRED", reason="PROJECT_CRS_CONFIRMATION_REQUIRED")
        if (
            service.project_uuid,
            service.scene_uuid,
            service.actor_id,
            service.sample_kind,
        ) != (
            manifest.project_uuid,
            manifest.scene_uuid,
            self.actor_id,
            self.sample_kind,
        ):
            raise SceneError("CONTEXT_MISMATCH")

    @staticmethod
    def _artifact(service, params):
        root = service.scratch_root / "previews" / str(params["artifact_ref"])
        if (
            _sha(relative_file(root, "conversion_bundle.json"))
            != params["artifact_manifest_sha256"]
        ):
            raise SceneError("PREVIEW_MISMATCH")
        return root

    def _conversion(self, req, snapshot, params, state):
        service = self.conversion_service
        self._host(service, snapshot)
        self._artifact(service, params)
        converted = service.open(params["artifact_ref"])
        self._artifact(service, params)
        package = converted.snapshot.package
        if package.manifest.project_crs != snapshot.package.manifest.project_crs:
            raise SceneError("CRS_REQUIRED", reason="CONVERSION_PROJECT_CRS_MISMATCH")
        return self._conversion_state(req, snapshot, params, state, converted)

    def _conversion_state(self, req, snapshot, params, state, converted):
        package = converted.snapshot.package
        existing_codes = {
            (x.object_type, x.code): x.fw_uuid
            for x in snapshot.package.objects
            if x.code
        }
        if any(
            (x.object_type, x.code) in existing_codes
            and existing_codes[(x.object_type, x.code)] != x.fw_uuid
            for x in package.objects
            if x.code
        ):
            raise SceneError("INVALID_REQUEST", reason="WORKING_CODE_IDENTITY_CONFLICT")
        key = params["artifact_ref"]
        if key in state.imports:
            raise SceneError("INVALID_REQUEST", reason="CONVERSION_ALREADY_COMMITTED")
        if (
            package.context
            or package.planning
            or package.carriers
            or package.ports
            or package.fibres
            or package.splices
            or package.reviews
        ):
            raise SceneError(
                "INVALID_REQUEST", reason="CONVERSION_WORKING_SCOPE_UNSUPPORTED"
            )
        for name in ("objects", "topology", "evidence", "issues"):
            getattr(state, name).extend(
                x.model_copy(deep=True) for x in getattr(package, name)
            )
        state.sources.extend(x.model_copy(deep=True) for x in package.manifest.sources)
        state.imports[key] = {
            "artifact_ref": key,
            "artifact_manifest_sha256": params["artifact_manifest_sha256"],
            "business_digest": converted.business_digest,
            "actor_id": self.actor_id,
            "reason": params["reason"],
            "request_id": str(req.request_id),
            "source_binding": converted.snapshot.source_binding,
            "cad_audit": converted.snapshot.cad_audit.to_record()
            if converted.snapshot.cad_audit
            else None,
            "layer_counts": converted.layer_counts,
            "missing_items": package.manifest.missing_items,
        }
        state.dirty_uuids = sorted(
            set(state.dirty_uuids) | {str(x.fw_uuid) for x in package.objects}
        )
        return state

    def _topology(self, req, snapshot, params, state):
        service = self.network_service
        self._host(service, snapshot)
        root = self._artifact(service, params)
        metadata = _read_json(relative_file(root, "conversion_bundle.json"))["metadata"]
        if metadata["job"]["policy_ref"] != params["policy_ref"]:
            raise SceneError("PREVIEW_MISMATCH")
        checked = service.open(params["artifact_ref"], snapshot)
        self._artifact(service, params)
        proposals = {str(x.fw_uuid): x for x in checked.network.proposed_relations}
        if not set(params["candidate_uuids"]) <= set(proposals):
            raise SceneError("NOT_FOUND", reason="EXACT_L0_CANDIDATE_REQUIRED")
        source_id = uuid5(req.request_id, "human-review-source")
        state.sources.append(
            SourceRecord(
                source_uuid=source_id,
                identity=SourceIdentity(
                    provider="HUMAN_REVIEW",
                    dataset_id=self.bindings.dataset_id,
                    native_id=str(req.request_id),
                ),
                sha256=fingerprint(
                    {
                        "request": req.to_record(),
                        "artifact": params["artifact_manifest_sha256"],
                    }
                ),
                license="PROJECT_REVIEW_RECORD",
                captured_at="NOT_RECORDED",
                confirmed=True,
            )
        )
        for key in params["candidate_uuids"]:
            relation = proposals[key].model_copy(deep=True)
            endpoints = {key, str(relation.from_uuid), str(relation.to_uuid)}
            if endpoints & state.locks.keys():
                raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_CONFLICT")
            proof_id = uuid5(req.request_id, "human-topology:" + key)
            state.evidence.append(
                EvidenceRecord(
                    fw_uuid=proof_id,
                    object_uuid=relation.fw_uuid,
                    source_uuid=source_id,
                    source_entity_id=str(req.request_id),
                    field_name="connection",
                    raw_value={
                        "actor_id": self.actor_id,
                        "reason": params["reason"],
                        "artifact_ref": params["artifact_ref"],
                    },
                    normalized_value={
                        "from_uuid": str(relation.from_uuid),
                        "to_uuid": str(relation.to_uuid),
                    },
                    grade="HUMAN_CONFIRMED",
                    rule_id="EXPLICIT_L0_REVIEW",
                    rule_version="1.6",
                    confirmed=True,
                )
            )
            relation.state = "CONFIRMED"
            relation.evidence_uuids.append(proof_id)
            relation.requires_human_review = False
            state.topology.append(relation)
            state.dirty_uuids.extend((str(relation.from_uuid), str(relation.to_uuid)))
        state.dirty_uuids = sorted(set(state.dirty_uuids))
        return state

    def _changeset(self, req, snapshot, params, state):
        service = self.impact_service
        self._host(service, snapshot)
        root = self._artifact(service, params)
        metadata = _read_json(relative_file(root, "conversion_bundle.json"))["metadata"]
        if metadata["job"]["policy_ref"] != params["policy_ref"]:
            raise SceneError("PREVIEW_MISMATCH")
        impact = service.open(params["artifact_ref"], snapshot)
        self._artifact(service, params)
        changeset = ChangeSet.model_validate(
            _read_json(relative_file(root, "changeset.json"))
        )
        state = plan_working_changes(snapshot, state, changeset, impact)
        return state, {
            "changeset": changeset.to_record(),
            "business_digest": impact.business_digest,
            "report_fingerprint": impact.report.impact_fingerprint,
            "assessment_scope": "PROPOSED_SCENARIO",
            "policy_binding": service.policy_binding(params["policy_ref"]),
        }

    def _extension_plan(self, req, snapshot, params):
        before = state_of(snapshot)
        state = before.model_copy(deep=True)
        approved_impact = None
        if req.command_id == "conversion.commit_working_copy":
            state = self._conversion(req, snapshot, params, state)
        elif req.command_id == "topology.apply_candidates":
            state = self._topology(req, snapshot, params, state)
        elif req.command_id == "design.apply_changeset":
            state, approved_impact = self._changeset(req, snapshot, params, state)
        elif req.command_id == "review.set_manual_lock":
            state = plan_lock(req, snapshot, params, state)
        elif req.command_id == "design.recompute_affected":
            self._host(self.network_service, snapshot)
            policy = self.network_service.policies.get(params["policy_ref"])
            if policy is None:
                raise SceneError("INVALID_REQUEST", reason="UNKNOWN_NETWORK_POLICY")
            state = plan_recompute(req, snapshot, params, state, policy)
            state.recomputation["engine_digest"] = self._engine()
        else:
            raise SceneError("CAPABILITY_UNAVAILABLE")
        # Revalidate all UUIDs/references against the unmodified native source.
        overlay(self._source(), state)
        encoded = state.to_record()
        if len(json.dumps(encoded, allow_nan=False).encode("utf-8")) > 24 * 1024 * 1024:
            raise SceneError("INVALID_REQUEST", reason="WORKING_STATE_SIZE_LIMIT")
        semantic = {
            "working_state": encoded,
            "requires_revalidation": bool(state.dirty_uuids),
        }
        if approved_impact is not None:
            semantic["approved_impact"] = approved_impact
        diff = [
            Change(
                operation="UPDATE",
                target={
                    "fw_uuid": self.bindings.project_uuid,
                    "object_type": "PROJECT",
                },
                field="working_copy",
                before=before.to_record(),
                after=encoded,
            )
        ]
        return semantic, diff

    def _finish_extension(self, record):
        plan = record["plan"]
        project = self.store.project()
        with interprocess_lock(self._native()._journal_path):
            native = self._native()
            if native.summary()["journal_digest"].lower() != plan["journal_before"]:
                raise SceneError("VERSION_CONFLICT", reason="NATIVE_PROJECT_CHANGED")
            try:
                if datetime.fromisoformat(plan["expires_at"]) <= datetime.now(
                    timezone.utc
                ):
                    raise SceneError("PREVIEW_EXPIRED")
                self._extension_publication_guard(record, project)
                if plan["engine_digest"] != self._engine():
                    raise SceneError("VERSION_CONFLICT", reason="REVIEW_ENGINE_CHANGED")
                source = self._unapplied_context(record, project)
                audits = [
                    self._audit(stored_result(row["result"]), row["intent"])
                    for row in self.store.records()
                ]
                snapshot = self._view(source, project, audits)
                # _unapplied_context already checked the complete audit context.
                req = stored_request(record["intent"]["request"])
                semantic, _ = self._extension_plan(req, snapshot, plan["params"])
                if semantic != plan["native_semantic"]:
                    raise SceneError("PREVIEW_MISMATCH")
            except SceneError as exc:
                return self._context_failure(record, project, exc)
            if self.failure_hook:
                self.failure_hook("after_native_write")
                self.failure_hook("before_receipt")
            state = WorkingState.model_validate(
                plan["native_semantic"]["working_state"]
            )
            recompute_status = self._recompute_status(
                state, overlay(source, state).package, plan["engine_digest"]
            )
            data = {
                "working_digest": fingerprint(state),
                "affected_object_count": len(state.dirty_uuids)
                if state.dirty_uuids
                else len(state.recomputation["affected_object_uuids"])
                if state.recomputation
                else 0,
                "locked_object_count": len(state.locks),
                "requires_revalidation": recompute_status == "REQUIRED",
                "recompute_status": recompute_status,
                "missing_items": sorted(
                    {
                        "ENGINEERING_GRADE_NOT_CERTIFIED",
                        *(
                            state.recomputation["inventory"]["missing_items"]
                            if state.recomputation
                            else []
                        ),
                    }
                ),
            }
            data = self._extension_data(record, state, source, data)
            result = self._result(
                record, project, plan["journal_before"], data, source=source
            )
            try:
                # This overlay has no visible effect until the following SQLite
                # commit. Recheck approval after all derivation and receipt work.
                self._unapplied_context(record, project)
                if datetime.fromisoformat(plan["expires_at"]) <= datetime.now(
                    timezone.utc
                ):
                    raise SceneError("PREVIEW_EXPIRED")
                self._extension_publication_guard(record, project)
            except SceneError as exc:
                return self._context_failure(record, project, exc)
            self.store.complete(record["execution_id"], result, plan["journal_before"])
            return result

    def _extension_data(self, record, state, source, data):
        return data

    def _extension_publication_guard(self, record, project):
        return None
