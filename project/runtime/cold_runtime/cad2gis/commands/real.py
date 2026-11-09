"""Read-only provider for detached, validated domain snapshots.

This module needs only Python and Pydantic. It never invokes MockProvider,
generates a design, grants approval, writes files or repairs review caches.
The caller supplies trusted actor/channel and an adapter that reloads source
state; all guards and reads use the same detached snapshot per request.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue, StrictStr, ValidationError, model_validator

from cad2gis.scene.models import EngineeringPackage, fingerprint

from .models import (
    CommandError,
    CommandExecution,
    CommandRequest,
    CommandResult,
    Page,
    SelectionContext,
    ValidationSummary,
    WireModel,
)
from .payloads import READ_PAYLOADS, CadAuditData, CandidateSummary
from .registry import PARAMETER_MODELS, descriptors
from .v1_1 import TOPOLOGY_PARAMETERS, NativeTopologyData, RichCandidateSummary


class SnapshotError(ValueError):
    """An adapter's safe, transport-level failure (no local paths or secrets)."""

    def __init__(self, code="CAPABILITY_UNAVAILABLE", **details):
        self.error = CommandError(
            code=code, message_key=f"error.{code.lower()}", details=details
        )
        super().__init__(code)


class ReadSnapshot(WireModel):
    package: EngineeringPackage
    candidates: list[CandidateSummary] | None = None
    rich_candidates: list[RichCandidateSummary] | None = None
    native_topology: NativeTopologyData | None = None
    cad_audit: CadAuditData | None = None
    mapping_status: Literal["PASS", "FAIL", "UNVERIFIABLE"] | None = None
    project_validation: ValidationSummary = Field(
        default_factory=lambda: ValidationSummary(status="UNVERIFIABLE")
    )
    design_validation: ValidationSummary = Field(
        default_factory=lambda: ValidationSummary(status="UNVERIFIABLE")
    )
    project_missing_items: list[str] = Field(default_factory=list)
    design_missing_items: list[str] = Field(default_factory=list)
    source_binding: dict[StrictStr, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def candidate_references(self):
        objects = {x.fw_uuid for x in self.package.objects}
        object_states = {x.fw_uuid: x.state for x in self.package.objects}
        evidence = {x.fw_uuid for x in self.package.evidence}
        issues = {x.fw_uuid for x in self.package.issues}
        for validation in (self.project_validation, self.design_validation):
            if validation.status == "PASS" and validation.blocking_count:
                raise ValueError("passing validation cannot have blockers")
            if not set(validation.issue_uuids) <= issues:
                raise ValueError("validation references unknown issues")
        for rows in (self.candidates, self.rich_candidates):
            self._validate_candidates(rows or [], objects, object_states, evidence)
        if self.native_topology is not None:
            entries = self.native_topology.entities
            refs = [(x.kind, x.locator) for x in entries]
            uuids = [x.fw_uuid for x in entries]
            if len(set(refs)) != len(refs) or len(set(uuids)) != len(uuids):
                raise ValueError("duplicate native entity reference")
            if not set(uuids) <= objects | evidence | issues:
                raise ValueError("native entity references unknown record")
        return self

    def _validate_candidates(self, rows, objects, object_states, evidence):
        seen = set()
        for row in rows:
            if row.candidate_uuid in seen:
                raise ValueError("duplicate candidate summary UUID")
            seen.add(row.candidate_uuid)
            if (
                not {row.candidate_uuid, *row.object_uuids, *row.route_segment_uuids}
                <= objects
            ):
                raise ValueError("candidate summary references unknown objects")
            if object_states[row.candidate_uuid] not in {"CANDIDATE", "APPROVED_DRAFT"}:
                raise ValueError("candidate summary requires a candidate object")
            if row.sample_kind != self.package.manifest.sample_kind:
                raise ValueError("candidate sample kind differs from package")
            if not set(row.evidence_uuids) <= evidence:
                raise ValueError("candidate summary references unknown evidence")

    def context(self):
        manifest = self.package.manifest
        return SelectionContext(
            project_uuid=manifest.project_uuid,
            scene_uuid=manifest.scene_uuid,
            revision=self.package.revision,
            versions=manifest.versions.model_copy(deep=True),
            scene_fingerprint=fingerprint(self),
            project_crs=manifest.project_crs,
        )


class RealCommandProvider:
    _READS = frozenset(
        {
            "project.check_readiness",
            "design.check_readiness",
            "selection.inspect",
            "gap.list",
            "scene.audit_sources",
            "validation.run",
            "design.compare_candidates",
        }
    )

    def __init__(
        self,
        snapshot_loader: Callable[[], ReadSnapshot],
        *,
        allowed_channel: Literal["QGIS", "SCRIPT", "AGENT"],
        actor_id: str,
        contract_version: Literal[
            "1.0", "1.1", "1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9", "1.10", "1.11", "1.12", "1.13"
        ] = "1.0",
    ):
        if allowed_channel not in {"QGIS", "SCRIPT", "AGENT"}:
            raise ValueError("trusted channel required")
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise ValueError("trusted actor required")
        self._loader = snapshot_loader
        self._channel = allowed_channel
        self._actor = actor_id
        self._version = contract_version
        if contract_version == "1.0":
            self._request_type, self._result_type, self._execution_type = (
                CommandRequest,
                CommandResult,
                CommandExecution,
            )
            self._parameters, self._payloads = PARAMETER_MODELS, READ_PAYLOADS
            catalog = descriptors()
        elif contract_version in {
            "1.1",
            "1.2",
            "1.3",
            "1.4",
            "1.5",
            "1.6",
            "1.7",
            "1.8",
            "1.9",
            "1.10",
            "1.11",
            "1.12",
            "1.13",
        }:
            if contract_version == "1.1":
                from . import v1_1 as versioned
            elif contract_version == "1.2":
                from . import v1_2 as versioned
            elif contract_version == "1.3":
                from . import v1_3 as versioned
            elif contract_version == "1.4":
                from . import v1_4 as versioned
            elif contract_version == "1.5":
                from . import v1_5 as versioned
            elif contract_version == "1.6":
                from . import v1_6 as versioned
            elif contract_version == "1.7":
                from . import v1_7 as versioned
            elif contract_version == "1.8":
                from . import v1_8 as versioned
            elif contract_version == '1.13':
                from . import v1_13 as versioned
            elif contract_version == '1.12':
                from . import v1_12 as versioned
            elif contract_version == '1.11':
                from . import v1_11 as versioned
            elif contract_version == '1.10':
                from . import v1_10 as versioned
            else:
                from . import v1_9 as versioned

            self._request_type, self._result_type, self._execution_type = (
                getattr(
                    versioned, "CommandRequestV" + contract_version.replace(".", "_")
                ),
                getattr(
                    versioned, "CommandResultV" + contract_version.replace(".", "_")
                ),
                getattr(
                    versioned, "CommandExecutionV" + contract_version.replace(".", "_")
                ),
            )
            self._parameters, self._payloads = (
                versioned.PARAMETER_MODELS,
                versioned.READ_PAYLOADS,
            )
            catalog = versioned.descriptors()
        else:
            raise ValueError("unsupported command contract version")
        self._catalog = {d.command_id: d for d in catalog}
        self._intents: dict[UUID, str] = {}
        self._lock = threading.RLock()

    def _load(self):
        value = self._loader()
        # Revalidate even model instances: an adapter may hold mutable records.
        return ReadSnapshot.model_validate(
            value.to_record() if isinstance(value, ReadSnapshot) else value
        )

    def context(self):
        with self._lock:
            return self._load().context()

    def describe(self):
        with self._lock:
            snapshot = self._load()
            return [
                d.model_copy(update={"implementation": "REAL"}, deep=True)
                for key, d in self._catalog.items()
                if self._supports(key, snapshot)
            ]

    def _candidate_rows(self, snapshot):
        return (
            snapshot.rich_candidates
            if self._version != "1.0" and snapshot.rich_candidates is not None
            else snapshot.candidates
        )

    def _supports(self, key, snapshot):
        if key == "cad.audit":
            return snapshot.cad_audit is not None
        if key == "mapping.inspect":
            return snapshot.mapping_status is not None
        if self._version in {
            "1.2",
            "1.3",
            "1.4",
            "1.5",
            "1.6",
            "1.7",
            "1.8",
            "1.9",
            "1.10",
            "1.11",
            "1.12",
            "1.13",
        } and key in {
            "scene.inspect",
            "context.inspect",
            "context.details",
        }:
            return True
        if key == "design.compare_candidates":
            return self._candidate_rows(snapshot) is not None
        if self._version != "1.0" and key in {
            "object.details",
            "evidence.inspect",
            "relation.inspect",
        }:
            return True
        if self._version != "1.0" and key in TOPOLOGY_PARAMETERS:
            return snapshot.native_topology is not None
        return key in self._READS

    def _parse(self, value):
        return self._request_type.model_validate(
            value.to_record() if isinstance(value, CommandRequest) else value
        )

    def _failure(self, req, error):
        return self._result_type(
            request_id=req.request_id if req else UUID(int=0),
            command_id=req.command_id if req else "invalid.request",
            status="FAILED",
            error=error,
            provenance="REAL",
        )

    def _authorize(self, req):
        descriptor = self._catalog.get(req.command_id)
        if descriptor is None:
            raise SnapshotError("COMMAND_NOT_FOUND")
        if req.channel != self._channel or req.actor_id != self._actor:
            raise SnapshotError("AGENT_FORBIDDEN")
        if self._channel == "AGENT" and descriptor.agent_exposure == "NONE":
            raise SnapshotError("AGENT_FORBIDDEN")
        return descriptor

    def _guard(self, req, snapshot):
        descriptor = self._authorize(req)
        live = snapshot.context()
        if (
            req.context.project_uuid,
            req.context.scene_uuid,
            req.context.project_crs,
        ) != (live.project_uuid, live.scene_uuid, live.project_crs):
            raise SnapshotError("CONTEXT_MISMATCH")
        if req.context.revision != live.revision:
            raise SnapshotError(
                "REVISION_CONFLICT",
                expected=live.revision,
                received=req.context.revision,
            )
        if req.context.versions != live.versions:
            raise SnapshotError("VERSION_CONFLICT")
        if req.context.scene_fingerprint != live.scene_fingerprint:
            raise SnapshotError("VERSION_CONFLICT", field="scene_fingerprint")
        if not self._supports(req.command_id, snapshot):
            raise SnapshotError(
                "CAPABILITY_UNAVAILABLE", capability=descriptor.capability
            )
        params = (
            self._parameters[req.command_id]
            .model_validate(req.parameters)
            .model_dump(mode="json")
        )
        objects = {x.fw_uuid: x for x in snapshot.package.objects}
        for ref in req.context.selection:
            if (
                ref.fw_uuid not in objects
                or objects[ref.fw_uuid].object_type != ref.object_type
            ):
                raise SnapshotError("NOT_FOUND", field="selection")
        if "candidate_uuids" in params:
            ids = params["candidate_uuids"]
            if len(ids) != len(set(ids)):
                raise SnapshotError("INVALID_REQUEST", field="candidate_uuids")
            if not set(ids) <= {
                str(x.candidate_uuid) for x in self._candidate_rows(snapshot) or []
            }:
                raise SnapshotError("NOT_FOUND", field="candidate_uuids")
        digest = fingerprint(req)
        if req.request_id in self._intents and self._intents[req.request_id] != digest:
            raise SnapshotError("IDEMPOTENCY_CONFLICT")
        self._intents[req.request_id] = digest
        return params

    @staticmethod
    def _page(rows, params):
        ordered = sorted(rows, key=lambda x: str(x.fw_uuid))
        offset, limit = params["offset"], params["limit"]
        end = offset + limit
        return {"items": [x.to_record() for x in ordered[offset:end]]}, Page(
            offset=offset,
            limit=limit,
            total=len(ordered),
            next_offset=end if end < len(ordered) else None,
        )

    def _read(self, req, snapshot, params):
        package = snapshot.package
        key = req.command_id
        if key == "cad.audit":
            return snapshot.cad_audit.to_record(), None
        if key == "mapping.inspect":
            return {
                "items": [x.to_record() for x in package.objects],
                "mapping_status": snapshot.mapping_status,
            }, None
        if key == "scene.inspect":
            return {
                "manifest": package.manifest.to_record(),
                "revision": package.revision,
                "counts": {
                    "context_raw": sum(x.stage == "RAW" for x in package.context),
                    "context_normalized": sum(
                        x.stage == "NORMALIZED" for x in package.context
                    ),
                    "engineering_objects": len(package.objects),
                    "admin_candidates": len(package.manifest.admin_areas),
                    "issues": len(package.issues),
                },
            }, None
        if key == "context.inspect":
            if params["source_uuid"] is not None and UUID(
                params["source_uuid"]
            ) not in {x.source_uuid for x in package.manifest.sources}:
                raise SnapshotError("NOT_FOUND", field="source_uuid")
            return self._page(
                [
                    x
                    for x in package.context
                    if (params["role"] is None or x.role == params["role"])
                    and (params["stage"] is None or x.stage == params["stage"])
                    and (
                        params["source_uuid"] is None
                        or str(x.source_uuid) == params["source_uuid"]
                    )
                ],
                params,
            )
        if key == "context.details":
            target = UUID(params["feature_uuid"])
            feature = next((x for x in package.context if x.fw_uuid == target), None)
            if feature is None:
                raise SnapshotError("NOT_FOUND", field="feature_uuid")
            raw = next(
                (
                    x
                    for x in package.context
                    if str(x.fw_uuid) == getattr(feature, "raw_feature_uuid", None)
                ),
                None,
            )
            areas = [
                x
                for x in package.manifest.admin_areas
                if getattr(x, "derived_from_context_uuid", None) == str(target)
            ]
            targets = {target, *(x.fw_uuid for x in areas)}
            return {
                "feature": feature.to_record(),
                "raw_feature": raw.to_record() if raw else None,
                "source": next(
                    x.to_record()
                    for x in package.manifest.sources
                    if x.source_uuid == feature.source_uuid
                ),
                "evidence": [
                    x.to_record() for x in package.evidence if x.object_uuid == target
                ],
                "issues": [
                    x.to_record()
                    for x in package.issues
                    if targets.intersection(x.object_uuids)
                ],
                "admin_areas": [x.to_record() for x in areas],
            }, None
        if key == "relation.inspect":
            target = UUID(params["relation_uuid"])
            relation = next((x for x in package.topology if x.fw_uuid == target), None)
            if relation is None:
                raise SnapshotError("NOT_FOUND", field="relation_uuid")
            return {
                "relation": relation.to_record(),
                "evidence": [
                    x.to_record()
                    for x in package.evidence
                    if x.fw_uuid in relation.evidence_uuids
                ],
                "issues": [
                    x.to_record() for x in package.issues if target in x.object_uuids
                ],
            }, None
        if key == "object.details":
            target = UUID(params["object_uuid"])
            obj = next((x for x in package.objects if x.fw_uuid == target), None)
            if obj is None:
                raise SnapshotError("NOT_FOUND", field="object_uuid")
            relations = [
                x
                for x in package.topology
                if target in {x.from_uuid, x.to_uuid}
                or getattr(x, "owner_uuid", None) == str(target)
            ]
            ev_ids = set(obj.evidence_uuids) | {
                e for x in relations for e in x.evidence_uuids
            }
            ids = {target, *(x.fw_uuid for x in relations)}
            return {
                "object": obj.to_record(),
                "relations": [x.to_record() for x in relations],
                "evidence": [
                    x.to_record() for x in package.evidence if x.fw_uuid in ev_ids
                ],
                "issues": [
                    x.to_record()
                    for x in package.issues
                    if ids.intersection(x.object_uuids)
                ],
            }, None
        if key == "evidence.inspect":
            target = UUID(params["evidence_uuid"])
            ev = next((x for x in package.evidence if x.fw_uuid == target), None)
            if ev is None:
                raise SnapshotError("NOT_FOUND", field="evidence_uuid")
            linked = {ev.object_uuid} | {
                x.fw_uuid
                for x in [*package.objects, *package.topology]
                if target in x.evidence_uuids
            }
            return {
                "evidence": ev.to_record(),
                "linked_object_uuids": [str(x) for x in sorted(linked, key=str)],
            }, None
        if key in TOPOLOGY_PARAMETERS:
            from .adapters.topology import run_topology_query

            return run_topology_query(snapshot, key, params)
        if key in {"project.check_readiness", "design.check_readiness"}:
            design = key == "design.check_readiness"
            validation = (
                snapshot.design_validation if design else snapshot.project_validation
            )
            missing = (
                snapshot.design_missing_items
                if design
                else snapshot.project_missing_items
            )
            return {
                "ready": validation.status == "PASS"
                and validation.blocking_count == 0
                and package.manifest.crs_confirmed
                and not missing,
                "project_uuid": str(package.manifest.project_uuid),
                "scene_uuid": str(package.manifest.scene_uuid),
                "revision": package.revision,
                "project_crs": package.manifest.project_crs,
                "publication_status": "NOT_PUBLISHED",
                "frozen": package.manifest.frozen,
                "missing_items": list(missing),
                "validation": validation.to_record(),
                "implementation": "REAL",
            }, None
        if key == "selection.inspect":
            selected = {x.fw_uuid for x in req.context.selection}
            return self._page(
                [x for x in package.objects if not selected or x.fw_uuid in selected],
                params,
            )
        if key == "gap.list":
            return self._page(package.issues, params)
        if key == "scene.audit_sources":
            return {
                "sources": [
                    x.to_record()
                    for x in sorted(
                        package.manifest.sources, key=lambda x: str(x.source_uuid)
                    )
                ],
                "audit_status": "UNVERIFIABLE",
            }, None
        if key == "validation.run":
            return {
                "validation": snapshot.design_validation.to_record(),
                "issues": [
                    x.to_record()
                    for x in sorted(package.issues, key=lambda x: str(x.fw_uuid))
                ],
            }, None
        ids = set(params["candidate_uuids"])
        return {
            "candidates": [
                x.to_record()
                for x in sorted(
                    self._candidate_rows(snapshot) or [],
                    key=lambda x: str(x.candidate_uuid),
                )
                if str(x.candidate_uuid) in ids
            ],
            "algorithm_status": "REAL",
        }, None

    def request(self, request):
        with self._lock:
            req = None
            try:
                req = self._parse(request)
                self._authorize(req)
                snapshot = self._load()
                params = self._guard(req, snapshot)
                data, page = self._read(req, snapshot, params)
                data = self._payloads[req.command_id].model_validate(data).to_record()
                labels = (
                    {
                        "sample_kind": snapshot.package.manifest.sample_kind,
                        "input_role": getattr(
                            snapshot.package.manifest, "input_role", "NOT_RECORDED"
                        ),
                    }
                    if self._version != "1.0"
                    else {}
                )
                return self._result_type(
                    request_id=req.request_id,
                    command_id=req.command_id,
                    status="SUCCEEDED",
                    data=data,
                    page=page,
                    provenance="REAL",
                    **labels,
                )
            except SnapshotError as exc:
                return self._failure(req, exc.error)
            except (ValidationError, TypeError, ValueError):
                return self._failure(
                    req,
                    CommandError(
                        code="INVALID_REQUEST", message_key="error.invalid_request"
                    ),
                )
            except OSError:
                return self._failure(
                    req,
                    CommandError(
                        code="CAPABILITY_UNAVAILABLE",
                        message_key="error.capability_unavailable",
                    ),
                )

    def preview(self, request):
        # A read-only backend does not manufacture diffs or previews.
        return self._unavailable(request)

    def _unavailable(self, request):
        try:
            req = self._parse(request)
        except (ValidationError, TypeError, ValueError):
            return self._failure(
                None,
                CommandError(
                    code="INVALID_REQUEST", message_key="error.invalid_request"
                ),
            )
        descriptor = self._catalog.get(req.command_id)
        if (
            req.channel != self._channel
            or req.actor_id != self._actor
            or (
                self._channel == "AGENT"
                and descriptor
                and descriptor.agent_exposure == "NONE"
            )
        ):
            return self._failure(
                req,
                CommandError(
                    code="AGENT_FORBIDDEN", message_key="error.agent_forbidden"
                ),
            )
        code = "CAPABILITY_UNAVAILABLE" if descriptor else "COMMAND_NOT_FOUND"
        return self._failure(
            req, CommandError(code=code, message_key=f"error.{code.lower()}")
        )

    def execute(self, execution):
        try:
            parsed = self._execution_type.model_validate(
                execution.to_record()
                if isinstance(execution, CommandExecution)
                else execution
            )
        except (ValidationError, TypeError, ValueError):
            return self._failure(
                None,
                CommandError(
                    code="INVALID_REQUEST", message_key="error.invalid_request"
                ),
            )
        return self._unavailable(parsed.request)

    def result(self, execution_id: UUID):
        return None
