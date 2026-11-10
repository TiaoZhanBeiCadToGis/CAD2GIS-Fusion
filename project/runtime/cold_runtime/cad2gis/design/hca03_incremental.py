"""Deterministic HCA03 direct-mount and indoor-PTECH design candidates."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from types import MappingProxyType

import yaml

from .hca03_planner import Hca03DemandResult, Hca03PlannerInput
from .models import (
    CandidateKind,
    CandidateObject,
    CandidateRelation,
    ConstraintResult,
    ConstraintStatus,
)
from .rule_authority import RuleExecutionContext, RuleExecutionMode
from .rule_registry import EngineeringRuleRegistry
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)


class Hca03DesignObjective(str, Enum):
    DIRECT_ATTACHMENT = "DIRECT_ATTACHMENT"
    INDOOR_PTECH = "INDOOR_PTECH"


@dataclass(frozen=True)
class Hca03IncrementalOption:
    objective: Hca03DesignObjective
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    candidate_objects: tuple[CandidateObject, ...]
    candidate_relations: tuple[CandidateRelation, ...]
    metrics: Mapping[str, object]


def _load_config(path: Path) -> Mapping[str, object]:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise StageContractError("HCA03_MVP_CONFIG_INVALID") from exc
    if not isinstance(raw, Mapping) or raw.get("config_id") != "hca03_mvp_v1":
        raise StageContractError("HCA03_MVP_CONFIG_INVALID")
    try:
        objectives = tuple(Hca03DesignObjective(item) for item in raw["objectives"])
    except (KeyError, TypeError, ValueError) as exc:
        raise StageContractError("HCA03_MVP_CONFIG_INVALID") from exc
    if objectives != tuple(Hca03DesignObjective):
        raise StageContractError("HCA03_MVP_CONFIG_INVALID")
    return raw


def _active_rules(
    registry: EngineeringRuleRegistry, context: RuleExecutionContext
) -> Mapping[str, object]:
    if context.mode is not RuleExecutionMode.SCENARIO or context.scenario_id != "hca03_mvp_v1":
        raise StageContractError("TEST_ASSUMPTION_REQUIRED")
    active = {rule.rule_id: rule for rule in registry.active_rules(execution_context=context)}
    required = {
        "MRC-HCA03-DIRECT-ATTACH-001",
        "MRC-HCA03-PBO8-001",
        "MRC-HCA03-INCREMENTAL-001",
    }
    if not required <= set(active):
        raise StageContractError("HCA03_RULE_PACK_INCOMPLETE")
    return active


def _relation(
    planner_input: Hca03PlannerInput,
    *,
    objective: Hca03DesignObjective,
    relation_type: str,
    source: str,
    target: str,
    sequence: int,
    rule: str,
    reason: str,
) -> CandidateRelation:
    candidate_id = stable_candidate_id(
        planner_input.scenario_id,
        AssistedDesignStage.ACCESS_AND_PTECH,
        f"{rule}:{objective.value}:{relation_type}",
        (source, target),
        sequence,
    )
    return CandidateRelation(
        scenario_id=planner_input.scenario_id,
        candidate_id=candidate_id,
        candidate_kind=CandidateKind.DESIGN_CANDIDATE,
        relation_type=relation_type,
        source_object_id=source,
        target_object_id=target,
        source_objects=[source, target],
        generation_rule=rule,
        design_reason=reason,
        input_version=planner_input.public_digest,
        rule_version="1.0.0",
        confidence=0.68,
        attributes={"objective": objective.value, "construction_grade": False},
    )


def plan_hca03_incremental_options(
    planner_input: Hca03PlannerInput,
    demand_result: Hca03DemandResult,
    *,
    registry: EngineeringRuleRegistry,
    execution_context: RuleExecutionContext,
    config_path: Path,
    generated_at: datetime,
) -> tuple[Hca03IncrementalOption, ...]:
    if demand_result.stage_run.stage is not AssistedDesignStage.DEMAND_NORMALIZATION:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if demand_result.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if demand_result.stage_run.blocked_reason_codes:
        raise StageContractError("UPSTREAM_BLOCKED")
    _load_config(config_path)
    active = _active_rules(registry, execution_context)
    capacity = int(active["MRC-HCA03-PBO8-001"].parameters["observed_capacity"])
    imb = planner_input.public_layers["IMB"]
    geometry_by_code = {
        str(row["CODE"]): row.geometry
        for _, row in imb.iterrows()
        if row.geometry is not None and not row.geometry.is_empty
    }
    options: list[Hca03IncrementalOption] = []
    for objective in Hca03DesignObjective:
        objects: list[CandidateObject] = []
        relations: list[CandidateRelation] = []
        sequence = 0
        for demand in sorted(demand_result.target_demands, key=lambda item: item.premise_id):
            if demand.total_demand is None or demand.premise_id not in geometry_by_code:
                raise StageContractError("UPSTREAM_BLOCKED")
            remaining = demand.total_demand
            for split_index in range(1, math.ceil(demand.total_demand / capacity) + 1):
                sequence += 1
                allocated = min(capacity, remaining)
                remaining -= allocated
                premise_ref = f"IMB:{demand.premise_id}"
                pbo_id = stable_candidate_id(
                    planner_input.scenario_id,
                    AssistedDesignStage.PBO_PLANNING,
                    f"MRC-HCA03-PBO8-001@1.0.0:{objective.value}",
                    (premise_ref,),
                    split_index,
                )
                pbo = CandidateObject(
                    scenario_id=planner_input.scenario_id,
                    candidate_id=pbo_id,
                    candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                    feature_type="BOITE",
                    source_objects=[premise_ref],
                    generation_rule="MRC-HCA03-PBO8-001",
                    design_reason=f"Logical PBO8 for a planned HCA03 building under {objective.value}.",
                    input_version=planner_input.public_digest,
                    rule_version="1.0.0",
                    confidence=0.68,
                    constraint_results=[
                        ConstraintResult(
                            rule_id="HCA03_PBO8_CAPACITY",
                            status=ConstraintStatus.PASS,
                            hard_constraint=True,
                            message="Allocated demand is within the observed PBO8 capacity.",
                            candidate_ids=[pbo_id],
                            details={"allocated_demand": allocated, "capacity": capacity},
                        ),
                        ConstraintResult(
                            rule_id="HCA03_CONSTRUCTION_ROUTE",
                            status=ConstraintStatus.UNVERIFIABLE,
                            hard_constraint=False,
                            message="No approved construction corridor is available.",
                            candidate_ids=[pbo_id],
                        ),
                    ],
                    proposed_geometry=geometry_by_code[demand.premise_id],
                    attributes={
                        "TYPE": "PBO",
                        "capacity": capacity,
                        "allocated_demand": allocated,
                        "premise_id": demand.premise_id,
                        "split_index": split_index,
                        "objective": objective.value,
                        "logical_location_only": True,
                        "construction_grade": False,
                    },
                )
                objects.append(pbo)
                relations.append(
                    _relation(
                        planner_input,
                        objective=objective,
                        relation_type="SERVES_PREMISE",
                        source=pbo_id,
                        target=premise_ref,
                        sequence=sequence,
                        rule="MRC-HCA03-PBO8-001",
                        reason="Candidate PBO serves the public planned-building demand.",
                    )
                )
                if objective is Hca03DesignObjective.DIRECT_ATTACHMENT:
                    relations.append(
                        _relation(
                            planner_input,
                            objective=objective,
                            relation_type="MOUNTED_ON_IMB",
                            source=pbo_id,
                            target=premise_ref,
                            sequence=sequence,
                            rule="MRC-HCA03-DIRECT-ATTACH-001",
                            reason="Direct box-to-building mounting candidate; service assignment stays separate.",
                        )
                    )
                    continue
                ptech_id = stable_candidate_id(
                    planner_input.scenario_id,
                    AssistedDesignStage.ACCESS_AND_PTECH,
                    f"MRC-HCA03-DIRECT-ATTACH-001@1.0.0:{objective.value}:PTECH",
                    (premise_ref, pbo_id),
                    sequence,
                )
                infra_id = stable_candidate_id(
                    planner_input.scenario_id,
                    AssistedDesignStage.ACCESS_AND_PTECH,
                    f"MRC-HCA03-DIRECT-ATTACH-001@1.0.0:{objective.value}:INFRA",
                    (premise_ref, ptech_id),
                    sequence,
                )
                objects.extend(
                    [
                        CandidateObject(
                            scenario_id=planner_input.scenario_id,
                            candidate_id=ptech_id,
                            candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                            feature_type="PTECH",
                            source_objects=[premise_ref, pbo_id],
                            generation_rule="MRC-HCA03-DIRECT-ATTACH-001",
                            design_reason="Alternative indoor technical point candidate.",
                            input_version=planner_input.public_digest,
                            rule_version="1.0.0",
                            confidence=0.55,
                            proposed_geometry=geometry_by_code[demand.premise_id],
                            attributes={
                                "TYPE": "IMMEUBLE",
                                "objective": objective.value,
                                "logical_location_only": True,
                                "construction_grade": False,
                            },
                        ),
                        CandidateObject(
                            scenario_id=planner_input.scenario_id,
                            candidate_id=infra_id,
                            candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                            feature_type="INFRASTRUCTURE",
                            source_objects=[premise_ref, ptech_id],
                            generation_rule="MRC-HCA03-DIRECT-ATTACH-001",
                            design_reason="Logical vertical carrier candidate without construction geometry.",
                            input_version=planner_input.public_digest,
                            rule_version="1.0.0",
                            confidence=0.4,
                            proposed_geometry=None,
                            attributes={
                                "TYPE": "COLONNE MONTANTE",
                                "objective": objective.value,
                                "route_role": "LOGICAL_ONLY",
                                "construction_grade": False,
                            },
                        ),
                    ]
                )
                relations.extend(
                    [
                        _relation(
                            planner_input,
                            objective=objective,
                            relation_type="MOUNTED_ON_PTECH",
                            source=pbo_id,
                            target=ptech_id,
                            sequence=sequence,
                            rule="MRC-HCA03-DIRECT-ATTACH-001",
                            reason="Candidate PBO is mounted on a new indoor technical point.",
                        ),
                        _relation(
                            planner_input,
                            objective=objective,
                            relation_type="BUILDING_ACCESS",
                            source=ptech_id,
                            target=premise_ref,
                            sequence=sequence,
                            rule="MRC-HCA03-DIRECT-ATTACH-001",
                            reason="Indoor technical point provides logical building access.",
                        ),
                    ]
                )
        findings = (
            StageFinding(
                code="BPE_CAPACITY_UNCONFIRMED",
                severity=StageFindingSeverity.UNVERIFIABLE,
                rule_ref="MRC-HCA03-PBO8-001",
                message="Upstream BPE ports, splitters and spare capacity are unconfirmed.",
                suggested_action="Confirm product and capacity rules before approval.",
                blocking=False,
                object_ref="BOITE:BPE",
            ),
            StageFinding(
                code="CONSTRUCTION_INPUT_MISSING",
                severity=StageFindingSeverity.UNVERIFIABLE,
                rule_ref="SHARED-ROUTE-EVIDENCE-001",
                message="Road, entrance, ownership and approval inputs are unavailable.",
                suggested_action="Provide construction routing evidence.",
                blocking=False,
                object_ref="ROUTE",
            ),
        )
        pbo_count = sum(item.feature_type == "BOITE" for item in objects)
        metrics = MappingProxyType(
            {
                "objective": objective.value,
                "target_count": len(demand_result.target_demands),
                "target_demand": sum(int(item.total_demand or 0) for item in demand_result.target_demands),
                "total_pbo_count": pbo_count,
                "new_ptech_count": sum(item.feature_type == "PTECH" for item in objects),
                "new_infrastructure_count": sum(
                    item.feature_type == "INFRASTRUCTURE" for item in objects
                ),
                "service_relation_count": sum(
                    item.relation_type == "SERVES_PREMISE" for item in relations
                ),
                "construction_grade": False,
            }
        )
        report = build_stage_review_report(
            stage=AssistedDesignStage.PBO_PLANNING,
            findings=findings,
            metrics=dict(metrics),
            generated_at=generated_at,
        )
        run = StageRun.create(
            scenario_id=planner_input.scenario_id,
            stage=AssistedDesignStage.PBO_PLANNING,
            input_digest=planner_input.public_digest,
            rule_digest=registry.digest,
            execution_context=planner_input.execution_mode,
            upstream_decision_digest=demand_result.stage_run.business_digest,
            candidate_ids=tuple(item.candidate_id for item in [*objects, *relations]),
            review_report_digest=report.report_digest,
            blocked_reason_codes=report.hard_failure_codes,
            generated_at=generated_at,
        )
        options.append(
            Hca03IncrementalOption(
                objective=objective,
                stage_run=run,
                report=report,
                findings=findings,
                candidate_objects=tuple(objects),
                candidate_relations=tuple(relations),
                metrics=metrics,
            )
        )
    return tuple(options)


__all__ = ["Hca03DesignObjective", "Hca03IncrementalOption", "plan_hca03_incremental_options"]
