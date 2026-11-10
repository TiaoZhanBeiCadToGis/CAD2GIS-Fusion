"""Evidence-bounded assembly and finalisation for multi-root cable drawings."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from shapely.geometry import LineString, MultiPoint, Point
from shapely import wkt
from shapely.errors import GEOSException
from shapely.ops import split, unary_union

from .field_evidence import FieldEvidence, attach_field_evidence, evidence_for
from .delivery_overrides import profile_source_conflict
from .models import GISFeature


NON_OPTICAL_TOPOLOGY_ROLES = {
    "NON_ROUTING_SUPPORT", "NON_OPTICAL_SUPPORT", "NON_OPTICAL_ROUTE",
}
NON_OPTICAL_CABLE_TYPES = {
    "SLING_WIRE", "DROP_DUCT", "FEEDER_CABLE_ROUTE",
}
DEVICE_STANDARD_CODES = {"4101011", "4102011", "4103011", "4105011"}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _props(feature: GISFeature) -> Dict[str, Any]:
    if not isinstance(feature.fixed_props, dict):
        feature.fixed_props = {}
    return feature.fixed_props


def _source_handle(feature: GISFeature) -> str:
    return _text(_props(feature).get("SOURCE_HANDLE") or feature.handle)


def _attach(
    feature: GISFeature, field_name: str, value: Any, *, level: str,
    source_type: str, rule_id: str, refs: Iterable[str], scope: str = "OBJECT",
) -> None:
    existing = evidence_for(feature, field_name)
    if existing and existing.value == value and existing.evidence_level in {"SOURCE_STRICT", "HUMAN_CONFIRMED"}:
        return
    attach_field_evidence(feature, FieldEvidence(
        field=field_name, value=value, evidence_level=level,
        source_type=source_type, rule_id=rule_id,
        source_refs=tuple(_text(item) for item in refs if _text(item)),
        confidence=1.0, scope=scope,
    ))


def is_optical_cable(feature: GISFeature) -> bool:
    if str(feature.standard_code) != "4203011":
        return False
    props = _props(feature)
    role = _text(props.get("TOPOLOGY_ROLE")).upper()
    cable_type = _text(
        props.get("TYPE_CABLE") or props.get("SOURCE_SUBTYPE") or props.get("TYPE")
    ).upper().replace(" ", "_")
    return (
        role not in NON_OPTICAL_TOPOLOGY_ROLES
        and cable_type not in NON_OPTICAL_CABLE_TYPES
    )


def _line_parts(geometry) -> List[LineString]:
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "LineString":
        return [geometry]
    if geometry.geom_type == "MultiLineString":
        return [part for part in geometry.geoms if not part.is_empty]
    if geometry.geom_type == "GeometryCollection":
        return [
            part for item in geometry.geoms for part in _line_parts(item)
        ]
    return []


def _node_key(point: Point, tolerance: float) -> Tuple[int, int]:
    scale = max(float(tolerance), 1e-9)
    return (
        int(round(float(point.x) / scale)),
        int(round(float(point.y) / scale)),
    )


def _device_at_node(
    point: Point,
    devices: Iterable[GISFeature],
    tolerance: float,
) -> Tuple[Optional[GISFeature], bool]:
    priorities = {"4102011": 0, "4103011": 1, "4105011": 1, "4101011": 2}
    candidates = [
        (priorities.get(str(item.standard_code), 9), _source_handle(item), item)
        for item in devices
        if item.geometry is not None
        and not item.geometry.is_empty
        and float(point.distance(item.geometry)) <= tolerance
    ]
    if not candidates:
        return None, False
    best_priority = min(item[0] for item in candidates)
    best = sorted(
        (item for item in candidates if item[0] == best_priority),
        key=lambda item: item[1],
    )
    if len(best) != 1:
        return None, True
    return best[0][2], False


def _split_at_devices(
    lines: Iterable[LineString],
    devices: Iterable[GISFeature],
    tolerance: float,
) -> List[LineString]:
    result: List[LineString] = []
    device_points = [
        item.geometry for item in devices
        if item.geometry is not None and item.geometry.geom_type == "Point"
    ]
    for line in lines:
        projected = []
        for device_point in device_points:
            if float(line.distance(device_point)) > tolerance:
                continue
            distance = float(line.project(device_point))
            if distance <= 1e-9 or distance >= float(line.length) - 1e-9:
                continue
            projected.append(line.interpolate(distance))
        if not projected:
            result.append(line)
            continue
        unique = {}
        for point in projected:
            unique[_node_key(point, tolerance)] = point
        pieces = split(line, MultiPoint(list(unique.values())))
        result.extend(
            part for part in pieces.geoms
            if part.geom_type == "LineString" and float(part.length) > 1e-9
        )
    return result


def _source_features_for_segment(
    segment: LineString,
    sources: Iterable[GISFeature],
    tolerance: float,
) -> List[GISFeature]:
    matches = []
    allowed_outside = max(float(tolerance), float(segment.length) * 1e-6)
    for source in sources:
        geometry = source.geometry
        if geometry is None or geometry.is_empty:
            continue
        if float(segment.distance(geometry)) > tolerance:
            continue
        outside = segment.difference(geometry.buffer(tolerance)).length
        if float(outside) <= allowed_outside:
            matches.append(source)
    return sorted(matches, key=_source_handle)


def _path_geometry(
    start_node,
    edge_indices: List[int],
    edges: List[Dict[str, Any]],
) -> LineString:
    coordinates = []
    current = start_node
    for edge_index in edge_indices:
        edge = edges[edge_index]
        if edge["a"] == current:
            part = list(edge["geometry"].coords)
            current = edge["b"]
        else:
            part = list(reversed(edge["geometry"].coords))
            current = edge["a"]
        coordinates.extend(part if not coordinates else part[1:])
    return LineString(coordinates)


def _assembled_feature(
    geometry: LineString,
    source_features: List[GISFeature],
    endpoint_a: Optional[GISFeature],
    endpoint_b: Optional[GISFeature],
    *,
    review_reason: str = "",
) -> GISFeature:
    base = source_features[0]
    handles = sorted({_source_handle(item) for item in source_features})
    wkts = [
        item.geometry.wkt for item in source_features
        if item.geometry is not None and not item.geometry.is_empty
    ]
    capacities = sorted({
        _props(item).get("CAPACITE") for item in source_features
        if _props(item).get("CAPACITE") not in (None, "")
    })
    explicit_codes = sorted({
        _text(_props(item).get("CODE"))
        for item in source_features
        if _text(_props(item).get("CODE"))
        and _text(_props(item).get("CODE_STATUS")).upper()
        != "UNCONFIRMED_CANDIDATE"
        and _text(_props(item).get("CODE_SOURCE")).upper()
        not in {"ASSISTED_STABLE_KEY", "UNAVAILABLE"}
    })
    source_names = sorted({
        _text(_props(item).get("NOM")) for item in source_features
        if _text(_props(item).get("NOM"))
    })
    digest = hashlib.sha1(
        ("|".join(handles) + "|" + geometry.wkt).encode("utf-8")
    ).hexdigest()[:16].upper()
    props = dict(_props(base))
    for field in (
        "CODE", "NOM", "ORIGINE", "EXTREMITE", "TYPE_CABLE",
        "CODE_CANDIDATE", "CODE_STATUS", "CODE_SOURCE",
    ):
        props.pop(field, None)
    props["SOURCE_CABLE_HANDLES"] = json.dumps(handles, ensure_ascii=False)
    props["SOURCE_CABLE_WKTS"] = json.dumps(wkts, ensure_ascii=False)
    props["ASSEMBLY_RULE_ID"] = "DEVICE_TO_DEVICE_PATH_V1"
    if len(explicit_codes) == 1:
        props["SOURCE_EXPLICIT_CABLE_CODE"] = explicit_codes[0]
    elif explicit_codes:
        props["CONFLICTING_SOURCE_CABLE_CODES"] = json.dumps(explicit_codes)
    if len(source_names) == 1:
        props["NOM"] = source_names[0]
    elif source_names:
        props["SOURCE_CABLE_NAMES"] = json.dumps(source_names, ensure_ascii=False)
    if endpoint_a is not None:
        props["ENDPOINT_A_HANDLE"] = _source_handle(endpoint_a)
    if endpoint_b is not None:
        props["ENDPOINT_B_HANDLE"] = _source_handle(endpoint_b)
    if len(capacities) == 1:
        props["CAPACITE"] = capacities[0]
    elif capacities:
        props.pop("CAPACITE", None)
        props["SOURCE_CAPACITIES"] = json.dumps(capacities)
    if review_reason:
        props["DATA_ROLE"] = "REVIEW"
        props["REVIEW_REASON"] = review_reason
    return replace(
        base,
        handle=f"CABLE-ASM-{digest}",
        instance_id=None,
        layer="CABLE_ASSEMBLY_REVIEW" if review_reason else "CABLE",
        feature_type="CABLE_ASSEMBLY_REVIEW" if review_reason else "CABLE",
        geometry=geometry,
        fixed_props=props,
    )


def _ordered_branch_links(
    sources: List[GISFeature],
    devices: List[GISFeature],
    tolerance: float,
) -> Tuple[List[GISFeature], List[GISFeature], set[int], Dict[str, int]]:
    """Assemble complete source-handle branches from explicit ordered nodes.

    This fallback is deliberately evidence-gated. It is used only when every
    device in a source-handle/tree/branch group has a unique positive sequence
    index and the matching SITE root is unique. Paths must be unique in the
    same-HANDLE physical graph; another cable HANDLE can never bridge a gap.
    """
    source_groups: Dict[str, List[GISFeature]] = defaultdict(list)
    for source in sources:
        source_groups[_source_handle(source)].append(source)

    roots_by_tree: Dict[str, List[GISFeature]] = defaultdict(list)
    groups: Dict[Tuple[str, str, str], List[Tuple[int, GISFeature]]] = defaultdict(list)
    for device in devices:
        props = _props(device)
        tree_root = _text(props.get("TOPOLOGY_TREE_ROOT"))
        if str(device.standard_code) == "4102011" and tree_root:
            roots_by_tree[tree_root].append(device)
            continue
        source_handle = _text(props.get("CONNECTED_CABLE_HANDLE"))
        branch = _text(props.get("TOPOLOGY_BRANCH"))
        try:
            branch_index = int(props.get("TOPOLOGY_BRANCH_INDEX"))
        except (TypeError, ValueError):
            branch_index = 0
        if source_handle and tree_root and branch and branch_index > 0:
            groups[(source_handle, tree_root, branch)].append((branch_index, device))

    accepted: List[GISFeature] = []
    reviews: List[GISFeature] = []
    consumed: set[int] = set()
    stats = {
        "ordered_branch_groups": 0,
        "ordered_branch_assets": 0,
        "ordered_branch_rejected": 0,
        "ordered_shared_path_edges": 0,
        "ordered_unused_edges": 0,
        "source_walk_groups": 0,
        "source_walk_conflicts": 0,
    }
    groups_per_source: Dict[str, int] = defaultdict(int)
    for source_handle, _tree_root, _branch in groups:
        groups_per_source[source_handle] += 1

    for (source_handle, tree_root, branch), indexed_devices in sorted(groups.items()):
        group_sources = source_groups.get(source_handle, [])
        root_candidates = roots_by_tree.get(tree_root, [])
        ordered = sorted(indexed_devices, key=lambda item: item[0])
        indices = [item[0] for item in ordered]
        if (
            not group_sources
            or groups_per_source[source_handle] != 1
            or len(root_candidates) != 1
            or indices != list(range(1, len(indices) + 1))
            or len(indices) != len(set(indices))
        ):
            stats["ordered_branch_rejected"] += 1
            continue

        root = root_candidates[0]
        ordered_devices = [root] + [item[1] for item in ordered]
        noded = unary_union([
            part for source in group_sources for part in _line_parts(source.geometry)
        ])
        segments = _split_at_devices(_line_parts(noded), ordered_devices, tolerance)
        edges: List[Dict[str, Any]] = []
        node_points: Dict[Tuple[int, int], Point] = {}
        adjacency: Dict[Tuple[int, int], List[int]] = defaultdict(list)
        for segment in segments:
            coordinates = list(segment.coords)
            a_point, b_point = Point(coordinates[0]), Point(coordinates[-1])
            a, b = _node_key(a_point, tolerance), _node_key(b_point, tolerance)
            if a == b:
                continue
            matches = _source_features_for_segment(segment, group_sources, tolerance)
            if not matches:
                continue
            edge_index = len(edges)
            edges.append({"a": a, "b": b, "geometry": segment, "sources": matches})
            node_points.setdefault(a, a_point)
            node_points.setdefault(b, b_point)
            adjacency[a].append(edge_index)
            adjacency[b].append(edge_index)

        device_nodes: Dict[int, Tuple[int, int]] = {}
        group_valid = bool(edges)
        for device in ordered_devices:
            candidates = [
                node for node, point in node_points.items()
                if float(point.distance(device.geometry)) <= tolerance
            ]
            if len(candidates) != 1:
                group_valid = False
                break
            device_nodes[id(device)] = candidates[0]
        if not group_valid:
            stats["ordered_branch_rejected"] += 1
            continue

        node_devices = {
            device_nodes[id(device)]: device for device in ordered_devices
        }
        if len(node_devices) != len(ordered_devices):
            stats["ordered_branch_rejected"] += 1
            continue

        root_node = device_nodes[id(root)]
        pending = []
        reached_devices = {id(root)}
        traversed_edges = set()
        cyclic = False

        def contract_tree(node, parent_edge, upstream_device, path_edges):
            nonlocal cyclic
            current_upstream = upstream_device
            current_path = list(path_edges)
            device = node_devices.get(node)
            if device is not None and device is not root:
                if not current_path:
                    cyclic = True
                    return
                geometry = _path_geometry(
                    device_nodes[id(current_upstream)], current_path, edges,
                )
                path_sources = sorted(
                    {
                        id(source): source
                        for edge_index in current_path
                        for source in edges[edge_index]["sources"]
                    }.values(),
                    key=_source_handle,
                )
                pending.append(
                    (geometry, path_sources, current_upstream, device, current_path)
                )
                reached_devices.add(id(device))
                current_upstream = device
                current_path = []

            for edge_index in adjacency.get(node, []):
                if edge_index == parent_edge:
                    continue
                edge = edges[edge_index]
                next_node = edge["b"] if edge["a"] == node else edge["a"]
                if edge_index in traversed_edges:
                    cyclic = True
                    continue
                traversed_edges.add(edge_index)
                contract_tree(
                    next_node,
                    edge_index,
                    current_upstream,
                    current_path + [edge_index],
                )

        contract_tree(root_node, None, root, [])
        expected_devices = {id(device) for device in ordered_devices}
        if (
            cyclic
            or reached_devices != expected_devices
            or len(pending) != len(ordered)
            or len(traversed_edges) != len(edges)
        ):
            stats["ordered_branch_rejected"] += 1
            continue

        # A retraced *optical walk* is not a branching optical tree. The
        # collapsed graph describes the shared physical corridor only. When
        # its immutable model-space vertices independently confirm the device
        # order, connect consecutive devices through that graph, rather than
        # introducing a fresh root connection at every road fork.
        original_walks = {
            _text(_props(source).get("ORIGINAL_ROUTE_WKT"))
            for source in group_sources
            if _text(_props(source).get("ORIGINAL_ROUTE_WKT"))
        }
        walk_verified = False
        visit_indices = []
        if original_walks:
            try:
                original = wkt.loads(next(iter(original_walks)))
                if original.geom_type != "LineString":
                    raise ValueError("Source walk must be a LineString")
                vertices = [Point(xy) for xy in original.coords]
                for device in ordered_devices:
                    hits = [i for i, point in enumerate(vertices)
                            if point.distance(device.geometry) <= tolerance]
                    # An exact model vertex is required; nearest-distance or
                    # the sequence label alone cannot certify a cable walk.
                    if len(hits) != 1:
                        break
                    visit_indices.append(hits[0])
                walk_verified = (
                    len(original_walks) == 1
                    and not original.is_ring
                    and len(visit_indices) == len(ordered_devices)
                    and (visit_indices == sorted(set(visit_indices))
                         or visit_indices == sorted(set(visit_indices), reverse=True))
                    and visit_indices[0] in (0, len(vertices) - 1)
                )
            except (ValueError, TypeError, AttributeError, GEOSException):
                walk_verified = False
            if not walk_verified:
                stats["source_walk_conflicts"] += 1
                stats["ordered_branch_rejected"] += 1
                # Conflicting source evidence must not silently fall back to
                # the very root-fanout interpretation it contradicts.
                for source in group_sources:
                    reviews.append(_assembled_feature(
                        source.geometry, [source], None, None,
                        review_reason="CONFLICTING_SOURCE_WALK_ORDER",
                    ))
                consumed.update(id(source) for source in group_sources)
                continue

            pending = []
            for visit, (upstream, downstream) in enumerate(zip(ordered_devices, ordered_devices[1:])):
                start = device_nodes[id(upstream)]
                target = device_nodes[id(downstream)]
                queue = [(start, [])]
                seen = {start}
                path = None
                while queue:
                    node, candidate = queue.pop()
                    if node == target:
                        path = candidate
                        break
                    for edge_index in adjacency[node]:
                        edge = edges[edge_index]
                        neighbor = edge["b"] if edge["a"] == node else edge["a"]
                        if neighbor not in seen:
                            seen.add(neighbor)
                            queue.append((neighbor, candidate + [edge_index]))
                # Connectivity and acyclicity were checked above, so each
                # pair has exactly one route, including legitimate returns
                # through a support junction or a previous optical device.
                assert path
                path_sources = list({
                    id(source): source for edge_index in path
                    for source in edges[edge_index]["sources"]
                }.values())
                first, last = visit_indices[visit:visit + 2]
                original_coords = list(original.coords)
                source_slice = original_coords[min(first, last):max(first, last) + 1]
                if first > last:
                    source_slice.reverse()
                # The corridor graph verifies connectivity only. Its centreline
                # must never replace the separate outward/return source traces.
                source_slice[0] = tuple(upstream.geometry.coords[0])
                source_slice[-1] = tuple(downstream.geometry.coords[0])
                pending.append((LineString(source_slice), path_sources,
                                upstream, downstream, path))
            stats["source_walk_groups"] += 1

        used_edges: List[int] = []
        for geometry, path_sources, endpoint_a, endpoint_b, path_edges in pending:
            assembled = _assembled_feature(
                geometry, path_sources, endpoint_a, endpoint_b,
            )
            props = _props(assembled)
            props["ASSEMBLY_RULE_ID"] = "ORDERED_TOPOLOGY_BRANCH_PATH_V1"
            props["ASSEMBLY_EVIDENCE"] = (
                "SOURCE_HANDLE_AND_COMPLETE_ORDERED_TOPOLOGY_BRANCH"
            )
            if walk_verified:
                props["ASSEMBLY_RULE_ID"] = "SOURCE_WALK_DEVICE_PATH_V3"
                props["ASSEMBLY_EVIDENCE"] = "EXACT_MODEL_VERTEX_SLICE_WITH_DISTINCT_RETURN_GEOMETRY"
                props["SOURCE_WALK_GEOMETRY_WKT"] = geometry.wkt
                props["GEOMETRY_REPAIR"] = "PRESERVE_SOURCE_WALK_VERTEX_SLICE"
                props["SOURCE_WALK_VERTEX_START"] = visit_indices[ordered_devices.index(endpoint_a)]
                props["SOURCE_WALK_VERTEX_END"] = visit_indices[ordered_devices.index(endpoint_b)]
                props["SOURCE_WALK_DEVICE_HANDLES"] = json.dumps([
                    _source_handle(device) for device in ordered_devices
                ])
                props["SOURCE_WALK_VERTEX_INDICES"] = json.dumps(visit_indices)
            props["TOPOLOGY_TREE_ROOT"] = tree_root
            props["TOPOLOGY_BRANCH"] = branch
            accepted.append(assembled)
            used_edges.extend(path_edges)
        repeated_edges = len(used_edges) - len(set(used_edges))
        stats["ordered_shared_path_edges"] += max(repeated_edges, 0)
        unused_edges = sorted(set(range(len(edges))) - set(used_edges))
        for edge_index in unused_edges:
            edge = edges[edge_index]
            reviews.append(_assembled_feature(
                edge["geometry"], edge["sources"], None, None,
                review_reason="UNUSED_ORDERED_BRANCH_GEOMETRY",
            ))
        stats["ordered_unused_edges"] += len(unused_edges)
        consumed.update(id(source) for source in group_sources)
        stats["ordered_branch_groups"] += 1
        stats["ordered_branch_assets"] += len(pending)

    return accepted, reviews, consumed, stats


def restore_source_walk_carriers(features: List[GISFeature]) -> Dict[str, int]:
    """Replace only pre-existing derived carriers by their preserved source walk.

    This creates no carrier evidence. Explicit/source-drawn infrastructure and
    other HANDLEs are untouched. One derived record represents each complete
    source trace, not a count of independently observed physical facilities.
    """
    walks = defaultdict(list)
    for cable in features:
        if is_optical_cable(cable) and _props(cable).get("ASSEMBLY_RULE_ID") == "SOURCE_WALK_DEVICE_PATH_V3":
            handles = json.loads(_props(cable)["SOURCE_CABLE_HANDLES"])
            if len(handles) == 1:
                walks[handles[0]].append(cable)
    removed, replacements, carrier_names = set(), [], {}
    for handle, cables in walks.items():
        carriers = [feature for feature in features
                    if feature.standard_code == "4204011"
                    and _props(feature).get("SEMANTIC_STATUS") == "DERIVED_FROM_CABLE"
                    and _text(_props(feature).get("SOURCE_CABLE_HANDLE")) == handle]
        if not carriers:
            continue
        originals = {_text(_props(c).get("ORIGINAL_ROUTE_WKT")) for c in cables}
        if len(originals) != 1:
            continue
        geometry = wkt.loads(originals.pop())
        coordinates = list(geometry.coords)
        for cable in cables:
            for key, end in (("SOURCE_WALK_VERTEX_START", 0), ("SOURCE_WALK_VERTEX_END", -1)):
                coordinates[int(_props(cable)[key])] = tuple(cable.geometry.coords[end])
        geometry = LineString(coordinates)
        # All slices were validated against this same immutable source walk.
        # Retain true parallel offset vertices, including around turnarounds.
        props = dict(_props(carriers[0]))
        for key in ("CODE", "NOM", "ORIGINE", "EXTREMITE", "SOURCE_CABLE",
                    "GEOMETRY_REPAIR", "PRE_MOUNT_GEOMETRY_WKT"):
            props.pop(key, None)
        props.update(SOURCE_CABLE_HANDLE=handle, SOURCE_CABLE_HANDLES=json.dumps([handle]),
                     DERIVATION_RULE_VERSION="PRESERVED_SOURCE_WALK_CARRIER_V1",
                     SOURCE_WALK_GEOMETRY_WKT=geometry.wkt)
        replacements.append(replace(carriers[0], handle=f"INF-WALK-{handle}",
                                    geometry=geometry, fixed_props=props, instance_id=None))
        for carrier in carriers:
            for name in (carrier.handle, _props(carrier).get("CODE")):
                if name:
                    carrier_names[str(name)] = replacements[-1]
        removed.update(id(feature) for feature in carriers)
    features[:] = [feature for feature in features if id(feature) not in removed] + replacements
    offset_points = 0
    all_carriers = [f for f in features if f.standard_code == "4204011"]
    for point in features:
        props = _props(point)
        carrier = carrier_names.get(_text(props.get("CONNECTED_INFRASTRUCTURE")))
        if point.standard_code != "4104011" or carrier is None:
            continue
        if point.geometry.distance(carrier.geometry) <= 1e-8:
            props["CONNECTED_INFRASTRUCTURE"] = carrier.handle
            continue
        exact = [f for f in all_carriers if point.geometry.distance(f.geometry) <= 1e-8]
        if len(exact) == 1:
            props["CONNECTED_INFRASTRUCTURE"] = exact[0].handle
            continue
        if exact:
            continue
        # A collapsed centreline was not evidence of contact with either of
        # two distinct traces. Undo its projection, preserving the source pole.
        props["PRE_SOURCE_WALK_TOPOLOGY_JSON"] = json.dumps({
            key: props.get(key) for key in (
                "CONNECTED_INFRASTRUCTURE", "TOPOLOGY_STATUS", "TOPOLOGY_REPAIR", "TOPOLOGY_EVIDENCE")
        })
        if props.get("TOPOLOGY_REPAIR") == "PROJECTED_TO_INFRASTRUCTURE":
            props["PRE_SOURCE_WALK_POINT_WKT"] = point.geometry.wkt
            point.geometry = Point(float(props["ORIGINAL_X"]), float(props["ORIGINAL_Y"]))
        props.pop("CONNECTED_INFRASTRUCTURE", None)
        props.update(TOPOLOGY_STATUS="REVIEW_SOURCE_WALK_OFFSET",
                     TOPOLOGY_REPAIR="PRESERVE_SOURCE_POINT",
                     TOPOLOGY_EVIDENCE="DISTINCT_SOURCE_TRACES_DO_NOT_PROVE_EXACT_SUPPORT_CONTACT",
                     SOURCE_WALK_OFFSET_DISTANCE=float(point.geometry.distance(carrier.geometry)))
        offset_points += 1
    return {"replaced_collapsed_carriers": len(removed), "preserved_source_walk_carriers": len(replacements),
            "ptech_source_offset_review": offset_points}


def assemble_optical_device_links(
    features: List[GISFeature],
    *,
    contact_tolerance: float,
    review_features: Optional[List[GISFeature]] = None,
    use_ordered_branch_evidence: bool = False,
) -> Dict[str, Any]:
    """Replace physical optical fragments with evidence-backed device links."""
    tolerance = max(float(contact_tolerance), 1e-9)
    review_features = review_features if review_features is not None else []
    sources = [item for item in features if is_optical_cable(item)]
    report = {
        "source_optical_features": len(sources),
        "assembled_assets": 0,
        "unresolved_paths": 0,
        "capacity_conflicts": 0,
        "ambiguous_device_nodes": 0,
        "ordered_branch_groups": 0,
        "ordered_branch_assets": 0,
        "ordered_branch_rejected": 0,
        "ordered_shared_path_edges": 0,
        "ordered_unused_edges": 0,
    }
    if not sources:
        return report

    devices = [
        item for item in features
        if str(item.standard_code) in DEVICE_STANDARD_CODES
        and item.geometry is not None
        and item.geometry.geom_type == "Point"
        and not item.geometry.is_empty
    ]
    ordered_accepted: List[GISFeature] = []
    ordered_reviews: List[GISFeature] = []
    ordered_consumed: set[int] = set()
    if use_ordered_branch_evidence:
        (
            ordered_accepted,
            ordered_reviews,
            ordered_consumed,
            ordered_stats,
        ) = _ordered_branch_links(sources, devices, tolerance)
        report.update(ordered_stats)
    remaining_sources = [item for item in sources if id(item) not in ordered_consumed]
    if not remaining_sources:
        report["assembled_assets"] = len(ordered_accepted)
        report["unresolved_paths"] = len(ordered_reviews)
        source_ids = {id(item) for item in sources}
        features[:] = [
            item for item in features if id(item) not in source_ids
        ] + ordered_accepted
        review_features.extend(ordered_reviews)
        return report

    noded = unary_union([
        part for source in remaining_sources for part in _line_parts(source.geometry)
    ])
    segments = _split_at_devices(_line_parts(noded), devices, tolerance)

    edges: List[Dict[str, Any]] = []
    node_points: Dict[Tuple[int, int], Point] = {}
    adjacency: Dict[Tuple[int, int], List[int]] = defaultdict(list)
    for segment in segments:
        coordinates = list(segment.coords)
        a_point, b_point = Point(coordinates[0]), Point(coordinates[-1])
        a, b = _node_key(a_point, tolerance), _node_key(b_point, tolerance)
        if a == b:
            continue
        source_matches = _source_features_for_segment(
            segment, remaining_sources, tolerance,
        )
        if not source_matches:
            continue
        edge_index = len(edges)
        edges.append({
            "a": a, "b": b, "geometry": segment, "sources": source_matches,
        })
        node_points.setdefault(a, a_point)
        node_points.setdefault(b, b_point)
        adjacency[a].append(edge_index)
        adjacency[b].append(edge_index)

    device_by_node = {}
    ambiguous_nodes = set()
    for node, point in node_points.items():
        device, ambiguous = _device_at_node(point, devices, tolerance)
        if device is not None:
            device_by_node[node] = device
        if ambiguous:
            ambiguous_nodes.add(node)
    report["ambiguous_device_nodes"] = len(ambiguous_nodes)

    visited = set()
    accepted: List[GISFeature] = list(ordered_accepted)
    reviews: List[GISFeature] = list(ordered_reviews)

    def walk(start_node, first_edge):
        path_edges = []
        current = start_node
        edge_index = first_edge
        while edge_index not in visited:
            visited.add(edge_index)
            path_edges.append(edge_index)
            edge = edges[edge_index]
            next_node = edge["b"] if edge["a"] == current else edge["a"]
            if next_node in device_by_node or len(adjacency[next_node]) != 2:
                return next_node, path_edges
            remaining = [item for item in adjacency[next_node] if item not in visited]
            if not remaining:
                return next_node, path_edges
            current, edge_index = next_node, remaining[0]
        return current, path_edges

    start_nodes = sorted(
        adjacency,
        key=lambda node: (
            0 if node in device_by_node else 1,
            0 if len(adjacency[node]) != 2 else 1,
            node,
        ),
    )
    for start_node in start_nodes:
        if start_node not in device_by_node and len(adjacency[start_node]) == 2:
            continue
        for edge_index in adjacency[start_node]:
            if edge_index in visited:
                continue
            end_node, path_edges = walk(start_node, edge_index)
            geometry = _path_geometry(start_node, path_edges, edges)
            path_sources = sorted(
                {
                    id(source): source
                    for item in path_edges for source in edges[item]["sources"]
                }.values(),
                key=_source_handle,
            )
            endpoint_a = device_by_node.get(start_node)
            endpoint_b = device_by_node.get(end_node)
            capacities = {
                _props(item).get("CAPACITE") for item in path_sources
                if _props(item).get("CAPACITE") not in (None, "")
            }
            if len(capacities) > 1:
                reason = "CONFLICTING_SOURCE_CAPACITY"
                report["capacity_conflicts"] += 1
            elif start_node in ambiguous_nodes or end_node in ambiguous_nodes:
                reason = "AMBIGUOUS_DEVICE_ENDPOINT"
            elif endpoint_a is None or endpoint_b is None:
                reason = (
                    "UNRESOLVED_NON_DEVICE_BRANCH"
                    if len(adjacency[start_node]) > 2 or len(adjacency[end_node]) > 2
                    else "UNRESOLVED_PATH_ENDPOINT"
                )
            elif endpoint_a is endpoint_b:
                reason = "SAME_DEVICE_PATH"
            else:
                reason = ""
            assembled = _assembled_feature(
                geometry, path_sources, endpoint_a, endpoint_b,
                review_reason=reason,
            )
            if reason:
                reviews.append(assembled)
            else:
                accepted.append(assembled)

    for edge_index, edge in enumerate(edges):
        if edge_index in visited:
            continue
        geometry = edge["geometry"]
        reviews.append(_assembled_feature(
            geometry, edge["sources"], None, None,
            review_reason="UNRESOLVED_CYCLE_OR_ISLAND",
        ))

    report["assembled_assets"] = len(accepted)
    report["unresolved_paths"] = len(reviews)
    source_ids = {id(item) for item in sources}
    features[:] = [item for item in features if id(item) not in source_ids] + accepted
    review_features.extend(reviews)
    return report


def _natural_key(value: Any) -> Tuple[Any, ...]:
    return tuple(
        int(part) if part.isdigit() else part.casefold()
        for part in re.split(r"(\d+)", _text(value))
    )


def _device_code(feature: GISFeature) -> str:
    props = _props(feature)
    return _text(props.get("CODE") or feature.instance_id)


def _device_layer(feature: GISFeature) -> str:
    return {
        "4101011": "IMB",
        "4102011": "SITE",
        "4103011": "BOITE",
        "4105011": "BOITE",
    }.get(str(feature.standard_code), _text(feature.layer).upper())


def _delivery_role(upstream: GISFeature, downstream: GISFeature) -> str:
    upstream_layer = _device_layer(upstream)
    downstream_layer = _device_layer(downstream)
    upstream_type = _text(_props(upstream).get("TYPE") or _props(upstream).get("EQUIPMENT_TYPE")).upper()
    downstream_type = _text(_props(downstream).get("TYPE") or _props(downstream).get("EQUIPMENT_TYPE")).upper()
    if upstream_layer == "SITE" and downstream_layer == "SITE":
        if (
            upstream_type in {"NRO", "OLT"} and downstream_type in {"FDT", "RACK"}
        ):
            return "TRANSPORT"
        return ""
    if upstream_layer == "SITE" and downstream_layer == "BOITE":
        return "DISTRIBUTION"
    if upstream_layer == "BOITE" and downstream_layer == "BOITE":
        return "DISTRIBUTION"
    if upstream_layer == "BOITE" and downstream_layer == "IMB":
        return "RACCORDEMENT"
    return ""


def _derived_code(prefix: str, project_code: str, downstream_code: str) -> str:
    if downstream_code == project_code or downstream_code.startswith(project_code + "-"):
        return f"{prefix}-{downstream_code}"
    return f"{prefix}-{project_code}-{downstream_code}"


def _positive_int(value: Any) -> Optional[int]:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    integer = int(parsed)
    if parsed != integer or integer <= 0:
        return None
    return integer


def _apply_reviewed_fibre_module(
    cable: GISFeature,
    config: Mapping[str, Any],
) -> None:
    """Apply a drawing-profile decision without discarding competing evidence."""
    module_size = _positive_int(config.get("fibre_module_size"))
    capacity = _positive_int(_props(cable).get("CAPACITE"))
    if module_size is None or capacity is None or capacity % module_size:
        return

    props = _props(cable)
    resolved_tube_count = capacity // module_size
    conflicts = [profile_source_conflict(cable, field, props.get(field), value, "PROFILE_REVIEWED_FIBRE_MODULE")
                 for field, value in (("MODULO", module_size), ("TUBE_COUNT", resolved_tube_count))]
    if any(conflicts):
        return
    source_tube_count = _positive_int(props.get("TUBE_COUNT"))
    reviewed_conflicts = config.get("reviewed_tube_conflicts") or {}
    reviewed_capacity = (
        reviewed_conflicts.get(str(capacity), {})
        if isinstance(reviewed_conflicts, Mapping)
        else {}
    )
    if not isinstance(reviewed_capacity, Mapping):
        reviewed_capacity = {}
    legend_tube_count = _positive_int(
        props.get("_legend_tube_count")
        or reviewed_capacity.get("legend_tube_count")
    )
    legend_cable_spec = _text(
        props.get("_legend_cable_spec")
        or reviewed_capacity.get("legend_cable_spec")
    )
    decision_source = _text(
        config.get("fibre_module_decision_source")
        or "PROFILE_REVIEWED_FIBRE_MODULE"
    )
    evidence = {
        "decision_source": decision_source,
        "derived_tube_count": resolved_tube_count,
        "fibre_module_size": module_size,
        "legend_cable_spec": legend_cable_spec,
        "legend_tube_count": legend_tube_count,
        "source_cable_spec": _text(props.get("CABLE_SPEC")),
        "source_tube_count": source_tube_count,
    }
    props["MODULO"] = module_size
    props["MODULO_SOURCE"] = decision_source
    props["TUBE_COUNT"] = resolved_tube_count
    props["TUBE_COUNT_SOURCE"] = "PROFILE_REVIEWED_FIBRE_MODULE"
    props["TUBE_COUNT_EVIDENCE_JSON"] = json.dumps(
        evidence, ensure_ascii=False, sort_keys=True,
    )
    refs = tuple(filter(None, (
        _source_handle(cable), legend_cable_spec, decision_source,
    )))
    _attach(
        cable, "MODULO", module_size, level="HUMAN_CONFIRMED",
        source_type="MANUAL", rule_id="GORONTALO_REVIEWED_MODULE_12",
        refs=refs, scope="DRAWING_PROFILE",
    )
    _attach(
        cable, "TUBE_COUNT", resolved_tube_count, level="RULE_INFERRED",
        source_type="TOPOLOGY", rule_id="CAPACITY_DIV_MODULE",
        refs=("CAPACITE", "MODULO"),
    )
    if any(
        value is not None and value != resolved_tube_count
        for value in (source_tube_count, legend_tube_count)
    ):
        props["TUBE_COUNT_CONFLICT"] = True


def finalize_multi_root_cable_fields(
    features: List[GISFeature],
    config: Mapping[str, Any],
    *,
    review_features: Optional[List[GISFeature]] = None,
) -> Dict[str, Any]:
    """Orient and name accepted optical assets from explicitly bound roots."""
    project_code = _text(config.get("project_code"))
    root_bindings = config.get("root_bindings") or {}
    role_prefixes = {
        _text(role).upper(): _text(prefix).upper()
        for role, prefix in (config.get("role_prefixes") or {}).items()
        if _text(role) and _text(prefix)
    }
    report: Dict[str, Any] = {
        "status": "DISABLED",
        "configured_roots": len(root_bindings),
        "resolved_roots": 0,
        "assigned_assets": 0,
        "parallel_path_assets": 0,
        "unresolved_assets": 0,
        "quarantined_assets": 0,
        "root_asset_counts": {},
        "missing_roots": [],
    }
    if (
        _text(config.get("strategy")) != "multi_root_downstream_code"
        or not project_code
        or not isinstance(root_bindings, Mapping)
    ):
        return report

    devices = [
        item for item in features
        if str(item.standard_code) in DEVICE_STANDARD_CODES and _device_code(item)
    ]
    device_by_handle = {_source_handle(item): item for item in devices}
    devices_by_code: Dict[str, List[GISFeature]] = defaultdict(list)
    for device in devices:
        devices_by_code[_device_code(device)].append(device)
        original_id = _text(_props(device).get("ORIGINAL_ID"))
        if original_id:
            devices_by_code[original_id].append(device)

    cables = [
        item for item in features
        if is_optical_cable(item)
        and _text(_props(item).get("ASSEMBLY_RULE_ID")) in {
            "DEVICE_TO_DEVICE_PATH_V1",
            "ORDERED_TOPOLOGY_BRANCH_PATH_V1",
            "SOURCE_WALK_DEVICE_PATH_V2",
            "SOURCE_WALK_DEVICE_PATH_V3",
        }
    ]
    endpoints: Dict[int, Tuple[str, str]] = {}
    adjacency: Dict[str, List[GISFeature]] = defaultdict(list)
    pair_groups: Dict[frozenset, List[GISFeature]] = defaultdict(list)
    for cable in cables:
        props = _props(cable)
        a = _text(props.get("ENDPOINT_A_HANDLE"))
        b = _text(props.get("ENDPOINT_B_HANDLE"))
        if not a or not b or a not in device_by_handle or b not in device_by_handle:
            props["DELIVERY_STATUS"] = "REVIEW_MISSING_DEVICE_ENDPOINT"
            continue
        endpoints[id(cable)] = (a, b)
        adjacency[a].append(cable)
        adjacency[b].append(cable)
        pair_groups[frozenset((a, b))].append(cable)

    blocked = set()
    for group in pair_groups.values():
        if len(group) <= 1:
            continue
        for cable in group:
            props = _props(cable)
            props["DELIVERY_STATUS"] = "REVIEW_PARALLEL_PATH"
            for field in ("CODE", "NOM"):
                if not profile_source_conflict(cable, field, props.get(field), None, "REVIEW_PARALLEL_PATH"):
                    props.pop(field, None)
            cable.instance_id = props.get("CODE")
            blocked.add(id(cable))
    report["parallel_path_assets"] = len(blocked)

    processed = set()
    device_owner: Dict[str, str] = {}
    display_rows = []
    root_counts: Dict[str, int] = {}
    for root_order, (tree_root, root_code) in enumerate(
        sorted(root_bindings.items(), key=lambda item: _natural_key(item[0])), 1,
    ):
        matches = list({id(item): item for item in devices_by_code.get(_text(root_code), [])}.values())
        if len(matches) != 1:
            report["missing_roots"].append({
                "tree_root": _text(tree_root),
                "root_code": _text(root_code),
                "matches": len(matches),
            })
            root_counts[_text(tree_root)] = 0
            continue
        report["resolved_roots"] += 1
        root = matches[0]
        root_handle = _source_handle(root)
        device_owner[root_handle] = _text(tree_root)
        queue: List[Tuple[str, int]] = [(root_handle, 0)]
        root_count = 0
        while queue:
            upstream_handle, depth = queue.pop(0)
            upstream = device_by_handle[upstream_handle]
            incident = sorted(
                adjacency.get(upstream_handle, []),
                key=lambda cable: _natural_key(
                    _device_code(device_by_handle[
                        endpoints[id(cable)][1]
                        if endpoints[id(cable)][0] == upstream_handle
                        else endpoints[id(cable)][0]
                    ])
                ),
            )
            branch_order = 0
            for cable in incident:
                cable_id = id(cable)
                if cable_id in processed or cable_id in blocked or cable_id not in endpoints:
                    continue
                a, b = endpoints[cable_id]
                downstream_handle = b if a == upstream_handle else a
                downstream = device_by_handle[downstream_handle]
                owner = device_owner.get(downstream_handle)
                if owner and owner != _text(tree_root):
                    _props(cable)["DELIVERY_STATUS"] = "REVIEW_CROSS_ROOT_CONNECTION"
                    blocked.add(cable_id)
                    continue
                role = _delivery_role(upstream, downstream)
                downstream_code = _device_code(downstream)
                prefix = role_prefixes.get(role, "")
                if not role or not prefix or not downstream_code:
                    _props(cable)["DELIVERY_STATUS"] = "REVIEW_UNSUPPORTED_ENDPOINT_TYPES"
                    blocked.add(cable_id)
                    continue
                props = _props(cable)
                proposed_topology = {
                    "ORIGINE": _device_code(upstream), "EXTREMITE": downstream_code,
                    "TYPE_CABLE": role, "REF_PM": _text(root_code), "ROOT_BINDING": _text(root_code),
                }
                conflicts = [profile_source_conflict(cable, field, props.get(field), value, "MULTI_ROOT_DOWNSTREAM_FINALIZER")
                             for field, value in proposed_topology.items()]
                if any(conflicts):
                    props["DELIVERY_STATUS"] = "REVIEW_SOURCE_TOPOLOGY_CONFLICT"
                    blocked.add(cable_id)
                    continue
                processed.add(cable_id)
                device_owner.setdefault(downstream_handle, _text(tree_root))
                branch_order += 1
                props = _props(cable)
                props["ORIGINE"] = _device_code(upstream)
                props["EXTREMITE"] = downstream_code
                props["TYPE_CABLE"] = role
                props["REF_PM"] = _text(root_code)
                props["ROOT_BINDING"] = _text(root_code)
                props["TREE_DEPTH"] = depth + 1
                props["BRANCH_ORDER"] = branch_order
                props["DELIVERY_STATUS"] = "CONFIRMED"
                _apply_reviewed_fibre_module(cable, config)
                explicit_code = _text(props.get("SOURCE_EXPLICIT_CABLE_CODE"))
                code = explicit_code or _derived_code(prefix, project_code, downstream_code)
                if profile_source_conflict(cable, "CODE", props.get("CODE"), code, "MULTI_ROOT_DOWNSTREAM_FINALIZER"):
                    code = _text(props["CODE"])
                else:
                    props["CODE"] = code
                    props["CODE_SOURCE"] = (
                        "SOURCE_EXPLICIT_CABLE_CODE" if explicit_code
                        else "DOWNSTREAM_TOPOLOGY_V1"
                    )
                    props["CODE_STATUS"] = "CONFIRMED"
                if not _text(props.get("NOM")):
                    props["NOM"] = code
                    props["NOM_STATUS"] = "CODE_FALLBACK"
                cable.instance_id = code
                topology_refs = (
                    _source_handle(cable), _source_handle(upstream),
                    _source_handle(downstream),
                )
                for field_name, value in (
                    ("ORIGINE", props["ORIGINE"]),
                    ("EXTREMITE", props["EXTREMITE"]),
                    ("TYPE_CABLE", props["TYPE_CABLE"]),
                    ("CODE", props["CODE"]),
                    ("REF_PM", props["REF_PM"]),
                ):
                    _attach(
                        cable, field_name, value, level="TOPOLOGY_STRICT",
                        source_type="TOPOLOGY",
                        rule_id="MULTI_ROOT_DOWNSTREAM_FINALIZER",
                        refs=topology_refs,
                    )
                if props.get("CAPACITE") not in (None, ""):
                    source_handles = _text(props.get("SOURCE_CABLE_HANDLES"))
                    _attach(
                        cable, "CAPACITE", props["CAPACITE"],
                        level="SOURCE_STRICT", source_type="SOURCE",
                        rule_id="ASSEMBLED_SOURCE_CABLE_CAPACITY",
                        refs=(source_handles or _source_handle(cable),),
                    )
                if a != upstream_handle:
                    cable.geometry = LineString(list(reversed(cable.geometry.coords)))
                    props["ENDPOINT_A_HANDLE"], props["ENDPOINT_B_HANDLE"] = b, a
                display_rows.append((
                    role, root_order, depth + 1, branch_order,
                    _natural_key(downstream_code), _source_handle(cable), cable,
                ))
                root_count += 1
                queue.append((downstream_handle, depth + 1))
        root_counts[_text(tree_root)] = root_count

    role_order = {"TRANSPORT": 0, "DISTRIBUTION": 1, "RACCORDEMENT": 2}
    for display_order, row in enumerate(
        sorted(
            display_rows,
            key=lambda item: (
                role_order.get(item[0], 9), item[1], item[2], item[3],
                item[4], item[5],
            ),
        ), 1,
    ):
        _props(row[-1])["DISPLAY_ORDER"] = display_order

    for cable in cables:
        if id(cable) in processed or id(cable) in blocked:
            continue
        props = _props(cable)
        props.setdefault("DELIVERY_STATUS", "REVIEW_UNREACHABLE_FROM_CONFIGURED_ROOT")
        if not profile_source_conflict(cable, "CODE", props.get("CODE"), None, "REVIEW_UNREACHABLE_FROM_CONFIGURED_ROOT"):
            props.pop("CODE", None)
        cable.instance_id = props.get("CODE")

    report["root_asset_counts"] = root_counts
    report["assigned_assets"] = len(processed)
    report["unresolved_assets"] = len(cables) - len(processed)
    if review_features is not None:
        quarantined = [
            cable for cable in cables
            if id(cable) not in processed
            and _text(_props(cable).get("DELIVERY_STATUS")).startswith("REVIEW_")
        ]
        quarantine_ids = {id(item) for item in quarantined}
        for cable in quarantined:
            cable.layer = "CABLE_DELIVERY_REVIEW"
            cable.feature_type = "CABLE_DELIVERY_REVIEW"
            _props(cable)["DATA_ROLE"] = "REVIEW"
        if quarantine_ids:
            features[:] = [item for item in features if id(item) not in quarantine_ids]
            review_features.extend(quarantined)
        report["quarantined_assets"] = len(quarantined)
    report["status"] = "FINALIZED" if report["resolved_roots"] else "NO_ROOTS_RESOLVED"
    return report
