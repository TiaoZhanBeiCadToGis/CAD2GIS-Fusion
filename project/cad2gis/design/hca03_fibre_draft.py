"""Isolated logical fibre-demand and candidate-matrix records for HCA03."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

from cad2gis.fibre_topology import (
    ConnectionState,
    RelationStatus,
    ServiceState,
    Splice,
    Termination,
    make_fibre_id,
)

from .hca03_capacity import Hca03CapacityResult, Hca03DesignMode
from .hca03_planner import Hca03PlannerInput
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)

_RULE_REF = "SHARED-HCA03-FIBRE-DRAFT-001@1.0.0"


@dataclass(frozen=True)
class Hca03FibreDemandSlot:
    slot_id: str
    premise_id: str
    pbo_candidate_id: str
    bpe_code: str
    requirement_id: str
    scheme_assignment_id: str
    authority: str


@dataclass(frozen=True)
class Hca03DraftTube:
    cable_candidate_id: str
    requirement_id: str
    tube_no: int
    fibre_count: int
    module_size: int
    status: RelationStatus


@dataclass(frozen=True)
class Hca03DraftFibre:
    fibre_id: str
    cable_candidate_id: str
    tube_no: int
    fibre_no: int
    global_no: int
    service_slot_id: str | None
    service_state: ServiceState
    connection_state: ConnectionState
    certainty: RelationStatus


@dataclass(frozen=True)
class Hca03DraftEndpoint:
    endpoint_id: str
    fibre_id: str
    end_role: str
    node_code: str
    status: RelationStatus


@dataclass(frozen=True)
class Hca03FibreDraftResult:
    mode: Hca03DesignMode
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    demand_slots: tuple[Hca03FibreDemandSlot, ...]
    tubes: tuple[Hca03DraftTube, ...]
    fibres: tuple[Hca03DraftFibre, ...]
    endpoints: tuple[Hca03DraftEndpoint, ...]
    splices: tuple[Splice, ...]
    terminations: tuple[Termination, ...]
    metrics: Mapping[str, object]


def _finding(
    code: str,
    message: str,
    action: str,
    *,
    blocking: bool,
    severity: StageFindingSeverity,
) -> StageFinding:
    return StageFinding(
        code=code,
        severity=severity,
        rule_ref=_RULE_REF,
        message=message,
        suggested_action=action,
        blocking=blocking,
        object_ref="HCA03:FIBRE_DRAFT",
    )


def _capacity_ledger_findings(capacity: Hca03CapacityResult) -> tuple[StageFinding, ...]:
    findings: list[StageFinding] = []
    requirements = capacity.requirements
    requirement_ids = [item.requirement_id for item in requirements]
    pbo_ids = [item.pbo_candidate_id for item in requirements]
    if len(requirement_ids) != len(set(requirement_ids)):
        findings.append(
            _finding(
                "DRAFT_FIBRE_ID_DUPLICATE",
                "Duplicate source requirements would generate duplicate candidate fibre identities.",
                "Resolve the capacity ledger before generating a fibre draft.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
            )
        )
    if len(pbo_ids) != len(set(pbo_ids)):
        findings.append(
            _finding(
                "DRAFT_SERVICE_ALLOCATION_DUPLICATE",
                "A PBO branch appears more than once in the capacity ledger.",
                "Keep exactly one selected BPE-to-PBO assignment per PBO.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
            )
        )
    for item in requirements:
        if (
            not item.premise_id
            or not item.scheme_assignment_id
            or item.required_service_units <= 0
        ):
            findings.append(
                _finding(
                    "DRAFT_REQUIREMENT_INVALID",
                    "A branch requirement lacks traceable demand or scheme identity.",
                    "Regenerate capacity requirements from a complete selected scheme.",
                    blocking=True,
                    severity=StageFindingSeverity.ERROR,
                )
            )
            break
        if capacity.mode is Hca03DesignMode.CONSERVATIVE:
            if any(
                value is not None
                for value in (item.required_fibres, item.selected_capacity, item.module_size)
            ):
                findings.append(
                    _finding(
                        "CONSERVATIVE_MATRIX_FORBIDDEN",
                        "Conservative capacity contains an unapproved fibre-matrix value.",
                        "Clear product and fibre assumptions or use explicit scenario-test mode.",
                        blocking=True,
                        severity=StageFindingSeverity.ERROR,
                    )
                )
                break
            continue
        if (
            item.required_fibres != item.required_service_units
            or item.selected_capacity != 16
            or item.module_size != 4
            or item.selected_capacity % item.module_size != 0
            or item.required_fibres > item.selected_capacity
        ):
            findings.append(
                _finding(
                    "DRAFT_MATRIX_CONTRACT_INVALID",
                    "A scenario branch violates the declared 16-core, four-core-module contract.",
                    "Regenerate capacity with the exact active HCA03 test assumptions.",
                    blocking=True,
                    severity=StageFindingSeverity.ERROR,
                )
            )
            break
    return tuple(findings)


def _metrics(
    slots: Sequence[Hca03FibreDemandSlot],
    tubes: Sequence[Hca03DraftTube],
    fibres: Sequence[Hca03DraftFibre],
    endpoints: Sequence[Hca03DraftEndpoint],
) -> Mapping[str, object]:
    return MappingProxyType(
        {
            "demand_slot_count": len(slots),
            "tube_count": len(tubes),
            "fibre_count": len(fibres),
            "endpoint_count": len(endpoints),
            "reserved_fibre_count": sum(
                item.service_state is ServiceState.RESERVED for item in fibres
            ),
            "available_confirmed_count": sum(
                item.service_state is ServiceState.AVAILABLE_CONFIRMED for item in fibres
            ),
            "splice_count": 0,
            "termination_count": 0,
            "construction_grade": False,
        }
    )


def _result(
    planner_input: Hca03PlannerInput,
    capacity: Hca03CapacityResult,
    generated_at: datetime,
    *,
    findings: tuple[StageFinding, ...],
    slots: tuple[Hca03FibreDemandSlot, ...] = (),
    tubes: tuple[Hca03DraftTube, ...] = (),
    fibres: tuple[Hca03DraftFibre, ...] = (),
    endpoints: tuple[Hca03DraftEndpoint, ...] = (),
) -> Hca03FibreDraftResult:
    metrics = _metrics(slots, tubes, fibres, endpoints)
    report = build_stage_review_report(
        stage=AssistedDesignStage.FIBRE_DRAFT,
        findings=findings,
        metrics=dict(metrics),
        generated_at=generated_at,
    )
    candidate_ids = tuple(
        sorted(
            {
                *(item.slot_id for item in slots),
                *(item.cable_candidate_id for item in tubes),
                *(item.fibre_id for item in fibres),
                *(item.endpoint_id for item in endpoints),
            }
        )
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.FIBRE_DRAFT,
        input_digest=planner_input.public_digest,
        rule_digest=capacity.stage_run.rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=capacity.stage_run.business_digest,
        candidate_ids=candidate_ids,
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca03FibreDraftResult(
        capacity.mode,
        run,
        report,
        findings,
        slots,
        tubes,
        fibres,
        endpoints,
        (),
        (),
        metrics,
    )


def draft_hca03_fibres(
    planner_input: Hca03PlannerInput,
    capacity_result: Hca03CapacityResult,
    *,
    generated_at: datetime,
) -> Hca03FibreDraftResult:
    if capacity_result.stage_run.stage is not AssistedDesignStage.CABLE_CAPACITY:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if capacity_result.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if capacity_result.report.hard_failure_codes:
        raise StageContractError("UPSTREAM_BLOCKED")
    ledger_findings = _capacity_ledger_findings(capacity_result)
    if ledger_findings:
        return _result(
            planner_input,
            capacity_result,
            generated_at,
            findings=ledger_findings,
        )

    slots: list[Hca03FibreDemandSlot] = []
    requirements = sorted(capacity_result.requirements, key=lambda item: item.requirement_id)
    for requirement in requirements:
        for service_no in range(1, requirement.required_service_units + 1):
            slot_id = stable_candidate_id(
                planner_input.scenario_id,
                AssistedDesignStage.FIBRE_DRAFT,
                f"{_RULE_REF}:SERVICE_SLOT",
                (requirement.requirement_id, requirement.scheme_assignment_id),
                service_no,
            )
            slots.append(
                Hca03FibreDemandSlot(
                    slot_id=slot_id,
                    premise_id=requirement.premise_id,
                    pbo_candidate_id=requirement.pbo_candidate_id,
                    bpe_code=requirement.bpe_code,
                    requirement_id=requirement.requirement_id,
                    scheme_assignment_id=requirement.scheme_assignment_id,
                    authority=requirement.authority,
                )
            )

    if capacity_result.mode is Hca03DesignMode.CONSERVATIVE:
        finding = _finding(
            "FIBRE_MATRIX_WITHHELD",
            "Logical service demand is preserved, but no confirmed fibre/product rule exists.",
            "Confirm products, splitter and port rules before creating physical fibre records.",
            blocking=False,
            severity=StageFindingSeverity.UNVERIFIABLE,
        )
        return _result(
            planner_input,
            capacity_result,
            generated_at,
            findings=(finding,),
            slots=tuple(slots),
        )

    slots_by_requirement: dict[str, list[Hca03FibreDemandSlot]] = {}
    for slot in slots:
        slots_by_requirement.setdefault(slot.requirement_id, []).append(slot)
    tubes: list[Hca03DraftTube] = []
    fibres: list[Hca03DraftFibre] = []
    endpoints: list[Hca03DraftEndpoint] = []
    for ordinal, requirement in enumerate(requirements, 1):
        cable_id = stable_candidate_id(
            planner_input.scenario_id,
            AssistedDesignStage.FIBRE_DRAFT,
            f"{_RULE_REF}:CANDIDATE_CABLE",
            (requirement.requirement_id, requirement.scheme_assignment_id),
            ordinal,
        )
        branch_slots = slots_by_requirement[requirement.requirement_id]
        for tube_no in range(1, requirement.selected_capacity // requirement.module_size + 1):
            tubes.append(
                Hca03DraftTube(
                    cable_candidate_id=cable_id,
                    requirement_id=requirement.requirement_id,
                    tube_no=tube_no,
                    fibre_count=requirement.module_size,
                    module_size=requirement.module_size,
                    status=RelationStatus.CANDIDATE,
                )
            )
            for fibre_no in range(1, requirement.module_size + 1):
                global_no = (tube_no - 1) * requirement.module_size + fibre_no
                slot = branch_slots[global_no - 1] if global_no <= len(branch_slots) else None
                fibre_id = make_fibre_id(cable_id, tube_no, fibre_no)
                fibres.append(
                    Hca03DraftFibre(
                        fibre_id=fibre_id,
                        cable_candidate_id=cable_id,
                        tube_no=tube_no,
                        fibre_no=fibre_no,
                        global_no=global_no,
                        service_slot_id=None if slot is None else slot.slot_id,
                        service_state=(
                            ServiceState.UNKNOWN if slot is None else ServiceState.RESERVED
                        ),
                        connection_state=ConnectionState.UNKNOWN,
                        certainty=RelationStatus.CANDIDATE,
                    )
                )
                for end_role, node_code in (
                    ("BPE", requirement.bpe_code),
                    ("PBO", requirement.pbo_candidate_id),
                ):
                    endpoint_id = stable_candidate_id(
                        planner_input.scenario_id,
                        AssistedDesignStage.FIBRE_DRAFT,
                        f"{_RULE_REF}:ENDPOINT:{end_role}",
                        (fibre_id, node_code),
                        1,
                    )
                    endpoints.append(
                        Hca03DraftEndpoint(
                            endpoint_id=endpoint_id,
                            fibre_id=fibre_id,
                            end_role=end_role,
                            node_code=node_code,
                            status=RelationStatus.CANDIDATE,
                        )
                    )

    fibre_ids = [item.fibre_id for item in fibres]
    allocated_slots = [item.service_slot_id for item in fibres if item.service_slot_id is not None]
    generated_findings: list[StageFinding] = []
    if len(fibre_ids) != len(set(fibre_ids)):
        generated_findings.append(
            _finding(
                "DRAFT_FIBRE_ID_DUPLICATE",
                "Generated candidate fibre identities are not unique.",
                "Discard the matrix and resolve candidate-cable identity inputs.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
            )
        )
    if len(allocated_slots) != len(set(allocated_slots)) or set(allocated_slots) != {
        item.slot_id for item in slots
    }:
        generated_findings.append(
            _finding(
                "DRAFT_SERVICE_LEDGER_INVALID",
                "Service slots are duplicated or missing from the candidate fibre matrix.",
                "Discard the matrix and reconcile one slot to one reserved fibre.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
            )
        )
    if generated_findings:
        return _result(
            planner_input,
            capacity_result,
            generated_at,
            findings=tuple(generated_findings),
        )
    findings = (
        _finding(
            "SPLICE_AND_TERMINATION_UNRESOLVED",
            "The candidate matrix contains no splice, termination, rack or port assignment.",
            "Confirm optical architecture before generating connection records.",
            blocking=False,
            severity=StageFindingSeverity.UNVERIFIABLE,
        ),
    )
    return _result(
        planner_input,
        capacity_result,
        generated_at,
        findings=findings,
        slots=tuple(slots),
        tubes=tuple(tubes),
        fibres=tuple(fibres),
        endpoints=tuple(endpoints),
    )


__all__ = [
    "Hca03DraftEndpoint",
    "Hca03DraftFibre",
    "Hca03DraftTube",
    "Hca03FibreDemandSlot",
    "Hca03FibreDraftResult",
    "draft_hca03_fibres",
]
