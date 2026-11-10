"""Stable domain contracts for evidence-preserving assisted design.

These models deliberately do not read CAD2GIS manifests, GIS files, or QGIS
state.  They describe scenarios and candidates produced from a versioned input
package while keeping candidate state separate from source facts.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, TypeVar

from shapely import wkb
from shapely.geometry.base import BaseGeometry

MODEL_SCHEMA_VERSION = "1.0"


class DesignMode(str, Enum):
    NEW_BUILD = "NEW_BUILD"
    COMPLETION = "COMPLETION"
    UPGRADE_OPTIMIZATION = "UPGRADE_OPTIMIZATION"


class SpatialStatus(str, Enum):
    GEOREFERENCED = "GEOREFERENCED"
    GEOREFERENCE_CANDIDATE = "GEOREFERENCE_CANDIDATE"
    RELATIVE_SPACE = "RELATIVE_SPACE"


class CandidateKind(str, Enum):
    CORRECTION_CANDIDATE = "CORRECTION_CANDIDATE"
    DERIVED_CANDIDATE = "DERIVED_CANDIDATE"
    DESIGN_CANDIDATE = "DESIGN_CANDIDATE"


class DesignStatus(str, Enum):
    CANDIDATE = "CANDIDATE"
    REVIEWED = "REVIEWED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    NEEDS_INFORMATION = "NEEDS_INFORMATION"
    PUBLISHED = "PUBLISHED"


class ConstraintStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNVERIFIABLE = "UNVERIFIABLE"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    ERROR = "ERROR"


_ALLOWED_TRANSITIONS: dict[DesignStatus, frozenset[DesignStatus]] = {
    DesignStatus.CANDIDATE: frozenset({DesignStatus.REVIEWED}),
    DesignStatus.REVIEWED: frozenset(
        {
            DesignStatus.APPROVED,
            DesignStatus.REJECTED,
            DesignStatus.NEEDS_INFORMATION,
        }
    ),
    DesignStatus.NEEDS_INFORMATION: frozenset({DesignStatus.REVIEWED}),
    DesignStatus.APPROVED: frozenset({DesignStatus.PUBLISHED}),
    DesignStatus.REJECTED: frozenset(),
    DesignStatus.PUBLISHED: frozenset(),
}


EnumT = TypeVar("EnumT", bound=Enum)


def _as_enum(value: EnumT | str, enum_type: type[EnumT], field_name: str) -> EnumT:
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} has an unsupported value: {value!r}") from exc


def _require_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _require_string_list(values: object, field_name: str, *, allow_empty: bool = False) -> list[str]:
    if not isinstance(values, (list, tuple)):
        raise TypeError(f"{field_name} must be a list of non-empty strings")
    result = [_require_text(value, field_name) for value in values]
    if not result and not allow_empty:
        raise ValueError(f"{field_name} must contain at least one source object")
    return result


def _require_confidence(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("confidence must be a number between 0 and 1")
    result = float(value)
    if not math.isfinite(result) or not 0.0 <= result <= 1.0:
        raise ValueError("confidence must be between 0 and 1")
    return result


def _require_geometry(value: object, field_name: str) -> BaseGeometry | None:
    if value is not None and not isinstance(value, BaseGeometry):
        raise ValueError(f"{field_name} must be a Shapely geometry or None")
    return value


def _require_aware_datetime(value: object, field_name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be a timezone-aware datetime")
    return value


def _parse_datetime(value: object, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be an ISO 8601 string")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO 8601 string") from exc
    return _require_aware_datetime(parsed, field_name)


def _geometry_to_wkb_hex(value: BaseGeometry | None) -> str | None:
    if value is None:
        return None
    return str(wkb.dumps(value, hex=True))


def _geometry_from_wkb_hex(value: object, field_name: str) -> BaseGeometry | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ValueError(f"{field_name} must be WKB hex or None")
    try:
        return wkb.loads(value, hex=True)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} contains invalid WKB hex") from exc


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("JSON records cannot contain NaN or infinite numbers")
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return _require_aware_datetime(value, "datetime").isoformat()
    if isinstance(value, BaseGeometry):
        return _geometry_to_wkb_hex(value)
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("JSON record mapping keys must be strings")
            result[key] = _json_safe(item)
        return result
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    raise TypeError(f"Unsupported JSON record value: {type(value).__name__}")


def _mapping_copy(value: object, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{field_name} must be a mapping")
    result = _json_safe(value)
    assert isinstance(result, dict)
    return result


def _record_mapping(record: object, model_name: str) -> Mapping[str, Any]:
    if not isinstance(record, Mapping):
        raise TypeError(f"{model_name} record must be a mapping")
    return record


def _transition_status(current: DesignStatus, target: DesignStatus | str) -> DesignStatus:
    new_status = _as_enum(target, DesignStatus, "design_status")
    if new_status is DesignStatus.PUBLISHED and current is not DesignStatus.APPROVED:
        raise ValueError("只有 APPROVED 才能 PUBLISHED")
    if new_status not in _ALLOWED_TRANSITIONS[current]:
        allowed = ", ".join(sorted(item.value for item in _ALLOWED_TRANSITIONS[current])) or "none"
        raise ValueError(
            f"Illegal design status transition: {current.value} -> {new_status.value}; "
            f"allowed: {allowed}"
        )
    return new_status


@dataclass
class ConstraintResult:
    rule_id: str
    status: ConstraintStatus
    hard_constraint: bool
    message: str = ""
    candidate_ids: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rule_id = _require_text(self.rule_id, "rule_id")
        self.status = _as_enum(self.status, ConstraintStatus, "status")
        if not isinstance(self.hard_constraint, bool):
            raise TypeError("hard_constraint must be a boolean")
        if not isinstance(self.message, str):
            raise TypeError("message must be a string")
        self.candidate_ids = _require_string_list(
            self.candidate_ids, "candidate_ids", allow_empty=True
        )
        self.details = _mapping_copy(self.details, "details")

    def to_record(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "status": self.status.value,
            "hard_constraint": self.hard_constraint,
            "message": self.message,
            "candidate_ids": list(self.candidate_ids),
            "details": _json_safe(self.details),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> ConstraintResult:
        data = _record_mapping(record, cls.__name__)
        return cls(
            rule_id=data["rule_id"],
            status=data["status"],
            hard_constraint=data["hard_constraint"],
            message=data.get("message", ""),
            candidate_ids=list(data.get("candidate_ids", [])),
            details=dict(data.get("details", {})),
        )


@dataclass
class CandidateObject:
    scenario_id: str
    candidate_id: str
    candidate_kind: CandidateKind
    feature_type: str
    source_objects: list[str]
    generation_rule: str
    design_reason: str
    input_version: str
    rule_version: str
    confidence: float
    review_required: bool = True
    constraint_results: list[ConstraintResult] = field(default_factory=list)
    design_status: DesignStatus = DesignStatus.CANDIDATE
    original_geometry: BaseGeometry | None = None
    proposed_geometry: BaseGeometry | None = None
    code: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    extensions: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.scenario_id = _require_text(self.scenario_id, "scenario_id")
        self.candidate_id = _require_text(self.candidate_id, "candidate_id")
        self.candidate_kind = _as_enum(self.candidate_kind, CandidateKind, "candidate_kind")
        self.feature_type = _require_text(self.feature_type, "feature_type")
        self.source_objects = _require_string_list(self.source_objects, "source_objects")
        self.generation_rule = _require_text(self.generation_rule, "generation_rule")
        self.design_reason = _require_text(self.design_reason, "design_reason")
        self.input_version = _require_text(self.input_version, "input_version")
        self.rule_version = _require_text(self.rule_version, "rule_version")
        self.confidence = _require_confidence(self.confidence)
        if not isinstance(self.review_required, bool):
            raise TypeError("review_required must be a boolean")
        if not isinstance(self.constraint_results, (list, tuple)) or not all(
            isinstance(item, ConstraintResult) for item in self.constraint_results
        ):
            raise ValueError("constraint_results must contain ConstraintResult values")
        self.constraint_results = list(self.constraint_results)
        self.design_status = _as_enum(self.design_status, DesignStatus, "design_status")
        self.original_geometry = _require_geometry(self.original_geometry, "original_geometry")
        self.proposed_geometry = _require_geometry(self.proposed_geometry, "proposed_geometry")
        if self.code is not None:
            self.code = _require_text(self.code, "code")
        self.attributes = _mapping_copy(self.attributes, "attributes")
        self.extensions = _mapping_copy(self.extensions, "extensions")

    def transition_to(self, status: DesignStatus | str) -> None:
        self.design_status = _transition_status(self.design_status, status)

    def to_record(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "candidate_id": self.candidate_id,
            "candidate_kind": self.candidate_kind.value,
            "feature_type": self.feature_type,
            "source_objects": list(self.source_objects),
            "generation_rule": self.generation_rule,
            "design_reason": self.design_reason,
            "input_version": self.input_version,
            "rule_version": self.rule_version,
            "confidence": self.confidence,
            "review_required": self.review_required,
            "constraint_results": [item.to_record() for item in self.constraint_results],
            "design_status": self.design_status.value,
            "original_geometry_wkb": _geometry_to_wkb_hex(self.original_geometry),
            "proposed_geometry_wkb": _geometry_to_wkb_hex(self.proposed_geometry),
            "code": self.code,
            "attributes": _json_safe(self.attributes),
            "extensions": _json_safe(self.extensions),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> CandidateObject:
        data = _record_mapping(record, cls.__name__)
        return cls(
            scenario_id=data["scenario_id"],
            candidate_id=data["candidate_id"],
            candidate_kind=data["candidate_kind"],
            feature_type=data["feature_type"],
            source_objects=list(data["source_objects"]),
            generation_rule=data["generation_rule"],
            design_reason=data["design_reason"],
            input_version=data["input_version"],
            rule_version=data["rule_version"],
            confidence=data["confidence"],
            review_required=data.get("review_required", True),
            constraint_results=[
                ConstraintResult.from_record(item)
                for item in data.get("constraint_results", [])
            ],
            design_status=data.get("design_status", DesignStatus.CANDIDATE.value),
            original_geometry=_geometry_from_wkb_hex(
                data.get("original_geometry_wkb"), "original_geometry_wkb"
            ),
            proposed_geometry=_geometry_from_wkb_hex(
                data.get("proposed_geometry_wkb"), "proposed_geometry_wkb"
            ),
            code=data.get("code"),
            attributes=dict(data.get("attributes", {})),
            extensions=dict(data.get("extensions", {})),
        )


@dataclass
class CandidateRelation:
    scenario_id: str
    candidate_id: str
    candidate_kind: CandidateKind
    relation_type: str
    source_object_id: str
    target_object_id: str
    source_objects: list[str]
    generation_rule: str
    design_reason: str
    input_version: str
    rule_version: str
    confidence: float
    review_required: bool = True
    constraint_results: list[ConstraintResult] = field(default_factory=list)
    design_status: DesignStatus = DesignStatus.CANDIDATE
    attributes: dict[str, Any] = field(default_factory=dict)
    extensions: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.scenario_id = _require_text(self.scenario_id, "scenario_id")
        self.candidate_id = _require_text(self.candidate_id, "candidate_id")
        self.candidate_kind = _as_enum(self.candidate_kind, CandidateKind, "candidate_kind")
        self.relation_type = _require_text(self.relation_type, "relation_type")
        self.source_object_id = _require_text(self.source_object_id, "source_object_id")
        self.target_object_id = _require_text(self.target_object_id, "target_object_id")
        self.source_objects = _require_string_list(self.source_objects, "source_objects")
        self.generation_rule = _require_text(self.generation_rule, "generation_rule")
        self.design_reason = _require_text(self.design_reason, "design_reason")
        self.input_version = _require_text(self.input_version, "input_version")
        self.rule_version = _require_text(self.rule_version, "rule_version")
        self.confidence = _require_confidence(self.confidence)
        if not isinstance(self.review_required, bool):
            raise TypeError("review_required must be a boolean")
        if not isinstance(self.constraint_results, (list, tuple)) or not all(
            isinstance(item, ConstraintResult) for item in self.constraint_results
        ):
            raise ValueError("constraint_results must contain ConstraintResult values")
        self.constraint_results = list(self.constraint_results)
        self.design_status = _as_enum(self.design_status, DesignStatus, "design_status")
        self.attributes = _mapping_copy(self.attributes, "attributes")
        self.extensions = _mapping_copy(self.extensions, "extensions")

    def transition_to(self, status: DesignStatus | str) -> None:
        self.design_status = _transition_status(self.design_status, status)

    def to_record(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "candidate_id": self.candidate_id,
            "candidate_kind": self.candidate_kind.value,
            "relation_type": self.relation_type,
            "source_object_id": self.source_object_id,
            "target_object_id": self.target_object_id,
            "source_objects": list(self.source_objects),
            "generation_rule": self.generation_rule,
            "design_reason": self.design_reason,
            "input_version": self.input_version,
            "rule_version": self.rule_version,
            "confidence": self.confidence,
            "review_required": self.review_required,
            "constraint_results": [item.to_record() for item in self.constraint_results],
            "design_status": self.design_status.value,
            "attributes": _json_safe(self.attributes),
            "extensions": _json_safe(self.extensions),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> CandidateRelation:
        data = _record_mapping(record, cls.__name__)
        return cls(
            scenario_id=data["scenario_id"],
            candidate_id=data["candidate_id"],
            candidate_kind=data["candidate_kind"],
            relation_type=data["relation_type"],
            source_object_id=data["source_object_id"],
            target_object_id=data["target_object_id"],
            source_objects=list(data["source_objects"]),
            generation_rule=data["generation_rule"],
            design_reason=data["design_reason"],
            input_version=data["input_version"],
            rule_version=data["rule_version"],
            confidence=data["confidence"],
            review_required=data.get("review_required", True),
            constraint_results=[
                ConstraintResult.from_record(item)
                for item in data.get("constraint_results", [])
            ],
            design_status=data.get("design_status", DesignStatus.CANDIDATE.value),
            attributes=dict(data.get("attributes", {})),
            extensions=dict(data.get("extensions", {})),
        )


@dataclass
class Scenario:
    scenario_id: str
    mode: DesignMode
    spatial_status: SpatialStatus
    input_version: str
    rule_version: str
    input_manifest_ref: str
    profile: str
    candidate_objects: list[CandidateObject] = field(default_factory=list)
    candidate_relations: list[CandidateRelation] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = MODEL_SCHEMA_VERSION

    def __post_init__(self) -> None:
        self.scenario_id = _require_text(self.scenario_id, "scenario_id")
        self.mode = _as_enum(self.mode, DesignMode, "mode")
        self.spatial_status = _as_enum(self.spatial_status, SpatialStatus, "spatial_status")
        self.input_version = _require_text(self.input_version, "input_version")
        self.rule_version = _require_text(self.rule_version, "rule_version")
        self.input_manifest_ref = _require_text(self.input_manifest_ref, "input_manifest_ref")
        self.profile = _require_text(self.profile, "profile")
        self.schema_version = _require_text(self.schema_version, "schema_version")
        if not isinstance(self.candidate_objects, (list, tuple)) or not all(
            isinstance(item, CandidateObject) for item in self.candidate_objects
        ):
            raise ValueError("candidate_objects must contain CandidateObject values")
        if not isinstance(self.candidate_relations, (list, tuple)) or not all(
            isinstance(item, CandidateRelation) for item in self.candidate_relations
        ):
            raise ValueError("candidate_relations must contain CandidateRelation values")
        self.candidate_objects = list(self.candidate_objects)
        self.candidate_relations = list(self.candidate_relations)
        all_candidates = [*self.candidate_objects, *self.candidate_relations]
        mismatched = [item.candidate_id for item in all_candidates if item.scenario_id != self.scenario_id]
        if mismatched:
            raise ValueError(f"candidate scenario_id does not match Scenario: {mismatched}")
        candidate_ids = [item.candidate_id for item in all_candidates]
        if len(candidate_ids) != len(set(candidate_ids)):
            raise ValueError("candidate_id values must be unique within a Scenario")
        self.metadata = _mapping_copy(self.metadata, "metadata")

    def to_record(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "scenario_id": self.scenario_id,
            "mode": self.mode.value,
            "spatial_status": self.spatial_status.value,
            "input_version": self.input_version,
            "rule_version": self.rule_version,
            "input_manifest_ref": self.input_manifest_ref,
            "profile": self.profile,
            "candidate_objects": [item.to_record() for item in self.candidate_objects],
            "candidate_relations": [item.to_record() for item in self.candidate_relations],
            "metadata": _json_safe(self.metadata),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> Scenario:
        data = _record_mapping(record, cls.__name__)
        return cls(
            scenario_id=data["scenario_id"],
            mode=data["mode"],
            spatial_status=data["spatial_status"],
            input_version=data["input_version"],
            rule_version=data["rule_version"],
            input_manifest_ref=data["input_manifest_ref"],
            profile=data["profile"],
            candidate_objects=[
                CandidateObject.from_record(item)
                for item in data.get("candidate_objects", [])
            ],
            candidate_relations=[
                CandidateRelation.from_record(item)
                for item in data.get("candidate_relations", [])
            ],
            metadata=dict(data.get("metadata", {})),
            schema_version=data.get("schema_version", MODEL_SCHEMA_VERSION),
        )


@dataclass
class ScoreBreakdown:
    components: dict[str, float | None]
    eligible: bool
    total_score: float | None = None
    ineligible_reasons: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.components, Mapping):
            raise TypeError("components must be a mapping")
        normalized: dict[str, float | None] = {}
        for key, value in self.components.items():
            name = _require_text(key, "component name")
            if value is None:
                normalized[name] = None
            elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"score component {name} must be a finite number or None")
            else:
                normalized[name] = float(value)
        self.components = normalized
        if not isinstance(self.eligible, bool):
            raise TypeError("eligible must be a boolean")
        if self.total_score is not None:
            if (
                isinstance(self.total_score, bool)
                or not isinstance(self.total_score, (int, float))
                or not math.isfinite(self.total_score)
            ):
                raise ValueError("total_score must be a finite number or None")
            self.total_score = float(self.total_score)
        if not self.eligible and self.total_score is not None:
            raise ValueError("ineligible score breakdown must have total_score=None")
        self.ineligible_reasons = _require_string_list(
            self.ineligible_reasons, "ineligible_reasons", allow_empty=True
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "components": dict(self.components),
            "eligible": self.eligible,
            "total_score": self.total_score,
            "ineligible_reasons": list(self.ineligible_reasons),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> ScoreBreakdown:
        data = _record_mapping(record, cls.__name__)
        return cls(
            components=dict(data["components"]),
            eligible=data["eligible"],
            total_score=data.get("total_score"),
            ineligible_reasons=list(data.get("ineligible_reasons", [])),
        )


@dataclass
class ReviewDecision:
    decision_id: str
    scenario_id: str
    candidate_id: str
    from_status: DesignStatus
    to_status: DesignStatus
    actor: str
    reason: str
    decided_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)
    affected_object_ids: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.decision_id = _require_text(self.decision_id, "decision_id")
        self.scenario_id = _require_text(self.scenario_id, "scenario_id")
        self.candidate_id = _require_text(self.candidate_id, "candidate_id")
        self.from_status = _as_enum(self.from_status, DesignStatus, "from_status")
        self.to_status = _as_enum(self.to_status, DesignStatus, "to_status")
        _transition_status(self.from_status, self.to_status)
        self.actor = _require_text(self.actor, "actor")
        self.reason = _require_text(self.reason, "reason")
        self.decided_at = _require_aware_datetime(self.decided_at, "decided_at")
        self.before = _mapping_copy(self.before, "before")
        self.after = _mapping_copy(self.after, "after")
        self.affected_object_ids = _require_string_list(
            self.affected_object_ids, "affected_object_ids", allow_empty=True
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "scenario_id": self.scenario_id,
            "candidate_id": self.candidate_id,
            "from_status": self.from_status.value,
            "to_status": self.to_status.value,
            "actor": self.actor,
            "reason": self.reason,
            "decided_at": self.decided_at.isoformat(),
            "before": _json_safe(self.before),
            "after": _json_safe(self.after),
            "affected_object_ids": list(self.affected_object_ids),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> ReviewDecision:
        data = _record_mapping(record, cls.__name__)
        return cls(
            decision_id=data["decision_id"],
            scenario_id=data["scenario_id"],
            candidate_id=data["candidate_id"],
            from_status=data["from_status"],
            to_status=data["to_status"],
            actor=data["actor"],
            reason=data["reason"],
            decided_at=_parse_datetime(data["decided_at"], "decided_at"),
            before=dict(data.get("before", {})),
            after=dict(data.get("after", {})),
            affected_object_ids=list(data.get("affected_object_ids", [])),
        )


@dataclass
class PublicationRecord:
    publication_id: str
    scenario_id: str
    candidate_id: str
    input_version: str
    actor: str
    published_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    published_code: str | None = None
    rollback_ref: str | None = None
    extensions: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.publication_id = _require_text(self.publication_id, "publication_id")
        self.scenario_id = _require_text(self.scenario_id, "scenario_id")
        self.candidate_id = _require_text(self.candidate_id, "candidate_id")
        self.input_version = _require_text(self.input_version, "input_version")
        self.actor = _require_text(self.actor, "actor")
        self.published_at = _require_aware_datetime(self.published_at, "published_at")
        if self.published_code is not None:
            self.published_code = _require_text(self.published_code, "published_code")
        if self.rollback_ref is not None:
            self.rollback_ref = _require_text(self.rollback_ref, "rollback_ref")
        self.extensions = _mapping_copy(self.extensions, "extensions")

    def to_record(self) -> dict[str, Any]:
        return {
            "publication_id": self.publication_id,
            "scenario_id": self.scenario_id,
            "candidate_id": self.candidate_id,
            "input_version": self.input_version,
            "actor": self.actor,
            "published_at": self.published_at.isoformat(),
            "published_code": self.published_code,
            "rollback_ref": self.rollback_ref,
            "extensions": _json_safe(self.extensions),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> PublicationRecord:
        data = _record_mapping(record, cls.__name__)
        return cls(
            publication_id=data["publication_id"],
            scenario_id=data["scenario_id"],
            candidate_id=data["candidate_id"],
            input_version=data["input_version"],
            actor=data["actor"],
            published_at=_parse_datetime(data["published_at"], "published_at"),
            published_code=data.get("published_code"),
            rollback_ref=data.get("rollback_ref"),
            extensions=dict(data.get("extensions", {})),
        )


@dataclass
class ConversionFeedback:
    feedback_id: str
    scenario_id: str
    source_objects: list[str]
    original_result: dict[str, Any]
    proposed_correction: dict[str, Any]
    evidence: list[dict[str, Any]]
    applicability_scope: str
    human_decision: str | None = None
    extensions: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.feedback_id = _require_text(self.feedback_id, "feedback_id")
        self.scenario_id = _require_text(self.scenario_id, "scenario_id")
        self.source_objects = _require_string_list(self.source_objects, "source_objects")
        self.original_result = _mapping_copy(self.original_result, "original_result")
        self.proposed_correction = _mapping_copy(
            self.proposed_correction, "proposed_correction"
        )
        if not isinstance(self.evidence, (list, tuple)) or not all(
            isinstance(item, Mapping) for item in self.evidence
        ):
            raise ValueError("evidence must contain mapping values")
        self.evidence = [_mapping_copy(item, "evidence item") for item in self.evidence]
        if not self.evidence:
            raise ValueError("evidence must contain at least one item")
        self.applicability_scope = _require_text(
            self.applicability_scope, "applicability_scope"
        )
        if self.human_decision is not None:
            self.human_decision = _require_text(self.human_decision, "human_decision")
        self.extensions = _mapping_copy(self.extensions, "extensions")

    def to_record(self) -> dict[str, Any]:
        return {
            "feedback_id": self.feedback_id,
            "scenario_id": self.scenario_id,
            "source_objects": list(self.source_objects),
            "original_result": _json_safe(self.original_result),
            "proposed_correction": _json_safe(self.proposed_correction),
            "evidence": _json_safe(self.evidence),
            "applicability_scope": self.applicability_scope,
            "human_decision": self.human_decision,
            "extensions": _json_safe(self.extensions),
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> ConversionFeedback:
        data = _record_mapping(record, cls.__name__)
        return cls(
            feedback_id=data["feedback_id"],
            scenario_id=data["scenario_id"],
            source_objects=list(data["source_objects"]),
            original_result=dict(data["original_result"]),
            proposed_correction=dict(data["proposed_correction"]),
            evidence=[dict(item) for item in data["evidence"]],
            applicability_scope=data["applicability_scope"],
            human_decision=data.get("human_decision"),
            extensions=dict(data.get("extensions", {})),
        )


__all__ = [
    "MODEL_SCHEMA_VERSION",
    "CandidateKind",
    "CandidateObject",
    "CandidateRelation",
    "ConstraintResult",
    "ConstraintStatus",
    "ConversionFeedback",
    "DesignMode",
    "DesignStatus",
    "PublicationRecord",
    "ReviewDecision",
    "Scenario",
    "ScoreBreakdown",
    "SpatialStatus",
]
