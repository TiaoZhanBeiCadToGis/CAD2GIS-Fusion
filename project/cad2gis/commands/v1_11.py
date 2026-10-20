"""Additive current-copy installation and identity handoff contract."""

from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from cad2gis.scene.models import Digest, Text

from . import v1_10
from .models import WireModel
from .planning_models import NetworkPlanningData
from .registry import NoParameters
from .schema import portable_schema


class CommandRequestV1_11(v1_10.CommandRequestV1_10):
    contract_version: Literal["1.11"] = "1.11"


class CommandPreviewV1_11(v1_10.CommandPreviewV1_10):
    contract_version: Literal["1.11"] = "1.11"


class CommandReceiptV1_11(v1_10.CommandReceiptV1_10):
    contract_version: Literal["1.11"] = "1.11"


class CommandResultV1_11(v1_10.CommandResultV1_10):
    contract_version: Literal["1.11"] = "1.11"
    preview: CommandPreviewV1_11 | None = None
    receipt: CommandReceiptV1_11 | None = None


class CommandExecutionV1_11(v1_10.CommandExecutionV1_10):
    contract_version: Literal["1.11"] = "1.11"
    request: CommandRequestV1_11


class CommandDescriptorV1_11(v1_10.CommandDescriptorV1_10):
    contract_version: Literal["1.11"] = "1.11"


class InstallGenerationParameters(WireModel):
    generation_execution_id: UUID
    reason: Text


class NetworkPlanningParameters(WireModel):
    policy_ref: Text
    from_uuid: UUID | None = None
    to_uuid: UUID | None = None
    levels: list[Literal["L1", "L2", "L3"]] = Field(default_factory=list, max_length=3)
    timeout_seconds: float = Field(default=120, gt=0, le=1800, allow_inf_nan=False)

    @model_validator(mode="after")
    def bounded_request(self):
        if len(self.levels) != len(set(self.levels)):
            raise ValueError("planning levels must be unique")
        if set(self.levels) & {"L1", "L2"} and (
            self.from_uuid is None or self.to_uuid is None
        ):
            raise ValueError("geometric/path candidates require endpoints")
        if (self.from_uuid is None) != (self.to_uuid is None) or (
            self.from_uuid is not None and self.from_uuid == self.to_uuid
        ):
            raise ValueError("two distinct endpoints required")
        return self


class NetworkPlanningPreviewData(NetworkPlanningData):
    artifact_ref: UUID
    artifact_manifest_sha256: Digest


class IdentityLink(WireModel):
    previous_uuid: UUID
    current_uuid: UUID | None
    native_candidate_id: Text
    option_key: Text
    status: Literal["REBOUND", "REMOVED"]


class CurrentDesignData(WireModel):
    generation_execution_id: UUID | None
    installation_execution_id: UUID | None
    generation_digest: Digest | None
    identity_links: list[IdentityLink] = Field(max_length=10000)
    report_status: Literal["REQUIRED", "CURRENT", "NOT_REQUESTED"]
    requires_revalidation: bool
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False


class InstallPreviewData(v1_10.PlanningPreviewData):
    actual_command_id: Literal["design.install_generation"]


class InstallExecutionData(v1_10.v1_9.WorkingExecutionData):
    generation_execution_id: UUID
    identity_links: list[IdentityLink] = Field(max_length=10000)


PARAMETER_MODELS = {
    **v1_10.PARAMETER_MODELS,
    "design.install_generation": InstallGenerationParameters,
    "topology.propose_network": NetworkPlanningParameters,
    "design.read_current": NoParameters,
}
READ_PAYLOADS = {**v1_10.READ_PAYLOADS, "design.read_current": CurrentDesignData}
PREVIEW_PAYLOADS = {
    **v1_10.PREVIEW_PAYLOADS,
    "design.install_generation": InstallPreviewData,
    "topology.propose_network": NetworkPlanningPreviewData,
}
EXECUTION_PAYLOADS = {
    **v1_10.EXECUTION_PAYLOADS,
    "design.install_generation": InstallExecutionData,
}


def descriptors():
    rows = [
        CommandDescriptorV1_11.model_validate(
            x.to_record() | {"contract_version": "1.11"}
        )
        for x in v1_10.descriptors()
    ]
    rows.append(
        CommandDescriptorV1_11(
            command_id="design.install_generation",
            label_key="command.design.install_generation",
            risk="WRITE",
            agent_exposure="NONE",
            capability="design.current_copy",
            requires_crs=True,
            parameters_schema=portable_schema(
                InstallGenerationParameters.model_json_schema()
            ),
            result_data_schema=portable_schema(InstallPreviewData.model_json_schema()),
            execution_data_schema=portable_schema(
                InstallExecutionData.model_json_schema()
            ),
        )
    )
    rows.append(
        CommandDescriptorV1_11(
            command_id="topology.propose_network",
            label_key="command.topology.propose_network",
            risk="PREVIEW",
            agent_exposure="PREVIEW",
            capability="topology.planning_candidates",
            requires_crs=True,
            parameters_schema=portable_schema(
                NetworkPlanningParameters.model_json_schema()
            ),
            result_data_schema=portable_schema(
                NetworkPlanningPreviewData.model_json_schema()
            ),
        )
    )
    rows.append(
        CommandDescriptorV1_11(
            command_id="design.read_current",
            label_key="command.design.read_current",
            risk="READ",
            agent_exposure="READ",
            capability="design.current_copy",
            requires_crs=False,
            parameters_schema=portable_schema(
                PARAMETER_MODELS["design.read_current"].model_json_schema()
            ),
            result_data_schema=portable_schema(CurrentDesignData.model_json_schema()),
        )
    )
    return rows
