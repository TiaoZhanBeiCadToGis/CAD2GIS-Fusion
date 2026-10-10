"""Authority-gated HCA03 branch-capacity requirements."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from .hca03_planner import Hca03PlannerInput
from .hca03_scheme import Hca03SchemeResult
from .rule_authority import RuleAuthorityLevel, RuleExecutionContext, RuleExecutionMode
from .rule_registry import EngineeringRuleRegistry, RuleEvidenceClass, RuleScopeType
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)

_CAPACITY_RULE = "SHARED-HCA03-CAPACITY-GATE-001@1.0.0"
_CATALOGUE_RULE_ID = "MRC-HCA03-BPE-PBO16-TEST-001"
_FIBRE_UNIT_RULE_ID = "MRC-HCA03-FIBRE-UNIT-TEST-001"


class Hca03DesignMode(str, Enum):
    CONSERVATIVE = "CONSERVATIVE"
    SCENARIO_TEST = "SCENARIO_TEST"


@dataclass(frozen=True)
class Hca03CableRequirement:
    requirement_id: str
    scheme_assignment_id: str
    premise_id: str
    bpe_code: str
    pbo_candidate_id: str
    required_service_units: int
    required_fibres: int | None
    selected_capacity: int | None
    module_size: int | None
    authority: str
    assumption_refs: tuple[str, ...]


@dataclass(frozen=True)
class Hca03BpeLoad:
    bpe_code: str
    premise_count: int
    pbo_count: int
    required_service_units: int
    candidate_branch_capacity: int | None


@dataclass(frozen=True)
class Hca03CapacityResult:
    mode: Hca03DesignMode
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    requirements: tuple[Hca03CableRequirement, ...]
    bpe_loads: tuple[Hca03BpeLoad, ...]
    assumption_manifest: tuple[str, ...]


def _finding(
    code: str,
    message: str,
    action: str,
    *,
    blocking: bool = False,
    severity: StageFindingSeverity = StageFindingSeverity.UNVERIFIABLE,
) -> StageFinding:
    return StageFinding(
        code=code,
        severity=severity,
        rule_ref=_CAPACITY_RULE,
        message=message,
        suggested_action=action,
        blocking=blocking,
        object_ref="HCA03:CAPACITY",
    )


def _scenario_parameters(
    registry: EngineeringRuleRegistry,
    context: RuleExecutionContext,
) -> tuple[int, int, int, tuple[str, ...]] | None:
    if context.mode is not RuleExecutionMode.SCENARIO or context.scenario_id != "hca03_mvp_v1":
        return None
    active = {
        rule.rule_id: rule
        for rule in registry.active_rules(execution_context=context)
        if rule.rule_id in {_CATALOGUE_RULE_ID, _FIBRE_UNIT_RULE_ID}
    }
    if set(active) != {_CATALOGUE_RULE_ID, _FIBRE_UNIT_RULE_ID}:
        return None
    for rule in active.values():
        if (
            rule.evidence_class is not RuleEvidenceClass.TEST_ASSUMPTION
            or rule.authority_level is not RuleAuthorityLevel.TEST_ONLY
            or rule.scope_type is not RuleScopeType.SCENARIO
            or rule.scope_ref != "hca03_mvp_v1"
            or rule.parameters.get("formal_product_confirmed") is not False
        ):
            return None
    try:
        capacity = int(active[_CATALOGUE_RULE_ID].parameters["standard_capacity"])
        module_size = int(active[_CATALOGUE_RULE_ID].parameters["module_size"])
        fibre_ratio = int(active[_FIBRE_UNIT_RULE_ID].parameters["fibres_per_service_unit"])
    except (KeyError, TypeError, ValueError):
        return None
    if capacity != 16 or module_size != 4 or fibre_ratio != 1:
        return None
    refs = tuple(f"{rule_id}@{active[rule_id].rule_version}" for rule_id in sorted(active))
    return capacity, module_size, fibre_ratio, refs


def _empty_result(
    planner_input: Hca03PlannerInput,
    scheme: Hca03SchemeResult,
    mode: Hca03DesignMode,
    registry: EngineeringRuleRegistry,
    generated_at: datetime,
    finding: StageFinding,
) -> Hca03CapacityResult:
    report = build_stage_review_report(
        stage=AssistedDesignStage.CABLE_CAPACITY,
        findings=(finding,),
        metrics={"requirement_count": 0, "bpe_count": 0, "upstream_fibre_resolved": False},
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.CABLE_CAPACITY,
        input_digest=planner_input.public_digest,
        rule_digest=registry.digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=scheme.stage_run.business_digest,
        candidate_ids=(),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca03CapacityResult(mode, run, report, (finding,), (), (), ())


def plan_hca03_capacity(
    planner_input: Hca03PlannerInput,
    scheme: Hca03SchemeResult,
    *,
    mode: Hca03DesignMode,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
    generated_at: datetime,
) -> Hca03CapacityResult:
    try:
        normalized_mode = Hca03DesignMode(mode)
    except (TypeError, ValueError) as exc:
        raise StageContractError("HCA03_DESIGN_MODE_INVALID") from exc
    if scheme.stage_run.stage is not AssistedDesignStage.SCHEME_SELECTION:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if scheme.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if scheme.report.hard_failure_codes:
        raise StageContractError("UPSTREAM_BLOCKED")

    scenario = None
    if normalized_mode is Hca03DesignMode.SCENARIO_TEST:
        scenario = _scenario_parameters(registry, execution_context)
        if scenario is None:
            return _empty_result(
                planner_input,
                scheme,
                normalized_mode,
                registry,
                generated_at,
                _finding(
                    "TEST_ASSUMPTION_REQUIRED",
                    "Scenario capacity selection requires the exact HCA03 test-only rule pair.",
                    "Run in hca03_mvp_v1 scenario mode or remain conservative.",
                    blocking=True,
                    severity=StageFindingSeverity.ERROR,
                ),
            )

    capacity, module_size, fibre_ratio, assumption_refs = scenario or (None, None, None, ())
    requirements: list[Hca03CableRequirement] = []
    for ordinal, assignment in enumerate(sorted(scheme.assignments, key=lambda item: item.pbo_candidate_id), 1):
        required_fibres = (
            assignment.allocated_demand * fibre_ratio if fibre_ratio is not None else None
        )
        selected_capacity = (
            capacity if required_fibres is not None and required_fibres <= capacity else None
        )
        requirement_id = stable_candidate_id(
            planner_input.scenario_id,
            AssistedDesignStage.CABLE_CAPACITY,
            f"{_CAPACITY_RULE}:{normalized_mode.value}",
            (f"BOITE:{assignment.bpe_code}", assignment.pbo_candidate_id),
            ordinal,
        )
        requirements.append(
            Hca03CableRequirement(
                requirement_id=requirement_id,
                scheme_assignment_id=assignment.assignment_id,
                premise_id=assignment.premise_id,
                bpe_code=assignment.bpe_code,
                pbo_candidate_id=assignment.pbo_candidate_id,
                required_service_units=assignment.allocated_demand,
                required_fibres=required_fibres,
                selected_capacity=selected_capacity,
                module_size=module_size,
                authority=(
                    "TEST_ASSUMPTION"
                    if normalized_mode is Hca03DesignMode.SCENARIO_TEST
                    else "PENDING_CONFIRMATION"
                ),
                assumption_refs=assumption_refs,
            )
        )

    load_parts: dict[str, dict[str, object]] = defaultdict(
        lambda: {"premises": set(), "pbo_count": 0, "demand": 0}
    )
    for assignment in scheme.assignments:
        values = load_parts[assignment.bpe_code]
        values["premises"].add(assignment.premise_id)
        values["pbo_count"] += 1
        values["demand"] += assignment.allocated_demand
    bpe_loads = tuple(
        Hca03BpeLoad(
            bpe_code=code,
            premise_count=len(values["premises"]),
            pbo_count=int(values["pbo_count"]),
            required_service_units=int(values["demand"]),
            candidate_branch_capacity=capacity,
        )
        for code, values in sorted(load_parts.items())
    )

    findings: list[StageFinding] = []
    if normalized_mode is Hca03DesignMode.CONSERVATIVE:
        findings.extend(
            [
                _finding(
                    "SPLITTER_RULE_MISSING",
                    "No confirmed HCA03 splitter ratio or cascade rule is available.",
                    "Confirm the project splitter architecture.",
                ),
                _finding(
                    "PORT_RULE_MISSING",
                    "No confirmed BPE/PBO port structure is available.",
                    "Confirm equipment products and port allocation rules.",
                ),
                _finding(
                    "CABLE_CATALOGUE_MISSING",
                    "No formal HCA03 branch-cable catalogue is available.",
                    "Confirm standard cable capacities before product selection.",
                ),
            ]
        )
    if any(
        item.required_fibres is not None and item.selected_capacity is None
        for item in requirements
    ):
        findings.append(
            _finding(
                "BRANCH_CAPACITY_EXCEEDED",
                "A BPE-to-PBO requirement exceeds the scenario-only 16-core catalogue.",
                "Do not invent a larger product; revise the split or confirm a product catalogue.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
            )
        )
    findings.append(
        _finding(
            "UPSTREAM_FIBRE_UNRESOLVED",
            "PM-to-BPE fibre, splitter, port and rack allocation remains unresolved.",
            "Provide confirmed upstream optical architecture inputs.",
        )
    )
    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.CABLE_CAPACITY,
        findings=findings_tuple,
        metrics={
            "mode": normalized_mode.value,
            "requirement_count": len(requirements),
            "bpe_count": len(bpe_loads),
            "total_service_units": sum(item.required_service_units for item in requirements),
            "selected_capacity_count": sum(item.selected_capacity is not None for item in requirements),
            "upstream_fibre_resolved": False,
            "formal_product_confirmed": False,
        },
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.CABLE_CAPACITY,
        input_digest=planner_input.public_digest,
        rule_digest=registry.digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=scheme.stage_run.business_digest,
        candidate_ids=tuple(item.requirement_id for item in requirements),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca03CapacityResult(
        normalized_mode,
        run,
        report,
        findings_tuple,
        tuple(requirements),
        bpe_loads,
        assumption_refs,
    )


__all__ = [
    "Hca03BpeLoad",
    "Hca03CableRequirement",
    "Hca03CapacityResult",
    "Hca03DesignMode",
    "plan_hca03_capacity",
]
