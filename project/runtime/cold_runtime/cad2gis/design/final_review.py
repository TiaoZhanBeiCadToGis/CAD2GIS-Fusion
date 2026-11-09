"""Comprehensive research-boundary review for a completed EJA02 option."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .access_planning import CarrierRoutingResult
from .cable_planning import CableCapacityResult
from .eja02_planner import Eja02PlannerInput
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import AssistedDesignStage, StageContractError, StageReviewReport, StageRun


@dataclass(frozen=True)
class FinalReviewResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]


def finalize_eja02_option(
    planner_input: Eja02PlannerInput,
    routing: CarrierRoutingResult,
    capacity: CableCapacityResult,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> FinalReviewResult:
    if capacity.stage_run.stage is not AssistedDesignStage.CABLE_CAPACITY:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if capacity.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if capacity.stage_run.blocked_reason_codes:
        raise StageContractError("UPSTREAM_BLOCKED")
    finding = StageFinding(
        code="FIBRE_DETAIL_NOT_READY",
        severity=StageFindingSeverity.UNVERIFIABLE,
        rule_ref="FIBRE-PREREQUISITES-001@1.0.0",
        message=(
            "The spatial/logical option is reviewable, but product sizes, splitters, reserve, "
            "fibre assignments, rack ports, ownership, and approvals are not fully confirmed."
        ),
        suggested_action="Confirm project rules and construction evidence before formal design or fibre detail.",
        blocking=False,
        field_ref="DESIGN.FIBRE_DETAIL",
    )
    findings = (finding,)
    report = build_stage_review_report(
        stage=AssistedDesignStage.FINAL_REVIEW,
        findings=findings,
        metrics={
            "logical_capacity_requirement_count": len(capacity.requirements),
            "routed_branch_count": routing.report.metrics["routed_branch_count"],
            "carrier_core_reachable_branch_count": routing.report.metrics[
                "carrier_core_reachable_branch_count"
            ],
            "end_to_end_complete_branch_count": routing.report.metrics[
                "end_to_end_complete_branch_count"
            ],
            "failed_branch_count": routing.report.metrics["failed_branch_count"],
            "construction_grade": False,
            "formal_engineering_ready": False,
            "fibre_detail_generated": False,
            "research_option_review_complete": True,
        },
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.FINAL_REVIEW,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=capacity.stage_run.business_digest,
        candidate_ids=(),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return FinalReviewResult(run, report, findings)


__all__ = ["FinalReviewResult", "finalize_eja02_option"]
