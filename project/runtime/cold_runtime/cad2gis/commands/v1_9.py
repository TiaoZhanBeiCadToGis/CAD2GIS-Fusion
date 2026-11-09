"""Opt-in stage choices, explicit persisted releases and incremental copies."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from cad2gis.scene.models import Digest, Revision, Text

from . import v1_8
from .models import WireModel
from .schema import portable_schema
from .v1_5 import ReviewPreviewData
from .v1_6 import WorkingExecutionData

StageCode = Literal[
    "INPUT_AUDIT", "DEMAND_NORMALIZATION", "SERVICE_DOMAIN", "PBO_PLANNING",
    "BPE_AGGREGATION", "LOGICAL_TREE", "ACCESS_AND_PTECH", "CARRIER_ROUTING",
    "CABLE_CAPACITY", "FINAL_REVIEW",
]
StageRunId = Annotated[StrictStr, Field(pattern=r"^SR-[0-9A-F]{20}$")]
StageDigest = Annotated[StrictStr, Field(pattern=r"^[0-9A-F]{64}$")]


class CommandRequestV1_9(v1_8.CommandRequestV1_8):
    contract_version: Literal["1.9"] = "1.9"


class CommandPreviewV1_9(v1_8.CommandPreviewV1_8):
    contract_version: Literal["1.9"] = "1.9"


class CommandReceiptV1_9(v1_8.CommandReceiptV1_8):
    contract_version: Literal["1.9"] = "1.9"


class CommandResultV1_9(v1_8.CommandResultV1_8):
    contract_version: Literal["1.9"] = "1.9"
    preview: CommandPreviewV1_9 | None = None
    receipt: CommandReceiptV1_9 | None = None


class CommandDescriptorV1_9(v1_8.CommandDescriptorV1_8):
    contract_version: Literal["1.9"] = "1.9"


class CommandExecutionV1_9(v1_8.CommandExecutionV1_8):
    contract_version: Literal["1.9"] = "1.9"
    request: CommandRequestV1_9


class StageReviewParameters(WireModel):
    generation_execution_id: UUID
    candidate_uuid: UUID
    stage_run_id: StageRunId
    decision: Literal["ACCEPT", "REJECT", "LOCK", "NEEDS_INFORMATION"]
    reason: Text
    apply_to_all_occurrences: Literal[True]
    missing_information: list[Text] = Field(default_factory=list, max_length=100)
    responsible_role: Text | None = None
    resolution_evidence_uuids: list[UUID] = Field(default_factory=list, max_length=100)

    @field_validator("apply_to_all_occurrences", mode="before")
    @classmethod
    def explicit_shared_scope(cls, value):
        if value is not True:
            raise ValueError("explicit all-occurrences approval required")
        return value

    @model_validator(mode="after")
    def action_fields(self):
        if self.decision == "NEEDS_INFORMATION":
            if not self.missing_information or self.responsible_role is None:
                raise ValueError("missing facts and responsible role required")
        elif self.missing_information or self.responsible_role is not None:
            raise ValueError("information fields belong only to NEEDS_INFORMATION")
        if self.resolution_evidence_uuids and self.decision not in {"ACCEPT", "LOCK"}:
            raise ValueError("resolution evidence belongs only to ACCEPT/LOCK")
        if len(set(self.resolution_evidence_uuids)) != len(self.resolution_evidence_uuids):
            raise ValueError("resolution evidence must be unique")
        return self


class PersistedUnlockParameters(WireModel):
    candidate_uuid: UUID
    lock_digest: Digest
    working_lock_digest: Digest | None = None
    reason: Text
    generation_execution_id: UUID | None = None
    apply_to_all_occurrences: Literal[True] | None = None

    @field_validator("apply_to_all_occurrences", mode="before")
    @classmethod
    def explicit_scope(cls, value):
        if value is not None and value is not True:
            raise ValueError("explicit all-occurrences approval required")
        return value

    @model_validator(mode="after")
    def release_kind(self):
        if self.generation_execution_id is None:
            if self.apply_to_all_occurrences is not None:
                raise ValueError("native release does not select shared stage scope")
        elif self.apply_to_all_occurrences is not True or self.working_lock_digest is not None:
            raise ValueError("shared stage release requires explicit scope and its own proof")
        return self


class AffectedRegenerationParameters(v1_8.RegenerateWorkingParameters):
    base_execution_id: UUID
    changed_stages: list[StageCode] = Field(min_length=1, max_length=10)

    @field_validator("changed_stages")
    @classmethod
    def unique_stages(cls, value):
        if len(value) != len(set(value)):
            raise ValueError("changed stages must be unique")
        return value


class GenerationReadParameters(WireModel):
    generation_execution_id: UUID
    offset: Revision = 0
    limit: StrictInt = Field(default=100, ge=1, le=100)
    option_key: Text | None = None
    stage: StageCode | None = None
    stage_run_id: StageRunId | None = None
    candidate_uuid: UUID | None = None


class StageDecisionRecord(WireModel):
    stage_run_id: StageRunId
    candidate_id: Text
    decision: Literal["ACCEPT", "REJECT", "LOCK", "NEEDS_INFORMATION"]
    actor: Text
    reason: Text
    decided_at: Text = Field(json_schema_extra={"format": "date-time"})
    business_digest: StageDigest

    @field_validator("decided_at")
    @classmethod
    def original_aware_time(cls, value):
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("aware original audit time required")
        return value


class GenerationStageReference(WireModel):
    stage_run_id: StageRunId
    stage: StageCode


class GenerationCandidateData(WireModel):
    candidate_uuid: UUID
    native_candidate_id: Text
    option_key: Text
    object_type: Text
    stage_runs: list[GenerationStageReference]
    design_status: Literal["CANDIDATE", "REVIEWED", "APPROVED", "REJECTED", "NEEDS_INFORMATION", "PUBLISHED"]
    source_uuids: list[UUID]
    unresolved_source_refs: list[Text]
    stage_decision: StageDecisionRecord | None = None
    missing_information: list[Text] = Field(default_factory=list)
    responsible_role: Text | None = None
    lock_origin: Literal["NATIVE", "STAGE_REVIEW"] | None = None
    persisted_lock_digest: Digest | None = None
    native_design_status: Literal["CANDIDATE", "REVIEWED", "APPROVED", "REJECTED", "NEEDS_INFORMATION", "PUBLISHED"]


class GenerationReadData(WireModel):
    generation_execution_id: UUID
    generation_ref: UUID
    generation_digest: Digest
    checkpoint_digest: Digest
    business_input_digest: Digest
    base_execution_id: UUID | None
    executed_stages: list[StageCode]
    option_keys: list[Text]
    items: list[GenerationCandidateData] = Field(max_length=100)
    is_current_business_input: StrictBool
    native_review_adapter_required: StrictBool = False
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False


class IncrementalPreviewData(ReviewPreviewData):
    actual_command_id: Literal[
        "design.regenerate_working_copy", "design.regenerate_affected",
        "review.apply_stage_decision", "review.unlock_persisted",
    ]


class IncrementalGenerationData(v1_8.GenerationExecutionData):
    checkpoint_digest: Digest
    business_input_digest: Digest
    base_execution_id: UUID | None
    executed_stages: list[StageCode]
    stage_decision_count: Revision
    superseded_stage_decision_count: Revision


class StageReviewExecutionData(WorkingExecutionData):
    generation_execution_id: UUID
    stage_decision: StageDecisionRecord
    stage_decision_digest: Digest
    affected_candidate_uuids: list[UUID]


class PersistedUnlockExecutionData(WorkingExecutionData):
    candidate_uuid: UUID
    released_lock_digest: Digest
    working_lock_released: StrictBool
    generation_execution_id: UUID | None = None
    released_scope: Literal["REGISTERED_NATIVE", "GENERATED_STAGE"]
    stage_decision: StageDecisionRecord | None = None


INCREMENTAL_PARAMETERS = {
    "review.apply_stage_decision": StageReviewParameters,
    "review.unlock_persisted": PersistedUnlockParameters,
    "design.regenerate_affected": AffectedRegenerationParameters,
}
GENERATION_READ_COMMANDS = {"design.read_generation": GenerationReadParameters}
PARAMETER_MODELS = {**v1_8.PARAMETER_MODELS, **INCREMENTAL_PARAMETERS, **GENERATION_READ_COMMANDS}
READ_PAYLOADS = {**v1_8.READ_PAYLOADS, "design.read_generation": GenerationReadData}
PREVIEW_PAYLOADS = {
    **v1_8.PREVIEW_PAYLOADS,
    **dict.fromkeys(INCREMENTAL_PARAMETERS, IncrementalPreviewData),
    "design.regenerate_working_copy": IncrementalPreviewData,
}
EXECUTION_PAYLOADS = {
    **v1_8.EXECUTION_PAYLOADS,
    "design.regenerate_working_copy": IncrementalGenerationData,
    "design.regenerate_affected": IncrementalGenerationData,
    "review.apply_stage_decision": StageReviewExecutionData,
    "review.unlock_persisted": PersistedUnlockExecutionData,
}


def descriptors():
    rows = []
    for row in v1_8.descriptors():
        value = row.to_record() | {"contract_version": "1.9"}
        if row.command_id == "design.regenerate_working_copy":
            value.update(
                result_data_schema=portable_schema(IncrementalPreviewData.model_json_schema()),
                execution_data_schema=portable_schema(IncrementalGenerationData.model_json_schema()),
            )
        rows.append(CommandDescriptorV1_9.model_validate(value))
    for key, model in {**INCREMENTAL_PARAMETERS, **GENERATION_READ_COMMANDS}.items():
        readonly = key in GENERATION_READ_COMMANDS
        rows.append(CommandDescriptorV1_9(
            command_id=key, label_key="command." + key,
            risk="READ" if readonly else "WRITE", agent_exposure="READ" if readonly else "NONE",
            capability="design.incremental_review", requires_crs=key.startswith("design.regenerate"),
            parameters_schema=portable_schema(model.model_json_schema()),
            result_data_schema=portable_schema(
                (GenerationReadData if readonly else IncrementalPreviewData).model_json_schema()
            ),
            execution_data_schema=None if readonly else portable_schema(EXECUTION_PAYLOADS[key].model_json_schema()),
        ))
    return rows
