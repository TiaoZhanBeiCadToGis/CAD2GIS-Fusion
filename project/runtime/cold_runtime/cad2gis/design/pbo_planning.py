"""Rule-backed EJA02 service-domain and PBO candidate planning."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from numbers import Integral

from shapely.geometry import MultiPoint

from .eja02_planner import DemandNormalizationResult, Eja02PlannerInput
from .models import (
    CandidateKind,
    CandidateObject,
    CandidateRelation,
    ConstraintResult,
    ConstraintStatus,
)
from .rule_authority import RuleExecutionContext
from .rule_registry import EngineeringRuleRegistry
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)

_TREE_RULE_REF = "MRC-EJA02-TREE-001@1.0.0"
_PBO_COUNT_RULE_ID = "MRC-EJA02-PBO-PER-BUILDING-001"
_PBO_CAPACITY_RULE_ID = "MRC-EJA02-PBO12-001"


@dataclass(frozen=True)
class ServiceDomainResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    candidate: CandidateObject | None


@dataclass(frozen=True)
class PboPlanningResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    candidate_objects: tuple[CandidateObject, ...]
    candidate_relations: tuple[CandidateRelation, ...]
    capacity: int | None


def required_pbo_count(demand: int, capacity: int) -> int:
    if (
        not isinstance(demand, Integral)
        or isinstance(demand, bool)
        or demand < 0
        or not isinstance(capacity, Integral)
        or isinstance(capacity, bool)
        or capacity <= 0
    ):
        raise StageContractError("PBO_COUNT_INPUT_INVALID", demand=demand, capacity=capacity)
    return math.ceil(int(demand) / int(capacity))


def _upstream_finding(stage: AssistedDesignStage) -> StageFinding:
    return StageFinding(
        code="UPSTREAM_BLOCKED",
        severity=StageFindingSeverity.ERROR,
        rule_ref="STAGE-UPSTREAM-GATE",
        message=f"{stage.value} was not run because the upstream stage is blocking.",
        suggested_action="Resolve upstream review failures and rerun the dependency chain.",
        blocking=True,
    )


def plan_eja02_service_domain(
    planner_input: Eja02PlannerInput,
    demand_result: DemandNormalizationResult,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> ServiceDomainResult:
    if demand_result.stage_run.stage is not AssistedDesignStage.DEMAND_NORMALIZATION:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if demand_result.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if demand_result.stage_run.blocked_reason_codes:
        finding = _upstream_finding(AssistedDesignStage.SERVICE_DOMAIN)
        report = build_stage_review_report(
            stage=AssistedDesignStage.SERVICE_DOMAIN,
            findings=(finding,),
            metrics={"root_count": 0, "premise_count": 0},
            generated_at=generated_at,
        )
        run = StageRun.create(
            scenario_id=planner_input.scenario_id,
            stage=AssistedDesignStage.SERVICE_DOMAIN,
            input_digest=planner_input.public_digest,
            rule_digest=rule_digest,
            execution_context=planner_input.execution_mode,
            upstream_decision_digest=demand_result.stage_run.business_digest,
            candidate_ids=(),
            review_report_digest=report.report_digest,
            blocked_reason_codes=report.hard_failure_codes,
            generated_at=generated_at,
        )
        return ServiceDomainResult(run, report, (finding,), None)

    site = planner_input.public_layers["SITE"].iloc[0]
    root_site_id = str(site["CODE"])
    premise_ids = tuple(item.premise_id for item in demand_result.demands)
    source_objects = (f"SITE:{root_site_id}", *(f"IMB:{value}" for value in premise_ids))
    geometry = MultiPoint(planner_input.public_layers["IMB"].geometry.tolist()).convex_hull
    candidate_id = stable_candidate_id(
        planner_input.scenario_id,
        AssistedDesignStage.SERVICE_DOMAIN,
        _TREE_RULE_REF,
        source_objects,
        1,
    )
    candidate = CandidateObject(
        scenario_id=planner_input.scenario_id,
        candidate_id=candidate_id,
        candidate_kind=CandidateKind.DESIGN_CANDIDATE,
        feature_type="ZPM",
        source_objects=list(source_objects),
        generation_rule="MRC-EJA02-TREE-001",
        design_reason="Single public PM and all audited EJA02 buildings form one research service domain.",
        input_version=planner_input.public_digest,
        rule_version="1.0.0",
        confidence=0.85,
        constraint_results=[
            ConstraintResult(
                rule_id="SINGLE_PM_SERVICE_DOMAIN",
                status=ConstraintStatus.PASS,
                hard_constraint=True,
                message="Exactly one PM root serves all normalized EJA02 demand.",
                candidate_ids=[candidate_id],
                details={"root_site_id": root_site_id, "premise_count": len(premise_ids)},
            )
        ],
        proposed_geometry=geometry,
        attributes={
            "root_site_id": root_site_id,
            "premise_count": len(premise_ids),
            "boundary_role": "RESEARCH_ENVELOPE",
            "hidden_zpm_used": False,
            "construction_boundary": False,
        },
        extensions={"depends_on_candidate_ids": [item.demand_id for item in demand_result.demands]},
    )
    report = build_stage_review_report(
        stage=AssistedDesignStage.SERVICE_DOMAIN,
        findings=(),
        metrics={"root_count": 1, "premise_count": len(premise_ids), "boundary_role": "RESEARCH_ENVELOPE"},
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.SERVICE_DOMAIN,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=demand_result.stage_run.business_digest,
        candidate_ids=(candidate_id,),
        review_report_digest=report.report_digest,
        blocked_reason_codes=(),
        generated_at=generated_at,
    )
    return ServiceDomainResult(run, report, (), candidate)


def _active_rule(
    registry: EngineeringRuleRegistry,
    context: RuleExecutionContext,
    rule_id: str,
):
    matches = [
        rule
        for rule in registry.active_rules(execution_context=context)
        if rule.rule_id == rule_id
    ]
    if len(matches) != 1:
        raise StageContractError("PBO_RULE_MISSING", rule_id=rule_id)
    return matches[0]


def _capacity_and_rule(
    registry: EngineeringRuleRegistry, context: RuleExecutionContext
):
    capacity_rule = _active_rule(registry, context, _PBO_CAPACITY_RULE_ID)
    count_rule = _active_rule(registry, context, _PBO_COUNT_RULE_ID)
    if count_rule.dependencies != (_PBO_CAPACITY_RULE_ID,):
        raise StageContractError("PBO_RULE_INVALID", rule_id=count_rule.rule_id)
    if count_rule.parameters.get("formula") != "CEIL(DEMAND/CAPACITY)":
        raise StageContractError("PBO_RULE_INVALID", rule_id=count_rule.rule_id)
    capacity = capacity_rule.parameters.get("observed_capacity")
    if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity <= 0:
        raise StageContractError("PBO_RULE_INVALID", rule_id=capacity_rule.rule_id)
    return capacity, count_rule


def _representative_geometry(planner_input: Eja02PlannerInput, premise_id: str):
    frame = planner_input.public_layers["IMB"]
    matches = frame.loc[frame["CODE"].astype(str) == premise_id]
    if len(matches) != 1:
        raise StageContractError("PBO_PREMISE_GEOMETRY_MISSING", premise_id=premise_id)
    geometry = matches.iloc[0].geometry
    if geometry is None or geometry.is_empty:
        raise StageContractError("PBO_PREMISE_GEOMETRY_MISSING", premise_id=premise_id)
    return geometry if geometry.geom_type == "Point" else geometry.representative_point()


def plan_eja02_pbos(
    planner_input: Eja02PlannerInput,
    demand_result: DemandNormalizationResult,
    service_result: ServiceDomainResult,
    *,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
    generated_at: datetime,
) -> PboPlanningResult:
    if not isinstance(registry, EngineeringRuleRegistry):
        raise StageContractError("PBO_RULE_REGISTRY_INVALID")
    if not isinstance(execution_context, RuleExecutionContext):
        raise StageContractError("PBO_EXECUTION_CONTEXT_INVALID")
    if (
        execution_context.mode is not planner_input.execution_mode
        or execution_context.project_id != planner_input.project_id
    ):
        raise StageContractError("PBO_EXECUTION_CONTEXT_INVALID")
    if service_result.stage_run.stage is not AssistedDesignStage.SERVICE_DOMAIN:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if service_result.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if service_result.stage_run.blocked_reason_codes or service_result.candidate is None:
        finding = _upstream_finding(AssistedDesignStage.PBO_PLANNING)
        report = build_stage_review_report(
            stage=AssistedDesignStage.PBO_PLANNING,
            findings=(finding,),
            metrics={"pbo_count": 0, "allocated_demand": 0, "candidate_capacity": 0, "logical_reserve": 0},
            generated_at=generated_at,
        )
        run = StageRun.create(
            scenario_id=planner_input.scenario_id,
            stage=AssistedDesignStage.PBO_PLANNING,
            input_digest=planner_input.public_digest,
            rule_digest=registry.digest,
            execution_context=planner_input.execution_mode,
            upstream_decision_digest=service_result.stage_run.business_digest,
            candidate_ids=(),
            review_report_digest=report.report_digest,
            blocked_reason_codes=report.hard_failure_codes,
            generated_at=generated_at,
        )
        return PboPlanningResult(run, report, (finding,), (), (), None)

    capacity, count_rule = _capacity_and_rule(registry, execution_context)
    root_site_id = str(planner_input.public_layers["SITE"].iloc[0]["CODE"])
    objects: list[CandidateObject] = []
    relations: list[CandidateRelation] = []
    findings: list[StageFinding] = []
    expected_by_premise: dict[str, int] = {}
    for demand in demand_result.demands:
        if demand.total_demand is None or demand.total_demand <= 0:
            findings.append(
                StageFinding(
                    code="PBO_DEMAND_UNAVAILABLE",
                    severity=StageFindingSeverity.ERROR,
                    rule_ref=f"{count_rule.rule_id}@{count_rule.rule_version}",
                    message="PBO planning requires positive confirmed building demand.",
                    suggested_action="Resolve the building demand before PBO planning.",
                    blocking=True,
                    object_ref=f"IMB:{demand.premise_id}",
                    field_ref="IMB.NB_LOC_TOT",
                )
            )
            continue
        expected_by_premise[demand.premise_id] = demand.total_demand
        count = required_pbo_count(demand.total_demand, capacity)
        remaining = demand.total_demand
        geometry = _representative_geometry(planner_input, demand.premise_id)
        for sequence in range(1, count + 1):
            allocation = min(capacity, remaining)
            remaining -= allocation
            source_objects = (f"IMB:{demand.premise_id}", f"SITE:{root_site_id}")
            candidate_id = stable_candidate_id(
                planner_input.scenario_id,
                AssistedDesignStage.PBO_PLANNING,
                f"{count_rule.rule_id}@{count_rule.rule_version}",
                source_objects,
                sequence,
            )
            capacity_check = ConstraintResult(
                rule_id="PBO_CAPACITY_COMPLIANCE",
                status=ConstraintStatus.PASS,
                hard_constraint=True,
                message="Allocated demand is positive and does not exceed research capacity.",
                candidate_ids=[candidate_id],
                details={"allocated_demand": allocation, "capacity": capacity},
            )
            candidate = CandidateObject(
                scenario_id=planner_input.scenario_id,
                candidate_id=candidate_id,
                candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                feature_type="BOITE",
                source_objects=list(source_objects),
                generation_rule=count_rule.rule_id,
                design_reason="Minimum whole PBO count from public building demand and active research capacity.",
                input_version=planner_input.public_digest,
                rule_version=count_rule.rule_version,
                confidence=0.8,
                constraint_results=[capacity_check],
                proposed_geometry=geometry,
                code=None,
                attributes={
                    "TYPE": "PBO",
                    "capacity": capacity,
                    "capacity_unit": count_rule.parameters["output_unit"],
                    "allocated_demand": allocation,
                    "premise_id": demand.premise_id,
                    "logical_sequence": sequence,
                    "logical_location_only": True,
                    "construction_length_m": None,
                    "MODE_POSE": "IMMEUBLE",
                },
                extensions={
                    "depends_on_candidate_ids": [demand.demand_id, service_result.candidate.candidate_id],
                    "field_evidence_refs": list(demand.field_evidence_refs),
                },
            )
            relation_id = stable_candidate_id(
                planner_input.scenario_id,
                AssistedDesignStage.PBO_PLANNING,
                f"{count_rule.rule_id}@{count_rule.rule_version}:SERVES_PREMISE",
                (*source_objects, candidate_id),
                sequence,
            )
            relation = CandidateRelation(
                scenario_id=planner_input.scenario_id,
                candidate_id=relation_id,
                candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                relation_type="SERVES_PREMISE",
                source_object_id=candidate_id,
                target_object_id=f"IMB:{demand.premise_id}",
                source_objects=list(source_objects),
                generation_rule=count_rule.rule_id,
                design_reason="Candidate PBO serves only its public source building demand.",
                input_version=planner_input.public_digest,
                rule_version=count_rule.rule_version,
                confidence=0.9,
                constraint_results=[
                    ConstraintResult(
                        rule_id="PBO_SINGLE_PREMISE_SERVICE",
                        status=ConstraintStatus.PASS,
                        hard_constraint=True,
                        message="Candidate relation points to the source building.",
                        candidate_ids=[relation_id, candidate_id],
                        details={"allocated_demand": allocation},
                    )
                ],
                attributes={"allocated_demand": allocation},
                extensions={"depends_on_candidate_ids": [candidate_id, demand.demand_id]},
            )
            objects.append(candidate)
            relations.append(relation)

    object_ids = [item.candidate_id for item in objects]
    relation_ids = [item.candidate_id for item in relations]
    if len(object_ids + relation_ids) != len(set(object_ids + relation_ids)):
        findings.append(
            StageFinding(
                code="PBO_CANDIDATE_DUPLICATE",
                severity=StageFindingSeverity.ERROR,
                rule_ref=f"{count_rule.rule_id}@{count_rule.rule_version}",
                message="PBO object or service relation IDs are duplicated.",
                suggested_action="Review stable candidate identity inputs.",
                blocking=True,
            )
        )
    assigned: dict[str, int] = {}
    for item in objects:
        premise_id = str(item.attributes["premise_id"])
        allocation = int(item.attributes["allocated_demand"])
        assigned[premise_id] = assigned.get(premise_id, 0) + allocation
        if not 0 < allocation <= capacity:
            findings.append(
                StageFinding(
                    code="PBO_CAPACITY_EXCEEDED",
                    severity=StageFindingSeverity.ERROR,
                    rule_ref=f"{count_rule.rule_id}@{count_rule.rule_version}",
                    message="PBO allocation is outside the active research capacity.",
                    suggested_action="Recompute the building split.",
                    blocking=True,
                    object_ref=item.candidate_id,
                    field_ref="allocated_demand",
                )
            )
    if assigned != expected_by_premise:
        findings.append(
            StageFinding(
                code="PBO_DEMAND_NOT_CONSERVED",
                severity=StageFindingSeverity.ERROR,
                rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                message="PBO allocations do not exactly conserve normalized building demand.",
                suggested_action="Review missing, duplicate, or over-allocated building service.",
                blocking=True,
            )
        )
    if len(relations) != len(objects):
        findings.append(
            StageFinding(
                code="PBO_SERVICE_RELATION_MISSING",
                severity=StageFindingSeverity.ERROR,
                rule_ref="PBO-SERVICE-COMPLETENESS",
                message="Each PBO must have one building service relation.",
                suggested_action="Regenerate service relations.",
                blocking=True,
            )
        )
    allocated_total = sum(int(item.attributes["allocated_demand"]) for item in objects)
    candidate_capacity = len(objects) * capacity
    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.PBO_PLANNING,
        findings=findings_tuple,
        metrics={
            "pbo_count": len(objects),
            "service_relation_count": len(relations),
            "allocated_demand": allocated_total,
            "candidate_capacity": candidate_capacity,
            "logical_reserve": candidate_capacity - allocated_total,
            "capacity": capacity,
        },
        generated_at=generated_at,
    )
    candidate_ids = tuple(sorted([*object_ids, *relation_ids]))
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.PBO_PLANNING,
        input_digest=planner_input.public_digest,
        rule_digest=registry.digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=service_result.stage_run.business_digest,
        candidate_ids=candidate_ids,
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return PboPlanningResult(
        run, report, findings_tuple, tuple(objects), tuple(relations), capacity
    )


__all__ = [
    "PboPlanningResult",
    "ServiceDomainResult",
    "plan_eja02_pbos",
    "plan_eja02_service_domain",
    "required_pbo_count",
]
