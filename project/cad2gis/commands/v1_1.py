"""Opt-in READ contract 1.1. Frozen G0 1.0 models/assets are untouched."""

from typing import Literal
from uuid import UUID

from pydantic import (
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictInt,
    StrictStr,
    model_validator,
)

from cad2gis.scene.models import (
    EngineeringObject,
    EvidenceRecord,
    Geometry,
    IssueRecord,
    Text,
    TopologyRelation,
)

from .models import (
    CommandDescriptor,
    CommandExecution,
    CommandRequest,
    CommandResult,
    WireModel,
    _result_schema,
)
from .payloads import READ_PAYLOADS as LEGACY_PAYLOADS
from .payloads import CandidateSummary, IssueListData
from .registry import PARAMETER_MODELS as LEGACY_PARAMETERS
from .registry import PageParameters
from .registry import descriptors as legacy_descriptors
from .schema import portable_schema


class CommandRequestV1_1(CommandRequest):
    contract_version: Literal["1.1"] = "1.1"


def _read_result_schema(schema):
    _result_schema(schema)
    schema["allOf"].append(
        {
            "if": {"properties": {"status": {"const": "SUCCEEDED"}}},
            "then": {
                "required": ["sample_kind", "input_role"],
                "properties": {
                    "sample_kind": {"type": "string"},
                    "input_role": {"type": "string"},
                },
            },
        }
    )


class CommandResultV1_1(CommandResult):
    model_config = ConfigDict(json_schema_extra=_read_result_schema)
    contract_version: Literal["1.1"] = "1.1"
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"] | None = None
    input_role: Text | None = None

    @model_validator(mode="after")
    def source_classification(self):
        if self.status == "SUCCEEDED" and (
            self.sample_kind is None or self.input_role is None
        ):
            raise ValueError("successful 1.1 read requires source classification")
        return self


class CommandDescriptorV1_1(CommandDescriptor):
    contract_version: Literal["1.1"] = "1.1"


class CommandExecutionV1_1(CommandExecution):
    contract_version: Literal["1.1"] = "1.1"
    request: CommandRequestV1_1


class PartialCandidateMetrics(WireModel):
    new_length_m: float | None = Field(default=None, ge=0)
    reuse_length_m: float | None = Field(default=None, ge=0)


