"""Explicitly initialized project revision and recoverable command reservations."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, JsonValue

from cad2gis.scene.models import Digest, Revision, VersionSet, fingerprint
from cad2gis.scene.service import SceneError

from .models import WireModel
from .v1_5 import CommandExecutionV1_5, CommandRequestV1_5, CommandResultV1_5
from .v1_6 import CommandExecutionV1_6, CommandRequestV1_6, CommandResultV1_6
from .v1_7 import CommandExecutionV1_7, CommandRequestV1_7, CommandResultV1_7
from .v1_8 import CommandExecutionV1_8, CommandRequestV1_8, CommandResultV1_8
from .v1_9 import CommandExecutionV1_9, CommandRequestV1_9, CommandResultV1_9
from .v1_10 import CommandExecutionV1_10, CommandRequestV1_10, CommandResultV1_10
from .v1_11 import CommandExecutionV1_11, CommandRequestV1_11, CommandResultV1_11
from .v1_12 import CommandExecutionV1_12, CommandRequestV1_12, CommandResultV1_12
from .v1_13 import CommandResultV1_13


def stored_result(value):
    record = value.to_record() if hasattr(value, "to_record") else value
    if record.get("contract_version") == "1.13":
        from .v1_13 import CommandResultV1_13

        return CommandResultV1_13.model_validate(record)
    model = (
        CommandResultV1_12
        if record.get('contract_version') == '1.12'
        else CommandResultV1_11
        if record.get('contract_version') == '1.11'
        else CommandResultV1_10
        if record.get('contract_version') == '1.10'
        else CommandResultV1_9
        if record.get("contract_version") == "1.9"
        else CommandResultV1_8
        if record.get("contract_version") == "1.8"
        else CommandResultV1_7
        if record.get("contract_version") == "1.7"
        else CommandResultV1_6
        if record.get("contract_version") == "1.6"
        else CommandResultV1_5
    )
    return model.model_validate(record)


def stored_execution(value):
    if value.get("contract_version") == "1.13":
        from .v1_13 import CommandExecutionV1_13

        return CommandExecutionV1_13.model_validate(value)
    model = (
        CommandExecutionV1_12
        if value.get('contract_version') == '1.12'
        else CommandExecutionV1_11
        if value.get('contract_version') == '1.11'
        else CommandExecutionV1_10
        if value.get('contract_version') == '1.10'
        else CommandExecutionV1_9
        if value.get("contract_version") == "1.9"
        else CommandExecutionV1_8
        if value.get("contract_version") == "1.8"
        else CommandExecutionV1_7
        if value.get("contract_version") == "1.7"
        else CommandExecutionV1_6
        if value.get("contract_version") == "1.6"
        else CommandExecutionV1_5
    )
    return model.model_validate(value)


def stored_request(value):
    if value.get("contract_version") == "1.13":
        from .v1_13 import CommandRequestV1_13

        return CommandRequestV1_13.model_validate(value)
    model = (
        CommandRequestV1_12
        if value.get('contract_version') == '1.12'
        else CommandRequestV1_11
        if value.get('contract_version') == '1.11'
        else CommandRequestV1_10
        if value.get('contract_version') == '1.10'
        else CommandRequestV1_9
        if value.get("contract_version") == "1.9"
        else CommandRequestV1_8
        if value.get("contract_version") == "1.8"
        else CommandRequestV1_7
        if value.get("contract_version") == "1.7"
        else CommandRequestV1_6
        if value.get("contract_version") == "1.6"
        else CommandRequestV1_5
    )
    return model.model_validate(value)


class ProjectState(WireModel):
    project_uuid: UUID
    identity_namespace_digest: Digest
    scene_uuid: UUID
    revision: Revision
    source_fingerprint: Digest
    journal_digest: Digest
    legacy_base_event_count: Revision
    legacy_option_revisions: dict[str, Revision]
    migration_execution_id: UUID
    migration_receipt_id: UUID
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"]
    versions: VersionSet


class ExecutionRecord(WireModel):
    execution_id: UUID
    state: Literal["PENDING", "COMPLETED"]
    intent_digest: Digest
    intent: dict[str, JsonValue]
    plan: dict[str, JsonValue]
    result: (
        CommandResultV1_5
        | CommandResultV1_6
        | CommandResultV1_7
        | CommandResultV1_8
        | CommandResultV1_9
        | CommandResultV1_10
        | CommandResultV1_11
        | CommandResultV1_12
        | CommandResultV1_13
        | None
    )
    reserved_at: AwareDatetime


def _pairs(values):
    result = {}
    for key, value in values:
        if key in result:
            raise ValueError("duplicate stored JSON key")
        result[key] = value
    return result


class ExecutionStore:
    def __init__(self, path):
        self.path = Path(path).absolute()

    def _safe(self):
        if self.path.is_symlink() or any(x.is_symlink() for x in self.path.parents):
            raise SceneError("TRANSACTION_FAILED", reason="EXECUTION_STORE_UNSAFE")

    @contextmanager
    def _connection(self, *, write=False, create=False):
        self._safe()
        connection = None
        try:
            if create:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            mode = "rwc" if create else "rw" if write else "ro"
            connection = sqlite3.connect(
                self.path.as_uri() + "?mode=" + mode,
                uri=True,
                timeout=10,
                isolation_level=None,
            )
            if write:
                connection.execute("BEGIN IMMEDIATE")
            else:
                connection.execute("PRAGMA query_only=ON")
            yield connection
            if write:
                connection.commit()
        except SceneError:
            if connection is not None and write:
                connection.rollback()
            raise
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError) as exc:
            if connection is not None and write:
                connection.rollback()
            raise SceneError(
                "TRANSACTION_FAILED", reason="EXECUTION_STORE_INVALID"
            ) from exc
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _decode(row, model):
        value = json.loads(row[0], object_pairs_hook=_pairs)
        parsed = model.model_validate(value)
        if fingerprint(parsed) != row[1]:
            raise SceneError(
                "TRANSACTION_FAILED", reason="EXECUTION_RECORD_HASH_MISMATCH"
            )
        return parsed.to_record()

    @staticmethod
    def _encoded(value):
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, allow_nan=False
        ), fingerprint(value)

    def _project(self, connection):
        row = connection.execute(
            "SELECT data,sha256 FROM project WHERE singleton=1"
        ).fetchone()
        return self._decode(row, ProjectState) if row else None

    def _get(self, connection, key):
        row = connection.execute(
            "SELECT data,sha256,state FROM executions WHERE execution_id=?", (str(key),)
        ).fetchone()
        if not row:
            return None
        record = self._decode(row, ExecutionRecord)
        if (
            record["execution_id"] != str(key)
            or record["state"] != row[2]
            or fingerprint(record["intent"]) != record["intent_digest"]
        ):
            raise SceneError(
                "TRANSACTION_FAILED", reason="EXECUTION_RECORD_BINDING_MISMATCH"
            )
        return record

    def _put(self, connection, record):
        data, digest = self._encoded(record)
        connection.execute(
            "INSERT OR REPLACE INTO executions(execution_id,state,data,sha256) VALUES(?,?,?,?)",
            (record["execution_id"], record["state"], data, digest),
        )

    def project(self):
        self._safe()
        if not self.path.exists():
            return None
        with self._connection() as connection:
            return self._project(connection)

    def get(self, execution_id):
        key = UUID(str(execution_id))
        self._safe()
        if not self.path.exists():
            return None
        with self._connection() as connection:
            return self._get(connection, key)

    def records(self, *, pending=False):
        self._safe()
        if not self.path.exists():
            return []
        with self._connection() as connection:
            keys = connection.execute(
                "SELECT execution_id FROM executions WHERE state=? ORDER BY execution_id",
                ("PENDING" if pending else "COMPLETED",),
            ).fetchall()
            return [self._get(connection, UUID(key[0])) for key in keys]

    def initialize(self, project, intent, result):
        project = ProjectState.model_validate(project).to_record()
        result = stored_result(result)
        receipt = result.receipt
        if (
            receipt is None
            or receipt.status != "SUCCEEDED"
            or receipt.revision_before != 0
            or receipt.revision_after != 1
            or project["revision"] != 1
            or (
                str(receipt.project_uuid),
                str(receipt.scene_uuid),
                str(receipt.execution_id),
                str(receipt.receipt_id),
            )
            != (
                project["project_uuid"],
                project["scene_uuid"],
                project["migration_execution_id"],
                project["migration_receipt_id"],
            )
        ):
            raise SceneError("INVALID_REQUEST", reason="MIGRATION_RECEIPT_INVALID")
        record = ExecutionRecord(
            execution_id=receipt.execution_id,
            state="COMPLETED",
            intent_digest=fingerprint(intent),
            intent=intent,
            plan={
                "migration": True,
                "revision_before": 0,
                "journal_before": project["journal_digest"],
            },
            result=result,
            reserved_at=datetime.now(timezone.utc),
        ).to_record()
        with self._connection(write=True, create=True) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS project(singleton INTEGER PRIMARY KEY CHECK(singleton=1),data TEXT NOT NULL,sha256 TEXT NOT NULL)"
            )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS executions(execution_id TEXT PRIMARY KEY,state TEXT NOT NULL,data TEXT NOT NULL,sha256 TEXT NOT NULL)"
            )
            previous = self._project(connection)
            if previous is not None:
                existing = self._get(connection, receipt.execution_id)
                if (
                    existing is None
                    or existing["intent_digest"] != fingerprint(intent)
                    or (
                        previous["project_uuid"],
                        previous["scene_uuid"],
                        previous["migration_execution_id"],
                    )
                    != (
                        project["project_uuid"],
                        project["scene_uuid"],
                        project["migration_execution_id"],
                    )
                ):
                    raise SceneError("IDEMPOTENCY_CONFLICT")
                return previous
            data, digest = self._encoded(project)
            connection.execute(
                "INSERT INTO project(singleton,data,sha256) VALUES(1,?,?)",
                (data, digest),
            )
            self._put(connection, record)
        return project

    def reserve(self, execution_id, intent, plan):
        key = UUID(str(execution_id))
        with self._connection(write=True) as connection:
            existing = self._get(connection, key)
            if existing is not None:
                if existing["intent_digest"] != fingerprint(intent):
                    raise SceneError("IDEMPOTENCY_CONFLICT")
                return existing
            project = self._project(connection)
            if project is None:
                raise SceneError(
                    "TRANSACTION_FAILED", reason="PROJECT_MIGRATION_REQUIRED"
                )
            if connection.execute(
                "SELECT 1 FROM executions WHERE state='PENDING' LIMIT 1"
            ).fetchone():
                raise SceneError(
                    "TRANSACTION_FAILED", reason="PROJECT_RECOVERY_REQUIRED"
                )
            if (
                plan.get("revision_before") != project["revision"]
                or plan.get("journal_before") != project["journal_digest"]
            ):
                raise SceneError("REVISION_CONFLICT")
            record = ExecutionRecord(
                execution_id=key,
                state="PENDING",
                intent_digest=fingerprint(intent),
                intent=intent,
                plan=plan,
                result=None,
                reserved_at=datetime.now(timezone.utc),
            ).to_record()
            self._put(connection, record)
            return record

    def complete(self, execution_id, result, journal_digest):
        key = UUID(str(execution_id))
        result = stored_result(result)
        with self._connection(write=True) as connection:
            record = self._get(connection, key)
            project = self._project(connection)
            if record is None or project is None:
                raise SceneError("NOT_FOUND")
            if record["state"] == "COMPLETED":
                if record["result"] != result.to_record():
                    raise SceneError("IDEMPOTENCY_CONFLICT")
                return record
            receipt = result.receipt
            request = record["intent"].get("request", {})
            if (
                receipt is None
                or receipt.execution_id != key
                or str(receipt.project_uuid) != project["project_uuid"]
                or str(receipt.scene_uuid) != project["scene_uuid"]
                or receipt.revision_before != project["revision"]
                or receipt.revision_after
                != project["revision"] + (receipt.status == "SUCCEEDED")
                or receipt.versions.to_record() != project["versions"]
                or result.status != receipt.status
                or result.request_id != receipt.request_id
                or result.command_id != receipt.command_id
            ):
                raise SceneError(
                    "INVALID_REQUEST", reason="EXECUTION_RECEIPT_BINDING_MISMATCH"
                )
            if request and (
                request.get("actor_id"),
                request.get("request_id"),
                request.get("command_id"),
            ) != (receipt.actor_id, str(receipt.request_id), receipt.command_id):
                raise SceneError(
                    "INVALID_REQUEST", reason="EXECUTION_RECEIPT_INTENT_MISMATCH"
                )
            if record["plan"].get("receipt_id", str(receipt.receipt_id)) != str(
                receipt.receipt_id
            ):
                raise SceneError(
                    "INVALID_REQUEST", reason="EXECUTION_RECEIPT_ID_MISMATCH"
                )
            if (
                receipt.status != "SUCCEEDED"
                and journal_digest != project["journal_digest"]
            ):
                raise SceneError(
                    "TRANSACTION_FAILED", reason="EFFECT_REQUIRES_RECOVERY"
                )
            project["revision"] = receipt.revision_after
            project["journal_digest"] = journal_digest
            project = ProjectState.model_validate(project).to_record()
            record["state"] = "COMPLETED"
            record["result"] = result.to_record()
            self._put(connection, record)
            data, digest = self._encoded(project)
            connection.execute(
                "UPDATE project SET data=?,sha256=? WHERE singleton=1", (data, digest)
            )
            return record
