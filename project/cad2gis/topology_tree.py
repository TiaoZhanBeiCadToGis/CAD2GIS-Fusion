# -*- coding: utf-8 -*-
"""Source-evidenced rooted topology constraints.

Paper-space viewports are evidence views of modelspace.  The same HANDLE may
legitimately be visible in several named TOPOLOGY layouts, so viewport
membership alone must never merge two optical distribution trees.  Indonesia
drawings provide a stronger key in identifiers such as ``DMPH-1.010.A01``:
``DMPH-1.010`` is the rooted FDT family and ``A01`` is a child branch token.

This module keeps that drawing-local hierarchy explicit and reusable by the
layout framework, physical snapping and final endpoint linker.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Set, Tuple

from shapely.geometry import box

from .models import GISFeature


_DMPH_RE = re.compile(
    r"(?i)\bDMPH\s*[-_. ]\s*(\d+)\s*[._-]\s*(\d+)"
    r"(?:\s*[._-]\s*([A-Z])\s*[-_. ]?\s*(\d{1,3}))?\b"
)
_FDT_LAYOUT_RE = re.compile(r"(?i)\bFDT\s*[-_ ]*0*(\d+)\s+TOPOLOG(?:Y|I)\b")
_FDT_CODE_RE = re.compile(r"(?i)\bFDT\s*[-_ ]*0*(\d+)\b")


def normalise_layout_name(value: Any) -> str:
    return " ".join(str(value or "").strip().upper().split())


def parse_dmph_identity(value: Any) -> Optional[Tuple[str, str, Optional[int]]]:
    """Return ``(root, branch, ordinal)`` without inventing missing parts."""
    match = _DMPH_RE.search(str(value or ""))
    if not match:
        return None
    family, distribution, branch, ordinal = match.groups()
    root = f"DMPH-{int(family)}.{distribution}"
    return root, (branch or "").upper(), int(ordinal) if ordinal else None


def extract_dmph_roots(value: Any) -> Set[str]:
    roots: Set[str] = set()
    for match in _DMPH_RE.finditer(str(value or "")):
        roots.add(f"DMPH-{int(match.group(1))}.{match.group(2)}")
    return roots


def _split_values(value: Any) -> Set[str]:
    if isinstance(value, (list, tuple, set)):
        return {str(item).strip() for item in value if str(item).strip()}
    return {item.strip() for item in str(value or "").split("|") if item.strip()}


def feature_topology_roots(feature: GISFeature) -> Set[str]:
    props = feature.fixed_props or {}
    explicit = _split_values(props.get("TOPOLOGY_TREE_ROOT"))
    explicit.update(_split_values(props.get("TOPOLOGY_TREE_ROOTS")))
    if explicit:
        return explicit
    corpus = " ".join(
        str(value or "")
        for value in (
            props.get("CODE"), props.get("ORIGINAL_ID"), props.get("DISPLAY_LABEL"),
            feature.instance_id, feature.text_labels_json,
        )
    )
    return extract_dmph_roots(corpus)


def topology_compatible(left: GISFeature, right: GISFeature) -> bool:
    """Reject a cross-root candidate only when both sides have strong roots."""
    left_roots = feature_topology_roots(left)
    right_roots = feature_topology_roots(right)
    return not left_roots or not right_roots or bool(left_roots & right_roots)


def _feature_corpus(feature: GISFeature) -> str:
    props = feature.fixed_props or {}
    return " ".join(
        str(value or "")
        for value in (
            props.get("CODE"), props.get("ORIGINAL_ID"), props.get("DISPLAY_LABEL"),
            feature.instance_id, feature.text_labels_json, feature.block_attrs_json,
        )
    )


def _symbol_probe(feature: GISFeature):
    try:
        attrs = json.loads(feature.block_attrs_json or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        attrs = {}
    bounds = attrs.get("symbol_bounds")
    if isinstance(bounds, list) and len(bounds) == 4:
        try:
            values = [float(value) for value in bounds]
            if values[2] > values[0] and values[3] > values[1]:
                return box(*values)
        except (TypeError, ValueError):
            pass
    return feature.geometry


def _filter_layout_fields(
    props: Dict[str, Any], allowed_layouts: Set[str], stats: Dict[str, Any]
) -> None:
    if not allowed_layouts:
        return
    layouts = _split_values(props.get("TOPOLOGY_LAYOUTS"))
    normalised = {normalise_layout_name(value): value for value in layouts}
    kept = {original for name, original in normalised.items() if name in allowed_layouts}
    removed = layouts - kept
    if kept:
        props["TOPOLOGY_LAYOUTS"] = "|".join(sorted(kept))
    elif layouts:
        props.pop("TOPOLOGY_LAYOUTS", None)
    if removed:
        props["TOPOLOGY_LAYOUTS_REJECTED"] = "|".join(sorted(removed))
        stats["rejected_layout_memberships"] += len(removed)

    frameworks = _split_values(props.get("TOPOLOGY_FRAMEWORK_IDS"))
    kept_frameworks = {
        framework for framework in frameworks
        if any(normalise_layout_name(framework).startswith(layout + ":") for layout in allowed_layouts)
    }
    removed_frameworks = frameworks - kept_frameworks
    if kept_frameworks:
        props["TOPOLOGY_FRAMEWORK_IDS"] = "|".join(sorted(kept_frameworks))
    elif frameworks:
        props.pop("TOPOLOGY_FRAMEWORK_IDS", None)
    if removed_frameworks:
        props["TOPOLOGY_FRAMEWORK_IDS_REJECTED"] = "|".join(sorted(removed_frameworks))
        stats["rejected_framework_memberships"] += len(removed_frameworks)


def apply_dmph_tree_constraints(
    features: Sequence[GISFeature],
    topology_layout_stats: Optional[Mapping[str, Any]] = None,
    contact_tolerance: float = 0.05,
) -> Dict[str, Any]:
    """Apply DMPH roots before physical snapping and endpoint selection.

    Strong identifiers seed the tree.  Named TOPOLOGY layouts provide the
    root-to-sheet crosswalk.  Physical lines inherit a single root only when
    all touching coded devices agree; otherwise the ambiguity is preserved.
    """
    raw_layout_roots = dict((topology_layout_stats or {}).get("layout_tree_roots") or {})
    layout_roots: Dict[str, Set[str]] = {
        normalise_layout_name(layout): set(map(str, roots or []))
        for layout, roots in raw_layout_roots.items()
    }
    stats: Dict[str, Any] = {
        "detected_roots": [],
        "rooted_devices": 0,
        "rooted_lines": 0,
        "ambiguous_lines": 0,
        "rejected_layout_memberships": 0,
        "rejected_framework_memberships": 0,
        "layout_tree_roots": {},
        "rejected_cross_viewport_roots": 0,
    }

    explicit_identities: Dict[int, Tuple[str, str, Optional[int]]] = {}
    all_roots: Set[str] = set()
    for feature in features:
        identity = parse_dmph_identity(_feature_corpus(feature))
        if identity:
            explicit_identities[id(feature)] = identity
            all_roots.add(identity[0])

    # A modelspace root label can be visible through both paper viewports.  In
    # this drawing the named sheet and the first DMPH family number are the
    # explicit source crosswalk (FDT-01 <-> DMPH-1.*, FDT-02 <-> DMPH-2.*).
    # Apply it only when a matching root exists; otherwise preserve the raw
    # candidates rather than fabricating a family.
    for layout, roots in list(layout_roots.items()):
        match = _FDT_LAYOUT_RE.search(layout)
        if not match:
            continue
        family = int(match.group(1))
        matched = {
            root for root in roots
            if int(root.split("-", 1)[1].split(".", 1)[0]) == family
        }
        if matched:
            stats["rejected_cross_viewport_roots"] += len(roots - matched)
            layout_roots[layout] = matched

    # Some converters omit paper-space TEXT membership.  A root's first numeric
    # family and the named FDT-N sheet form a drawing-local fallback only when
    # both tokens are actually present in this drawing.
    layouts_present = {
        normalise_layout_name(layout)
        for feature in features
        for layout in _split_values((feature.fixed_props or {}).get("TOPOLOGY_LAYOUTS"))
    }
    for root in all_roots:
        family = int(root.split("-", 1)[1].split(".", 1)[0])
        for layout in layouts_present:
            match = _FDT_LAYOUT_RE.search(layout)
            if match and int(match.group(1)) == family:
                layout_roots.setdefault(layout, set()).add(root)

    root_layouts: Dict[str, Set[str]] = defaultdict(set)
    for layout, roots in layout_roots.items():
        for root in roots:
            root_layouts[root].add(layout)
    stats["layout_tree_roots"] = {
        layout: sorted(roots) for layout, roots in sorted(layout_roots.items())
    }

    rooted_devices = []
    for feature in features:
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        identity = explicit_identities.get(id(feature))
        if identity:
            root, branch, ordinal = identity
            props["TOPOLOGY_TREE_ROOT"] = root
            props["TOPOLOGY_TREE_ROLE"] = "LEAF" if branch else "ROOT"
            props["TOPOLOGY_TREE_SOURCE"] = "SOURCE_DMPH_IDENTIFIER"
            if branch:
                props["TOPOLOGY_BRANCH"] = branch
                props["TOPOLOGY_BRANCH_INDEX"] = ordinal
                props["TOPOLOGY_PARENT_REF"] = root
            _filter_layout_fields(props, root_layouts.get(root, set()), stats)
            feature.fixed_props = props
            rooted_devices.append(feature)
            stats["rooted_devices"] += 1
            continue

        if str(props.get("TYPE") or "").upper() == "FDT":
            fdt_match = _FDT_CODE_RE.search(str(props.get("CODE") or feature.instance_id or ""))
            if fdt_match:
                layout = normalise_layout_name(f"FDT-{int(fdt_match.group(1)):02d} TOPOLOGY")
                roots = layout_roots.get(layout, set())
                if len(roots) == 1:
                    root = next(iter(roots))
                    props["TOPOLOGY_TREE_ROOT"] = root
                    props["TOPOLOGY_TREE_ROLE"] = "ROOT"
                    props["TOPOLOGY_TREE_SOURCE"] = "NAMED_TOPOLOGY_LAYOUT_ROOT_LABEL"
                    _filter_layout_fields(props, {layout}, stats)
                    feature.fixed_props = props
                    rooted_devices.append(feature)
                    stats["rooted_devices"] += 1

    # Lines inherit a root from agreeing source symbol contacts.  Viewport-only
    # roots remain candidates and are never promoted to a physical network edge.
    for feature in features:
        if feature.standard_code not in {"4203011", "4204011"}:
            continue
        if feature.geometry is None or feature.geometry.is_empty:
            continue
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        touching_roots: Set[str] = set()
        touching_branches: Set[str] = set()
        for device in rooted_devices:
            if device.geometry is None or device.geometry.is_empty:
                continue
            probe = _symbol_probe(device)
            if probe is None or feature.geometry.distance(probe) > contact_tolerance:
                continue
            root = str((device.fixed_props or {}).get("TOPOLOGY_TREE_ROOT") or "")
            if root:
                touching_roots.add(root)
            branch = str((device.fixed_props or {}).get("TOPOLOGY_BRANCH") or "")
            if root and branch:
                touching_branches.add(f"{root}:{branch}")

        if len(touching_roots) == 1:
            root = next(iter(touching_roots))
            props["TOPOLOGY_TREE_ROOT"] = root
            props["TOPOLOGY_TREE_ROOTS"] = root
            props["TOPOLOGY_TREE_ROLE"] = "EDGE"
            props["TOPOLOGY_TREE_SOURCE"] = "SOURCE_SYMBOL_CONTACT"
            if touching_branches:
                props["TOPOLOGY_BRANCHES"] = "|".join(sorted(touching_branches))
            _filter_layout_fields(props, root_layouts.get(root, set()), stats)
            stats["rooted_lines"] += 1
        elif len(touching_roots) > 1:
            props["TOPOLOGY_TREE_ROOTS"] = "|".join(sorted(touching_roots))
            props["TOPOLOGY_TREE_STATUS"] = "MULTI_ROOT_PHYSICAL_CONTACT_REVIEW"
            stats["ambiguous_lines"] += 1
        else:
            candidate_roots = {
                root
                for layout in _split_values(props.get("TOPOLOGY_LAYOUTS"))
                for root in layout_roots.get(normalise_layout_name(layout), set())
            }
            if candidate_roots:
                props["TOPOLOGY_TREE_ROOTS"] = "|".join(sorted(candidate_roots))
                props["TOPOLOGY_TREE_STATUS"] = "VIEWPORT_CANDIDATE_ONLY"
        feature.fixed_props = props

    stats["detected_roots"] = sorted(all_roots)
    return stats
