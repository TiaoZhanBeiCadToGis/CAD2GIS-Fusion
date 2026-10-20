"""Pure interchange models for complete logical working archives."""

import hashlib
import json
from pathlib import PureWindowsPath
from typing import Literal
from uuid import UUID, uuid5

from pydantic import Field, JsonValue, StrictBool, StrictStr, model_validator

from cad2gis.scene.models import Digest, Revision, Text, fingerprint

from .models import SelectionContext, WireModel
from .real import ReadSnapshot


def canonical_bytes(record):
    return (
        json.dumps(
            record, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False
        )
        + "\n"
    ).encode("utf-8")


def validate_output_name(name):
    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= 120
        or name != name.strip()
        or name.startswith(".")
        or not name.lower().endswith(".json")
        or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name)
        or PureWindowsPath(name).is_reserved()
    ):
        raise ValueError("unsafe JSON export filename")
    return name


class IdentityMapping(WireModel):
    source_uuid: UUID = Field(
        description="Imported EngineeringObject.fw_uuid; not SourceRecord.source_uuid"
    )
    target_uuid: UUID = Field(
        description="Existing canonical EngineeringObject.fw_uuid"
    )
    target_digest: Digest


class NativeJournalRecord(WireModel):
    sha256: Digest
    text: StrictStr

    @model_validator(mode="after")
    def checksum(self):
        if hashlib.sha256(self.text.encode("utf-8")).hexdigest() != self.sha256:
            raise ValueError("native journal checksum mismatch")
        return self


class FrozenWorkingSnapshot(WireModel):
    artifact_version: Literal["1.0"] = "1.0"
    artifact_kind: Literal["WORKING_SNAPSHOT"] = "WORKING_SNAPSHOT"
    snapshot_ref: UUID
    freeze_request_id: UUID
    frozen_by: Text
    freeze_reason: Text
    input_revision: Revision
    frozen_context: SelectionContext
    payload: ReadSnapshot
    execution_history: list[dict[str, JsonValue]] = Field(default_factory=list)
    native_journal: NativeJournalRecord | None = None
    approval_state: Literal["NOT_ENGINEERING_APPROVED"] = "NOT_ENGINEERING_APPROVED"
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: StrictBool = False
    content_digest: Digest

    @model_validator(mode="after")
    def integrity(self):
        context = self.frozen_context.model_copy(update={"selection": []})
        known = {x.fw_uuid: x.object_type for x in self.payload.package.objects}
        known.update(
            {x.fw_uuid: "TOPOLOGY_RELATION" for x in self.payload.package.topology}
        )
        if (
            self.construction_grade is not False
            or self.input_revision != self.payload.package.revision
            or context != self.payload.context()
            or any(
                known.get(x.fw_uuid) != x.object_type
                for x in self.frozen_context.selection
            )
            or self.snapshot_ref != uuid5(self.freeze_request_id, "working-snapshot")
        ):
            raise ValueError("snapshot identity/context/authority mismatch")
        if self.native_journal is not None:
            expected = self.payload.source_binding.get("journal_digest")
            if (
                expected is not None
                and str(expected).lower() != self.native_journal.sha256
            ):
                raise ValueError("snapshot native journal binding mismatch")
        body = self.model_dump(mode="json", by_alias=True, exclude={"content_digest"})
        if fingerprint(body) != self.content_digest:
            raise ValueError("snapshot content checksum mismatch")
        return self


class ExportedWorkingSnapshot(WireModel):
    artifact_version: Literal["1.0"] = "1.0"
    artifact_kind: Literal["WORKING_SNAPSHOT_EXPORT"] = "WORKING_SNAPSHOT_EXPORT"
    export_request_id: UUID
    snapshot: FrozenWorkingSnapshot
    snapshot_manifest_sha256: Digest
    freeze_proof: dict[str, JsonValue] | None = None

    @model_validator(mode="after")
    def integrity(self):
        if (
            hashlib.sha256(canonical_bytes(self.snapshot.to_record())).hexdigest()
            != self.snapshot_manifest_sha256
        ):
            raise ValueError("export snapshot manifest mismatch")
        if self.freeze_proof is not None:
            intent = self.freeze_proof.get("intent", {})
            result = self.freeze_proof.get("result", {})
            receipt = result.get("receipt") or {}
            req = intent.get("request", {})
            if (
                result.get("status") != "SUCCEEDED"
                or receipt.get("status") != "SUCCEEDED"
                or req.get("command_id") != "working.freeze_snapshot"
                or receipt.get("command_id") != "working.freeze_snapshot"
                or req.get("request_id") != str(self.snapshot.freeze_request_id)
                or receipt.get("request_id") != str(self.snapshot.freeze_request_id)
                or receipt.get("execution_id") != intent.get("execution_id")
                or receipt.get("preview_id") != intent.get("preview_id")
                or receipt.get("diff_sha256") != intent.get("diff_sha256")
                or receipt.get("actor_id") != self.snapshot.frozen_by
                or intent.get("approved_by") != self.snapshot.frozen_by
                or result.get("sample_kind")
                != self.snapshot.payload.package.manifest.sample_kind
                or result.get("data", {}).get("snapshot_ref")
                != str(self.snapshot.snapshot_ref)
                or result.get("data", {}).get("content_digest")
                != self.snapshot.content_digest
            ):
                raise ValueError("export freeze approval proof mismatch")
        return self
