# -*- coding: utf-8 -*-
"""Lightweight CAD object assembly for contextual inference.

This module does not delete source primitives.  It annotates them with a
stable ``object_id``, ``object_role`` and ``source_handles`` so downstream
inference can avoid treating the internal strokes of one CAD symbol as
independent business objects.

Implementation basis:
* ezdxf 1.4.4 documents INSERT as a reusable block reference with per-instance
  attributes: https://ezdxf.readthedocs.io/en/stable/concepts/blocks.html
* Shapely 2.1 STRtree returns source indices and supports ``dwithin`` queries:
  https://shapely.readthedocs.io/en/latest/strtree.html
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from typing import Any, Dict, Iterable, List

from shapely.strtree import STRtree

from .models import CADPrimitive


DEFAULT_COMPONENT_LAYER_PATTERNS = (
    r"\bFDT\s+STRUCTURE\b",
    r"\bFAT\s+SP\b",
    r"\bFDT\s+SP\b",
    r"\bFAT\s+AREA(?:\s+FDT\s+\d+)?\b",
)


class _UnionFind:
    def __init__(self, size: int):
        self.parent = list(range(size))

    def find(self, item: int) -> int:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: int, right: int) -> None:
        lroot = self.find(left)
        rroot = self.find(right)
        if lroot != rroot:
            self.parent[rroot] = lroot


def _stable_object_id(prefix: str, layer: str, handles: Iterable[str]) -> str:
    raw = "\x00".join([prefix, layer, *sorted(str(h) for h in handles)])
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}:{digest}"


def _matches_any(value: str, patterns: Iterable[str]) -> bool:
    return any(re.search(pattern, value or "", re.IGNORECASE) for pattern in patterns)


def assemble_objects(
    primitives: List[CADPrimitive],
    *,
    component_layer_patterns: Iterable[str] = DEFAULT_COMPONENT_LAYER_PATTERNS,
    tolerance: float = 0.05,
) -> Dict[str, Any]:
    """Annotate primitives with conservative object membership.

    INSERT entities are already first-class CAD objects.  For known repeated
    symbol-component layers, touching/nearby geometries are grouped by layer.
    Everything else remains a one-primitive object, so this stage cannot merge
    unrelated network lines or remove output features.
    """
    patterns = tuple(component_layer_patterns)
    for prim in primitives:
        prefix = "block" if prim.entity_type.upper() == "INSERT" else "cad"
        prim.attributes.setdefault(
            "object_id", _stable_object_id(prefix, prim.layer, [prim.handle])
        )
        prim.attributes.setdefault("object_role", "object")
        prim.attributes.setdefault("source_handles", [prim.handle])

    grouped: Dict[str, List[CADPrimitive]] = defaultdict(list)
    for prim in primitives:
        geom = prim.geometry
        if (
            geom is not None
            and not geom.is_empty
            and _matches_any(prim.layer, patterns)
        ):
            grouped[prim.layer].append(prim)

    assembled_groups = 0
    component_members = 0
    for layer, members in grouped.items():
        if not members:
            continue
        geoms = [member.geometry for member in members]
        tree = STRtree(geoms)
        uf = _UnionFind(len(members))
        for index, geom in enumerate(geoms):
            for candidate in tree.query(
                geom, predicate="dwithin", distance=max(float(tolerance), 0.0)
            ):
                other = int(candidate)
                if other != index:
                    uf.union(index, other)

        components: Dict[int, List[int]] = defaultdict(list)
        for index in range(len(members)):
            components[uf.find(index)].append(index)

        for indices in components.values():
            handles = [members[index].handle for index in indices]
            object_id = _stable_object_id("component", layer, handles)
            assembled_groups += 1
            component_members += len(indices)
            for index in indices:
                attrs = members[index].attributes
                attrs["object_id"] = object_id
                attrs["object_role"] = "component"
                attrs["source_handles"] = sorted(handles)

    return {
        "objects_total": len(
            {str(p.attributes.get("object_id", p.handle)) for p in primitives}
        ),
        "assembled_component_groups": assembled_groups,
        "component_members": component_members,
        "filtered_features": 0,
        "mode": "annotate_only",
    }

