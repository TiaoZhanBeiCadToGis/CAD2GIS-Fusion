"""Deterministic, scenario-scoped logical BPE aggregation for EJA02."""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

import geopandas as gpd
import yaml

from .eja02_planner import Eja02PlannerInput
from .models import (
    CandidateKind,
    CandidateObject,
    CandidateRelation,
    ConstraintResult,
    ConstraintStatus,
)
from .pbo_planning import PboPlanningResult
from .rule_authority import RuleAuthorityLevel, RuleExecutionContext, RuleExecutionMode
from .rule_registry import EngineeringRuleRegistry
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)


class AggregationObjective(str, Enum):
    BALANCED_CAPACITY = "BALANCED_CAPACITY"
    FEWER_AGGREGATORS = "FEWER_AGGREGATORS"
    CARRIER_AWARE = "CARRIER_AWARE"


@dataclass(frozen=True)
class AggregationPlanResult:
    objective: AggregationObjective
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    candidate_objects: tuple[CandidateObject, ...]
    candidate_relations: tuple[CandidateRelation, ...]


def _load_config(path: Path) -> Mapping[str, object]:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise StageContractError("EJA02_MVP_CONFIG_INVALID") from exc
    if not isinstance(raw, Mapping) or raw.get("config_id") != "eja02_mvp_v1":
        raise StageContractError("EJA02_MVP_CONFIG_INVALID")
    objectives = raw.get("aggregation_objectives")
    if not isinstance(objectives, list):
        raise StageContractError("EJA02_MVP_CONFIG_INVALID")
    try:
        parsed = tuple(AggregationObjective(item["objective_id"]) for item in objectives)
    except (KeyError, TypeError, ValueError) as exc:
        raise StageContractError("EJA02_MVP_CONFIG_INVALID") from exc
    if parsed != tuple(AggregationObjective):
        raise StageContractError("EJA02_MVP_CONFIG_INVALID")
    return raw


def _active_test_rules(registry: EngineeringRuleRegistry, context: RuleExecutionContext):
    if context.mode is not RuleExecutionMode.SCENARIO or context.scenario_id != "eja02_mvp_v1":
        raise StageContractError("TEST_ASSUMPTION_REQUIRED")
    active = {rule.rule_id: rule for rule in registry.active_rules(execution_context=context)}
    required = {
        "MRC-EJA02-BPE-SEARCH-TEST-001",
        "MRC-EJA02-BPE-BRANCH-TEST-001",
        "MRC-EJA02-RELATIVE-COST-TEST-001",
    }
    if not required <= set(active) or any(
        active[rule_id].authority_level is not RuleAuthorityLevel.TEST_ONLY for rule_id in required
    ):
        raise StageContractError("TEST_ASSUMPTION_REQUIRED")
    return active


def _ordered_pbos(pbo_result: PboPlanningResult) -> list[CandidateObject]:
    return sorted(
        pbo_result.candidate_objects,
        key=lambda item: (
            round(item.proposed_geometry.x, 12) if item.proposed_geometry is not None else 0.0,
            round(item.proposed_geometry.y, 12) if item.proposed_geometry is not None else 0.0,
            str(item.attributes["premise_id"]),
            int(item.attributes["logical_sequence"]),
            item.candidate_id,
        ),
    )


def _partition(values: Sequence[CandidateObject], count: int) -> tuple[tuple[CandidateObject, ...], ...]:
    if count <= 0 or count > len(values):
        raise StageContractError("AGGREGATION_RANGE_INVALID")
    base, remainder = divmod(len(values), count)
    sizes = [base + (1 if index < remainder else 0) for index in range(count)]
    groups = []
    position = 0
    for size in sizes:
        groups.append(tuple(values[position : position + size]))
        position += size
    return tuple(groups)


