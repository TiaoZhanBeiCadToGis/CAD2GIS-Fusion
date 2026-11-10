"""Durable logical review over the existing native workspace state machine."""

import importlib.metadata
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError

from cad2gis.design.engineering_workspace_review import EngineeringReviewSession
from cad2gis.design.engineering_workspace_versioning import (
    create_engineering_draft,
    load_engineering_draft,
    prepare_engineering_draft,
)
from cad2gis.design.locking import interprocess_lock
from cad2gis.design.review import ReviewError
from cad2gis.engine_identity import engine_identity
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError, check_cancelled

from ..execution_store import (
    ExecutionStore,
    ProjectState,
    stored_execution,
    stored_request,
    stored_result,
)
from ..models import Change, CommandError, ValidationSummary
from ..real import ReadSnapshot, SnapshotError
from ..registry import FreezeParameters, NoParameters, ReviewParameters
from ..v1_5 import (
    CommandExecutionV1_5,
    CommandPreviewV1_5,
    CommandReceiptV1_5,
    CommandRequestV1_5,
    CommandResultV1_5,
)
from ..v1_6 import CommandReceiptV1_6, CommandResultV1_6
from .survey import _sha
from .workspace import read_workspace_snapshot

REVIEW_COMMANDS = {
    "project.migrate_review",
    "review.preview_decision",
    "review.apply_decision",
    "draft.freeze",
}
WRITE_COMMANDS = {"project.migrate_review", "review.apply_decision", "draft.freeze"}


