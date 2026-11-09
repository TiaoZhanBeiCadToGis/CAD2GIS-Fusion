"""Explicit identity references and complete, recoverable logical archives."""

import hashlib
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from cad2gis.commands.execution_store import stored_request, stored_result
from cad2gis.commands.models import Change
from cad2gis.commands.v1_7 import (
    ARCHIVE_PARAMETERS,
    CommandExecutionV1_7,
    CommandPreviewV1_7,
    CommandReceiptV1_7,
    CommandRequestV1_7,
    CommandResultV1_7,
)
from cad2gis.design.locking import interprocess_lock
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

from .identity_mapping import map_conversion
from .working import WorkingProjectService
from .working_snapshots import (
    export_bytes,
    export_path,
    load_export,
    make_snapshot,
    publish_export,
    safe_root,
    verify_snapshot,
)
from .working_state import state_of


class ArchiveProjectService(WorkingProjectService):
    request_type = CommandRequestV1_7
    execution_type = CommandExecutionV1_7
    preview_type = CommandPreviewV1_7
    receipt_type = CommandReceiptV1_7
    result_type = CommandResultV1_7
    review_commands = WorkingProjectService.review_commands | set(ARCHIVE_PARAMETERS)
    write_commands = WorkingProjectService.write_commands | set(ARCHIVE_PARAMETERS)

    def __init__(self, *args, export_root, **kwargs):
        super().__init__(*args, **kwargs)
        self.export_root = Path(export_root).absolute()
        self._export_root()

    def _export_root(self):
        root = safe_root(self.export_root)
        protected = [self.workspace_path, self.scratch_root]
        for service in (
            self.conversion_service,
            self.network_service,
            self.impact_service,
        ):
            if service is not None:
                protected.append(service.scratch_root)
                if hasattr(service, "resource_root"):
                    protected.append(service.resource_root)
        for path in protected:
            path = Path(path).resolve()
            if root.is_relative_to(path) or path.is_relative_to(root):
                raise SceneError(
                    "INVALID_REQUEST", reason="EXPORT_ROOT_OVERLAPS_SOURCE"
                )
        return root

    def _is_extension(self, command):
        return command in ARCHIVE_PARAMETERS or super()._is_extension(command)

    def _params(self, req):
        if req.command_id in ARCHIVE_PARAMETERS:
            return (
                ARCHIVE_PARAMETERS[req.command_id]
                .model_validate(req.parameters)
                .to_record()
            )
        return super()._params(req)

    def _conversion_state(self, req, snapshot, params, state, converted):
        if "identity_mappings" not in params:
            return super()._conversion_state(req, snapshot, params, state, converted)
        if (
            converted.snapshot.candidates
            or converted.snapshot.rich_candidates
            or converted.snapshot.native_topology
        ):
            raise SceneError(
                "INVALID_REQUEST", reason="MAPPED_CONVERSION_SCOPE_UNSUPPORTED"
            )
        original = converted.snapshot.package.to_record()
        delta, audit = map_conversion(
            snapshot,
            converted.snapshot.package,
            params["identity_mappings"],
            locked_uuids=set(state.locks),
        )
        detached = converted.snapshot.model_copy(deep=True, update={"package": delta})
        state = super()._conversion_state(
            req, snapshot, params, state, replace(converted, snapshot=detached)
        )
        entry = state.imports[params["artifact_ref"]]
        entry["identity_mappings"] = audit
        entry["original_conversion_package"] = original
        state.dirty_uuids = sorted(
            set(state.dirty_uuids) | {x["target_uuid"] for x in audit}
        )
        return state

    def _freeze_record(self, req, snapshot):
        history = [
            {"intent": row["intent"], "result": row["result"]}
            for row in self.store.records()
        ]
        receipts = [x["result"]["receipt"]["receipt_id"] for x in history]
        if len(set(receipts)) != len(receipts) or set(receipts) != {
            str(x) for x in snapshot.package.receipt_uuids
        }:
            raise SceneError("VERSION_CONFLICT", reason="SNAPSHOT_HISTORY_MISMATCH")
        native = self._native()
        raw = native._journal_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != str(snapshot.source_binding["journal_digest"]).lower():
            raise SceneError("VERSION_CONFLICT", reason="SNAPSHOT_JOURNAL_CHANGED")
        return make_snapshot(
            req,
            snapshot,
            execution_history=history,
            native_journal={"sha256": digest, "text": raw.decode("utf-8")},
        )

    def _find_frozen(self, key, snapshot):
        key = str(UUID(str(key)))
        found = []
        for row in self.store.records():
            frozen = row["plan"].get("native_semantic", {}).get("frozen_snapshot")
            if frozen is None or frozen.get("snapshot_ref") != key:
                continue
            result = stored_result(row["result"])
            if result.status != "SUCCEEDED":
                continue
            restored = verify_snapshot(frozen)
            original = stored_request(row["intent"]["request"])
            manifest = restored.package.manifest
            current = snapshot.package.manifest
            if (
                (manifest.project_uuid, manifest.scene_uuid, manifest.sample_kind)
                != (current.project_uuid, current.scene_uuid, current.sample_kind)
                or frozen["freeze_request_id"] != str(original.request_id)
                or frozen["frozen_by"] != original.actor_id
                or original.command_id != "working.freeze_snapshot"
                or result.data.get("snapshot_ref") != key
                or result.data.get("content_digest") != frozen["content_digest"]
            ):
                raise SceneError(
                    "CONTEXT_MISMATCH", reason="FROZEN_SNAPSHOT_BINDING_MISMATCH"
                )
            found.append((frozen, {"intent": row["intent"], "result": row["result"]}))
        if len(found) != 1:
            raise SceneError("NOT_FOUND", reason="FROZEN_SNAPSHOT_UNKNOWN")
        return found[0]

    def frozen_record(self, snapshot_ref):
        return self._find_frozen(snapshot_ref, self.read_snapshot())[0]

    def frozen_snapshot(self, snapshot_ref):
        return verify_snapshot(self.frozen_record(snapshot_ref))

    def _export_plan(self, req, snapshot, params):
        root = self._export_root()
        path = export_path(root, params["output_name"])
        if path.exists():
            raise SceneError("INVALID_REQUEST", reason="EXPORT_DESTINATION_EXISTS")
        frozen, proof = self._find_frozen(params["snapshot_ref"], snapshot)
        if frozen["content_digest"] != params["content_digest"]:
            raise SceneError(
                "PREVIEW_MISMATCH", reason="FROZEN_CONTENT_DIGEST_MISMATCH"
            )
        payload = export_bytes(frozen, req.request_id, freeze_proof=proof)
        return {
            "frozen_snapshot": frozen,
            "freeze_proof": proof,
            "export_request_id": str(req.request_id),
            "output_name": params["output_name"],
            "file_sha256": hashlib.sha256(payload).hexdigest(),
            "registry_digest": fingerprint(root.as_posix()),
        }

    def _extension_plan(self, req, snapshot, params):
        if req.command_id == "conversion.commit_mapped_working_copy":
            delegated = req.model_copy(
                update={"command_id": "conversion.commit_working_copy"}
            )
            return super()._extension_plan(delegated, snapshot, params)
        if req.command_id not in {"working.freeze_snapshot", "working.export_snapshot"}:
            return super()._extension_plan(req, snapshot, params)
        state = state_of(snapshot)
        semantic = {
            "working_state": state.to_record(),
            "requires_revalidation": self._recompute_status(
                state, snapshot.package, self._engine()
            )
            == "REQUIRED",
        }
        if req.command_id == "working.freeze_snapshot":
            frozen = self._freeze_record(req, snapshot)
            semantic["frozen_snapshot"] = frozen
            after, kind = frozen, "WORKING_SNAPSHOT"
        else:
            export = self._export_plan(req, snapshot, params)
            semantic["export_snapshot"] = export
            frozen = export["frozen_snapshot"]
            after = {
                key: export[key]
                for key in ("output_name", "file_sha256", "registry_digest")
            }
            after.update(
                snapshot_ref=frozen["snapshot_ref"],
                content_digest=frozen["content_digest"],
            )
            kind = "WORKING_SNAPSHOT_EXPORT"
        return semantic, [
            Change(
                operation="ADD",
                target={"fw_uuid": frozen["snapshot_ref"], "object_type": kind},
                field="$record",
                before=None,
                after=after,
            )
        ]

    @staticmethod
    def _snapshot_data(frozen):
        snapshot = verify_snapshot(frozen)
        state = state_of(snapshot)
        status = snapshot.source_binding.get(
            "working_recompute_status",
            "REQUIRED" if state.dirty_uuids else "NOT_REQUESTED",
        )
        return {
            "snapshot_ref": frozen["snapshot_ref"],
            "content_digest": frozen["content_digest"],
            "input_revision": frozen["input_revision"],
            "object_count": len(snapshot.package.objects),
            "topology_count": len(snapshot.package.topology),
            "locked_object_count": len(state.locks),
            "identity_mapping_count": sum(
                len(x.get("identity_mappings", [])) for x in state.imports.values()
            ),
            "execution_receipt_count": len(frozen["execution_history"]),
            "snapshot_validation_status": snapshot.design_validation.status,
            "recompute_status": status,
            "requires_revalidation": status == "REQUIRED",
            "missing_items": sorted(
                set(snapshot.design_missing_items)
                | set(snapshot.package.manifest.missing_items)
                | {"ENGINEERING_GRADE_NOT_CERTIFIED"}
            ),
        }

    def _extension_data(self, record, state, source, data):
        command = record["intent"]["request"]["command_id"]
        semantic = record["plan"]["native_semantic"]
        if command == "working.freeze_snapshot":
            return self._snapshot_data(semantic["frozen_snapshot"])
        if command == "conversion.commit_mapped_working_copy":
            entry = state.imports[record["plan"]["params"]["artifact_ref"]]
            return {**data, "identity_mapping_count": len(entry["identity_mappings"])}
        return super()._extension_data(record, state, source, data)

    def _finish_extension(self, record):
        if record["intent"]["request"]["command_id"] != "working.export_snapshot":
            return super()._finish_extension(record)
        plan = record["plan"]
        project = self.store.project()
        expected = plan["native_semantic"]["export_snapshot"]
        with interprocess_lock(self._native()._journal_path):
            if (
                self._native().summary()["journal_digest"].lower()
                != plan["journal_before"]
            ):
                raise SceneError("VERSION_CONFLICT", reason="NATIVE_PROJECT_CHANGED")
            root = self._export_root()
            if fingerprint(root.as_posix()) != expected["registry_digest"]:
                raise SceneError("TRANSACTION_FAILED", reason="EXPORT_REGISTRY_CHANGED")
            path = export_path(root, expected["output_name"])
            published = path.exists()
            if published:
                load_export(path, expected_sha256=expected["file_sha256"])
                source = self._source()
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
                    req = stored_request(record["intent"]["request"])
                    semantic, _ = self._extension_plan(req, snapshot, plan["params"])
                    if semantic != plan["native_semantic"]:
                        raise SceneError("PREVIEW_MISMATCH")
                except SceneError as exc:
                    return self._context_failure(record, project, exc)
                payload = export_bytes(
                    expected["frozen_snapshot"],
                    UUID(expected["export_request_id"]),
                    freeze_proof=expected["freeze_proof"],
                )
                if hashlib.sha256(payload).hexdigest() != expected["file_sha256"]:
                    raise SceneError("PREVIEW_MISMATCH")
                self._unapplied_context(record, project)
                publish_export(root, expected["output_name"], payload)
            if self.failure_hook:
                self.failure_hook("after_native_write")
            data = {
                **self._snapshot_data(expected["frozen_snapshot"]),
                "output_name": expected["output_name"],
                "file_sha256": expected["file_sha256"],
            }
            if self.failure_hook:
                self.failure_hook("before_receipt")
            # The visible file must still be the exact approved artifact.
            if (
                fingerprint(self._export_root().as_posix())
                != expected["registry_digest"]
            ):
                raise SceneError("TRANSACTION_FAILED", reason="EXPORT_REGISTRY_CHANGED")
            load_export(
                export_path(root, expected["output_name"]),
                expected_sha256=expected["file_sha256"],
            )
            result = self._result(
                record, project, plan["journal_before"], data, source=self._source()
            )
            self.store.complete(record["execution_id"], result, plan["journal_before"])
            return result
