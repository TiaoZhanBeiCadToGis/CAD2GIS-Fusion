"""Physical and fibre graph views with bounded, deterministic tracing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Mapping

from .models import (
    CorridorMember,
    Fibre,
    FibreEndpoint,
    RelationStatus,
    RouteStatus,
    Splice,
    TopologyDataset,
    _to_record,
)


@dataclass(frozen=True)
class PhysicalNode:
    node_code: str


@dataclass(frozen=True)
class PhysicalEdge:
    edge_id: str
    cable_code: str
    origin: str | None
    extremity: str | None
    ref_pm: str | None
    infrastructure_code: str | None
    geometry_wkb_hex: str | None


@dataclass(frozen=True)
class PhysicalGraph:
    nodes: tuple[PhysicalNode, ...]
    edges: tuple[PhysicalEdge, ...]


@dataclass(frozen=True)
class TraceMember:
    member_kind: str
    member_id: str
    object_code: str


@dataclass(frozen=True)
class TraceResult:
    status: RouteStatus
    members: tuple[TraceMember, ...]
    stop_reason: str | None = None
    issue_ids: tuple[str, ...] = ()

    def to_record(self) -> dict:
        return _to_record(self)


@dataclass(frozen=True)
class FibreGraph:
    dataset: TopologyDataset
    fibres_by_id: Mapping[str, Fibre]
    endpoints_by_id: Mapping[str, FibreEndpoint]
    endpoints_by_fibre: Mapping[str, tuple[FibreEndpoint, ...]]
    confirmed_splices_by_endpoint: Mapping[str, tuple[Splice, ...]]
    terminations_by_endpoint: Mapping[str, tuple[str, ...]]


def build_physical_graph(dataset: TopologyDataset) -> PhysicalGraph:
    nodes = {
        code
        for cable in dataset.cables
        for code in (cable.origin, cable.extremity)
        if code
    }
    edges = tuple(
        PhysicalEdge(
            edge_id=cable.cable_code,
            cable_code=cable.cable_code,
            origin=cable.origin,
            extremity=cable.extremity,
            ref_pm=cable.ref_pm,
            infrastructure_code=cable.infrastructure_code,
            geometry_wkb_hex=cable.geometry_wkb_hex,
        )
        for cable in sorted(dataset.cables, key=lambda item: item.cable_code)
    )
    return PhysicalGraph(
        nodes=tuple(PhysicalNode(code) for code in sorted(nodes)),
        edges=edges,
    )


def build_fibre_graph(dataset: TopologyDataset) -> FibreGraph:
    endpoints_by_fibre: dict[str, list[FibreEndpoint]] = {}
    for endpoint in dataset.endpoints:
        endpoints_by_fibre.setdefault(endpoint.fibre_id, []).append(endpoint)
    splice_map: dict[str, list[Splice]] = {}
    for splice in dataset.splices:
        if splice.status is not RelationStatus.CONFIRMED:
            continue
        splice_map.setdefault(splice.endpoint_a_id, []).append(splice)
        splice_map.setdefault(splice.endpoint_b_id, []).append(splice)
    termination_map: dict[str, list[str]] = {}
    for termination in dataset.terminations:
        if termination.status is RelationStatus.CONFIRMED:
            termination_map.setdefault(termination.endpoint_id, []).append(
                termination.termination_id
            )
    return FibreGraph(
        dataset=dataset,
        fibres_by_id={item.fibre_id: item for item in dataset.fibres},
        endpoints_by_id={item.endpoint_id: item for item in dataset.endpoints},
        endpoints_by_fibre={
            fibre_id: tuple(sorted(items, key=lambda item: item.endpoint_id))
            for fibre_id, items in endpoints_by_fibre.items()
        },
        confirmed_splices_by_endpoint={
            endpoint_id: tuple(sorted(items, key=lambda item: item.splice_id))
            for endpoint_id, items in splice_map.items()
        },
        terminations_by_endpoint={
            endpoint_id: tuple(sorted(items))
            for endpoint_id, items in termination_map.items()
        },
    )


def _endpoint_for_role(graph: FibreGraph, fibre_id: str, role: str) -> FibreEndpoint | None:
    direct = graph.endpoints_by_id.get(f"{fibre_id}:{role}")
    if direct:
        return direct
    expected = "ORIGIN" if role == "A" else "EXTREMITY"
    return next(
        (
            item
            for item in graph.endpoints_by_fibre.get(fibre_id, ())
            if item.end_role == expected
        ),
        None,
    )


def _other_endpoint(graph: FibreGraph, endpoint: FibreEndpoint) -> FibreEndpoint | None:
    return next(
        (
            item
            for item in graph.endpoints_by_fibre.get(endpoint.fibre_id, ())
            if item.endpoint_id != endpoint.endpoint_id
        ),
        None,
    )


def _other_side(splice: Splice, endpoint_id: str) -> str:
    return (
        splice.endpoint_b_id
        if splice.endpoint_a_id == endpoint_id
        else splice.endpoint_a_id
    )


def _terminal_node(node_code: str | None, direction: str) -> bool:
    upper = (node_code or "").upper()
    if direction == "DOWNSTREAM":
        return upper.startswith("PBO-")
    return bool(upper) and not upper.startswith(("PBO-", "BPE-"))


def _trace_one(
    graph: FibreGraph,
    fibre_id: str,
    direction: Literal["UPSTREAM", "DOWNSTREAM"],
    max_hops: int,
) -> TraceResult:
    if fibre_id not in graph.fibres_by_id:
        raise KeyError(fibre_id)
    entry_role, exit_role = ("A", "B") if direction == "DOWNSTREAM" else ("B", "A")
    entry = _endpoint_for_role(graph, fibre_id, entry_role)
    if entry is None:
        return TraceResult(RouteStatus.PARTIAL, (), "START_ENDPOINT_UNKNOWN")
    members: list[TraceMember] = []
    if entry.node_code:
        members.append(TraceMember("NODE", entry.node_code, entry.node_code))
    current_entry = entry
    visited_fibres: set[str] = set()
    visited_endpoints: set[str] = set()
    issue_ids: list[str] = []

    for _ in range(max_hops):
        current_fibre = current_entry.fibre_id
        if current_fibre in visited_fibres or current_entry.endpoint_id in visited_endpoints:
            return TraceResult(
                RouteStatus.CONFLICT,
                tuple(members),
                "CYCLE_DETECTED",
                tuple(issue_ids),
            )
        visited_fibres.add(current_fibre)
        visited_endpoints.add(current_entry.endpoint_id)
        fibre = graph.fibres_by_id[current_fibre]
        members.append(TraceMember("FIBRE", fibre.fibre_id, fibre.cable_code))
        current_exit = _other_endpoint(graph, current_entry)
        if current_exit is None:
            return TraceResult(
                RouteStatus.PARTIAL,
                tuple(members),
                "EXIT_ENDPOINT_UNKNOWN",
                tuple(issue_ids),
            )
        visited_endpoints.add(current_exit.endpoint_id)
        if current_exit.node_code:
            members.append(
                TraceMember("NODE", current_exit.node_code, current_exit.node_code)
            )

        if graph.terminations_by_endpoint.get(current_exit.endpoint_id):
            return TraceResult(
                RouteStatus.COMPLETE,
                tuple(members),
                None,
                tuple(issue_ids),
            )

        next_splices = graph.confirmed_splices_by_endpoint.get(
            current_exit.endpoint_id, ()
        )
        if len(next_splices) > 1:
            return TraceResult(
                RouteStatus.AMBIGUOUS,
                tuple(members),
                "MULTIPLE_CONFIRMED_NEXT_HOPS",
                tuple(item.splice_id for item in next_splices),
            )
        if not next_splices:
            complete = _terminal_node(current_exit.node_code, direction)
            return TraceResult(
                RouteStatus.COMPLETE if complete else RouteStatus.PARTIAL,
                tuple(members),
                None if complete else "NO_CONFIRMED_NEXT_HOP",
                tuple(issue_ids),
            )

        splice = next_splices[0]
        issue_ids.append(splice.splice_id)
        next_endpoint_id = _other_side(splice, current_exit.endpoint_id)
        next_entry = graph.endpoints_by_id.get(next_endpoint_id)
        if next_entry is None:
            return TraceResult(
                RouteStatus.PARTIAL,
                tuple(members),
                "SPLICE_ENDPOINT_UNKNOWN",
                tuple(issue_ids),
            )
        if next_entry.fibre_id in visited_fibres or next_entry.endpoint_id in visited_endpoints:
            return TraceResult(
                RouteStatus.CONFLICT,
                tuple(members),
                "CYCLE_DETECTED",
                tuple(issue_ids),
            )
        current_entry = next_entry

    return TraceResult(
        RouteStatus.CONFLICT,
        tuple(members),
        "MAX_HOPS_EXCEEDED",
        tuple(issue_ids),
    )


def _combine_traces(upstream: TraceResult, downstream: TraceResult) -> TraceResult:
    left = list(reversed(upstream.members))
    right = list(downstream.members)
    overlap = 0
    for size in range(min(len(left), len(right)), 0, -1):
        if left[-size:] == right[:size]:
            overlap = size
            break
    members = tuple(left + right[overlap:])
    priority = {
        RouteStatus.CONFLICT: 4,
        RouteStatus.AMBIGUOUS: 3,
        RouteStatus.PARTIAL: 2,
        RouteStatus.COMPLETE: 1,
    }
    status = max((upstream.status, downstream.status), key=priority.__getitem__)
    reasons = [item for item in (upstream.stop_reason, downstream.stop_reason) if item]
    return TraceResult(
        status=status,
        members=members,
        stop_reason=";".join(reasons) or None,
        issue_ids=tuple(dict.fromkeys(upstream.issue_ids + downstream.issue_ids)),
    )


def trace_fibre(
    graph: FibreGraph,
    fibre_id: str,
    *,
    direction: Literal["UPSTREAM", "DOWNSTREAM", "BOTH"] = "BOTH",
    max_hops: int = 512,
) -> TraceResult:
    normalized = direction.upper()
    if normalized not in {"UPSTREAM", "DOWNSTREAM", "BOTH"}:
        raise ValueError("direction must be UPSTREAM, DOWNSTREAM, or BOTH")
    if max_hops <= 0:
        raise ValueError("max_hops must be positive")
    if normalized == "UPSTREAM":
        return _trace_one(graph, fibre_id, "UPSTREAM", max_hops)
    if normalized == "DOWNSTREAM":
        return _trace_one(graph, fibre_id, "DOWNSTREAM", max_hops)
    return _combine_traces(
        _trace_one(graph, fibre_id, "UPSTREAM", max_hops),
        _trace_one(graph, fibre_id, "DOWNSTREAM", max_hops),
    )


def find_corridor_members(
    dataset: TopologyDataset, corridor_id: str
) -> tuple[CorridorMember, ...]:
    return tuple(
        sorted(
            (
                item
                for item in dataset.corridor_members
                if item.corridor_id == corridor_id
            ),
            key=lambda item: item.cable_code,
        )
    )