class ReviewProjectService:
    request_type = CommandRequestV1_5
    execution_type = CommandExecutionV1_5
    preview_type = CommandPreviewV1_5
    receipt_type = CommandReceiptV1_5
    result_type = CommandResultV1_5
    supports_working_state = False
    supports_stage_reviews = False
    review_commands = REVIEW_COMMANDS
    write_commands = WRITE_COMMANDS

    def _is_extension(self, command):
        return False

    def _prepare_extension_transaction(self, req, snapshot, params, semantic):
        return None

    def __init__(
        self,
        workspace_path,
        bindings,
        *,
        actor_id,
        allowed_channel,
        sample_kind,
        scratch_root,
        failure_hook=None,
        context_bindings=None,
    ):
        if (
            not actor_id
            or allowed_channel not in {"SCRIPT", "QGIS", "AGENT"}
            or sample_kind not in {"REAL", "SYNTHETIC_TEST"}
        ):
            raise ValueError("trusted review actor/channel/sample required")
        self.workspace_path = Path(workspace_path).absolute()
        self.bindings = bindings
        self.actor_id, self.allowed_channel, self.sample_kind = (
            actor_id,
            allowed_channel,
            sample_kind,
        )
        self.store = ExecutionStore(
            self.workspace_path / "review" / "command_execution.sqlite"
        )
        self.scratch_root = Path(scratch_root).absolute()
        self.scratch_root.mkdir(parents=True, exist_ok=True)
        self.previews = self.scratch_root / "previews"
        self.previews.mkdir(exist_ok=True)
        if self.scratch_root.is_symlink() or self.previews.is_symlink():
            raise ValueError("review scratch is unsafe")
        self.failure_hook = failure_hook
        self.context_bindings = context_bindings

    @staticmethod
    def _engine():
        libraries = {}
        for name in ("pydantic", "shapely", "pyproj", "pyogrio"):
            try:
                libraries[name] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                libraries[name] = "NOT_INSTALLED"
        return fingerprint(
            {"engine": engine_identity(), "python": sys.version, "libraries": libraries}
        )

    def _source(self):
        return read_workspace_snapshot(
            self.workspace_path,
            self.bindings,
            sample_kind=self.sample_kind,
            crs_confirmed=False,
        )

    def _native(self, *, write=False):
        return EngineeringReviewSession.open(self.workspace_path, writable=write)

    @staticmethod
    def _audit(result, intent):
        receipt = result.receipt
        return {
            "execution_id": str(receipt.execution_id),
            "receipt_id": str(receipt.receipt_id),
            "command_id": receipt.command_id,
            "actor_id": receipt.actor_id,
            "revision_before": receipt.revision_before,
            "revision_after": receipt.revision_after,
            "status": receipt.status,
            "candidate_uuid": intent.get("request", {})
            .get("parameters", {})
            .get("candidate_uuid"),
            "decision_id": result.data.get("decision_id"),
            "draft_version_id": result.data.get("draft_version_id"),
        }

    def _view(self, source, project, audits):
        if not getattr(self, "supports_optical_working", False) and any(
            row["plan"].get("native_semantic", {}).get("working_state", {}).get("stage_reviews", {}).get("installed_optical")
            and row["result"]["status"] == "SUCCEEDED" for row in self.store.records()
        ):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_WORKING_ADAPTER_REQUIRED")
        if not getattr(self, "supports_scene_context", False) and any(
            row["plan"].get("native_semantic", {}).get("working_state", {}).get("scene_context")
            and row["result"]["status"] == "SUCCEEDED" for row in self.store.records()
        ):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="MANAGED_SCENE_ADAPTER_REQUIRED")
        if not getattr(self, 'supports_echo', False) and any(
            row['plan'].get('native_semantic', {}).get('working_state', {}).get('stage_reviews', {}).get('echo_transfers')
            and row['result']['status'] == 'SUCCEEDED' for row in self.store.records()
        ):
            raise SceneError('CAPABILITY_UNAVAILABLE', reason='ECHO_WORKING_ADAPTER_REQUIRED')
        if not getattr(self, 'supports_current_design', False) and any(
            row['plan'].get('native_semantic', {}).get('working_state', {}).get('stage_reviews', {}).get('installed_generation')
            and row['result']['status'] == 'SUCCEEDED' for row in self.store.records()
        ):
            raise SceneError('CAPABILITY_UNAVAILABLE', reason='CURRENT_DESIGN_ADAPTER_REQUIRED')
        if not getattr(self, 'supports_planning_controls', False) and any(
            row['plan'].get('native_semantic', {}).get('working_state', {}).get('stage_reviews', {}).get('control_contract') == '1.10'
            and row['result']['status'] == 'SUCCEEDED' for row in self.store.records()
        ):
            raise SceneError('CAPABILITY_UNAVAILABLE', reason='PLANNING_CONTROL_ADAPTER_REQUIRED')
        if not self.supports_stage_reviews and any(
            row["plan"].get("native_semantic", {}).get("working_state", {}).get("stage_reviews")
            and row["result"]["status"] == "SUCCEEDED"
            for row in self.store.records()
        ):
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="STAGE_REVIEW_ADAPTER_REQUIRED")
        if not self.supports_working_state and any(
            row["plan"].get("operation") == "WORKING"
            and row["result"]["status"] == "SUCCEEDED"
            for row in self.store.records()
        ):
            raise SceneError(
                "CAPABILITY_UNAVAILABLE", reason="WORKING_COPY_ADAPTER_REQUIRED"
            )
        source = source.model_copy(deep=True)
        source.package.manifest.input_role = "WORKING_DESIGN"
        source.package.revision = project["revision"] if project else 0
        source.package.receipt_uuids = [
            UUID(x["receipt_id"])
            for x in sorted(
                audits, key=lambda x: (x["revision_after"], x["execution_id"])
            )
        ]
        source.source_binding["g3_project"] = (
            project if project else {"status": "MIGRATION_REQUIRED"}
        )
        source.source_binding["command_audit"] = sorted(
            audits, key=lambda x: (x["revision_after"], x["execution_id"])
        )
        source.source_binding["review_engine"] = self._engine()
        if self.context_bindings is not None:
            source.source_binding.update(self.context_bindings())
        return ReadSnapshot.model_validate(source.to_record())

    def read_snapshot(self):
        project = self.store.project()
        if self.store.records(pending=True):
            raise SceneError("TRANSACTION_FAILED", reason="PROJECT_RECOVERY_REQUIRED")
        source = self._source()
        if project is not None:
            native = self._native()
            if (
                project["project_uuid"],
                project["scene_uuid"],
                project["sample_kind"],
            ) != (
                str(source.package.manifest.project_uuid),
                str(source.package.manifest.scene_uuid),
                self.sample_kind,
            ):
                raise SceneError("CONTEXT_MISMATCH")
            if (
                project["source_fingerprint"]
                != native.workspace.business_digest.lower()
                or project["journal_digest"]
                != native.summary()["journal_digest"].lower()
                or project["versions"] != source.package.manifest.versions.to_record()
            ):
                raise SceneError("VERSION_CONFLICT", reason="NATIVE_PROJECT_CHANGED")
        records = self.store.records()
        audits = [self._audit(stored_result(x["result"]), x["intent"]) for x in records]
        result = self._view(source, project, audits)
        if self.store.project() != project:
            raise SceneError("VERSION_CONFLICT", reason="PROJECT_CHANGED_DURING_READ")
        return result

    def _authorize(self, req):
        if req.contract_version == "1.13" and self.request_type.model_fields["contract_version"].default != "1.13":
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_PROTOCOL_HOST_REQUIRED")
        if req.context.project_uuid != self.bindings.project_uuid:
            raise SceneError("CONTEXT_MISMATCH")
        if (
            req.actor_id != self.actor_id
            or req.channel != self.allowed_channel
            or (req.channel == "AGENT" and req.command_id != "review.preview_decision")
        ):
            raise SceneError("AGENT_FORBIDDEN")
        if req.command_id not in self.review_commands:
            raise SceneError("COMMAND_NOT_FOUND")
        project = self.store.project()
        if project is not None and (
            project["identity_namespace_digest"]
            != fingerprint([str(self.bindings.project_uuid), self.bindings.dataset_id])
            or project["scene_uuid"] != str(req.context.scene_uuid)
            or project["sample_kind"] != self.sample_kind
        ):
            raise SceneError("CONTEXT_MISMATCH")

    @staticmethod
    def _guard(req, snapshot):
        live = snapshot.context()
        if (
            req.context.project_uuid,
            req.context.scene_uuid,
            req.context.project_crs,
        ) != (live.project_uuid, live.scene_uuid, live.project_crs):
            raise SceneError("CONTEXT_MISMATCH")
        if req.context.revision != live.revision:
            raise SceneError("REVISION_CONFLICT")
        if (
            req.context.versions != live.versions
            or req.context.scene_fingerprint != live.scene_fingerprint
        ):
            raise SceneError("VERSION_CONFLICT")
        refs = {x.fw_uuid: x.object_type for x in snapshot.package.objects}
        refs.update({x.fw_uuid: "TOPOLOGY_RELATION" for x in snapshot.package.topology})
        if any(refs.get(x.fw_uuid) != x.object_type for x in req.context.selection):
            raise SceneError("NOT_FOUND")

    def _params(self, req):
        model = (
            NoParameters
            if req.command_id == "project.migrate_review"
            else FreezeParameters
            if req.command_id == "draft.freeze"
            else ReviewParameters
        )
        return model.model_validate(req.parameters).model_dump(mode="json")

    def _draft_plan(self, native, params, snapshot):
        refs = [self._resolve(key, snapshot) for key in params["candidate_uuids"]]
        if len({option for option, _ in refs}) != 1:
            raise SceneError("INVALID_REQUEST", reason="DRAFT_OPTION_SCOPE_MISMATCH")
        option = refs[0][0]
        native.select_option(option)
        return prepare_engineering_draft(
            native, [key for _, key in refs], actor=self.actor_id
        )

    def _draft_diff(self, semantic):
        return [
            Change(
                operation="ADD",
                target={
                    "fw_uuid": uuid5(
                        self.bindings.project_uuid, semantic["version_id"]
                    ),
                    "object_type": "DESIGN_DRAFT",
                },
                field="$record",
                before=None,
                after={
                    "draft_version_id": semantic["version_id"],
                    "content_digest": semantic["content_digest"].lower(),
                    "scope": "LOGICAL_DRAFT",
                    "publication_status": "NOT_PUBLISHED",
                    "construction_grade": False,
                },
            )
        ]

    def _create_draft(self, native, expected, snapshot):
        native.select_option(expected["content_basis"]["option_key"])
        return create_engineering_draft(
            native, expected["content_basis"]["selected_candidate_ids"], actor=self.actor_id
        )

    def _resolve(self, candidate_uuid, snapshot):
        try:
            native = self.bindings.lookup(UUID(str(candidate_uuid)))
        except (KeyError, ValueError) as exc:
            raise SceneError("NOT_FOUND", reason="REVIEW_TARGET_MISSING") from exc
        if native.kind not in {"candidate", "candidate-relation"}:
            raise SceneError("INVALID_REQUEST", reason="REVIEW_TARGET_NOT_PROPOSAL")
        known = {x.fw_uuid for x in snapshot.package.objects} | {
            x.fw_uuid for x in snapshot.package.topology
        }
        if UUID(str(candidate_uuid)) not in known:
            raise SceneError("NOT_FOUND")
        return native.scope, native.native_id

    def _native_preview(self, native, params, snapshot):
        option, candidate = self._resolve(params["candidate_uuid"], snapshot)
        return native.preview_decision(
            option,
            candidate,
            params["action"],
            actor=self.actor_id,
            reason=params["reason"],
            proposed_changes=params["proposed_changes"],
            missing_information=params["missing_information"],
            responsible_role=params["responsible_role"],
            decision_id=params["decision_id"],
        )

    def _diff(self, transaction, option, snapshot):
        result = self._proposal_changes(transaction, option, snapshot)
        if len(result) > 100:
            raise SceneError("INVALID_REQUEST", reason="REVIEW_DIFF_LIMIT")
        return result

    def _proposal_changes(self, transaction, option, snapshot):
        first_locks = transaction["before"].get("metadata", {}).get("staged_manual_locks", {})
        last_locks = transaction["after"].get("metadata", {}).get("staged_manual_locks", {})
        if first_locks != last_locks:
            raise SceneError("CAPABILITY_UNAVAILABLE", reason="PERSISTED_LOCK_UNDO_ADAPTER_REQUIRED")
        before, after = {}, {}
        for table in ("candidate_objects", "candidate_relations"):
            for row in transaction["before"][table]:
                before[(table, row["candidate_id"])] = row
            for row in transaction["after"][table]:
                after[(table, row["candidate_id"])] = row
        result = []
        types = {x.fw_uuid: x.object_type for x in snapshot.package.objects}
        for table, candidate in sorted(before.keys() | after.keys()):
            first, last = before.get((table, candidate)), after.get((table, candidate))
            if first == last:
                continue
            kind = "candidate" if table == "candidate_objects" else "candidate-relation"
            key = self.bindings.resolve(kind, candidate, scope=option)
            result.append(
                Change(
                    operation="UPDATE",
                    target={
                        "fw_uuid": key,
                        "object_type": types.get(key, "TOPOLOGY_RELATION"),
                    },
                    field="$proposal",
                    before=first,
                    after=last,
                )
            )
        return result

    def _path(self, key):
        path = self.previews / str(UUID(str(key)))
        if path.is_symlink() or not path.resolve().is_relative_to(
            self.previews.resolve()
        ):
            raise SceneError("INVALID_REQUEST")
        return path

    def _open_job(self, key):
        root = self._path(key)
        pins = verify_artifacts(root)
        meta = pins["metadata"]
        job = _read_json(relative_file(root, "job.json"))
        if (
            meta.get("artifact_kind") != "REVIEW_PREVIEW"
            or meta.get("preview_id") != str(key)
            or meta.get("job_digest") != fingerprint(job)
        ):
            raise SceneError("PREVIEW_MISMATCH")
        if (
            job["actor_id"] != self.actor_id
            or job["channel"] != self.allowed_channel
            or job["project_uuid"] != str(self.bindings.project_uuid)
        ):
            raise SceneError("CONTEXT_MISMATCH")
        expires = datetime.fromisoformat(job["expires_at"])
        if expires.tzinfo is None or expires <= datetime.now(timezone.utc):
            raise SceneError("PREVIEW_EXPIRED")
        if job["engine_digest"] != self._engine():
            raise SceneError("VERSION_CONFLICT", reason="REVIEW_ENGINE_CHANGED")
        if fingerprint(job["diff"]) != job["diff_digest"]:
            raise SceneError("PREVIEW_MISMATCH")
        return job, _sha(root / "conversion_bundle.json")

    def _fail(self, req, exc, *, pending=False):
        if isinstance(exc, SnapshotError):
            error = exc.error
        else:
            code = exc.code if isinstance(exc, SceneError) else "INVALID_REQUEST"
            detail = (
                exc.details
                if isinstance(exc, SceneError)
                else {"reason": getattr(exc, "code", "REVIEW_OPERATION_INVALID")}
            )
            error = CommandError(
                code=code, message_key="error." + code.lower(), details=detail
            )
        return self.result_type(
            request_id=req.request_id if req else UUID(int=0),
            command_id=req.command_id if req else "invalid.request",
            status="CANCELLED" if error.code == "CANCELLED" else "FAILED",
            error=error,
            data={"execution_state": "PENDING_RECOVERY"} if pending else {},
            provenance="REAL",
        )

    def preview(self, request, *, cancelled=None, ttl_seconds=900):
        req = None
        try:
            req = self.request_type.model_validate(
                request.to_record()
                if isinstance(request, self.request_type)
                else request
            )
            self._authorize(req)
            check_cancelled(cancelled)
            if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
                raise SceneError("INVALID_REQUEST")
            snapshot = self.read_snapshot()
            self._guard(req, snapshot)
            params = self._params(req)
            native = self._native()
            project = self.store.project()
            if req.command_id == "project.migrate_review":
                if project is not None:
                    raise SceneError(
                        "INVALID_REQUEST", reason="PROJECT_ALREADY_MIGRATED"
                    )
                semantic = None
                diff = [
                    Change(
                        operation="UPDATE",
                        target={
                            "fw_uuid": self.bindings.project_uuid,
                            "object_type": "PROJECT",
                        },
                        field="project_revision",
                        before={
                            "migration": "REQUIRED",
                            "native_event_count": native.summary()[
                                "journal_event_count"
                            ],
                        },
                        after={"revision": 1, "scope": "LOGICAL_DRAFT"},
                    )
                ]
                actual = "project.migrate_review"
            elif self._is_extension(req.command_id):
                if project is None:
                    raise SceneError(
                        "CAPABILITY_UNAVAILABLE", reason="PROJECT_MIGRATION_REQUIRED"
                    )
                semantic, diff = self._extension_plan(req, snapshot, params)
                actual = req.command_id
            elif req.command_id == "draft.freeze":
                if project is None:
                    raise SceneError(
                        "CAPABILITY_UNAVAILABLE", reason="PROJECT_MIGRATION_REQUIRED"
                    )
                semantic = self._draft_plan(native, params, snapshot)
                diff = self._draft_diff(semantic)
                actual = "draft.freeze"
            else:
                if project is None:
                    raise SceneError(
                        "CAPABILITY_UNAVAILABLE", reason="PROJECT_MIGRATION_REQUIRED"
                    )
                proposed = self._native_preview(native, params, snapshot)
                semantic = proposed.transaction
                diff = self._diff(semantic, proposed.option_key, snapshot)
                actual = "review.apply_decision"
            key = uuid5(
                self.bindings.project_uuid,
                ":".join(
                    (
                        str(snapshot.package.manifest.scene_uuid),
                        self.actor_id,
                        str(req.request_id),
                    )
                ),
            )
            path = self._path(key)
            if path.exists():
                job, manifest_hash = self._open_job(key)
                if job["request_digest"] != fingerprint(req):
                    raise SceneError("IDEMPOTENCY_CONFLICT")
                if job["native_semantic"] != semantic or job["diff"] != [
                    x.to_record() for x in diff
                ]:
                    raise SceneError("PREVIEW_MISMATCH")
            else:
                job = {
                    "project_uuid": str(self.bindings.project_uuid),
                    "actor_id": self.actor_id,
                    "channel": self.allowed_channel,
                    "request": req.to_record(),
                    "request_digest": fingerprint(req),
                    "actual_command": actual,
                    "params": params,
                    "context": req.context.to_record(),
                    "native_semantic": semantic,
                    "diff": [x.to_record() for x in diff],
                    "diff_digest": fingerprint([x.to_record() for x in diff]),
                    "engine_digest": self._engine(),
                    "expires_at": (
                        datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
                    ).isoformat(),
                }
                if (
                    len(json.dumps(job, allow_nan=False).encode("utf-8"))
                    > 64 * 1024 * 1024
                ):
                    raise SceneError(
                        "INVALID_REQUEST", reason="REVIEW_PREVIEW_SIZE_LIMIT"
                    )
                path.mkdir()
                try:
                    (path / "job.json").write_text(
                        json.dumps(job, ensure_ascii=False), encoding="utf-8"
                    )
                    freeze_artifacts(
                        path,
                        {
                            "artifact_kind": "REVIEW_PREVIEW",
                            "preview_id": str(key),
                            "job_digest": fingerprint(job),
                        },
                    )
                    job, manifest_hash = self._open_job(key)
                except Exception:
                    import shutil

                    shutil.rmtree(path)
                    raise
            check_cancelled(cancelled)
            self._guard(req, self.read_snapshot())
            validation = ValidationSummary(status="UNVERIFIABLE")
            preview = self.preview_type(
                preview_id=key,
                request_id=req.request_id,
                command_id=req.command_id,
                context=req.context,
                intent_sha256=fingerprint(req),
                diff_sha256=job["diff_digest"],
                diff=[Change.model_validate(x) for x in job["diff"]],
                artifact_binding_sha256=manifest_hash,
                expires_at=job["expires_at"],
                requires_approval=True,
                validation=validation,
                provenance="REAL",
            )
            data = {
                "artifact_ref": str(key),
                "artifact_manifest_sha256": manifest_hash,
                "actual_command_id": actual,
                "project_revision": snapshot.package.revision,
                "diff_count": len(diff),
                "requires_revalidation": bool(
                    semantic and semantic.get("requires_revalidation")
                ),
                "scope": "LOGICAL_DRAFT",
                "missing_items": ["ENGINEERING_GRADE_NOT_CERTIFIED"],
                "publication_status": "NOT_PUBLISHED",
                "construction_grade": False,
            }
            return self.result_type(
                request_id=req.request_id,
                command_id=req.command_id,
                status="PREVIEW",
                preview=preview,
                data=data,
                provenance="REAL",
                sample_kind=self.sample_kind,
                input_role="WORKING_DESIGN",
            )
        except (
            SceneError,
            SnapshotError,
            ReviewError,
            ValidationError,
            OSError,
            ValueError,
            TypeError,
            KeyError,
        ) as exc:
            return self._fail(req, exc)

    def _result(self, record, project, journal, data, *, error=None, source=None):
        intent = record["intent"]
        execution = stored_execution(intent)
        req = execution.request
        from ..v1_7 import CommandReceiptV1_7, CommandResultV1_7
        from ..v1_8 import CommandReceiptV1_8, CommandResultV1_8
        from ..v1_9 import CommandReceiptV1_9, CommandResultV1_9
        from ..v1_10 import CommandReceiptV1_10, CommandResultV1_10
        from ..v1_11 import CommandReceiptV1_11, CommandResultV1_11
        from ..v1_12 import CommandReceiptV1_12, CommandResultV1_12

        receipt_type = {
            "1.5": CommandReceiptV1_5,
            "1.6": CommandReceiptV1_6,
            "1.7": CommandReceiptV1_7,
            "1.8": CommandReceiptV1_8,
            "1.9": CommandReceiptV1_9,
            "1.10": CommandReceiptV1_10,
            "1.11": CommandReceiptV1_11,
            "1.12": CommandReceiptV1_12,
        }.get(req.contract_version, self.receipt_type)
        result_type = {
            "1.5": CommandResultV1_5,
            "1.6": CommandResultV1_6,
            "1.7": CommandResultV1_7,
            "1.8": CommandResultV1_8,
            "1.9": CommandResultV1_9,
            "1.10": CommandResultV1_10,
            "1.11": CommandResultV1_11,
            "1.12": CommandResultV1_12,
        }.get(req.contract_version, self.result_type)
        status = "CANCELLED" if error and error.code == "CANCELLED" else "FAILED" if error else "SUCCEEDED"
        receipt = receipt_type(
            receipt_id=record["plan"]["receipt_id"],
            execution_id=execution.execution_id,
            request_id=req.request_id,
            command_id=req.command_id,
            preview_id=execution.preview_id,
            diff_sha256=execution.diff_sha256,
            versions=req.context.versions,
            scene_fingerprint="0" * 64,
            actor_id=self.actor_id,
            completed_at=datetime.now(timezone.utc),
            project_uuid=req.context.project_uuid,
            scene_uuid=req.context.scene_uuid,
            revision_before=project["revision"],
            revision_after=project["revision"] + (not bool(error)),
            status=status,
            validation=ValidationSummary(status="UNVERIFIABLE"),
            error=error,
            provenance="REAL",
        )
        result = result_type(
            request_id=req.request_id,
            command_id=req.command_id,
            status=status,
            receipt=receipt,
            error=error,
            data={
                **data,
                "scope": "LOGICAL_DRAFT",
                "publication_status": "NOT_PUBLISHED",
                "construction_grade": False,
            },
            provenance="REAL",
            sample_kind=self.sample_kind,
            input_role="WORKING_DESIGN",
        )
        future = dict(project, revision=receipt.revision_after, journal_digest=journal)
        audits = [
            self._audit(stored_result(x["result"]), x["intent"])
            for x in self.store.records()
        ]
        audits.append(self._audit(result, intent))
        view = self._view(source or self._source(), future, audits)
        result.receipt.scene_fingerprint = view.context().scene_fingerprint
        return result

    def _migrate(self, execution, job, snapshot):
        # Lock order is project execution store, then the native journal.
        with interprocess_lock(self._native()._journal_path):
            current = self.read_snapshot()
            self._guard(execution.request, current)
            return self._migrate_locked(execution, job, current)

    def _migrate_locked(self, execution, job, snapshot):
        native = self._native()
        summary = native.summary()
        receipt_id = uuid4()
        project = ProjectState(
            project_uuid=snapshot.package.manifest.project_uuid,
            identity_namespace_digest=fingerprint(
                [str(self.bindings.project_uuid), self.bindings.dataset_id]
            ),
            scene_uuid=snapshot.package.manifest.scene_uuid,
            revision=1,
            source_fingerprint=native.workspace.business_digest.lower(),
            journal_digest=summary["journal_digest"].lower(),
            legacy_base_event_count=summary["journal_event_count"],
            legacy_option_revisions=summary["revisions"],
            migration_execution_id=execution.execution_id,
            migration_receipt_id=receipt_id,
            sample_kind=self.sample_kind,
            versions=snapshot.package.manifest.versions,
        ).to_record()
        record = {
            "intent": execution.to_record(),
            "plan": {"receipt_id": str(receipt_id)},
        }
        result = self._result(
            record,
            dict(project, revision=0),
            summary["journal_digest"].lower(),
            {
                "legacy_base_event_count": summary["journal_event_count"],
                "legacy_option_revisions": summary["revisions"],
            },
            source=snapshot,
        )
        self.store.initialize(project, execution.to_record(), result)
        return result

    def _finish(self, record):
        plan = record["plan"]
        if plan.get("operation") == "WORKING":
            return self._finish_extension(record)
        if plan.get("operation") == "DRAFT":
            return self._finish_draft(record)
        project = self.store.project()
        if project is None:
            raise SceneError("TRANSACTION_FAILED", reason="PROJECT_MIGRATION_REQUIRED")
        native = self._native()
        if native.workspace.business_digest.lower() != project["source_fingerprint"]:
            raise SceneError("VERSION_CONFLICT", reason="NATIVE_SOURCE_CHANGED")
        transaction = plan["prepared_transaction"]
        events = native._events
        matches = [
            x
            for x in events
            if x["transaction"]["decision_id"] == transaction["decision_id"]
        ]
        if matches:
            if (
                len(matches) != 1
                or matches[0]["transaction"] != transaction
                or len(events) != plan["native_event_count"] + 1
                or events[-1] != matches[0]
            ):
                raise SceneError(
                    "TRANSACTION_FAILED", reason="NATIVE_RECOVERY_CONFLICT"
                )
            # Cache repair is authorized here, never by read_snapshot/preview.
            native = self._native(write=True)
        else:
            if (
                native.summary()["journal_digest"].lower() != plan["journal_before"]
                or len(events) != plan["native_event_count"]
            ):
                raise SceneError("TRANSACTION_FAILED", reason="NATIVE_JOURNAL_DRIFT")
            expired = datetime.fromisoformat(plan["expires_at"]) <= datetime.now(
                timezone.utc
            )
            if expired or plan["engine_digest"] != self._engine():
                code = "PREVIEW_EXPIRED" if expired else "VERSION_CONFLICT"
                error = CommandError(code=code, message_key="error." + code.lower())
                result = self._result(
                    record,
                    project,
                    project["journal_digest"],
                    {"requires_revalidation": False},
                    error=error,
                )
                self.store.complete(
                    record["execution_id"], result, project["journal_digest"]
                )
                return result
            try:
                source = self._unapplied_context(record, project)
            except SceneError as exc:
                return self._context_failure(record, project, exc)
            native = self._native(write=True)
            proposed = self._native_preview(native, plan["params"], source)
            if proposed.transaction != plan["native_semantic"]:
                raise SceneError("PREVIEW_MISMATCH")
            native.apply_decision(proposed, prepared_transaction=transaction)
            if self.failure_hook:
                self.failure_hook("after_native_write")
        with interprocess_lock(native._journal_path):
            return self._complete_review(record, project, transaction)

    def _unapplied_context(self, record, project):
        # Ordinary READ intentionally blocks while pending. Here the reservation
        # is excluded: its original approved context describes the prior state.
        source = self._source()
        audits = [
            self._audit(stored_result(row["result"]), row["intent"])
            for row in self.store.records()
        ]
        current = self._view(source, project, audits)
        request = stored_request(record["intent"]["request"])
        self._guard(request, current)
        return source

    def _context_failure(self, record, project, exc):
        result = self._result(
            record,
            project,
            project["journal_digest"],
            {},
            error=CommandError(
                code=exc.code,
                message_key="error." + exc.code.lower(),
                details=exc.details,
            ),
        )
        self.store.complete(record["execution_id"], result, project["journal_digest"])
        return result

    def _complete_review(self, record, project, transaction):
        plan = record["plan"]
        current = self._native()
        if (
            len(current._events) != plan["native_event_count"] + 1
            or current._events[-1]["transaction"] != transaction
        ):
            raise SceneError("TRANSACTION_FAILED", reason="NATIVE_RECOVERY_CONFLICT")
        data = {
            "decision_id": transaction["decision_id"],
            "native_revision_before": transaction["revision_before"],
            "native_revision_after": transaction["revision_after"],
            "native_option_key": plan["option_key"],
            "requires_revalidation": transaction["requires_revalidation"],
        }
        result = self._result(
            record, project, current.summary()["journal_digest"].lower(), data
        )
        if self.failure_hook:
            self.failure_hook("before_receipt")
        self.store.complete(
            record["execution_id"], result, current.summary()["journal_digest"].lower()
        )
        return result

    def _finish_draft(self, record):
        plan = record["plan"]
        project = self.store.project()
        with interprocess_lock(self._native()._journal_path):
            native = self._native()
            if (
                project is None
                or native.workspace.business_digest.lower()
                != project["source_fingerprint"]
                or native.summary()["journal_digest"].lower() != plan["journal_before"]
            ):
                raise SceneError("TRANSACTION_FAILED", reason="DRAFT_SOURCE_CHANGED")
            expected = plan["native_semantic"]
            destination = self.workspace_path / "versions" / expected["version_id"]
            if destination.exists() or destination.is_symlink():
                draft = load_engineering_draft(destination)
                if draft.manifest["content_digest"] != expected["content_digest"]:
                    raise SceneError(
                        "TRANSACTION_FAILED", reason="DRAFT_RECOVERY_CONFLICT"
                    )
            else:
                expired = datetime.fromisoformat(plan["expires_at"]) <= datetime.now(
                    timezone.utc
                )
                if expired or plan["engine_digest"] != self._engine():
                    code = "PREVIEW_EXPIRED" if expired else "VERSION_CONFLICT"
                    result = self._result(
                        record,
                        project,
                        project["journal_digest"],
                        {},
                        error=CommandError(
                            code=code, message_key="error." + code.lower()
                        ),
                    )
                    self.store.complete(
                        record["execution_id"], result, project["journal_digest"]
                    )
                    return result
                try:
                    source = self._unapplied_context(record, project)
                except SceneError as exc:
                    return self._context_failure(record, project, exc)
                audits = [self._audit(stored_result(row["result"]), row["intent"])
                          for row in self.store.records()]
                snapshot = self._view(source, project, audits)
                if self._draft_plan(native, plan["params"], snapshot) != expected:
                    raise SceneError("PREVIEW_MISMATCH")
                native = self._native(write=True)
                draft = self._create_draft(native, expected, snapshot)
                if self.failure_hook:
                    self.failure_hook("after_native_write")
            data = {
                "draft_version_id": draft.version_id,
                "content_digest": expected["content_digest"].lower(),
                "requires_revalidation": False,
            }
            result = self._result(record, project, project["journal_digest"], data)
            if self.failure_hook:
                self.failure_hook("before_receipt")
            verified = load_engineering_draft(destination)
            if verified.manifest["content_digest"] != expected["content_digest"]:
                raise SceneError("TRANSACTION_FAILED", reason="DRAFT_RECOVERY_CONFLICT")
            self.store.complete(
                record["execution_id"], result, project["journal_digest"]
            )
            return result

    def execute(self, execution, *, cancelled=None):
        req = None
        reserved = False
        try:
            execution = self.execution_type.model_validate(
                execution.to_record()
                if isinstance(execution, self.execution_type)
                else execution
            )
            req = execution.request
            self._authorize(req)
            if req.command_id not in self.write_commands:
                raise SceneError("CAPABILITY_UNAVAILABLE")
            if (
                execution.approved_by != self.actor_id
                or not execution.approval_reason
                or not execution.approval_reason.strip()
            ):
                raise SceneError("APPROVAL_REQUIRED")
            with interprocess_lock(self.store.path):
                previous = self.store.get(execution.execution_id)
                if previous is not None:
                    if previous["intent_digest"] != fingerprint(execution):
                        raise SceneError("IDEMPOTENCY_CONFLICT")
                    if previous["state"] == "COMPLETED":
                        return stored_result(previous["result"])
                    reserved = True
                    return self._finish(previous)
                check_cancelled(cancelled)
                snapshot = self.read_snapshot()
                self._guard(req, snapshot)
                params = self._params(req)
                job, artifact_hash = self._open_job(execution.preview_id)
                if (
                    artifact_hash != execution.artifact_binding_sha256
                    or job["actual_command"] != req.command_id
                    or job["params"] != params
                    or job["context"] != req.context.to_record()
                    or execution.diff_sha256 != job["diff_digest"]
                ):
                    raise SceneError("PREVIEW_MISMATCH")
                if req.command_id == "project.migrate_review":
                    if self.store.project() is not None:
                        raise SceneError(
                            "INVALID_REQUEST", reason="PROJECT_ALREADY_MIGRATED"
                        )
                    check_cancelled(cancelled)
                    return self._migrate(execution, job, snapshot)
                native = self._native()
                if self._is_extension(req.command_id):
                    semantic, diff = self._extension_plan(req, snapshot, params)
                    if (
                        semantic != job["native_semantic"]
                        or [x.to_record() for x in diff] != job["diff"]
                    ):
                        raise SceneError("PREVIEW_MISMATCH")
                    check_cancelled(cancelled)
                    plan = {
                        "operation": "WORKING",
                        "revision_before": snapshot.package.revision,
                        "journal_before": native.summary()["journal_digest"].lower(),
                        "receipt_id": str(uuid4()),
                        "native_semantic": semantic,
                        "params": params,
                        "expires_at": job["expires_at"],
                        "engine_digest": job["engine_digest"],
                    }
                    prepared = self._prepare_extension_transaction(req, snapshot, params, semantic)
                    if prepared is not None:
                        plan["prepared_extension_transaction"] = prepared
                    record = self.store.reserve(
                        execution.execution_id, execution.to_record(), plan
                    )
                    reserved = True
                    if self.failure_hook:
                        self.failure_hook("after_reserve")
                    return self._finish(record)
                if req.command_id == "draft.freeze":
                    semantic = self._draft_plan(native, params, snapshot)
                    if (
                        semantic != job["native_semantic"]
                        or [x.to_record() for x in self._draft_diff(semantic)]
                        != job["diff"]
                    ):
                        raise SceneError("PREVIEW_MISMATCH")
                    check_cancelled(cancelled)
                    plan = {
                        "operation": "DRAFT",
                        "revision_before": snapshot.package.revision,
                        "journal_before": native.summary()["journal_digest"].lower(),
                        "receipt_id": str(uuid4()),
                        "native_semantic": semantic,
                        "params": params,
                        "expires_at": job["expires_at"],
                        "engine_digest": job["engine_digest"],
                    }
                    record = self.store.reserve(
                        execution.execution_id, execution.to_record(), plan
                    )
                    reserved = True
                    if self.failure_hook:
                        self.failure_hook("after_reserve")
                    return self._finish(record)
                proposed = self._native_preview(native, params, snapshot)
                if (
                    proposed.transaction != job["native_semantic"]
                    or [
                        x.to_record()
                        for x in self._diff(
                            proposed.transaction, proposed.option_key, snapshot
                        )
                    ]
                    != job["diff"]
                ):
                    raise SceneError("PREVIEW_MISMATCH")
                transaction = native.prepare_transaction(proposed)
                check_cancelled(cancelled)
                plan = {
                    "revision_before": snapshot.package.revision,
                    "journal_before": native.summary()["journal_digest"].lower(),
                    "receipt_id": str(uuid4()),
                    "prepared_transaction": transaction,
                    "native_event_count": native.summary()["journal_event_count"],
                    "native_semantic": proposed.transaction,
                    "option_key": proposed.option_key,
                    "params": params,
                    "expires_at": job["expires_at"],
                    "engine_digest": job["engine_digest"],
                }
                record = self.store.reserve(
                    execution.execution_id, execution.to_record(), plan
                )
                reserved = True
                if self.failure_hook:
                    self.failure_hook("after_reserve")
                return self._finish(record)
        except (
            SceneError,
            SnapshotError,
            ReviewError,
            ValidationError,
            OSError,
            ValueError,
            TypeError,
            KeyError,
            RuntimeError,
        ) as caught:
            failure = (
                SceneError("TRANSACTION_FAILED", reason="EXECUTION_RECOVERY_REQUIRED")
                if reserved
                else caught
            )
            return self._fail(req, failure, pending=reserved)

    def result(self, execution_id):
        record = self.store.get(execution_id)
        if record is None:
            return None
        request = record["intent"]["request"]
        self._authorize(stored_request(request))
        if record["state"] == "PENDING":
            return self._fail(
                stored_request(request),
                SceneError("TRANSACTION_FAILED", reason="EXECUTION_RECOVERY_REQUIRED"),
                pending=True,
            )
        return stored_result(record["result"])

    def recover(self, execution_id):
        with interprocess_lock(self.store.path):
            record = self.store.get(execution_id)
            if record is None:
                raise SceneError("NOT_FOUND")
            request = stored_request(record["intent"]["request"])
            self._authorize(request)
            if record["state"] == "COMPLETED":
                return stored_result(record["result"])
            return self._finish(record)
