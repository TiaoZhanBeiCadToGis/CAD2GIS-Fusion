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
from .payloads import READ_PAYLOADS, CandidateSummary
from .registry import PARAMETER_MODELS, descriptors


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
        seen = set()
        for row in self.candidates or []:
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
        return self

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
    ):
        if allowed_channel not in {"QGIS", "SCRIPT", "AGENT"}:
            raise ValueError("trusted channel required")
        if not isinstance(actor_id, str) or not actor_id.strip():
            raise ValueError("trusted actor required")
        self._loader = snapshot_loader
        self._channel = allowed_channel
        self._actor = actor_id
        self._catalog = {d.command_id: d for d in descriptors()}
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
                if key in self._READS
                and (
                    key != "design.compare_candidates"
                    or snapshot.candidates is not None
                )
            ]

    @staticmethod
    def _parse(value):
        return CommandRequest.model_validate(
            value.to_record() if isinstance(value, CommandRequest) else value
        )

    @staticmethod
    def _failure(req, error):
        return CommandResult(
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
        if req.command_id not in self._READS:
            raise SnapshotError(
                "CAPABILITY_UNAVAILABLE", capability=descriptor.capability
            )
        if (
            req.command_id == "design.compare_candidates"
            and snapshot.candidates is None
        ):
            raise SnapshotError(
                "CAPABILITY_UNAVAILABLE", reason="candidate_metrics_unavailable"
            )
        params = (
            PARAMETER_MODELS[req.command_id]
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
                str(x.candidate_uuid) for x in snapshot.candidates or []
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
                    snapshot.candidates or [], key=lambda x: str(x.candidate_uuid)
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
                data = READ_PAYLOADS[req.command_id].model_validate(data).to_record()
                return CommandResult(
                    request_id=req.request_id,
                    command_id=req.command_id,
                    status="SUCCEEDED",
                    data=data,
                    page=page,
                    provenance="REAL",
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
            parsed = CommandExecution.model_validate(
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
