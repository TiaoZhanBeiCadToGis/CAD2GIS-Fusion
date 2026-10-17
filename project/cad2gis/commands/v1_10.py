"""Explicit research overrides and coordinated persisted protection controls."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictFloat, field_validator

from cad2gis.scene.models import Digest, Text

from . import v1_9
from .models import WireModel
from .schema import portable_schema


class CommandRequestV1_10(v1_9.CommandRequestV1_9):
    contract_version: Literal['1.10'] = '1.10'


class CommandPreviewV1_10(v1_9.CommandPreviewV1_9):
    contract_version: Literal['1.10'] = '1.10'


class CommandReceiptV1_10(v1_9.CommandReceiptV1_9):
    contract_version: Literal['1.10'] = '1.10'


class CommandResultV1_10(v1_9.CommandResultV1_9):
    contract_version: Literal['1.10'] = '1.10'
    preview: CommandPreviewV1_10 | None = None
    receipt: CommandReceiptV1_10 | None = None


class CommandDescriptorV1_10(v1_9.CommandDescriptorV1_9):
    contract_version: Literal['1.10'] = '1.10'


class CommandExecutionV1_10(v1_9.CommandExecutionV1_9):
    contract_version: Literal['1.10'] = '1.10'
    request: CommandRequestV1_10


class PboLocationParameters(v1_9.v1_8.RegenerateWorkingParameters):
    base_execution_id: UUID
    candidate_uuid: UUID
    stage_run_id: v1_9.StageRunId
    before_proposal_digest: Digest
    crs: Text
    x: Annotated[StrictFloat, Field(allow_inf_nan=False)]
    y: Annotated[StrictFloat, Field(allow_inf_nan=False)]
    apply_to_all_occurrences: Literal[True]

    @field_validator('apply_to_all_occurrences', mode='before')
    @classmethod
    def explicit_scope(cls, value):
        if value is not True:
            raise ValueError('explicit shared approval required')
        return value


class CoordinatedReleaseParameters(WireModel):
    candidate_uuid: UUID
    lock_digest: Digest
    generation_execution_id: UUID | None = None
    working_lock_digests: dict[UUID, Digest] = Field(default_factory=dict, max_length=100)
    apply_to_all_occurrences: Literal[True]
    reason: Text

    @field_validator('apply_to_all_occurrences', mode='before')
    @classmethod
    def explicit_scope(cls, value):
        if value is not True:
            raise ValueError('explicit registered scope required')
        return value


class UndoLockReleaseParameters(WireModel):
    release_execution_id: UUID
    reason: Text


class LockProofParameters(WireModel):
    candidate_uuid: UUID
    generation_execution_id: UUID | None = None


class LockProofData(WireModel):
    candidate_uuid: UUID
    generation_execution_id: UUID | None
    native_candidate_id: Text
    lock_digest: Digest | None
    native_lock_digest: Digest | None
    working_lock_digests: dict[UUID, Digest] = Field(max_length=100)
    lock_owner: Text | None
    coordinated_release_supported: bool


class PlanningPreviewData(v1_9.IncrementalPreviewData):
    actual_command_id: Literal[
        'design.apply_pbo_location', 'review.release_locks', 'review.undo_lock_release',
    ]


class CoordinatedLockData(v1_9.WorkingExecutionData):
    coordinated_request_id: UUID
    released_native_lock_count: v1_9.Revision
    released_working_lock_count: v1_9.Revision
    operation: Literal['RELEASE', 'UNDO_RELEASE']
    release_execution_id: UUID | None = None


class PlanningCandidateData(v1_9.GenerationCandidateData):
    algorithm_proposal_digest: Digest | None = None
    algorithm_geometry_wkb: Text | None = None
    algorithm_crs: Text | None = None
    stage_lock_digest: Digest | None = None


class PlanningGenerationReadData(v1_9.GenerationReadData):
    items: list[PlanningCandidateData] = Field(max_length=100)


PLANNING_PARAMETERS = {
    'design.apply_pbo_location': PboLocationParameters,
    'review.release_locks': CoordinatedReleaseParameters,
    'review.undo_lock_release': UndoLockReleaseParameters,
}
PARAMETER_MODELS = {**v1_9.PARAMETER_MODELS, **PLANNING_PARAMETERS}
PARAMETER_MODELS['review.read_lock_proofs'] = LockProofParameters
READ_PAYLOADS = {**v1_9.READ_PAYLOADS, 'design.read_generation': PlanningGenerationReadData,
                 'review.read_lock_proofs': LockProofData}
PREVIEW_PAYLOADS = {**v1_9.PREVIEW_PAYLOADS, **dict.fromkeys(PLANNING_PARAMETERS, PlanningPreviewData)}
EXECUTION_PAYLOADS = {**v1_9.EXECUTION_PAYLOADS,
                      'design.apply_pbo_location': v1_9.IncrementalGenerationData,
                      'review.release_locks': CoordinatedLockData,
                      'review.undo_lock_release': CoordinatedLockData}


def descriptors():
    rows = []
    for row in v1_9.descriptors():
        value = row.to_record() | {'contract_version': '1.10'}
        if row.command_id == 'design.read_generation':
            value['result_data_schema'] = portable_schema(PlanningGenerationReadData.model_json_schema())
        rows.append(CommandDescriptorV1_10.model_validate(value))
    for key, model in PLANNING_PARAMETERS.items():
        rows.append(CommandDescriptorV1_10(
            command_id=key, label_key='command.' + key, risk='WRITE', agent_exposure='NONE',
            capability='design.planning_controls', requires_crs=key.startswith('design.'),
            parameters_schema=portable_schema(model.model_json_schema()),
            result_data_schema=portable_schema(PlanningPreviewData.model_json_schema()),
            execution_data_schema=portable_schema(EXECUTION_PAYLOADS[key].model_json_schema()),
        ))
    rows.append(CommandDescriptorV1_10(
        command_id='review.read_lock_proofs', label_key='command.review.read_lock_proofs',
        risk='READ', agent_exposure='READ', capability='design.planning_controls', requires_crs=False,
        parameters_schema=portable_schema(LockProofParameters.model_json_schema()),
        result_data_schema=portable_schema(LockProofData.model_json_schema()),
    ))
    return rows
