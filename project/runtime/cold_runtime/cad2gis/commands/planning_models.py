"""Portable G2 planning policy and data; imports no spatial algorithm."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, model_validator

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import Digest, Geometry, IssueRecord, Text
from cad2gis.topology.issue_models import CapacityCheck


class PlanningPolicy(WireModel):
    policy_ref: Text
    version: Text
    provenance_ref: Text
    confirmed: StrictBool
    tolerance_m: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    tolerance_evidence_uuid: UUID | None = None
    max_paths: StrictInt = Field(default=3, ge=1, le=5)
    max_expansions: StrictInt = Field(default=10000, ge=1, le=100000)
    max_facilities: StrictInt = Field(default=2000, ge=1, le=10000)
    max_frontier: StrictInt = Field(default=10000, ge=1, le=100000)
    max_hops: StrictInt = Field(default=128, ge=1, le=2000)
    l3_network_policy_ref: Text | None = None

    @model_validator(mode="after")
    def tolerance_pair(self):
        if (self.tolerance_m is None) != (self.tolerance_evidence_uuid is None):
            raise ValueError("project tolerance needs its evidence UUID")
        return self


class SharedCarrier(WireModel):
    corridor_uuid: UUID
    route_segment_uuid: UUID
    cable_uuids: list[UUID]
    evidence_uuids: list[UUID]


class NetworkPlanningCandidate(WireModel):
    candidate_uuid: UUID
    level: Literal["L1", "L2"]
    status: Literal["REVIEW_REQUIRED"] = "REVIEW_REQUIRED"
    from_uuid: UUID
    to_uuid: UUID
    route_segment_uuids: list[UUID] = Field(default_factory=list)
    geometry: Geometry
    before_geometry: Geometry | None = None
    length_m: float = Field(ge=0, allow_inf_nan=False)
    evidence_uuids: list[UUID]
    rule_version: Text


class NetworkPlanningData(WireModel):
    input_digest: Digest
    policy_digest: Digest
    shared_carriers: list[SharedCarrier]
    overlap_pending: list[list[UUID]]
    candidates: list[NetworkPlanningCandidate]
    missing_items: list[Text]
    search_truncated: bool = False
    l3_evidence_scope: Literal["CAPACITY_SERVICE_ROOT"] = "CAPACITY_SERVICE_ROOT"
    l3_evidence_status: Literal["PASS", "FAIL", "UNVERIFIABLE"] = "UNVERIFIABLE"
    l3_policy_digest: Digest | None = None
    l3_network_fingerprint: Digest | None = None
    l3_capacity_checks: list[CapacityCheck] = Field(default_factory=list)
    l3_issue_records: list[IssueRecord] = Field(default_factory=list)
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"
    construction_grade: Literal[False] = False
