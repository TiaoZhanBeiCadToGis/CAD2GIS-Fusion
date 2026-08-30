# -*- coding: utf-8 -*-
"""Conservative topology framework from named CAD paper layouts.

Named layouts such as ``FDT-01 TOPOLOGY`` and ``FDT-02 TOPOLOGY`` provide
network-membership evidence. Modelspace remains the source of physical
coordinates; diagram coordinates are never copied into GIS.
"""

from __future__ import annotations

from collections import defaultdict
import re
from typing import Any, Dict, List, Set, Tuple

from shapely.geometry import GeometryCollection, box
from shapely.strtree import STRtree

from .drawing_semantics import parse_cable_specification
from .models import CADPrimitive
from .topology_tree import extract_dmph_roots


_TOPOLOGY_LAYOUT_RE = re.compile(r"(?i)\bTOPOLOG(?:Y|I)\b")
_OPTICAL_LAYER_RE = re.compile(
    r"(?i)\b(?:FIBER|FIBRE|OPTIC|CABLE|ADSS|MICRO\s*CABLE|FO\s*\d+)\b"
)
_NON_OPTICAL_ROUTE_RE = re.compile(
    r"(?i)SLING\s*WIRE|DROP\s*DUCT|FEEDER\s*CABLE\s*ROUTE|TRENCH|BORING"
)


def _normalise_layout(value: Any) -> str:
    return " ".join(str(value or "").strip().upper().split())


def _topology_layouts(primitive: CADPrimitive) -> Set[str]:
    attrs = primitive.block_attrs if isinstance(primitive.block_attrs, dict) else {}
    return {
        name for name in (
            _normalise_layout(value) for value in (attrs.get("paper_layouts") or [])
        ) if name and _TOPOLOGY_LAYOUT_RE.search(name)
    }


def _is_optical_skeleton_line(primitive: CADPrimitive) -> bool:
    geometry = primitive.geometry
    if geometry is None or geometry.is_empty or geometry.geom_type not in {
        "LineString", "MultiLineString"
    }:
        return False
    attrs = primitive.attributes if isinstance(primitive.attributes, dict) else {}
    if str(attrs.get("_legend_target_layer") or "").upper() == "CABLE":
        return True
    corpus = " ".join(
        value for value in (
            primitive.layer or "", primitive.block_name or "",
            primitive.text_content or "",
        ) if value
    )
    if _NON_OPTICAL_ROUTE_RE.search(corpus) and not parse_cable_specification(corpus):
        return False
    return bool(parse_cable_specification(corpus) or _OPTICAL_LAYER_RE.search(corpus))


