"""Opt-in working-copy commits, human locks and network recomputation."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from cad2gis.scene.models import Digest, Revision, Text

from . import v1_5
from .models import WireModel
from .schema import portable_schema


class CommandRequestV1_6(v1_5.CommandRequestV1_5):
    contract_version: Literal["1.6"] = "1.6"


class CommandPreviewV1_6(v1_5.CommandPreviewV1_5):
    contract_version: Literal["1.6"] = "1.6"


class CommandReceiptV1_6(v1_5.CommandReceiptV1_5):
    contract_version: Literal["1.6"] = "1.6"


class CommandResultV1_6(v1_5.CommandResultV1_5):
    contract_version: Literal["1.6"] = "1.6"
    preview: CommandPreviewV1_6 | None = None
    receipt: CommandReceiptV1_6 | None = None


class CommandDescriptorV1_6(v1_5.CommandDescriptorV1_5):
    contract_version: Literal["1.6"] = "1.6"


class CommandExecutionV1_6(v1_5.CommandExecutionV1_5):
    contract_version: Literal["1.6"] = "1.6"
    request: CommandRequestV1_6


class ArtifactCommitParameters(WireModel):
    artifact_ref: UUID
    artifact_manifest_sha256: Digest
    reason: Text


class TopologyCommitParameters(ArtifactCommitParameters):
    policy_ref: Text
    candidate_uuids: list[UUID] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.candidate_uuids)) != len(self.candidate_uuids):
            raise ValueError("duplicate candidate UUID")
        return self


class WorkingChangeParameters(ArtifactCommitParameters):
    policy_ref: Text


class ManualLockParameters(WireModel):
    object_uuids: list[UUID] = Field(min_length=1, max_length=100)
    locked: StrictBool
    reason: Text

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.object_uuids)) != len(self.object_uuids):
            raise ValueError("duplicate lock target")
        return self


class RecomputeParameters(WireModel):
    policy_ref: Text
    changed_object_uuids: list[UUID] = Field(min_length=1, max_length=100)
    reason: Text

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.changed_object_uuids)) != len(self.changed_object_uuids):
            raise ValueError("duplicate recompute target")
        return self


class WorkingPreviewData(v1_5.ReviewPreviewData):
    actual_command_id: Literal[
        "conversion.commit_working_copy",
        "topology.apply_candidates",
        "design.apply_changeset",
        "review.set_manual_lock",
        "design.recompute_affected",
    ]


class WorkingExecutionData(v1_5.ReviewExecutionData):
    working_digest: Digest
    affected_object_count: Revision
    locked_object_count: Revision
    recompute_status: Literal[
        "REQUIRED", "PASS", "FAIL", "UNVERIFIABLE", "NOT_REQUESTED"
    ]
    missing_items: list[Text]


WORKING_PARAMETERS = {
    "conversion.commit_working_copy": ArtifactCommitParameters,
    "topology.apply_candidates": TopologyCommitParameters,
    "design.apply_changeset": WorkingChangeParameters,
    "review.set_manual_lock": ManualLockParameters,
    "design.recompute_affected": RecomputeParameters,
}
PARAMETER_MODELS = {**v1_5.PARAMETER_MODELS, **WORKING_PARAMETERS}
READ_PAYLOADS = {**v1_5.READ_PAYLOADS}
PREVIEW_PAYLOADS = {
    **v1_5.PREVIEW_PAYLOADS,
    **dict.fromkeys(WORKING_PARAMETERS, WorkingPreviewData),
}
EXECUTION_PAYLOADS = {
    **v1_5.EXECUTION_PAYLOADS,
    **dict.fromkeys(WORKING_PARAMETERS, WorkingExecutionData),
}


def descriptors():
    result = [
        CommandDescriptorV1_6.model_validate(
            row.to_record() | {"contract_version": "1.6"}
        )
        for row in v1_5.descriptors()
    ]
    for key, model in WORKING_PARAMETERS.items():
        result.append(
            CommandDescriptorV1_6(
                command_id=key,
                label_key="command." + key,
                risk="WRITE",
                agent_exposure="NONE",
                capability="review.working_copy",
                requires_crs=key != "review.set_manual_lock",
                parameters_schema=portable_schema(model.model_json_schema()),
                result_data_schema=portable_schema(
                    WorkingPreviewData.model_json_schema()
                ),
                execution_data_schema=portable_schema(
                    WorkingExecutionData.model_json_schema()
                ),
            )
        )
    return result
