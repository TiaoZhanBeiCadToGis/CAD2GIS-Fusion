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


class ScenarioError(RuntimeError):
    def __init__(self, code: str, message: str, *, context: Mapping[str, object] | None = None):
        super().__init__(message)
        self.code = code
        self.context = dict(context or {})


__all__ = [
    "CapacityRule",
    "DemandRule",
    "EvidenceRecord",
    "FactStatus",
    "FieldAction",
    "FieldRule",
    "LayerAction",
    "ObjectCorrespondence",
    "ProjectedSurveyScenario",
    "ScenarioError",
    "SurveyScenarioPolicy",
]
