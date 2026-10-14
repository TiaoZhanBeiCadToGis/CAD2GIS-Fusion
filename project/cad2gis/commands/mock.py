"""In-memory G0 integration provider. No files or source facts are written.

Successful execution simulates only a revision/receipt (and mock freeze flag).
It does not implement or replace the existing engineering review state machine.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import threading
from typing import Callable
from uuid import UUID, uuid4

from pydantic import ValidationError

from cad2gis.scene.models import EngineeringPackage, SceneManifest, fingerprint
from .models import (
    Change, CommandError, CommandExecution, CommandPreview, CommandReceipt,
    CommandRequest, CommandResult, ObjectRef, Page, SelectionContext, ValidationSummary,
)
from .registry import PARAMETER_MODELS, descriptors
from .payloads import READ_PAYLOADS, PreviewData, ScenePreviewData


@dataclass(frozen=True)
class FixturePreview:
    request: CommandRequest
    preview: CommandPreview


class _Failure(Exception):
    def __init__(self, code, **details):
        self.error = CommandError(code=code, message_key=f"error.{code.lower()}",
                                  retryable=code in {"TIMEOUT", "REVISION_CONFLICT"}, details=details)


class MockProvider:
    def __init__(self, fixture="normal", *, clock: Callable[[], datetime] | None = None,
                 allowed_channel=None, id_factory=uuid4):
        if fixture not in {"normal", "crs_blocked", "import_failure", "topology_gap",
                            "stale_preview", "fibre_breakpoint", "multi_cable_corridor", "transaction_failure"}:
            raise ValueError("unknown G0 fixture")
        path = Path(__file__).with_name("fixtures") / f"{fixture}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        self._package = EngineeringPackage.model_validate(record["package"])
        self._candidates = record["candidates"]
        self._behavior = record["behavior"]
        self._catalog = {d.command_id: d for d in descriptors()}
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._id_factory = id_factory
        self._allowed_channel = allowed_channel
        self._previews = {}
        self._preview_results = {}
        self._intents = {}
        self._results = {}
        self._executed_requests = set()
        self._lock = threading.RLock()

    def describe(self):
        return [d.model_copy(deep=True) for d in self._catalog.values()]

    def package(self):
        with self._lock:
            return self._package.model_copy(deep=True)

    def context(self):
        with self._lock:
            manifest = self._package.manifest
            return SelectionContext(project_uuid=manifest.project_uuid, scene_uuid=manifest.scene_uuid,
                                    revision=self._package.revision, versions=manifest.versions.model_copy(deep=True),
                                    scene_fingerprint=fingerprint(self._package),
                                    project_crs=manifest.project_crs)

    @staticmethod
    def _parse(value):
        if isinstance(value, CommandRequest):
            value = value.model_dump(mode="json", by_alias=True)
        return CommandRequest.model_validate(value)

    def _guard(self, req):
        descriptor = self._catalog.get(req.command_id)
        if descriptor is None:
            raise _Failure("COMMAND_NOT_FOUND")
        if self._allowed_channel is not None and req.channel != self._allowed_channel:
            raise _Failure("AGENT_FORBIDDEN")
        if req.channel == "AGENT" and descriptor.agent_exposure == "NONE":
            raise _Failure("AGENT_FORBIDDEN")
        live = self.context()
        if (req.context.project_uuid, req.context.scene_uuid, req.context.project_crs) != (
                live.project_uuid, live.scene_uuid, live.project_crs):
            raise _Failure("CONTEXT_MISMATCH")
        if req.context.revision != live.revision:
            raise _Failure("REVISION_CONFLICT", expected=live.revision, received=req.context.revision)
        if req.context.versions != live.versions:
            raise _Failure("VERSION_CONFLICT")
        if req.context.scene_fingerprint != live.scene_fingerprint:
            raise _Failure("VERSION_CONFLICT", field="scene_fingerprint")
        if descriptor.requires_crs and not self._package.manifest.crs_confirmed:
            raise _Failure("CRS_REQUIRED")
        if descriptor.risk == "WRITE" and self._package.manifest.frozen:
            raise _Failure("PROJECT_FROZEN")
        try:
            params = PARAMETER_MODELS[req.command_id].model_validate(req.parameters).model_dump(mode="json")
        except ValidationError:
            raise _Failure("INVALID_REQUEST", field="parameters") from None
        objects = {str(o.fw_uuid): o for o in self._package.objects}
        for ref in req.context.selection:
            obj = objects.get(str(ref.fw_uuid))
            if obj is None or obj.object_type != ref.object_type:
                raise _Failure("NOT_FOUND", field="selection")
        for field in ("object_uuid", "candidate_uuid"):
            if field in params and params[field] not in objects:
                raise _Failure("NOT_FOUND", field=field)
        candidate_ids = {item["candidate_uuid"] for item in self._candidates}
        for key in ("candidate_uuid", "candidate_uuids"):
            if key in params:
                values = params[key] if isinstance(params[key], list) else [params[key]]
                if not set(values) <= candidate_ids:
                    raise _Failure("NOT_FOUND", field=key)
        if "gap_uuids" in params and not set(params["gap_uuids"]) <= {str(x.fw_uuid) for x in self._package.issues}:
            raise _Failure("NOT_FOUND", field="gap_uuids")
        if params.get("admin_area_uuid") is not None and params["admin_area_uuid"] not in {str(a.fw_uuid) for a in self._package.manifest.admin_areas}:
            raise _Failure("NOT_FOUND", field="admin_area_uuid")
        if "source_uuids" in params and not set(params["source_uuids"]) <= {str(s.source_uuid) for s in self._package.manifest.sources}:
            raise _Failure("NOT_FOUND", field="source_uuids")
        return descriptor, params

    def _failure(self, req, failure, receipt=None):
        return CommandResult(request_id=req.request_id, command_id=req.command_id,
                             status="FAILED", error=failure.error, receipt=receipt, provenance="MOCK")

    def _bind_intent(self, req):
        intent = fingerprint(req)
        previous = self._intents.get(req.request_id)
        if previous is not None and previous != intent:
            raise _Failure("IDEMPOTENCY_CONFLICT")
        self._intents[req.request_id] = intent

    @staticmethod
    def _invalid_request():
        # Malformed envelopes have no trustworthy correlation ID.
        return CommandResult(request_id=UUID(int=0), command_id="invalid.request", status="FAILED",
                             error=CommandError(code="INVALID_REQUEST", message_key="error.invalid_request"),
                             provenance="MOCK")

    def request(self, request):
        with self._lock:
            try:
                req = self._parse(request)
            except (ValidationError, TypeError, ValueError):
                return self._invalid_request()
            try:
                descriptor, params = self._guard(req)
                if descriptor.risk != "READ":
                    return self.preview(req)
                self._bind_intent(req)
                data, page = self._read(req, params)
                data = READ_PAYLOADS[req.command_id].model_validate(data).model_dump(mode="json")
                return CommandResult(request_id=req.request_id, command_id=req.command_id,
                                     status="SUCCEEDED", data=data, page=page, provenance="MOCK")
            except _Failure as failure:
                return self._failure(req, failure)

    def _validation(self):
        issues = self._package.issues
        count = sum(i.blocks_publication for i in issues)
        return ValidationSummary(status="FAIL" if count else "UNVERIFIABLE",
                                 blocking_count=count, issue_uuids=[i.fw_uuid for i in issues])

    @staticmethod
    def _page(items, params):
        offset, limit = params["offset"], params["limit"]
        end = offset + limit
        return {"items": deepcopy(items[offset:end])}, Page(offset=offset, limit=limit, total=len(items),
                                                            next_offset=end if end < len(items) else None)

    def _read(self, req, params):
        key = req.command_id
        package = self._package
        if key in {"project.check_readiness", "design.check_readiness"}:
            return dict(ready=package.manifest.crs_confirmed and not any(i.blocks_publication for i in package.issues),
                        project_uuid=str(package.manifest.project_uuid), scene_uuid=str(package.manifest.scene_uuid),
                        revision=package.revision, project_crs=package.manifest.project_crs,
                        publication_status="NOT_PUBLISHED", frozen=package.manifest.frozen,
                        missing_items=package.manifest.missing_items,
                        validation=self._validation().model_dump(mode="json"), implementation="MOCK_ONLY"), None
        if key == "selection.inspect":
            selected = {r.fw_uuid for r in req.context.selection}
            return self._page([o.model_dump(mode="json") for o in package.objects
                               if not selected or o.fw_uuid in selected], params)
        if key == "gap.list":
            return self._page([i.model_dump(mode="json") for i in package.issues], params)
        if key == "scene.audit_sources":
            return dict(sources=[s.model_dump(mode="json") for s in package.manifest.sources],
                        audit_status="UNVERIFIABLE"), None
        if key == "cad.audit":
            return dict(audit_status="UNVERIFIABLE", losses=[], physical_partition_confirmed=False), None
        if key == "mapping.inspect":
            return dict(items=[o.model_dump(mode="json") for o in package.objects],
                        mapping_status="UNVERIFIABLE"), None
        if key == "trace.run":
            return dict(object_uuid=params["object_uuid"], level=params["level"],
                        status="UNVERIFIABLE", stop_reason=self._behavior["trace_stop"],
                        visited_uuids=[params["object_uuid"]], inferred_connections=[]), None
        if key == "corridor.expand_display":
            rows = [r for r in package.carriers if str(r.corridor_uuid) == params["corridor_uuid"]]
            if not rows:
                raise _Failure("NOT_FOUND", field="corridor_uuid")
            return dict(corridor_uuid=params["corridor_uuid"], temporary=True,
                        cable_uuids=[str(r.cable_uuid) for r in rows], cleanup_required=True), None
        if key == "design.compare_candidates":
            return dict(candidates=deepcopy([c for c in self._candidates if c["candidate_uuid"] in params["candidate_uuids"]]),
                        algorithm_status="MOCK_ONLY"), None
        if key == "validation.run":
            return dict(validation=self._validation().model_dump(mode="json"),
                        issues=[i.model_dump(mode="json") for i in package.issues]), None
        raise _Failure("CAPABILITY_UNAVAILABLE")

    def preview(self, request):
        with self._lock:
            try:
                req = self._parse(request)
            except (ValidationError, TypeError, ValueError):
                return self._invalid_request()
            try:
                descriptor, params = self._guard(req)
                if descriptor.risk == "READ":
                    raise _Failure("INVALID_REQUEST", reason="read_command_has_no_preview")
                self._bind_intent(req)
                if req.request_id in self._preview_results:
                    return self._preview_results[req.request_id].model_copy(deep=True)
                if req.command_id in {"scene.fetch_roads", "scene.fetch_buildings", "scene.import_context_data"} and self._behavior["import_failed"]:
                    raise _Failure("IMPORT_FAILED", roles=["roads", "buildings"])
                diff = []
                if descriptor.risk == "WRITE":
                    target = params.get("candidate_uuid", str(req.context.project_uuid))
                    diff = [Change(operation="UPDATE", target=ObjectRef(fw_uuid=target,
                                   object_type="CABLE" if "candidate_uuid" in params else "PROJECT"),
                                   field="mock_operation", before=None,
                                   after={"command_id": req.command_id, "parameters": params})]
                preview = CommandPreview(preview_id=self._id_factory(), request_id=req.request_id, command_id=req.command_id,
                                         context=req.context.model_copy(deep=True), intent_sha256=fingerprint(req),
                                         diff_sha256=fingerprint([d.model_dump(mode="json") for d in diff]),
                                         expires_at=self._clock() + timedelta(minutes=5),
                                         requires_approval=descriptor.risk == "WRITE", diff=diff,
                                         validation=self._validation(), provenance="MOCK")
                self._previews[preview.preview_id] = preview.model_copy(deep=True)
                candidates = self._candidates
                if "candidate_uuid" in params:
                    candidates = [c for c in candidates if c["candidate_uuid"] == params["candidate_uuid"]]
                if req.command_id.startswith("scene."):
                    manifest = self._package.manifest.model_copy(deep=True)
                    if req.command_id == "scene.define_aoi":
                        manifest = SceneManifest.model_validate({**manifest.to_record(), "aoi": params["aoi"], "project_crs": params["crs"]})
                    if req.command_id == "scene.build_package" and params.get("confirm_admin"):
                        for area in manifest.admin_areas:
                            if str(area.fw_uuid) == params["admin_area_uuid"]:
                                area.confirmed = True
                    data = ScenePreviewData(candidates=[], algorithm_status="MOCK_ONLY", parameters=params,
                                            scene_manifest=manifest, context=deepcopy(self._package.context),
                                            import_status="MOCK_ONLY")
                else:
                    data = PreviewData(candidates=deepcopy(candidates), algorithm_status="MOCK_ONLY", parameters=params)
                result = CommandResult(request_id=req.request_id, command_id=req.command_id, status="PREVIEW",
                                       preview=preview, provenance="MOCK", data=data.to_record())
                self._preview_results[req.request_id] = result.model_copy(deep=True)
                return result
            except _Failure as failure:
                return self._failure(req, failure)

    def execute(self, execution):
        with self._lock:
            try:
                value = execution.model_dump(mode="json") if isinstance(execution, CommandExecution) else execution
                run = CommandExecution.model_validate(value)
            except (ValidationError, TypeError, ValueError):
                return self._invalid_request()
            key = fingerprint(run)
            existing = self._results.get(run.execution_id)
            if existing:
                if existing[0] == key:
                    return existing[1].model_copy(deep=True)
                return self._failure(run.request, _Failure("IDEMPOTENCY_CONFLICT"))
            req = run.request
            before = self._package.revision
            try:
                descriptor, _ = self._guard(req)
                if descriptor.risk != "WRITE":
                    raise _Failure("CAPABILITY_UNAVAILABLE", reason="preview_only")
                preview = self._previews.get(run.preview_id)
                if preview is None:
                    raise _Failure("PREVIEW_NOT_FOUND")
                if req.request_id in self._executed_requests:
                    raise _Failure("IDEMPOTENCY_CONFLICT")
                if fingerprint(req) != preview.intent_sha256 or run.diff_sha256 != preview.diff_sha256:
                    raise _Failure("PREVIEW_MISMATCH")
                if self._clock() >= preview.expires_at:
                    raise _Failure("PREVIEW_EXPIRED")
                if run.approved_by != req.actor_id or not run.approval_reason:
                    raise _Failure("APPROVAL_REQUIRED")
                if self._behavior["transaction_failed"]:
                    raise _Failure("TRANSACTION_FAILED")
                # Commit only the mock transport state. No review status or fact edit.
                after = before + 1
                receipt = self._receipt(run, before, after, None)
                result = CommandResult(request_id=req.request_id, command_id=req.command_id,
                                       status="SUCCEEDED", receipt=receipt, provenance="MOCK",
                                       data={"simulated": True, "domain_write_performed": False})
                self._package.revision = after
                if req.command_id == "draft.freeze":
                    self._package.manifest.frozen = True
                self._executed_requests.add(req.request_id)
            except _Failure as failure:
                result = self._failure(req, failure, self._receipt(run, before, before, failure.error))
            self._results[run.execution_id] = (key, result.model_copy(deep=True))
            return result

    def _receipt(self, run, before, after, error):
        return CommandReceipt(receipt_id=self._id_factory(), execution_id=run.execution_id,
                              request_id=run.request.request_id, command_id=run.request.command_id,
                              preview_id=run.preview_id, diff_sha256=run.diff_sha256,
                              versions=run.request.context.versions, actor_id=run.request.actor_id,
                              scene_fingerprint=run.request.context.scene_fingerprint,
                              completed_at=self._clock(),
                              project_uuid=run.request.context.project_uuid, scene_uuid=run.request.context.scene_uuid,
                              revision_before=before, revision_after=after,
                              status="FAILED" if error else "SUCCEEDED", error=error,
                              validation=self._validation(), provenance="MOCK")

    def result(self, execution_id):
        with self._lock:
            existing = self._results.get(UUID(str(execution_id)))
            return existing[1].model_copy(deep=True) if existing else None

    def fixture_preview(self):
        """Return the fixed stale-context example, solely from the stale fixture."""
        candidate = self._candidates[0]["candidate_uuid"]
        context = self.context()
        context.revision = 0
        req = CommandRequest(request_id=UUID("bbc112a5-24b7-57dd-8b23-a4153c85a3f7"),
                             command_id="review.apply_decision", actor_id="reviewer-1", channel="QGIS",
                             context=context, parameters=dict(candidate_uuid=candidate, action="ACCEPT", reason="Synthetic review"))
        preview = CommandPreview(preview_id=UUID("5c17d3cf-154f-5ac3-8183-6583953e82fd"),
                                 request_id=req.request_id, command_id=req.command_id, context=context,
                                 intent_sha256=fingerprint(req), diff_sha256=fingerprint([]),
                                 expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc), requires_approval=True,
                                 validation=self._validation(), provenance="MOCK")
        self._previews[preview.preview_id] = preview.model_copy(deep=True)
        return FixturePreview(req, preview)
