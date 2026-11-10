"""Trusted indoor research rules and source-bound non-geographic candidates."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, model_validator

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import Digest, EngineeringObject, Text

from .models import Cost
from .spatial_models import IndoorSpatialRules

INDOOR_PENDING = (
    'INDOOR_INSTALLATION_POSITIONS_UNCONFIRMED', 'INDOOR_ROUTE_GEOMETRY_UNCONFIRMED',
    'INDOOR_CONNECTION_MODE_ASSUMED', 'INDOOR_MIXED_SPECIFICATION_NOT_OPTIMIZED',
    'INDOOR_PHYSICAL_FIBRE_PORTS_UNALLOCATED', 'INDOOR_SPECIFICATIONS_UNCONFIRMED',
)


class IndoorSpecification(WireModel):
    spec_id: Text
    capacity: StrictInt = Field(ge=1, le=1000000)
    reserve: StrictInt = Field(ge=0)
    cost: Cost

    @model_validator(mode='after')
    def usable(self):
        if self.reserve >= self.capacity:
            raise ValueError('ECHO_INDOOR_RESERVE_INVALID')
        return self


class IndoorGroup(WireModel):
    group_id: Text
    label: Text
    units: StrictInt = Field(ge=0, le=1000000)


class IndoorObservation(WireModel):
    evidence_ref: Text
    confirmed: StrictBool = False
    confirmed_by: Text | None = None
    groups: list[IndoorGroup] = Field(min_length=1, max_length=128)

    @model_validator(mode='after')
    def evidence(self):
        if self.confirmed and self.confirmed_by is None:
            raise ValueError('ECHO_INDOOR_REVIEWER_REQUIRED')
        if len({g.group_id for g in self.groups}) != len(self.groups):
            raise ValueError('ECHO_INDOOR_DUPLICATE_GROUP')
        return self


class IndoorRules(WireModel):
    service_unit: Text
    provenance_ref: Text
    authority: Literal['RESEARCH_ASSUMPTION'] = 'RESEARCH_ASSUMPTION'
    specifications: list[IndoorSpecification] = Field(min_length=1, max_length=16)
    max_group_span: StrictInt = Field(ge=1, le=128)
    synthetic_group_policy: Literal['ENFORCE_SPAN', 'CAPACITY_ONLY'] = 'ENFORCE_SPAN'
    max_pbos: StrictInt = Field(ge=1, le=128)
    riser_capacity: StrictInt = Field(ge=1, le=1000000)
    connection_mode: Literal['PARALLEL', 'CHAIN']
    connection_cost: Cost
    observations: dict[UUID, IndoorObservation] = Field(default_factory=dict, max_length=128)
    spatial_layout: IndoorSpatialRules | None = None

    @model_validator(mode='after')
    def identities(self):
        if len({s.spec_id for s in self.specifications}) != len(self.specifications):
            raise ValueError('ECHO_INDOOR_DUPLICATE_SPECIFICATION')
        return self


class IndoorBox(WireModel):
    box_id: Text
    specification: Text
    capacity: StrictInt = Field(ge=1)
    reserve: StrictInt = Field(ge=0)
    allocations: dict[Text, StrictInt] = Field(min_length=1)


class IndoorConnection(WireModel):
    from_id: Text
    to_id: Text
    units: StrictInt = Field(ge=1)
    capacity: StrictInt = Field(ge=1)


class IndoorLayout(WireModel):
    specification: Text
    boxes: list[IndoorBox] = Field(min_length=1, max_length=128)
    connections: list[IndoorConnection] = Field(min_length=1, max_length=128)
    service_capacity: StrictInt = Field(ge=1)
    cost: Cost


class IndoorBuildingPlan(WireModel):
    building_uuid: UUID
    source_fact: EngineeringObject
    source_fact_digest: Digest
    rules_digest: Digest
    service_unit: Text
    total_units: StrictInt = Field(ge=1, le=1000000)
    groups: list[IndoorGroup] = Field(min_length=1, max_length=128)
    group_basis: Literal['RESEARCH_EQUAL_GROUPS', 'UNKNOWN_LEVEL', 'REGISTERED_OBSERVATION']
    group_evidence_ref: Text
    layouts: dict[Text, IndoorLayout] = Field(min_length=1, max_length=16)
    missing_items: list[Text]
