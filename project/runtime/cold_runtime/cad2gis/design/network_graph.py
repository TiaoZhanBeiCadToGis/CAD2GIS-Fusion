"""Evidence-bound carrier graph for post-conversion assisted design.

Only profile-authorized ``INFRASTRUCTURE`` objects and explicit PTECH
references become graph edges.  Geometric proximity or crossing alone never
creates a source relation.
"""

from __future__ import annotations

import heapq
import json
import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from pyproj import CRS, Transformer
from shapely.geometry import LineString, Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import substring, transform

from .crs_evidence import confirmed_output_crs
from .input_package import DesignInputPackage


class NetworkGraphError(ValueError):
    """Invalid fact or profile input for evidence-bound routing."""

    def __init__(self, code: str, message: str = "", **context: Any) -> None:
        self.code = code
        self.message = message or code
        self.context = dict(context)
        super().__init__(f"{code}: {self.message}")


@dataclass(frozen=True)
class SupportedRoute:
    """One deterministic candidate route, or explicit blocking inputs."""

    geometry: BaseGeometry | None
    length_m: float | None
    source_object_ids: tuple[str, ...]
    support_ids: tuple[str, ...]
    blocking_inputs: tuple[str, ...] = ()
    working_crs: str | None = None
    segment_sources: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class _CarrierEdge:
    source: str
    target: str
    infrastructure_id: str
    geometry: LineString
    length_m: float


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if value != value:
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _upper(value: Any) -> str:
    return _text(value).upper().replace(" ", "_").replace("-", "_")


def _string_list(value: Any, *, field: str) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise NetworkGraphError("INVALID_CARRIER_PROFILE", f"{field} must be a list")
    result = tuple(_text(item) for item in value)
    if any(not item for item in result) or len(result) != len(set(result)):
        raise NetworkGraphError(
            "INVALID_CARRIER_PROFILE", f"{field} contains empty or duplicate values"
        )
    return result


def _references(value: Any) -> tuple[str, ...]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return tuple(sorted({_text(item) for item in value if _text(item)}))
    text = _text(value)
    if not text:
        return ()
    if text.startswith("["):
        try:
            decoded = json.loads(text)
        except json.JSONDecodeError:
            decoded = None
        if isinstance(decoded, list):
            return tuple(sorted({_text(item) for item in decoded if _text(item)}))
    if re.search(r"[;,|]", text):
        return tuple(sorted({item.strip() for item in re.split(r"[;,|]", text) if item.strip()}))
    return (text,)


def _fact_id(layer: str, row: Mapping[str, Any]) -> str:
    identity = _text(row.get("CODE")) or _text(row.get("HANDLE"))
    if not identity:
        raise NetworkGraphError(
            "FACT_ID_MISSING", f"{layer} object has neither CODE nor HANDLE", layer=layer
        )
    return f"{layer}:{identity}"


