from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum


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


class ScenarioError(RuntimeError):
    def __init__(self, code: str, message: str, *, context: Mapping[str, object] | None = None):
        super().__init__(message)
        self.code = code
        self.context = dict(context or {})


__all__ = [
    "CapacityRule",
    "DemandRule",
    "FactStatus",
    "FieldAction",
    "FieldRule",
    "LayerAction",
    "ScenarioError",
    "SurveyScenarioPolicy",
]
