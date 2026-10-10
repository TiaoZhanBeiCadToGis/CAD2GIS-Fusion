"""Conservative indoor-access and public-carrier routing for the EJA02 MVP.

The module deliberately separates logical access candidates from construction
geometry.  Carrier routes may use only explicitly connected, public existing
resources; line crossings never create implicit graph junctions.
"""

from __future__ import annotations

import heapq
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, Point
from shapely.ops import linemerge

from .aggregation import AggregationPlanResult
from .eja02_planner import Eja02PlannerInput
from .logical_tree import LogicalTreeResult
from .models import CandidateKind, CandidateObject, ConstraintResult, ConstraintStatus
from .pbo_planning import PboPlanningResult
from .stage_review import StageFinding, StageFindingSeverity, build_stage_review_report
from .stages import (
    AssistedDesignStage,
    StageContractError,
    StageReviewReport,
    StageRun,
    stable_candidate_id,
)

_ACCESS_RULE_REF = "MRC-EJA02-INDOOR-PTECH-001@1.0.0"
_ROUTING_RULE_REF = "SHARED-EXPLICIT-CARRIER-ROUTING-001@1.0.0"
_COINCIDENT_TOLERANCE_M = 0.05


@dataclass(frozen=True)
class AccessPlanningResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    candidate_objects: tuple[CandidateObject, ...]


@dataclass(frozen=True)
class PublicCarrierPath:
    geometry: LineString
    length_m: float
    node_ids: tuple[str, ...]
    support_ids: tuple[str, ...]
    source_object_ids: tuple[str, ...]


@dataclass(frozen=True)
class CarrierRoutingResult:
    stage_run: StageRun
    report: StageReviewReport
    findings: tuple[StageFinding, ...]
    candidate_objects: tuple[CandidateObject, ...]
    branch_failures: tuple[str, ...]


@dataclass(frozen=True)
class _CarrierEdge:
    start: str
    end: str
    support_id: str
    geometry: LineString
    length_m: float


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


