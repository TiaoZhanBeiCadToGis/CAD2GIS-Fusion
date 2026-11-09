"""Explicit 2D design proposals, separate from confirmed installation geometry."""

from typing import Literal
from uuid import UUID

from pydantic import Field, StrictFloat, StrictInt, model_validator

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import ContextFeature, Digest, Geometry, Text

SPATIAL_PENDING = (
    'SPATIAL_DESIGN_PROPOSAL_REVIEW_REQUIRED',
    'INDOOR_2D_LENGTH_NOT_MEASURED_CABLE_LENGTH', 'INDOOR_SPATIAL_COST_NOT_MODELED',
    'INDOOR_INTERBUILDING_LAYOUT_NOT_JOINTLY_OPTIMIZED',
)


class IndoorSpatialRules(WireModel):
    provenance_ref: Text
    authority: Literal['RESEARCH_ASSUMPTION'] = 'RESEARCH_ASSUMPTION'
    step_m: StrictFloat = Field(gt=0, le=50)
    lateral_m: StrictFloat = Field(gt=0, le=50)
    half_width_m: StrictFloat = Field(gt=0, le=100)
    max_depth_m: StrictFloat = Field(gt=0, le=250)
    clearance_m: StrictFloat = Field(gt=0, le=10)
    scale_factors: list[StrictFloat] = Field(min_length=1, max_length=8)
    angle_step_degrees: StrictInt = Field(ge=15, le=90)
    default_bearing_degrees: StrictFloat = Field(ge=-180, le=180)

    @model_validator(mode='after')
    def bounded(self):
        if (180 % self.angle_step_degrees or len(set(self.scale_factors)) != len(self.scale_factors)
                or any(not 0.1 <= s <= 1.0 for s in self.scale_factors)):
            raise ValueError('ECHO_SPATIAL_SEARCH_RULE_INVALID')
        return self


class SpatialInputs(WireModel):
    project_uuid: UUID
    scene_uuid: UUID
    sample_kind: Literal['REAL', 'SYNTHETIC_TEST']
    project_crs: Text
    metric_crs: Text
    entry: Geometry
    approach: Geometry | None = None
    source_digests: dict[UUID, Digest]
    footprints: list[ContextFeature] = Field(default_factory=list, max_length=4096)
    other_building_points: dict[UUID, Geometry] = Field(default_factory=dict, max_length=256)
    obstacles: list[Geometry] = Field(default_factory=list, max_length=1024)


class SpatialCarrier(WireModel):
    segment_id: Text
    from_id: Text
    to_id: Text
    geometry: Geometry
    drawing_length_m: StrictFloat = Field(gt=0)
    service_units: StrictInt = Field(ge=1)


class SpatialFeed(WireModel):
    from_id: Text
    to_id: Text
    segments: list[Text]
    geometry: Geometry
    drawing_length_m: StrictFloat = Field(gt=0)
    service_units: StrictInt = Field(ge=1)


class SpatialLayout(WireModel):
    area: Geometry
    orientation_degrees: StrictFloat
    scale_factor: StrictFloat
    nodes: dict[Text, Geometry]
    carriers: list[SpatialCarrier] = Field(min_length=1, max_length=256)
    feeds: dict[Text, SpatialFeed]


class SpatialBuildingPlan(WireModel):
    building_uuid: UUID
    indoor_source_digest: Digest
    indoor_rules_digest: Digest
    inputs: SpatialInputs
    input_digest: Digest
    basis: Literal['NORMALIZED_FOOTPRINT_REFERENCE', 'ASSUMED_LOCAL_BUILDING_AREA']
    reference_uuid: UUID | None = None
    layouts: dict[Text, SpatialLayout]
    excluded_layouts: dict[Text, Text] = Field(default_factory=dict)
    missing_items: list[Text]
