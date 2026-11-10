"""Evidence-bounded HCA03 carrier alternatives over public deployed resources."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from statistics import median
from types import MappingProxyType

import pandas as pd
from shapely.geometry import LineString

from .access_planning import PublicCarrierGraph
from .hca03_incremental import Hca03DesignObjective, Hca03IncrementalOption
from .hca03_planner import Hca03PlannerInput
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)

_RULE_REF = "SHARED-EXPLICIT-CARRIER-ROUTING-001@1.0.0"


def _present(value: object) -> bool:
    if value is None:
        return False
    try:
        if bool(pd.isna(value)):
            return False
    except (TypeError, ValueError):
        pass
    return bool(str(value).strip())


def _norm(value: object) -> str:
    return str(value).strip().upper() if _present(value) else ""


@dataclass(frozen=True)
class Hca03AccessGap:
    premise_id: str
    pbo_candidate_id: str
    access_node_code: str
    geometry: LineString
    length_m: float
    authority: str = "RULE_DERIVED"


@dataclass(frozen=True)
class Hca03RouteAlternative:
    alternative_id: str
    premise_id: str
    pbo_candidate_id: str
    bpe_code: str
    access_node_code: str
    bpe_anchor_node_code: str
    access_gap: Hca03AccessGap
    carrier_geometry: LineString
    carrier_core_length_m: float
    total_estimated_length_m: float
    node_ids: tuple[str, ...]
    support_ids: tuple[str, ...]
    source_object_ids: tuple[str, ...]
    field_authority: Mapping[str, str]
    evidence_complete: bool
    end_to_end_complete: bool
    construction_grade: bool


@dataclass(frozen=True)
class Hca03CorridorResult:
    access_objective: Hca03DesignObjective
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    access_gaps: tuple[Hca03AccessGap, ...]
    alternatives: tuple[Hca03RouteAlternative, ...]
    metrics: Mapping[str, object]


def _finding(
    code: str,
    message: str,
    action: str,
    *,
    blocking: bool,
    severity: StageFindingSeverity,
    object_ref: str | None = None,
) -> StageFinding:
    return StageFinding(
        code=code,
        severity=severity,
        rule_ref=_RULE_REF,
        message=message,
        suggested_action=action,
        blocking=blocking,
        object_ref=object_ref,
    )


def _empty_result(
    planner_input: Hca03PlannerInput,
    access_option: Hca03IncrementalOption,
    *,
    rule_digest: str,
    generated_at: datetime,
    finding: StageFinding,
) -> Hca03CorridorResult:
    metrics = MappingProxyType(
        {
            "carrier_node_count": 0,
            "carrier_edge_count": 0,
            "carrier_component_count": 0,
            "eligible_bpe_count": 0,
            "target_pbo_count": 0,
            "candidate_count": 0,
            "routed_pbo_count": 0,
            "source_mutation_count": 0,
            "end_to_end_complete": False,
            "construction_grade": False,
        }
    )
    report = build_stage_review_report(
        stage=AssistedDesignStage.CARRIER_ROUTING,
        findings=(finding,),
        metrics=dict(metrics),
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.CARRIER_ROUTING,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=access_option.stage_run.business_digest,
        candidate_ids=(),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca03CorridorResult(
        access_option.objective, run, report, (finding,), (), (), metrics
    )


def _rooted_bpes(
    planner_input: Hca03PlannerInput,
    graph: PublicCarrierGraph,
) -> tuple[dict[str, str], list[StageFinding]]:
    findings: list[StageFinding] = []
    site = planner_input.public_layers["SITE"]
    if (
        len(site) != 1
        or "TYPE" not in site.columns
        or _norm(site.iloc[0].get("TYPE")) != "PM"
    ):
        findings.append(
            _finding(
                "ROOT_SITE_NOT_UNIQUE",
                "A single public PM root is required for HCA03 corridor planning.",
                "Resolve the public PM root.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
                object_ref="SITE",
            )
        )
        return {}, findings
    root = str(site.iloc[0].get("CODE") or "").strip()
    boite = planner_input.public_layers["BOITE"]
    code_rows: dict[str, list[object]] = defaultdict(list)
    for _, row in boite.iterrows():
        code = str(row.get("CODE") or "").strip()
        if code:
            code_rows[code].append(row)
    duplicates = sorted(code for code, rows in code_rows.items() if len(rows) > 1)
    if duplicates:
        findings.append(
            _finding(
                "BOITE_CODE_DUPLICATE",
                "BOITE identifiers are not unique.",
                "Resolve duplicate BOITE identifiers before routing.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
                object_ref=f"BOITE:{duplicates[0]}",
            )
        )
        return {}, findings

    bpe_anchor: dict[str, str] = {}
    all_boxes: dict[str, str] = {}
    for code, rows in code_rows.items():
        row = rows[0]
        box_type = _norm(row.get("TYPE"))
        all_boxes[code] = box_type
        if box_type != "BPE" or _norm(row.get("STATUT")) != "DEPLOYE":
            continue
        anchor = str(row.get("CODE_PTC") or "").strip()
        if anchor not in graph.node_ids:
            findings.append(
                _finding(
                    "BPE_ANCHOR_INVALID",
                    "A deployed BPE does not have an exact public chamber anchor.",
                    "Confirm BOITE.CODE_PTC against deployed chamber identifiers.",
                    blocking=False,
                    severity=StageFindingSeverity.UNVERIFIABLE,
                    object_ref=f"BOITE:{code}",
                )
            )
            continue
        bpe_anchor[code] = anchor

    adjacency: dict[str, set[str]] = defaultdict(set)
    allowed = {root, *bpe_anchor}
    cable = planner_input.public_layers["CABLE"]
    for _, row in cable.iterrows():
        if _norm(row.get("STATUT")) != "DEPLOYE":
            continue
        origin = str(row.get("ORIGINE") or "").strip()
        extremity = str(row.get("EXTREMITE") or "").strip()
        for endpoint in (origin, extremity):
            if endpoint in all_boxes and all_boxes[endpoint] != "BPE":
                findings.append(
                    _finding(
                        "BPE_ENDPOINT_TYPE_INVALID",
                        "A root/BPE cable endpoint resolves to a non-BPE BOITE.",
                        "Confirm cable endpoint type before using it for BPE reachability.",
                        blocking=False,
                        severity=StageFindingSeverity.WARNING,
                        object_ref=f"BOITE:{endpoint}",
                    )
                )
        if origin in allowed and extremity in allowed and origin != extremity:
            adjacency[origin].add(extremity)
            adjacency[extremity].add(origin)

    reachable = {root}
    queue = deque([root])
    while queue:
        node = queue.popleft()
        for neighbor in sorted(adjacency.get(node, ())):
            if neighbor not in reachable:
                reachable.add(neighbor)
                queue.append(neighbor)
    eligible = {code: anchor for code, anchor in bpe_anchor.items() if code in reachable}
    for code in sorted(set(bpe_anchor) - set(eligible)):
        findings.append(
            _finding(
                "BPE_NOT_ROOT_REACHABLE",
                "A chamber-anchored BPE has no explicit public CABLE path to the PM.",
                "Confirm the upstream cable endpoint chain.",
                blocking=False,
                severity=StageFindingSeverity.UNVERIFIABLE,
                object_ref=f"BOITE:{code}",
            )
        )
    return eligible, findings


def plan_hca03_corridor_alternatives(
    planner_input: Hca03PlannerInput,
    access_option: Hca03IncrementalOption,
    *,
    rule_digest: str,
    generated_at: datetime,
    max_alternatives: int = 3,
) -> Hca03CorridorResult:
    if not isinstance(planner_input, Hca03PlannerInput) or not isinstance(
        access_option, Hca03IncrementalOption
    ):
        raise StageContractError("HCA03_CORRIDOR_INPUT_INVALID")
    if access_option.stage_run.stage is not AssistedDesignStage.PBO_PLANNING:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if access_option.stage_run.input_digest != planner_input.public_digest:
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if not isinstance(max_alternatives, int) or isinstance(max_alternatives, bool) or max_alternatives < 1:
        raise StageContractError("HCA03_CORRIDOR_LIMIT_INVALID")
    imb = planner_input.public_layers["IMB"]
    if "BPE_CODE" in imb.columns and any(_present(value) for value in imb["BPE_CODE"]):
        return _empty_result(
            planner_input,
            access_option,
            rule_digest=rule_digest,
            generated_at=generated_at,
            finding=_finding(
                "HIDDEN_TRUTH_LEAK_DETECTED",
                "IMB.BPE_CODE contains a designed assignment.",
                "Mask BPE_CODE before corridor planning.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
                object_ref="IMB.BPE_CODE",
            ),
        )
    snapshots = {
        name: planner_input.public_layers[name].copy(deep=True)
        for name in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
    }
    try:
        graph = PublicCarrierGraph.from_layers(
            planner_input.public_layers["PTECH"],
            planner_input.public_layers["INFRASTRUCTURE"],
        )
    except StageContractError as exc:
        return _empty_result(
            planner_input,
            access_option,
            rule_digest=rule_digest,
            generated_at=generated_at,
            finding=_finding(
                exc.code,
                "Public carrier input failed its graph contract.",
                "Resolve CRS or carrier identifier conflicts.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
                object_ref="PUBLIC_CARRIER_GRAPH",
            ),
        )
    if not graph.node_ids or graph.edge_count == 0:
        return _empty_result(
            planner_input,
            access_option,
            rule_digest=rule_digest,
            generated_at=generated_at,
            finding=_finding(
                "PUBLIC_CARRIER_GRAPH_MISSING",
                "No explicit deployed underground public carrier graph is available.",
                "Provide connected chamber and underground-infrastructure evidence.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
                object_ref="PUBLIC_CARRIER_GRAPH",
            ),
        )

    eligible, findings = _rooted_bpes(planner_input, graph)
    components = graph.connected_components()
    if len(components) > 1:
        findings.append(
            _finding(
                "PUBLIC_CARRIER_GRAPH_DISCONNECTED",
                "The public carrier graph contains multiple connected components.",
                "Confirm whether disconnected carrier components are intentional.",
                blocking=False,
                severity=StageFindingSeverity.WARNING,
                object_ref="PUBLIC_CARRIER_GRAPH",
            )
        )
    if not eligible:
        findings.append(
            _finding(
                "ELIGIBLE_BPE_MISSING",
                "No BPE is both exactly chamber-anchored and publicly rooted to the PM.",
                "Confirm BPE anchors and upstream cable endpoints.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
                object_ref="BOITE:BPE",
            )
        )

    access_gaps: list[Hca03AccessGap] = []
    alternatives: list[Hca03RouteAlternative] = []
    pbo_candidates = sorted(
        (
            item
            for item in access_option.candidate_objects
            if item.feature_type == "BOITE" and _norm(item.attributes.get("TYPE")) == "PBO"
        ),
        key=lambda item: item.candidate_id,
    )
    for pbo in pbo_candidates:
        geometry = pbo.proposed_geometry
        premise_id = str(pbo.attributes.get("premise_id") or "").strip()
        nearest = graph.nearest_nodes(geometry)
        if len(nearest) != 1:
            findings.append(
                _finding(
                    "ACCESS_NODE_AMBIGUOUS",
                    "A candidate PBO does not have one deterministic nearest public chamber.",
                    "Confirm the building entrance or select an access chamber.",
                    blocking=True,
                    severity=StageFindingSeverity.ERROR,
                    object_ref=pbo.candidate_id,
                )
            )
            continue
        access_node = nearest[0]
        node_point = graph.node_point(access_node)
        gap = Hca03AccessGap(
            premise_id=premise_id,
            pbo_candidate_id=pbo.candidate_id,
            access_node_code=access_node,
            geometry=LineString([geometry, node_point]),
            length_m=graph.distance_m(geometry, access_node),
        )
        access_gaps.append(gap)
        ranked: list[tuple[float, float, str, object]] = []
        for bpe_code, anchor in sorted(eligible.items()):
            path = graph.shortest_path(access_node, anchor)
            if path is None:
                continue
            ranked.append((gap.length_m + path.length_m, path.length_m, bpe_code, path))
        ranked.sort(key=lambda item: (item[0], item[1], item[2]))
        for ordinal, (total_length, core_length, bpe_code, path) in enumerate(
            ranked[:max_alternatives], start=1
        ):
            rule_identity = f"{_RULE_REF}:{access_option.objective.value}:{bpe_code}:{'|'.join(path.support_ids)}"
            alternative_id = stable_candidate_id(
                planner_input.scenario_id,
                AssistedDesignStage.CARRIER_ROUTING,
                rule_identity,
                (pbo.candidate_id, f"BOITE:{bpe_code}", f"PTECH:{access_node}"),
                ordinal,
            )
            alternatives.append(
                Hca03RouteAlternative(
                    alternative_id=alternative_id,
                    premise_id=premise_id,
                    pbo_candidate_id=pbo.candidate_id,
                    bpe_code=bpe_code,
                    access_node_code=access_node,
                    bpe_anchor_node_code=eligible[bpe_code],
                    access_gap=gap,
                    carrier_geometry=path.geometry,
                    carrier_core_length_m=core_length,
                    total_estimated_length_m=total_length,
                    node_ids=path.node_ids,
                    support_ids=path.support_ids,
                    source_object_ids=(f"BOITE:{bpe_code}", *path.source_object_ids),
                    field_authority=MappingProxyType(
                        {
                            "bpe_code": "SOURCE_FACT",
                            "access_node_code": "RULE_DERIVED",
                            "carrier_path": "RULE_DERIVED",
                            "access_gap": "PENDING_CONFIRMATION",
                            "construction_grade": "RULE_DERIVED",
                        }
                    ),
                    evidence_complete=True,
                    end_to_end_complete=False,
                    construction_grade=False,
                )
            )

    grouped = defaultdict(int)
    for item in alternatives:
        grouped[item.pbo_candidate_id] += 1
    for pbo in pbo_candidates:
        if grouped[pbo.candidate_id] == 0:
            findings.append(
                _finding(
                    "PBO_CARRIER_ROUTE_MISSING",
                    "A candidate PBO has no eligible carrier route to a rooted BPE.",
                    "Complete carrier or BPE evidence before scheme selection.",
                    blocking=True,
                    severity=StageFindingSeverity.ERROR,
                    object_ref=pbo.candidate_id,
                )
            )

    mutation_count = sum(
        not planner_input.public_layers[name].equals(before) for name, before in snapshots.items()
    )
    if mutation_count:
        findings.append(
            _finding(
                "SOURCE_MUTATION_DETECTED",
                "Corridor planning changed one or more public source layers.",
                "Discard the run and restore immutable public inputs.",
                blocking=True,
                severity=StageFindingSeverity.ERROR,
                object_ref="PUBLIC_LAYERS",
            )
        )
    gap_lengths = [item.length_m for item in access_gaps]
    metrics = MappingProxyType(
        {
            "carrier_node_count": len(graph.node_ids),
            "carrier_edge_count": graph.edge_count,
            "carrier_component_count": len(components),
            "eligible_bpe_count": len(eligible),
            "target_pbo_count": len(pbo_candidates),
            "candidate_count": len(alternatives),
            "routed_pbo_count": len(grouped),
            "access_gap_min_m": min(gap_lengths) if gap_lengths else None,
            "access_gap_median_m": median(gap_lengths) if gap_lengths else None,
            "access_gap_max_m": max(gap_lengths) if gap_lengths else None,
            "source_mutation_count": mutation_count,
            "end_to_end_complete": False,
            "construction_grade": False,
        }
    )
    findings_tuple = tuple(findings)
    report = build_stage_review_report(
        stage=AssistedDesignStage.CARRIER_ROUTING,
        findings=findings_tuple,
        metrics=dict(metrics),
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.CARRIER_ROUTING,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=access_option.stage_run.business_digest,
        candidate_ids=tuple(item.alternative_id for item in alternatives),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return Hca03CorridorResult(
        access_option.objective,
        run,
        report,
        findings_tuple,
        tuple(access_gaps),
        tuple(alternatives),
        metrics,
    )


__all__ = [
    "Hca03AccessGap",
    "Hca03CorridorResult",
    "Hca03RouteAlternative",
    "plan_hca03_corridor_alternatives",
]
