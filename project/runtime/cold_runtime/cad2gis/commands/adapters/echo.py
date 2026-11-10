"""Negotiated ECHO preview and candidate transfer over the shared G3 store."""

import json
from importlib.metadata import version
from uuid import uuid5

from cad2gis.commands.models import Change
from cad2gis.commands.v1_12 import (
    CommandExecutionV1_12,
    CommandPreviewV1_12,
    CommandReceiptV1_12,
    CommandRequestV1_12,
    CommandResultV1_12,
    EchoTransferParameters,
)
from cad2gis.design.echo.network import NetworkReview
from cad2gis.design.echo.projection import EchoResearchPolicy
from cad2gis.design.locking import InterprocessLockError
from cad2gis.scene.models import (
    EngineeringObject,
    EvidenceRecord,
    IssueRecord,
    SourceRecord,
    TopologyRelation,
    fingerprint,
)
from cad2gis.scene.service import SceneError

from .current_design import CurrentDesignProjectService
from .echo_artifacts import open_echo, preview_echo
from .working_state import overlay, state_of


class EchoProjectService(CurrentDesignProjectService):
    supports_echo = True
    # The inherited staged generator is still the1.11 implementation. A1.12
    # command envelope does not turn its checkpoint into an ECHO generation.
    native_generator_contract = "1.11"
    request_type = CommandRequestV1_12
    execution_type = CommandExecutionV1_12
    preview_type = CommandPreviewV1_12
    receipt_type = CommandReceiptV1_12
    result_type = CommandResultV1_12
    review_commands = CurrentDesignProjectService.review_commands | {
        "design.transfer_echo"
    }
    write_commands = CurrentDesignProjectService.write_commands | {
        "design.transfer_echo"
    }

    def __init__(self, *args, echo_policies=(), echo_networks=(), **kwargs):
        super().__init__(*args, **kwargs)
        policies = [
            EchoResearchPolicy.model_validate(x.to_record()) for x in echo_policies
        ]
        if len({x.policy_ref for x in policies}) != len(policies):
            raise ValueError("duplicate registered ECHO policy")
        self.echo_policies = {x.policy_ref: x for x in policies}
        networks = [NetworkReview.model_validate(x.to_record()) for x in echo_networks]
        if (len({x.policy_ref for x in networks}) != len(networks)
                or any(x.policy_ref not in self.echo_policies for x in networks)):
            raise ValueError("ECHO_NETWORK_REGISTERED_POLICY_REQUIRED")
        self.echo_networks = {x.policy_ref: x for x in networks}
        previous = self.context_bindings
        self.context_bindings = lambda: {
            **previous(),
            "echo_contract": "1.12",
            "echo_policies": {
                key: fingerprint(row) for key, row in sorted(self.echo_policies.items())
            },
            **({"echo_networks": {
                key: fingerprint(row) for key, row in sorted(self.echo_networks.items())
            }} if self.echo_networks else {}),
        }

    @staticmethod
    def _engine():
        return fingerprint(
            {
                "review_engine": CurrentDesignProjectService._engine(),
                "echo_solver_runtime": {
                    key: version(key) for key in ("scipy", "numpy")
                },
            }
        )

    @property
    def preview_commands(self):
        return super().preview_commands | (
            {"design.propose_echo"} if self.echo_policies else set()
        )

    def preview(self, request, *, cancelled=None, ttl_seconds=900):
        req = None
        try:
            req = self.request_type.model_validate(
                request.to_record() if hasattr(request, "to_record") else request
            )
            if req.command_id == "design.propose_echo":
                return preview_echo(
                    self, req, cancelled=cancelled, ttl_seconds=ttl_seconds
                )
            return super().preview(req, cancelled=cancelled, ttl_seconds=ttl_seconds)
        except InterprocessLockError:
            code = "CANCELLED" if cancelled is not None and cancelled() else "TIMEOUT"
            return self._fail(req, SceneError(code, reason="ECHO_PREVIEW_BUSY"))
        except (ValueError, TypeError, OSError, KeyError) as exc:
            if str(exc) == "CANCELLED":
                exc = SceneError("CANCELLED")
            elif not isinstance(exc, SceneError) and str(exc).startswith("ECHO_"):
                exc = SceneError("INVALID_REQUEST", reason=str(exc))
            return self._fail(req, exc)

    def _params(self, req):
        if req.command_id == "design.transfer_echo":
            return EchoTransferParameters.model_validate(req.parameters).to_record()
        return super()._params(req)

    def _is_extension(self, command):
        return command == "design.transfer_echo" or super()._is_extension(command)

    def _extension_plan(self, req, snapshot, params):
        if req.command_id != "design.transfer_echo":
            return super()._extension_plan(req, snapshot, params)
        job, projection, portfolio, sha = open_echo(
            self,
            params["artifact_ref"],
            snapshot,
            expected_sha=params["artifact_manifest_sha256"],
        )
        matches = [
            x
            for x in job["layers"]
            if x["structure_digest"] == params["structure_digest"]
        ]
        if len(matches) != 1:
            raise SceneError("NOT_FOUND", reason="ECHO_EXACT_STRUCTURE_REQUIRED")
        layer = matches[0]
        before = state_of(snapshot)
        state = before.model_copy(deep=True)
        record_key = "ECHO:" + params["artifact_ref"] + ":" + params["structure_digest"]
        if record_key in state.imports:
            raise SceneError("INVALID_REQUEST", reason="ECHO_ALREADY_TRANSFERRED")
        source_id = uuid5(req.request_id, "echo-approved-transfer")
        state.sources.append(
            SourceRecord(
                source_uuid=source_id,
                identity={
                    "provider": "ECHO_RESEARCH",
                    "dataset_id": self.bindings.dataset_id,
                    "native_id": str(req.request_id),
                },
                sha256=sha,
                license="PROJECT_RESEARCH_OUTPUT",
                captured_at="NOT_RECORDED",
                transformation="ECHO_JOINT_FINITE_MODEL",
                confirmed=True,
            )
        )
        ids = []
        for name, model in (
            ("objects", EngineeringObject),
            ("topology", TopologyRelation),
        ):
            for raw in layer[name]:
                row = model.model_validate(raw)
                proof = uuid5(req.request_id, "echo-candidate:" + str(row.fw_uuid))
                row.evidence_uuids.append(proof)
                state.evidence.append(
                    EvidenceRecord(
                        fw_uuid=proof,
                        object_uuid=row.fw_uuid,
                        source_uuid=source_id,
                        source_entity_id=params["structure_digest"],
                        field_name="research_candidate_transfer",
                        raw_value={
                            "actor_id": req.actor_id,
                            "reason": params["reason"],
                        },
                        normalized_value={
                            "artifact_ref": params["artifact_ref"],
                            "structure_digest": params["structure_digest"],
                            "model_digest": portfolio.problem_digest,
                            "source_digest": projection.problem.source_digest,
                            "authority": "RESEARCH_ASSUMPTION",
                            "engineering_approval": False,
                        },
                        grade="DERIVED_RESEARCH",
                        rule_id="ECHO_EXPLICIT_CANDIDATE_TRANSFER",
                        rule_version="1.0",
                        confirmed=False,
                    )
                )
                getattr(state, name).append(row)
                ids.append(str(row.fw_uuid))
        for missing in portfolio.missing_items:
            state.issues.append(
                IssueRecord(
                    fw_uuid=uuid5(req.request_id, "echo-missing:" + missing),
                    rule_id=missing,
                    severity="BLOCKER",
                    object_uuids=[
                        x.fw_uuid for x in state.objects if str(x.fw_uuid) in ids
                    ],
                    blocks_publication=True,
                    message_key="echo." + missing.lower(),
                )
            )
        state.imports[record_key] = {
            "artifact_ref": params["artifact_ref"],
            "artifact_manifest_sha256": sha,
            "structure_digest": params["structure_digest"],
            "algorithm": "ECHO_JOINT_FINITE_MODEL",
            "input_digest": job["binding"]["input_digest"],
            "policy_digest": job["binding"]["policy_digest"],
            "producer_digest": job["binding"]["engine_digest"],
            "actor_id": req.actor_id,
            "reason": params["reason"],
            "object_uuids": ids,
            "missing_items": portfolio.missing_items,
            "construction_grade": False,
        }
        state.stage_reviews.setdefault("echo_transfers", {})[record_key] = str(
            req.request_id
        )
        state.dirty_uuids = sorted(
            set(state.dirty_uuids)
            | set(ids)
            | {x.demand_id for x in projection.problem.demands}
        )
        overlay(self._source(), state)
        encoded = state.to_record()
        if len(json.dumps(encoded, allow_nan=False).encode("utf-8")) > 24 * 1024 * 1024:
            raise SceneError("INVALID_REQUEST", reason="WORKING_STATE_SIZE_LIMIT")
        semantic = {
            "working_state": encoded,
            "requires_revalidation": True,
            "echo_transfer": {
                "artifact_ref": params["artifact_ref"],
                "artifact_manifest_sha256": sha,
                "structure_digest": params["structure_digest"],
                "transferred_object_count": len(layer["objects"]),
                "transferred_relation_count": len(layer["topology"]),
            },
        }
        return semantic, [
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

    def _extension_publication_guard(self, record, project):
        entry = record["plan"]["native_semantic"].get("echo_transfer")
        if entry:
            # Public reads deliberately refuse while a reservation is pending.
            # Rebuild the guarded before-view through the transaction's own
            # context path instead of trying to bypass that read barrier.
            from cad2gis.commands.execution_store import stored_result

            source = self._unapplied_context(record, project)
            audits = [
                self._audit(stored_result(row["result"]), row["intent"])
                for row in self.store.records()
            ]
            before = self._view(source, project, audits)
            open_echo(
                self,
                entry["artifact_ref"],
                before,
                expected_sha=entry["artifact_manifest_sha256"],
            )
        return super()._extension_publication_guard(record, project)

    def _extension_data(self, record, state, source, data):
        data = super()._extension_data(record, state, source, data)
        entry = record["plan"]["native_semantic"].get("echo_transfer")
        if entry:
            data.update(
                {
                    key: value
                    for key, value in entry.items()
                    if key != "artifact_manifest_sha256"
                }
            )
            data["missing_items"] = sorted(
                set(data["missing_items"])
                | set(
                    state.imports[
                        "ECHO:"
                        + entry["artifact_ref"]
                        + ":"
                        + entry["structure_digest"]
                    ]["missing_items"]
                )
            )
        return data
