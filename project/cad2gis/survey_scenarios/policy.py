from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, TypeVar

import yaml

from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import (
    CapacityRule,
    DemandRule,
    FactStatus,
    FieldAction,
    FieldRule,
    LayerAction,
    ScenarioError,
    SurveyScenarioPolicy,
)


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False):
    loader.flatten_mapping(node)
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)

_TOP_LEVEL_KEYS = {
    "schema_version",
    "policy_version",
    "scenario_id",
    "profile_id",
    "business_layers",
    "random_seed",
    "expected_survey_counts",
    "expected_full_counts",
    "layer_actions",
    "field_rules",
    "demand_rule",
    "capacity_rules",
}
_FIELD_RULE_KEYS = {"action", "status", "reason"}
_DEMAND_RULE_KEYS = {
    "residential_field",
    "business_field",
    "total_field",
    "expected_residential",
    "expected_business",
    "expected_total",
}
_CAPACITY_RULE_KEYS = {"layer", "capacity_field", "allocation_fields"}


def _error(code: str, message: str, **context: object) -> ScenarioError:
    return ScenarioError(code, message, context=context)


def _mapping(value: object, location: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _error("POLICY_VALUE_INVALID", f"{location} must be a mapping", location=location)
    return value


def _strict_keys(value: Mapping[str, Any], expected: set[str], location: str) -> None:
    actual = set(value)
    unknown = sorted(actual - expected)
    missing = sorted(expected - actual)
    if unknown:
        raise _error("POLICY_UNKNOWN_KEY", f"unknown key in {location}", location=location, keys=unknown)
    if missing:
        raise _error("POLICY_VALUE_INVALID", f"missing key in {location}", location=location, keys=missing)


def _text(value: object, location: str) -> str:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise _error("POLICY_VALUE_INVALID", f"{location} must be text", location=location)
    text = str(value).strip()
    if not text:
        raise _error("POLICY_VALUE_INVALID", f"{location} cannot be empty", location=location)
    return text


def _integer(value: object, location: str, *, seed: bool = False) -> int:
    code = "POLICY_SEED_INVALID" if seed else "POLICY_VALUE_INVALID"
    if not isinstance(value, int) or isinstance(value, bool):
        raise _error(code, f"{location} must be an integer", location=location, value=value)
    if value < 0:
        raise _error(code, f"{location} cannot be negative", location=location, value=value)
    return value


def _layer_mapping(value: object, location: str) -> Mapping[str, Any]:
    result = _mapping(value, location)
    if set(result) != set(BUSINESS_LAYERS):
        raise _error(
            "POLICY_LAYER_SET_INVALID",
            f"{location} must declare the exact eight business layers",
            location=location,
            expected=list(BUSINESS_LAYERS),
            actual=sorted(str(key) for key in result),
        )
    return result


E = TypeVar("E")


def _enum(enum_type: type[E], value: object, location: str) -> E:
    try:
        return enum_type(value)  # type: ignore[call-arg]
    except (TypeError, ValueError) as exc:
        raise _error("POLICY_VALUE_INVALID", f"invalid value for {location}", location=location, value=value) from exc


def load_survey_scenario_policy(path: Path) -> SurveyScenarioPolicy:
    source = Path(path)
    try:
        payload = yaml.load(source.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except yaml.constructor.ConstructorError as exc:
        raise _error("POLICY_DUPLICATE_KEY", "policy contains a duplicate YAML key", path=str(source)) from exc
    except yaml.YAMLError as exc:
        raise _error("POLICY_VALUE_INVALID", "policy is not valid YAML", path=str(source)) from exc

    root = _mapping(payload, "policy")
    _strict_keys(root, _TOP_LEVEL_KEYS, "policy")

    raw_layers = root["business_layers"]
    if not isinstance(raw_layers, list) or tuple(raw_layers) != BUSINESS_LAYERS:
        raise _error(
            "POLICY_LAYER_SET_INVALID",
            "business_layers must match the canonical ordered layer set",
            expected=list(BUSINESS_LAYERS),
            actual=raw_layers,
        )

    survey_counts = _layer_mapping(root["expected_survey_counts"], "expected_survey_counts")
    full_counts = _layer_mapping(root["expected_full_counts"], "expected_full_counts")
    raw_actions = _layer_mapping(root["layer_actions"], "layer_actions")

    field_rules: dict[str, FieldRule] = {}
    for field_ref, raw_rule in _mapping(root["field_rules"], "field_rules").items():
        rule = _mapping(raw_rule, f"field_rules.{field_ref}")
        _strict_keys(rule, _FIELD_RULE_KEYS, f"field_rules.{field_ref}")
        field_rules[str(field_ref)] = FieldRule(
            action=_enum(FieldAction, rule["action"], f"field_rules.{field_ref}.action"),
            status=_enum(FactStatus, rule["status"], f"field_rules.{field_ref}.status"),
            reason=_text(rule["reason"], f"field_rules.{field_ref}.reason"),
        )

    raw_demand = _mapping(root["demand_rule"], "demand_rule")
    _strict_keys(raw_demand, _DEMAND_RULE_KEYS, "demand_rule")
    demand_rule = DemandRule(
        residential_field=_text(raw_demand["residential_field"], "demand_rule.residential_field"),
        business_field=_text(raw_demand["business_field"], "demand_rule.business_field"),
        total_field=_text(raw_demand["total_field"], "demand_rule.total_field"),
        expected_residential=_integer(raw_demand["expected_residential"], "demand_rule.expected_residential"),
        expected_business=_integer(raw_demand["expected_business"], "demand_rule.expected_business"),
        expected_total=_integer(raw_demand["expected_total"], "demand_rule.expected_total"),
    )

    raw_capacity_rules = root["capacity_rules"]
    if not isinstance(raw_capacity_rules, list):
        raise _error("POLICY_VALUE_INVALID", "capacity_rules must be a list", location="capacity_rules")
    capacity_rules: list[CapacityRule] = []
    for index, raw_rule in enumerate(raw_capacity_rules):
        location = f"capacity_rules[{index}]"
        rule = _mapping(raw_rule, location)
        _strict_keys(rule, _CAPACITY_RULE_KEYS, location)
        allocations = rule["allocation_fields"]
        if not isinstance(allocations, list) or not all(isinstance(item, str) and item for item in allocations):
            raise _error("POLICY_VALUE_INVALID", f"{location}.allocation_fields must be text items", location=location)
        layer = _text(rule["layer"], f"{location}.layer")
        if layer not in BUSINESS_LAYERS:
            raise _error("POLICY_LAYER_SET_INVALID", f"unknown layer in {location}", layer=layer)
        capacity_rules.append(
            CapacityRule(
                layer=layer,
                capacity_field=_text(rule["capacity_field"], f"{location}.capacity_field"),
                allocation_fields=tuple(allocations),
            )
        )

    return SurveyScenarioPolicy(
        schema_version=_text(root["schema_version"], "schema_version"),
        policy_version=_text(root["policy_version"], "policy_version"),
        scenario_id=_text(root["scenario_id"], "scenario_id"),
        profile_id=_text(root["profile_id"], "profile_id"),
        business_layers=tuple(raw_layers),
        random_seed=_integer(root["random_seed"], "random_seed", seed=True),
        expected_survey_counts=MappingProxyType(
            {layer: _integer(survey_counts[layer], f"expected_survey_counts.{layer}") for layer in BUSINESS_LAYERS}
        ),
        expected_full_counts=MappingProxyType(
            {layer: _integer(full_counts[layer], f"expected_full_counts.{layer}") for layer in BUSINESS_LAYERS}
        ),
        layer_actions=MappingProxyType(
            {layer: _enum(LayerAction, raw_actions[layer], f"layer_actions.{layer}") for layer in BUSINESS_LAYERS}
        ),
        field_rules=MappingProxyType(field_rules),
        demand_rule=demand_rule,
        capacity_rules=tuple(capacity_rules),
    )


__all__ = ["load_survey_scenario_policy"]