def _union_find_components(
    primitives: List[CADPrimitive], tolerance: float
) -> List[List[int]]:
    if not primitives:
        return []
    geometries = [primitive.geometry for primitive in primitives]
    tree = STRtree(geometries)
    parent = list(range(len(primitives)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[max(root_left, root_right)] = min(root_left, root_right)

    for index, geometry in enumerate(geometries):
        try:
            candidates = tree.query(geometry.buffer(tolerance))
        except Exception:
            candidates = range(len(geometries))
        for raw in candidates:
            other = int(raw)
            if other > index and geometry.distance(geometries[other]) <= tolerance:
                union(index, other)

    grouped: Dict[int, List[int]] = defaultdict(list)
    for index in range(len(primitives)):
        grouped[find(index)].append(index)
    return sorted(
        grouped.values(),
        key=lambda values: min(str(primitives[index].handle) for index in values),
    )


def build_topology_layout_framework(
    primitives: List[CADPrimitive],
    line_join_tolerance: float = 0.05,
    device_join_distance: float = 8.0,
) -> Dict[str, Any]:
    """Attach layout/component evidence before semantic extraction."""
    layout_members: Dict[str, List[CADPrimitive]] = defaultdict(list)
    for primitive in primitives:
        layouts = _topology_layouts(primitive)
        if not layouts:
            continue
        attrs = primitive.attributes if isinstance(primitive.attributes, dict) else {}
        attrs["_topology_layouts"] = sorted(layouts)
        attrs["_topology_layout_source"] = "PAPER_LAYOUT_VIEWPORT"
        primitive.attributes = attrs
        for layout in layouts:
            layout_members[layout].append(primitive)

    layout_tree_roots: Dict[str, Set[str]] = defaultdict(set)
    for layout, members in layout_members.items():
        for member in members:
            corpus = " ".join(str(value or "") for value in (
                member.text_content, member.instance_code, member.block_name,
                member.layer, member.block_attrs,
            ))
            roots = extract_dmph_roots(corpus)
            if roots:
                layout_tree_roots[layout].update(roots)
                attrs = member.attributes if isinstance(member.attributes, dict) else {}
                attrs["_topology_tree_roots"] = sorted(roots)
                attrs["_topology_tree_source"] = "SOURCE_DMPH_IDENTIFIER"
                member.attributes = attrs

    stats: Dict[str, Any] = {
        "detected": bool(layout_members), "layouts": sorted(layout_members),
        "layout_count": len(layout_members), "skeleton_lines": 0,
        "framework_components": 0, "assigned_devices": 0,
        "ambiguous_devices": 0,
        "layout_tree_roots": {
            layout: sorted(roots) for layout, roots in sorted(layout_tree_roots.items())
        },
    }
    if not layout_members:
        return stats

    primitive_frameworks: Dict[int, Set[str]] = defaultdict(set)
    framework_source_handles: Dict[str, Set[str]] = defaultdict(set)
    for layout, members in sorted(layout_members.items()):
        skeleton = [member for member in members if _is_optical_skeleton_line(member)]
        stats["skeleton_lines"] += len(skeleton)
        component_geometries: List[Tuple[str, Any]] = []
        for sequence, indices in enumerate(
            _union_find_components(skeleton, max(0.0, line_join_tolerance)), start=1
        ):
            stable_handle = min(str(skeleton[index].handle) for index in indices)
            framework_id = f"{layout}:C{sequence:03d}:{stable_handle}"
            stats["framework_components"] += 1
            geometries = []
            for index in indices:
                primitive = skeleton[index]
                primitive_frameworks[id(primitive)].add(framework_id)
                if primitive.handle:
                    framework_source_handles[framework_id].add(str(primitive.handle))
                geometries.append(primitive.geometry)
            component_geometries.append((framework_id, GeometryCollection(geometries)))

        for primitive in members:
            geometry = primitive.geometry
            if (
                not component_geometries or geometry is None or geometry.is_empty
                or geometry.geom_type in {"LineString", "MultiLineString"}
            ):
                continue
            probe = geometry
            bounds = (primitive.block_attrs or {}).get("symbol_bounds")
            if isinstance(bounds, list) and len(bounds) == 4:
                try:
                    probe = box(*[float(value) for value in bounds])
                except (TypeError, ValueError):
                    probe = geometry
            ranked = sorted(
                (float(probe.distance(component)), framework_id)
                for framework_id, component in component_geometries
            )
            if not ranked or ranked[0][0] > device_join_distance:
                continue
            if len(ranked) > 1 and abs(ranked[1][0] - ranked[0][0]) <= max(
                line_join_tolerance, 0.05
            ):
                stats["ambiguous_devices"] += 1
                continue
            primitive_frameworks[id(primitive)].add(ranked[0][1])
            stats["assigned_devices"] += 1

    for primitive in primitives:
        frameworks = primitive_frameworks.get(id(primitive))
        if frameworks:
            attrs = primitive.attributes if isinstance(primitive.attributes, dict) else {}
            attrs["_topology_framework_ids"] = sorted(frameworks)
            attrs["_topology_framework_confidence"] = 0.98
            attrs["_topology_framework_rule"] = "NAMED_TOPOLOGY_LAYOUT_COMPONENT"
            attrs["_topology_framework_source_handles"] = sorted({
                handle
                for framework_id in frameworks
                for handle in framework_source_handles.get(framework_id, set())
            })
            primitive.attributes = attrs
    return stats
