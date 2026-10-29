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
from dataclasses import dataclass, field
from typing import Any

from pyproj import CRS, Transformer
from shapely import from_wkt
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
    route_policy: str = "REUSE_FIRST"
    cost_components: Mapping[str, Any] = field(default_factory=dict)
    diagnostics: tuple[Mapping[str, Any], ...] = ()
    boite_attachment: Mapping[str, Any] | None = None


def normalize_routing_options(options: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate operator inputs without inventing engineering thresholds.

    Forbidden polygons are supplied in the frozen input coordinate system;
    model-generated geometry remains prohibited by the AI intent guardrail.
    """
    if options is None:
        options = {}
    if not isinstance(options, Mapping):
        raise NetworkGraphError("INVALID_ROUTING_OPTIONS", "routing_options must be an object")
    allowed = {"route_policy", "max_free_span_m", "max_total_length_m", "forbidden_areas", "forbidden_crs"}
    if set(options) - allowed:
        raise NetworkGraphError("INVALID_ROUTING_OPTIONS", "unknown routing option", fields=sorted(set(options) - allowed))
    policy = options.get("route_policy", "REUSE_FIRST")
    policy = getattr(policy, "value", policy)
    if policy not in {"REUSE_FIRST", "SHORTEST_VALID", "MIN_NEW_BUILD", "BALANCED"}:
        raise NetworkGraphError("INVALID_ROUTE_POLICY", str(policy))
    result: dict[str, Any] = {"route_policy": policy}
    for key in ("max_free_span_m", "max_total_length_m"):
        value = options.get(key)
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise NetworkGraphError("INVALID_ROUTING_OPTIONS", f"{key} must be finite metres")
            if value < 0 or (key == "max_total_length_m" and value == 0):
                raise NetworkGraphError("INVALID_ROUTING_OPTIONS", f"invalid {key}")
            value = float(value)
        result[key] = value
    areas = options.get("forbidden_areas", [])
    if not isinstance(areas, Sequence) or isinstance(areas, (str, bytes)):
        raise NetworkGraphError("INVALID_ROUTING_OPTIONS", "forbidden_areas must be a list")
    normalized, seen = [], set()
    for item in areas:
        if not isinstance(item, Mapping) or set(item) != {"id", "wkt"}:
            raise NetworkGraphError("INVALID_ROUTING_OPTIONS", "each forbidden area requires id and wkt")
        identifier = item["id"]
        if not isinstance(identifier, str) or not identifier.strip() or identifier in seen:
            raise NetworkGraphError("INVALID_ROUTING_OPTIONS", "forbidden area IDs must be unique nonempty strings")
        try:
            geometry = from_wkt(item["wkt"])
            valid = geometry.geom_type in {"Polygon", "MultiPolygon"} and not geometry.is_empty and geometry.is_valid
        except Exception as exc:
            raise NetworkGraphError("INVALID_ROUTING_OPTIONS", "invalid forbidden area WKT") from exc
        if not valid:
            raise NetworkGraphError("INVALID_ROUTING_OPTIONS", "forbidden area must be a valid nonempty polygon")
        normalized.append({"id": identifier, "wkt": geometry.wkt})
        seen.add(identifier)
    crs = options.get("forbidden_crs")
    if crs is not None:
        try:
            crs = CRS.from_user_input(crs).to_string()
        except Exception as exc:
            raise NetworkGraphError("INVALID_ROUTING_OPTIONS", "invalid forbidden_crs") from exc
    result.update(forbidden_areas=sorted(normalized, key=lambda item: item["id"]), forbidden_crs=crs)
    return result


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
    handle = _text(row.get("HANDLE"))
    return tuple(sorted({
        value for value in (
            _text(row.get("CODE")), handle, f"HANDLE:{handle}" if handle else ""
        ) if value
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
        attachment_fallback_m: float = 0.0,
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
        self._attachment_fallback_m = float(attachment_fallback_m)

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
        # A BOITE without a source pole reference may only attach to a carrier
        # inside this drawing-scoped tolerance. Zero means "never infer".
        try:
            attachment_fallback_m = float(config.get("boite_attachment_fallback_m", 0.0))
        except (TypeError, ValueError) as exc:
            raise NetworkGraphError(
                "INVALID_CARRIER_PROFILE",
                "carrier.boite_attachment_fallback_m must be finite metres",
            ) from exc
        if not math.isfinite(attachment_fallback_m) or attachment_fallback_m < 0:
            raise NetworkGraphError(
                "INVALID_CARRIER_PROFILE",
                "carrier.boite_attachment_fallback_m must be finite metres",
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
            attachment_fallback_m=attachment_fallback_m,
        )

    def _boite_attachment(self, boite_id: str) -> dict[str, Any] | None:
        """Resolve the BOITE's support without inventing a mounted relation.

        An explicit source pole reference wins. Only when a drawing-scoped
        profile allows it, a BOITE whose own point lies on an authorized
        carrier may attach to the nearest support of that carrier; the method
        and distance are recorded so a reviewer can reject the inference.
        """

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
        if len(matches) == 1:
            support = next(iter(matches))
            return dict(method="SOURCE_POLE_REFERENCE", support_id=support, distance_m=0.0,
                        carrier_ids=list(self._node_carriers.get(support, ())))
        geometry = row.get("geometry")
        if geometry is None or geometry.is_empty or self._attachment_fallback_m <= 0:
            return None
        candidates: list[tuple[float, str, str, str]] = []
        for node, edges in self._adjacency.items():
            for edge in edges:
                distance = float(edge.geometry.distance(geometry))
                if distance <= self._attachment_fallback_m + 1e-9:
                    candidates.append((distance, edge.infrastructure_id, node, edge.target))
        if not candidates:
            return None
        distance, carrier_id, first, second = min(candidates)
        support = min((first, second), key=lambda node: float(self._nodes[node].distance(geometry)))
        return dict(method="INFERRED_NEAREST_CARRIER", support_id=support, distance_m=distance,
                    carrier_ids=[carrier_id])

    def _boite_support(self, boite_id: str) -> str | None:
        attachment = self._boite_attachment(boite_id)
        return None if attachment is None else str(attachment["support_id"])

    def _shortest_paths(
        self, source: str, forbidden: Sequence[BaseGeometry] = ()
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
                if any(edge.geometry.intersects(area) for area in forbidden):
                    continue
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

    def shortest_supported_route(
        self, boite_id: str, premise_id: str, *, routing_options: Mapping[str, Any] | None = None,
    ) -> SupportedRoute:
        """Route from an explicitly mounted BOITE to an IMB over recorded carriers."""
        options = normalize_routing_options(routing_options)
        policy = options["route_policy"]
        diagnostics: list[dict[str, Any]] = []

        def blocked(*reasons: str) -> SupportedRoute:
            return SupportedRoute(
                None, None, (), (), tuple(sorted(set(reasons))), self.working_crs,
                route_policy=policy, diagnostics=tuple(diagnostics),
            )

        if policy == "BALANCED":
            return blocked("ROUTE_POLICY_WEIGHTS")
        if self.working_crs is None:
            return blocked("CONFIRMED_OUTPUT_CRS")
        if boite_id not in self._rows["BOITE"] or premise_id not in self._rows["IMB"]:
            return blocked("ROUTE_ENDPOINT_OBJECTS")
        premise = _point_geometry(self._rows["IMB"][premise_id])
        if premise is None:
            return blocked("PREMISE_POINT_GEOMETRY")
        source_attachment = self._boite_attachment(boite_id)
        source_support = None if source_attachment is None else str(source_attachment["support_id"])
        if source_support is None:
            if self._blocking_inputs:
                return blocked(*self._blocking_inputs)
            blocker = (
                "SUPPORTED_CARRIER_PATH" if not self._nodes else "BOITE_SUPPORT_RELATION"
            )
            return blocked(blocker)
        diagnostics.append({"kind": "BOITE_ATTACHMENT", **source_attachment})

        forbidden = [(item["id"], from_wkt(item["wkt"])) for item in options["forbidden_areas"]]
        if forbidden:
            input_crs = confirmed_output_crs(self.package)
            if not options["forbidden_crs"] or input_crs != CRS.from_user_input(options["forbidden_crs"]):
                return blocked("FORBIDDEN_AREA_CRS")
            seen_edges = set()
            for edges in self._adjacency.values():
                for edge in edges:
                    key = (edge.infrastructure_id, *sorted((edge.source, edge.target)))
                    hits = [name for name, area in forbidden if edge.geometry.intersects(area)]
                    if hits and key not in seen_edges:
                        diagnostics.append({"kind": "CARRIER_EDGE", "source_object_id": edge.infrastructure_id,
                                            "support_ids": list(key[1:]), "status": "EXCLUDED",
                                            "reasons": ["FORBIDDEN_AREA"], "forbidden_area_ids": hits})
                        seen_edges.add(key)
        best, predecessor = self._shortest_paths(source_support, [area for _, area in forbidden])
        metric_premise = _metric_geometry(premise, self._transformer)
        ranked: list[tuple[tuple[Any, ...], str, float, float]] = []
        rejected: set[str] = set()
        for support_id, (network_length, signature) in sorted(best.items()):
            point = self._nodes[support_id]
            drop_length = float(
                _metric_geometry(point, self._transformer).distance(metric_premise)
            )
            total_length = network_length + drop_length
            reasons = []
            if options["max_free_span_m"] is not None and drop_length > options["max_free_span_m"] + 1e-9:
                reasons.append("MAX_FREE_SPAN")
            if options["max_total_length_m"] is not None and total_length > options["max_total_length_m"] + 1e-9:
                reasons.append("MAX_TOTAL_LENGTH")
            span = LineString([point, premise]) if not point.equals(premise) else point
            hits = [name for name, area in forbidden if span.intersects(area)]
            if hits:
                reasons.append("FORBIDDEN_AREA")
            diagnostics.append({"kind": "TERMINAL_SUPPORT", "support_id": support_id,
                                "existing_carrier_m": network_length, "free_span_m": drop_length,
                                "total_length_m": total_length, "status": "EXCLUDED" if reasons else "VALID_ALTERNATIVE",
                                "reasons": reasons, "forbidden_area_ids": hits})
            if reasons:
                rejected.update(reasons)
                continue
            # MIN_NEW_BUILD shares the evidenced free-span objective. No
            # monetary rate or multi-objective weight is inferred here.
            rank = (total_length, drop_length, support_id, signature) if policy == "SHORTEST_VALID" else (
                drop_length, total_length, support_id, signature)
            ranked.append((rank, support_id, drop_length, total_length))
        if not ranked:
            return blocked(*(rejected or set(self._blocking_inputs) or {"SUPPORTED_CARRIER_PATH"}))
        _rank, target_support, drop_length, total_length = min(ranked)
        for item in diagnostics:
            if item.get("support_id") == target_support:
                item["status"] = "SELECTED"
        steps = self._steps(source_support, target_support, predecessor)
        geometry = self._route_geometry(source_support, steps, premise)
        if geometry is None:
            return blocked("NONZERO_DROP_GEOMETRY")
        support_ids = [source_support, *(edge.target for edge in steps)]
        carrier_ids = [edge.infrastructure_id for edge in steps]
        if not carrier_ids:
            carrier_ids.extend(self._node_carriers.get(source_support, ()))
        source_ids = tuple(sorted({boite_id, premise_id, *support_ids, *carrier_ids}))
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
            route_policy=policy,
            cost_components={"existing_carrier_m": total_length - drop_length,
                             "free_span_m": drop_length, "total_length_m": total_length,
                             "cost_basis": "DISTANCE_METRES_NOT_MONETARY"},
            diagnostics=tuple(diagnostics),
            boite_attachment=source_attachment,
        )


__all__ = ["EvidenceNetworkGraph", "NetworkGraphError", "SupportedRoute", "normalize_routing_options"]
