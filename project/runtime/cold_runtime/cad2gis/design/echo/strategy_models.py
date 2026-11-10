"""Private strategy orchestration; the portable 1.12 contracts stay unchanged."""

from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue, StrictFloat, StrictInt, model_validator

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import Digest, Geometry, Text

from .models import EchoSolution
from .network import NetworkReview
from .projection import EchoProjection, EchoResearchPolicy

StrategyKey = Literal['ECONOMY', 'CONSTRUCTION', 'EXPANSION']


class StrategyRules(WireModel):
    provenance_ref: Text
    authority: Literal['RESEARCH_ASSUMPTION'] = 'RESEARCH_ASSUMPTION'
    branch_weight: StrictFloat = Field(default=4.0, gt=0, le=100, allow_inf_nan=False)
    reuse_factor: StrictFloat = Field(default=0.5, gt=0, le=1, allow_inf_nan=False)
    capacity_power: StrictFloat = Field(default=2.0, gt=0, le=4, allow_inf_nan=False)
    route_change_fraction: StrictFloat = Field(default=0.1, gt=0, le=1, allow_inf_nan=False)
    device_count_change: StrictInt = Field(default=2, ge=1, le=128)
    headroom_change_fraction: StrictFloat = Field(default=0.1, gt=0, le=1, allow_inf_nan=False)
    building_change_fraction: StrictFloat = Field(default=0.05, gt=0, le=1, allow_inf_nan=False)
    utilization_change: StrictFloat = Field(default=0.1, gt=0, le=1, allow_inf_nan=False)
    max_score_increase: StrictFloat = Field(default=0.25, ge=0, le=5, allow_inf_nan=False)
    geometry_tolerance_m: StrictFloat = Field(default=0.05, gt=0, le=1, allow_inf_nan=False)


class StrategyProfile(WireModel):
    key: StrategyKey
    label: Text
    policy: EchoResearchPolicy
    network: NetworkReview


class StrategyFamily(WireModel):
    base_policy: EchoResearchPolicy
    base_network: NetworkReview
    rules: StrategyRules
    profiles: dict[StrategyKey, StrategyProfile]


class StrategyCandidate(WireModel):
    profile: StrategyKey
    family_digest: Digest
    projection: EchoProjection
    solution: EchoSolution
    artifact_ref: UUID | None = None
    artifact_manifest_sha256: Digest | None = None

    @model_validator(mode='after')
    def artifact_pair(self):
        if (self.artifact_ref is None) != (self.artifact_manifest_sha256 is None):
            raise ValueError('ECHO_STRATEGY_ARTIFACT_PAIR_REQUIRED')
        return self


class StrategyMetrics(WireModel):
    profile: StrategyKey
    semantic_digest: Digest
    assigned_units: int
    pbo_count: int
    bpe_count: int
    usable_service_capacity: int
    model_spare_service_units: int
    new_route_m: float
    confirmed_reused_route_m: float
    reuse_coverage: Literal['UNKNOWN'] = 'UNKNOWN'
    peak_corridor_utilization: float
    common_research_score: float
    score_unit: Literal['COMMON_BASE_RESEARCH_SCORE'] = 'COMMON_BASE_RESEARCH_SCORE'
    preference_score: float
    actual_construction_cost: None = None
    road_crossings: None = None
    construction_difficulty: None = None
    trunk_geometry: Geometry | None
    metric_crs: Text
    building_configurations: dict[str, list[dict[str, JsonValue]]]
    missing_items: list[Text]


class StrategyComparison(WireModel):
    source_digest: Digest
    family_digest: Digest
    status: Literal['COMPLETE', 'SHORTFALL']
    requested_count: int
    accepted: list[StrategyKey]
    metrics: dict[StrategyKey, StrategyMetrics]
    rejected: dict[StrategyKey, list[Text]]
    differences: dict[str, dict[str, float | int | bool]]
    missing_items: list[Text]
