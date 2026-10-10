"""Immutable contracts for staged, reviewable assisted design."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from types import MappingProxyType
from typing import Any, TypeVar

from .rule_authority import RuleExecutionMode

STAGE_SCHEMA_VERSION = "1.0"


class AssistedDesignStage(str, Enum):
    INPUT_AUDIT = "INPUT_AUDIT"
    DEMAND_NORMALIZATION = "DEMAND_NORMALIZATION"
    SERVICE_DOMAIN = "SERVICE_DOMAIN"
    PBO_PLANNING = "PBO_PLANNING"
    BPE_AGGREGATION = "BPE_AGGREGATION"
    LOGICAL_TREE = "LOGICAL_TREE"
    ACCESS_AND_PTECH = "ACCESS_AND_PTECH"
    CARRIER_ROUTING = "CARRIER_ROUTING"
    SCHEME_SELECTION = "SCHEME_SELECTION"
    CABLE_CAPACITY = "CABLE_CAPACITY"
    FIBRE_DRAFT = "FIBRE_DRAFT"
    FINAL_REVIEW = "FINAL_REVIEW"


class StageDecisionKind(str, Enum):
    ACCEPT = "ACCEPT"
    REJECT = "REJECT"
    LOCK = "LOCK"
    NEEDS_INFORMATION = "NEEDS_INFORMATION"


class StageContractError(ValueError):
    def __init__(self, code: str, message: str = "", **context: object) -> None:
        self.code = code
        self.context = MappingProxyType(dict(context))
        super().__init__(message or code)


E = TypeVar("E", bound=Enum)


def _enum(value: E | str, kind: type[E], name: str) -> E:
    if isinstance(value, kind):
        return value
    try:
        return kind(value)
    except (TypeError, ValueError) as exc:
        raise StageContractError("STAGE_ENUM_INVALID", field=name, value=value) from exc


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StageContractError("STAGE_FIELD_INVALID", field=name)
    return value.strip()


def _aware(value: object, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise StageContractError("STAGE_TIMEZONE_REQUIRED", field=name)
    return value


def _datetime_from_record(value: object, name: str) -> datetime:
    if not isinstance(value, str):
        raise StageContractError("STAGE_TIME_INVALID", field=name)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise StageContractError("STAGE_TIME_INVALID", field=name) from exc
    return _aware(parsed, name)


def _strings(
    values: object,
    name: str,
    *,
    allow_empty: bool = True,
    sort: bool = True,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise StageContractError("STAGE_FIELD_INVALID", field=name)
    result = tuple(_text(item, name) for item in values)
    if not allow_empty and not result:
        raise StageContractError("STAGE_FIELD_INVALID", field=name)
    if len(result) != len(set(result)):
        raise StageContractError("STAGE_ID_DUPLICATE", field=name)
    return tuple(sorted(result)) if sort else result


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_thaw(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    return value


def _freeze_json(value: object, name: str) -> Any:
    try:
        encoded = json.dumps(
            _thaw(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        copied = json.loads(encoded)
    except (TypeError, ValueError) as exc:
        raise StageContractError("STAGE_JSON_INVALID", field=name) from exc

    def freeze(item: Any) -> Any:
        if isinstance(item, dict):
            return MappingProxyType({str(key): freeze(child) for key, child in item.items()})
        if isinstance(item, list):
            return tuple(freeze(child) for child in item)
        return item

    return freeze(copied)


def _digest(payload: Mapping[str, Any]) -> str:
    try:
        encoded = json.dumps(
            _thaw(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise StageContractError("STAGE_JSON_INVALID") from exc
    return hashlib.sha256(encoded).hexdigest().upper()


def _sha256(value: object, name: str) -> str:
    normalized = _text(value, name).upper()
    if not re.fullmatch(r"[0-9A-F]{64}", normalized):
        raise StageContractError("STAGE_DIGEST_INVALID", field=name)
    return normalized


def _run_id(value: object) -> str:
    normalized = _text(value, "stage_run_id").upper()
    if not re.fullmatch(r"SR-[0-9A-F]{20}", normalized):
        raise StageContractError("STAGE_RUN_ID_INVALID")
    return normalized


def _strict_record(record: object, fields: set[str], model: str) -> Mapping[str, Any]:
    if not isinstance(record, Mapping):
        raise StageContractError("STAGE_RECORD_INVALID", model=model)
    unknown = sorted(set(record) - fields)
    missing = sorted(fields - set(record))
    if unknown:
        raise StageContractError("UNKNOWN_STAGE_FIELD", model=model, fields=unknown)
    if missing:
        raise StageContractError("STAGE_FIELD_MISSING", model=model, fields=missing)
    return record


def stable_candidate_id(
    scenario_id: str,
    stage: AssistedDesignStage | str,
    rule_ref: str,
    source_objects: Sequence[str],
    ordinal: int,
) -> str:
    normalized_stage = _enum(stage, AssistedDesignStage, "stage")
    if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal < 1:
        raise StageContractError("STAGE_FIELD_INVALID", field="ordinal")
    payload = {
        "scenario_id": _text(scenario_id, "scenario_id"),
        "stage": normalized_stage.value,
        "rule_ref": _text(rule_ref, "rule_ref"),
        "source_objects": list(_strings(source_objects, "source_objects", allow_empty=False)),
        "ordinal": ordinal,
    }
    stage_slug = normalized_stage.value.replace("_", "-")
    return f"CAND-{stage_slug}-" + _digest(payload)[:20]


@dataclass(frozen=True)
class StageRun:
    stage_run_id: str
    scenario_id: str
    stage: AssistedDesignStage
    input_digest: str
    rule_digest: str
    execution_context: RuleExecutionMode
    upstream_decision_digest: str
    candidate_ids: tuple[str, ...]
    review_report_digest: str
    blocked_reason_codes: tuple[str, ...]
    generated_at: datetime
    business_digest: str
    schema_version: str = STAGE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "stage_run_id", _run_id(self.stage_run_id))
        object.__setattr__(self, "scenario_id", _text(self.scenario_id, "scenario_id"))
        object.__setattr__(self, "stage", _enum(self.stage, AssistedDesignStage, "stage"))
        for name in (
            "input_digest", "rule_digest", "upstream_decision_digest", "review_report_digest"
        ):
            object.__setattr__(self, name, _sha256(getattr(self, name), name))
        object.__setattr__(self, "execution_context", _enum(self.execution_context, RuleExecutionMode, "execution_context"))
        object.__setattr__(self, "candidate_ids", _strings(self.candidate_ids, "candidate_ids"))
        object.__setattr__(
            self, "blocked_reason_codes", _strings(self.blocked_reason_codes, "blocked_reason_codes")
        )
        object.__setattr__(self, "generated_at", _aware(self.generated_at, "generated_at"))
        object.__setattr__(self, "schema_version", _text(self.schema_version, "schema_version"))
        if self.schema_version != STAGE_SCHEMA_VERSION:
            raise StageContractError("STAGE_SCHEMA_INVALID")
        calculated = _digest(self._business_record())
        if _sha256(self.business_digest, "business_digest") != calculated:
            raise StageContractError("STAGE_DIGEST_MISMATCH", model="StageRun")
        if self.stage_run_id != "SR-" + calculated[:20]:
            raise StageContractError("STAGE_RUN_ID_MISMATCH")
        object.__setattr__(self, "business_digest", calculated)

    @classmethod
    def create(
        cls,
        *,
        scenario_id: str,
        stage: AssistedDesignStage | str,
        input_digest: str,
        rule_digest: str,
        execution_context: RuleExecutionMode | str,
        upstream_decision_digest: str,
        candidate_ids: Sequence[str],
        review_report_digest: str,
        blocked_reason_codes: Sequence[str],
        generated_at: datetime,
    ) -> StageRun:
        normalized_stage = _enum(stage, AssistedDesignStage, "stage")
        payload = {
            "schema_version": STAGE_SCHEMA_VERSION,
            "scenario_id": _text(scenario_id, "scenario_id"),
            "stage": normalized_stage.value,
            "input_digest": _sha256(input_digest, "input_digest"),
            "rule_digest": _sha256(rule_digest, "rule_digest"),
            "execution_context": _enum(execution_context, RuleExecutionMode, "execution_context").value,
            "upstream_decision_digest": _sha256(upstream_decision_digest, "upstream_decision_digest"),
            "candidate_ids": list(_strings(candidate_ids, "candidate_ids")),
            "review_report_digest": _sha256(review_report_digest, "review_report_digest"),
            "blocked_reason_codes": list(_strings(blocked_reason_codes, "blocked_reason_codes")),
        }
        digest = _digest(payload)
        return cls(
            stage_run_id="SR-" + digest[:20],
            scenario_id=payload["scenario_id"],
            stage=normalized_stage,
            input_digest=payload["input_digest"],
            rule_digest=payload["rule_digest"],
            execution_context=payload["execution_context"],
            upstream_decision_digest=payload["upstream_decision_digest"],
            candidate_ids=tuple(payload["candidate_ids"]),
            review_report_digest=payload["review_report_digest"],
            blocked_reason_codes=tuple(payload["blocked_reason_codes"]),
            generated_at=_aware(generated_at, "generated_at"),
            business_digest=digest,
        )

    def _business_record(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "scenario_id": self.scenario_id,
            "stage": self.stage.value,
            "input_digest": self.input_digest,
            "rule_digest": self.rule_digest,
            "execution_context": self.execution_context.value,
            "upstream_decision_digest": self.upstream_decision_digest,
            "candidate_ids": list(self.candidate_ids),
            "review_report_digest": self.review_report_digest,
            "blocked_reason_codes": list(self.blocked_reason_codes),
        }

    def to_record(self) -> dict[str, Any]:
        return {
            "stage_run_id": self.stage_run_id,
            **self._business_record(),
            "generated_at": self.generated_at.isoformat(),
            "business_digest": self.business_digest,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> StageRun:
        fields = {
            "stage_run_id", "schema_version", "scenario_id", "stage", "input_digest",
            "rule_digest", "execution_context", "upstream_decision_digest", "candidate_ids",
            "review_report_digest", "blocked_reason_codes", "generated_at", "business_digest",
        }
        data = _strict_record(record, fields, cls.__name__)
        return cls(
            stage_run_id=data["stage_run_id"],
            scenario_id=data["scenario_id"],
            stage=data["stage"],
            input_digest=data["input_digest"],
            rule_digest=data["rule_digest"],
            execution_context=data["execution_context"],
            upstream_decision_digest=data["upstream_decision_digest"],
            candidate_ids=tuple(data["candidate_ids"]),
            review_report_digest=data["review_report_digest"],
            blocked_reason_codes=tuple(data["blocked_reason_codes"]),
            generated_at=_datetime_from_record(data["generated_at"], "generated_at"),
            business_digest=data["business_digest"],
            schema_version=data["schema_version"],
        )


@dataclass(frozen=True)
class StageDecision:
    stage_run_id: str
    candidate_id: str
    decision: StageDecisionKind
    actor: str
    reason: str
    decided_at: datetime
    business_digest: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "stage_run_id", _run_id(self.stage_run_id))
        object.__setattr__(self, "candidate_id", _text(self.candidate_id, "candidate_id"))
        object.__setattr__(self, "decision", _enum(self.decision, StageDecisionKind, "decision"))
        object.__setattr__(self, "actor", _text(self.actor, "actor"))
        object.__setattr__(self, "reason", _text(self.reason, "reason"))
        object.__setattr__(self, "decided_at", _aware(self.decided_at, "decided_at"))
        object.__setattr__(self, "business_digest", _digest(self._business_record()))

    def _business_record(self) -> dict[str, str]:
        return {
            "stage_run_id": self.stage_run_id,
            "candidate_id": self.candidate_id,
            "decision": self.decision.value,
            "actor": self.actor,
            "reason": self.reason,
        }

    def to_record(self) -> dict[str, Any]:
        return {
            **self._business_record(),
            "decided_at": self.decided_at.isoformat(),
            "business_digest": self.business_digest,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> StageDecision:
        fields = {
            "stage_run_id", "candidate_id", "decision", "actor", "reason", "decided_at",
            "business_digest",
        }
        data = _strict_record(record, fields, cls.__name__)
        decision = cls(
            data["stage_run_id"], data["candidate_id"], data["decision"], data["actor"],
            data["reason"], _datetime_from_record(data["decided_at"], "decided_at"),
        )
        if _sha256(data["business_digest"], "business_digest") != decision.business_digest:
            raise StageContractError("STAGE_DIGEST_MISMATCH", model=cls.__name__)
        return decision


@dataclass(frozen=True)
class StageDependency:
    stage: AssistedDesignStage
    depends_on: tuple[AssistedDesignStage, ...]

    def __post_init__(self) -> None:
        stage = _enum(self.stage, AssistedDesignStage, "stage")
        dependencies = tuple(
            sorted(
                (_enum(item, AssistedDesignStage, "depends_on") for item in self.depends_on),
                key=lambda item: list(AssistedDesignStage).index(item),
            )
        )
        if len(dependencies) != len(set(dependencies)):
            raise StageContractError("STAGE_DEPENDENCY_DUPLICATE", stage=stage.value)
        object.__setattr__(self, "stage", stage)
        object.__setattr__(self, "depends_on", dependencies)

    def to_record(self) -> dict[str, Any]:
        return {"stage": self.stage.value, "depends_on": [item.value for item in self.depends_on]}

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> StageDependency:
        data = _strict_record(record, {"stage", "depends_on"}, cls.__name__)
        return cls(data["stage"], tuple(data["depends_on"]))


DEFAULT_STAGE_DEPENDENCIES = tuple(
    StageDependency(stage, dependencies)
    for stage, dependencies in (
        (AssistedDesignStage.INPUT_AUDIT, ()),
        (AssistedDesignStage.DEMAND_NORMALIZATION, (AssistedDesignStage.INPUT_AUDIT,)),
        (AssistedDesignStage.SERVICE_DOMAIN, (AssistedDesignStage.DEMAND_NORMALIZATION,)),
        (AssistedDesignStage.PBO_PLANNING, (AssistedDesignStage.SERVICE_DOMAIN,)),
        (AssistedDesignStage.BPE_AGGREGATION, (AssistedDesignStage.PBO_PLANNING,)),
        (AssistedDesignStage.LOGICAL_TREE, (AssistedDesignStage.BPE_AGGREGATION,)),
        (AssistedDesignStage.ACCESS_AND_PTECH, (AssistedDesignStage.LOGICAL_TREE,)),
        (AssistedDesignStage.CARRIER_ROUTING, (AssistedDesignStage.ACCESS_AND_PTECH,)),
        (AssistedDesignStage.SCHEME_SELECTION, (AssistedDesignStage.CARRIER_ROUTING,)),
        (AssistedDesignStage.CABLE_CAPACITY, (AssistedDesignStage.SCHEME_SELECTION,)),
        (AssistedDesignStage.FIBRE_DRAFT, (AssistedDesignStage.CABLE_CAPACITY,)),
        (AssistedDesignStage.FINAL_REVIEW, (AssistedDesignStage.FIBRE_DRAFT,)),
    )
)


def validate_stage_dependencies(
    dependencies: Sequence[StageDependency],
) -> tuple[StageDependency, ...]:
    if isinstance(dependencies, (str, bytes)) or not isinstance(dependencies, Sequence):
        raise StageContractError("STAGE_DEPENDENCY_INVALID")
    if not all(isinstance(item, StageDependency) for item in dependencies):
        raise StageContractError("STAGE_DEPENDENCY_INVALID")
    stages = [item.stage for item in dependencies]
    if len(stages) != len(set(stages)):
        raise StageContractError("STAGE_DEPENDENCY_DUPLICATE")
    missing = set(AssistedDesignStage) - set(stages)
    if missing:
        raise StageContractError(
            "STAGE_DEPENDENCY_MISSING", stages=tuple(sorted(item.value for item in missing))
        )
    graph = {item.stage: item.depends_on for item in dependencies}
    visiting: set[AssistedDesignStage] = set()
    visited: set[AssistedDesignStage] = set()

    def visit(stage: AssistedDesignStage) -> None:
        if stage in visiting:
            raise StageContractError("STAGE_DEPENDENCY_CYCLE", stage=stage.value)
        if stage in visited:
            return
        visiting.add(stage)
        for dependency in graph[stage]:
            visit(dependency)
        visiting.remove(stage)
        visited.add(stage)

    for stage in AssistedDesignStage:
        visit(stage)
    return tuple(sorted(dependencies, key=lambda item: list(AssistedDesignStage).index(item.stage)))


@dataclass(frozen=True)
class StageReviewReport:
    stage: AssistedDesignStage
    hard_failure_codes: tuple[str, ...]
    warning_codes: tuple[str, ...]
    unverifiable_codes: tuple[str, ...]
    rule_refs: tuple[str, ...]
    object_refs: tuple[str, ...]
    metrics: Mapping[str, Any]
    generated_at: datetime
    report_digest: str
    schema_version: str = STAGE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "stage", _enum(self.stage, AssistedDesignStage, "stage"))
        for name in (
            "hard_failure_codes", "warning_codes", "unverifiable_codes", "rule_refs", "object_refs"
        ):
            object.__setattr__(self, name, _strings(getattr(self, name), name))
        metrics = _freeze_json(self.metrics, "metrics")
        if not isinstance(metrics, Mapping):
            raise StageContractError("STAGE_JSON_INVALID", field="metrics")
        object.__setattr__(self, "metrics", metrics)
        object.__setattr__(self, "generated_at", _aware(self.generated_at, "generated_at"))
        object.__setattr__(self, "schema_version", _text(self.schema_version, "schema_version"))
        if self.schema_version != STAGE_SCHEMA_VERSION:
            raise StageContractError("STAGE_SCHEMA_INVALID")
        calculated = _digest(self._business_record())
        if _sha256(self.report_digest, "report_digest") != calculated:
            raise StageContractError("STAGE_DIGEST_MISMATCH", model="StageReviewReport")
        object.__setattr__(self, "report_digest", calculated)

    @classmethod
    def create(cls, **values: Any) -> StageReviewReport:
        stage = _enum(values["stage"], AssistedDesignStage, "stage")
        payload = {
            "schema_version": STAGE_SCHEMA_VERSION,
            "stage": stage.value,
            "hard_failure_codes": list(_strings(values["hard_failure_codes"], "hard_failure_codes")),
            "warning_codes": list(_strings(values["warning_codes"], "warning_codes")),
            "unverifiable_codes": list(_strings(values["unverifiable_codes"], "unverifiable_codes")),
            "rule_refs": list(_strings(values["rule_refs"], "rule_refs")),
            "object_refs": list(_strings(values["object_refs"], "object_refs")),
            "metrics": _thaw(_freeze_json(values["metrics"], "metrics")),
        }
        digest = _digest(payload)
        return cls(
            stage=stage,
            hard_failure_codes=tuple(payload["hard_failure_codes"]),
            warning_codes=tuple(payload["warning_codes"]),
            unverifiable_codes=tuple(payload["unverifiable_codes"]),
            rule_refs=tuple(payload["rule_refs"]),
            object_refs=tuple(payload["object_refs"]),
            metrics=payload["metrics"],
            generated_at=_aware(values["generated_at"], "generated_at"),
            report_digest=digest,
        )

    def _business_record(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "stage": self.stage.value,
            "hard_failure_codes": list(self.hard_failure_codes),
            "warning_codes": list(self.warning_codes),
            "unverifiable_codes": list(self.unverifiable_codes),
            "rule_refs": list(self.rule_refs),
            "object_refs": list(self.object_refs),
            "metrics": _thaw(self.metrics),
        }

    def to_record(self) -> dict[str, Any]:
        return {
            **self._business_record(),
            "generated_at": self.generated_at.isoformat(),
            "report_digest": self.report_digest,
        }

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> StageReviewReport:
        fields = {
            "schema_version", "stage", "hard_failure_codes", "warning_codes",
            "unverifiable_codes", "rule_refs", "object_refs", "metrics", "generated_at",
            "report_digest",
        }
        data = _strict_record(record, fields, cls.__name__)
        return cls(
            stage=data["stage"],
            hard_failure_codes=tuple(data["hard_failure_codes"]),
            warning_codes=tuple(data["warning_codes"]),
            unverifiable_codes=tuple(data["unverifiable_codes"]),
            rule_refs=tuple(data["rule_refs"]),
            object_refs=tuple(data["object_refs"]),
            metrics=data["metrics"],
            generated_at=_datetime_from_record(data["generated_at"], "generated_at"),
            report_digest=data["report_digest"],
            schema_version=data["schema_version"],
        )


@dataclass(frozen=True)
class RecomputePlan:
    invalidated_stages: tuple[AssistedDesignStage, ...]
    invalidated_candidate_ids: tuple[str, ...]
    preserved_locked_candidate_ids: tuple[str, ...]
    suppressed_candidate_ids: tuple[str, ...]
    blocked_stages: tuple[AssistedDesignStage, ...]
    blocked_reason_codes: tuple[str, ...]
    business_digest: str
    schema_version: str = STAGE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        order = {stage: index for index, stage in enumerate(AssistedDesignStage)}
        for name in ("invalidated_stages", "blocked_stages"):
            stages = tuple(
                sorted((_enum(item, AssistedDesignStage, name) for item in getattr(self, name)), key=order.get)
            )
            if len(stages) != len(set(stages)):
                raise StageContractError("STAGE_ID_DUPLICATE", field=name)
            object.__setattr__(self, name, stages)
        for name in (
            "invalidated_candidate_ids", "preserved_locked_candidate_ids",
            "suppressed_candidate_ids", "blocked_reason_codes",
        ):
            object.__setattr__(self, name, _strings(getattr(self, name), name))
        object.__setattr__(self, "schema_version", _text(self.schema_version, "schema_version"))
        if self.schema_version != STAGE_SCHEMA_VERSION:
            raise StageContractError("STAGE_SCHEMA_INVALID")
        calculated = _digest(self._business_record())
        if _sha256(self.business_digest, "business_digest") != calculated:
            raise StageContractError("STAGE_DIGEST_MISMATCH", model="RecomputePlan")
        object.__setattr__(self, "business_digest", calculated)

    def _business_record(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "invalidated_stages": [item.value for item in self.invalidated_stages],
            "invalidated_candidate_ids": list(self.invalidated_candidate_ids),
            "preserved_locked_candidate_ids": list(self.preserved_locked_candidate_ids),
            "suppressed_candidate_ids": list(self.suppressed_candidate_ids),
            "blocked_stages": [item.value for item in self.blocked_stages],
            "blocked_reason_codes": list(self.blocked_reason_codes),
        }

    def to_record(self) -> dict[str, Any]:
        return {**self._business_record(), "business_digest": self.business_digest}

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> RecomputePlan:
        fields = {
            "schema_version", "invalidated_stages", "invalidated_candidate_ids",
            "preserved_locked_candidate_ids", "suppressed_candidate_ids", "blocked_stages",
            "blocked_reason_codes", "business_digest",
        }
        data = _strict_record(record, fields, cls.__name__)
        return cls(
            invalidated_stages=tuple(data["invalidated_stages"]),
            invalidated_candidate_ids=tuple(data["invalidated_candidate_ids"]),
            preserved_locked_candidate_ids=tuple(data["preserved_locked_candidate_ids"]),
            suppressed_candidate_ids=tuple(data["suppressed_candidate_ids"]),
            blocked_stages=tuple(data["blocked_stages"]),
            blocked_reason_codes=tuple(data["blocked_reason_codes"]),
            business_digest=data["business_digest"],
            schema_version=data["schema_version"],
        )


_ALLOWED_DECISION_TRANSITIONS = {
    StageDecisionKind.ACCEPT: frozenset(
        {StageDecisionKind.LOCK, StageDecisionKind.REJECT, StageDecisionKind.NEEDS_INFORMATION}
    ),
    StageDecisionKind.LOCK: frozenset({StageDecisionKind.ACCEPT}),
    StageDecisionKind.NEEDS_INFORMATION: frozenset(
        {StageDecisionKind.ACCEPT, StageDecisionKind.LOCK, StageDecisionKind.REJECT}
    ),
    StageDecisionKind.REJECT: frozenset(),
}


def _validate_stage_runs(stage_runs: Sequence[StageRun]) -> dict[str, StageRun]:
    if not all(isinstance(item, StageRun) for item in stage_runs):
        raise StageContractError("STAGE_RUN_INVALID")
    ids = [item.stage_run_id for item in stage_runs]
    if len(ids) != len(set(ids)):
        raise StageContractError("STAGE_RUN_DUPLICATE")
    stages = [item.stage for item in stage_runs]
    if len(stages) != len(set(stages)):
        raise StageContractError("STAGE_RUN_DUPLICATE", field="stage")
    candidate_ids = [candidate for item in stage_runs for candidate in item.candidate_ids]
    if len(candidate_ids) != len(set(candidate_ids)):
        raise StageContractError("STAGE_ID_DUPLICATE", field="candidate_ids")
    return {item.stage_run_id: item for item in stage_runs}


def validate_decision_history(
    decisions: Sequence[StageDecision], stage_runs: Sequence[StageRun]
) -> tuple[StageDecision, ...]:
    runs = _validate_stage_runs(stage_runs)
    if not all(isinstance(item, StageDecision) for item in decisions):
        raise StageContractError("STAGE_DECISION_INVALID")
    ordered = tuple(sorted(decisions, key=lambda item: (item.decided_at, item.stage_run_id, item.candidate_id)))
    current: dict[tuple[str, str], StageDecisionKind] = {}
    for decision in ordered:
        run = runs.get(decision.stage_run_id)
        if run is None:
            raise StageContractError("STAGE_RUN_MISSING", stage_run_id=decision.stage_run_id)
        if decision.candidate_id not in run.candidate_ids:
            raise StageContractError("STAGE_CANDIDATE_MISSING", candidate_id=decision.candidate_id)
        key = (decision.stage_run_id, decision.candidate_id)
        previous = current.get(key)
        if previous is not None and decision.decision not in _ALLOWED_DECISION_TRANSITIONS[previous]:
            raise StageContractError(
                "STAGE_DECISION_TRANSITION_INVALID",
                candidate_id=decision.candidate_id,
                previous=previous.value,
                proposed=decision.decision.value,
            )
        current[key] = decision.decision
    return ordered


def _descendants(
    dependencies: tuple[StageDependency, ...], starts: set[AssistedDesignStage]
) -> set[AssistedDesignStage]:
    children: dict[AssistedDesignStage, set[AssistedDesignStage]] = defaultdict(set)
    for item in dependencies:
        for parent in item.depends_on:
            children[parent].add(item.stage)
    result = set(starts)
    queue = deque(starts)
    while queue:
        stage = queue.popleft()
        for child in children[stage]:
            if child not in result:
                result.add(child)
                queue.append(child)
    return result


def plan_stage_recompute(
    *,
    stage_runs: Sequence[StageRun],
    dependencies: Sequence[StageDependency],
    changed_stages: Sequence[AssistedDesignStage | str],
    decisions: Sequence[StageDecision] = (),
    incompatible_locked_candidate_ids: Sequence[str] = (),
) -> RecomputePlan:
    normalized_dependencies = validate_stage_dependencies(dependencies)
    runs = _validate_stage_runs(stage_runs)
    ordered_decisions = validate_decision_history(decisions, stage_runs)
    changed = {_enum(item, AssistedDesignStage, "changed_stages") for item in changed_stages}
    invalidated_stages = _descendants(normalized_dependencies, changed)

    latest: dict[tuple[str, str], StageDecision] = {}
    for decision in ordered_decisions:
        latest[(decision.stage_run_id, decision.candidate_id)] = decision
    locked = {
        decision.candidate_id
        for decision in latest.values()
        if decision.decision is StageDecisionKind.LOCK
    }
    incompatible = set(_strings(incompatible_locked_candidate_ids, "incompatible_locked_candidate_ids"))
    conflicts = sorted(locked & incompatible)
    if conflicts:
        raise StageContractError("LOCK_CONFLICT", candidate_ids=tuple(conflicts))
    suppressed = {
        decision.candidate_id
        for decision in latest.values()
        if decision.decision is StageDecisionKind.REJECT
    }
    invalidated_candidates = {
        candidate_id
        for run in runs.values()
        if run.stage in invalidated_stages
        for candidate_id in run.candidate_ids
        if candidate_id not in locked
    }
    blocked_stages: set[AssistedDesignStage] = set()
    blocked_reasons: set[str] = set()
    for decision in latest.values():
        if decision.decision is StageDecisionKind.NEEDS_INFORMATION:
            run = runs[decision.stage_run_id]
            downstream = _descendants(normalized_dependencies, {run.stage}) - {run.stage}
            blocked_stages.update(downstream)
            blocked_reasons.add(f"NEEDS_INFORMATION:{decision.candidate_id}")

    order = {stage: index for index, stage in enumerate(AssistedDesignStage)}
    payload = {
        "schema_version": STAGE_SCHEMA_VERSION,
        "invalidated_stages": [item.value for item in sorted(invalidated_stages, key=order.get)],
        "invalidated_candidate_ids": sorted(invalidated_candidates),
        "preserved_locked_candidate_ids": sorted(locked),
        "suppressed_candidate_ids": sorted(suppressed),
        "blocked_stages": [item.value for item in sorted(blocked_stages, key=order.get)],
        "blocked_reason_codes": sorted(blocked_reasons),
    }
    return RecomputePlan(
        invalidated_stages=tuple(payload["invalidated_stages"]),
        invalidated_candidate_ids=tuple(payload["invalidated_candidate_ids"]),
        preserved_locked_candidate_ids=tuple(payload["preserved_locked_candidate_ids"]),
        suppressed_candidate_ids=tuple(payload["suppressed_candidate_ids"]),
        blocked_stages=tuple(payload["blocked_stages"]),
        blocked_reason_codes=tuple(payload["blocked_reason_codes"]),
        business_digest=_digest(payload),
    )


__all__ = [
    "DEFAULT_STAGE_DEPENDENCIES",
    "STAGE_SCHEMA_VERSION",
    "AssistedDesignStage",
    "RecomputePlan",
    "StageContractError",
    "StageDecision",
    "StageDecisionKind",
    "StageDependency",
    "StageReviewReport",
    "StageRun",
    "plan_stage_recompute",
    "stable_candidate_id",
    "validate_decision_history",
    "validate_stage_dependencies",
]
