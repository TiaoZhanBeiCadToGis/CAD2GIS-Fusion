"""Missing-aware ranking for completed EJA02 research options."""

from __future__ import annotations

from dataclasses import dataclass, replace

from .eja02_planner import Eja02AssistedDesignResult

_MISSING_WITHOUT_INPUT = (
    "CONSTRUCTION_COST",
    "FORMAL_PRODUCT_COMPLIANCE",
    "OPTICAL_POWER_BUDGET",
    "PERMIT_FEASIBILITY",
)


@dataclass(frozen=True)
class Eja02OptionScore:
    objective: str
    eligible: bool
    score: float | None
    numerator: float
    denominator: float
    metric_scores: tuple[tuple[str, float], ...]
    missing_metrics: tuple[str, ...]
    hard_failure_codes: tuple[str, ...]
    rank: int | None = None


def score_eja02_options(result: Eja02AssistedDesignResult) -> tuple[Eja02OptionScore, ...]:
    eligible_options = [
        option for option in result.options
        if not any(run.blocked_reason_codes for run in (*result.common_stage_runs, *option.stage_runs))
        and option.capacity is not None
        and option.final_review is not None
    ]
    variances = [float(option.aggregation.report.metrics["load_variance"])
                 for option in eligible_options]
    low = min(variances) if variances else 0.0
    high = max(variances) if variances else 0.0
    route_lengths = [
        float(option.routing.report.metrics["carrier_core_length_m"])
        + float(option.routing.report.metrics["branch_access_gap_total_m"])
        + float(option.routing.report.metrics["root_access_gap_m"] or 0.0)
        for option in eligible_options
    ]
    shortest_route = min(route_lengths) if route_lengths else 0.0
    longest_route = max(route_lengths) if route_lengths else 0.0
    scores: list[Eja02OptionScore] = []
    for option in result.options:
        hard = tuple(sorted({code for run in (*result.common_stage_runs, *option.stage_runs)
                             for code in run.blocked_reason_codes}))
        eligible = option in eligible_options
        if not eligible:
            scores.append(Eja02OptionScore(
                option.objective, False, None, 0.0, 0.0, (),
                _MISSING_WITHOUT_INPUT, hard, None,
            ))
            continue
        capacity = option.capacity
        variance = float(option.aggregation.report.metrics["load_variance"])
        balance = 1.0 if high == low else 1.0 - ((variance - low) / (high - low))
        routed = int(option.routing.report.metrics["routed_branch_count"])
        total = int(option.routing.report.metrics["total_branch_count"])
        relative_length = (
            float(option.routing.report.metrics["carrier_core_length_m"])
            + float(option.routing.report.metrics["branch_access_gap_total_m"])
            + float(option.routing.report.metrics["root_access_gap_m"] or 0.0)
        )
        route_score = (
            1.0
            if longest_route == shortest_route
            else 1.0 - ((relative_length - shortest_route) / (longest_route - shortest_route))
        )
        pbo_capacity_ok = all(
            0 < int(item.attributes["allocated_demand"]) <= int(item.attributes["capacity"])
            for item in option.access.candidate_objects
        )
        tree_metrics = option.logical_tree.report.metrics
        metrics = (
            ("AGGREGATOR_LOAD_VARIANCE", balance),
            ("CARRIER_EVIDENCE_COVERAGE", routed / total if total else 0.0),
            ("DEMAND_CONSERVATION", 1.0 if capacity.report.metrics["demand_conservation_error"] == 0 else 0.0),
            ("PBO_CAPACITY_COMPLIANCE", 1.0 if pbo_capacity_ok else 0.0),
            ("RELATIVE_ROUTE_LENGTH", route_score),
            ("ROOT_REACHABILITY", 1.0 if tree_metrics["reachable_pbo_count"] == tree_metrics["pbo_count"] else 0.0),
        )
        numerator = sum(value for _, value in metrics)
        denominator = float(len(metrics))
        scores.append(Eja02OptionScore(
            option.objective, True, numerator / denominator, numerator, denominator,
            metrics, _MISSING_WITHOUT_INPUT, (), None,
        ))
    ranked = sorted(
        (item for item in scores if item.eligible),
        key=lambda item: (-(item.score or 0.0), item.objective),
    )
    rank_by_objective = {item.objective: index for index, item in enumerate(ranked, start=1)}
    return tuple(
        replace(item, rank=rank_by_objective[item.objective]) if item.eligible else item
        for item in scores
    )


__all__ = ["Eja02OptionScore", "score_eja02_options"]
