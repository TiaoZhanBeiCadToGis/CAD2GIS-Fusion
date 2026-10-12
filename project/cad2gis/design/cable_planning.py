"""Logical cable-capacity requirements for the EJA02 staged MVP."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from .access_planning import AccessPlanningResult, CarrierRoutingResult
from .aggregation import AggregationPlanResult
from .eja02_planner import Eja02PlannerInput
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)

_CAPACITY_RULE_REF = "SHARED-CAPACITY-CONSERVATION-001@1.0.0"


@dataclass(frozen=True)
class CableRequirement:
    requirement_id: str
    requirement_type: str
    source_object_id: str
    target_object_id: str
    required_capacity: int
    selected_capacity: int | None
    standard_capacity_rule_ref: str | None


@dataclass(frozen=True)
class CableCapacityResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    requirements: tuple[CableRequirement, ...]


def _blocked(planner_input, routing, *, rule_digest, generated_at):
    finding = StageFinding(
        code="UPSTREAM_BLOCKED", severity=StageFindingSeverity.ERROR,
        rule_ref="STAGE-UPSTREAM-GATE",
        message="Cable-capacity planning was not run because carrier routing is blocking.",
        suggested_action="Resolve affected routing branches and rerun the stage chain.", blocking=True,
    )
    report = build_stage_review_report(
        stage=AssistedDesignStage.CABLE_CAPACITY, findings=(finding,),
        metrics={"requirement_count": 0, "root_required_capacity": 0,
                 "demand_conservation_error": 0, "fibre_detail_generated": False},
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id, stage=AssistedDesignStage.CABLE_CAPACITY,
        input_digest=planner_input.public_digest, rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=routing.stage_run.business_digest, candidate_ids=(),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes, generated_at=generated_at,
    )
    return CableCapacityResult(run, report, (finding,), ())


def _select_capacity(required: int, standards: tuple[int, ...]) -> int | None:
    return next((value for value in standards if value >= required), None)


def plan_eja02_cable_capacity(
    planner_input: Eja02PlannerInput,
    aggregation: AggregationPlanResult,
    access_result: AccessPlanningResult,
    routing: CarrierRoutingResult,
    *, rule_digest: str, generated_at: datetime,
    standard_capacities: Sequence[int] | None = None,
    standard_capacity_rule_ref: str | None = None,
) -> CableCapacityResult:
    if routing.stage_run.stage is not AssistedDesignStage.CARRIER_ROUTING:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if any(run.input_digest != planner_input.public_digest for run in (
        aggregation.stage_run, access_result.stage_run, routing.stage_run
    )):
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if routing.stage_run.blocked_reason_codes:
        return _blocked(planner_input, routing, rule_digest=rule_digest, generated_at=generated_at)

    standards = () if standard_capacities is None else tuple(sorted(set(standard_capacities)))
    if standards and (any(not isinstance(v, int) or isinstance(v, bool) or v <= 0 for v in standards)
                      or not standard_capacity_rule_ref):
        raise StageContractError("CABLE_CAPACITY_RULE_INVALID")
    allocation_by_pbo = {
        str(item.attributes["pbo_candidate_id"]): int(item.attributes["allocated_demand"])
        for item in access_result.candidate_objects
    }
    access_by_pbo = {
        str(item.attributes["pbo_candidate_id"]): item for item in access_result.candidate_objects
    }
    requirements: list[CableRequirement] = []
    ordinal = 0

    def add(kind: str, source: str, target: str, required: int) -> None:
        nonlocal ordinal
        ordinal += 1
        requirement_id = stable_candidate_id(
            planner_input.scenario_id, AssistedDesignStage.CABLE_CAPACITY,
            f"{_CAPACITY_RULE_REF}:{kind}", (source, target), ordinal,
        )
        requirements.append(CableRequirement(
            requirement_id, kind, source, target, required,
            _select_capacity(required, standards) if standards else None,
            standard_capacity_rule_ref if standards else None,
        ))

    root = f"SITE:{planner_input.public_layers['SITE'].iloc[0]['CODE']}"
    conservation_error = 0
    for bpe in sorted(aggregation.candidate_objects, key=lambda item: item.candidate_id):
        bpe_required = int(bpe.attributes["aggregate_demand"])
        add("PM_TO_BPE", root, bpe.candidate_id, bpe_required)
        member_total = 0
        for pbo_id in sorted(bpe.source_objects):
            required = allocation_by_pbo[pbo_id]
            member_total += required
            add("BPE_TO_PBO", bpe.candidate_id, pbo_id, required)
            premise_id = str(access_by_pbo[pbo_id].attributes["premise_id"])
            add("RACCORDEMENT", pbo_id, f"IMB:{premise_id}", required)
        conservation_error += abs(bpe_required - member_total)

    findings: list[StageFinding] = []
    if conservation_error:
        findings.append(StageFinding(
            code="CAPACITY_NOT_CONSERVED", severity=StageFindingSeverity.ERROR,
            rule_ref=_CAPACITY_RULE_REF,
            message="Upstream branch demand differs from the sum of downstream demand.",
            suggested_action="Reconcile BPE aggregation and PBO allocations.", blocking=True,
        ))
    if not standards:
        findings.append(StageFinding(
            code="CAPACITY_RULE_MISSING", severity=StageFindingSeverity.UNVERIFIABLE,
            rule_ref="SAFETY-UNKNOWN-CAPACITY-001@1.0.0",
            message="Required capacities are known, but no active standard cable-size rule is available.",
            suggested_action="Confirm a project product catalogue before selecting fibre counts.",
            blocking=False, field_ref="CABLE.CAPACITE",
        ))
    elif any(item.selected_capacity is None for item in requirements):
        findings.append(StageFinding(
            code="STANDARD_CAPACITY_INSUFFICIENT", severity=StageFindingSeverity.ERROR,
            rule_ref=standard_capacity_rule_ref or "CABLE-CAPACITY-RULE",
            message="At least one requirement exceeds every active standard cable size.",
            suggested_action="Confirm a larger product or revise the network split.", blocking=True,
        ))
    findings_tuple = tuple(findings)
    root_capacity = sum(item.required_capacity for item in requirements
                        if item.requirement_type == "PM_TO_BPE")
    report = build_stage_review_report(
        stage=AssistedDesignStage.CABLE_CAPACITY, findings=findings_tuple,
        metrics={"requirement_count": len(requirements), "root_required_capacity": root_capacity,
                 "demand_conservation_error": conservation_error,
                 "selected_capacity_count": sum(item.selected_capacity is not None for item in requirements),
                 "standard_capacity_rule_ref": standard_capacity_rule_ref if standards else None,
                 "fibre_detail_generated": False}, generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id, stage=AssistedDesignStage.CABLE_CAPACITY,
        input_digest=planner_input.public_digest, rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=routing.stage_run.business_digest,
        candidate_ids=tuple(item.requirement_id for item in requirements),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes, generated_at=generated_at,
    )
    return CableCapacityResult(run, report, findings_tuple, tuple(requirements))


__all__ = ["CableCapacityResult", "CableRequirement", "plan_eja02_cable_capacity"]
