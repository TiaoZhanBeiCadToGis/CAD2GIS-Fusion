"""Observed impact records, with hypothetical scope and unknown totals explicit."""

from typing import Literal
from uuid import UUID

from pydantic import StrictBool

from cad2gis.commands.models import ValidationSummary, WireModel
from cad2gis.scene.models import Digest, Revision, Text

from .issue_models import CapacityCheck


class CapacityImpact(WireModel):
    rule_id: Text
    resource_uuid: UUID
    before: CapacityCheck | None
    after: CapacityCheck | None


class DemandImpact(WireModel):
    rule_id: Text
    unit: Text
    before_known_demand: Revision
    after_known_demand: Revision
    delta: None = None
    scope: Literal["CONFIRMED_SUBGRAPH_LOWER_BOUND"] = "CONFIRMED_SUBGRAPH_LOWER_BOUND"
    missing_items: list[Text]


class CandidateInvalidation(WireModel):
    candidate_uuid: UUID
    status: Literal["STALE", "UNVERIFIABLE"]
    reason: Text


class ImpactReport(WireModel):
    before_fingerprint: Digest
    after_input_fingerprint: Digest
    assessed_after_fingerprint: Digest
    policy_fingerprint: Digest
    impact_fingerprint: Digest
    after_scope: Literal["PROPOSED_SCENARIO"] = "PROPOSED_SCENARIO"
    added_object_uuids: list[UUID]
    removed_object_uuids: list[UUID]
    changed_object_uuids: list[UUID]
    added_relation_uuids: list[UUID]
    removed_relation_uuids: list[UUID]
    changed_relation_uuids: list[UUID]
    stale_evidence_uuids: list[UUID]
    before_downstream_premise_uuids: list[UUID]
    after_downstream_premise_uuids: list[UUID]
    spatial_premise_uuids: list[UUID]
    capacity_changes: list[CapacityImpact]
    demand_impacts: list[DemandImpact]
    candidate_invalidations: list[CandidateInvalidation]
    unassessed_tables: list[Text]
    truncated: StrictBool
    missing_items: list[Text]
    validation: ValidationSummary
