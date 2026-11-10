"""Deterministic HCA03 global routing-scheme selection."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from types import MappingProxyType

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from .hca03_corridor import Hca03CorridorResult, Hca03RouteAlternative
from .hca03_incremental import Hca03DesignObjective, Hca03IncrementalOption
from .hca03_planner import Hca03PlannerInput
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)

_RULE_REF = "SHARED-HCA03-SCHEME-SELECTION-001@1.0.0"
_TOLERANCE = 1e-6


class Hca03RoutingObjective(str, Enum):
    CORE_LENGTH_MIN = "CORE_LENGTH_MIN"
    LOAD_BALANCED = "LOAD_BALANCED"


@dataclass(frozen=True)
class Hca03BpeAssignment:
    assignment_id: str
    premise_id: str
    pbo_candidate_id: str
    bpe_code: str
    route_alternative_id: str
    allocated_demand: int
    authority: str = "RULE_DERIVED"


@dataclass(frozen=True)
class Hca03SchemeResult:
    access_objective: Hca03DesignObjective
    routing_objective: Hca03RoutingObjective
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    assignments: tuple[Hca03BpeAssignment, ...]
    metrics: Mapping[str, object]


def _pbo_demands(access_option: Hca03IncrementalOption) -> dict[str, tuple[str, int]]:
    demands: dict[str, tuple[str, int]] = {}
    for item in access_option.candidate_objects:
        if item.feature_type != "BOITE" or str(item.attributes.get("TYPE", "")).upper() != "PBO":
            continue
        if item.candidate_id in demands:
            raise StageContractError("SCHEME_PBO_DUPLICATE")
        premise = str(item.attributes.get("premise_id") or "").strip()
        demand = item.attributes.get("allocated_demand")
        if not premise or not isinstance(demand, int) or isinstance(demand, bool) or demand <= 0:
            raise StageContractError("SCHEME_PBO_DEMAND_INVALID")
        demands[item.candidate_id] = (premise, demand)
    if not demands:
        raise StageContractError("SCHEME_PBO_MISSING")
    return demands


def _group_alternatives(
    corridor_result: Hca03CorridorResult,
    pbo_demands: Mapping[str, tuple[str, int]],
) -> dict[str, tuple[Hca03RouteAlternative, ...]]:
    if corridor_result.report.hard_failure_codes:
        raise StageContractError("UPSTREAM_BLOCKED")
    grouped: dict[str, list[Hca03RouteAlternative]] = defaultdict(list)
    alternative_ids: set[str] = set()
    pairs: set[tuple[str, str]] = set()
    for item in corridor_result.alternatives:
        if item.alternative_id in alternative_ids:
            raise StageContractError("SCHEME_ALTERNATIVE_DUPLICATE")
        alternative_ids.add(item.alternative_id)
        if item.pbo_candidate_id not in pbo_demands:
            raise StageContractError("SCHEME_ALTERNATIVE_ORPHAN")
        pair = (item.pbo_candidate_id, item.bpe_code)
        if pair in pairs:
            raise StageContractError("SCHEME_ALTERNATIVE_DUPLICATE")
        pairs.add(pair)
        grouped[item.pbo_candidate_id].append(item)
    missing = sorted(set(pbo_demands) - set(grouped))
    if missing:
        raise StageContractError("SCHEME_ALTERNATIVE_MISSING", pbo_ids=missing)
    return {
        pbo_id: tuple(
            sorted(
                items,
                key=lambda item: (
                    item.total_estimated_length_m,
                    item.carrier_core_length_m,
                    item.bpe_code,
                    item.alternative_id,
                ),
            )
        )
        for pbo_id, items in sorted(grouped.items())
    }


def _shortest(grouped: Mapping[str, Sequence[Hca03RouteAlternative]]) -> tuple[Hca03RouteAlternative, ...]:
    return tuple(items[0] for _, items in sorted(grouped.items()))


def _integral_selection(
    result: object,
    alternatives: Sequence[Hca03RouteAlternative],
    grouped: Mapping[str, Sequence[Hca03RouteAlternative]],
) -> tuple[Hca03RouteAlternative, ...] | None:
    if not bool(getattr(result, "success", False)) or getattr(result, "x", None) is None:
        return None
    values = np.asarray(result.x[: len(alternatives)], dtype=float)
    if not np.all(np.isfinite(values)) or np.any(np.abs(values - np.rint(values)) > _TOLERANCE):
        return None
    chosen = tuple(alternatives[index] for index, value in enumerate(values) if value >= 0.5)
    if len(chosen) != len(grouped) or {item.pbo_candidate_id for item in chosen} != set(grouped):
        return None
    return chosen


def _balanced(
    grouped: Mapping[str, Sequence[Hca03RouteAlternative]],
    pbo_demands: Mapping[str, tuple[str, int]],
) -> tuple[Hca03RouteAlternative, ...] | None:
    alternatives = tuple(
        sorted(
            (item for items in grouped.values() for item in items),
            key=lambda item: (item.pbo_candidate_id, item.bpe_code, item.alternative_id),
        )
    )
    count = len(alternatives)
    bpes = tuple(sorted({item.bpe_code for item in alternatives}))
    rows = len(grouped) + len(bpes)
    matrix = lil_matrix((rows, count + 1), dtype=float)
    lower = np.full(rows, -np.inf)
    upper = np.zeros(rows)
    for row, pbo_id in enumerate(sorted(grouped)):
        for index, item in enumerate(alternatives):
            if item.pbo_candidate_id == pbo_id:
                matrix[row, index] = 1
        lower[row] = 1
        upper[row] = 1
    for offset, bpe in enumerate(bpes, start=len(grouped)):
        for index, item in enumerate(alternatives):
            if item.bpe_code == bpe:
                matrix[offset, index] = pbo_demands[item.pbo_candidate_id][1]
        matrix[offset, count] = -1
        upper[offset] = 0
    base_constraint = LinearConstraint(matrix.tocsr(), lower, upper)
    integrality = np.ones(count + 1, dtype=int)
    bounds = Bounds(np.zeros(count + 1), np.array([1.0] * count + [sum(v[1] for v in pbo_demands.values())]))

    first_cost = np.zeros(count + 1)
    first_cost[count] = 1
    first = milp(first_cost, integrality=integrality, bounds=bounds, constraints=base_constraint)
    if _integral_selection(first, alternatives, grouped) is None:
        return None
    max_load = round(float(first.x[count]))
    fix_load = LinearConstraint(
        np.array([[0.0] * count + [1.0]]),
        np.array([max_load], dtype=float),
        np.array([max_load], dtype=float),
    )

    lengths_mm = np.array(
        [round(item.carrier_core_length_m * 1000) for item in alternatives] + [0], dtype=float
    )
    second = milp(
        lengths_mm,
        integrality=integrality,
        bounds=bounds,
        constraints=(base_constraint, fix_load),
    )
    if _integral_selection(second, alternatives, grouped) is None:
        return None
    length_optimum = round(float(np.dot(lengths_mm, second.x)))
    fix_length = LinearConstraint(
        lengths_mm.reshape(1, -1),
        np.array([length_optimum], dtype=float),
        np.array([length_optimum], dtype=float),
    )

    stable_rank = np.array([float(index + 1) for index in range(count)] + [0.0])
    third = milp(
        stable_rank,
        integrality=integrality,
        bounds=bounds,
        constraints=(base_constraint, fix_load, fix_length),
    )
    chosen = _integral_selection(third, alternatives, grouped)
    if chosen is None:
        return None
    return tuple(sorted(chosen, key=lambda item: item.pbo_candidate_id))


def _assignment(
    planner_input: Hca03PlannerInput,
    access_objective: Hca03DesignObjective,
    routing_objective: Hca03RoutingObjective,
    item: Hca03RouteAlternative,
    premise_id: str,
    demand: int,
    ordinal: int,
) -> Hca03BpeAssignment:
    assignment_id = stable_candidate_id(
        planner_input.scenario_id,
        AssistedDesignStage.SCHEME_SELECTION,
        f"{_RULE_REF}:{access_objective.value}:{routing_objective.value}",
        (item.pbo_candidate_id, item.alternative_id, f"BOITE:{item.bpe_code}"),
        ordinal,
    )
    return Hca03BpeAssignment(
        assignment_id=assignment_id,
        premise_id=premise_id,
        pbo_candidate_id=item.pbo_candidate_id,
        bpe_code=item.bpe_code,
        route_alternative_id=item.alternative_id,
        allocated_demand=demand,
    )


def _metrics(
    assignments: Sequence[Hca03BpeAssignment],
    selected: Sequence[Hca03RouteAlternative],
    shortest_length: float,
) -> Mapping[str, object]:
    route_by_id = {item.alternative_id: item for item in selected}
    per_bpe: dict[str, dict[str, object]] = {}
    for assignment in assignments:
        values = per_bpe.setdefault(
            assignment.bpe_code,
            {"premise_ids": set(), "pbo_count": 0, "demand": 0},
        )
        values["premise_ids"].add(assignment.premise_id)
        values["pbo_count"] += 1
        values["demand"] += assignment.allocated_demand
    normalized = {
        code: {
            "premise_count": len(values["premise_ids"]),
            "pbo_count": values["pbo_count"],
            "demand": values["demand"],
        }
        for code, values in sorted(per_bpe.items())
    }
    loads = [int(values["demand"]) for values in normalized.values()]
    total_length = sum(route_by_id[item.route_alternative_id].carrier_core_length_m for item in assignments)
    mean = sum(loads) / len(loads) if loads else 0.0
    variance = sum((value - mean) ** 2 for value in loads) / len(loads) if loads else 0.0
    return MappingProxyType(
        {
            "assignment_count": len(assignments),
            "premise_count": len({item.premise_id for item in assignments}),
            "total_demand": sum(item.allocated_demand for item in assignments),
            "per_bpe": MappingProxyType(normalized),
            "maximum_bpe_demand": max(loads) if loads else 0,
            "bpe_load_range": max(loads) - min(loads) if loads else 0,
            "bpe_load_variance": variance,
            "total_core_length_m": total_length,
            "added_length_vs_shortest_m": total_length - shortest_length,
            "construction_grade": False,
        }
    )


def _result(
    planner_input: Hca03PlannerInput,
    access_option: Hca03IncrementalOption,
    corridor_result: Hca03CorridorResult,
    routing_objective: Hca03RoutingObjective,
    selected: Sequence[Hca03RouteAlternative] | None,
    pbo_demands: Mapping[str, tuple[str, int]],
    shortest_length: float,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> Hca03SchemeResult:
    findings: tuple[StageFinding, ...] = ()
    assignments: tuple[Hca03BpeAssignment, ...] = ()
    if selected is None:
        findings = (
            StageFinding(
                code="SCHEME_OPTIMIZATION_FAILED",
                severity=StageFindingSeverity.ERROR,
                rule_ref=_RULE_REF,
                message="The bounded integer optimizer did not return a complete integral scheme.",
                suggested_action="Review route candidates and solver diagnostics; do not use a partial scheme.",
                blocking=True,
                object_ref="HCA03:SCHEME",
            ),
        )
    else:
        assignments = tuple(
            _assignment(
                planner_input,
                access_option.objective,
                routing_objective,
                item,
                pbo_demands[item.pbo_candidate_id][0],
                pbo_demands[item.pbo_candidate_id][1],
                ordinal,
            )
            for ordinal, item in enumerate(sorted(selected, key=lambda value: value.pbo_candidate_id), 1)
        )
    metrics = _metrics(assignments, selected or (), shortest_length)
    report = build_stage_review_report(
        stage=AssistedDesignStage.SCHEME_SELECTION,
        findings=findings,
        metrics=dict(metrics),
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.SCHEME_SELECTION,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=corridor_result.stage_run.business_digest,
        candidate_ids=tuple(item.assignment_id for item in assignments),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca03SchemeResult(
        access_objective=access_option.objective,
        routing_objective=routing_objective,
        stage_run=run,
        report=report,
        findings=findings,
        assignments=assignments,
        metrics=metrics,
    )


def select_hca03_schemes(
    planner_input: Hca03PlannerInput,
    access_option: Hca03IncrementalOption,
    corridor_result: Hca03CorridorResult,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> tuple[Hca03SchemeResult, ...]:
    if access_option.stage_run.stage is not AssistedDesignStage.PBO_PLANNING:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if corridor_result.stage_run.stage is not AssistedDesignStage.CARRIER_ROUTING:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if corridor_result.access_objective is not access_option.objective:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="access_objective")
    if access_option.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    pbo_demands = _pbo_demands(access_option)
    grouped = _group_alternatives(corridor_result, pbo_demands)
    shortest = _shortest(grouped)
    shortest_length = sum(item.carrier_core_length_m for item in shortest)
    balanced = _balanced(grouped, pbo_demands)
    return (
        _result(
            planner_input,
            access_option,
            corridor_result,
            Hca03RoutingObjective.CORE_LENGTH_MIN,
            shortest,
            pbo_demands,
            shortest_length,
            rule_digest=rule_digest,
            generated_at=generated_at,
        ),
        _result(
            planner_input,
            access_option,
            corridor_result,
            Hca03RoutingObjective.LOAD_BALANCED,
            balanced,
            pbo_demands,
            shortest_length,
            rule_digest=rule_digest,
            generated_at=generated_at,
        ),
    )


__all__ = [
    "Hca03BpeAssignment",
    "Hca03RoutingObjective",
    "Hca03SchemeResult",
    "select_hca03_schemes",
]