def _premise_bundles(
    values: Sequence[CandidateObject],
) -> tuple[tuple[CandidateObject, ...], ...]:
    ordered_ids: list[str] = []
    grouped: dict[str, list[CandidateObject]] = {}
    for item in values:
        premise_id = str(item.attributes["premise_id"])
        if premise_id not in grouped:
            ordered_ids.append(premise_id)
            grouped[premise_id] = []
        grouped[premise_id].append(item)
    return tuple(
        tuple(
            sorted(
                grouped[premise_id],
                key=lambda item: (int(item.attributes["logical_sequence"]), item.candidate_id),
            )
        )
        for premise_id in ordered_ids
    )


def _partition_premise_bundles(
    values: Sequence[CandidateObject], count: int, maximum: int
) -> tuple[tuple[CandidateObject, ...], ...]:
    """Create ordered groups without cutting one premise bundle at a boundary."""
    bundles = list(_premise_bundles(values))
    if count <= 0 or count > len(bundles) or any(len(bundle) > maximum for bundle in bundles):
        raise StageContractError("AGGREGATION_RANGE_INVALID")
    groups: list[tuple[CandidateObject, ...]] = []
    position = 0
    remaining_items = sum(len(bundle) for bundle in bundles)
    for group_index in range(count):
        remaining_groups = count - group_index
        target = (remaining_items + remaining_groups - 1) // remaining_groups
        current: list[CandidateObject] = []
        while position < len(bundles):
            bundle = bundles[position]
            bundles_after = len(bundles) - position - 1
            must_leave = remaining_groups - 1
            would_exceed_target = current and len(current) + len(bundle) > target
            would_exceed_maximum = len(current) + len(bundle) > maximum
            if (would_exceed_target or would_exceed_maximum) and bundles_after >= must_leave:
                break
            current.extend(bundle)
            position += 1
            if len(bundles) - position == must_leave:
                break
        if not current or len(current) > maximum:
            raise StageContractError("AGGREGATION_RANGE_INVALID")
        groups.append(tuple(current))
        remaining_items -= len(current)
    if position != len(bundles):
        raise StageContractError("AGGREGATION_RANGE_INVALID")
    return tuple(groups)


def _balanced_partition(
    values: Sequence[CandidateObject], count: int, maximum: int
) -> tuple[tuple[CandidateObject, ...], ...]:
    """Balance demand by indivisible premise bundles with deterministic LPT assignment."""
    if count <= 0 or count > len(values) or maximum <= 0:
        raise StageContractError("AGGREGATION_RANGE_INVALID")
    groups: list[list[CandidateObject]] = [[] for _ in range(count)]
    loads = [0] * count
    by_premise: dict[str, list[CandidateObject]] = {}
    for item in values:
        by_premise.setdefault(str(item.attributes["premise_id"]), []).append(item)
    bundles = sorted(
        (
            (
                premise_id,
                tuple(sorted(items, key=lambda item: (int(item.attributes["logical_sequence"]), item.candidate_id))),
            )
            for premise_id, items in by_premise.items()
        ),
        key=lambda bundle: (
            -sum(int(item.attributes["allocated_demand"]) for item in bundle[1]),
            -len(bundle[1]),
            bundle[0],
        ),
    )
    for _, bundle in bundles:
        eligible = [
            index for index, group in enumerate(groups)
            if len(group) + len(bundle) <= maximum
        ]
        if not eligible:
            raise StageContractError("AGGREGATION_RANGE_INVALID")
        selected = min(eligible, key=lambda index: (loads[index], len(groups[index]), index))
        groups[selected].extend(bundle)
        loads[selected] += sum(int(item.attributes["allocated_demand"]) for item in bundle)
    return tuple(tuple(group) for group in groups)


def _carrier_nodes(planner_input: Eja02PlannerInput) -> tuple[tuple[str, object], ...]:
    ptech = planner_input.public_layers["PTECH"]
    infra = planner_input.public_layers["INFRASTRUCTURE"]
    if ptech.empty or infra.empty:
        return ()
    deployed_nodes = {
        str(row.get("CODE") or "").strip(): row.geometry
        for _, row in ptech.iterrows()
        if str(row.get("CODE") or "").strip()
        and str(row.get("TYPE") or "").strip().upper() == "CHAMBRE"
        and str(row.get("STATUT") or "").strip().upper() == "DEPLOYE"
        and row.geometry is not None
        and not row.geometry.is_empty
    }
    connected: set[str] = set()
    for _, row in infra.iterrows():
        origin = str(row.get("ORIGINE") or "").strip()
        extremity = str(row.get("EXTREMITE") or "").strip()
        if (
            origin in deployed_nodes
            and extremity in deployed_nodes
            and origin != extremity
            and str(row.get("TYPE") or "").strip().upper() == "SOUTERRAIN"
            and str(row.get("STATUT") or "").strip().upper() == "DEPLOYE"
        ):
            connected.update((origin, extremity))
    return tuple((code, deployed_nodes[code]) for code in sorted(connected))


