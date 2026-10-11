"""Deterministic engineering evaluation for frozen candidate evidence."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
from statistics import fmean, pstdev
from typing import TypeVar

from .candidate_evidence import (
    CandidateEngineeringSnapshot,
    CapacityEvidenceStatus,
    EngineeringFactStatus,
    RouteEvidenceStatus,
)
from .candidate_freeze import AssignmentScope, FrozenCandidatePackage
from .stages import StageContractError

EVALUATION_SCHEMA_VERSION = "1.0"
_EnumT = TypeVar("_EnumT", bound=Enum)


class CandidateMetricCategory(str, Enum):
    HARD_GATE = "HARD_GATE"
    QUALITY = "QUALITY"
    DATA_COMPLETENESS = "DATA_COMPLETENESS"


class NormalizationDirection(str, Enum):
    HIGHER_IS_BETTER = "HIGHER_IS_BETTER"
    LOWER_IS_BETTER = "LOWER_IS_BETTER"


def _digest(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


def _sha(value: object, field: str) -> str:
    normalized = str(value).strip().upper()
    if not re.fullmatch(r"[0-9A-F]{64}", normalized):
        raise StageContractError("STAGE_DIGEST_INVALID", field=field)
    return normalized


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StageContractError("CANDIDATE_METRIC_FIELD_INVALID", field=field)
    return value.strip()


def _optional_text(value: object, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _enum(value: _EnumT | str, kind: type[_EnumT], field: str) -> _EnumT:
    if isinstance(value, kind):
        return value
    try:
        return kind(str(value).strip().upper())
    except (TypeError, ValueError) as exc:
        raise StageContractError("CANDIDATE_METRIC_ENUM_INVALID", field=field) from exc


def _number(value: object, field: str) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StageContractError("CANDIDATE_METRIC_VALUE_INVALID", field=field)
    if not math.isfinite(float(value)):
        raise StageContractError("CANDIDATE_METRIC_VALUE_INVALID", field=field)
    return value


def _refs(values: object, field: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(values, (tuple, list)):
        raise StageContractError("CANDIDATE_METRIC_FIELD_INVALID", field=field)
    normalized = tuple(sorted({_text(item, field) for item in values}))
    if not normalized and not allow_empty:
        raise StageContractError("CANDIDATE_METRIC_FIELD_INVALID", field=field)
    return normalized


@dataclass(frozen=True)
class MetricNormalizationRule:
    metric_code: str
    direction: NormalizationDirection
    lower_bound: float
    upper_bound: float
    rule_refs: tuple[str, ...]
    rule_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "metric_code": self.metric_code,
            "direction": self.direction.value,
            "lower_bound": self.lower_bound,
            "upper_bound": self.upper_bound,
            "rule_refs": list(self.rule_refs),
        }

    @staticmethod
    def _normalize(
        metric_code: object,
        direction: object,
        lower_bound: object,
        upper_bound: object,
        rule_refs: object,
    ) -> dict[str, object]:
        try:
            lower = _number(lower_bound, "lower_bound")
            upper = _number(upper_bound, "upper_bound")
        except StageContractError as exc:
            raise StageContractError(
                "CANDIDATE_NORMALIZATION_BOUNDS_INVALID"
            ) from exc
        if lower is None or upper is None or float(lower) >= float(upper):
            raise StageContractError("CANDIDATE_NORMALIZATION_BOUNDS_INVALID")
        return {
            "metric_code": _text(metric_code, "metric_code"),
            "direction": _enum(
                direction, NormalizationDirection, "direction"
            ).value,
            "lower_bound": float(lower),
            "upper_bound": float(upper),
            "rule_refs": list(_refs(rule_refs, "rule_refs")),
        }

    def __post_init__(self) -> None:
        record = self._normalize(
            self.metric_code,
            self.direction,
            self.lower_bound,
            self.upper_bound,
            self.rule_refs,
        )
        object.__setattr__(
            self, "direction", NormalizationDirection(str(record["direction"]))
        )
        object.__setattr__(self, "lower_bound", float(record["lower_bound"]))
        object.__setattr__(self, "upper_bound", float(record["upper_bound"]))
        object.__setattr__(self, "rule_refs", tuple(record["rule_refs"]))
        if _sha(self.rule_digest, "rule_digest") != _digest(
            self._business_record()
        ):
            raise StageContractError("CANDIDATE_NORMALIZATION_DIGEST_MISMATCH")

    @classmethod
    def create(
        cls,
        metric_code: str,
        direction: NormalizationDirection | str,
        lower_bound: float,
        upper_bound: float,
        rule_refs: tuple[str, ...],
    ) -> MetricNormalizationRule:
        record = cls._normalize(
            metric_code, direction, lower_bound, upper_bound, rule_refs
        )
        return cls(
            metric_code=str(record["metric_code"]),
            direction=NormalizationDirection(str(record["direction"])),
            lower_bound=float(record["lower_bound"]),
            upper_bound=float(record["upper_bound"]),
            rule_refs=tuple(record["rule_refs"]),
            rule_digest=_digest(record),
        )

    def normalize(self, value: float) -> float:
        normalized = _number(value, "normalization_value")
        if normalized is None:
            raise StageContractError("CANDIDATE_METRIC_VALUE_INVALID")
        ratio = (float(normalized) - self.lower_bound) / (
            self.upper_bound - self.lower_bound
        )
        clamped = min(1.0, max(0.0, ratio))
        if self.direction is NormalizationDirection.LOWER_IS_BETTER:
            return 1.0 - clamped
        return clamped

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "rule_digest": self.rule_digest}


@dataclass(frozen=True)
class CandidateScoringPolicy:
    policy_id: str
    project_id: str
    detail_level: str
    assignment_scope: AssignmentScope
    metric_weights: tuple[tuple[str, float], ...]
    required_metric_codes: tuple[str, ...]
    normalization_rules: tuple[MetricNormalizationRule, ...]
    authority: str
    rule_refs: tuple[str, ...]
    policy_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "policy_id": self.policy_id,
            "project_id": self.project_id,
            "detail_level": self.detail_level,
            "assignment_scope": self.assignment_scope.value,
            "metric_weights": [list(item) for item in self.metric_weights],
            "required_metric_codes": list(self.required_metric_codes),
            "normalization_rules": [
                item.to_record() for item in self.normalization_rules
            ],
            "authority": self.authority,
            "rule_refs": list(self.rule_refs),
        }

    @staticmethod
    def _normalize(
        *,
        policy_id: object,
        project_id: object,
        detail_level: object,
        assignment_scope: object,
        metric_weights: object,
        required_metric_codes: object,
        normalization_rules: object,
        authority: object,
        rule_refs: object,
    ) -> dict[str, object]:
        try:
            scope = (
                assignment_scope
                if isinstance(assignment_scope, AssignmentScope)
                else AssignmentScope(str(assignment_scope).strip().upper())
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID") from exc
        if not isinstance(metric_weights, (tuple, list)) or not metric_weights:
            raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
        weights: list[tuple[str, float]] = []
        for item in metric_weights:
            if not isinstance(item, (tuple, list)) or len(item) != 2:
                raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
            code = _text(item[0], "metric_weight_code")
            weight = item[1]
            if (
                isinstance(weight, bool)
                or not isinstance(weight, (int, float))
                or not math.isfinite(float(weight))
                or float(weight) < 0.0
            ):
                raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
            weights.append((code, float(weight)))
        weight_codes = [item[0] for item in weights]
        if len(weight_codes) != len(set(weight_codes)) or sum(
            item[1] for item in weights
        ) <= 0.0:
            raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
        required = _refs(required_metric_codes, "required_metric_codes")
        if not set(weight_codes) <= set(required):
            raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
        if not isinstance(normalization_rules, (tuple, list)) or not all(
            isinstance(item, MetricNormalizationRule) for item in normalization_rules
        ):
            raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
        rules = tuple(sorted(normalization_rules, key=lambda item: item.metric_code))
        rule_codes = [item.metric_code for item in rules]
        if len(rule_codes) != len(set(rule_codes)) or set(rule_codes) != set(required):
            raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
        return {
            "policy_id": _text(policy_id, "policy_id"),
            "project_id": _text(project_id, "project_id"),
            "detail_level": _text(detail_level, "detail_level").upper(),
            "assignment_scope": scope,
            "metric_weights": tuple(sorted(weights)),
            "required_metric_codes": required,
            "normalization_rules": rules,
            "authority": _text(authority, "authority"),
            "rule_refs": _refs(rule_refs, "rule_refs"),
        }

    def __post_init__(self) -> None:
        normalized = self._normalize(
            policy_id=self.policy_id,
            project_id=self.project_id,
            detail_level=self.detail_level,
            assignment_scope=self.assignment_scope,
            metric_weights=self.metric_weights,
            required_metric_codes=self.required_metric_codes,
            normalization_rules=self.normalization_rules,
            authority=self.authority,
            rule_refs=self.rule_refs,
        )
        for field in (
            "policy_id",
            "project_id",
            "detail_level",
            "assignment_scope",
            "metric_weights",
            "required_metric_codes",
            "normalization_rules",
            "authority",
            "rule_refs",
        ):
            object.__setattr__(self, field, normalized[field])
        if _sha(self.policy_digest, "policy_digest") != _digest(
            self._business_record()
        ):
            raise StageContractError("CANDIDATE_SCORING_POLICY_DIGEST_MISMATCH")

    @classmethod
    def create(cls, **values: object) -> CandidateScoringPolicy:
        normalized = cls._normalize(**values)
        record = {
            **normalized,
            "assignment_scope": normalized["assignment_scope"].value,
            "metric_weights": [list(item) for item in normalized["metric_weights"]],
            "required_metric_codes": list(normalized["required_metric_codes"]),
            "normalization_rules": [
                item.to_record() for item in normalized["normalization_rules"]
            ],
            "rule_refs": list(normalized["rule_refs"]),
        }
        return cls(**normalized, policy_digest=_digest(record))

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "policy_digest": self.policy_digest}


@dataclass(frozen=True)
class CandidateMetric:
    code: str
    category: CandidateMetricCategory
    status: EngineeringFactStatus
    hard: bool
    raw_value: int | float | None
    unit: str
    numerator: int | float | None
    denominator: int | float | None
    normalized_value: float | None
    basis: str
    rule_refs: tuple[str, ...]
    unavailable_code: str | None
    metric_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "code": self.code,
            "category": self.category.value,
            "status": self.status.value,
            "hard": self.hard,
            "raw_value": self.raw_value,
            "unit": self.unit,
            "numerator": self.numerator,
            "denominator": self.denominator,
            "normalized_value": self.normalized_value,
            "basis": self.basis,
            "rule_refs": list(self.rule_refs),
            "unavailable_code": self.unavailable_code,
        }

    @staticmethod
    def _normalize(
        *,
        code: object,
        category: object,
        status: object,
        hard: object,
        raw_value: object,
        unit: object,
        numerator: object,
        denominator: object,
        normalized_value: object,
        basis: object,
        rule_refs: object,
        unavailable_code: object,
    ) -> dict[str, object]:
        normalized_status = _enum(status, EngineeringFactStatus, "status")
        if not isinstance(hard, bool):
            raise StageContractError("CANDIDATE_METRIC_VALUE_INVALID", field="hard")
        normalized_unavailable = _optional_text(
            unavailable_code, "unavailable_code"
        )
        if normalized_status in {
            EngineeringFactStatus.UNVERIFIABLE,
            EngineeringFactStatus.NOT_APPLICABLE,
        }:
            if normalized_unavailable is None:
                raise StageContractError("CANDIDATE_METRIC_UNAVAILABLE_CODE_REQUIRED")
        elif normalized_unavailable is not None:
            raise StageContractError("CANDIDATE_METRIC_UNAVAILABLE_CODE_INVALID")
        normalized_denominator = _number(denominator, "denominator")
        if normalized_denominator is not None and float(normalized_denominator) <= 0:
            raise StageContractError(
                "CANDIDATE_METRIC_VALUE_INVALID", field="denominator"
            )
        normalized_normalized = _number(normalized_value, "normalized_value")
        if normalized_normalized is not None and not 0.0 <= float(
            normalized_normalized
        ) <= 1.0:
            raise StageContractError(
                "CANDIDATE_METRIC_VALUE_INVALID", field="normalized_value"
            )
        return {
            "code": _text(code, "code"),
            "category": _enum(category, CandidateMetricCategory, "category").value,
            "status": normalized_status.value,
            "hard": hard,
            "raw_value": _number(raw_value, "raw_value"),
            "unit": _text(unit, "unit"),
            "numerator": _number(numerator, "numerator"),
            "denominator": normalized_denominator,
            "normalized_value": (
                None
                if normalized_normalized is None
                else float(normalized_normalized)
            ),
            "basis": _text(basis, "basis"),
            "rule_refs": list(_refs(rule_refs, "rule_refs")),
            "unavailable_code": normalized_unavailable,
        }

    def __post_init__(self) -> None:
        normalized = self._normalize(
            code=self.code,
            category=self.category,
            status=self.status,
            hard=self.hard,
            raw_value=self.raw_value,
            unit=self.unit,
            numerator=self.numerator,
            denominator=self.denominator,
            normalized_value=self.normalized_value,
            basis=self.basis,
            rule_refs=self.rule_refs,
            unavailable_code=self.unavailable_code,
        )
        object.__setattr__(
            self, "category", CandidateMetricCategory(str(normalized["category"]))
        )
        object.__setattr__(
            self, "status", EngineeringFactStatus(str(normalized["status"]))
        )
        object.__setattr__(self, "rule_refs", tuple(normalized["rule_refs"]))
        if _sha(self.metric_digest, "metric_digest") != _digest(
            self._business_record()
        ):
            raise StageContractError("CANDIDATE_METRIC_DIGEST_MISMATCH")

    @classmethod
    def create(cls, **values: object) -> CandidateMetric:
        record = cls._normalize(**values)
        return cls(
            code=str(record["code"]),
            category=CandidateMetricCategory(str(record["category"])),
            status=EngineeringFactStatus(str(record["status"])),
            hard=bool(record["hard"]),
            raw_value=record["raw_value"],
            unit=str(record["unit"]),
            numerator=record["numerator"],
            denominator=record["denominator"],
            normalized_value=record["normalized_value"],
            basis=str(record["basis"]),
            rule_refs=tuple(record["rule_refs"]),
            unavailable_code=record["unavailable_code"],
            metric_digest=_digest(record),
        )

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "metric_digest": self.metric_digest}


@dataclass(frozen=True)
class CandidateEngineeringScorecard:
    adapter_id: str
    project_id: str
    scenario_id: str
    public_digest: str
    option_key: str
    detail_level: str
    assignment_scope: AssignmentScope
    candidate_package_digest: str
    snapshot_digest: str
    metrics: tuple[CandidateMetric, ...]
    structurally_valid: bool
    engineering_eligible: bool
    approval_ready: bool
    hard_failure_codes: tuple[str, ...]
    hard_unverifiable_codes: tuple[str, ...]
    warning_codes: tuple[str, ...]
    unavailable_codes: tuple[str, ...]
    required_metric_codes: tuple[str, ...]
    policy_id: str | None
    policy_digest: str | None
    total_score: float | None
    rank: int | None
    construction_grade: bool
    scorecard_digest: str
    schema_version: str = EVALUATION_SCHEMA_VERSION

    def _business_record(self) -> dict[str, object]:
        return {
            "schema_version": EVALUATION_SCHEMA_VERSION,
            "adapter_id": self.adapter_id,
            "project_id": self.project_id,
            "scenario_id": self.scenario_id,
            "public_digest": self.public_digest,
            "option_key": self.option_key,
            "detail_level": self.detail_level,
            "assignment_scope": self.assignment_scope.value,
            "candidate_package_digest": self.candidate_package_digest,
            "snapshot_digest": self.snapshot_digest,
            "metrics": [item.to_record() for item in self.metrics],
            "structurally_valid": self.structurally_valid,
            "engineering_eligible": self.engineering_eligible,
            "approval_ready": self.approval_ready,
            "hard_failure_codes": list(self.hard_failure_codes),
            "hard_unverifiable_codes": list(self.hard_unverifiable_codes),
            "warning_codes": list(self.warning_codes),
            "unavailable_codes": list(self.unavailable_codes),
            "required_metric_codes": list(self.required_metric_codes),
            "policy_id": self.policy_id,
            "policy_digest": self.policy_digest,
            "total_score": self.total_score,
            "rank": self.rank,
            "construction_grade": False,
        }

    def __post_init__(self) -> None:
        if self.schema_version != EVALUATION_SCHEMA_VERSION:
            raise StageContractError("CANDIDATE_SCORECARD_SCHEMA_INVALID")
        for field in (
            "adapter_id",
            "project_id",
            "scenario_id",
            "option_key",
            "detail_level",
        ):
            object.__setattr__(self, field, _text(getattr(self, field), field))
        object.__setattr__(self, "public_digest", _sha(self.public_digest, "public_digest"))
        object.__setattr__(
            self,
            "candidate_package_digest",
            _sha(self.candidate_package_digest, "candidate_package_digest"),
        )
        object.__setattr__(self, "snapshot_digest", _sha(self.snapshot_digest, "snapshot_digest"))
        try:
            scope = (
                self.assignment_scope
                if isinstance(self.assignment_scope, AssignmentScope)
                else AssignmentScope(str(self.assignment_scope).strip().upper())
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError("CANDIDATE_SCORECARD_SCOPE_INVALID") from exc
        object.__setattr__(self, "assignment_scope", scope)
        metrics = tuple(sorted(self.metrics, key=lambda item: item.code))
        if not metrics or not all(isinstance(item, CandidateMetric) for item in metrics):
            raise StageContractError("CANDIDATE_SCORECARD_METRICS_INVALID")
        codes = [item.code for item in metrics]
        if len(codes) != len(set(codes)):
            raise StageContractError("CANDIDATE_SCORECARD_METRICS_DUPLICATE")
        object.__setattr__(self, "metrics", metrics)
        for field in ("structurally_valid", "engineering_eligible", "approval_ready"):
            if not isinstance(getattr(self, field), bool):
                raise StageContractError("CANDIDATE_SCORECARD_VALUE_INVALID", field=field)
        if self.approval_ready and not self.engineering_eligible:
            raise StageContractError("CANDIDATE_SCORECARD_STATE_INVALID")
        for field in (
            "hard_failure_codes",
            "hard_unverifiable_codes",
            "warning_codes",
            "unavailable_codes",
            "required_metric_codes",
        ):
            object.__setattr__(self, field, _refs(getattr(self, field), field, allow_empty=True))
        object.__setattr__(self, "policy_id", _optional_text(self.policy_id, "policy_id"))
        object.__setattr__(
            self,
            "policy_digest",
            None if self.policy_digest is None else _sha(self.policy_digest, "policy_digest"),
        )
        if (self.policy_id is None) != (self.policy_digest is None):
            raise StageContractError("CANDIDATE_SCORECARD_POLICY_INVALID")
        if self.policy_id is None and self.required_metric_codes:
            raise StageContractError("CANDIDATE_SCORECARD_POLICY_INVALID")
        if self.policy_id is not None and (
            not self.required_metric_codes
            or not set(self.required_metric_codes) <= set(codes)
        ):
            raise StageContractError("CANDIDATE_SCORECARD_POLICY_INVALID")
        total = _number(self.total_score, "total_score")
        if total is not None and not 0.0 <= float(total) <= 1.0:
            raise StageContractError(
                "CANDIDATE_SCORECARD_VALUE_INVALID", field="total_score"
            )
        object.__setattr__(self, "total_score", None if total is None else float(total))
        if self.rank is not None and (
            isinstance(self.rank, bool) or not isinstance(self.rank, int) or self.rank <= 0
        ):
            raise StageContractError("CANDIDATE_SCORECARD_VALUE_INVALID", field="rank")
        if self.policy_id is None and (self.total_score is not None or self.rank is not None):
            raise StageContractError("CANDIDATE_SCORECARD_POLICY_INVALID")
        if self.rank is not None and (
            self.total_score is None or not self.engineering_eligible
        ):
            raise StageContractError("CANDIDATE_SCORECARD_STATE_INVALID")
        if self.construction_grade:
            raise StageContractError("CONSTRUCTION_GRADE_FORBIDDEN")
        object.__setattr__(self, "construction_grade", False)
        if _sha(self.scorecard_digest, "scorecard_digest") != _digest(
            self._business_record()
        ):
            raise StageContractError("CANDIDATE_SCORECARD_DIGEST_MISMATCH")

    @classmethod
    def create(cls, **values: object) -> CandidateEngineeringScorecard:
        metrics = tuple(sorted(values.pop("metrics"), key=lambda item: item.code))
        business = {
            "schema_version": EVALUATION_SCHEMA_VERSION,
            **values,
            "metrics": metrics,
            "construction_grade": False,
        }
        record = {
            **business,
            "assignment_scope": business["assignment_scope"].value,
            "metrics": [item.to_record() for item in metrics],
            "hard_failure_codes": list(business["hard_failure_codes"]),
            "hard_unverifiable_codes": list(business["hard_unverifiable_codes"]),
            "warning_codes": list(business["warning_codes"]),
            "unavailable_codes": list(business["unavailable_codes"]),
            "required_metric_codes": list(business["required_metric_codes"]),
        }
        return cls(**business, scorecard_digest=_digest(record))

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "scorecard_digest": self.scorecard_digest}


def _metric(
    code: str,
    category: CandidateMetricCategory,
    status: EngineeringFactStatus,
    *,
    hard: bool,
    raw: float | None,
    unit: str,
    numerator: float | None = None,
    denominator: float | None = None,
    basis: str,
    unavailable: str | None = None,
    rules: tuple[str, ...] = ("SHARED-CANDIDATE-EVALUATION-001@1.0.0",),
) -> CandidateMetric:
    return CandidateMetric.create(
        code=code,
        category=category,
        status=status,
        hard=hard,
        raw_value=raw,
        unit=unit,
        numerator=numerator,
        denominator=denominator,
        normalized_value=None,
        basis=basis,
        rule_refs=rules,
        unavailable_code=unavailable,
    )


def _verify_scope(
    package: FrozenCandidatePackage, snapshot: CandidateEngineeringSnapshot
) -> None:
    if not isinstance(package, FrozenCandidatePackage) or not isinstance(
        snapshot, CandidateEngineeringSnapshot
    ):
        raise StageContractError("CANDIDATE_EVALUATION_ARTIFACT_INVALID")
    if package.package_digest != _digest(package._business_record()):
        raise StageContractError("CANDIDATE_FREEZE_DIGEST_MISMATCH")
    if snapshot.snapshot_digest != _digest(snapshot._business_record()):
        raise StageContractError("CANDIDATE_EVIDENCE_DIGEST_MISMATCH")
    package_scope = (
        package.adapter_id,
        package.project_id,
        package.scenario_id,
        package.public_digest,
        package.option_key,
        package.detail_level,
        package.assignment_scope,
        package.package_digest,
    )
    snapshot_scope = (
        snapshot.adapter_id,
        snapshot.project_id,
        snapshot.scenario_id,
        snapshot.public_digest,
        snapshot.option_key,
        snapshot.detail_level,
        snapshot.assignment_scope,
        snapshot.candidate_package_digest,
    )
    if package_scope != snapshot_scope:
        raise StageContractError("CANDIDATE_EVALUATION_SCOPE_MISMATCH")


def _hard_metrics(
    package: FrozenCandidatePackage, snapshot: CandidateEngineeringSnapshot
) -> list[CandidateMetric]:
    metrics: list[CandidateMetric] = []
    expected = {item.premise_id: item.expected_demand for item in snapshot.premise_demands}
    assigned: dict[str, int] = defaultdict(int)
    box_assigned: dict[str, int] = defaultdict(int)
    pair_ids: list[tuple[str, str]] = []
    relation_ids: list[str] = []
    for item in package.assignments:
        assigned[item.premise_id] += item.allocated_demand
        box_assigned[item.box_candidate_id] += item.allocated_demand
        pair_ids.append((item.premise_id, item.box_candidate_id))
        relation_ids.append(item.source_relation_id)
    demand_mismatches = sorted(
        key for key in set(expected) | set(assigned) if expected.get(key) != assigned.get(key)
    )
    expected_total = sum(expected.values())
    assigned_total = sum(assigned.values())
    metrics.append(
        _metric(
            "DEMAND_ASSIGNMENT_CONSERVATION",
            CandidateMetricCategory.HARD_GATE,
            EngineeringFactStatus.PASS if not demand_mismatches else EngineeringFactStatus.FAIL,
            hard=True,
            raw=len(demand_mismatches),
            unit="MISMATCH_COUNT",
            numerator=assigned_total,
            denominator=expected_total,
            basis="Assigned demand is compared by premise and in total with public expected demand.",
        )
    )
    duplicate_count = (len(pair_ids) - len(set(pair_ids))) + (
        len(relation_ids) - len(set(relation_ids))
    )
    metrics.append(
        _metric(
            "ASSIGNMENT_IDENTITY_UNIQUENESS",
            CandidateMetricCategory.HARD_GATE,
            EngineeringFactStatus.PASS if duplicate_count == 0 else EngineeringFactStatus.FAIL,
            hard=True,
            raw=duplicate_count,
            unit="DUPLICATE_COUNT",
            basis="Premise-box pairs and source relation identities must be unique.",
        )
    )
    boxes = {item.box_candidate_id: item for item in snapshot.boxes}
    box_mismatches = sorted(
        key
        for key in set(boxes) | set(box_assigned)
        if boxes.get(key) is None
        or box_assigned.get(key) != boxes[key].allocated_demand
    )
    metrics.append(
        _metric(
            "BOX_ALLOCATION_CONSERVATION",
            CandidateMetricCategory.HARD_GATE,
            EngineeringFactStatus.PASS if not box_mismatches else EngineeringFactStatus.FAIL,
            hard=True,
            raw=len(box_mismatches),
            unit="MISMATCH_COUNT",
            numerator=sum(box_assigned.values()),
            denominator=sum(item.allocated_demand for item in boxes.values()),
            basis="Each box allocation is compared with the sum of its frozen service assignments.",
        )
    )
    exceeded = [
        item
        for item in boxes.values()
        if item.capacity is not None and item.allocated_demand > item.capacity
    ]
    unknown = [
        item
        for item in boxes.values()
        if item.capacity_status is CapacityEvidenceStatus.UNKNOWN
    ]
    capacity_status = (
        EngineeringFactStatus.FAIL
        if exceeded
        else EngineeringFactStatus.UNVERIFIABLE
        if unknown
        else EngineeringFactStatus.PASS
    )
    metrics.append(
        _metric(
            "BOX_CAPACITY_COMPLIANCE",
            CandidateMetricCategory.HARD_GATE,
            capacity_status,
            hard=True,
            raw=None if unknown and not exceeded else len(exceeded),
            unit="EXCEEDED_BOX_COUNT",
            basis="Known and assumption-gated box capacities must not be exceeded.",
            unavailable="BOX_CAPACITY_UNKNOWN" if capacity_status is EngineeringFactStatus.UNVERIFIABLE else None,
        )
    )
    routes_by_box: dict[str, list[object]] = defaultdict(list)
    for item in snapshot.routes:
        routes_by_box[item.box_candidate_id].append(item)
    explicit_false_boxes = {
        box_id
        for box_id, routes in routes_by_box.items()
        if any(item.root_reachable is False for item in routes)
    }
    explicit_true_boxes = {
        box_id
        for box_id, routes in routes_by_box.items()
        if box_id not in explicit_false_boxes
        and any(item.root_reachable is True for item in routes)
    }
    reachability_missing = set(boxes) - explicit_true_boxes - explicit_false_boxes
    reachability_status = (
        EngineeringFactStatus.FAIL
        if explicit_false_boxes
        else EngineeringFactStatus.UNVERIFIABLE
        if reachability_missing
        else EngineeringFactStatus.PASS
    )
    metrics.append(
        _metric(
            "ROOT_REACHABILITY",
            CandidateMetricCategory.HARD_GATE,
            reachability_status,
            hard=True,
            raw=(
                len(explicit_false_boxes)
                if explicit_false_boxes
                else None
                if reachability_missing
                else 0
            ),
            unit="UNREACHABLE_BOX_COUNT",
            numerator=len(explicit_true_boxes),
            denominator=len(boxes),
            basis="Every service box requires explicit root-reachability evidence.",
            unavailable="ROOT_REACHABILITY_UNAVAILABLE" if reachability_status is EngineeringFactStatus.UNVERIFIABLE else None,
        )
    )
    complete_boxes = {
        box_id
        for box_id, routes in routes_by_box.items()
        if routes and all(item.route_status is RouteEvidenceStatus.EVIDENCE_BACKED for item in routes)
    }
    completeness_status = (
        EngineeringFactStatus.PASS
        if complete_boxes == set(boxes)
        else EngineeringFactStatus.UNVERIFIABLE
    )
    metrics.append(
        _metric(
            "ROUTE_COMPLETENESS",
            CandidateMetricCategory.HARD_GATE,
            completeness_status,
            hard=True,
            raw=None if completeness_status is EngineeringFactStatus.UNVERIFIABLE else 0,
            unit="INCOMPLETE_BOX_COUNT",
            numerator=len(complete_boxes),
            denominator=len(boxes),
            basis="Every service box must have only evidence-backed accepted route facts.",
            unavailable="ROUTE_COMPLETENESS_UNAVAILABLE" if completeness_status is EngineeringFactStatus.UNVERIFIABLE else None,
        )
    )
    constraint_groups: dict[str, list[object]] = defaultdict(list)
    for item in snapshot.constraints:
        constraint_groups[item.code].append(item)
    priority = {
        EngineeringFactStatus.PASS: 0,
        EngineeringFactStatus.NOT_APPLICABLE: 1,
        EngineeringFactStatus.UNVERIFIABLE: 2,
        EngineeringFactStatus.FAIL: 3,
        EngineeringFactStatus.ERROR: 4,
    }
    for code in ("SOURCE_IMMUTABILITY", "HIDDEN_TRUTH_ISOLATION"):
        facts = constraint_groups.get(code, [])
        status = (
            max((item.status for item in facts), key=priority.__getitem__)
            if facts
            else EngineeringFactStatus.UNVERIFIABLE
        )
        metrics.append(
            _metric(
                code,
                CandidateMetricCategory.HARD_GATE,
                status,
                hard=True,
                raw=1 if status is EngineeringFactStatus.PASS else 0 if status in {EngineeringFactStatus.FAIL, EngineeringFactStatus.ERROR} else None,
                unit="BOOLEAN",
                basis=f"Explicit {code} constraint evidence is required.",
                unavailable=f"{code}_EVIDENCE_MISSING" if status is EngineeringFactStatus.UNVERIFIABLE else None,
                rules=("SAFETY-CANDIDATE-EVALUATION-001@1.0.0",),
            )
        )
    construction_claims = int(package.construction_grade) + int(snapshot.construction_grade)
    metrics.append(
        _metric(
            "CONSTRUCTION_GRADE_FORBIDDEN",
            CandidateMetricCategory.HARD_GATE,
            EngineeringFactStatus.PASS if construction_claims == 0 else EngineeringFactStatus.FAIL,
            hard=True,
            raw=construction_claims,
            unit="ILLEGAL_CLAIM_COUNT",
            basis="Research candidate artifacts must never claim construction-grade status.",
            rules=("SAFETY-CONSTRUCTION-GRADE-001@1.0.0",),
        )
    )
    return metrics


def _quality_metrics(
    package: FrozenCandidatePackage,
    snapshot: CandidateEngineeringSnapshot,
    hard_metrics: list[CandidateMetric],
) -> list[CandidateMetric]:
    result: list[CandidateMetric] = []
    expected = {item.premise_id: item.expected_demand for item in snapshot.premise_demands}
    assigned: dict[str, int] = defaultdict(int)
    box_assignments: dict[str, list[object]] = defaultdict(list)
    for item in package.assignments:
        assigned[item.premise_id] += item.allocated_demand
        box_assignments[item.box_candidate_id].append(item)
    expected_total = sum(expected.values())
    covered = sum(min(value, assigned.get(key, 0)) for key, value in expected.items())
    result.append(
        _metric(
            "DEMAND_COVERAGE_RATIO",
            CandidateMetricCategory.QUALITY,
            EngineeringFactStatus.PASS,
            hard=False,
            raw=covered / expected_total,
            unit="RATIO",
            numerator=covered,
            denominator=expected_total,
            basis="Covered demand is capped by each premise's public expected demand.",
        )
    )
    assignment_counts = [
        sum(item.premise_id == premise_id for item in package.assignments)
        for premise_id in expected
    ]
    premise_counts = [len({item.premise_id for item in values}) for values in box_assignments.values()]
    for code, raw, unit in (
        ("ASSIGNMENTS_PER_PREMISE_AVG", fmean(assignment_counts), "COUNT"),
        ("ASSIGNMENTS_PER_PREMISE_MAX", max(assignment_counts), "COUNT"),
        ("PREMISES_PER_BOX_AVG", fmean(premise_counts), "COUNT"),
        ("PREMISES_PER_BOX_MAX", max(premise_counts), "COUNT"),
    ):
        result.append(
            _metric(
                code,
                CandidateMetricCategory.QUALITY,
                EngineeringFactStatus.PASS,
                hard=False,
                raw=raw,
                unit=unit,
                basis="Metric is calculated from frozen service-assignment rows.",
            )
        )
    known_boxes = [item for item in snapshot.boxes if item.capacity is not None]
    if known_boxes:
        utilizations = [item.allocated_demand / item.capacity for item in known_boxes]
        total_capacity = sum(int(item.capacity) for item in known_boxes)
        total_allocated = sum(item.allocated_demand for item in known_boxes)
        result.extend(
            (
                _metric(
                    "CAPACITY_UTILIZATION_MEAN",
                    CandidateMetricCategory.QUALITY,
                    EngineeringFactStatus.PASS,
                    hard=False,
                    raw=fmean(utilizations),
                    unit="RATIO",
                    basis="Unknown capacities are excluded from utilization statistics.",
                ),
                _metric(
                    "CAPACITY_RESERVE_RATIO",
                    CandidateMetricCategory.QUALITY,
                    EngineeringFactStatus.PASS,
                    hard=False,
                    raw=(total_capacity - total_allocated) / total_capacity,
                    unit="RATIO",
                    numerator=total_capacity - total_allocated,
                    denominator=total_capacity,
                    basis="Reserve uses only known or assumption-gated capacity facts.",
                ),
            )
        )
    else:
        for code in ("CAPACITY_UTILIZATION_MEAN", "CAPACITY_RESERVE_RATIO"):
            result.append(
                _metric(
                    code,
                    CandidateMetricCategory.QUALITY,
                    EngineeringFactStatus.UNVERIFIABLE,
                    hard=False,
                    raw=None,
                    unit="RATIO",
                    basis="No known capacity fact is available.",
                    unavailable="CAPACITY_EVIDENCE_UNAVAILABLE",
                )
            )
    role_counts = defaultdict(int)
    for item in snapshot.boxes:
        role_counts[item.deployment_role.value] += 1
    for role in ("NEW", "REUSED", "UNKNOWN"):
        result.append(
            _metric(
                f"{role}_BOX_COUNT",
                CandidateMetricCategory.QUALITY,
                EngineeringFactStatus.PASS,
                hard=False,
                raw=role_counts[role],
                unit="COUNT",
                basis="Box deployment roles come from the frozen engineering snapshot.",
            )
        )
    result.append(
        _metric(
            "BOX_REUSE_RATIO",
            CandidateMetricCategory.QUALITY,
            EngineeringFactStatus.PASS,
            hard=False,
            raw=role_counts["REUSED"] / len(snapshot.boxes),
            unit="RATIO",
            numerator=role_counts["REUSED"],
            denominator=len(snapshot.boxes),
            basis="Reused boxes are divided by all service boxes.",
        )
    )
    route_counts = defaultdict(int)
    route_by_id: dict[str, tuple[float | None, ...]] = {}
    for item in snapshot.routes:
        route_counts[item.route_status.value] += 1
        signature = (
            item.carrier_length_m,
            item.access_gap_length_m,
            item.reuse_length_m,
            item.new_length_m,
        )
        if item.route_id in route_by_id and route_by_id[item.route_id] != signature:
            raise StageContractError(
                "CANDIDATE_ROUTE_FACT_CONFLICT", route_id=item.route_id
            )
        route_by_id[item.route_id] = signature
    for status in RouteEvidenceStatus:
        result.append(
            _metric(
                f"ROUTE_{status.value}_COUNT",
                CandidateMetricCategory.QUALITY,
                EngineeringFactStatus.PASS,
                hard=False,
                raw=route_counts[status.value],
                unit="COUNT",
                basis="Route evidence states are counted per box-bound route fact.",
            )
        )
    routed_boxes = {item.box_candidate_id for item in snapshot.routes}
    result.append(
        _metric(
            "ROUTE_BOX_COVERAGE_RATIO",
            CandidateMetricCategory.QUALITY,
            EngineeringFactStatus.PASS,
            hard=False,
            raw=len(routed_boxes) / len(snapshot.boxes),
            unit="RATIO",
            numerator=len(routed_boxes),
            denominator=len(snapshot.boxes),
            basis="Route coverage counts boxes while shared route identities remain shared.",
        )
    )
    length_fields = (
        ("UNIQUE_CARRIER_LENGTH_M", 0),
        ("ACCESS_GAP_LENGTH_M", 1),
        ("REUSED_ROUTE_LENGTH_M", 2),
        ("NEW_ROUTE_LENGTH_M", 3),
    )
    for code, position in length_fields:
        values = [signature[position] for signature in route_by_id.values() if signature[position] is not None]
        if values:
            result.append(
                _metric(
                    code,
                    CandidateMetricCategory.QUALITY,
                    EngineeringFactStatus.PASS,
                    hard=False,
                    raw=sum(values),
                    unit="M",
                    basis="Length is summed once per unique route identity.",
                )
            )
        else:
            result.append(
                _metric(
                    code,
                    CandidateMetricCategory.QUALITY,
                    EngineeringFactStatus.UNVERIFIABLE,
                    hard=False,
                    raw=None,
                    unit="M",
                    basis="No evidenced value exists for this route-length component.",
                    unavailable="ROUTE_LENGTH_UNAVAILABLE",
                )
            )
    explicit_root = {
        item.box_candidate_id
        for item in snapshot.routes
        if item.root_reachable is True
    }
    if explicit_root:
        result.append(
            _metric(
                "ROOT_REACHABLE_BOX_RATIO",
                CandidateMetricCategory.QUALITY,
                EngineeringFactStatus.PASS,
                hard=False,
                raw=len(explicit_root) / len(snapshot.boxes),
                unit="RATIO",
                numerator=len(explicit_root),
                denominator=len(snapshot.boxes),
                basis="Explicitly root-reachable boxes are divided by all service boxes.",
            )
        )
    else:
        result.append(
            _metric(
                "ROOT_REACHABLE_BOX_RATIO",
                CandidateMetricCategory.QUALITY,
                EngineeringFactStatus.UNVERIFIABLE,
                hard=False,
                raw=None,
                unit="RATIO",
                basis="No explicit root-reachability evidence is available.",
                unavailable="ROOT_REACHABILITY_UNAVAILABLE",
            )
        )
    loads = [sum(item.allocated_demand for item in values) for values in box_assignments.values()]
    total_load = sum(loads)
    result.extend(
        (
            _metric(
                "ASSIGNMENT_CONCENTRATION",
                CandidateMetricCategory.QUALITY,
                EngineeringFactStatus.PASS,
                hard=False,
                raw=max(loads) / total_load,
                unit="RATIO",
                numerator=max(loads),
                denominator=total_load,
                basis="The largest box load is divided by total assigned demand.",
            ),
            _metric(
                "BOX_LOAD_DISPERSION",
                CandidateMetricCategory.QUALITY,
                EngineeringFactStatus.PASS,
                hard=False,
                raw=pstdev(loads),
                unit="SERVICE_UNITS",
                basis="Population standard deviation is calculated across box assignment loads.",
            ),
        )
    )
    fibre = snapshot.fibre_summary
    if fibre is None:
        for code in ("FIBRE_DEMAND_CONSERVATION", "SELECTED_CAPACITY_COVERAGE"):
            result.append(
                _metric(
                    code,
                    CandidateMetricCategory.DATA_COMPLETENESS,
                    EngineeringFactStatus.UNVERIFIABLE,
                    hard=False,
                    raw=None,
                    unit="RATIO",
                    basis="No fibre engineering summary is available for this detail level.",
                    unavailable="FIBRE_EVIDENCE_UNAVAILABLE",
                )
            )
    else:
        conserved = fibre.demand_slot_count == fibre.required_service_units
        result.extend(
            (
                _metric(
                    "FIBRE_DEMAND_CONSERVATION",
                    CandidateMetricCategory.DATA_COMPLETENESS,
                    EngineeringFactStatus.PASS if conserved else EngineeringFactStatus.FAIL,
                    hard=False,
                    raw=fibre.demand_slot_count / fibre.required_service_units,
                    unit="RATIO",
                    numerator=fibre.demand_slot_count,
                    denominator=fibre.required_service_units,
                    basis="Logical fibre demand slots must conserve required service units.",
                ),
                _metric(
                    "SELECTED_CAPACITY_COVERAGE",
                    CandidateMetricCategory.DATA_COMPLETENESS,
                    EngineeringFactStatus.PASS,
                    hard=False,
                    raw=fibre.selected_capacity_count / fibre.capacity_requirement_count,
                    unit="RATIO",
                    numerator=fibre.selected_capacity_count,
                    denominator=fibre.capacity_requirement_count,
                    basis="Selected cable capacities are divided by branch capacity requirements.",
                ),
            )
        )
    available_hard = sum(
        item.status not in {
            EngineeringFactStatus.UNVERIFIABLE,
            EngineeringFactStatus.NOT_APPLICABLE,
        }
        for item in hard_metrics
    )
    result.append(
        _metric(
            "EVIDENCE_COMPLETENESS_RATIO",
            CandidateMetricCategory.DATA_COMPLETENESS,
            EngineeringFactStatus.PASS,
            hard=False,
            raw=available_hard / len(hard_metrics),
            unit="RATIO",
            numerator=available_hard,
            denominator=len(hard_metrics),
            basis="Available hard metrics are divided by the declared nine-metric profile.",
        )
    )
    return result


def _apply_scoring_policy(
    package: FrozenCandidatePackage,
    metrics: tuple[CandidateMetric, ...],
    policy: CandidateScoringPolicy,
    *,
    engineering_eligible: bool,
) -> tuple[tuple[CandidateMetric, ...], float | None, bool]:
    if (
        policy.project_id != package.project_id
        or policy.detail_level != package.detail_level
        or policy.assignment_scope is not package.assignment_scope
    ):
        raise StageContractError("CANDIDATE_SCORING_POLICY_SCOPE_MISMATCH")
    metric_by_code = {item.code: item for item in metrics}
    if not set(policy.required_metric_codes) <= set(metric_by_code):
        raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
    rules = {item.metric_code: item for item in policy.normalization_rules}
    weighted = dict(policy.metric_weights)
    scored: list[CandidateMetric] = []
    weighted_unavailable = False
    weighted_total = 0.0
    weight_total = 0.0
    for metric in metrics:
        rule = rules.get(metric.code)
        normalized: float | None = None
        available = (
            metric.raw_value is not None
            and metric.status
            not in {
                EngineeringFactStatus.UNVERIFIABLE,
                EngineeringFactStatus.NOT_APPLICABLE,
            }
        )
        if rule is not None and available:
            normalized = rule.normalize(float(metric.raw_value))
        weight = weighted.get(metric.code, 0.0)
        if weight > 0.0:
            weight_total += weight
            if normalized is None:
                weighted_unavailable = True
            else:
                weighted_total += weight * normalized
        scored.append(
            CandidateMetric.create(
                code=metric.code,
                category=metric.category,
                status=metric.status,
                hard=metric.hard,
                raw_value=metric.raw_value,
                unit=metric.unit,
                numerator=metric.numerator,
                denominator=metric.denominator,
                normalized_value=normalized,
                basis=metric.basis,
                rule_refs=metric.rule_refs,
                unavailable_code=metric.unavailable_code,
            )
        )
    total = (
        weighted_total / weight_total
        if engineering_eligible and not weighted_unavailable
        else None
    )
    return tuple(scored), total, weighted_unavailable


def _ranked_scorecard(
    scorecard: CandidateEngineeringScorecard, rank: int | None
) -> CandidateEngineeringScorecard:
    return CandidateEngineeringScorecard.create(
        adapter_id=scorecard.adapter_id,
        project_id=scorecard.project_id,
        scenario_id=scorecard.scenario_id,
        public_digest=scorecard.public_digest,
        option_key=scorecard.option_key,
        detail_level=scorecard.detail_level,
        assignment_scope=scorecard.assignment_scope,
        candidate_package_digest=scorecard.candidate_package_digest,
        snapshot_digest=scorecard.snapshot_digest,
        metrics=scorecard.metrics,
        structurally_valid=scorecard.structurally_valid,
        engineering_eligible=scorecard.engineering_eligible,
        approval_ready=scorecard.approval_ready,
        hard_failure_codes=scorecard.hard_failure_codes,
        hard_unverifiable_codes=scorecard.hard_unverifiable_codes,
        warning_codes=scorecard.warning_codes,
        unavailable_codes=scorecard.unavailable_codes,
        required_metric_codes=scorecard.required_metric_codes,
        policy_id=scorecard.policy_id,
        policy_digest=scorecard.policy_digest,
        total_score=scorecard.total_score,
        rank=rank,
    )


def evaluate_candidate_engineering(
    package: FrozenCandidatePackage,
    snapshot: CandidateEngineeringSnapshot,
    policy: CandidateScoringPolicy | None = None,
) -> CandidateEngineeringScorecard:
    """Evaluate immutable candidate artifacts without native or private inputs."""

    _verify_scope(package, snapshot)
    hard_metrics = _hard_metrics(package, snapshot)
    metrics = tuple(
        sorted(
            (*hard_metrics, *_quality_metrics(package, snapshot, hard_metrics)),
            key=lambda item: item.code,
        )
    )
    hard_failures = {
        item.code
        for item in metrics
        if item.hard
        and item.status in {EngineeringFactStatus.FAIL, EngineeringFactStatus.ERROR}
    }
    hard_unverifiable = {
        item.code
        for item in metrics
        if item.hard and item.status is EngineeringFactStatus.UNVERIFIABLE
    }
    warnings: set[str] = set()
    unavailable = set(snapshot.missing_input_codes)
    unavailable.update(
        item.unavailable_code
        for item in metrics
        if item.unavailable_code is not None
    )
    if any(
        item.capacity_status is CapacityEvidenceStatus.ASSUMPTION_GATED
        for item in snapshot.boxes
    ):
        warnings.add("ASSUMPTION_GATED_CAPACITY")
    for constraint in snapshot.constraints:
        if constraint.hard_constraint:
            if constraint.status in {
                EngineeringFactStatus.FAIL,
                EngineeringFactStatus.ERROR,
            }:
                hard_failures.add(constraint.code)
            elif constraint.status is EngineeringFactStatus.UNVERIFIABLE:
                hard_unverifiable.add(constraint.code)
        elif constraint.status in {
            EngineeringFactStatus.FAIL,
            EngineeringFactStatus.ERROR,
            EngineeringFactStatus.UNVERIFIABLE,
        }:
            warnings.add(constraint.code)
        if constraint.status is EngineeringFactStatus.UNVERIFIABLE:
            unavailable.add(constraint.code)
    hard_errors = {
        item.code
        for item in metrics
        if item.hard and item.status is EngineeringFactStatus.ERROR
    }
    hard_errors.update(
        item.code
        for item in snapshot.constraints
        if item.hard_constraint and item.status is EngineeringFactStatus.ERROR
    )
    structurally_valid = not hard_errors
    engineering_eligible = structurally_valid and not hard_failures and not hard_unverifiable
    total_score: float | None = None
    weighted_unavailable = False
    if policy is not None:
        if not isinstance(policy, CandidateScoringPolicy):
            raise StageContractError("CANDIDATE_SCORING_POLICY_INVALID")
        metrics, total_score, weighted_unavailable = _apply_scoring_policy(
            package,
            metrics,
            policy,
            engineering_eligible=engineering_eligible,
        )
        if weighted_unavailable:
            warnings.add("WEIGHTED_METRIC_UNAVAILABLE")
    approval_ready = (
        engineering_eligible
        and not warnings
        and not unavailable
        and package.construction_grade
        and snapshot.construction_grade
    )
    return CandidateEngineeringScorecard.create(
        adapter_id=package.adapter_id,
        project_id=package.project_id,
        scenario_id=package.scenario_id,
        public_digest=package.public_digest,
        option_key=package.option_key,
        detail_level=package.detail_level,
        assignment_scope=package.assignment_scope,
        candidate_package_digest=package.package_digest,
        snapshot_digest=snapshot.snapshot_digest,
        metrics=metrics,
        structurally_valid=structurally_valid,
        engineering_eligible=engineering_eligible,
        approval_ready=approval_ready,
        hard_failure_codes=tuple(sorted(hard_failures)),
        hard_unverifiable_codes=tuple(sorted(hard_unverifiable)),
        warning_codes=tuple(sorted(warnings)),
        unavailable_codes=tuple(sorted(unavailable)),
        required_metric_codes=(
            () if policy is None else policy.required_metric_codes
        ),
        policy_id=None if policy is None else policy.policy_id,
        policy_digest=None if policy is None else policy.policy_digest,
        total_score=total_score,
        rank=None,
    )


def rank_candidate_scorecards(
    scorecards: tuple[CandidateEngineeringScorecard, ...],
) -> tuple[CandidateEngineeringScorecard, ...]:
    """Rank only comparable eligible scorecards with fixed policy components."""

    if (
        not isinstance(scorecards, tuple)
        or not scorecards
        or not all(isinstance(item, CandidateEngineeringScorecard) for item in scorecards)
    ):
        raise StageContractError("CANDIDATE_RANKING_INPUT_INVALID")
    if any(item.policy_digest is None for item in scorecards):
        raise StageContractError("CANDIDATE_SCORING_POLICY_REQUIRED")
    cohort = {
        (
            item.project_id,
            item.scenario_id,
            item.public_digest,
            item.assignment_scope,
            item.detail_level,
            item.policy_digest,
            item.required_metric_codes,
        )
        for item in scorecards
    }
    if len(cohort) != 1:
        raise StageContractError("CANDIDATE_RANKING_COHORT_MISMATCH")
    if len({item.candidate_package_digest for item in scorecards}) != len(
        scorecards
    ) or len({item.option_key for item in scorecards}) != len(scorecards):
        raise StageContractError("CANDIDATE_RANKING_DUPLICATE")
    eligible = [item for item in scorecards if item.engineering_eligible]
    if any(item.total_score is None for item in eligible):
        raise StageContractError("CANDIDATE_SCORE_UNAVAILABLE")
    ordered_eligible = sorted(
        eligible,
        key=lambda item: (-float(item.total_score), item.option_key),
    )
    ordered_ineligible = sorted(
        (item for item in scorecards if not item.engineering_eligible),
        key=lambda item: item.option_key,
    )
    return tuple(
        [
            _ranked_scorecard(item, index)
            for index, item in enumerate(ordered_eligible, start=1)
        ]
        + [_ranked_scorecard(item, None) for item in ordered_ineligible]
    )


__all__ = [
    "CandidateEngineeringScorecard",
    "CandidateMetric",
    "CandidateMetricCategory",
    "CandidateScoringPolicy",
    "MetricNormalizationRule",
    "NormalizationDirection",
    "evaluate_candidate_engineering",
    "rank_candidate_scorecards",
]
