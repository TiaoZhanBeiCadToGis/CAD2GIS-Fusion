"""Opt-in optical working-copy bridge; frozen carrier and A13 IDs stay distinct."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictFloat, StrictInt, model_validator

from cad2gis.scene.models import (
    Digest,
    EngineeringObject,
    Revision,
    Text,
    TopologyRelation,
)

from . import v1_12
from .models import WireModel
from .registry import NoParameters
from .schema import portable_schema
from .v1_6 import ArtifactCommitParameters, WorkingExecutionData, WorkingPreviewData


class CommandRequestV1_13(v1_12.CommandRequestV1_12):
    contract_version: Literal["1.13"] = "1.13"


class CommandPreviewV1_13(v1_12.CommandPreviewV1_12):
    contract_version: Literal["1.13"] = "1.13"


class CommandReceiptV1_13(v1_12.CommandReceiptV1_12):
    contract_version: Literal["1.13"] = "1.13"


class CommandExecutionV1_13(v1_12.CommandExecutionV1_12):
    contract_version: Literal["1.13"] = "1.13"
    request: CommandRequestV1_13


class CommandResultV1_13(v1_12.CommandResultV1_12):
    contract_version: Literal["1.13"] = "1.13"
    preview: CommandPreviewV1_13 | None = None
    receipt: CommandReceiptV1_13 | None = None


class CommandDescriptorV1_13(v1_12.CommandDescriptorV1_12):
    contract_version: Literal["1.13"] = "1.13"


class OpticalParameters(WireModel):
    carrier_artifact_ref: UUID | None = None
    carrier_manifest_sha256: Digest | None = None
    carrier_structure_digest: Digest | None = None
    use_current: StrictBool = False
    optical_policy_ref: Text
    time_limit_seconds: StrictFloat = Field(default=30.0, gt=0, le=120, allow_inf_nan=False)

    @model_validator(mode="after")
    def exact_basis(self):
        supplied = (self.carrier_artifact_ref, self.carrier_manifest_sha256, self.carrier_structure_digest)
        if (self.use_current and any(v is not None for v in supplied)
                or not self.use_current and not all(v is not None for v in supplied)):
            raise ValueError("OPTICAL_EXACT_CARRIER_OR_CURRENT_REQUIRED")
        return self


class OpticalInstallParameters(ArtifactCommitParameters):
    solution_digest: Digest


class OpticalUndoParameters(WireModel):
    installation_execution_id: UUID
    reason: Text


class OpticalLayer(WireModel):
    solution_digest: Digest
    identity_map: dict[Text, UUID]
    objects: list[EngineeringObject]
    topology: list[TopologyRelation]


class OpticalSolutionData(WireModel):
    problem_digest: Digest
    devices: dict[Text, Text]
    cables: dict[Text, Text]
    cable_loads: dict[Text, StrictInt]
    total_cost: StrictFloat = Field(ge=0)
    optimality_scope: Literal["FINITE_FIXED_CARRIER_MODEL", "TIME_LIMIT_INCUMBENT", "VERIFIED_HEURISTIC_INCUMBENT"]
    lower_bound: StrictFloat | None = None
    relative_gap: StrictFloat | None = None


class OpticalResultData(WireModel):
    status: Literal["OPTIMAL", "FEASIBLE_LIMIT", "INFEASIBLE", "LIMITED", "ERROR", "LIMIT_EXCEEDED"]
    solution: OpticalSolutionData | None = None
    examined_states: StrictInt = 0
    missing_items: list[Text]
    g3_transfer_ready: Literal[False] = False
    construction_grade: Literal[False] = False


class OpticalPreviewData(WireModel):
    artifact_ref: UUID
    artifact_manifest_sha256: Digest
    optical_policy_ref: Text
    input_digest: Digest
    rules_digest: Digest
    result: OpticalResultData
    layer: OpticalLayer
    missing_items: list[Text]
    installation_supported: Literal[True] = True
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False
    local_regeneration: "OpticalRegenerationData | None" = None


class OpticalRegenerationData(WireModel):
    previous_source_digest: Digest
    current_source_digest: Digest
    changed_terminal_ids: list[Text]
    scope: Literal["DEMAND_ONLY_FIXED_CARRIER"]


class OpticalInstallPreviewData(WorkingPreviewData):
    actual_command_id: Literal["design.install_optical"]


class OpticalInstallData(WorkingExecutionData):
    artifact_ref: UUID
    solution_digest: Digest
    identity_map: dict[Text, UUID]
    installed_object_count: Revision
    installed_relation_count: Revision


class OpticalUndoPreviewData(WorkingPreviewData):
    actual_command_id: Literal["design.undo_optical_installation"]


class OpticalUndoData(WorkingExecutionData):
    installation_execution_id: UUID
    restored_installation_request_id: UUID | None


class OpticalCurrentData(WireModel):
    producer_kind: Literal["OPTICAL_FIXED_CARRIER"] = "OPTICAL_FIXED_CARRIER"
    installation_request_id: UUID | None = None
    installation_execution_id: UUID | None = None
    artifact_ref: UUID | None = None
    solution_digest: Digest | None = None
    identity_map: dict[Text, UUID] = Field(default_factory=dict)
    report_status: Literal["REQUIRED", "NOT_REQUESTED"]
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False


PARAMETER_MODELS = {
    **v1_12.PARAMETER_MODELS,
    "design.propose_optical": OpticalParameters,
    "design.install_optical": OpticalInstallParameters,
    "design.read_optical_current": NoParameters,
    "design.undo_optical_installation": OpticalUndoParameters,
}
READ_PAYLOADS = {**v1_12.READ_PAYLOADS, "design.read_optical_current": OpticalCurrentData}
PREVIEW_PAYLOADS = {
    **v1_12.PREVIEW_PAYLOADS,
    "design.propose_optical": OpticalPreviewData,
    "design.install_optical": OpticalInstallPreviewData,
    "design.undo_optical_installation": OpticalUndoPreviewData,
}
EXECUTION_PAYLOADS = {**v1_12.EXECUTION_PAYLOADS, "design.install_optical": OpticalInstallData,
                      "design.undo_optical_installation": OpticalUndoData}


def descriptors():
    rows = [CommandDescriptorV1_13.model_validate(r.to_record() | {"contract_version": "1.13"})
            for r in v1_12.descriptors()]
    for key, risk, exposure in [
        ("design.propose_optical", "PREVIEW", "PREVIEW"),
        ("design.install_optical", "WRITE", "NONE"),
        ("design.read_optical_current", "READ", "READ"),
        ("design.undo_optical_installation", "WRITE", "NONE"),
    ]:
        payload = READ_PAYLOADS[key] if risk == "READ" else PREVIEW_PAYLOADS[key]
        rows.append(CommandDescriptorV1_13(
            command_id=key, label_key="command." + key, risk=risk,
            agent_exposure=exposure, capability="design.optical_working_copy",
            requires_crs=risk != "READ",
            parameters_schema=portable_schema(PARAMETER_MODELS[key].model_json_schema()),
            result_data_schema=portable_schema(payload.model_json_schema()),
            **({"execution_data_schema": portable_schema(EXECUTION_PAYLOADS[key].model_json_schema())}
               if key in EXECUTION_PAYLOADS else {}),
        ))
    return rows