def _aliases(row: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(sorted({
        value for value in (_text(row.get("CODE")), _text(row.get("HANDLE"))) if value
    }))


def _rows(package: DesignInputPackage, layer: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for _, feature in package.layers[layer].iterrows():
        row = feature.to_dict()
        object_id = _fact_id(layer, row)
        if object_id in result:
            raise NetworkGraphError(
                "FACT_ID_AMBIGUOUS", "fact identity is duplicated", object_id=object_id
            )
        result[object_id] = row
    return result


def _alias_index(rows: Mapping[str, Mapping[str, Any]]) -> dict[str, tuple[str, ...]]:
    pending: defaultdict[str, list[str]] = defaultdict(list)
    for object_id, row in rows.items():
        for alias in _aliases(row):
            pending[alias].append(object_id)
    return {alias: tuple(sorted(ids)) for alias, ids in pending.items()}


def _field_evidence_state(
    row: Mapping[str, Any], fields: Sequence[str], accepted: frozenset[str]
) -> str:
    observed = {
        _upper(row.get(field))
        for field in fields
        if _text(row.get(field))
    }
    if not observed:
        return "MISSING"
    if len(observed) != 1:
        return "CONFLICT"
    return "MATCH" if next(iter(observed)) in accepted else "NOT_ACCEPTED"


def _point_geometry(row: Mapping[str, Any]) -> Point | None:
    geometry = row.get("geometry")
    if isinstance(geometry, Point) and not geometry.is_empty and geometry.is_valid:
        return geometry
    return None


def _line_geometry(row: Mapping[str, Any]) -> LineString | None:
    geometry = row.get("geometry")
    if (
        isinstance(geometry, LineString)
        and not geometry.is_empty
        and geometry.is_valid
        and geometry.length > 0
    ):
        return geometry
    return None


def _data_center(package: DesignInputPackage) -> Point | None:
    bounds: list[tuple[float, float, float, float]] = []
    for frame in package.layers.values():
        if frame.empty:
            continue
        values = tuple(float(item) for item in frame.total_bounds)
        if len(values) == 4 and all(math.isfinite(item) for item in values):
            bounds.append(values)
    if not bounds:
        return None
    return Point(
        (min(item[0] for item in bounds) + max(item[2] for item in bounds)) / 2.0,
        (min(item[1] for item in bounds) + max(item[3] for item in bounds)) / 2.0,
    )


def _metric_context(
    package: DesignInputPackage,
) -> tuple[str | None, Transformer | None]:
    source_crs = confirmed_output_crs(package)
    if source_crs is None:
        return None, None
    axes = source_crs.axis_info
    if source_crs.is_projected and axes and all(
        axis.unit_name.lower() in {"metre", "meter"}
        and math.isclose(float(axis.unit_conversion_factor), 1.0)
        for axis in axes[:2]
    ):
        epsg = source_crs.to_epsg()
        return (f"EPSG:{epsg}" if epsg else source_crs.to_string()), None

    center = _data_center(package)
    if center is None:
        return None, None
    try:
        to_geographic = Transformer.from_crs(source_crs, CRS.from_epsg(4326), always_xy=True)
        longitude, latitude = to_geographic.transform(center.x, center.y)
    except Exception:
        return None, None
    if not (-180.0 <= longitude <= 180.0 and -80.0 <= latitude <= 84.0):
        return None, None
    zone = min(60, max(1, int((longitude + 180.0) // 6.0) + 1))
    epsg = (32600 if latitude >= 0.0 else 32700) + zone
    working = CRS.from_epsg(epsg)
    return f"EPSG:{epsg}", Transformer.from_crs(source_crs, working, always_xy=True)


def _metric_geometry(geometry: BaseGeometry, transformer: Transformer | None) -> BaseGeometry:
    return geometry if transformer is None else transform(transformer.transform, geometry)


class EvidenceNetworkGraph:
    """Deterministic graph assembled from explicit carrier/support evidence."""

    def __init__(
        self,
        *,
        package: DesignInputPackage,
        profile: Mapping[str, Any],
        rows: Mapping[str, Mapping[str, dict[str, Any]]],
        nodes: Mapping[str, Point],
        node_carriers: Mapping[str, tuple[str, ...]],
        adjacency: Mapping[str, tuple[_CarrierEdge, ...]],
        working_crs: str | None,
        transformer: Transformer | None,
        blocking_inputs: Sequence[str] = (),
    ) -> None:
        self.package = package
        self.profile = dict(profile)
        self._rows = {layer: dict(values) for layer, values in rows.items()}
        self._nodes = dict(nodes)
        self._node_carriers = dict(node_carriers)
        self._adjacency = dict(adjacency)
        self.working_crs = working_crs
        self._transformer = transformer
        self._blocking_inputs = tuple(sorted(set(blocking_inputs)))

    @classmethod
    def from_input(
        cls, package: DesignInputPackage, profile: Mapping[str, Any]
    ) -> "EvidenceNetworkGraph":
        if not isinstance(package, DesignInputPackage):
            raise TypeError("package must be a DesignInputPackage")
        if not isinstance(profile, Mapping) or not isinstance(profile.get("carrier"), Mapping):
            raise NetworkGraphError(
                "INVALID_CARRIER_PROFILE", "profile.carrier must be a mapping"
            )
        config = profile["carrier"]
        keys = (
            "allowed_types",
            "allowed_source_subtypes",
            "type_fields",
            "source_subtype_fields",
            "topology_status_fields",
            "accepted_topology_statuses",
            "semantic_status_fields",
            "accepted_semantic_statuses",
            "ptech_status_fields",
            "accepted_ptech_statuses",
            "ptech_infrastructure_reference_fields",
            "infrastructure_endpoint_fields",
            "boite_support_reference_fields",
        )
        values = {key: _string_list(config.get(key, []), field=f"carrier.{key}") for key in keys}
        if not isinstance(config.get("require_source_subtype", False), bool):
            raise NetworkGraphError(
                "INVALID_CARRIER_PROFILE", "carrier.require_source_subtype must be boolean"
            )
        if not isinstance(config.get("require_topology_evidence", True), bool):
            raise NetworkGraphError(
                "INVALID_CARRIER_PROFILE", "carrier.require_topology_evidence must be boolean"
            )
        if not isinstance(config.get("allow_geometry_fallback", False), bool):
            raise NetworkGraphError(
                "INVALID_CARRIER_PROFILE", "carrier.allow_geometry_fallback must be boolean"
            )

        rows = {
            layer: _rows(package, layer)
            for layer in ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE")
        }
        ptech_aliases = _alias_index(rows["PTECH"])
        allowed_types = frozenset(_upper(item) for item in values["allowed_types"])
        allowed_subtypes = frozenset(
            _upper(item) for item in values["allowed_source_subtypes"]
        )
        accepted_topology = frozenset(
            _upper(item) for item in values["accepted_topology_statuses"]
        )
        accepted_semantic = frozenset(
            _upper(item) for item in values["accepted_semantic_statuses"]
        )
        accepted_ptech = frozenset(
            _upper(item) for item in values["accepted_ptech_statuses"]
        )

        eligible_ptech: set[str] = set()
        blocking_inputs: set[str] = set()
        for object_id, row in rows["PTECH"].items():
            if _point_geometry(row) is None:
                continue
            if accepted_ptech:
                state = _field_evidence_state(
                    row, values["ptech_status_fields"], accepted_ptech
                )
                if state == "CONFLICT":
                    blocking_inputs.add("CONFLICTING_CARRIER_EVIDENCE")
                if state != "MATCH":
                    continue
            eligible_ptech.add(object_id)

        eligible_infrastructure: dict[str, dict[str, Any]] = {}
        for object_id, row in rows["INFRASTRUCTURE"].items():
            if _line_geometry(row) is None or not (allowed_types or allowed_subtypes):
                continue
            type_state = _field_evidence_state(
                row, values["type_fields"], allowed_types
            )
            subtype_state = _field_evidence_state(
                row, values["source_subtype_fields"], allowed_subtypes
            )
            topology_state = _field_evidence_state(
                row, values["topology_status_fields"], accepted_topology
            )
            semantic_state = _field_evidence_state(
                row, values["semantic_status_fields"], accepted_semantic
            )
            if "CONFLICT" in {
                type_state, subtype_state, topology_state, semantic_state
            }:
                blocking_inputs.add("CONFLICTING_CARRIER_EVIDENCE")
                continue
            if allowed_types and type_state != "MATCH":
                continue
            if (
                config.get("require_source_subtype") or not allowed_types
            ) and subtype_state != "MATCH":
                continue
            if config.get("require_topology_evidence") and (
                not accepted_topology
                or topology_state != "MATCH"
            ):
                continue
            if accepted_semantic and semantic_state != "MATCH":
                continue
            eligible_infrastructure[object_id] = row

        infrastructure_aliases = _alias_index(eligible_infrastructure)
        associations: defaultdict[str, set[str]] = defaultdict(set)
        for infrastructure_id, row in eligible_infrastructure.items():
            for field in values["infrastructure_endpoint_fields"]:
                for reference in _references(row.get(field)):
                    matches = ptech_aliases.get(reference, ())
                    if len(matches) == 1 and matches[0] in eligible_ptech:
                        associations[infrastructure_id].add(matches[0])
        for ptech_id in sorted(eligible_ptech):
            row = rows["PTECH"][ptech_id]
            for field in values["ptech_infrastructure_reference_fields"]:
                for reference in _references(row.get(field)):
                    matches = infrastructure_aliases.get(reference, ())
                    if len(matches) == 1:
                        associations[matches[0]].add(ptech_id)

        working_crs, transformer = _metric_context(package)
        nodes: dict[str, Point] = {}
        node_carriers: defaultdict[str, set[str]] = defaultdict(set)
        adjacency: defaultdict[str, list[_CarrierEdge]] = defaultdict(list)
        for infrastructure_id in sorted(eligible_infrastructure):
            line = _line_geometry(eligible_infrastructure[infrastructure_id])
            if line is None:
                continue
            positioned: list[tuple[float, str, Point]] = []
            for ptech_id in sorted(associations[infrastructure_id]):
                point = _point_geometry(rows["PTECH"][ptech_id])
                if point is None or not line.covers(point):
                    continue
                positioned.append((float(line.project(point)), ptech_id, point))
                nodes[ptech_id] = point
                node_carriers[ptech_id].add(infrastructure_id)
            positioned.sort(key=lambda item: (item[0], item[1]))
            for left, right in zip(positioned, positioned[1:]):
                if right[0] <= left[0]:
                    continue
                segment = substring(line, left[0], right[0])
                if not isinstance(segment, LineString) or segment.length <= 0:
                    continue
                metric_segment = _metric_geometry(segment, transformer)
                length_m = float(metric_segment.length)
                if not math.isfinite(length_m) or length_m <= 0:
                    continue
                forward = _CarrierEdge(
                    left[1], right[1], infrastructure_id, segment, length_m
                )
                reverse = _CarrierEdge(
                    right[1], left[1], infrastructure_id, segment, length_m
                )
                adjacency[left[1]].append(forward)
                adjacency[right[1]].append(reverse)

        normalized_adjacency = {
            node: tuple(sorted(edges, key=lambda item: (item.target, item.infrastructure_id)))
            for node, edges in adjacency.items()
        }
        return cls(
            package=package,
            profile=profile,
            rows=rows,
            nodes=nodes,
            node_carriers={
                node: tuple(sorted(carriers)) for node, carriers in node_carriers.items()
            },
            adjacency=normalized_adjacency,
            working_crs=working_crs,
            transformer=transformer,
            blocking_inputs=blocking_inputs,
        )

    def _boite_support(self, boite_id: str) -> str | None:
        row = self._rows["BOITE"].get(boite_id)
        if row is None:
            return None
        config = self.profile["carrier"]
        fields = _string_list(
            config.get("boite_support_reference_fields", []),
            field="carrier.boite_support_reference_fields",
        )
        ptech_aliases = _alias_index(self._rows["PTECH"])
        matches: set[str] = set()
        for field in fields:
            for reference in _references(row.get(field)):
                candidates = ptech_aliases.get(reference, ())
                if len(candidates) == 1 and candidates[0] in self._nodes:
                    matches.add(candidates[0])
        return next(iter(matches)) if len(matches) == 1 else None

    def _shortest_paths(
        self, source: str
    ) -> tuple[
        dict[str, tuple[float, tuple[str, ...]]],
        dict[str, tuple[str, _CarrierEdge]],
    ]:
        best: dict[str, tuple[float, tuple[str, ...]]] = {source: (0.0, ())}
        predecessor: dict[str, tuple[str, _CarrierEdge]] = {}
        pending: list[tuple[float, tuple[str, ...], str]] = [(0.0, (), source)]
        while pending:
            distance, signature, node = heapq.heappop(pending)
            if best.get(node) != (distance, signature):
                continue
            for edge in self._adjacency.get(node, ()):
                next_signature = (*signature, f"{edge.infrastructure_id}>{edge.target}")
                candidate = (distance + edge.length_m, next_signature)
                if edge.target not in best or candidate < best[edge.target]:
                    best[edge.target] = candidate
                    predecessor[edge.target] = (node, edge)
                    heapq.heappush(pending, (*candidate, edge.target))
        return best, predecessor

    @staticmethod
    def _steps(
        source: str, target: str, predecessor: Mapping[str, tuple[str, _CarrierEdge]]
    ) -> list[_CarrierEdge]:
        reversed_steps: list[_CarrierEdge] = []
        current = target
        while current != source:
            previous = predecessor.get(current)
            if previous is None:
                return []
            current, edge = previous
            reversed_steps.append(edge)
        return list(reversed(reversed_steps))

    def _route_geometry(
        self, source: str, steps: Sequence[_CarrierEdge], premise: Point
    ) -> LineString | None:
        coordinates: list[tuple[float, ...]] = []
        current = source
        for edge in steps:
            raw = list(edge.geometry.coords)
            source_point = self._nodes[current]
            if Point(raw[-1]).equals(source_point) and not Point(raw[0]).equals(source_point):
                raw.reverse()
            if not Point(raw[0]).equals(source_point):
                return None
            for coordinate in raw:
                normalized = tuple(float(item) for item in coordinate)
                if not coordinates or coordinates[-1] != normalized:
                    coordinates.append(normalized)
            current = edge.target
        if not coordinates:
            coordinates.append(tuple(float(item) for item in self._nodes[source].coords[0]))
        premise_coordinate = tuple(float(item) for item in premise.coords[0])
        if coordinates[-1] != premise_coordinate:
            coordinates.append(premise_coordinate)
        if len(coordinates) < 2:
            return None
        geometry = LineString(coordinates)
        return geometry if geometry.is_valid and geometry.length > 0 else None

    def shortest_supported_route(self, boite_id: str, premise_id: str) -> SupportedRoute:
        """Route from an explicitly mounted BOITE to an IMB over recorded carriers."""

        if self.working_crs is None:
            return SupportedRoute(
                None, None, (), (), ("CONFIRMED_OUTPUT_CRS",), None, ()
            )
        if boite_id not in self._rows["BOITE"] or premise_id not in self._rows["IMB"]:
            return SupportedRoute(
                None, None, (), (), ("ROUTE_ENDPOINT_OBJECTS",), self.working_crs, ()
            )
        premise = _point_geometry(self._rows["IMB"][premise_id])
        if premise is None:
            return SupportedRoute(
                None, None, (), (), ("PREMISE_POINT_GEOMETRY",), self.working_crs, ()
            )
        source_support = self._boite_support(boite_id)
        if source_support is None:
            if self._blocking_inputs:
                return SupportedRoute(
                    None,
                    None,
                    (),
                    (),
                    self._blocking_inputs,
                    self.working_crs,
                    (),
                )
            blocker = (
                "SUPPORTED_CARRIER_PATH" if not self._nodes else "BOITE_SUPPORT_RELATION"
            )
            return SupportedRoute(
                None, None, (), (), (blocker,), self.working_crs, ()
            )

        route = self.route_from_support(source_support, premise_id)
        return replace(route, source_object_ids=tuple(sorted({boite_id, *route.source_object_ids})))

    def mounted_support(self, boite_id: str) -> str | None:
        """Return the unique eligible, explicitly referenced mount, never a nearest point."""
        return self._boite_support(boite_id)

    def route_between_supports(self, source: str, target: str) -> SupportedRoute:
        """An all-carrier proposed feeder between two already qualified supports."""
        if self.working_crs is None or source not in self._nodes or target not in self._nodes:
            return SupportedRoute(None, None, (), (), ('QUALIFIED_SUPPORT_ENDPOINTS',), self.working_crs)
        best, predecessor = self._shortest_paths(source)
        if target not in best or source == target:
            return SupportedRoute(None, None, (), (), ('NONZERO_CONNECTED_FEEDER',), self.working_crs)
        steps = self._steps(source, target, predecessor)
        geometry = self._route_geometry(source, steps, self._nodes[target])
        if geometry is None:
            return SupportedRoute(None, None, (), (), ('FEEDER_GEOMETRY',), self.working_crs)
        supports = (source, *(edge.target for edge in steps))
        segments = tuple({'segment_kind': 'EXISTING_CARRIER',
            'source_object_id': edge.infrastructure_id, 'from_support': edge.source,
            'to_support': edge.target, 'length_m': edge.length_m} for edge in steps)
        return SupportedRoute(geometry, best[target][0],
            tuple(sorted({*supports, *(edge.infrastructure_id for edge in steps)})),
            supports, (), self.working_crs, segments)

    def route_from_support(self, source_support: str, premise_id: str) -> SupportedRoute:
        """Propose a drop from a qualified support without manufacturing a source BOITE."""
        if self.working_crs is None or source_support not in self._nodes:
            return SupportedRoute(None, None, (), (), ('QUALIFIED_SUPPORT_ENDPOINTS',), self.working_crs)
        row = self._rows['IMB'].get(premise_id)
        premise = _point_geometry(row) if row is not None else None
        if premise is None:
            return SupportedRoute(None, None, (), (), ('PREMISE_POINT_GEOMETRY',), self.working_crs)
        best, predecessor = self._shortest_paths(source_support)
        metric_premise = _metric_geometry(premise, self._transformer)
        ranked: list[tuple[float, float, str, tuple[str, ...]]] = []
        for support_id, (network_length, signature) in best.items():
            point = self._nodes[support_id]
            drop_length = float(
                _metric_geometry(point, self._transformer).distance(metric_premise)
            )
            ranked.append(
                (drop_length, network_length + drop_length, support_id, signature)
            )
        if not ranked:
            blockers = self._blocking_inputs or ("SUPPORTED_CARRIER_PATH",)
            return SupportedRoute(
                None, None, (), (), blockers, self.working_crs, ()
            )
        drop_length, total_length, target_support, _signature = min(ranked)
        steps = self._steps(source_support, target_support, predecessor)
        geometry = self._route_geometry(source_support, steps, premise)
        if geometry is None:
            return SupportedRoute(
                None, None, (), (), ("NONZERO_DROP_GEOMETRY",), self.working_crs, ()
            )
        support_ids = [source_support, *(edge.target for edge in steps)]
        carrier_ids = [edge.infrastructure_id for edge in steps]
        if not carrier_ids:
            carrier_ids.extend(self._node_carriers.get(source_support, ()))
        source_ids = tuple(sorted({premise_id, *support_ids, *carrier_ids}))
        segment_sources = tuple(
            {
                "segment_kind": "EXISTING_CARRIER",
                "source_object_id": edge.infrastructure_id,
                "from_support": edge.source,
                "to_support": edge.target,
                "length_m": edge.length_m,
            }
            for edge in steps
        ) + ({
            "segment_kind": "PROPOSED_PREMISE_SPAN",
            "source_object_id": target_support,
            "from_support": target_support,
            "to_premise": premise_id,
            "length_m": drop_length,
        },)
        return SupportedRoute(
            geometry=geometry,
            length_m=total_length,
            source_object_ids=source_ids,
            support_ids=tuple(support_ids),
            blocking_inputs=(),
            working_crs=self.working_crs,
            segment_sources=segment_sources,
        )


__all__ = ["EvidenceNetworkGraph", "NetworkGraphError", "SupportedRoute"]
