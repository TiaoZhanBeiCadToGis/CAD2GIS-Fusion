"""Strict intent envelopes shared by UI, scripts and Agent adapters."""
from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, StrictBool, StrictInt, StrictStr, model_validator

from cad2gis.scene.models import Digest, Geometry, Revision, Text, VersionSet

Channel = Literal["QGIS", "SCRIPT", "AGENT"]
Risk = Literal["READ", "PREVIEW", "WRITE"]
ErrorCode = Literal[
    "INVALID_REQUEST", "COMMAND_NOT_FOUND", "CAPABILITY_UNAVAILABLE", "AGENT_FORBIDDEN",
    "CONTEXT_MISMATCH", "REVISION_CONFLICT", "VERSION_CONFLICT", "CRS_REQUIRED",
    "IMPORT_FAILED", "PREVIEW_NOT_FOUND", "PREVIEW_EXPIRED", "PREVIEW_MISMATCH",
    "APPROVAL_REQUIRED", "PROJECT_FROZEN", "IDEMPOTENCY_CONFLICT", "NOT_FOUND",
    "CANCELLED", "TIMEOUT", "TRANSACTION_FAILED", "INTERNAL_ERROR",
]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)

    def to_record(self):
        return self.model_dump(mode="json", by_alias=True)


class ObjectRef(WireModel):
    fw_uuid: UUID
    object_type: Text


class SelectionContext(WireModel):
    project_uuid: UUID
    scene_uuid: UUID
    revision: Revision
    versions: VersionSet
    scene_fingerprint: Digest
    selection: list[ObjectRef] = Field(default_factory=list)
    project_crs: Text | None = None


class CommandDescriptor(WireModel):
    contract_version: Literal["1.0"] = "1.0"
    command_id: Text
    label_key: Text
    risk: Risk
    agent_exposure: Literal["READ", "PREVIEW", "NONE"]
    capability: Text
    requires_crs: StrictBool = False
    parameters_schema: dict[StrictStr, JsonValue]
    result_data_schema: dict[StrictStr, JsonValue]
    execution_data_schema: dict[StrictStr, JsonValue] | None = None
    implementation: Literal["MOCK_ONLY", "REAL"] = "MOCK_ONLY"


class CommandRequest(WireModel):
    contract_version: Literal["1.0"] = "1.0"
    request_id: UUID
    command_id: Text
    actor_id: Text
    channel: Channel
    context: SelectionContext
    parameters: dict[StrictStr, JsonValue] = Field(default_factory=dict)


class CommandError(WireModel):
    code: ErrorCode
    message_key: Text
    retryable: StrictBool = False
    details: dict[StrictStr, JsonValue] = Field(default_factory=dict)


class Change(WireModel):
    operation: Literal["ADD", "UPDATE", "REMOVE"]
    target: ObjectRef
    field: Text
    before: JsonValue = None
    after: JsonValue = None


class ValidationSummary(WireModel):
    status: Literal["PASS", "FAIL", "UNVERIFIABLE"]
    issue_uuids: list[UUID] = Field(default_factory=list)
    blocking_count: Revision = 0


class Page(WireModel):
    offset: Revision
    limit: Annotated[StrictInt, Field(ge=1, le=100)]
    total: Revision
    next_offset: Revision | None


class CommandPreview(WireModel):
    contract_version: Literal["1.0"] = "1.0"
    preview_id: UUID
    request_id: UUID
    command_id: Text
    context: SelectionContext
    intent_sha256: Digest
    diff_sha256: Digest
    expires_at: AwareDatetime
    requires_approval: StrictBool
    diff: list[Change] = Field(default_factory=list)
    validation: ValidationSummary
    map_geometries: list[Geometry] = Field(default_factory=list)
    provenance: Literal["MOCK", "REAL"]


class CommandExecution(WireModel):
    contract_version: Literal["1.0"] = "1.0"
    execution_id: UUID
    request: CommandRequest
    preview_id: UUID
    diff_sha256: Digest
    approved_by: Text | None = None
    approval_reason: Text | None = None


def _receipt_schema(schema):
    schema["allOf"] = [{
        "if": {"properties": {"status": {"const": "SUCCEEDED"}}},
        "then": {"properties": {"error": {"type": "null"}}},
        "else": {"required": ["error"], "properties": {"error": {"type": "object"}}},
    }]


def _result_schema(schema):
    schema["allOf"] = [
        {"if": {"properties": {"status": {"enum": ["FAILED", "CANCELLED"]}}},
         "then": {"required": ["error"], "properties": {"error": {"type": "object"}}},
         "else": {"properties": {"error": {"type": "null"}}}},
        {"if": {"properties": {"status": {"const": "PREVIEW"}}},
         "then": {"required": ["preview"], "properties": {"preview": {"type": "object"}, "receipt": {"type": "null"}}},
         "else": {"properties": {"preview": {"type": "null"}}}},
    ]


class CommandReceipt(WireModel):
    model_config = ConfigDict(json_schema_extra=_receipt_schema)
    contract_version: Literal["1.0"] = "1.0"
    receipt_id: UUID
    execution_id: UUID
    request_id: UUID
    command_id: Text
    preview_id: UUID
    diff_sha256: Digest
    versions: VersionSet
    scene_fingerprint: Digest
    actor_id: Text
    completed_at: AwareDatetime
    project_uuid: UUID
    scene_uuid: UUID
    revision_before: Revision
    revision_after: Revision
    status: Literal["SUCCEEDED", "FAILED", "CANCELLED"]
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    validation: ValidationSummary
    error: CommandError | None = None
    provenance: Literal["MOCK", "REAL"]

    @model_validator(mode="after")
    def outcome(self):
        if (self.status == "SUCCEEDED") == (self.error is not None):
            raise ValueError("receipt status/error mismatch")
        if self.status != "SUCCEEDED" and self.revision_before != self.revision_after:
            raise ValueError("failed receipt cannot change revision")
        if self.revision_after < self.revision_before:
            raise ValueError("receipt revision cannot go backwards")
        return self


class CommandResult(WireModel):
    model_config = ConfigDict(json_schema_extra=_result_schema)
    contract_version: Literal["1.0"] = "1.0"
    request_id: UUID
    command_id: Text
    status: Literal["SUCCEEDED", "PREVIEW", "FAILED", "CANCELLED"]
    data: dict[StrictStr, JsonValue] = Field(default_factory=dict)
    page: Page | None = None
    preview: CommandPreview | None = None
    receipt: CommandReceipt | None = None
    error: CommandError | None = None
    provenance: Literal["MOCK", "REAL"]

    @model_validator(mode="after")
    def outcome(self):
        if (self.status in ("FAILED", "CANCELLED")) != (self.error is not None):
            raise ValueError("result status/error mismatch")
        if (self.status == "PREVIEW") != (self.preview is not None):
            raise ValueError("result status/preview mismatch")
        child = self.preview or self.receipt
        if child is not None and (child.request_id != self.request_id or child.command_id != self.command_id):
            raise ValueError("result correlation mismatch")
        if child is not None and child.provenance != self.provenance:
            raise ValueError("result provenance mismatch")
        if self.receipt is not None and (self.receipt.status != self.status or self.receipt.error != self.error):
            raise ValueError("result receipt outcome mismatch")
        return self
