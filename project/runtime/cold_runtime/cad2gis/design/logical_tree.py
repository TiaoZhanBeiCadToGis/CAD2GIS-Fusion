"""Logical PM→BPE→PBO tree validation for EJA02 candidates."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

from .aggregation import AggregationPlanResult
from .eja02_planner import Eja02PlannerInput
from .models import CandidateRelation
from .pbo_planning import PboPlanningResult
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import AssistedDesignStage, StageContractError, StageReviewReport, StageRun


@dataclass(frozen=True)
class LogicalTreeResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    candidate_relations: tuple[CandidateRelation, ...]


def build_eja02_logical_tree(
    planner_input: Eja02PlannerInput,
    pbo_result: PboPlanningResult,
    aggregation: AggregationPlanResult,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> LogicalTreeResult:
    if aggregation.stage_run.blocked_reason_codes or pbo_result.stage_run.blocked_reason_codes:
        raise StageContractError("UPSTREAM_BLOCKED")
    root = f"SITE:{planner_input.public_layers['SITE'].iloc[0]['CODE']}"
    aggregation_edges = tuple(aggregation.candidate_relations)
    service_edges = tuple(pbo_result.candidate_relations)
    device_edges = [
        item for item in aggregation_edges if item.relation_type in {"PM_TO_BPE", "AGGREGATES_PBO"}
    ]
    children: dict[str, list[str]] = defaultdict(list)
    parents: Counter[str] = Counter()
    for edge in device_edges:
        children[edge.source_object_id].append(edge.target_object_id)
        parents[edge.target_object_id] += 1
    bpe_ids = {item.candidate_id for item in aggregation.candidate_objects}
    pbo_ids = {item.candidate_id for item in pbo_result.candidate_objects}
    findings: list[StageFinding] = []
    root_count = 1 if root else 0
    multi_parent = sorted(node for node in bpe_ids | pbo_ids if parents[node] != 1)
    if multi_parent:
        findings.append(
            StageFinding(
                code="LOGICAL_TREE_PARENT_INVALID",
                severity=StageFindingSeverity.ERROR,
                rule_ref="SHARED-ROOTED-CONNECTIVITY-001",
                message="One or more BPE/PBO candidates do not have exactly one upstream parent.",
                suggested_action="Resolve missing or duplicate aggregation relations.",
                blocking=True,
                object_ref=multi_parent[0],
            )
        )
    visited: set[str] = set()
    visiting: set[str] = set()
    cycle_count = 0

    def visit(node: str) -> None:
        nonlocal cycle_count
        if node in visiting:
            cycle_count += 1
            return
        if node in visited:
            return
        visiting.add(node)
        for child in children[node]:
            visit(child)
        visiting.remove(node)
        visited.add(node)

    visit(root)
    root_reachable = set(visited)
    reachable_pbos = pbo_ids & root_reachable
    for node in sorted(bpe_ids | pbo_ids):
        if node not in visited:
            visit(node)
    if cycle_count:
        findings.append(
            StageFinding(
                code="LOGICAL_TREE_CYCLE",
                severity=StageFindingSeverity.ERROR,
                rule_ref="SHARED-ROOTED-CONNECTIVITY-001",
                message="The logical equipment graph contains a cycle.",
                suggested_action="Remove cyclic upstream relations.",
                blocking=True,
            )
        )
    if reachable_pbos != pbo_ids:
        findings.append(
            StageFinding(
                code="LOGICAL_TREE_UNREACHABLE",
                severity=StageFindingSeverity.ERROR,
                rule_ref="SHARED-ROOTED-CONNECTIVITY-001",
                message="Not every PBO is reachable from the declared PM root.",
                suggested_action="Complete the missing BPE/PBO parent relations.",
                blocking=True,
            )
        )
    served_pbos = {item.source_object_id for item in service_edges if item.relation_type == "SERVES_PREMISE"}
    orphan_count = len(pbo_ids - served_pbos)
    if orphan_count:
        findings.append(
            StageFinding(
                code="LOGICAL_TREE_ORPHAN_DEMAND",
                severity=StageFindingSeverity.ERROR,
                rule_ref="SHARED-CAPACITY-CONSERVATION-001",
                message="One or more PBO candidates have no building demand terminal.",
                suggested_action="Restore complete PBO-to-building service relations.",
                blocking=True,
            )
        )
    relations = tuple(sorted((*aggregation_edges, *service_edges), key=lambda item: item.candidate_id))
    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.LOGICAL_TREE,
        findings=findings_tuple,
        metrics={
            "root_count": root_count,
            "bpe_count": len(bpe_ids),
            "pbo_count": len(pbo_ids),
            "reachable_pbo_count": len(reachable_pbos),
            "cycle_count": cycle_count,
            "multi_parent_equipment_count": len(multi_parent),
            "orphan_demand_count": orphan_count,
            "service_relation_count": len(service_edges),
        },
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.LOGICAL_TREE,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=aggregation.stage_run.business_digest,
        candidate_ids=tuple(item.candidate_id for item in relations),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return LogicalTreeResult(run, report, findings_tuple, relations)


__all__ = ["LogicalTreeResult", "build_eja02_logical_tree"]