def _carrier_order(
    planner_input: Eja02PlannerInput,
    values: Sequence[CandidateObject],
) -> tuple[list[CandidateObject], float] | None:
    """Order PBOs by their closest evidenced carrier node, with metric gap evidence."""
    nodes = _carrier_nodes(planner_input)
    if not nodes:
        return None
    crs = planner_input.public_layers["PTECH"].crs
    geometries = [item.proposed_geometry for item in values] + [item[1] for item in nodes]
    series = gpd.GeoSeries(geometries, crs=crs)
    try:
        if series.crs is not None and series.crs.is_geographic:
            metric_crs = series.estimate_utm_crs()
            if metric_crs is not None:
                series = series.to_crs(metric_crs)
    except (ValueError, RuntimeError):
        return None
    split = len(values)
    pbo_points = tuple(series.iloc[:split])
    node_points = tuple(series.iloc[split:])
    assignments: list[tuple[str, float, CandidateObject]] = []
    for item, point in zip(values, pbo_points, strict=True):
        distances = [float(point.distance(node)) for node in node_points]
        position = min(range(len(nodes)), key=lambda index: (distances[index], nodes[index][0]))
        assignments.append((nodes[position][0], distances[position], item))
    assignments.sort(
        key=lambda value: (
            value[0],
            value[1],
            str(value[2].attributes["premise_id"]),
            int(value[2].attributes["logical_sequence"]),
            value[2].candidate_id,
        )
    )
    return [item for _, _, item in assignments], sum(distance for _, distance, _ in assignments)


def _objective_group_count(objective, total, target, maximum):
    divisor = maximum if objective is AggregationObjective.FEWER_AGGREGATORS else target
    return (total + divisor - 1) // divisor


