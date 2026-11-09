from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, TypeVar

import yaml
from scripts.freeze_design_input import BUSINESS_LAYERS

from .models import (
    DegradationRule,
    DemandSynthesisRule,
    PremiseModel,
    PublicLayerAction,
    ResourceSynthesisRule,
    ScenarioError,
    ScenarioVariant,
    SurveyRegisterRule,
    SurveySynthesisPolicy,
    SynthesisOutputRule,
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

_TOP_KEYS = {
    "schema_version",
    "policy_version",
    "scenario_id",
    "profile_id",
    "variant",
    "premise_model",
    "random_seed",
    "expected_full_counts",
    "public_layer_actions",
    "masked_fields",
    "demand",
    "survey_register",
    "resources",
    "degradation",
    "output",
    "allowed_duplicate_code_layers",
}
_OPTIONAL_TOP_KEYS = {"allowed_duplicate_code_layers"}
_DEMAND_KEYS = {
    "strategy",
    "residential_tiers",
    "commercial_every",
    "floors_divisor",
    "access_mode",
}
_SURVEY_REGISTER_KEYS = {
    "strategy",
    "fixed_fields",
    "applicable_fields",
    "unresolved_fields",
    "not_applicable_fields",
    "frontage_labels",
    "district_labels",
    "footprint_field",
}
_RESOURCE_KEYS = {"strategy", "accepted_statuses", "anchor_count", "spacing_m"}
_DEGRADATION_KEYS = {
    "nullable_fields",
    "missing_fraction",
    "shift_fraction",
    "max_shift_m",
    "conflict_fields",
}
_OUTPUT_KEYS = {"project_title"}


def _error(code: str, message: str, **context: object) -> ScenarioError:
    return ScenarioError(code, message, context=context)


def _mapping(value: object, location: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _error("SYNTHESIS_POLICY_VALUE_INVALID", f"{location} must be a mapping", location=location)
    return value


def _strict_keys(
    value: Mapping[str, Any],
    expected: set[str],
    location: str,
    *,
    optional: set[str] | None = None,
) -> None:
    unknown = sorted(set(value) - expected)
    missing = sorted(expected - set(value) - (optional or set()))
    if unknown:
        raise _error(
            "SYNTHESIS_POLICY_UNKNOWN_KEY",
            f"unknown key in {location}",
            location=location,
            keys=unknown,
        )
    if missing:
        raise _error(
            "SYNTHESIS_POLICY_VALUE_INVALID",
            f"missing key in {location}",
            location=location,
            keys=missing,
        )


def _text(value: object, location: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise _error("SYNTHESIS_POLICY_VALUE_INVALID", f"{location} must be non-empty text", location=location)
    return value.strip()


def _integer(value: object, location: str, *, positive: bool = False) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < (1 if positive else 0):
        raise _error("SYNTHESIS_POLICY_VALUE_INVALID", f"{location} has an invalid integer", location=location)
    return value


def _number(value: object, location: str, *, fraction: bool = False) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise _error("SYNTHESIS_POLICY_VALUE_INVALID", f"{location} must be numeric", location=location)
    number = float(value)
    if number < 0 or (fraction and number > 1):
        raise _error("SYNTHESIS_POLICY_VALUE_INVALID", f"{location} is outside its allowed range", location=location)
    return number


def _texts(value: object, location: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise _error("SYNTHESIS_POLICY_VALUE_INVALID", f"{location} must be a text list", location=location)
    return tuple(item.strip() for item in value)


def _text_mapping(value: object, location: str) -> Mapping[str, str]:
    raw = _mapping(value, location)
    result: dict[str, str] = {}
    for key, item in raw.items():
        normalized_key = _text(key, f"{location}.key")
        result[normalized_key] = _text(item, f"{location}.{normalized_key}")
    return MappingProxyType(result)


E = TypeVar("E")


def _enum(enum_type: type[E], value: object, location: str) -> E:
    try:
        return enum_type(value)  # type: ignore[call-arg]
    except (TypeError, ValueError) as exc:
        raise _error("SYNTHESIS_POLICY_VALUE_INVALID", f"invalid {location}", location=location, value=value) from exc


def _layer_mapping(value: object, location: str) -> Mapping[str, Any]:
    result = _mapping(value, location)
    if tuple(result) != BUSINESS_LAYERS:
        raise _error(
            "SYNTHESIS_POLICY_LAYER_SET_INVALID",
            f"{location} must contain the canonical ordered layer set",
            expected=list(BUSINESS_LAYERS),
            actual=list(result),
        )
    return result


def _load_optional_resource(value: object) -> ResourceSynthesisRule | None:
    if value is None:
        return None
    raw = _mapping(value, "resources")
    _strict_keys(raw, _RESOURCE_KEYS, "resources")
    return ResourceSynthesisRule(
        strategy=_text(raw["strategy"], "resources.strategy"),
        accepted_statuses=_texts(raw["accepted_statuses"], "resources.accepted_statuses"),
        anchor_count=_integer(raw["anchor_count"], "resources.anchor_count"),
        spacing_m=_number(raw["spacing_m"], "resources.spacing_m"),
    )


def _load_optional_degradation(value: object) -> DegradationRule | None:
    if value is None:
        return None
    raw = _mapping(value, "degradation")
    _strict_keys(raw, _DEGRADATION_KEYS, "degradation")
    return DegradationRule(
        nullable_fields=_texts(raw["nullable_fields"], "degradation.nullable_fields"),
        missing_fraction=_number(raw["missing_fraction"], "degradation.missing_fraction", fraction=True),
        shift_fraction=_number(raw["shift_fraction"], "degradation.shift_fraction", fraction=True),
        max_shift_m=_number(raw["max_shift_m"], "degradation.max_shift_m"),
        conflict_fields=_texts(raw["conflict_fields"], "degradation.conflict_fields"),
    )


def _load_survey_register(value: object) -> SurveyRegisterRule | None:
    if value is None:
        return None
    raw = _mapping(value, "survey_register")
    _strict_keys(raw, _SURVEY_REGISTER_KEYS, "survey_register")
    strategy = _text(raw["strategy"], "survey_register.strategy")
    if strategy not in {"BUILDING_FOOTPRINT_REGISTER", "HOMEPASS_SITE_REGISTER"}:
        raise _error(
            "SYNTHESIS_POLICY_SURVEY_REGISTER_INVALID",
            "survey register strategy is unsupported",
            strategy=strategy,
        )
    fixed_fields = _text_mapping(raw["fixed_fields"], "survey_register.fixed_fields")
    applicable_fields = _texts(raw["applicable_fields"], "survey_register.applicable_fields")
    unresolved_fields = _texts(raw["unresolved_fields"], "survey_register.unresolved_fields")
    not_applicable_fields = _texts(
        raw["not_applicable_fields"], "survey_register.not_applicable_fields"
    )
    field_sets = (set(applicable_fields), set(unresolved_fields), set(not_applicable_fields))
    if any(field_sets[left] & field_sets[right] for left, right in ((0, 1), (0, 2), (1, 2))):
        raise _error(
            "SYNTHESIS_POLICY_SURVEY_FIELDS_INVALID",
            "survey field classifications must not overlap",
        )
    if not set(fixed_fields).issubset(field_sets[0]):
        raise _error(
            "SYNTHESIS_POLICY_SURVEY_FIELDS_INVALID",
            "fixed survey fields must be classified as applicable",
        )
    frontage_labels = _texts(raw["frontage_labels"], "survey_register.frontage_labels")
    district_labels = _texts(raw["district_labels"], "survey_register.district_labels")
    if strategy == "BUILDING_FOOTPRINT_REGISTER" and len(frontage_labels) != 4:
        raise _error(
            "SYNTHESIS_POLICY_SURVEY_REGISTER_INVALID",
            "building survey register requires four frontage labels",
        )
    if strategy == "HOMEPASS_SITE_REGISTER" and not district_labels:
        raise _error(
            "SYNTHESIS_POLICY_SURVEY_REGISTER_INVALID",
            "Homepass survey register requires district labels",
        )
    return SurveyRegisterRule(
        strategy=strategy,
        fixed_fields=fixed_fields,
        applicable_fields=applicable_fields,
        unresolved_fields=unresolved_fields,
        not_applicable_fields=not_applicable_fields,
        frontage_labels=frontage_labels,
        district_labels=district_labels,
        footprint_field=_text(raw["footprint_field"], "survey_register.footprint_field"),
    )


def load_survey_synthesis_policy(path: Path) -> SurveySynthesisPolicy:
    source = Path(path)
    try:
        payload = yaml.load(source.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except yaml.constructor.ConstructorError as exc:
        raise _error("SYNTHESIS_POLICY_DUPLICATE_KEY", "policy contains a duplicate YAML key") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise _error("SYNTHESIS_POLICY_VALUE_INVALID", "policy is unreadable or invalid YAML", path=str(source)) from exc

    root = _mapping(payload, "policy")
    _strict_keys(root, _TOP_KEYS, "policy", optional=_OPTIONAL_TOP_KEYS)
    counts = _layer_mapping(root["expected_full_counts"], "expected_full_counts")
    actions = _layer_mapping(root["public_layer_actions"], "public_layer_actions")
    demand_raw = _mapping(root["demand"], "demand")
    _strict_keys(demand_raw, _DEMAND_KEYS, "demand")
    tiers_raw = demand_raw["residential_tiers"]
    if not isinstance(tiers_raw, list):
        raise _error("SYNTHESIS_POLICY_VALUE_INVALID", "demand.residential_tiers must be a list")
    tiers = tuple(_integer(value, "demand.residential_tiers", positive=True) for value in tiers_raw)
    variant = _enum(ScenarioVariant, root["variant"], "variant")
    resources = _load_optional_resource(root["resources"])
    degradation = _load_optional_degradation(root["degradation"])
    if variant in {ScenarioVariant.REUSE, ScenarioVariant.CONFLICT} and resources is None:
        raise _error("SYNTHESIS_POLICY_RESOURCE_REQUIRED", "reuse and conflict scenarios require resources")
    if variant is ScenarioVariant.CONFLICT and degradation is None:
        raise _error("SYNTHESIS_POLICY_DEGRADATION_REQUIRED", "conflict scenarios require degradation")
    output_raw = _mapping(root["output"], "output")
    _strict_keys(output_raw, _OUTPUT_KEYS, "output")

    allowed_duplicate_code_layers = _texts(
        root.get("allowed_duplicate_code_layers", []),
        "allowed_duplicate_code_layers",
    )
    invalid_duplicate_layers = sorted(
        set(allowed_duplicate_code_layers) - {"BOITE", "PTECH", "CABLE", "INFRASTRUCTURE"}
    )
    if invalid_duplicate_layers:
        raise _error(
            "SYNTHESIS_POLICY_VALUE_INVALID",
            "duplicate CODE exceptions are restricted to resource layers",
            layers=invalid_duplicate_layers,
        )

    return SurveySynthesisPolicy(
        schema_version=_text(root["schema_version"], "schema_version"),
        policy_version=_text(root["policy_version"], "policy_version"),
        scenario_id=_text(root["scenario_id"], "scenario_id"),
        profile_id=_text(root["profile_id"], "profile_id"),
        variant=variant,
        premise_model=_enum(PremiseModel, root["premise_model"], "premise_model"),
        random_seed=_integer(root["random_seed"], "random_seed"),
        expected_full_counts=MappingProxyType(
            {layer: _integer(counts[layer], f"expected_full_counts.{layer}") for layer in BUSINESS_LAYERS}
        ),
        public_layer_actions=MappingProxyType(
            {layer: _enum(PublicLayerAction, actions[layer], f"public_layer_actions.{layer}") for layer in BUSINESS_LAYERS}
        ),
        masked_fields=_texts(root["masked_fields"], "masked_fields"),
        demand=DemandSynthesisRule(
            strategy=_text(demand_raw["strategy"], "demand.strategy"),
            residential_tiers=tiers,
            commercial_every=_integer(demand_raw["commercial_every"], "demand.commercial_every"),
            floors_divisor=_integer(demand_raw["floors_divisor"], "demand.floors_divisor", positive=True),
            access_mode=_text(demand_raw["access_mode"], "demand.access_mode"),
        ),
        survey_register=_load_survey_register(root["survey_register"]),
        resources=resources,
        degradation=degradation,
        output=SynthesisOutputRule(project_title=_text(output_raw["project_title"], "output.project_title")),
        allowed_duplicate_code_layers=tuple(sorted(set(allowed_duplicate_code_layers))),
    )


__all__ = ["load_survey_synthesis_policy"]
