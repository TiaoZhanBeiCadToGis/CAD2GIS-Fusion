"""Opt-in effective-input generation and coordinated native review batches."""

import re
from pathlib import PureWindowsPath
from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue, field_validator, model_validator

from cad2gis.scene.models import Digest, Revision, Text

from . import v1_7
from .models import WireModel
from .schema import portable_schema
from .v1_5 import ReviewExecutionData, ReviewPreviewData


class CommandRequestV1_8(v1_7.CommandRequestV1_7):
    contract_version: Literal["1.8"] = "1.8"


class CommandPreviewV1_8(v1_7.CommandPreviewV1_7):
    contract_version: Literal["1.8"] = "1.8"


class CommandReceiptV1_8(v1_7.CommandReceiptV1_7):
    contract_version: Literal["1.8"] = "1.8"


class CommandResultV1_8(v1_7.CommandResultV1_7):
    contract_version: Literal["1.8"] = "1.8"
    preview: CommandPreviewV1_8 | None = None
    receipt: CommandReceiptV1_8 | None = None


class CommandDescriptorV1_8(v1_7.CommandDescriptorV1_7):
    contract_version: Literal["1.8"] = "1.8"


class CommandExecutionV1_8(v1_7.CommandExecutionV1_7):
    contract_version: Literal["1.8"] = "1.8"
    request: CommandRequestV1_8


class RegenerateWorkingParameters(WireModel):
    output_name: Text = Field(max_length=80)
    reason: Text

    @field_validator("output_name")
    @classmethod
    def safe_name(cls, value):
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", value)
            or PureWindowsPath(value).is_reserved()
        ):
            raise ValueError("safe registered-root directory name required")
        return value


class BatchReviewItem(WireModel):
    candidate_uuid: UUID
    action: Literal["ACCEPT", "REJECT", "MODIFY", "NEEDS_INFORMATION"]
    proposed_changes: dict[str, JsonValue] = Field(default_factory=dict)
    missing_information: list[Text] = Field(default_factory=list)
    responsible_role: Text | None = None

    @model_validator(mode="after")
    def action_fields(self):
        if (self.action == "MODIFY") != bool(self.proposed_changes):
            raise ValueError("changes belong only to MODIFY")
        if self.action == "NEEDS_INFORMATION":
            if not self.missing_information or self.responsible_role is None:
                raise ValueError("missing information and responsible role required")
        elif self.missing_information or self.responsible_role is not None:
            raise ValueError("information fields belong only to NEEDS_INFORMATION")
        return self


class BatchReviewParameters(WireModel):
    intents: list[BatchReviewItem] = Field(min_length=1, max_length=200)
    reason: Text

    @model_validator(mode="after")
    def unique(self):
        if len({x.candidate_uuid for x in self.intents}) != len(self.intents):
            raise ValueError("batch candidates must be unique")
        return self


class StagedPreviewData(ReviewPreviewData):
    actual_command_id: Literal["design.regenerate_working_copy", "review.apply_batch"]


class GenerationExecutionData(ReviewExecutionData):
    generation_ref: UUID
    output_name: Text
    generation_digest: Digest
    effective_input_digest: Digest
    option_count: Revision
    source_object_count: Revision
    identity_mapping_count: Revision
    locked_object_count: Revision


class BatchExecutionData(ReviewExecutionData):
    batch_id: UUID
    batch_digest: Digest
    batch_transaction_count: Revision
    decision_ids: list[Text]


STAGED_PARAMETERS = {
    "design.regenerate_working_copy": RegenerateWorkingParameters,
    "review.apply_batch": BatchReviewParameters,
}
PARAMETER_MODELS = {**v1_7.PARAMETER_MODELS, **STAGED_PARAMETERS}
READ_PAYLOADS = {**v1_7.READ_PAYLOADS}
PREVIEW_PAYLOADS = {
    **v1_7.PREVIEW_PAYLOADS,
    **dict.fromkeys(STAGED_PARAMETERS, StagedPreviewData),
}
EXECUTION_PAYLOADS = {
    **v1_7.EXECUTION_PAYLOADS,
    "design.regenerate_working_copy": GenerationExecutionData,
    "review.apply_batch": BatchExecutionData,
}


def descriptors():
    rows = [
        CommandDescriptorV1_8.model_validate(
            x.to_record() | {"contract_version": "1.8"}
        )
        for x in v1_7.descriptors()
    ]
    for key, model in STAGED_PARAMETERS.items():
        rows.append(
            CommandDescriptorV1_8(
                command_id=key,
                label_key="command." + key,
                risk="WRITE",
                agent_exposure="NONE",
                capability="review.staged_working",
                requires_crs=key == "design.regenerate_working_copy",
                parameters_schema=portable_schema(model.model_json_schema()),
                result_data_schema=portable_schema(
                    StagedPreviewData.model_json_schema()
                ),
                execution_data_schema=portable_schema(
                    EXECUTION_PAYLOADS[key].model_json_schema()
                ),
            )
        )
    return rows
