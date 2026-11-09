"""Additive ECHO research portfolio and exact-approved candidate transfer."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictFloat, StrictInt

from cad2gis.scene.models import Digest, EngineeringObject, Text, TopologyRelation

from . import v1_11
from .echo_models import EchoPortfolio
from .models import WireModel
from .schema import portable_schema
from .v1_6 import ArtifactCommitParameters, WorkingExecutionData, WorkingPreviewData


class CommandRequestV1_12(v1_11.CommandRequestV1_11):
    contract_version: Literal["1.12"] = "1.12"


class CommandPreviewV1_12(v1_11.CommandPreviewV1_11):
    contract_version: Literal["1.12"] = "1.12"


class CommandReceiptV1_12(v1_11.CommandReceiptV1_11):
    contract_version: Literal["1.12"] = "1.12"


class CommandExecutionV1_12(v1_11.CommandExecutionV1_11):
    contract_version: Literal["1.12"] = "1.12"
    request: CommandRequestV1_12


class CommandResultV1_12(v1_11.CommandResultV1_11):
    contract_version: Literal["1.12"] = "1.12"
    preview: CommandPreviewV1_12 | None = None
    receipt: CommandReceiptV1_12 | None = None


class CommandDescriptorV1_12(v1_11.CommandDescriptorV1_11):
    contract_version: Literal["1.12"] = "1.12"


class EchoParameters(WireModel):
    policy_ref: Text
    count: StrictInt = Field(default=3, ge=1, le=5)
    time_limit_seconds: StrictFloat = Field(
        default=30.0, gt=0, le=120, allow_inf_nan=False
    )


class EchoTransferParameters(ArtifactCommitParameters):
    structure_digest: Digest


class EchoLayer(WireModel):
    structure_digest: Digest
    objects: list[EngineeringObject]
    topology: list[TopologyRelation]


class EchoPreviewData(WireModel):
    artifact_ref: UUID
    artifact_manifest_sha256: Digest
    policy_ref: Text
    policy_digest: Digest
    input_digest: Digest
    portfolio: EchoPortfolio
    layers: list[EchoLayer]
    demand_count: StrictInt
    service_units: StrictInt
    service_unit: Text
    zero_demand_count: StrictInt
    missing_items: list[Text]
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False


class EchoTransferPreviewData(WorkingPreviewData):
    actual_command_id: Literal["design.transfer_echo"]


class EchoTransferData(WorkingExecutionData):
    artifact_ref: UUID
    structure_digest: Digest
    transferred_object_count: StrictInt
    transferred_relation_count: StrictInt


PARAMETER_MODELS = {
    **v1_11.PARAMETER_MODELS,
    "design.propose_echo": EchoParameters,
    "design.transfer_echo": EchoTransferParameters,
}
READ_PAYLOADS = {**v1_11.READ_PAYLOADS}
PREVIEW_PAYLOADS = {
    **v1_11.PREVIEW_PAYLOADS,
    "design.propose_echo": EchoPreviewData,
    "design.transfer_echo": EchoTransferPreviewData,
}
EXECUTION_PAYLOADS = {
    **v1_11.EXECUTION_PAYLOADS,
    "design.transfer_echo": EchoTransferData,
}


def descriptors():
    rows = [
        CommandDescriptorV1_12.model_validate(
            x.to_record() | {"contract_version": "1.12"}
        )
        for x in v1_11.descriptors()
    ]
    for key, risk, exposure in [
        ("design.propose_echo", "PREVIEW", "PREVIEW"),
        ("design.transfer_echo", "WRITE", "NONE"),
    ]:
        rows.append(
            CommandDescriptorV1_12(
                command_id=key,
                label_key="command." + key,
                risk=risk,
                agent_exposure=exposure,
                capability="design.echo_research",
                requires_crs=True,
                parameters_schema=portable_schema(
                    PARAMETER_MODELS[key].model_json_schema()
                ),
                result_data_schema=portable_schema(
                    PREVIEW_PAYLOADS[key].model_json_schema()
                ),
                **(
                    {
                        "execution_data_schema": portable_schema(
                            EXECUTION_PAYLOADS[key].model_json_schema()
                        )
                    }
                    if key in EXECUTION_PAYLOADS
                    else {}
                ),
            )
        )
    return rows