class PublicCarrierGraph:
    """Undirected graph made only from explicit public PTECH/INFRA endpoints."""

    def __init__(
        self,
        node_points: dict[str, Point],
        edges: tuple[_CarrierEdge, ...],
        crs: Any = None,
    ) -> None:
        self._node_points = dict(node_points)
        self._edges = edges
        self._crs = crs
        adjacency: dict[str, list[tuple[str, _CarrierEdge]]] = defaultdict(list)
        for edge in edges:
            adjacency[edge.start].append((edge.end, edge))
            adjacency[edge.end].append((edge.start, edge))
        self._adjacency = {
            node: tuple(sorted(values, key=lambda item: (item[0], item[1].support_id)))
            for node, values in adjacency.items()
        }

    @classmethod
    def from_planner_input(cls, planner_input: Eja02PlannerInput) -> PublicCarrierGraph:
        return cls.from_layers(
            planner_input.public_layers["PTECH"],
            planner_input.public_layers["INFRASTRUCTURE"],
        )

    @classmethod
    def from_layers(
        cls,
        ptech: gpd.GeoDataFrame,
        infrastructure: gpd.GeoDataFrame,
        *,
        required_status: str = "DEPLOYE",
    ) -> PublicCarrierGraph:
        if ptech.crs is None or infrastructure.crs is None:
            raise StageContractError("CARRIER_CRS_MISSING")
        if ptech.crs != infrastructure.crs:
            raise StageContractError("CARRIER_CRS_MISMATCH")
        status = _norm(required_status)
        nodes: dict[str, Point] = {}
        for _, row in ptech.iterrows():
            code = str(row.get("CODE") or "").strip()
            geometry = row.geometry
            if (
                code
                and _norm(row.get("TYPE")) == "CHAMBRE"
                and _norm(row.get("STATUT")) == status
                and geometry is not None
                and not geometry.is_empty
                and geometry.geom_type == "Point"
            ):
                if code in nodes and not nodes[code].equals(geometry):
                    raise StageContractError("CARRIER_NODE_CODE_DUPLICATE", node_code=code)
                nodes[code] = geometry

        raw_edges: list[tuple[str, str, str, LineString]] = []
        for _, row in infrastructure.iterrows():
            code = str(row.get("CODE") or "").strip()
            start = str(row.get("ORIGINE") or "").strip()
            end = str(row.get("EXTREMITE") or "").strip()
            geometry = row.geometry
            if (
                code
                and start in nodes
                and end in nodes
                and start != end
                and _norm(row.get("TYPE")) == "SOUTERRAIN"
                and _norm(row.get("STATUT")) == status
                and geometry is not None
                and not geometry.is_empty
                and geometry.geom_type == "LineString"
            ):
                raw_edges.append((start, end, code, geometry))

        lengths = cls._metric_lengths(
            tuple(item[3] for item in raw_edges),
            infrastructure.crs,
        )
        edges = tuple(
            _CarrierEdge(start, end, f"INFRASTRUCTURE:{code}", geometry, length)
            for (start, end, code, geometry), length in zip(raw_edges, lengths, strict=True)
        )
        connected_nodes = {edge.start for edge in edges} | {edge.end for edge in edges}
        return cls(
            {code: point for code, point in nodes.items() if code in connected_nodes},
            edges,
            ptech.crs,
        )

    @staticmethod
    def _metric_lengths(geometries: tuple[LineString, ...], crs: Any) -> tuple[float, ...]:
        if not geometries:
            return ()
        series = gpd.GeoSeries(list(geometries), crs=crs)
        try:
            if series.crs is not None and series.crs.is_geographic:
                metric_crs = series.estimate_utm_crs()
                if metric_crs is not None:
                    series = series.to_crs(metric_crs)
            return tuple(float(value) for value in series.length)
        except (ValueError, RuntimeError):
            return tuple(float(geometry.length) for geometry in geometries)

    @property
    def node_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._node_points))

    @property
    def edge_count(self) -> int:
        return len(self._edges)

    def node_point(self, node_id: str) -> Point:
        if node_id not in self._node_points:
            raise KeyError(node_id)
        return Point(self._node_points[node_id].coords[0])

    def connected_components(self) -> tuple[tuple[str, ...], ...]:
        remaining = set(self._node_points)
        components: list[tuple[str, ...]] = []
        while remaining:
            start = min(remaining)
            stack = [start]
            visited: set[str] = set()
            while stack:
                node = stack.pop()
                if node in visited:
                    continue
                visited.add(node)
                stack.extend(
                    neighbor
                    for neighbor, _ in reversed(self._adjacency.get(node, ()))
                    if neighbor not in visited
                )
            remaining -= visited
            components.append(tuple(sorted(visited)))
        return tuple(sorted(components))

    def nearest_nodes(self, point: Point, *, tolerance: float = 1e-12) -> tuple[str, ...]:
        if point is None or point.is_empty or point.geom_type != "Point" or not self._node_points:
            return ()
        distances = {code: float(point.distance(node)) for code, node in self._node_points.items()}
        minimum = min(distances.values())
        return tuple(
            sorted(code for code, distance in distances.items() if distance <= minimum + tolerance)
        )

    def distance_m(self, point: Point, node_id: str) -> float:
        """Return metric point-to-node gap; it is evidence, not a buildable connector."""
        if node_id not in self._node_points or point is None or point.is_empty:
            raise ValueError("carrier point or node is unavailable")
        series = gpd.GeoSeries([point, self._node_points[node_id]], crs=self._crs)
        try:
            if series.crs is not None and series.crs.is_geographic:
                metric_crs = series.estimate_utm_crs()
                if metric_crs is not None:
                    series = series.to_crs(metric_crs)
            return float(series.iloc[0].distance(series.iloc[1]))
        except (ValueError, RuntimeError):
            return float(point.distance(self._node_points[node_id]))

    def shortest_path(self, start: str, end: str) -> PublicCarrierPath | None:
        if start not in self._node_points or end not in self._node_points:
            return None
        if start == end:
            point = self._node_points[start]
            return PublicCarrierPath(
                LineString([point, point]), 0.0, (start,), (), (f"PTECH:{start}",)
            )
        best: dict[str, float] = {start: 0.0}
        predecessor: dict[str, tuple[str, _CarrierEdge]] = {}
        queue: list[tuple[float, str]] = [(0.0, start)]
        while queue:
            distance, node = heapq.heappop(queue)
            if distance > best.get(node, math.inf):
                continue
            if node == end:
                break
            for neighbor, edge in self._adjacency.get(node, ()):
                proposed = distance + edge.length_m
                if proposed < best.get(neighbor, math.inf):
                    best[neighbor] = proposed
                    predecessor[neighbor] = (node, edge)
                    heapq.heappush(queue, (proposed, neighbor))
        if end not in best:
            return None

        nodes = [end]
        traversed: list[tuple[str, str, _CarrierEdge]] = []
        cursor = end
        while cursor != start:
            previous, edge = predecessor[cursor]
            traversed.append((previous, cursor, edge))
            nodes.append(previous)
            cursor = previous
        traversed.reverse()
        nodes.reverse()
        parts: list[LineString] = []
        for previous, current, edge in traversed:
            coordinates = list(edge.geometry.coords)
            if edge.start != previous or edge.end != current:
                coordinates.reverse()
            parts.append(LineString(coordinates))
        merged = linemerge(parts)
        if merged.geom_type != "LineString":
            coordinates = []
            for part in parts:
                part_coordinates = list(part.coords)
                coordinates.extend(part_coordinates if not coordinates else part_coordinates[1:])
            merged = LineString(coordinates)
        support_ids = tuple(edge.support_id for _, _, edge in traversed)
        sources = (*(f"PTECH:{node}" for node in nodes), *support_ids)
        return PublicCarrierPath(
            merged,
            float(best[end]),
            tuple(nodes),
            support_ids,
            sources,
        )


