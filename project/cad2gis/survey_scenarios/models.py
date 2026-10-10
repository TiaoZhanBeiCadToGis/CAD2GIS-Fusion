from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

import geopandas as gpd


class FactStatus(str, Enum):
    SOURCE = "SOURCE"
    HUMAN_CONFIRMED = "HUMAN_CONFIRMED"
    DERIVED = "DERIVED"
    SYNTHETIC = "SYNTHETIC"
    UNRESOLVED = "UNRESOLVED"


class LayerAction(str, Enum):
    COPY_SURVEY = "COPY_SURVEY"
    EMPTY_SURVEY_SCHEMA = "EMPTY_SURVEY_SCHEMA"


class FieldAction(str, Enum):
    KEEP = "KEEP"
    MASK_NULL = "MASK_NULL"


class ScenarioVariant(str, Enum):
    MINIMAL = "MINIMAL"
    REUSE = "REUSE"
    CONFLICT = "CONFLICT"


class PremiseModel(str, Enum):
    BUILDING_ACCESS = "BUILDING_ACCESS"
    HOMEPASS_FAT = "HOMEPASS_FAT"


class PublicLayerAction(str, Enum):
    COPY_SOURCE = "COPY_SOURCE"
    EMPTY_SCHEMA = "EMPTY_SCHEMA"
    SYNTHESIZE_RESOURCE = "SYNTHESIZE_RESOURCE"
    FILTER_SOURCE = "FILTER_SOURCE"


@dataclass(frozen=True)
class FieldRule:
    action: FieldAction
    status: FactStatus
    reason: str


@dataclass(frozen=True)
class DemandRule:
    residential_field: str
    business_field: str
    total_field: str
    expected_residential: int
    expected_business: int
    expected_total: int


@dataclass(frozen=True)
class CapacityRule:
    layer: str
    capacity_field: str
    allocation_fields: tuple[str, ...]


@dataclass(frozen=True)
class DemandSynthesisRule:
    strategy: str
    residential_tiers: tuple[int, ...]
    commercial_every: int
    floors_divisor: int
    access_mode: str


@dataclass(frozen=True)
class SurveyRegisterRule:
    strategy: str
    fixed_fields: Mapping[str, str]
    applicable_fields: tuple[str, ...]
    unresolved_fields: tuple[str, ...]
    not_applicable_fields: tuple[str, ...]
    frontage_labels: tuple[str, ...]
    district_labels: tuple[str, ...]
    footprint_field: str


@dataclass(frozen=True)
class ResourceSynthesisRule:
    strategy: str
    accepted_statuses: tuple[str, ...]
    anchor_count: int
    spacing_m: float


@dataclass(frozen=True)
class DegradationRule:
    nullable_fields: tuple[str, ...]
    missing_fraction: float
    shift_fraction: float
    max_shift_m: float
    conflict_fields: tuple[str, ...]


@dataclass(frozen=True)
class SynthesisOutputRule:
    project_title: str


@dataclass(frozen=True)
class SurveySynthesisPolicy:
    schema_version: str
    policy_version: str
    scenario_id: str
    profile_id: str
    variant: ScenarioVariant
    premise_model: PremiseModel
    random_seed: int
    expected_full_counts: Mapping[str, int]
    public_layer_actions: Mapping[str, PublicLayerAction]
    masked_fields: tuple[str, ...]
    demand: DemandSynthesisRule
    resources: ResourceSynthesisRule | None
    degradation: DegradationRule | None
    output: SynthesisOutputRule
    survey_register: SurveyRegisterRule | None = None
    allowed_duplicate_code_layers: tuple[str, ...] = ()


@dataclass(frozen=True)
class FullDesignSource:
    source_name: str
    layers: Mapping[str, gpd.GeoDataFrame]
    counts: Mapping[str, int]
    crs: str
    sha256: str
    semantic_digest: str


@dataclass(frozen=True)
class SurveyScenarioPolicy:
    schema_version: str
    policy_version: str
    scenario_id: str
    profile_id: str
    business_layers: tuple[str, ...]
    random_seed: int
    expected_survey_counts: Mapping[str, int]
    expected_full_counts: Mapping[str, int]
    layer_actions: Mapping[str, LayerAction]
    field_rules: Mapping[str, FieldRule]
    demand_rule: DemandRule
    capacity_rules: tuple[CapacityRule, ...]


@dataclass(frozen=True)
class EvidenceRecord:
    layer: str
    object_code: str
    field: str
    status: FactStatus
    source_ref: str
    rule_id: str
    visibility: str


@dataclass(frozen=True)
class ObjectCorrespondence:
    layer: str
    public_code: str
    truth_code: str
    match_basis: str


@dataclass(frozen=True)
class TransformationRecord:
    layer: str
    object_code: str
    operation: str
    rule_id: str
    parameters: tuple[tuple[str, object], ...] = ()


@dataclass(frozen=True)
class ProjectedSurveyScenario:
    scenario_id: str
    profile_id: str
    random_seed: int
    public_layers: Mapping[str, gpd.GeoDataFrame]
    hidden_layers: Mapping[str, gpd.GeoDataFrame]
    evidence: tuple[EvidenceRecord, ...]
    correspondences: tuple[ObjectCorrespondence, ...]
    masked_fields: tuple[str, ...]
    source_fingerprints: Mapping[str, str]
    semantic_digest: str
    transformations: tuple[TransformationRecord, ...] = ()


class ScenarioError(RuntimeError):
    def __init__(self, code: str, message: str, *, context: Mapping[str, object] | None = None):
        super().__init__(message)
        self.code = code
        self.context = dict(context or {})


__all__ = [
    "CapacityRule",
    "DegradationRule",
    "DemandRule",
    "DemandSynthesisRule",
    "EvidenceRecord",
    "FactStatus",
    "FieldAction",
    "FieldRule",
    "FullDesignSource",
    "LayerAction",
    "ObjectCorrespondence",
    "PremiseModel",
    "ProjectedSurveyScenario",
    "PublicLayerAction",
    "ResourceSynthesisRule",
    "ScenarioError",
    "ScenarioVariant",
    "SurveyRegisterRule",
    "SurveyScenarioPolicy",
    "SurveySynthesisPolicy",
    "SynthesisOutputRule",
    "TransformationRecord",
]
