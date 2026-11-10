"""Immutable, portable multisource engineering-evidence corpus."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from typing import Any

import yaml

from .rule_registry import RuleEvidenceClass, RuleScopeType

CORPUS_SCHEMA_VERSION = "1.0"


class EvidenceSourceRole(str, Enum):
    SURVEY_INPUT = "SURVEY_INPUT"
    EXISTING_RESOURCE = "EXISTING_RESOURCE"
    DESIGN_STANDARD = "DESIGN_STANDARD"
    PRODUCT_REFERENCE = "PRODUCT_REFERENCE"
    CONSTRUCTION_EVIDENCE = "CONSTRUCTION_EVIDENCE"
    AS_BUILT_EVIDENCE = "AS_BUILT_EVIDENCE"
    ATTACHMENT = "ATTACHMENT"
    HIDDEN_TRUTH = "HIDDEN_TRUTH"
    DISPLAY_ONLY = "DISPLAY_ONLY"


class EvidenceDecisionStatus(str, Enum):
    ACCEPTED = "ACCEPTED"
    CANDIDATE = "CANDIDATE"
    UNRESOLVED = "UNRESOLVED"
    REJECTED = "REJECTED"


class EvidenceCorpusError(ValueError):
    def __init__(self, code: str, message: str = "", **context: Any) -> None:
        self.code = code
        self.context = MappingProxyType(dict(context))
        super().__init__(f"{code}: {message or code}")


@dataclass(frozen=True)
class EngineeringEvidenceSource:
    source_id: str
    source_kind: str
    logical_reference: str
    sha256: str | None
    size_bytes: int | None
    scope_type: RuleScopeType
    scope_ref: str
    authority: str
    license_or_confidentiality: str
    content_roles: tuple[EvidenceSourceRole, ...]
    locator_scheme: str


@dataclass(frozen=True)
class EvidenceObservation:
    observation_id: str
    source_id: str
    locator: str
    subject_type: str
    subject_ref: str
    predicate: str
    value: Any
    unit: str | None
    evidence_class: RuleEvidenceClass
    confidence: float
    scope_type: RuleScopeType
    scope_ref: str
    decision_status: EvidenceDecisionStatus
    notes: str | None


@dataclass(frozen=True)
class EvidenceConflict:
    conflict_id: str
    observation_refs: tuple[str, ...]
    decision_status: EvidenceDecisionStatus
    selected_observation_id: str | None
    notes: str | None


@dataclass(frozen=True)
class EngineeringEvidenceCorpus:
    schema_version: str
    corpus_id: str
    corpus_version: str
    sources: tuple[EngineeringEvidenceSource, ...]
    observations: tuple[EvidenceObservation, ...]
    conflicts: tuple[EvidenceConflict, ...]
    digest: str
    resolved_sources: Mapping[str, str]

    def source(self, source_id: str) -> EngineeringEvidenceSource:
        normalized = str(source_id).strip().upper()
        for source in self.sources:
            if source.source_id == normalized:
                return source
        raise KeyError(source_id)

    def observation(self, observation_id: str) -> EvidenceObservation:
        normalized = str(observation_id).strip().upper()
        for observation in self.observations:
            if observation.observation_id == normalized:
                return observation
        raise KeyError(observation_id)


_ROOT_KEYS = {
    "schema_version",
    "corpus_id",
    "corpus_version",
    "sources",
    "observations",
    "conflicts",
}
_SOURCE_KEYS = {
    "source_id",
    "source_kind",
    "logical_reference",
    "sha256",
    "size_bytes",
    "scope_type",
    "scope_ref",
    "authority",
    "license_or_confidentiality",
    "content_roles",
    "locator_scheme",
}
_OBSERVATION_KEYS = {
    "observation_id",
    "source_id",
    "locator",
    "subject_type",
    "subject_ref",
    "predicate",
    "value",
    "unit",
    "evidence_class",
    "confidence",
    "scope_type",
    "scope_ref",
    "decision_status",
    "notes",
}
_CONFLICT_KEYS = {
    "conflict_id",
    "observation_refs",
    "decision_status",
    "selected_observation_id",
    "notes",
}
_SAFE_HIDDEN_PREDICATES = {
    "AGGREGATE_COUNT",
    "AGGREGATE_DISTRIBUTION",
    "LAYER_COUNT",
    "FIELD_PRESENCE",
    "ENUM_PRESENCE",
}
_PROHIBITED_HIDDEN_PREDICATES = {
    "OBJECT_BOX_ASSIGNMENT",
    "CABLE_ENDPOINT",
    "SERVICE_PATH",
    "ZONE_MEMBERSHIP",
}
_RUNTIME_ROLES = {"SURVEY_INPUT", "EXISTING_RESOURCE"}


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _unique_mapping(
    loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise EvidenceCorpusError("DUPLICATE_YAML_KEY", key=str(key))
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping
)


def _strict(raw: Mapping[str, Any], allowed: set[str], location: str) -> None:
    unknown = sorted(str(key) for key in raw if key not in allowed)
    if unknown:
        raise EvidenceCorpusError("UNKNOWN_FIELD", location=location, fields=unknown)


def _text(raw: Mapping[str, Any], key: str, location: str, *, upper: bool = False) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise EvidenceCorpusError("MISSING_FIELD", location=location, field=key)
    value = value.strip()
    return value.upper() if upper else value


def _enum(enum_type: type[Enum], value: Any, location: str, field: str):
    try:
        return enum_type(str(value).strip().upper())
    except (TypeError, ValueError) as exc:
        raise EvidenceCorpusError("INVALID_ENUM", location=location, field=field) from exc


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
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


def _json_safe(value: Any, location: str) -> None:
    try:
        json.dumps(_thaw(value), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise EvidenceCorpusError("NON_JSON_VALUE", location=location) from exc


def _is_absolute_logical_reference(value: str) -> bool:
    return (
        Path(value).is_absolute()
        or PureWindowsPath(value).is_absolute()
        or bool(re.match(r"^[A-Za-z]:[\\/]", value))
        or value.startswith("\\\\")
    )


def _source(raw: Mapping[str, Any]) -> EngineeringEvidenceSource:
    if not isinstance(raw, Mapping):
        raise EvidenceCorpusError("INVALID_SOURCE")
    _strict(raw, _SOURCE_KEYS, "sources")
    logical_reference = _text(raw, "logical_reference", "sources")
    if _is_absolute_logical_reference(logical_reference):
        raise EvidenceCorpusError(
            "ABSOLUTE_LOGICAL_REFERENCE", logical_reference=logical_reference
        )
    raw_roles = raw.get("content_roles")
    if not isinstance(raw_roles, list) or not raw_roles:
        raise EvidenceCorpusError("MISSING_FIELD", location="sources", field="content_roles")
    roles = tuple(
        sorted(
            {
                _enum(EvidenceSourceRole, value, "sources", "content_roles")
                for value in raw_roles
            },
            key=lambda item: item.value,
        )
    )
    if EvidenceSourceRole.HIDDEN_TRUTH in roles and any(
        role.value in _RUNTIME_ROLES for role in roles
    ):
        raise EvidenceCorpusError("HIDDEN_TRUTH_LEAKAGE")
    size = raw.get("size_bytes")
    if size is not None and (not isinstance(size, int) or isinstance(size, bool) or size < 0):
        raise EvidenceCorpusError("INVALID_SOURCE", field="size_bytes")
    sha256 = raw.get("sha256")
    if sha256 is not None:
        sha256 = str(sha256).strip().upper()
        if not re.fullmatch(r"[0-9A-F]{64}", sha256):
            raise EvidenceCorpusError("INVALID_SOURCE", field="sha256")
    return EngineeringEvidenceSource(
        source_id=_text(raw, "source_id", "sources", upper=True),
        source_kind=_text(raw, "source_kind", "sources", upper=True),
        logical_reference=logical_reference,
        sha256=sha256,
        size_bytes=size,
        scope_type=_enum(RuleScopeType, raw.get("scope_type"), "sources", "scope_type"),
        scope_ref=_text(raw, "scope_ref", "sources", upper=True),
        authority=_text(raw, "authority", "sources", upper=True),
        license_or_confidentiality=_text(
            raw, "license_or_confidentiality", "sources", upper=True
        ),
        content_roles=roles,
        locator_scheme=_text(raw, "locator_scheme", "sources"),
    )


def _observation(raw: Mapping[str, Any]) -> EvidenceObservation:
    if not isinstance(raw, Mapping):
        raise EvidenceCorpusError("INVALID_OBSERVATION")
    _strict(raw, _OBSERVATION_KEYS, "observations")
    confidence = raw.get("confidence")
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
        raise EvidenceCorpusError("INVALID_OBSERVATION", field="confidence")
    confidence = float(confidence)
    if not 0.0 <= confidence <= 1.0:
        raise EvidenceCorpusError("INVALID_OBSERVATION", field="confidence")
    value = _freeze(raw.get("value"))
    _json_safe(value, "observations.value")
    return EvidenceObservation(
        observation_id=_text(raw, "observation_id", "observations", upper=True),
        source_id=_text(raw, "source_id", "observations", upper=True),
        locator=_text(raw, "locator", "observations"),
        subject_type=_text(raw, "subject_type", "observations", upper=True),
        subject_ref=_text(raw, "subject_ref", "observations"),
        predicate=_text(raw, "predicate", "observations", upper=True),
        value=value,
        unit=None if raw.get("unit") is None else str(raw["unit"]).strip().upper(),
        evidence_class=_enum(
            RuleEvidenceClass, raw.get("evidence_class"), "observations", "evidence_class"
        ),
        confidence=confidence,
        scope_type=_enum(
            RuleScopeType, raw.get("scope_type"), "observations", "scope_type"
        ),
        scope_ref=_text(raw, "scope_ref", "observations", upper=True),
        decision_status=_enum(
            EvidenceDecisionStatus,
            raw.get("decision_status"),
            "observations",
            "decision_status",
        ),
        notes=None if raw.get("notes") is None else str(raw["notes"]).strip() or None,
    )


def _conflict(raw: Mapping[str, Any]) -> EvidenceConflict:
    if not isinstance(raw, Mapping):
        raise EvidenceCorpusError("INVALID_CONFLICT")
    _strict(raw, _CONFLICT_KEYS, "conflicts")
    refs = raw.get("observation_refs")
    if not isinstance(refs, list) or len(refs) < 2:
        raise EvidenceCorpusError("INVALID_CONFLICT", field="observation_refs")
    normalized_refs = tuple(sorted({_required_ref(item) for item in refs}))
    if len(normalized_refs) < 2:
        raise EvidenceCorpusError("INVALID_CONFLICT", field="observation_refs")
    selected = raw.get("selected_observation_id")
    return EvidenceConflict(
        conflict_id=_text(raw, "conflict_id", "conflicts", upper=True),
        observation_refs=normalized_refs,
        decision_status=_enum(
            EvidenceDecisionStatus,
            raw.get("decision_status"),
            "conflicts",
            "decision_status",
        ),
        selected_observation_id=None if selected is None else _required_ref(selected),
        notes=None if raw.get("notes") is None else str(raw["notes"]).strip() or None,
    )


def _required_ref(value: Any) -> str:
    normalized = str(value).strip().upper()
    if not normalized:
        raise EvidenceCorpusError("INVALID_REFERENCE")
    return normalized


def _payload(
    schema_version: str,
    corpus_id: str,
    corpus_version: str,
    sources: tuple[EngineeringEvidenceSource, ...],
    observations: tuple[EvidenceObservation, ...],
    conflicts: tuple[EvidenceConflict, ...],
) -> dict[str, Any]:
    return {
        "schema_version": schema_version,
        "corpus_id": corpus_id,
        "corpus_version": corpus_version,
        "sources": [vars(item) for item in sources],
        "observations": [vars(item) for item in observations],
        "conflicts": [vars(item) for item in conflicts],
    }


def _digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        _thaw(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _resolve_sources(
    sources: tuple[EngineeringEvidenceSource, ...],
    source_roots: Mapping[str, str | Path] | None,
) -> Mapping[str, str]:
    roots = {str(key).strip().upper(): Path(value) for key, value in (source_roots or {}).items()}
    resolved: dict[str, str] = {}
    for source in sources:
        logical = source.logical_reference
        alias, separator, remainder = logical.partition(":")
        if separator and alias.upper() in roots:
            resolved[source.source_id] = str(roots[alias.upper()] / remainder.lstrip("/\\"))
        else:
            resolved[source.source_id] = logical
    return MappingProxyType(resolved)


def load_engineering_evidence_corpus(
    path: str | Path,
    *,
    source_roots: Mapping[str, str | Path] | None = None,
) -> EngineeringEvidenceCorpus:
    source_path = Path(path)
    try:
        raw = yaml.load(source_path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except FileNotFoundError as exc:
        raise EvidenceCorpusError("CORPUS_NOT_FOUND", str(source_path)) from exc
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise EvidenceCorpusError("CORPUS_READ_ERROR", str(source_path)) from exc
    if not isinstance(raw, Mapping):
        raise EvidenceCorpusError("INVALID_SCHEMA_VERSION")
    _strict(raw, _ROOT_KEYS, "corpus")
    schema_version = _text(raw, "schema_version", "corpus")
    if schema_version != CORPUS_SCHEMA_VERSION:
        raise EvidenceCorpusError("INVALID_SCHEMA_VERSION", version=schema_version)
    for field in ("sources", "observations", "conflicts"):
        if not isinstance(raw.get(field), list):
            raise EvidenceCorpusError("MISSING_FIELD", location="corpus", field=field)
    sources = tuple(sorted((_source(item) for item in raw["sources"]), key=lambda x: x.source_id))
    observations = tuple(
        sorted((_observation(item) for item in raw["observations"]), key=lambda x: x.observation_id)
    )
    conflicts = tuple(
        sorted((_conflict(item) for item in raw["conflicts"]), key=lambda x: x.conflict_id)
    )
    for values, code in (
        ([item.source_id for item in sources], "DUPLICATE_SOURCE_ID"),
        ([item.observation_id for item in observations], "DUPLICATE_OBSERVATION_ID"),
        ([item.conflict_id for item in conflicts], "DUPLICATE_CONFLICT_ID"),
    ):
        if len(values) != len(set(values)):
            raise EvidenceCorpusError(code)
    source_index = {item.source_id: item for item in sources}
    observation_ids = {item.observation_id for item in observations}
    for observation in observations:
        source = source_index.get(observation.source_id)
        if source is None:
            raise EvidenceCorpusError(
                "MISSING_SOURCE_REFERENCE", observation_id=observation.observation_id
            )
        if (
            EvidenceSourceRole.HIDDEN_TRUTH in source.content_roles
            and observation.decision_status is EvidenceDecisionStatus.ACCEPTED
        ):
            runtime_role = (
                str(_thaw(observation.value)).strip().upper()
                if observation.predicate == "CONTENT_ROLE"
                else None
            )
            if (
                observation.predicate in _PROHIBITED_HIDDEN_PREDICATES
                or runtime_role in _RUNTIME_ROLES
                or observation.predicate not in _SAFE_HIDDEN_PREDICATES
            ):
                raise EvidenceCorpusError(
                    "HIDDEN_TRUTH_LEAKAGE", observation_id=observation.observation_id
                )
    for conflict in conflicts:
        if not set(conflict.observation_refs) <= observation_ids:
            raise EvidenceCorpusError("MISSING_OBSERVATION_REFERENCE")
        if (
            conflict.selected_observation_id is not None
            and conflict.selected_observation_id not in conflict.observation_refs
        ):
            raise EvidenceCorpusError("INVALID_CONFLICT")
    corpus_id = _text(raw, "corpus_id", "corpus", upper=True)
    corpus_version = _text(raw, "corpus_version", "corpus")
    payload = _payload(
        schema_version, corpus_id, corpus_version, sources, observations, conflicts
    )
    return EngineeringEvidenceCorpus(
        schema_version=schema_version,
        corpus_id=corpus_id,
        corpus_version=corpus_version,
        sources=sources,
        observations=observations,
        conflicts=conflicts,
        digest=_digest(payload),
        resolved_sources=_resolve_sources(sources, source_roots),
    )


__all__ = [
    "CORPUS_SCHEMA_VERSION",
    "EngineeringEvidenceCorpus",
    "EngineeringEvidenceSource",
    "EvidenceConflict",
    "EvidenceCorpusError",
    "EvidenceDecisionStatus",
    "EvidenceObservation",
    "EvidenceSourceRole",
    "load_engineering_evidence_corpus",
]
