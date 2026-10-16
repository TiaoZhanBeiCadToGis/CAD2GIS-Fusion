"""Negotiated G3 coordinator for generated copies and atomic review batches."""

import json
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from cad2gis.commands.execution_store import stored_request, stored_result
from cad2gis.commands.models import Change
from cad2gis.commands.v1_8 import (
    STAGED_PARAMETERS,
    CommandExecutionV1_8,
    CommandPreviewV1_8,
    CommandReceiptV1_8,
    CommandRequestV1_8,
    CommandResultV1_8,
)
from cad2gis.design.engineering_batch_review import (
    BatchReviewPreview,
    _apply_batch,
    _preview_batch,
    _replay_current,
)
from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.locking import interprocess_lock
from cad2gis.design.native_regeneration import (
    _persist_regeneration,
    _root,
    _target,
    load_regeneration,
)
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError

from .archive import ArchiveProjectService
from .staged_artifacts import open_job, prepare_job, reconstruct, registration
from .survey import _sha
from .working_state import WorkingState, overlay, state_of


class StagedProjectService(ArchiveProjectService):
    request_type = CommandRequestV1_8
    execution_type = CommandExecutionV1_8
    preview_type = CommandPreviewV1_8
    receipt_type = CommandReceiptV1_8
    result_type = CommandResultV1_8
    review_commands = ArchiveProjectService.review_commands | set(STAGED_PARAMETERS)
    write_commands = ArchiveProjectService.write_commands | set(STAGED_PARAMETERS)

    def __init__(self, *args, generation_template, generation_root, **kwargs):
        super().__init__(*args, **kwargs)
        self.generation_template = generation_template
        self.generation_root = _root(generation_root)
        for path in (self.workspace_path, self.scratch_root, self.export_root):
            resolved = Path(path).resolve()
            if self.generation_root.is_relative_to(resolved) or resolved.is_relative_to(
                self.generation_root
            ):
                raise ValueError("generation root overlaps registered project storage")
        self._generation_cache = {}
        _ = self.scoring_policy  # validate trusted registration now
        previous = self.context_bindings
        self.context_bindings = lambda: {
            **(previous() if previous else {}),
            "staged_generation": {
                "registration": registration(self.generation_template),
                "output_registry": fingerprint(self.generation_root.as_posix()),
            },
        }

    @property
    def scoring_policy(self):
        return load_candidate_scoring_policy(
            self.generation_template.config_root
            / "design/eja02_candidate_scoring_v1.yaml"
        )

    def _generation_workspace(self):
        native = self._native()
        return replace(native.workspace, options=tuple(
            replace(option, scenario=native.scenario(option.option_key))
            for option in native.workspace.options
        ))

    def _managed_parent(self, path):
        if (
            Path(path).resolve() != self.workspace_path.resolve()
            or self.store.project() is None
        ):
            raise SceneError(
                "CONTEXT_MISMATCH", reason="REGISTERED_GENERATION_PARENT_REQUIRED"
            )

    def _pending_parent(self, record, path):
        self._managed_parent(path)
        current = self.store.get(UUID(record["execution_id"]))
        if (
            current is None
            or current["state"] != "PENDING"
            or current["intent_digest"] != record["intent_digest"]
            or current["plan"] != record["plan"]
        ):
            raise SceneError(
                "TRANSACTION_FAILED", reason="COORDINATED_EXECUTION_REQUIRED"
            )

    def _publishing_parent(self, record, project, path):
        self._pending_parent(record, path)
        if datetime.fromisoformat(record["plan"]["expires_at"]) <= datetime.now(
            timezone.utc
        ):
            raise SceneError("PREVIEW_EXPIRED")
        if record["plan"]["engine_digest"] != self._engine():
            raise SceneError("VERSION_CONFLICT", reason="REVIEW_ENGINE_CHANGED")
        self._unapplied_context(record, project)

    def _is_extension(self, command):
        return command in STAGED_PARAMETERS or super()._is_extension(command)

    def _params(self, req):
        if req.command_id in STAGED_PARAMETERS:
            return (
                STAGED_PARAMETERS[req.command_id]
                .model_validate(req.parameters)
                .to_record()
            )
        return super()._params(req)

    def _batch_items(self, params, snapshot):
        refs = [self._resolve(x["candidate_uuid"], snapshot) for x in params["intents"]]
        if len({option for option, _ in refs}) != 1:
            raise SceneError("INVALID_REQUEST", reason="BATCH_OPTION_SCOPE_MISMATCH")
        intents = [
            {
                "candidate_id": candidate,
                **{k: v for k, v in intent.items() if k != "candidate_uuid"},
            }
            for (_, candidate), intent in zip(refs, params["intents"])
        ]
        return refs[0][0], intents

    def _check_batch(self, preview, params, snapshot):
        option, intents = self._batch_items(params, snapshot)
        native = self._native()
        _, _, digest, service = _replay_current(native)
        if (
            preview.option_key != option
            or preview.journal_digest != digest
            or len(intents) != len(preview.transactions)
        ):
            raise SceneError("PREVIEW_MISMATCH", reason="BATCH_CONTEXT_CHANGED")
        locks = state_of(snapshot).locks
        known = {
            str(x.fw_uuid): x
            for x in [*snapshot.package.objects, *snapshot.package.topology]
        }
        for key, lock in locks.items():
            if (
                key not in known
                or not isinstance(lock, dict)
                or lock.get("value_digest") != fingerprint(known[key])
            ):
                raise SceneError("VERSION_CONFLICT", reason="MANUAL_LOCK_VALUE_CHANGED")
        effects = []
        for intent, transaction in zip(intents, preview.transactions):
            request = transaction["request"]
            expected = {**intent, "actor": self.actor_id, "reason": params["reason"]}
            if any(request.get(k) != v for k, v in expected.items()):
                raise SceneError("PREVIEW_MISMATCH", reason="BATCH_INTENT_CHANGED")
            service.restore(transaction)
            changes = self._proposal_changes(transaction, option, snapshot)
            if locks.keys() & {str(x.target.fw_uuid) for x in changes}:
                raise SceneError("INVALID_REQUEST", reason="MANUAL_LOCK_CONFLICT")
            effects.extend(x.to_record() for x in changes)
        return effects

    def _batch_plan(self, req, snapshot, params):
        parent = self.scratch_root / "batch_jobs"
        parent.mkdir(exist_ok=True)
        root = parent / str(req.request_id)
        if parent.is_symlink() or root.is_symlink():
            raise SceneError("INVALID_REQUEST", reason="BATCH_JOB_PATH_UNSAFE")
        with interprocess_lock(root):
            if root.exists():
                pins = verify_artifacts(root)
                job = _read_json(relative_file(root, "batch.json"))
                if pins["metadata"].get("job_digest") != fingerprint(job) or job[
                    "request_digest"
                ] != fingerprint(req):
                    raise SceneError("IDEMPOTENCY_CONFLICT")
                preview = BatchReviewPreview.from_record(job["batch"])
            else:
                option, intents = self._batch_items(params, snapshot)
                preview = _preview_batch(
                    self._native(),
                    option,
                    intents,
                    batch_id=req.request_id,
                    actor=self.actor_id,
                    reason=params["reason"],
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                    current=_replay_current,
                )
                job = {"request_digest": fingerprint(req), "batch": preview.to_record()}
                self._check_batch(preview, params, snapshot)
                with TemporaryDirectory(prefix=".fw-batch-", dir=parent) as temporary:
                    staging = Path(temporary) / "job"
                    staging.mkdir()
                    (staging / "batch.json").write_text(
                        json.dumps(job, ensure_ascii=False, allow_nan=False),
                        encoding="utf-8",
                    )
                    freeze_artifacts(
                        staging,
                        {
                            "artifact_kind": "COORDINATED_NATIVE_BATCH",
                            "job_digest": fingerprint(job),
                        },
                    )
                    staging.rename(root)
            effects = self._check_batch(preview, params, snapshot)
            preview_record = preview.to_record()
        native = self._native()
        semantic = {
            "working_state": state_of(snapshot).to_record(),
            "batch": preview_record,
            "batch_manifest_sha256": _sha(root / "conversion_bundle.json"),
            "native_event_count": len(native._events),
            "native_files": dict(native.workspace.manifest["files"]),
            "requires_revalidation": self._recompute_status(
                state_of(snapshot), snapshot.package, self._engine()
            )
            == "REQUIRED"
            or any(x["requires_revalidation"] for x in preview.transactions),
        }
        diff = [
            Change(
                operation="UPDATE",
                target={"fw_uuid": req.request_id, "object_type": "REVIEW_BATCH"},
                field="$batch",
                before={
                    "journal_digest": preview.journal_digest,
                    "item_count": len(preview.transactions),
                },
                after={"batch": preview_record, "changes": effects},
            )
        ]
        return semantic, diff

    def _extension_plan(self, req, snapshot, params):
        if req.command_id == "review.apply_batch":
            return self._batch_plan(req, snapshot, params)
        if req.command_id != "design.regenerate_working_copy":
            return super()._extension_plan(req, snapshot, params)
        state = state_of(snapshot)
        entry = prepare_job(self, req, snapshot, params)
        state.imports["generation:" + str(req.request_id)] = {
            **entry,
            "kind": "STAGED_GENERATION",
            "actor_id": self.actor_id,
            "reason": params["reason"],
            "missing_items": ["GENERATED_DESIGN_REVIEW_REQUIRED"],
        }
        semantic = {
            "working_state": state.to_record(),
            "regeneration": entry,
            "requires_revalidation": True,
        }
        diff = [
            Change(
                operation="ADD",
                target={
                    "fw_uuid": req.request_id,
                    "object_type": "GENERATED_DESIGN_WORKSPACE",
                },
                field="$record",
                before=None,
                after={
                    **entry,
                    "publication_status": "NOT_PUBLISHED",
                    "construction_grade": False,
                },
            )
        ]
        return semantic, diff

    def _generation_target(self, expected):
        root = _root(self.generation_root)
        if fingerprint(root.as_posix()) != expected["registry_digest"]:
            raise SceneError("TRANSACTION_FAILED", reason="GENERATION_REGISTRY_CHANGED")
        return _target(root, expected["output_name"])

    def generated_workspace(self, execution_id):
        record = self.store.get(UUID(str(execution_id)))
        if (
            record is None
            or record["state"] != "COMPLETED"
            or stored_result(record["result"]).status != "SUCCEEDED"
            or record["intent"]["request"]["command_id"]
            != "design.regenerate_working_copy"
        ):
            raise SceneError("NOT_FOUND", reason="COMPLETED_GENERATION_REQUIRED")
        self._authorize(stored_request(record["intent"]["request"]))
        expected = record["plan"]["native_semantic"]["regeneration"]
        open_job(
            self, expected["generation_ref"], expected["generation_manifest_sha256"]
        )
        return load_regeneration(
            self._generation_target(expected),
            expected_digest=expected["generation_digest"],
        )[0]

    def _finish_generation(self, record):
        plan = record["plan"]
        project = self.store.project()
        expected = plan["native_semantic"]["regeneration"]
        root, job, _ = open_job(
            self, expected["generation_ref"], expected["generation_manifest_sha256"]
        )
        target = self._generation_target(expected)
        with interprocess_lock(self._native()._journal_path):
            self._pending_parent(record, self.workspace_path)
            if target.exists() or target.is_symlink():
                _, lineage = load_regeneration(
                    target, expected_digest=expected["generation_digest"]
                )
                native = self._native()
                if (
                    native.summary()["journal_digest"].lower() != plan["journal_before"]
                    or dict(native.workspace.manifest["files"])
                    != lineage["parent"]["immutable_files"]
                ):
                    raise SceneError(
                        "TRANSACTION_FAILED", reason="GENERATION_PARENT_DRIFT"
                    )
            else:
                try:
                    if datetime.fromisoformat(plan["expires_at"]) <= datetime.now(
                        timezone.utc
                    ):
                        raise SceneError("PREVIEW_EXPIRED")
                    if plan["engine_digest"] != self._engine():
                        raise SceneError(
                            "VERSION_CONFLICT", reason="STAGED_GENERATOR_CHANGED"
                        )
                    self._unapplied_context(record, project)
                    preview = self._generation_cache.get(expected["generation_ref"])
                    if preview is None:
                        preview = reconstruct(self, root, job)
                    if preview.content_digest != expected["generation_digest"]:
                        raise SceneError("PREVIEW_MISMATCH")
                except SceneError as exc:
                    return self._context_failure(record, project, exc)
                _persist_regeneration(
                    preview,
                    approved_digest=preview.content_digest,
                    approved_by=self.actor_id,
                    guard_parent=lambda path: self._publishing_parent(
                        record, project, path
                    ),
                    parent_lock=lambda path: nullcontext(),
                    failure_hook=self.failure_hook,
                )
            if self.failure_hook:
                self.failure_hook("after_native_write")
            if self.failure_hook:
                self.failure_hook("before_receipt")
            _, lineage = load_regeneration(
                target, expected_digest=expected["generation_digest"]
            )
            native = self._native()
            if (
                native.summary()["journal_digest"].lower() != plan["journal_before"]
                or dict(native.workspace.manifest["files"])
                != lineage["parent"]["immutable_files"]
            ):
                raise SceneError("TRANSACTION_FAILED", reason="GENERATION_PARENT_DRIFT")
            self._pending_parent(record, self.workspace_path)
            self._extension_publication_guard(record, project)
            result = self._result(
                record,
                project,
                plan["journal_before"],
                {
                    key: expected[key]
                    for key in (
                        "generation_ref",
                        "output_name",
                        "generation_digest",
                        "effective_input_digest",
                        "option_count",
                        "source_object_count",
                        "identity_mapping_count",
                        "locked_object_count",
                    )
                }
                | {"requires_revalidation": True},
                source=self._source(),
            )
            self._extension_publication_guard(record, project)
            self.store.complete(record["execution_id"], result, plan["journal_before"])
            return result

    def _finish_batch(self, record):
        plan = record["plan"]
        project = self.store.project()
        semantic = plan["native_semantic"]
        preview = BatchReviewPreview.from_record(semantic["batch"])
        with interprocess_lock(self._native()._journal_path):
            self._pending_parent(record, self.workspace_path)
            native = self._native()
            if dict(native.workspace.manifest["files"]) != semantic["native_files"]:
                raise SceneError(
                    "TRANSACTION_FAILED", reason="BATCH_NATIVE_SOURCE_CHANGED"
                )
            ids = [x["decision_id"] for x in preview.transactions]
            found = [
                x
                for x in native._events
                if x["transaction"]["decision_id"].startswith(
                    "BATCH/" + str(preview.batch_id) + "/"
                )
            ]
            if found:
                if (
                    len(native._events) != semantic["native_event_count"] + len(ids)
                    or [
                        x["transaction"]["decision_id"]
                        for x in native._events[-len(ids) :]
                    ]
                    != ids
                ):
                    raise SceneError(
                        "TRANSACTION_FAILED", reason="BATCH_RECOVERY_CONFLICT"
                    )
            else:
                try:
                    if datetime.fromisoformat(plan["expires_at"]) <= datetime.now(
                        timezone.utc
                    ):
                        raise SceneError("PREVIEW_EXPIRED")
                    if plan["engine_digest"] != self._engine():
                        raise SceneError(
                            "VERSION_CONFLICT", reason="REVIEW_ENGINE_CHANGED"
                        )
                    source = self._unapplied_context(record, project)
                    audits = [
                        self._audit(stored_result(x["result"]), x["intent"])
                        for x in self.store.records()
                    ]
                    snapshot = self._view(source, project, audits)
                    current, _ = self._batch_plan(
                        stored_request(record["intent"]["request"]),
                        snapshot,
                        plan["params"],
                    )
                    if current != semantic:
                        raise SceneError("PREVIEW_MISMATCH")
                except SceneError as exc:
                    return self._context_failure(record, project, exc)
            native = self._native(write=True)

            def current(session):
                self._pending_parent(record, session.workspace.path)
                return _replay_current(session)

            transactions = _apply_batch(
                native,
                preview,
                approved_digest=preview.content_digest,
                approved_by=self.actor_id,
                current=current,
                failure_hook=self.failure_hook,
                journal_lock=lambda path: nullcontext(),
                publication_guard=lambda: self._publishing_parent(
                    record, project, self.workspace_path
                ),
            )
            if len(native._events) != semantic["native_event_count"] + len(ids):
                raise SceneError("TRANSACTION_FAILED", reason="BATCH_RECOVERY_CONFLICT")
            if self.failure_hook:
                self.failure_hook("after_native_write")
            journal = native.summary()["journal_digest"].lower()
            data = {
                "batch_id": str(preview.batch_id),
                "batch_digest": preview.content_digest,
                "batch_transaction_count": len(transactions),
                "decision_ids": ids,
                "native_option_key": preview.option_key,
                "native_revision_before": transactions[0]["revision_before"],
                "native_revision_after": transactions[-1]["revision_after"],
                "requires_revalidation": semantic["requires_revalidation"],
            }
            if self.failure_hook:
                self.failure_hook("before_receipt")
            latest = self._native()
            if (
                dict(latest.workspace.manifest["files"]) != semantic["native_files"]
                or latest.summary()["journal_digest"].lower() != journal
                or len(latest._events) != semantic["native_event_count"] + len(ids)
                or [x["transaction"] for x in latest._events[-len(ids) :]]
                != list(preview.transactions)
            ):
                raise SceneError("TRANSACTION_FAILED", reason="BATCH_RECOVERY_CONFLICT")
            self._pending_parent(record, self.workspace_path)
            source = self._source()
            state = WorkingState.model_validate(semantic["working_state"])
            data["requires_revalidation"] = (
                data["requires_revalidation"]
                or self._recompute_status(
                    state, overlay(source, state).package, self._engine()
                )
                == "REQUIRED"
            )
            result = self._result(record, project, journal, data, source=source)
            self.store.complete(record["execution_id"], result, journal)
            return result

    def _finish_extension(self, record):
        command = record["intent"]["request"]["command_id"]
        if command == "design.regenerate_working_copy":
            return self._finish_generation(record)
        if command == "review.apply_batch":
            return self._finish_batch(record)
        return super()._finish_extension(record)
