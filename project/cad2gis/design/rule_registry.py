"""Strict, immutable engineering-rule registry for assisted design."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

from .rule_authority import (
    RuleAuthorityLevel,
    RuleExecutionContext,
    RulePromotionRecord,
    authority_is_allowed,
)

REGISTRY_SCHEMA_VERSION = "1.1"
SUPPORTED_REGISTRY_SCHEMA_VERSIONS = frozenset({"1.0", "1.1"})
_REGISTRY_KEYS = {
    "schema_version",
    "registry_id",
    "registry_version",
    "base_registry_ref",
    "source_catalog",
    "rules",
    "promotion_records",
}
_SOURCE_KEYS = {
    "source_id",
    "source_type",
    "uri_or_path",
    "locator",
    "sha256",
    "authority",
    "license_or_confidentiality",
}
_RULE_KEYS = {
    "rule_id",
    "rule_version",
    "title",
    "domain",
    "evidence_class",
    "authority_level",
    "lifecycle_status",
    "scope_type",
    "scope_ref",
    "source_refs",
    "applies_to",
    "parameters",
    "dependencies",
    "derivation",
    "design_gates",
    "notes",
    "supersedes",
}
_PROMOTION_KEYS = {
    "promotion_id",
    "source_rule_ref",
    "promoted_rule_ref",
    "decision",
    "approved_by",
    "approved_role",
    "approved_at",
    "scope_type",
    "scope_ref",
    "evidence_refs",
    "validation_refs",
    "notes",
}


class RuleEvidenceClass(str, Enum):
    SOURCE_FACT = "SOURCE_FACT"
    DERIVED_RULE = "DERIVED_RULE"
    TEST_ASSUMPTION = "TEST_ASSUMPTION"
    PENDING_CONFIRM = "PENDING_CONFIRM"
    HIDDEN_TRUTH = "HIDDEN_TRUTH"


class RuleLifecycleStatus(str, Enum):
    ACTIVE = "ACTIVE"
    PROPOSED = "PROPOSED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class RuleScopeType(str, Enum):
    GLOBAL = "GLOBAL"
    PROFILE = "PROFILE"
    PROJECT = "PROJECT"
    DRAWING = "DRAWING"
    SCENARIO = "SCENARIO"


class RuleRegistryError(ValueError):
    """A stable registry-contract failure."""

    def __init__(self, code: str, message: str = "", **context: Any) -> None:
        self.code = code
        self.message = message or code
        self.context = MappingProxyType(dict(context))
        super().__init__(f"{code}: {self.message}")


@dataclass(frozen=True)
class RuleSourceRef:
    source_id: str
    source_type: str
    uri_or_path: str
    locator: str
    sha256: str | None
    authority: str
    license_or_confidentiality: str


@dataclass(frozen=True)
class EngineeringRule:
    rule_id: str
    rule_version: str
    title: str
    domain: str
    evidence_class: RuleEvidenceClass
    authority_level: RuleAuthorityLevel
    lifecycle_status: RuleLifecycleStatus
    scope_type: RuleScopeType
    scope_ref: str
    source_refs: tuple[str, ...]
    applies_to: tuple[str, ...]
    parameters: Mapping[str, Any]
    dependencies: tuple[str, ...]
    derivation: str | None
    design_gates: tuple[str, ...]
    notes: str | None
    supersedes: str | None


@dataclass(frozen=True)
class EngineeringRuleRegistry:
    schema_version: str
    registry_id: str
    registry_version: str
    base_registry_ref: str | None
    rules: tuple[EngineeringRule, ...]
    source_catalog: tuple[RuleSourceRef, ...]
    promotion_records: tuple[RulePromotionRecord, ...]
    digest: str

    def active_rules(
        self,
        domain: str | None = None,
        gate: str | None = None,
        *,
        execution_context: RuleExecutionContext | None = None,
    ) -> tuple[EngineeringRule, ...]:
        context = execution_context or RuleExecutionContext()
        return tuple(
            rule
            for rule in self.rules
            if rule.lifecycle_status is RuleLifecycleStatus.ACTIVE
            and authority_is_allowed(rule.authority_level, context)
            and (domain is None or rule.domain == domain)
            and (gate is None or gate in rule.design_gates)
        )


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(_freeze(item) for item in value)
    return value


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    return value


def _canonical_digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        _thaw(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise RuleRegistryError("DUPLICATE_YAML_KEY", key=str(key))
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def _read_yaml(path: Path) -> Mapping[str, Any]:
    try:
        payload = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except FileNotFoundError as exc:
        raise RuleRegistryError("REGISTRY_NOT_FOUND", str(path)) from exc
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise RuleRegistryError("REGISTRY_READ_ERROR", str(path)) from exc
    if not isinstance(payload, Mapping):
        raise RuleRegistryError("INVALID_SCHEMA_VERSION", "registry root must be a mapping")
    return payload


def _strict_keys(raw: Mapping[str, Any], allowed: set[str], location: str) -> None:
    unknown = sorted(str(key) for key in raw if key not in allowed)
    if unknown:
        raise RuleRegistryError("UNKNOWN_FIELD", location=location, fields=unknown)


def _required_text(raw: Mapping[str, Any], key: str, location: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RuleRegistryError("UNKNOWN_FIELD", location=location, field=key)
    return value.strip()


def _string_tuple(value: Any, field: str, location: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise RuleRegistryError("UNKNOWN_FIELD", location=location, field=field)
    result = tuple(item.strip() for item in value)
    if len(result) != len(set(result)):
        raise RuleRegistryError("UNKNOWN_FIELD", location=location, field=field)
    return result


def _source(raw: Mapping[str, Any]) -> RuleSourceRef:
    _strict_keys(raw, _SOURCE_KEYS, "source_catalog")
    return RuleSourceRef(
        source_id=_required_text(raw, "source_id", "source_catalog"),
        source_type=_required_text(raw, "source_type", "source_catalog"),
        uri_or_path=_required_text(raw, "uri_or_path", "source_catalog"),
        locator=_required_text(raw, "locator", "source_catalog"),
        sha256=None if raw.get("sha256") is None else str(raw["sha256"]),
        authority=_required_text(raw, "authority", "source_catalog"),
        license_or_confidentiality=_required_text(
            raw, "license_or_confidentiality", "source_catalog"
        ),
    )


def _rule(raw: Mapping[str, Any], schema_version: str) -> EngineeringRule:
    _strict_keys(raw, _RULE_KEYS, "rules")
    try:
        evidence_class = RuleEvidenceClass(_required_text(raw, "evidence_class", "rules"))
        lifecycle_status = RuleLifecycleStatus(
            _required_text(raw, "lifecycle_status", "rules")
        )
        scope_type = RuleScopeType(_required_text(raw, "scope_type", "rules"))
    except ValueError as exc:
        raise RuleRegistryError("UNKNOWN_FIELD", location="rules", value=str(exc)) from exc
    raw_authority = raw.get("authority_level")
    if raw_authority is None:
        if schema_version == "1.1":
            raise RuleRegistryError("MISSING_AUTHORITY_LEVEL")
        authority_level = RuleAuthorityLevel.FORMAL_ENGINEERING
    else:
        try:
            authority_level = RuleAuthorityLevel(str(raw_authority).strip())
        except ValueError as exc:
            raise RuleRegistryError(
                "INVALID_AUTHORITY_LEVEL", value=str(raw_authority)
            ) from exc
    parameters = raw.get("parameters")
    if not isinstance(parameters, Mapping):
        raise RuleRegistryError("UNKNOWN_FIELD", location="rules", field="parameters")
    rule = EngineeringRule(
        rule_id=_required_text(raw, "rule_id", "rules"),
        rule_version=_required_text(raw, "rule_version", "rules"),
        title=_required_text(raw, "title", "rules"),
        domain=_required_text(raw, "domain", "rules"),
        evidence_class=evidence_class,
        authority_level=authority_level,
        lifecycle_status=lifecycle_status,
        scope_type=scope_type,
        scope_ref=_required_text(raw, "scope_ref", "rules"),
        source_refs=_string_tuple(raw.get("source_refs"), "source_refs", "rules"),
        applies_to=_string_tuple(raw.get("applies_to"), "applies_to", "rules"),
        parameters=_freeze(parameters),
        dependencies=_string_tuple(raw.get("dependencies"), "dependencies", "rules"),
        derivation=None if raw.get("derivation") is None else str(raw["derivation"]),
        design_gates=_string_tuple(raw.get("design_gates"), "design_gates", "rules"),
        notes=None if raw.get("notes") is None else str(raw["notes"]),
        supersedes=None if raw.get("supersedes") is None else str(raw["supersedes"]),
    )
    if rule.evidence_class is RuleEvidenceClass.PENDING_CONFIRM and rule.lifecycle_status is RuleLifecycleStatus.ACTIVE:
        raise RuleRegistryError("INVALID_EVIDENCE_STATUS_COMBINATION", rule_id=rule.rule_id)
    if rule.evidence_class is RuleEvidenceClass.TEST_ASSUMPTION and rule.scope_type is not RuleScopeType.SCENARIO:
        raise RuleRegistryError("INVALID_SCOPE", rule_id=rule.rule_id)
    if rule.evidence_class is RuleEvidenceClass.HIDDEN_TRUTH and rule.design_gates:
        raise RuleRegistryError("INVALID_EVIDENCE_STATUS_COMBINATION", rule_id=rule.rule_id)
    if rule.evidence_class is RuleEvidenceClass.DERIVED_RULE and (
        not rule.dependencies or not rule.derivation or not rule.derivation.strip()
    ):
        raise RuleRegistryError("UNDECLARED_DEPENDENCY", rule_id=rule.rule_id)
    return rule


def _promotion(raw: Mapping[str, Any]) -> RulePromotionRecord:
    if not isinstance(raw, Mapping):
        raise RuleRegistryError("INVALID_PROMOTION")
    _strict_keys(raw, _PROMOTION_KEYS, "promotion_records")
    try:
        evidence_refs = _string_tuple(
            raw.get("evidence_refs"), "evidence_refs", "promotion_records"
        )
        validation_refs = _string_tuple(
            raw.get("validation_refs"), "validation_refs", "promotion_records"
        )
        return RulePromotionRecord(
            promotion_id=_required_text(raw, "promotion_id", "promotion_records"),
            source_rule_ref=_required_text(
                raw, "source_rule_ref", "promotion_records"
            ),
            promoted_rule_ref=_required_text(
                raw, "promoted_rule_ref", "promotion_records"
            ),
            decision=_required_text(raw, "decision", "promotion_records"),
            approved_by=_required_text(raw, "approved_by", "promotion_records"),
            approved_role=_required_text(
                raw, "approved_role", "promotion_records"
            ),
            approved_at=_required_text(raw, "approved_at", "promotion_records"),
            scope_type=_required_text(raw, "scope_type", "promotion_records"),
            scope_ref=_required_text(raw, "scope_ref", "promotion_records"),
            evidence_refs=evidence_refs,
            validation_refs=validation_refs,
            notes=None if raw.get("notes") is None else str(raw["notes"]),
        )
    except (RuleRegistryError, ValueError) as exc:
        if isinstance(exc, RuleRegistryError) and exc.code == "UNKNOWN_FIELD":
            raise RuleRegistryError("INVALID_PROMOTION") from exc
        if isinstance(exc, RuleRegistryError):
            raise
        raise RuleRegistryError("INVALID_PROMOTION", message=str(exc)) from exc


def _registry_payload(
    *,
    schema_version: str,
    registry_id: str,
    registry_version: str,
    base_registry_ref: str | None,
    sources: tuple[RuleSourceRef, ...],
    rules: tuple[EngineeringRule, ...],
    promotions: tuple[RulePromotionRecord, ...],
) -> dict[str, Any]:
    return {
        "schema_version": schema_version,
        "registry_id": registry_id,
        "registry_version": registry_version,
        "base_registry_ref": base_registry_ref,
        "source_catalog": [vars(item) for item in sources],
        "rules": [vars(item) for item in rules],
        "promotion_records": [item.to_dict() for item in promotions],
    }


def _source_index(sources: tuple[RuleSourceRef, ...]) -> dict[str, RuleSourceRef]:
    result: dict[str, RuleSourceRef] = {}
    for source in sources:
        existing = result.get(source.source_id)
        if existing is not None and existing != source:
            raise RuleRegistryError("MISSING_SOURCE_REFERENCE", source_id=source.source_id)
        result[source.source_id] = source
    return result


def _validate_rule_set(
    rules: tuple[EngineeringRule, ...], sources: tuple[RuleSourceRef, ...]
) -> None:
    source_index = _source_index(sources)
    rule_keys = [(item.rule_id, item.rule_version) for item in rules]
    if len(rule_keys) != len(set(rule_keys)):
        raise RuleRegistryError("DUPLICATE_RULE_ID")
    known_rules = {item.rule_id for item in rules}
    dependency_graph = {item.rule_id: item.dependencies for item in rules}
    for rule in rules:
        if not rule.source_refs or not set(rule.source_refs) <= set(source_index):
            raise RuleRegistryError("MISSING_SOURCE_REFERENCE", rule_id=rule.rule_id)
        if not set(rule.dependencies) <= known_rules:
            raise RuleRegistryError("UNDECLARED_DEPENDENCY", rule_id=rule.rule_id)
        if rule.lifecycle_status is RuleLifecycleStatus.ACTIVE and rule.scope_type is not RuleScopeType.SCENARIO:
            referenced = [source_index[source_id] for source_id in rule.source_refs]
            if referenced and all(Path(item.uri_or_path).is_absolute() for item in referenced):
                raise RuleRegistryError("MISSING_SOURCE_REFERENCE", rule_id=rule.rule_id)

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(rule_id: str, trail: tuple[str, ...]) -> None:
        if rule_id in visiting:
            cycle_start = trail.index(rule_id)
            raise RuleRegistryError(
                "UNDECLARED_DEPENDENCY",
                rule_id=rule_id,
                cycle=(*trail[cycle_start:], rule_id),
            )
        if rule_id in visited:
            return
        visiting.add(rule_id)
        for dependency in dependency_graph[rule_id]:
            visit(dependency, (*trail, rule_id))
        visiting.remove(rule_id)
        visited.add(rule_id)

    for rule_id in sorted(known_rules):
        visit(rule_id, ())

    active = [rule for rule in rules if rule.lifecycle_status is RuleLifecycleStatus.ACTIVE]
    for index, left in enumerate(active):
        for right in active[index + 1 :]:
            if (
                left.domain == right.domain
                and set(left.design_gates) & set(right.design_gates)
                and set(left.applies_to) & set(right.applies_to)
                and _thaw(left.parameters) != _thaw(right.parameters)
            ):
                raise RuleRegistryError(
                    "RULE_CONFLICT", left=left.rule_id, right=right.rule_id
                )


def _validate_promotions(
    rules: tuple[EngineeringRule, ...],
    sources: tuple[RuleSourceRef, ...],
    promotions: tuple[RulePromotionRecord, ...],
) -> None:
    promotion_ids = [item.promotion_id for item in promotions]
    if len(promotion_ids) != len(set(promotion_ids)):
        raise RuleRegistryError("INVALID_PROMOTION", message="duplicate promotion_id")

    rule_index = {
        f"{rule.rule_id}@{rule.rule_version}".upper(): rule for rule in rules
    }
    source_ids = {source.source_id.upper() for source in sources}
    approved_pairs: set[tuple[str, str]] = set()
    graph: dict[str, set[str]] = {}
    for record in promotions:
        source_rule = rule_index.get(record.source_rule_ref)
        if source_rule is None:
            raise RuleRegistryError(
                "PROMOTION_SOURCE_MISSING", source_rule_ref=record.source_rule_ref
            )
        target_rule = rule_index.get(record.promoted_rule_ref)
        if target_rule is None:
            raise RuleRegistryError(
                "INVALID_PROMOTION", promoted_rule_ref=record.promoted_rule_ref
            )
        source_id = record.source_rule_ref.rsplit("@", 1)[0]
        target_id = record.promoted_rule_ref.rsplit("@", 1)[0]
        if (
            record.decision != "APPROVED"
            or source_rule.authority_level is not RuleAuthorityLevel.RESEARCH_VALIDATED
            or target_rule.authority_level is not RuleAuthorityLevel.FORMAL_ENGINEERING
            or source_id != target_id
            or record.source_rule_ref == record.promoted_rule_ref
            or (target_rule.supersedes or "").upper() != record.source_rule_ref
        ):
            raise RuleRegistryError("INVALID_PROMOTION", promotion_id=record.promotion_id)
        if not set(record.evidence_refs) <= source_ids:
            raise RuleRegistryError(
                "PROMOTION_APPROVAL_MISSING", promotion_id=record.promotion_id
            )
        approved_pairs.add((record.source_rule_ref, record.promoted_rule_ref))
        graph.setdefault(record.source_rule_ref, set()).add(record.promoted_rule_ref)

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> None:
        if node in visiting:
            raise RuleRegistryError("PROMOTION_CYCLE", rule_ref=node)
        if node in visited:
            return
        visiting.add(node)
        for successor in graph.get(node, set()):
            visit(successor)
        visiting.remove(node)
        visited.add(node)

    for node in sorted(graph):
        visit(node)

    research_refs = {
        f"{rule.rule_id}@{rule.rule_version}".upper()
        for rule in rules
        if rule.authority_level is RuleAuthorityLevel.RESEARCH_VALIDATED
    }
    for target in rules:
        source_ref = (target.supersedes or "").upper()
        if (
            target.authority_level is RuleAuthorityLevel.FORMAL_ENGINEERING
            and source_ref in research_refs
            and (source_ref, f"{target.rule_id}@{target.rule_version}".upper())
            not in approved_pairs
        ):
            raise RuleRegistryError(
                "PROMOTION_APPROVAL_MISSING",
                promoted_rule_ref=f"{target.rule_id}@{target.rule_version}".upper(),
            )


def _load_single(
    path: Path, *, defer_cross_validation: bool = False
) -> tuple[
    str,
    str,
    str,
    str | None,
    tuple[RuleSourceRef, ...],
    tuple[EngineeringRule, ...],
    tuple[RulePromotionRecord, ...],
]:
    raw = _read_yaml(path)
    _strict_keys(raw, _REGISTRY_KEYS, "registry")
    schema_version = _required_text(raw, "schema_version", "registry")
    if schema_version not in SUPPORTED_REGISTRY_SCHEMA_VERSIONS:
        raise RuleRegistryError("INVALID_SCHEMA_VERSION", version=schema_version)
    raw_sources = raw.get("source_catalog")
    raw_rules = raw.get("rules")
    if not isinstance(raw_sources, list) or not isinstance(raw_rules, list):
        raise RuleRegistryError("UNKNOWN_FIELD", location="registry")
    raw_promotions = raw.get("promotion_records", [])
    if schema_version == "1.0" and "promotion_records" in raw:
        raise RuleRegistryError("INVALID_SCHEMA_VERSION", version=schema_version)
    if not isinstance(raw_promotions, list):
        raise RuleRegistryError("INVALID_PROMOTION")
    sources = tuple(sorted((_source(item) for item in raw_sources), key=lambda x: x.source_id))
    rules = tuple(
        sorted(
            (_rule(item, schema_version) for item in raw_rules),
            key=lambda x: (x.rule_id, x.rule_version),
        )
    )
    promotions = tuple(
        sorted((_promotion(item) for item in raw_promotions), key=lambda x: x.promotion_id)
    )
    if defer_cross_validation:
        _source_index(sources)
        rule_keys = [(item.rule_id, item.rule_version) for item in rules]
        if len(rule_keys) != len(set(rule_keys)):
            raise RuleRegistryError("DUPLICATE_RULE_ID")
    else:
        _validate_rule_set(rules, sources)
        _validate_promotions(rules, sources, promotions)
    return (
        schema_version,
        _required_text(raw, "registry_id", "registry"),
        _required_text(raw, "registry_version", "registry"),
        None if raw.get("base_registry_ref") is None else str(raw["base_registry_ref"]),
        sources,
        rules,
        promotions,
    )


def _in_scope(rule: EngineeringRule, context: Mapping[str, str]) -> bool:
    if rule.scope_type is RuleScopeType.GLOBAL:
        return True
    return context.get(rule.scope_type.value) == rule.scope_ref


def _is_monotonic_tightening(base: Any, overlay: Any) -> bool:
    base = _thaw(base)
    overlay = _thaw(overlay)
    if base == overlay:
        return True
    if base == "UNKNOWN":
        return overlay != "UNKNOWN"
    if isinstance(base, bool) and isinstance(overlay, bool):
        return overlay and not base
    if isinstance(base, dict) and isinstance(overlay, dict):
        return all(
            key in overlay and _is_monotonic_tightening(value, overlay[key])
            for key, value in base.items()
        )
    if isinstance(base, list) and isinstance(overlay, list):
        return set(map(str, overlay)) <= set(map(str, base))
    return False


_PROTECTED_DOMAINS = {
    "safety_hidden_truth",
    "safety_unknown_capacity",
    "safety_crs_confirmation",
    "safety_test_assumption",
}


def _protected_domain_is_safe(rule: EngineeringRule) -> bool:
    parameters = _thaw(rule.parameters)
    forbidden_true = {
        "safety_hidden_truth": "allow_hidden_truth",
        "safety_unknown_capacity": "unknown_is_usable",
        "safety_crs_confirmation": "allow_unconfirmed_crs",
        "safety_test_assumption": "allow_real_project",
    }
    field = forbidden_true.get(rule.domain)
    return field is None or parameters.get(field) is False


def validate_engineering_rule_registry(registry: EngineeringRuleRegistry) -> None:
    """Revalidate an in-memory registry, including its canonical digest."""

    if registry.schema_version not in SUPPORTED_REGISTRY_SCHEMA_VERSIONS:
        raise RuleRegistryError(
            "INVALID_SCHEMA_VERSION", version=registry.schema_version
        )
    _validate_rule_set(registry.rules, registry.source_catalog)
    _validate_promotions(
        registry.rules, registry.source_catalog, registry.promotion_records
    )
    expected_digest = _canonical_digest(
        _registry_payload(
            schema_version=registry.schema_version,
            registry_id=registry.registry_id,
            registry_version=registry.registry_version,
            base_registry_ref=registry.base_registry_ref,
            sources=registry.source_catalog,
            rules=registry.rules,
            promotions=registry.promotion_records,
        )
    )
    if registry.digest != expected_digest:
        raise RuleRegistryError("INVALID_REGISTRY_DIGEST")


def load_engineering_rule_registry(
    base_path: str | Path,
    overlay_path: str | Path | None = None,
    *,
    scope_context: Mapping[str, str] | None = None,
    execution_context: RuleExecutionContext | None = None,
) -> EngineeringRuleRegistry:
    """Load a base registry and an optional explicitly scoped overlay."""

    (
        schema_version,
        registry_id,
        registry_version,
        base_ref,
        sources,
        rules,
        promotions,
    ) = _load_single(Path(base_path), defer_cross_validation=overlay_path is not None)
    legacy_context = {
        str(key).upper(): str(value).strip()
        for key, value in (scope_context or {}).items()
    }
    derived_context = (
        dict(execution_context.scope_context()) if execution_context is not None else {}
    )
    if (
        scope_context is not None
        and execution_context is not None
        and legacy_context != derived_context
    ):
        raise RuleRegistryError(
            "INVALID_EXECUTION_CONTEXT",
            scope_context=legacy_context,
            execution_context=derived_context,
        )
    context = derived_context if execution_context is not None else legacy_context
    rules = tuple(rule for rule in rules if _in_scope(rule, context))
    if overlay_path is not None:
        (
            overlay_schema,
            overlay_id,
            overlay_version,
            overlay_base_ref,
            overlay_sources,
            overlay_rules,
            overlay_promotions,
        ) = _load_single(Path(overlay_path), defer_cross_validation=True)
        expected_ref = f"{registry_id}@{registry_version}"
        if overlay_schema != schema_version or overlay_base_ref != expected_ref:
            raise RuleRegistryError("UNSAFE_OVERRIDE", expected=expected_ref)
        source_map = _source_index((*sources, *overlay_sources))
        merged = {rule.rule_id: rule for rule in rules}
        all_promotions = (*promotions, *overlay_promotions)
        promotion_pairs = {
            (record.source_rule_ref, record.promoted_rule_ref)
            for record in all_promotions
        }
        retained_history: list[EngineeringRule] = []
        protected_bases = {
            domain: [rule for rule in rules if rule.domain == domain]
            for domain in _PROTECTED_DOMAINS
        }
        for overlay_rule in overlay_rules:
            if not _in_scope(overlay_rule, context):
                continue
            existing = merged.get(overlay_rule.rule_id)
            if existing is not None:
                expected_supersedes = f"{existing.rule_id}@{existing.rule_version}"
                if overlay_rule.supersedes != expected_supersedes or not _is_monotonic_tightening(
                    existing.parameters, overlay_rule.parameters
                ):
                    raise RuleRegistryError("UNSAFE_OVERRIDE", rule_id=overlay_rule.rule_id)
                pair = (
                    expected_supersedes.upper(),
                    f"{overlay_rule.rule_id}@{overlay_rule.rule_version}".upper(),
                )
                if pair in promotion_pairs:
                    retained_history.append(existing)
                merged[overlay_rule.rule_id] = overlay_rule
                continue
            if overlay_rule.domain in _PROTECTED_DOMAINS:
                if not _protected_domain_is_safe(overlay_rule):
                    raise RuleRegistryError("UNSAFE_OVERRIDE", rule_id=overlay_rule.rule_id)
                for protected in protected_bases.get(overlay_rule.domain, []):
                    if not _is_monotonic_tightening(
                        protected.parameters, overlay_rule.parameters
                    ):
                        raise RuleRegistryError("UNSAFE_OVERRIDE", rule_id=overlay_rule.rule_id)
            merged[overlay_rule.rule_id] = overlay_rule
        sources = tuple(sorted(source_map.values(), key=lambda item: item.source_id))
        rules_by_ref = {
            f"{rule.rule_id}@{rule.rule_version}": rule
            for rule in (*retained_history, *merged.values())
        }
        rules = tuple(
            sorted(rules_by_ref.values(), key=lambda item: (item.rule_id, item.rule_version))
        )
        promotions = tuple(
            sorted(all_promotions, key=lambda item: item.promotion_id)
        )
        registry_id = overlay_id
        registry_version = overlay_version
        base_ref = expected_ref
        _validate_rule_set(rules, sources)
        _validate_promotions(rules, sources, promotions)
    else:
        _validate_rule_set(rules, sources)
        _validate_promotions(rules, sources, promotions)
    payload = _registry_payload(
        schema_version=schema_version,
        registry_id=registry_id,
        registry_version=registry_version,
        base_registry_ref=base_ref,
        sources=sources,
        rules=rules,
        promotions=promotions,
    )
    return EngineeringRuleRegistry(
        schema_version=schema_version,
        registry_id=registry_id,
        registry_version=registry_version,
        base_registry_ref=base_ref,
        rules=rules,
        source_catalog=sources,
        promotion_records=promotions,
        digest=_canonical_digest(payload),
    )


__all__ = [
    "SUPPORTED_REGISTRY_SCHEMA_VERSIONS",
    "EngineeringRule",
    "EngineeringRuleRegistry",
    "RuleAuthorityLevel",
    "RuleEvidenceClass",
    "RuleLifecycleStatus",
    "RulePromotionRecord",
    "RuleRegistryError",
    "RuleScopeType",
    "RuleSourceRef",
    "load_engineering_rule_registry",
    "validate_engineering_rule_registry",
]
