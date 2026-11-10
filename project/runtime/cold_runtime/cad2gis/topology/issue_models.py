"""Explicit policy and diagnostic records; no implicit engineering constants."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from cad2gis.commands.models import ValidationSummary, WireModel
from cad2gis.scene.models import Digest, IssueRecord, Revision, Text

CheckStatus = Literal["PASS", "FAIL", "UNVERIFIABLE"]
IssueKind = Literal[
    "UNCONNECTED_PREMISE",
    "UNRESOLVED_SERVICE_RELATION",
    "UNMODELED_PREMISE_CANDIDATE",
    "ORPHAN_NODE",
    "ISOLATED_COMPONENT",
    "DANGLING_CABLE_ENDPOINT",
    "ZPM_UNCOVERED",
    "ZPM_OVERLAP",
    "ZPM_NO_ROOT",
    "CAPACITY_OVERLOAD",
    "MISSING_CARRIER_ROUTE",
    "INPUT_EVIDENCE_GAP",
]


class CapacityRule(WireModel):
    rule_id: Text
    resource_types: list[Text] = Field(min_length=1)
    consumer_types: list[Text] = Field(min_length=1)
    capacity_field: Text
    capacity_unit_field: Text
    demand_field: Text
    demand_unit_field: Text
    allocation_complete_field: Text
    unit: Text
    allocation_relation_types: list[Text] = Field(min_length=1)
    resource_end: Literal["from", "to"]

    @model_validator(mode="after")
    def unique(self):
        for values in (
            self.resource_types,
            self.consumer_types,
            self.allocation_relation_types,
        ):
            if len(set(values)) != len(values):
                raise ValueError("duplicate capacity rule item")
        if (
            len(
                {
                    self.capacity_field.casefold(),
                    self.capacity_unit_field.casefold(),
                    self.allocation_complete_field.casefold(),
                }
            )
            != 3
            or self.demand_field.casefold() == self.demand_unit_field.casefold()
        ):
            raise ValueError(
                "capacity values, units and completeness need distinct fields"
            )
        return self


class NetworkIssueRules(WireModel):
    version: Text
    provenance_ref: Text
    confirmed: StrictBool = False
    capacity_rules: list[CapacityRule] = Field(default_factory=list, max_length=32)
    zpm_enabled: StrictBool = False
    premise_types: list[Text] = Field(default_factory=lambda: ["IMB"])
    root_uuids: list[UUID] = Field(default_factory=list)
    legacy_issue_map: dict[Text, IssueKind] = Field(default_factory=dict)
    max_spatial_pairs: int = Field(default=50000, ge=1, le=200000, strict=True)

    @model_validator(mode="after")
    def unique(self):
        for values in (
            [x.rule_id for x in self.capacity_rules],
            self.premise_types,
            self.root_uuids,
        ):
            if len(set(values)) != len(values):
                raise ValueError("duplicate issue policy entry")
        return self

    def canonical_record(self):
        value = self.to_record()
        value["root_uuids"].sort()
        value["premise_types"].sort()
        value["capacity_rules"].sort(key=lambda x: x["rule_id"])
        for row in value["capacity_rules"]:
            for name in (
                "resource_types",
                "consumer_types",
                "allocation_relation_types",
            ):
                row[name].sort()
        return value


class CapacityCheck(WireModel):
    rule_id: Text
    resource_uuid: UUID
    unit: Text
    status: CheckStatus
    capacity: Revision | None
    allocated: Revision | None
    known_demand: Revision
    consumer_count: Revision
    allocatable_quantity: None = None
    evidence_uuids: list[UUID]
    relation_uuids: list[UUID]
    missing_items: list[Text]


class ZpmCheck(WireModel):
    object_uuid: UUID
    kind: Literal["PREMISE_COVERAGE", "ZONE_ROOT"]
    status: CheckStatus
    covering_zone_uuids: list[UUID] = Field(default_factory=list)
    root_uuids: list[UUID] = Field(default_factory=list)
    missing_items: list[Text] = Field(default_factory=list)


class IssueInventory(WireModel):
    network_fingerprint: Digest
    rules_fingerprint: Digest
    inventory_fingerprint: Digest
    issues: list[IssueRecord]
    capacity_checks: list[CapacityCheck]
    zpm_checks: list[ZpmCheck]
    missing_items: list[Text]
    validation: ValidationSummary
