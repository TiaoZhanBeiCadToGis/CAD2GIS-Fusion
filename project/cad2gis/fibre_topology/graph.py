"""Physical and fibre graph views with bounded, deterministic tracing."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal, Mapping

from pyproj import CRS
from shapely import from_wkb, normalize, set_precision, to_wkb, unary_union
from shapely.geometry import Point

from .models import (
    CorridorMember,
    CorridorSegment,
    CorridorSegmentMember,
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


def _linear_parts(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "LineString":
        yield geometry
        return
    if geometry.geom_type in {"MultiLineString", "GeometryCollection"}:
        for item in geometry.geoms:
            yield from _linear_parts(item)


def _stable_segment_id(geometry_wkb_hex: str, cable_codes: tuple[str, ...]) -> str:
    payload = "|".join((geometry_wkb_hex, *cable_codes))
    return f"corridor-segment:{sha256(payload.encode('utf-8')).hexdigest()[:24]}"


def _length_in_metres(geometry, crs_text: str | None) -> float:
    if not crs_text:
        return float(geometry.length)
    crs = CRS.from_user_input(crs_text)
    if crs.is_geographic:
        return float(abs(crs.get_geod().geometry_length(geometry)))
    axis = crs.axis_info[0] if crs.axis_info else None
    factor = axis.unit_conversion_factor if axis is not None else 1.0
    return float(geometry.length * factor)


def build_corridor_segments(
    dataset: TopologyDataset,
    *,
    minimum_length: float = 0.001,
    snap_tolerance: float = 0.0,
) -> tuple[tuple[CorridorSegment, ...], tuple[CorridorSegmentMember, ...]]:
    """Split cable geometry into local segments shared by at least two cables."""
    if minimum_length < 0:
        raise ValueError("minimum_length must be non-negative")
    if snap_tolerance < 0:
        raise ValueError("snap_tolerance must be non-negative")

    sources = []
    for cable in sorted(dataset.cables, key=lambda item: item.cable_code):
        if not cable.geometry_wkb_hex:
            continue
        geometry = from_wkb(bytes.fromhex(cable.geometry_wkb_hex))
        if geometry.is_empty or geometry.geom_type not in {"LineString", "MultiLineString"}:
            continue
        if snap_tolerance:
            geometry = set_precision(geometry, grid_size=snap_tolerance)
        sources.append((cable, geometry))
    if len(sources) < 2:
        return (), ()

    segments: list[CorridorSegment] = []
    members: list[CorridorSegmentMember] = []
    seen: set[str] = set()
    tolerance = max(1e-9, snap_tolerance)
    for part in _linear_parts(unary_union([geometry for _, geometry in sources])):
        covering = []
        for cable, geometry in sources:
            overlap_length = geometry.intersection(part).length
            if overlap_length >= part.length - tolerance:
                covering.append((cable, geometry))
        if len(covering) < 2:
            continue
        normalized_part = normalize(part)
        geometry_hex = to_wkb(normalized_part, hex=True, output_dimension=2)
        cable_codes = tuple(sorted(cable.cable_code for cable, _ in covering))
        segment_id = _stable_segment_id(geometry_hex, cable_codes)
        if segment_id in seen:
            continue
        infrastructure_codes = {
            cable.infrastructure_code for cable, _ in covering if cable.infrastructure_code
        }
        crs_values = {cable.geometry_crs for cable, _ in covering if cable.geometry_crs}
        segment_crs = next(iter(crs_values)) if len(crs_values) == 1 else None
        length_m = _length_in_metres(part, segment_crs)
        if length_m < minimum_length:
            continue
        seen.add(segment_id)
        derivation = (
            "INFRASTRUCTURE_EXACT"
            if len(infrastructure_codes) == 1
            and all(cable.infrastructure_code for cable, _ in covering)
            else "GEOMETRY_OVERLAP"
        )
        segments.append(
            CorridorSegment(
                segment_id=segment_id,
                geometry_wkb_hex=geometry_hex,
                length_m=length_m,
                derivation=derivation,
                status=RelationStatus.CONFIRMED,
            )
        )
        start = Point(normalized_part.coords[0])
        end = Point(normalized_part.coords[-1])
        for cable, geometry in covering:
            start_measure = float(geometry.project(start, normalized=True))
            end_measure = float(geometry.project(end, normalized=True))
            members.append(
                CorridorSegmentMember(
                    segment_id=segment_id,
                    cable_code=cable.cable_code,
                    start_measure=start_measure,
                    end_measure=end_measure,
                    direction="FORWARD" if end_measure >= start_measure else "REVERSE",
                    source_feature_id=cable.source_feature_id,
                )
            )
    return (
        tuple(sorted(segments, key=lambda item: item.segment_id)),
        tuple(sorted(members, key=lambda item: (item.segment_id, item.cable_code))),
    )