def _upstream_access_result(
    planner_input: Eja02PlannerInput,
    pbo_result: PboPlanningResult,
    tree_result: LogicalTreeResult,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> AccessPlanningResult:
    finding = StageFinding(
        code="UPSTREAM_BLOCKED",
        severity=StageFindingSeverity.ERROR,
        rule_ref="STAGE-UPSTREAM-GATE",
        message="Access candidates were not generated because the logical tree is blocking.",
        suggested_action="Resolve upstream review failures and rerun the dependency chain.",
        blocking=True,
    )
    report = build_stage_review_report(
        stage=AssistedDesignStage.ACCESS_AND_PTECH,
        findings=(finding,),
        metrics={"ptech_count": 0, "pbo_count": len(pbo_result.candidate_objects)},
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.ACCESS_AND_PTECH,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=tree_result.stage_run.business_digest,
        candidate_ids=(),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return AccessPlanningResult(run, report, (finding,), ())


def plan_eja02_access_points(
    planner_input: Eja02PlannerInput,
    pbo_result: PboPlanningResult,
    tree_result: LogicalTreeResult,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> AccessPlanningResult:
    if tree_result.stage_run.stage is not AssistedDesignStage.LOGICAL_TREE:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if (
        tree_result.stage_run.input_digest != planner_input.public_digest
        or pbo_result.stage_run.input_digest != planner_input.public_digest
    ):
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    if tree_result.stage_run.blocked_reason_codes or pbo_result.stage_run.blocked_reason_codes:
        return _upstream_access_result(
            planner_input, pbo_result, tree_result,
            rule_digest=rule_digest, generated_at=generated_at,
        )

    objects: list[CandidateObject] = []
    for sequence, pbo in enumerate(sorted(pbo_result.candidate_objects, key=lambda item: item.candidate_id), start=1):
        source_objects = (pbo.candidate_id, f"IMB:{pbo.attributes['premise_id']}")
        candidate_id = stable_candidate_id(
            planner_input.scenario_id,
            AssistedDesignStage.ACCESS_AND_PTECH,
            _ACCESS_RULE_REF,
            source_objects,
            sequence,
        )
        objects.append(
            CandidateObject(
                scenario_id=planner_input.scenario_id,
                candidate_id=candidate_id,
                candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                feature_type="PTECH",
                source_objects=list(source_objects),
                generation_rule="MRC-EJA02-INDOOR-PTECH-001",
                design_reason="Logical indoor access point paired one-to-one with a candidate PBO.",
                input_version=planner_input.public_digest,
                rule_version="1.0.0",
                confidence=0.75,
                constraint_results=[
                    ConstraintResult(
                        rule_id="PBO_ACCESS_POINT_IDENTITY",
                        status=ConstraintStatus.PASS,
                        hard_constraint=True,
                        message="Each candidate PBO has one distinct logical indoor technical point.",
                        candidate_ids=[candidate_id, pbo.candidate_id],
                    )
                ],
                proposed_geometry=pbo.proposed_geometry,
                code=None,
                attributes={
                    "TYPE": "IMMEUBLE",
                    "premise_id": pbo.attributes["premise_id"],
                    "pbo_candidate_id": pbo.candidate_id,
                    "allocated_demand": pbo.attributes["allocated_demand"],
                    "capacity": pbo.attributes["capacity"],
                    "logical_sequence": pbo.attributes["logical_sequence"],
                    "logical_location_only": True,
                    "construction_grade": False,
                },
                extensions={"depends_on_candidate_ids": [pbo.candidate_id]},
            )
        )
    report = build_stage_review_report(
        stage=AssistedDesignStage.ACCESS_AND_PTECH,
        findings=(),
        metrics={"ptech_count": len(objects), "pbo_count": len(pbo_result.candidate_objects)},
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.ACCESS_AND_PTECH,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=tree_result.stage_run.business_digest,
        candidate_ids=tuple(item.candidate_id for item in objects),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return AccessPlanningResult(run, report, (), tuple(objects))


def _routing_result(
    planner_input: Eja02PlannerInput,
    access_result: AccessPlanningResult,
    *,
    rule_digest: str,
    generated_at: datetime,
    findings: tuple[StageFinding, ...],
    candidates: tuple[CandidateObject, ...],
    branch_failures: tuple[str, ...],
    total_branch_count: int,
    routed_branch_count: int,
    carrier_core_reachable_branch_count: int = 0,
    end_to_end_complete_branch_count: int = 0,
    root_access_gap_m: float | None = None,
    branch_access_gap_total_m: float = 0.0,
    max_branch_access_gap_m: float | None = None,
    carrier_core_length_m: float = 0.0,
) -> CarrierRoutingResult:
    report = build_stage_review_report(
        stage=AssistedDesignStage.CARRIER_ROUTING,
        findings=findings,
        metrics={
            "total_branch_count": total_branch_count,
            "routed_branch_count": routed_branch_count,
            "failed_branch_count": len(branch_failures),
            "route_candidate_count": len(candidates),
            "carrier_core_reachable_branch_count": carrier_core_reachable_branch_count,
            "end_to_end_complete_branch_count": end_to_end_complete_branch_count,
            "root_access_gap_m": root_access_gap_m,
            "branch_access_gap_total_m": branch_access_gap_total_m,
            "max_branch_access_gap_m": max_branch_access_gap_m,
            "carrier_core_length_m": carrier_core_length_m,
            "routing_scope": "EXISTING_CARRIER_CORE_ONLY",
            "construction_grade": False,
        },
        generated_at=generated_at,
    )
    run = StageRun.create(
        scenario_id=planner_input.scenario_id,
        stage=AssistedDesignStage.CARRIER_ROUTING,
        input_digest=planner_input.public_digest,
        rule_digest=rule_digest,
        execution_context=planner_input.execution_mode,
        upstream_decision_digest=access_result.stage_run.business_digest,
        candidate_ids=tuple(item.candidate_id for item in candidates),
        review_report_digest=report.report_digest,
        blocked_reason_codes=report.hard_failure_codes,
        generated_at=generated_at,
    )
    return CarrierRoutingResult(run, report, findings, candidates, branch_failures)


def plan_eja02_carrier_routes(
    planner_input: Eja02PlannerInput,
    aggregation: AggregationPlanResult,
    access_result: AccessPlanningResult,
    *,
    rule_digest: str,
    generated_at: datetime,
) -> CarrierRoutingResult:
    if access_result.stage_run.stage is not AssistedDesignStage.ACCESS_AND_PTECH:
        raise StageContractError("STAGE_UPSTREAM_INVALID")
    if (
        access_result.stage_run.input_digest != planner_input.public_digest
        or aggregation.stage_run.input_digest != planner_input.public_digest
    ):
        raise StageContractError("STAGE_UPSTREAM_INVALID", reason="input_digest")
    bpes = tuple(sorted(aggregation.candidate_objects, key=lambda item: item.candidate_id))
    if access_result.stage_run.blocked_reason_codes:
        finding = StageFinding(
            code="UPSTREAM_BLOCKED",
            severity=StageFindingSeverity.ERROR,
            rule_ref="STAGE-UPSTREAM-GATE",
            message="Carrier routing was not run because access planning is blocking.",
            suggested_action="Resolve access-planning failures and rerun.",
            blocking=True,
        )
        failures = tuple(item.candidate_id for item in bpes)
        return _routing_result(
            planner_input, access_result, rule_digest=rule_digest, generated_at=generated_at,
            findings=(finding,), candidates=(), branch_failures=failures,
            total_branch_count=len(bpes), routed_branch_count=0,
        )

    graph = PublicCarrierGraph.from_planner_input(planner_input)
    if graph.edge_count == 0:
        finding = StageFinding(
            code="ROUTABLE_CARRIER_MISSING",
            severity=StageFindingSeverity.ERROR,
            rule_ref=_ROUTING_RULE_REF,
            message="No public deployed underground carrier with explicit endpoints is routable.",
            suggested_action="Provide or confirm a connected public PTECH/INFRASTRUCTURE subset.",
            blocking=True,
            field_ref="PUBLIC.CARRIER_GRAPH",
        )
        failures = tuple(item.candidate_id for item in bpes)
        return _routing_result(
            planner_input, access_result, rule_digest=rule_digest, generated_at=generated_at,
            findings=(finding,), candidates=(), branch_failures=failures,
            total_branch_count=len(bpes), routed_branch_count=0,
        )

    site_geometry = planner_input.public_layers["SITE"].iloc[0].geometry
    root_nodes = graph.nearest_nodes(site_geometry)
    if len(root_nodes) != 1:
        finding = StageFinding(
            code="ROOT_ANCHOR_AMBIGUOUS",
            severity=StageFindingSeverity.ERROR,
            rule_ref=_ROUTING_RULE_REF,
            message="The PM root does not have one deterministic public carrier anchor.",
            suggested_action="Confirm or lock the PM carrier access point.",
            blocking=True,
            object_ref=f"SITE:{planner_input.public_layers['SITE'].iloc[0]['CODE']}",
        )
        failures = tuple(item.candidate_id for item in bpes)
        return _routing_result(
            planner_input, access_result, rule_digest=rule_digest, generated_at=generated_at,
            findings=(finding,), candidates=(), branch_failures=failures,
            total_branch_count=len(bpes), routed_branch_count=0,
        )
    root_access_gap_m = graph.distance_m(site_geometry, root_nodes[0])

    access_by_pbo = {
        str(item.attributes["pbo_candidate_id"]): item for item in access_result.candidate_objects
    }
    candidates: list[CandidateObject] = []
    failures: list[str] = []
    findings: list[StageFinding] = []
    carrier_core_reachable = 0
    end_to_end_complete = 0
    branch_access_gaps: list[float] = []
    carrier_core_length_m = 0.0
    for sequence, bpe in enumerate(bpes, start=1):
        member_points = [
            access_by_pbo[pbo_id].proposed_geometry
            for pbo_id in bpe.source_objects
            if pbo_id in access_by_pbo and access_by_pbo[pbo_id].proposed_geometry is not None
        ]
        if not member_points:
            anchors = ()
        else:
            centroid = Point(
                sum(point.x for point in member_points) / len(member_points),
                sum(point.y for point in member_points) / len(member_points),
            )
            anchors = graph.nearest_nodes(centroid)
        if len(anchors) != 1:
            failures.append(bpe.candidate_id)
            findings.append(
                StageFinding(
                    code="BPE_ANCHOR_AMBIGUOUS",
                    severity=StageFindingSeverity.ERROR,
                    rule_ref=_ROUTING_RULE_REF,
                    message="A logical BPE does not have one deterministic public carrier anchor.",
                    suggested_action="Confirm or lock the BPE carrier access point.",
                    blocking=True,
                    object_ref=bpe.candidate_id,
                )
            )
            continue
        branch_access_gap_m = graph.distance_m(centroid, anchors[0])
        branch_access_gaps.append(branch_access_gap_m)
        path = graph.shortest_path(root_nodes[0], anchors[0])
        if path is None:
            failures.append(bpe.candidate_id)
            findings.append(
                StageFinding(
                    code="CARRIER_BRANCH_DISCONNECTED",
                    severity=StageFindingSeverity.ERROR,
                    rule_ref=_ROUTING_RULE_REF,
                    message="The public carrier graph has no connected path for this BPE branch.",
                    suggested_action="Confirm missing infrastructure or choose a reviewed alternative anchor.",
                    blocking=True,
                    object_ref=bpe.candidate_id,
                )
            )
            continue
        carrier_core_reachable += 1
        carrier_core_length_m += path.length_m
        complete = (
            root_access_gap_m <= _COINCIDENT_TOLERANCE_M
            and branch_access_gap_m <= _COINCIDENT_TOLERANCE_M
        )
        if complete:
            end_to_end_complete += 1
        if path.length_m == 0 or not path.support_ids:
            continue
        source_objects = (bpe.candidate_id, *path.source_object_ids)
        candidate_id = stable_candidate_id(
            planner_input.scenario_id,
            AssistedDesignStage.CARRIER_ROUTING,
            _ROUTING_RULE_REF,
            source_objects,
            sequence,
        )
        candidates.append(
            CandidateObject(
                scenario_id=planner_input.scenario_id,
                candidate_id=candidate_id,
                candidate_kind=CandidateKind.DESIGN_CANDIDATE,
                feature_type="CABLE",
                source_objects=list(source_objects),
                generation_rule="SHARED-EXPLICIT-CARRIER-ROUTING-001",
                design_reason="Candidate feeder follows only explicit public deployed underground carrier edges.",
                input_version=planner_input.public_digest,
                rule_version="1.0.0",
                confidence=0.7,
                constraint_results=[
                    ConstraintResult(
                        rule_id="EXPLICIT_CARRIER_SUPPORT",
                        status=ConstraintStatus.PASS,
                        hard_constraint=True,
                        message="Every route edge has explicit public PTECH endpoints and INFRA support.",
                        candidate_ids=[candidate_id],
                        details={"support_ids": list(path.support_ids)},
                    )
                ],
                proposed_geometry=path.geometry,
                code=None,
                attributes={
                    "bpe_candidate_id": bpe.candidate_id,
                    "root_node": root_nodes[0],
                    "anchor_node": anchors[0],
                    "length_m": path.length_m,
                    "source_object_ids": list(path.source_object_ids),
                    "support_ids": list(path.support_ids),
                    "root_access_gap_m": root_access_gap_m,
                    "bpe_access_gap_m": branch_access_gap_m,
                    "end_to_end_complete": complete,
                    "construction_grade": False,
                },
                extensions={"depends_on_candidate_ids": [bpe.candidate_id]},
            )
        )
    if (
        root_access_gap_m > _COINCIDENT_TOLERANCE_M
        or any(value > _COINCIDENT_TOLERANCE_M for value in branch_access_gaps)
    ):
        findings.append(
            StageFinding(
                code="ACCESS_LINK_EVIDENCE_MISSING",
                severity=StageFindingSeverity.UNVERIFIABLE,
                rule_ref=_ROUTING_RULE_REF,
                message=(
                    "The evidenced carrier core does not explicitly connect the PM and every "
                    "logical BPE anchor; nearest-node gaps remain unmodelled."
                ),
                suggested_action=(
                    "Survey or approve the PM-to-carrier and BPE-to-carrier access links before "
                    "treating the route as end-to-end constructable."
                ),
                blocking=False,
                field_ref="ROUTE.ACCESS_LINK",
            )
        )
    return _routing_result(
        planner_input, access_result, rule_digest=rule_digest, generated_at=generated_at,
        findings=tuple(findings), candidates=tuple(candidates), branch_failures=tuple(failures),
        total_branch_count=len(bpes), routed_branch_count=carrier_core_reachable,
        carrier_core_reachable_branch_count=carrier_core_reachable,
        end_to_end_complete_branch_count=end_to_end_complete,
        root_access_gap_m=root_access_gap_m,
        branch_access_gap_total_m=sum(branch_access_gaps),
        max_branch_access_gap_m=max(branch_access_gaps) if branch_access_gaps else None,
        carrier_core_length_m=carrier_core_length_m,
    )


__all__ = [
    "AccessPlanningResult",
    "CarrierRoutingResult",
    "PublicCarrierGraph",
    "PublicCarrierPath",
    "plan_eja02_access_points",
    "plan_eja02_carrier_routes",
]