def generate_eja02_aggregation_plans(
    planner_input: Eja02PlannerInput,
    pbo_result: PboPlanningResult,
    *,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
    config_path: Path,
    generated_at: datetime,
    locked_pbo_parents: Mapping[str, str] | None = None,
    objectives: Sequence[AggregationObjective | str] | None = None,
) -> tuple[AggregationPlanResult, ...]:
    if pbo_result.stage_run.blocked_reason_codes:
        raise StageContractError("UPSTREAM_BLOCKED")
    if pbo_result.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    config = _load_config(config_path)
    active = _active_test_rules(registry, execution_context)
    search = active["MRC-EJA02-BPE-SEARCH-TEST-001"].parameters
    branch = active["MRC-EJA02-BPE-BRANCH-TEST-001"].parameters
    relative_cost = active["MRC-EJA02-RELATIVE-COST-TEST-001"].parameters
    minimum = int(search["minimum"])
    maximum_count = int(search["maximum"])
    target = int(branch["target"])
    max_branch = int(branch["maximum"])
    if not (1 <= minimum <= maximum_count and 1 <= target <= max_branch):
        raise StageContractError("AGGREGATION_RULE_INVALID")
    ordered_pbos = _ordered_pbos(pbo_result)
    root = f"SITE:{planner_input.public_layers['SITE'].iloc[0]['CODE']}"
    locks = dict(locked_pbo_parents or {})
    selected_objectives = tuple(
        AggregationObjective(item) for item in (tuple(AggregationObjective) if objectives is None else objectives)
    )
    if not selected_objectives or len(selected_objectives) != len(set(selected_objectives)):
        raise StageContractError("AGGREGATION_OBJECTIVE_INVALID")
    results: list[AggregationPlanResult] = []
    for objective in selected_objectives:
        group_count = _objective_group_count(objective, len(ordered_pbos), target, max_branch)
        if not minimum <= group_count <= maximum_count:
            raise StageContractError("AGGREGATION_RANGE_INVALID", objective=objective.value)
        grouping_strategy = "SPATIAL_SEQUENCE"
        carrier_access_gap_m = None
        carrier_order = None
        if objective is AggregationObjective.BALANCED_CAPACITY:
            groups = _balanced_partition(ordered_pbos, group_count, max_branch)
            grouping_strategy = "DEMAND_LPT"
        elif objective is AggregationObjective.CARRIER_AWARE:
            carrier_order = _carrier_order(planner_input, ordered_pbos)
            if carrier_order is None:
                groups = _partition_premise_bundles(ordered_pbos, group_count, max_branch)
            else:
                ordered_by_carrier, carrier_access_gap_m = carrier_order
                groups = _partition_premise_bundles(
                    ordered_by_carrier, group_count, max_branch
                )
                grouping_strategy = "CARRIER_ANCHOR"
        else:
            groups = _partition_premise_bundles(ordered_pbos, group_count, max_branch)
        objects: list[CandidateObject] = []
        relations: list[CandidateRelation] = []
        parent_by_pbo: dict[str, str] = {}
        for sequence, members in enumerate(groups, start=1):
            member_ids = tuple(item.candidate_id for item in members)
            bpe_id = stable_candidate_id(
                planner_input.scenario_id,
                AssistedDesignStage.BPE_AGGREGATION,
                f"MRC-EJA02-BPE-BRANCH-TEST-001@1.0.0:{objective.value}",
                member_ids,
                sequence,
            )
            aggregate_demand = sum(int(item.attributes["allocated_demand"]) for item in members)
            objects.append(
                CandidateObject(
                    scenario_id=planner_input.scenario_id,
                    candidate_id=bpe_id,
                    candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                    feature_type="BOITE",
                    source_objects=list(member_ids),
                    generation_rule="MRC-EJA02-BPE-BRANCH-TEST-001",
                    design_reason=f"Logical BPE aggregation for {objective.value} objective.",
                    input_version=planner_input.public_digest,
                    rule_version="1.0.0",
                    confidence=0.65,
                    constraint_results=[
                        ConstraintResult(
                            rule_id="BPE_BRANCH_LIMIT",
                            status=ConstraintStatus.PASS,
                            hard_constraint=True,
                            message="Downstream PBO branch count is within the scenario-only maximum.",
                            candidate_ids=[bpe_id],
                            details={"pbo_count": len(members), "maximum": max_branch},
                        )
                    ],
                    proposed_geometry=None,
                    code=None,
                    attributes={
                        "TYPE": "BPE",
                        "objective": objective.value,
                        "pbo_count": len(members),
                        "aggregate_demand": aggregate_demand,
                        "logical_location_only": True,
                        "construction_length_m": None,
                    },
                    extensions={
                        "depends_on_candidate_ids": list(member_ids),
                        "test_assumption_rule_refs": list(config["test_assumption_rule_refs"]),
                    },
                )
            )
            pm_relation_id = stable_candidate_id(
                planner_input.scenario_id,
                AssistedDesignStage.BPE_AGGREGATION,
                f"MRC-EJA02-TREE-001@1.0.0:{objective.value}:PM_TO_BPE",
                (root, bpe_id),
                sequence,
            )
            relations.append(
                CandidateRelation(
                    scenario_id=planner_input.scenario_id,
                    candidate_id=pm_relation_id,
                    candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                    relation_type="PM_TO_BPE",
                    source_object_id=root,
                    target_object_id=bpe_id,
                    source_objects=[root],
                    generation_rule="MRC-EJA02-TREE-001",
                    design_reason="Single PM is the logical upstream parent of each BPE candidate.",
                    input_version=planner_input.public_digest,
                    rule_version="1.0.0",
                    confidence=0.8,
                    attributes={"objective": objective.value},
                    extensions={"depends_on_candidate_ids": [bpe_id]},
                )
            )
            for member_index, member in enumerate(members, start=1):
                relation_id = stable_candidate_id(
                    planner_input.scenario_id,
                    AssistedDesignStage.BPE_AGGREGATION,
                    f"MRC-EJA02-BPE-BRANCH-TEST-001@1.0.0:{objective.value}:AGGREGATES_PBO",
                    (bpe_id, member.candidate_id),
                    member_index,
                )
                relations.append(
                    CandidateRelation(
                        scenario_id=planner_input.scenario_id,
                        candidate_id=relation_id,
                        candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                        relation_type="AGGREGATES_PBO",
                        source_object_id=bpe_id,
                        target_object_id=member.candidate_id,
                        source_objects=[member.candidate_id],
                        generation_rule="MRC-EJA02-BPE-BRANCH-TEST-001",
                        design_reason="Each PBO has exactly one logical BPE parent.",
                        input_version=planner_input.public_digest,
                        rule_version="1.0.0",
                        confidence=0.7,
                        attributes={"objective": objective.value},
                        extensions={"depends_on_candidate_ids": [bpe_id, member.candidate_id]},
                    )
                )
                parent_by_pbo[member.candidate_id] = bpe_id
        for pbo_id, locked_bpe_id in locks.items():
            if parent_by_pbo.get(pbo_id) != locked_bpe_id:
                raise StageContractError(
                    "LOCK_CONFLICT", pbo_id=pbo_id, locked_bpe_id=locked_bpe_id,
                    proposed_bpe_id=parent_by_pbo.get(pbo_id), objective=objective.value,
                )
        loads = [int(item.attributes["aggregate_demand"]) for item in objects]
        findings: list[StageFinding] = []
        carrier_length = None
        if objective is AggregationObjective.CARRIER_AWARE and carrier_order is None:
            findings.append(
                StageFinding(
                    code="CARRIER_EVIDENCE_UNAVAILABLE",
                    severity=StageFindingSeverity.UNVERIFIABLE,
                    rule_ref="MRC-EJA02-RELATIVE-COST-TEST-001@1.0.0",
                    message="Carrier-aware length/cost cannot be evaluated without public carrier evidence.",
                    suggested_action="Provide a reviewed carrier subset or keep this plan logical-only.",
                    blocking=False,
                    field_ref="PUBLIC.CARRIER_GRAPH",
                )
            )
        report = build_stage_review_report(
            stage=AssistedDesignStage.BPE_AGGREGATION,
            findings=tuple(findings),
            metrics={
                "objective": objective.value,
                "bpe_count": len(objects),
                "pbo_count": len(ordered_pbos),
                "aggregate_demand": sum(loads),
                "max_branch": max(int(item.attributes["pbo_count"]) for item in objects),
                "branch_reserve": len(objects) * max_branch - len(ordered_pbos),
                "load_variance": statistics.pvariance(loads) if len(loads) > 1 else 0.0,
                "carrier_length": carrier_length,
                "carrier_access_gap_m": carrier_access_gap_m,
                "grouping_strategy": grouping_strategy,
                "relative_cost_weights": dict(relative_cost),
                "test_assumption_rule_refs": list(config["test_assumption_rule_refs"]),
            },
            generated_at=generated_at,
        )
        candidate_ids = tuple(
            sorted([item.candidate_id for item in objects] + [item.candidate_id for item in relations])
        )
        run = StageRun.create(
            scenario_id=planner_input.scenario_id,
            stage=AssistedDesignStage.BPE_AGGREGATION,
            input_digest=planner_input.public_digest,
            rule_digest=registry.digest,
            execution_context=planner_input.execution_mode,
            upstream_decision_digest=pbo_result.stage_run.business_digest,
            candidate_ids=candidate_ids,
            review_report_digest=report.report_digest,
            blocked_reason_codes=report.hard_failure_codes,
            generated_at=generated_at,
        )
        results.append(
            AggregationPlanResult(
                objective, run, report, tuple(findings), tuple(objects), tuple(relations)
            )
        )
    return tuple(results)


__all__ = ["AggregationObjective", "AggregationPlanResult", "generate_eja02_aggregation_plans"]
