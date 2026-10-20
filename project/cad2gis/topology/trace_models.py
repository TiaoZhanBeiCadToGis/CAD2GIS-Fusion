"""Shared UUID trace intent/results with explicit scope and partial boundaries."""

from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field, StrictBool, model_validator

from cad2gis.commands.models import WireModel
from cad2gis.commands.v1_1 import FibreTraceData, TraceMember
from cad2gis.scene.models import Digest, EngineeringObject, EvidenceRecord, Text

TraceLevel = Literal["OBJECT", "NETWORK", "FIBRE", "EVIDENCE"]
TraceDirection = Literal[
    "BOTH", "UPSTREAM", "DOWNSTREAM", "TO_ROOT", "TO_PREMISE", "TO_BREAK"
]


def trace_schema(schema):
    schema["allOf"] = [
        {
            "if": {"properties": {"level": {"enum": ["OBJECT", "EVIDENCE"]}}},
            "then": {"properties": {"direction": {"const": "BOTH"}}},
        },
        {
            "if": {"properties": {"level": {"const": "FIBRE"}}},
            "then": {
                "properties": {
                    "direction": {"enum": ["UPSTREAM", "DOWNSTREAM", "BOTH"]}
                }
            },
        },
    ]


class TraceOptions(WireModel):
    model_config = ConfigDict(json_schema_extra=trace_schema)
    start_uuid: UUID
    level: TraceLevel = "OBJECT"
    direction: TraceDirection = "BOTH"
    max_nodes: int = Field(default=10000, ge=1, le=100000, strict=True)

    @model_validator(mode="after")
    def valid_direction(self):
        if (
            self.level in {"OBJECT", "EVIDENCE"}
            and self.direction != "BOTH"
            or self.level == "FIBRE"
            and self.direction not in {"UPSTREAM", "DOWNSTREAM", "BOTH"}
        ):
            raise ValueError("direction is not supported by trace level")
        return self


class TraceStop(WireModel):
    at_uuid: UUID
    relation_uuid: UUID | None = None
    reason: Text


class TraceReport(WireModel):
    source_fingerprint: Digest
    network_fingerprint: Digest
    native_context_fingerprint: Digest | None = None
    trace_fingerprint: Digest
    algorithm_version: Literal["network-trace/1.0"] = "network-trace/1.0"
    start_uuid: UUID
    level: TraceLevel
    direction: TraceDirection
    status: Literal["PASS", "FAIL", "UNVERIFIABLE"]
    coverage: Literal[
        "OBJECT_RECORD",
        "CONFIRMED_SUBGRAPH_ONLY",
        "SOURCE_EVIDENCE_RECORDS",
        "NATIVE_FIBRE_QUERY",
    ]
    object_uuids: list[UUID]
    relation_uuids: list[UUID]
    evidence_uuids: list[UUID]
    members: list[TraceMember]
    target_uuids: list[UUID]
    path_to_target: list[UUID]
    object_details: EngineeringObject | None = None
    evidence_records: list[EvidenceRecord]
    fibre_trace: FibreTraceData | None = None
    stops: list[TraceStop]
    truncated: StrictBool
    missing_items: list[Text]