class RichCandidateSummary(CandidateSummary):
    metrics: PartialCandidateMetrics
    missing_items: list[Text] = Field(default_factory=list)
    native_scorecard: dict[StrictStr, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def missing_measurements(self):
        if (
            self.metrics.new_length_m is None or self.metrics.reuse_length_m is None
        ) and not self.missing_items:
            raise ValueError("unknown metrics require a missing-item explanation")
        return self


class RichCandidateListData(WireModel):
    candidates: list[RichCandidateSummary]
    algorithm_status: Literal["REAL"]


class NativeEntityRef(WireModel):
    kind: Text
    locator: Text
    object_type: Text
    fw_uuid: UUID


class NativeTopologyData(WireModel):
    dataset_record: dict[StrictStr, JsonValue]
    quality_records: list[dict[StrictStr, JsonValue]]
    entities: list[NativeEntityRef]


class ObjectParameters(WireModel):
    object_uuid: UUID


class CableParameters(WireModel):
    cable_uuid: UUID


class EvidenceParameters(WireModel):
    evidence_uuid: UUID


class RelationParameters(WireModel):
    relation_uuid: UUID


class FibreTraceParameters(WireModel):
    fibre_uuid: UUID
    direction: Literal["UPSTREAM", "DOWNSTREAM", "BOTH"] = "BOTH"


class QualityParameters(PageParameters):
    severity: Literal["INFO", "WARNING", "ERROR", "BLOCKER"] | None = None
    code: Text | None = None
    object_kind: Text | None = None
    pm_code: Text | None = None
    blocks_design: StrictBool | None = None


class ObjectDetailsData(WireModel):
    object: EngineeringObject
    relations: list[TopologyRelation]
    evidence: list[EvidenceRecord]
    issues: list[IssueRecord]


class EvidenceData(WireModel):
    evidence: EvidenceRecord
    linked_object_uuids: list[UUID]


class RelationData(WireModel):
    relation: TopologyRelation
    evidence: list[EvidenceRecord]
    issues: list[IssueRecord]


class FibreCell(WireModel):
    fw_uuid: UUID
    global_no: StrictInt | None
    fibre_no: StrictInt
    service_state: Text
    connection_state: Text
    certainty: Text
    available_for_design: StrictBool


class FibreTube(WireModel):
    tube_no: StrictInt
    fibres: list[FibreCell]


class FibreMatrixData(WireModel):
    cable_uuid: UUID
    capacity: StrictInt | None
    tubes: list[FibreTube]


class TraceMember(WireModel):
    kind: Text
    fw_uuid: UUID


class FibreTraceData(WireModel):
    fibre_uuid: UUID
    direction: Literal["UPSTREAM", "DOWNSTREAM", "BOTH"]
    status: Literal["PASS", "FAIL", "UNVERIFIABLE"]
    native_route_status: Literal["COMPLETE", "PARTIAL", "AMBIGUOUS", "CONFLICT"]
    stop_reason: Text | None
    members: list[TraceMember]
    evidence_uuids: list[UUID]
    inferred_connections: list[UUID]


class ServiceLedger(WireModel):
    in_service_count: StrictInt
    reserved_count: StrictInt
    available_confirmed_count: StrictInt
    not_applicable_count: StrictInt
    unknown_count: StrictInt | None
    coverage_ratio: float | None


class ConnectionLedger(WireModel):
    unconnected_count: StrictInt
    passage_count: StrictInt
    spliced_count: StrictInt
    terminated_count: StrictInt
    stored_count: StrictInt
    unknown_count: StrictInt | None
    coverage_ratio: float | None


class CapacityLedger(WireModel):
    capacity: StrictInt | None
    service: ServiceLedger
    connection: ConnectionLedger
    design_eligible: StrictBool
    issue_codes: list[Text]


class CapacitySummary(WireModel):
    capacity: StrictInt | None
    used_count: StrictInt | None
    available_confirmed_count: StrictInt | None
    reserved_count: StrictInt
    connected_count: StrictInt
    unknown_count: StrictInt | None
    design_eligible: StrictBool
    issue_codes: list[Text]


class CapacityData(WireModel):
    cable_uuid: UUID
    ledger: CapacityLedger
    summary: CapacitySummary


class CorridorMember(WireModel):
    cable_uuid: UUID
    start_measure: float | None = None
    end_measure: float | None = None
    direction: Text | None = None


class CorridorSegment(WireModel):
    fw_uuid: UUID
    geometry: Geometry | None
    length_m: float | None = Field(ge=0)
    legacy_length: float | None
    derivation: Text
    status: Text
    carrier_confirmed: StrictBool
    members: list[CorridorMember]


class CorridorData(WireModel):
    cable_uuid: UUID
    corridor_uuid: UUID | None
    cable_uuids: list[UUID]
    segments: list[CorridorSegment]
    missing_items: list[Text]


TOPOLOGY_PARAMETERS = {
    "object.details": ObjectParameters,
    "fibre.inspect": CableParameters,
    "fibre.trace": FibreTraceParameters,
    "corridor.inspect": CableParameters,
    "capacity.inspect": CableParameters,
    "evidence.inspect": EvidenceParameters,
    "relation.inspect": RelationParameters,
    "topology.issues": QualityParameters,
}
PARAMETER_MODELS = {**LEGACY_PARAMETERS, **TOPOLOGY_PARAMETERS}
READ_PAYLOADS = {
    **LEGACY_PAYLOADS,
    "design.compare_candidates": RichCandidateListData,
    "object.details": ObjectDetailsData,
    "fibre.inspect": FibreMatrixData,
    "fibre.trace": FibreTraceData,
    "corridor.inspect": CorridorData,
    "capacity.inspect": CapacityData,
    "evidence.inspect": EvidenceData,
    "relation.inspect": RelationData,
    "topology.issues": IssueListData,
}


def descriptors():
    results = []
    for descriptor in legacy_descriptors():
        record = descriptor.to_record()
        record["contract_version"] = "1.1"
        if descriptor.command_id in READ_PAYLOADS:
            record["result_data_schema"] = portable_schema(
                READ_PAYLOADS[descriptor.command_id].model_json_schema()
            )
        results.append(CommandDescriptorV1_1.model_validate(record))
    for key, model in TOPOLOGY_PARAMETERS.items():
        results.append(
            CommandDescriptorV1_1(
                command_id=key,
                label_key=f"command.{key}",
                risk="READ",
                agent_exposure="READ",
                capability="topology.read",
                parameters_schema=portable_schema(model.model_json_schema()),
                result_data_schema=portable_schema(
                    READ_PAYLOADS[key].model_json_schema()
                ),
            )
        )
    return results
