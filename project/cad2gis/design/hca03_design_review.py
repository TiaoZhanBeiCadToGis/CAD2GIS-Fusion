"""Cross-stage safety and conservation review for detailed HCA03 options."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

import pandas as pd

from cad2gis.fibre_topology import ConnectionState

from .hca03_capacity import Hca03CapacityResult, Hca03DesignMode
from .hca03_corridor import Hca03CorridorResult
from .hca03_fibre_draft import Hca03FibreDraftResult
from .hca03_incremental import Hca03IncrementalOption
from .hca03_planner import Hca03PlannerInput
from .hca03_scheme import Hca03SchemeResult
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import AssistedDesignStage, StageContractError, StageReviewReport, StageRun

_RULE_REF = "SHARED-HCA03-DETAILED-REVIEW-001@1.0.0"
_UNRESOLVED_CODES = {
    "SPLITTER_RULE_MISSING",
    "PORT_RULE_MISSING",
    "CABLE_CATALOGUE_MISSING",
    "UPSTREAM_FIBRE_UNRESOLVED",
    "FIBRE_MATRIX_WITHHELD",
    "SPLICE_AND_TERMINATION_UNRESOLVED",
}


@dataclass(frozen=True)
class Hca03DetailedReviewResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    metrics: Mapping[str, object]


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        if bool(pd.isna(value)):
            return False
    except (TypeError, ValueError):
        pass
    return bool(str(value).strip())


def _finding(code: str, message: str, action: str) -> StageFinding:
    return StageFinding(
        code=code,
        severity=StageFindingSeverity.ERROR,
        rule_ref=_RULE_REF,
        message=message,
        suggested_action=action,
        blocking=True,
        object_ref="HCA03:DETAILED_OPTION",
    )


def _add(findings: list[StageFinding], code: str, message: str, action: str) -> None:
    if not any(item.code == code for item in findings):
        findings.append(_finding(code, message, action))


def review_hca03_detailed_option(
    planner_input: Hca03PlannerInput,
    access_option: Hca03IncrementalOption,
    corridor: Hca03CorridorResult,
    scheme: Hca03SchemeResult,
    capacity: Hca03CapacityResult,
    fibre_draft: Hca03FibreDraftResult,
    *,
    generated_at: datetime,
) -> Hca03DetailedReviewResult:
    runs = (
        access_option.stage_run,
        corridor.stage_run,
        scheme.stage_run,
        capacity.stage_run,
        fibre_draft.stage_run,
    )
    if any(run.input_digest != planner_input.public_digest for run in runs):
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    findings: list[StageFinding] = []
    imb = planner_input.public_layers["IMB"]
    if "BPE_CODE" in imb.columns and any(_present(value) for value in imb["BPE_CODE"]):
        _add(
            findings,
            "HIDDEN_TRUTH_LEAK_DETECTED",
            "A public building carries a designed BPE assignment.",
            "Mask IMB.BPE_CODE and rebuild every downstream stage.",
        )
    site = planner_input.public_layers["SITE"]
    if (
        len(site) != 1
        or "TYPE" not in site.columns
        or str(site.iloc[0].get("TYPE") or "").strip().upper() != "PM"
    ):
        _add(
            findings,
            "ROOT_SITE_NOT_UNIQUE",
            "The detailed option does not have exactly one public PM root.",
            "Resolve the root before accepting the option.",
        )

    pbo_objects = [
        item
        for item in access_option.candidate_objects
        if item.feature_type == "BOITE" and str(item.attributes.get("TYPE", "")).upper() == "PBO"
    ]
    pbo_ids = [item.candidate_id for item in pbo_objects]
    target_demand = sum(int(item.attributes.get("allocated_demand", 0)) for item in pbo_objects)
    assigned_ids = [item.pbo_candidate_id for item in scheme.assignments]
    assigned_demand = sum(item.allocated_demand for item in scheme.assignments)
    if target_demand != 292 or assigned_demand != target_demand or set(assigned_ids) != set(pbo_ids):
        _add(
            findings,
            "DEMAND_CONSERVATION_FAILED",
            "The selected scheme does not conserve all 292 target service units.",
            "Reconcile PBO allocations and selected assignments.",
        )
    if len(assigned_ids) != len(set(assigned_ids)):
        _add(
            findings,
            "PBO_ASSIGNMENT_DUPLICATE",
            "At least one PBO is assigned more than once.",
            "Select exactly one BPE route for every PBO.",
        )

    if any(
        any(source_id.startswith("ACCESS_GAP:") for source_id in item.source_object_ids)
        for item in corridor.alternatives
    ):
        _add(
            findings,
            "ACCESS_GAP_PROMOTED_TO_ROUTE",
            "A building access gap was promoted to an evidence-backed carrier route.",
            "Keep access gaps separate until construction evidence is supplied.",
        )
    if int(corridor.metrics.get("source_mutation_count", 0)):
        _add(
            findings,
            "SOURCE_MUTATION_DETECTED",
            "A planning stage reports public-source mutation.",
            "Discard the option and rebuild from immutable inputs.",
        )
    stage_metrics = (
        access_option.metrics,
        corridor.metrics,
        scheme.metrics,
        fibre_draft.metrics,
    )
    if any(bool(metrics.get("construction_grade", False)) for metrics in stage_metrics):
        _add(
            findings,
            "CONSTRUCTION_GRADE_FORBIDDEN",
            "An incomplete HCA03 candidate was marked construction-grade.",
            "Reset the claim and obtain the missing field evidence and approvals.",
        )

    if any(
        item.required_fibres is not None and item.selected_capacity is None
        for item in capacity.requirements
    ):
        _add(
            findings,
            "CAPACITY_INSUFFICIENT",
            "At least one branch demand has no selected candidate capacity.",
            "Revise the split or confirm a suitable product.",
        )
    requirement_units = sum(item.required_service_units for item in capacity.requirements)
    if requirement_units != assigned_demand:
        _add(
            findings,
            "DEMAND_CONSERVATION_FAILED",
            "Capacity requirements do not conserve selected scheme demand.",
            "Regenerate the capacity ledger.",
        )

    slot_ids = [item.slot_id for item in fibre_draft.demand_slots]
    if len(slot_ids) != len(set(slot_ids)) or len(slot_ids) != requirement_units:
        _add(
            findings,
            "FIBRE_DEMAND_LEDGER_INVALID",
            "Logical service-demand slots are duplicated or incomplete.",
            "Regenerate the fibre-demand ledger.",
        )
    fibre_ids = [item.fibre_id for item in fibre_draft.fibres]
    allocated_slots = [
        item.service_slot_id for item in fibre_draft.fibres if item.service_slot_id is not None
    ]
    if len(allocated_slots) != len(set(allocated_slots)):
        _add(
            findings,
            "FIBRE_SERVICE_DUPLICATE",
            "A service-demand slot occupies more than one candidate fibre.",
            "Restore one-to-one service-slot allocation.",
        )
    if len(fibre_ids) != len(set(fibre_ids)):
        _add(
            findings,
            "FIBRE_ID_DUPLICATE",
            "Candidate fibre identities are duplicated.",
            "Regenerate stable cable and fibre identities.",
        )
    if capacity.mode is Hca03DesignMode.SCENARIO_TEST:
        tubes_by_cable = Counter(item.cable_candidate_id for item in fibre_draft.tubes)
        fibres_by_cable = Counter(item.cable_candidate_id for item in fibre_draft.fibres)
        endpoint_by_fibre = Counter(item.fibre_id for item in fibre_draft.endpoints)
        if (
            len(fibre_draft.tubes) != len(capacity.requirements) * 4
            or len(fibre_draft.fibres) != len(capacity.requirements) * 16
            or any(value != 4 for value in tubes_by_cable.values())
            or any(value != 16 for value in fibres_by_cable.values())
            or any(value != 2 for value in endpoint_by_fibre.values())
        ):
            _add(
                findings,
                "FIBRE_MATRIX_INVALID",
                "The candidate tube/fibre/endpoint matrix violates the scenario contract.",
                "Discard and regenerate the candidate matrix.",
            )
    elif fibre_draft.tubes or fibre_draft.fibres or fibre_draft.endpoints:
        _add(
            findings,
            "CONSERVATIVE_MATRIX_FORBIDDEN",
            "Conservative mode contains physical candidate fibre records.",
            "Retain demand slots only until product rules are confirmed.",
        )
    if (
        fibre_draft.splices
        or fibre_draft.terminations
        or any(item.connection_state is not ConnectionState.UNKNOWN for item in fibre_draft.fibres)
    ):
        _add(
            findings,
            "UPSTREAM_OCCUPANCY_FORBIDDEN",
            "The draft attempts splice, termination or occupancy decisions without upstream evidence.",
            "Remove these decisions until splitter, rack and port rules are confirmed.",
        )

    existing_codes = {item.code for item in findings}
    for item in (*capacity.findings, *fibre_draft.findings):
        if item.code in _UNRESOLVED_CODES and item.code not in existing_codes:
            findings.append(item)
            existing_codes.add(item.code)
    per_bpe = defaultdict(int)
    for assignment in scheme.assignments:
        per_bpe[assignment.bpe_code] += assignment.allocated_demand
    evidence_length = sum(
        next(
            alternative.carrier_core_length_m
            for alternative in corridor.alternatives
            if alternative.alternative_id == assignment.route_alternative_id
        )
        for assignment in scheme.assignments
        if any(
            alternative.alternative_id == assignment.route_alternative_id
            for alternative in corridor.alternatives
        )
    )
    metrics = MappingProxyType(
        {
            "target_pbo_count": len(pbo_objects),
            "assigned_pbo_count": len(set(assigned_ids)),
            "target_demand": target_demand,
            "assigned_demand": assigned_demand,
            "carrier_node_count": corridor.metrics.get("carrier_node_count", 0),
            "carrier_edge_count": corridor.metrics.get("carrier_edge_count", 0),
            "access_gap_count": len(corridor.access_gaps),
            "evidence_backed_length_m": evidence_length,
            "bpe_loads": MappingProxyType(dict(sorted(per_bpe.items()))),
            "capacity_requirement_count": len(capacity.requirements),
            "demand_slot_count": len(fibre_draft.demand_slots),
            "fibre_count": len(fibre_draft.fibres),
            "reserved_fibre_count": len(allocated_slots),
            "unresolved_upstream": True,
            "source_mutation_count": corridor.metrics.get("source_mutation_count", 0),
            "construction_grade": False,
        }
    )
    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.FINAL_REVIEW,
        findings=findings_tuple,
        metrics=dict(metrics),
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.FINAL_REVIEW,
        input_digest=planner_input.public_digest,
        rule_digest=fibre_draft.stage_run.rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=fibre_draft.stage_run.business_digest,
        candidate_ids=(),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca03DetailedReviewResult(run, report, findings_tuple, metrics)


__all__ = ["Hca03DetailedReviewResult", "review_hca03_detailed_option"]
