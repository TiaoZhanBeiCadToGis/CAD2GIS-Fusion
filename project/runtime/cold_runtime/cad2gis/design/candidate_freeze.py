"""Immutable, JSON-safe freeze contracts for assisted-design candidates."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from enum import Enum
from numbers import Integral

from .stages import StageContractError


class AssignmentScope(str, Enum):
    FULL_DEMAND = "FULL_DEMAND"
    INCREMENTAL_TARGET = "INCREMENTAL_TARGET"


def _text(value: object, field: str) -> str:
    normalized = str(value).strip()
    if not normalized:
        raise StageContractError("CANDIDATE_FREEZE_FIELD_INVALID", field=field)
    return normalized


def _sha(value: object, field: str) -> str:
    normalized = str(value).strip().upper()
    if not re.fullmatch(r"[0-9A-F]{64}", normalized):
        raise StageContractError("STAGE_DIGEST_INVALID", field=field)
    return normalized


def _digest(payload: object) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest().upper()


@dataclass(frozen=True)
class BuildingBoxAssignment:
    project_id: str
    scenario_id: str
    premise_id: str
    box_candidate_id: str
    allocated_demand: int
    source_relation_id: str
    generation_rule: str
    assignment_role: str
    relation_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "project_id": self.project_id,
            "scenario_id": self.scenario_id,
            "premise_id": self.premise_id,
            "box_candidate_id": self.box_candidate_id,
            "allocated_demand": self.allocated_demand,
            "source_relation_id": self.source_relation_id,
            "generation_rule": self.generation_rule,
            "assignment_role": self.assignment_role,
        }

    def __post_init__(self) -> None:
        for field in (
            "project_id",
            "scenario_id",
            "premise_id",
            "box_candidate_id",
            "source_relation_id",
            "generation_rule",
        ):
            object.__setattr__(self, field, _text(getattr(self, field), field))
        if (
            isinstance(self.allocated_demand, bool)
            or not isinstance(self.allocated_demand, int)
            or self.allocated_demand <= 0
        ):
            raise StageContractError("CANDIDATE_ASSIGNMENT_DEMAND_INVALID")
        if self.assignment_role != "SERVES_PREMISE":
            raise StageContractError("CANDIDATE_ASSIGNMENT_ROLE_INVALID")
        digest = _sha(self.relation_digest, "relation_digest")
        if digest != _digest(self._business_record()):
            raise StageContractError("CANDIDATE_FREEZE_DIGEST_MISMATCH")
        object.__setattr__(self, "relation_digest", digest)

    @classmethod
    def create(
        cls,
        *,
        project_id: str,
        scenario_id: str,
        premise_id: str,
        box_candidate_id: str,
        allocated_demand: int,
        source_relation_id: str,
        generation_rule: str,
    ) -> BuildingBoxAssignment:
        business = {
            "project_id": _text(project_id, "project_id"),
            "scenario_id": _text(scenario_id, "scenario_id"),
            "premise_id": _text(premise_id, "premise_id"),
            "box_candidate_id": _text(box_candidate_id, "box_candidate_id"),
            "allocated_demand": allocated_demand,
            "source_relation_id": _text(source_relation_id, "source_relation_id"),
            "generation_rule": _text(generation_rule, "generation_rule"),
            "assignment_role": "SERVES_PREMISE",
        }
        return cls(**business, relation_digest=_digest(business))

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "relation_digest": self.relation_digest}


@dataclass(frozen=True)
class FrozenCandidatePackage:
    adapter_id: str
    project_id: str
    scenario_id: str
    public_digest: str
    option_key: str
    detail_level: str
    assignment_scope: AssignmentScope
    assignments: tuple[BuildingBoxAssignment, ...]
    engineering_hard_failure_codes: tuple[str, ...]
    construction_grade: bool
    package_digest: str

    def _business_record(self) -> dict[str, object]:
        return {
            "adapter_id": self.adapter_id,
            "project_id": self.project_id,
            "scenario_id": self.scenario_id,
            "public_digest": self.public_digest,
            "option_key": self.option_key,
            "detail_level": self.detail_level,
            "assignment_scope": self.assignment_scope.value,
            "assignments": [item.to_record() for item in self.assignments],
            "engineering_hard_failure_codes": list(
                self.engineering_hard_failure_codes
            ),
            "construction_grade": False,
        }

    def __post_init__(self) -> None:
        for field in (
            "adapter_id",
            "project_id",
            "scenario_id",
            "option_key",
            "detail_level",
        ):
            object.__setattr__(self, field, _text(getattr(self, field), field))
        object.__setattr__(
            self, "public_digest", _sha(self.public_digest, "public_digest")
        )
        try:
            scope = (
                self.assignment_scope
                if isinstance(self.assignment_scope, AssignmentScope)
                else AssignmentScope(str(self.assignment_scope).strip().upper())
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError("CANDIDATE_ASSIGNMENT_SCOPE_INVALID") from exc
        object.__setattr__(self, "assignment_scope", scope)
        assignments = tuple(
            sorted(
                self.assignments,
                key=lambda item: (
                    item.premise_id,
                    item.box_candidate_id,
                    item.source_relation_id,
                ),
            )
        )
        if not assignments or not all(
            isinstance(item, BuildingBoxAssignment) for item in assignments
        ):
            raise StageContractError("CANDIDATE_ASSIGNMENT_SET_INVALID")
        pairs = [(item.premise_id, item.box_candidate_id) for item in assignments]
        relation_ids = [item.source_relation_id for item in assignments]
        if len(pairs) != len(set(pairs)) or len(relation_ids) != len(set(relation_ids)):
            raise StageContractError("CANDIDATE_ASSIGNMENT_DUPLICATE")
        if any(
            item.project_id != self.project_id or item.scenario_id != self.scenario_id
            for item in assignments
        ):
            raise StageContractError("CANDIDATE_FREEZE_SCOPE_MISMATCH")
        object.__setattr__(self, "assignments", assignments)
        blockers = tuple(
            sorted(
                {
                    _text(item, "blocker")
                    for item in self.engineering_hard_failure_codes
                }
            )
        )
        if blockers:
            raise StageContractError("CANDIDATE_FREEZE_BLOCKED", blockers=blockers)
        object.__setattr__(self, "engineering_hard_failure_codes", blockers)
        if self.construction_grade:
            raise StageContractError("CONSTRUCTION_GRADE_FORBIDDEN")
        digest = _sha(self.package_digest, "package_digest")
        if digest != _digest(self._business_record()):
            raise StageContractError("CANDIDATE_FREEZE_DIGEST_MISMATCH")
        object.__setattr__(self, "package_digest", digest)

    @classmethod
    def create(
        cls,
        *,
        adapter_id: str,
        project_id: str,
        scenario_id: str,
        public_digest: str,
        option_key: str,
        detail_level: str,
        assignment_scope: AssignmentScope | str,
        assignments: tuple[BuildingBoxAssignment, ...],
        engineering_hard_failure_codes: tuple[str, ...],
    ) -> FrozenCandidatePackage:
        try:
            scope = (
                assignment_scope
                if isinstance(assignment_scope, AssignmentScope)
                else AssignmentScope(str(assignment_scope).strip().upper())
            )
        except (TypeError, ValueError) as exc:
            raise StageContractError("CANDIDATE_ASSIGNMENT_SCOPE_INVALID") from exc
        ordered = tuple(
            sorted(
                assignments,
                key=lambda item: (
                    item.premise_id,
                    item.box_candidate_id,
                    item.source_relation_id,
                ),
            )
        )
        business = {
            "adapter_id": _text(adapter_id, "adapter_id"),
            "project_id": _text(project_id, "project_id"),
            "scenario_id": _text(scenario_id, "scenario_id"),
            "public_digest": _sha(public_digest, "public_digest"),
            "option_key": _text(option_key, "option_key"),
            "detail_level": _text(detail_level, "detail_level"),
            "assignment_scope": scope,
            "assignments": ordered,
            "engineering_hard_failure_codes": tuple(
                sorted(set(engineering_hard_failure_codes))
            ),
            "construction_grade": False,
        }
        record = {
            **{key: value for key, value in business.items() if key != "assignments"},
            "assignment_scope": scope.value,
            "assignments": [item.to_record() for item in ordered],
            "engineering_hard_failure_codes": list(
                business["engineering_hard_failure_codes"]
            ),
        }
        return cls(**business, package_digest=_digest(record))

    def to_record(self) -> dict[str, object]:
        return {**self._business_record(), "package_digest": self.package_digest}


def _option_name(option: object) -> str:
    if hasattr(option, "option_key"):
        return str(option.option_key)
    objective = getattr(option, "objective", "")
    return str(getattr(objective, "value", objective))


def _select_option(options: tuple[object, ...], option_key: str) -> object:
    normalized = _text(option_key, "option_key")
    matches = [item for item in options if _option_name(item) == normalized]
    if len(matches) != 1:
        raise StageContractError("CANDIDATE_OPTION_INVALID", option_key=normalized)
    return matches[0]


def _blocking_codes(runs: tuple[object, ...]) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                str(code)
                for run in runs
                for code in getattr(run, "blocked_reason_codes", ())
            }
        )
    )


def _demand_from_frame(frame: object) -> dict[str, int]:
    expected: dict[str, int] = {}
    for _, row in frame.iterrows():
        premise_id = _text(row.get("CODE"), "IMB.CODE")
        value = row.get("NB_LOC_TOT")
        if isinstance(value, bool) or not isinstance(value, Integral) or int(value) <= 0:
            raise StageContractError(
                "CANDIDATE_ASSIGNMENT_DEMAND_INVALID", premise_id=premise_id
            )
        expected[premise_id] = int(value)
    return expected


def _demand_from_records(records: tuple[object, ...]) -> dict[str, int]:
    expected: dict[str, int] = {}
    for item in records:
        premise_id = _text(getattr(item, "premise_id", ""), "premise_id")
        value = getattr(item, "total_demand", None)
        if isinstance(value, bool) or not isinstance(value, Integral) or int(value) <= 0:
            raise StageContractError(
                "CANDIDATE_ASSIGNMENT_DEMAND_INVALID", premise_id=premise_id
            )
        expected[premise_id] = int(value)
    return expected


def _pbo_allocations(option: object) -> dict[str, object]:
    return {
        str(item.candidate_id): getattr(item, "attributes", {}).get("allocated_demand")
        for item in getattr(option, "candidate_objects", ())
        if getattr(item, "feature_type", "") == "BOITE"
        and str(getattr(item, "attributes", {}).get("TYPE", "")).upper() == "PBO"
    }


def _native_assignment_scope(
    project_id: str,
    native: object,
    option_key: str,
    detail_level: str,
) -> tuple[
    object,
    tuple[object, ...],
    dict[str, object] | None,
    dict[str, int],
    tuple[str, ...],
    AssignmentScope,
]:
    if project_id == "EJA02-MRJ02":
        option = _select_option(tuple(native.options), option_key)
        return (
            option,
            tuple(option.logical_tree.candidate_relations),
            None,
            _demand_from_frame(native.planner_input.public_layers["IMB"]),
            _blocking_codes(tuple(option.stage_runs)),
            AssignmentScope.FULL_DEMAND,
        )
    if project_id == "HCA02":
        option = _select_option(tuple(native.options), option_key)
        return (
            option,
            tuple(option.candidate_relations),
            _pbo_allocations(option),
            _demand_from_records(tuple(native.demand.target_demands)),
            _blocking_codes((option.stage_run,)),
            AssignmentScope.INCREMENTAL_TARGET,
        )
    if project_id == "HCA03" and detail_level == "BASE":
        option = _select_option(tuple(native.options), option_key)
        return (
            option,
            tuple(option.candidate_relations),
            _pbo_allocations(option),
            _demand_from_records(tuple(native.demand.target_demands)),
            _blocking_codes((option.stage_run,)),
            AssignmentScope.INCREMENTAL_TARGET,
        )
    if project_id == "HCA03" and detail_level == "DETAILED":
        option = _select_option(tuple(native.options), option_key)
        access_key = _option_name(option).split(":", 1)[0]
        access_option = _select_option(tuple(native.base.options), access_key)
        runs = (
            option.corridor.stage_run,
            option.scheme.stage_run,
            option.capacity.stage_run,
            option.fibre_draft.stage_run,
            option.final_review.stage_run,
        )
        return (
            option,
            tuple(access_option.candidate_relations),
            _pbo_allocations(access_option),
            _demand_from_records(tuple(native.base.demand.target_demands)),
            _blocking_codes(runs),
            AssignmentScope.INCREMENTAL_TARGET,
        )
    raise StageContractError("CANDIDATE_FREEZE_ADAPTER_UNSUPPORTED")


def freeze_unified_option(result: object, option_key: str) -> FrozenCandidatePackage:
    """Freeze one reviewed unified option without reading hidden truth."""

    from .unified_pipeline import UnifiedAssistedDesignResult

    if not isinstance(result, UnifiedAssistedDesignResult):
        raise StageContractError("CANDIDATE_UNIFIED_RESULT_REQUIRED")
    native = result.native_result
    planner_input = getattr(native, "planner_input", None)
    if planner_input is None:
        planner_input = getattr(getattr(native, "base", None), "planner_input", None)
    if planner_input is None or planner_input.public_digest != result.public_digest:
        raise StageContractError("CANDIDATE_FREEZE_SCOPE_MISMATCH")
    detail_level = result.request.detail_level.value
    _, relations, pbo_allocations, expected, blockers, scope = _native_assignment_scope(
        result.request.project_id,
        native,
        option_key,
        detail_level,
    )
    if blockers:
        raise StageContractError("CANDIDATE_FREEZE_BLOCKED", blockers=blockers)
    accepted_types = {"SERVES_PREMISE", "PBO_TO_IMB"}
    assignments: list[BuildingBoxAssignment] = []
    for relation in relations:
        if str(getattr(relation, "relation_type", "")) not in accepted_types:
            continue
        if getattr(relation, "input_version", None) != result.public_digest:
            raise StageContractError("CANDIDATE_FREEZE_SCOPE_MISMATCH")
        source = _text(getattr(relation, "source_object_id", ""), "source_object_id")
        target = _text(getattr(relation, "target_object_id", ""), "target_object_id")
        if pbo_allocations is not None and source not in pbo_allocations:
            raise StageContractError("CANDIDATE_ASSIGNMENT_BOX_INVALID")
        if not target.startswith("IMB:") or len(target) <= 4:
            raise StageContractError("CANDIDATE_ASSIGNMENT_PREMISE_INVALID")
        value = getattr(relation, "attributes", {}).get("allocated_demand")
        if value is None and pbo_allocations is not None:
            value = pbo_allocations[source]
        if isinstance(value, bool) or not isinstance(value, Integral):
            raise StageContractError("CANDIDATE_ASSIGNMENT_DEMAND_INVALID")
        assignments.append(
            BuildingBoxAssignment.create(
                project_id=result.request.project_id,
                scenario_id=result.request.scenario.scenario_id,
                premise_id=target[4:],
                box_candidate_id=source,
                allocated_demand=int(value),
                source_relation_id=str(relation.candidate_id),
                generation_rule=str(relation.generation_rule),
            )
        )
    assigned: dict[str, int] = {}
    for item in assignments:
        assigned[item.premise_id] = assigned.get(item.premise_id, 0) + item.allocated_demand
    if assigned != expected:
        raise StageContractError(
            "CANDIDATE_ASSIGNMENT_DEMAND_MISMATCH",
            expected_count=len(expected),
            assigned_count=len(assigned),
        )
    return FrozenCandidatePackage.create(
        adapter_id=result.adapter_id,
        project_id=result.request.project_id,
        scenario_id=result.request.scenario.scenario_id,
        public_digest=result.public_digest,
        option_key=_text(option_key, "option_key"),
        detail_level=detail_level,
        assignment_scope=scope,
        assignments=tuple(assignments),
        engineering_hard_failure_codes=(),
    )


__all__ = [
    "AssignmentScope",
    "BuildingBoxAssignment",
    "FrozenCandidatePackage",
    "freeze_unified_option",
]
