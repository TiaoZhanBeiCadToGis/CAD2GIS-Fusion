# -*- coding: utf-8 -*-
"""Morocco FTTH routing-plan cleanup and deterministic topology repair.

The drawing may contain a geographic routing plan and a separate rack/fibre
schematic.  The schematic is evidence, never output geometry.  This module
normalises the surviving business objects, snaps cable/infrastructure ends to
equipment centres, and derives an infrastructure carrier for every cable so
the final eight-layer GIS follows the reference QGIS projects.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import replace
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.ops import linemerge, polygonize, substring, unary_union

from .models import CADPrimitive, GISFeature
from .delivery_overrides import profile_source_conflict
from .topology_tree import feature_topology_roots, topology_compatible


BUSINESS_LAYER_BY_CODE = {
    "4101011": "IMB",
    "4102011": "SITE",
    "4103011": "BOITE",
    "4104011": "PTECH",
    "4105011": "BOITE",
    "4203011": "CABLE",
    "4204011": "INFRASTRUCTURE",
    "4304011": "ZPM",
    "4305011": "ZNRO",
}
BUSINESS_LAYERS = tuple(dict.fromkeys(BUSINESS_LAYER_BY_CODE.values()))
NON_PHYSICAL_ROLES = {
    "TABLE", "MATERIAL_TABLE", "LEGEND", "FRAME", "TITLE_BLOCK",
    "REFERENCE_LEADER", "DETAIL_LAYOUT",
    "INTERNAL_SCHEMATIC", "SCHEMATIC_ZONE",
}

_PB_RE = re.compile(r"\bP?B[O0]?[- _]?(\d{2,6})\b", re.I)
_BJ_RE = re.compile(r"\bBJ[- _]?0*(\d{1,5})\b", re.I)
_CAPACITY_RE = re.compile(r"\b(12|24|48|64|72|96|144)\s*(?:C|CL|FO)?\b", re.I)
_DMPH_SOURCE_ASSET_RE = re.compile(
    r"\b(?:EXT\.)?MR[.\-_ ]+[A-Z0-9.\-_]*P\d{2,4}\b"
    r"|\bDMPH[-.\-_ ]*\d+[.\-_ ]*\d+[.\-_ ]*[A-Z]\d{2}\b",
    re.I,
)
_DMPH_TERMINAL_RE = re.compile(
    r"\bDMPH[-.\-_ ]*\d+[.\-_ ]*\d+[.\-_ ]*[A-Z]\d{2}\b",
    re.I,
)


def _role(item: CADPrimitive) -> str:
    return str((getattr(item, "block_attrs", {}) or {}).get("layout_role") or "")


def physical_annotations(annotations: Iterable[CADPrimitive]) -> List[CADPrimitive]:
    return [a for a in annotations if _role(a) not in NON_PHYSICAL_ROLES]


def _framework_ids(feature: GISFeature) -> set:
    """Read stable topology-layout memberships from GIS fixed fields."""
    value = (feature.fixed_props or {}).get("TOPOLOGY_FRAMEWORK_IDS")
    if isinstance(value, (list, tuple, set)):
        return {str(item) for item in value if str(item)}
    return {item for item in str(value or "").split("|") if item}


def _shared_framework_candidates(
    anchor: GISFeature, candidates: Iterable[GISFeature]
) -> List[GISFeature]:
    anchor_ids = _framework_ids(anchor)
    if not anchor_ids:
        return []
    return [candidate for candidate in candidates if anchor_ids & _framework_ids(candidate)]


def _shared_tree_candidates(
    anchor: GISFeature, candidates: Iterable[GISFeature]
) -> List[GISFeature]:
    """Prefer a DMPH rooted-tree match before paper-layout components."""
    anchor_roots = feature_topology_roots(anchor)
    if anchor_roots:
        rooted = [
            candidate for candidate in candidates
            if anchor_roots & feature_topology_roots(candidate)
        ]
        if rooted:
            return rooted
    return _shared_framework_candidates(anchor, candidates)


NON_OPTICAL_CABLE_TOPOLOGY_ROLES = {
    "NON_ROUTING_SUPPORT",  # legacy value retained for old manifests
    "NON_OPTICAL_SUPPORT",
    "NON_OPTICAL_ROUTE",
}


def _is_optical_cable(feature: GISFeature) -> bool:
    """Return true only for CABLE records allowed in the optical graph."""
    if feature.standard_code != "4203011":
        return False
    role = str((feature.fixed_props or {}).get("TOPOLOGY_ROLE") or "").upper()
    return role not in NON_OPTICAL_CABLE_TOPOLOGY_ROLES


def collapse_retraced_network_routes(
    features: List[GISFeature],
    anchor_tolerance: float = 1.5,
    retrace_tolerance: float = 2.0,
) -> Dict[str, Any]:
    """Turn CAD out-and-back route walks into a unique branched line graph.

    Some source cable polylines follow a corridor as an out-and-back walk: a
    branch is traced outwards, retraced about one metre to the side, and the
    same polyline then continues along another branch. This collapse describes
    the physical corridor, not optical splices or a root fan-out. Preserve the
    original walk so device-link assembly can verify its actual continuity;
    a returning optical cable can legitimately reuse the same corridor.

    Source PTECH/BOITE/SITE points are the drawing's explicit graph anchors.
    Consecutive anchor spans form undirected edges; a reversed duplicate keeps
    the occurrence whose endpoints best coincide with the source anchors.
    The resulting graph is emitted as maximal, non-backtracking LineStrings.
    Source HANDLE and all semantic evidence remain on every derived part.
    """

    stats: Dict[str, Any] = {
        "scanned_routes": 0,
        "repaired_routes": 0,
        "output_parts": 0,
        "collapsed_duplicate_edges": 0,
        "rejected_distant_retraces": 0,
        "source_handles": [],
    }
    if anchor_tolerance <= 0 or retrace_tolerance <= 0:
        return stats

    anchors = [
        feature for feature in features
        if feature.standard_code in {"4102011", "4103011", "4104011", "4105011"}
        and feature.geometry is not None
        and feature.geometry.geom_type == "Point"
        and not feature.geometry.is_empty
    ]

    def anchor_rank(feature: GISFeature) -> Tuple[int, str]:
        props = feature.fixed_props or {}
        subtype = str(props.get("TYPE") or "").upper()
        priority = 0 if subtype == "FDT" else (
            1 if feature.standard_code in {"4103011", "4105011"} else (
                2 if feature.standard_code == "4102011" else 3
            )
        )
        identity = str(
            props.get("CODE")
            or feature.instance_id
            or (f"HANDLE:{feature.handle}" if feature.handle else "")
        )
        return priority, identity

    def nearest_anchor(route: GISFeature, point: Point):
        candidates = []
        for anchor in anchors:
            if not topology_compatible(route, anchor):
                continue
            distance = float(point.distance(anchor.geometry))
            if distance <= anchor_tolerance:
                priority, identity = anchor_rank(anchor)
                candidates.append((distance, priority, identity, anchor))
        if not candidates:
            return None
        _, _, identity, anchor = min(candidates, key=lambda item: item[:3])
        # Co-located source objects share one graph node.  The selected
        # identity is only the semantic endpoint label; geometry is authoritative.
        key = (
            round(float(anchor.geometry.x) / anchor_tolerance, 6),
            round(float(anchor.geometry.y) / anchor_tolerance, 6),
        )
        return key, identity, anchor.geometry

    rebuilt: List[GISFeature] = []
    for route in features:
        if not _is_optical_cable(route):
            rebuilt.append(route)
            continue
        geometry = route.geometry
        if geometry is None or geometry.is_empty or geometry.geom_type != "LineString":
            rebuilt.append(route)
            continue
        stats["scanned_routes"] += 1
        source_coords = list(geometry.coords)
        if len(source_coords) < 4:
            rebuilt.append(route)
            continue

        # One occurrence can cover two adjacent vertices around a block/pole
        # symbol, but a later occurrence of the same node is a real return trip.
        occurrences = []
        for index, coordinate in enumerate(source_coords):
            matched = nearest_anchor(route, Point(coordinate))
            if matched is None:
                continue
            key, identity, anchor_point = matched
            if (
                occurrences
                and occurrences[-1]["key"] == key
                and index <= occurrences[-1]["end"] + 1
            ):
                occurrences[-1]["end"] = index
                continue
            occurrences.append({
                "key": key,
                "identity": identity,
                "point": anchor_point,
                "start": index,
                "end": index,
            })
        if len(occurrences) < 3:
            rebuilt.append(route)
            continue

        props = route.fixed_props if isinstance(route.fixed_props, dict) else {}
        if occurrences[0]["start"] > 0:
            occurrences.insert(0, {
                "key": ("START", id(route)),
                "identity": str(props.get("ORIGINE") or ""),
                "point": Point(source_coords[0]),
                "start": 0,
                "end": 0,
            })
        if occurrences[-1]["end"] < len(source_coords) - 1:
            occurrences.append({
                "key": ("END", id(route)),
                "identity": str(props.get("EXTREMITE") or ""),
                "point": Point(source_coords[-1]),
                "start": len(source_coords) - 1,
                "end": len(source_coords) - 1,
            })

        edge_by_pair = {}
        duplicate_edges = 0
        rejected_distant = 0
        for left, right in zip(occurrences, occurrences[1:]):
            if left["key"] == right["key"]:
                continue
            span_coords = [tuple(left["point"].coords[0])]
            span_coords.extend(source_coords[left["end"] + 1:right["start"]])
            span_coords.append(tuple(right["point"].coords[0]))
            clean_coords = [span_coords[0]]
            for coordinate in span_coords[1:]:
                if coordinate != clean_coords[-1]:
                    clean_coords.append(coordinate)
            if len(clean_coords) < 2:
                continue
            endpoint_error = (
                Point(source_coords[left["end"]]).distance(left["point"])
                + Point(source_coords[right["start"]]).distance(right["point"])
            )
            pair = frozenset((left["key"], right["key"]))
            candidate = {
                "a": left["key"], "b": right["key"],
                "a_identity": left["identity"], "b_identity": right["identity"],
                "coords": clean_coords,
                "geometry": LineString(clean_coords),
                "score": float(endpoint_error),
            }
            previous = edge_by_pair.get(pair)
            if previous is None:
                edge_by_pair[pair] = candidate
            else:
                # Repeated endpoints alone are insufficient: a real loop can
                # leave and re-enter the same two assets via a distant street.
                # APD's CAD tree walk is specifically an opposite-direction,
                # narrow offset trace of the same corridor.
                reversed_direction = (
                    previous["a"] == candidate["b"]
                    and previous["b"] == candidate["a"]
                )
                corridor_distance = previous["geometry"].hausdorff_distance(
                    candidate["geometry"]
                )
                if not reversed_direction or corridor_distance > retrace_tolerance:
                    rejected_distant += 1
                    continue
                duplicate_edges += 1
                if candidate["score"] < previous["score"]:
                    edge_by_pair[pair] = candidate
        if rejected_distant:
            stats["rejected_distant_retraces"] += rejected_distant
            rebuilt.append(route)
            continue
        if duplicate_edges == 0:
            rebuilt.append(route)
            continue

        edges = list(edge_by_pair.values())
        adjacency = defaultdict(list)
        identities = {}
        for edge_index, edge in enumerate(edges):
            adjacency[edge["a"]].append(edge_index)
            adjacency[edge["b"]].append(edge_index)
            identities.setdefault(edge["a"], edge["a_identity"])
            identities.setdefault(edge["b"], edge["b_identity"])

        visited = set()
        paths = []

        def walk(start_node, first_edge):
            path_coords = []
            current_node = start_node
            edge_index = first_edge
            while edge_index not in visited:
                edge = edges[edge_index]
                visited.add(edge_index)
                if edge["a"] == current_node:
                    oriented = edge["coords"]
                    next_node = edge["b"]
                else:
                    oriented = list(reversed(edge["coords"]))
                    next_node = edge["a"]
                path_coords.extend(oriented if not path_coords else oriented[1:])
                current_node = next_node
                if len(adjacency[current_node]) != 2:
                    break
                remaining = [item for item in adjacency[current_node] if item not in visited]
                if not remaining:
                    break
                edge_index = remaining[0]
            return start_node, current_node, path_coords

        for node in sorted(adjacency, key=str):
            if len(adjacency[node]) == 2:
                continue
            for edge_index in adjacency[node]:
                if edge_index not in visited:
                    paths.append(walk(node, edge_index))
        for edge_index, edge in enumerate(edges):
            if edge_index not in visited:
                paths.append(walk(edge["a"], edge_index))

        valid_paths = [path for path in paths if len(path[2]) >= 2]
        original_wkt = geometry.wkt
        for part_index, (start_node, end_node, path_coords) in enumerate(valid_paths, 1):
            part_props = dict(props)
            part_props["SOURCE_ROUTE_HANDLE"] = str(route.handle or "")
            part_props["SOURCE_ROUTE_PART"] = part_index
            part_props["SOURCE_ROUTE_PART_COUNT"] = len(valid_paths)
            part_props["GEOMETRY_REPAIR"] = "COLLAPSE_RETRACED_CORRIDOR_TO_TREE"
            part_props["RETRACED_EDGE_COUNT"] = duplicate_edges
            part_props["ORIGINAL_ROUTE_WKT"] = original_wkt
            if identities.get(start_node):
                part_props["ORIGINE"] = identities[start_node]
            if identities.get(end_node):
                part_props["EXTREMITE"] = identities[end_node]
            part = replace(
                route,
                geometry=LineString(path_coords),
                instance_id=(
                    f"{route.instance_id}:R{part_index:02d}"
                    if route.instance_id else f"{route.handle}:R{part_index:02d}"
                ),
                fixed_props=part_props,
            )
            rebuilt.append(part)

        stats["repaired_routes"] += 1
        stats["output_parts"] += len(valid_paths)
        stats["collapsed_duplicate_edges"] += duplicate_edges
        stats["source_handles"].append(str(route.handle or ""))

    features[:] = rebuilt
    return stats


def _symbol_footprint(feature: GISFeature):
    """Return the source symbol envelope without changing business geometry."""
    attrs = _json_object(feature.block_attrs_json)
    bounds = attrs.get("symbol_bounds")
    if not isinstance(bounds, list) or len(bounds) != 4:
        return None
    try:
        values = [float(value) for value in bounds]
    except (TypeError, ValueError):
        return None
    if values[2] <= values[0] or values[3] <= values[1]:
        return None
    return box(*values)


def derive_immeubles_from_annotations(
    features: List[GISFeature],
    annotations: Sequence[CADPrimitive],
    source_file: str,
    source_crs: Optional[int],
) -> Dict[str, Any]:
    """Legacy opt-in recovery of explicitly confirmed ``Imm NN`` buildings.

    A room/grid caption is not sufficient evidence by itself; the main
    pipeline therefore disables this routine unless a drawing profile has
    explicitly established that these labels denote real building assets.
    Duplicate numbers are reported and skipped.
    """
    pattern = re.compile(r"^\s*Imm\s*0*(\d{1,3})\s*$", re.I)
    existing = {
        str((feature.fixed_props or {}).get("CODE") or "").upper()
        for feature in features if BUSINESS_LAYER_BY_CODE.get(feature.standard_code) == "IMB"
    }
    matches: Dict[int, List[CADPrimitive]] = defaultdict(list)
    for annotation in physical_annotations(annotations):
        match = pattern.match(str(annotation.text_content or ""))
        if match and annotation.geometry is not None and not annotation.geometry.is_empty:
            matches[int(match.group(1))].append(annotation)
    added, duplicates = 0, []
    for number, items in sorted(matches.items()):
        code = f"IMM-{number:02d}"
        if len(items) != 1 or code in existing:
            duplicates.append(code)
            continue
        annotation = items[0]
        point = annotation.geometry if annotation.geometry.geom_type == "Point" else annotation.geometry.centroid
        features.append(GISFeature(
            handle=f"IMB-{annotation.handle}", feature_type="IMB",
            standard_code="4101011", ext_code=1, geometry=point,
            layer="IMB", source_file=source_file, confidence=0.99,
            category_type="thing", instance_id=code, source_crs=source_crs,
            fixed_props={
                "CODE": code, "NOM_BATIMENT": f"Imm {number:02d}",
                "DISPLAY_LABEL": code, "LABEL_SOURCE": "SOURCE_TEXT_IMM",
                "LABEL_CONFIDENCE": 0.99, "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
                "SOURCE_HANDLE": annotation.handle, "SOURCE_LAYER": annotation.layer,
            },
        ))
        existing.add(code)
        added += 1
    return {"matched_labels": sum(map(len, matches.values())), "added": added, "duplicates": duplicates}


def derive_ptech_review_candidates(
    features: Sequence[GISFeature], source_file: str, source_crs: Optional[int]
) -> List[GISFeature]:
    """Create review-only PTECH candidates at BOITE positions.

    Candidate IDs are technical audit identifiers, never official business
    CODEs.  If a formal PTECH already coincides with a BOITE, no candidate is
    produced for that BOITE.
    """
    poles = [item for item in features if BUSINESS_LAYER_BY_CODE.get(item.standard_code) == "PTECH"]
    result: List[GISFeature] = []
    for box_feature in features:
        if BUSINESS_LAYER_BY_CODE.get(box_feature.standard_code) != "BOITE":
            continue
        geometry = box_feature.geometry
        if geometry is None or geometry.is_empty:
            continue
        point = geometry if geometry.geom_type == "Point" else geometry.representative_point()
        if any(pole.geometry is not None and pole.geometry.distance(point) <= 1e-6 for pole in poles):
            continue
        source_handle = str((box_feature.fixed_props or {}).get("SOURCE_HANDLE") or box_feature.handle)
        candidate_id = "PTECH-CAND-" + re.sub(r"[^A-Za-z0-9]", "", source_handle)[-12:]
        result.append(GISFeature(
            handle=candidate_id, feature_type="PTECH_CANDIDATE", standard_code="",
            geometry=point, layer="PTECH_CANDIDATE", source_file=source_file,
            confidence=0.5, category_type="thing", instance_id=None,
            source_crs=source_crs, fixed_props={
                "CANDIDATE_ID": candidate_id, "REVIEW_STATUS": "PENDING",
                "REVIEW_REASON": "BOITE_POSITION_REQUIRES_PTECH_CONFIRMATION",
                "SOURCE_OBJECT_CODE": (box_feature.fixed_props or {}).get("CODE"),
                "SOURCE_HANDLE": source_handle,
            },
        ))
    return result


def extract_schematic_hints(annotations: Iterable[CADPrimitive]) -> Dict[str, Any]:
    """Mine identifiers/capacities from the schematic without exporting it."""
    texts: List[str] = []
    codes: set[str] = set()
    capacities: set[int] = set()
    for annotation in annotations:
        if _role(annotation) not in {"INTERNAL_SCHEMATIC", "SCHEMATIC_ZONE"}:
            continue
        text = str(annotation.text_content or "").strip()
        if not text:
            continue
        texts.append(text)
        for match in _PB_RE.finditer(text):
            codes.add(f"PB{match.group(1)}")
        for match in _BJ_RE.finditer(text):
            codes.add(f"BJ{int(match.group(1)):02d}")
        for match in _CAPACITY_RE.finditer(text):
            capacities.add(int(match.group(1)))
    return {
        "annotation_count": len(texts),
        "codes": sorted(codes),
        "capacities": sorted(capacities),
    }


def _labels(feature: GISFeature) -> List[str]:
    try:
        values = json.loads(feature.text_labels_json or "[]")
    except (TypeError, ValueError):
        return []
    return [str(value).strip() for value in values if str(value).strip()]


def _raw_identifier(feature: GISFeature) -> str:
    props = feature.fixed_props or {}
    for value in (
        props.get("ORIGINAL_ID"), props.get("CODE"), feature.instance_id,
        *(_labels(feature)),
    ):
        value = str(value or "").strip()
        if value:
            return value
    return ""


def _all_identifier_evidence(feature: GISFeature) -> str:
    """Return all source strings used for exact identifier extraction.

    The first-value helper above is retained for backwards-compatible Morocco
    parsing.  Indonesia often stores the useful code in a nearby label while
    the first value is only a generic layer/type name, so exact matching must
    inspect every source field without manufacturing a sequence number.
    """
    props = feature.fixed_props or {}
    values = [
        props.get("ORIGINAL_ID"), props.get("CODE"), feature.instance_id,
        feature.layer, *(_labels(feature)),
    ]
    return " | ".join(str(value).strip() for value in values if str(value or "").strip())


def _nearest_annotation_text(
    feature: GISFeature,
    annotations: Sequence[CADPrimitive],
    pattern: re.Pattern,
    max_distance: float,
) -> Optional[re.Match]:
    if feature.geometry is None or feature.geometry.is_empty:
        return None
    best: Tuple[float, Optional[re.Match]] = (float("inf"), None)
    for annotation in annotations:
        text = str(annotation.text_content or "")
        match = pattern.search(text)
        if not match or annotation.geometry is None or annotation.geometry.is_empty:
            continue
        distance = float(feature.geometry.distance(annotation.geometry))
        if distance <= max_distance and distance < best[0]:
            best = (distance, match)
    return best[1]


def _set_code(
    feature: GISFeature,
    code: str,
    original: str = "",
    source_confirmed: bool = True,
) -> None:
    props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
    if profile_source_conflict(feature, "CODE", props.get("CODE"), code, "SOURCE_IDENTIFIER_NORMALIZATION"):
        feature.instance_id = str(props["CODE"])
        return
    prior_label_source = str(props.get("LABEL_SOURCE") or "")
    if original and original != code:
        props["ORIGINAL_ID"] = original
    props["CODE"] = code
    props["DISPLAY_LABEL"] = code
    if prior_label_source.startswith(("SOURCE_HANDLE_", "SOURCE_SAME_LAYER_")):
        props["LABEL_SOURCE"] = prior_label_source
    else:
        props["LABEL_SOURCE"] = "SOURCE_IDENTIFIER" if source_confirmed else "DETERMINISTIC_FALLBACK"
    props["LABEL_CONFIDENCE"] = 1.0 if source_confirmed else 0.55
    props["SEMANTIC_STATUS"] = "SOURCE_CONFIRMED" if source_confirmed else "INFERRED_REVIEW"
    feature.fixed_props = props
    feature.instance_id = code


def _clear_unconfirmed_identifier(feature: GISFeature, props: Dict[str, Any]) -> None:
    if profile_source_conflict(feature, "CODE", props.get("CODE"), None, "UNRECOGNIZED_IDENTIFIER_PATTERN"):
        feature.instance_id = str(props["CODE"])
        return
    props.pop("CODE", None)
    props.pop("DISPLAY_LABEL", None)
    feature.instance_id = None


def _normalise_source_asset_code(value: str) -> str:
    """Keep an operator identifier intact apart from harmless whitespace."""
    return re.sub(r"\s+", "", str(value or "").strip().upper())


def _hex_handle(value: Any) -> Optional[int]:
    token = str(value or "").strip()
    if not re.fullmatch(r"[0-9A-Fa-f]+", token):
        return None
    try:
        return int(token, 16)
    except ValueError:
        return None


def _source_layer(feature: GISFeature) -> str:
    props = feature.fixed_props or {}
    return str(props.get("SOURCE_LAYER") or feature.layer or "").strip().upper()


def _confirmed_existing_code(props: Dict[str, Any]) -> str:
    """Return a formal existing CODE only when its provenance is explicit.

    A bare CODE may be an intermediate label or a classifier guess, so the
    identifier normalizer must keep rejecting it.  CODE_SOURCE plus a confirmed
    CODE_STATUS is the project-wide evidence contract used by project profiles
    and manual overrides for an already-approved identifier.
    """
    code = str(props.get("CODE") or "").strip()
    source = str(props.get("CODE_SOURCE") or "").strip().upper()
    status = str(props.get("CODE_STATUS") or "").strip().upper()
    if (
        code
        and source not in {"", "UNAVAILABLE", "ASSISTED_STABLE_KEY"}
        and status in {"CONFIRMED", "SOURCE_CONFIRMED"}
    ):
        return code
    return ""


def _canonical_source_layer(value: Any) -> str:
    """Compare CAD source layers without losing the original layer value.

    Some exports append the purely descriptive `` DWG`` suffix to assembled
    source objects while their nearby source text stays on the unsuffixed
    layer (for example ``FAT DWG`` versus ``FAT``).  This is not a semantic
    layer difference.  Only this generic exporter suffix is ignored; arbitrary
    drawing layers are never merged.
    """
    token = re.sub(r"\s+", " ", str(value or "").strip().upper())
    return re.sub(r"\s+DWG$", "", token).strip()


def _annotation_point(annotation: CADPrimitive) -> Optional[Point]:
    geometry = annotation.geometry
    if geometry is None or geometry.is_empty:
        return None
    return geometry if geometry.geom_type == "Point" else geometry.centroid


def _assign_source_identifiers(
    features: Sequence[GISFeature],
    annotations: Sequence[CADPrimitive],
    *,
    asset_pattern: re.Pattern,
    terminal_pattern: re.Pattern,
    pole_layer_pattern: re.Pattern,
    terminal_max_distance: float = 18.0,
    pole_max_distance: float = 30.0,
) -> Dict[str, int]:
    """Attach displaced model-space IDs without cross-branch nearest swaps.

    The APD deliberately places FAT and pole labels well away from their
    symbols.  Matching therefore uses adjacent source HANDLE first, followed
    by class-compatible, same-layer, one-to-one proximity.  No identifier is
    generated when those source constraints do not produce a unique match.
    """
    source_annotations = []
    for annotation in annotations:
        text = str(annotation.text_content or "").strip()
        # Legend examples use placeholders such as MR.XXX.P001.  They are a
        # symbol/type codebook, never asset identifiers for the physical map.
        if "XXX" in text.upper():
            continue
        match = asset_pattern.search(text)
        point = _annotation_point(annotation)
        if not match or point is None:
            continue
        source_annotations.append({
            "annotation": annotation,
            "match": match.group(0),
            "point": point,
            "layer": str(annotation.layer or "").strip().upper(),
            "handle": _hex_handle(annotation.handle),
        })

    targets = []
    for feature in features:
        props = feature.fixed_props or {}
        subtype = str(props.get("TYPE") or props.get("NATURE") or "").upper()
        if feature.geometry is None or feature.geometry.is_empty:
            continue
        if feature.standard_code in {"4103011", "4105011"} and subtype == "FAT":
            kind, max_distance = "FAT", terminal_max_distance
        elif feature.standard_code == "4104011" and pole_layer_pattern.search(
            _source_layer(feature)
        ):
            kind, max_distance = "POLE", pole_max_distance
        else:
            continue
        targets.append({
            "feature": feature,
            "kind": kind,
            "point": feature.geometry.centroid,
            "layer": _source_layer(feature),
            "handle": _hex_handle(feature.handle),
            "max_distance": max_distance,
        })

    def compatible(target: Dict[str, Any], candidate: Dict[str, Any]) -> bool:
        if (
            target["layer"]
            and _canonical_source_layer(candidate["layer"])
            != _canonical_source_layer(target["layer"])
        ):
            return False
        is_fat_text = bool(terminal_pattern.search(candidate["match"]))
        return is_fat_text if target["kind"] == "FAT" else not is_fat_text

    assigned_features: set[int] = set()
    assigned_annotations: set[int] = set()
    stats = {"handle_adjacent": 0, "one_to_one_nearest": 0, "unresolved": 0}

    def assign(target_index: int, annotation_index: int, evidence: str) -> None:
        target = targets[target_index]
        candidate = source_annotations[annotation_index]
        feature = target["feature"]
        code = _normalise_source_asset_code(candidate["match"])
        _set_code(feature, code, candidate["match"], source_confirmed=True)
        props = feature.fixed_props or {}
        props["LABEL_SOURCE"] = evidence
        props["LABEL_SOURCE_HANDLE"] = str(candidate["annotation"].handle or "")
        props["LABEL_SOURCE_LAYER"] = str(candidate["annotation"].layer or "")
        props["LABEL_DISTANCE"] = round(
            float(target["point"].distance(candidate["point"])), 4
        )
        feature.fixed_props = props
        assigned_features.add(target_index)
        assigned_annotations.add(annotation_index)
        key = "handle_adjacent" if evidence == "SOURCE_HANDLE_ADJACENT_TEXT" else "one_to_one_nearest"
        stats[key] += 1

    # AutoCAD commonly creates the label directly after its source block.
    for target_index, target in enumerate(targets):
        if target["handle"] is None:
            continue
        candidates = [
            index for index, candidate in enumerate(source_annotations)
            if compatible(target, candidate)
            and candidate["handle"] == target["handle"] + 1
            and target["point"].distance(candidate["point"]) <= target["max_distance"]
        ]
        if len(candidates) == 1:
            assign(target_index, candidates[0], "SOURCE_HANDLE_ADJACENT_TEXT")

    ranked = []
    for target_index, target in enumerate(targets):
        if target_index in assigned_features:
            continue
        for annotation_index, candidate in enumerate(source_annotations):
            if annotation_index in assigned_annotations or not compatible(target, candidate):
                continue
            distance = float(target["point"].distance(candidate["point"]))
            if distance <= target["max_distance"]:
                ranked.append((distance, str(target["feature"].handle), target_index, annotation_index))
    for _distance, _handle, target_index, annotation_index in sorted(ranked):
        if target_index in assigned_features or annotation_index in assigned_annotations:
            continue
        assign(target_index, annotation_index, "SOURCE_SAME_LAYER_ONE_TO_ONE_TEXT")

    stats["unresolved"] = len(targets) - len(assigned_features)
    return stats


def _assign_layout_root_identifiers(
    features: Sequence[GISFeature],
) -> int:
    """Resolve FDT names from named TOPOLOGY layout membership only."""
    pending: Dict[int, Tuple[GISFeature, set[str]]] = {}
    for index, feature in enumerate(features):
        props = feature.fixed_props or {}
        if feature.standard_code not in {"4103011", "4105011"}:
            continue
        if str(props.get("TYPE") or "").upper() != "FDT":
            continue
        layouts = str(props.get("TOPOLOGY_LAYOUTS") or "").split("|")
        candidates = {
            match.group(1).upper()
            for layout in layouts
            for match in [re.search(r"\b(FDT[-_ ]*\d+)\s+TOPOLOGY\b", layout, re.I)]
            if match
        }
        if candidates:
            pending[index] = (feature, candidates)

    assigned_names: set[str] = set()
    assigned_count = 0
    changed = True
    while changed:
        changed = False
        for index, (feature, candidates) in list(pending.items()):
            remaining = candidates - assigned_names
            if len(remaining) != 1:
                continue
            name = re.sub(r"[_ ]+", "-", next(iter(remaining)))
            _set_code(feature, name, name, source_confirmed=True)
            props = feature.fixed_props or {}
            props["LABEL_SOURCE"] = "NAMED_TOPOLOGY_LAYOUT_MEMBERSHIP"
            props["FDT_LAYOUT_CANDIDATES"] = "|".join(sorted(candidates))
            feature.fixed_props = props
            assigned_names.add(name)
            assigned_count += 1
            del pending[index]
            changed = True
    return assigned_count


def _json_object(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    try:
        decoded = json.loads(value or "{}")
        return decoded if isinstance(decoded, dict) else {}
    except (TypeError, ValueError):
        return {}


def _insert_vertex(line: LineString, point: Point, tolerance: float = 1e-8) -> LineString:
    """Insert a projected device point into the nearest line segment."""
    coords = list(line.coords)
    if any(Point(coord).distance(point) <= tolerance for coord in coords):
        return line
    best_index = 0
    best_distance = float("inf")
    for index in range(len(coords) - 1):
        distance = LineString([coords[index], coords[index + 1]]).distance(point)
        if distance < best_distance:
            best_index = index
            best_distance = distance
    coords.insert(best_index + 1, tuple(point.coords[0]))
    return LineString(coords)


def _move_matching_vertex(
    line: LineString,
    old_point: Point,
    new_point: Point,
    tolerance: float = 1e-6,
) -> LineString:
    """Move only route vertices already coincident with a business point."""
    if line is None or line.is_empty or line.geom_type != "LineString":
        return line
    coords = list(line.coords)
    replacement = (float(new_point.x), float(new_point.y))
    changed = False
    for index, coord in enumerate(coords):
        if Point(coord).distance(old_point) <= tolerance:
            coords[index] = replacement
            changed = True
    if not changed:
        return _insert_vertex(line, new_point)
    compact = [coords[0]]
    for coord in coords[1:]:
        if coord != compact[-1]:
            compact.append(coord)
    return LineString(compact) if len(compact) >= 2 else line


def _move_matching_route_node(
    line: LineString,
    old_point: Point,
    new_point: Point,
    tolerance: float = 1e-6,
) -> Tuple[LineString, bool, bool]:
    """Move evidence-inserted route vertices to the final device mount.

    ``align_pbos_to_cables`` inserts the selected device projection as a
    vertex on the exact source-HANDLE route.  A later support-colocation pass
    may move the device to its pole.  Moving every matching coordinate in one
    route part preserves the evidenced attachment for both terminal and
    intermediate devices while refusing closed rings.

    The final boolean reports whether the moved vertex was a line endpoint so
    callers can keep the historical tail-repair audit counter separate from
    interior attachment repairs.
    """
    if line is None or line.is_empty or line.geom_type != "LineString":
        return line, False, False
    coords = list(line.coords)
    matches = [
        index for index, coordinate in enumerate(coords)
        if Point(coordinate).distance(old_point) <= tolerance
    ]
    if not matches or line.is_ring:
        return line, False, False
    is_endpoint = all(index in {0, len(coords) - 1} for index in matches)
    replacement = (float(new_point.x), float(new_point.y))
    for match_index in matches:
        coords[match_index] = replacement
    compact = [coords[0]]
    for coordinate in coords[1:]:
        if coordinate != compact[-1]:
            compact.append(coordinate)
    if len(compact) < 2:
        return line, False, False
    candidate = LineString(compact)
    if (
        candidate.is_empty
        or candidate.length <= tolerance
        or (line.is_simple and not candidate.is_simple)
    ):
        return line, False, False
    return candidate, True, is_endpoint


def _derived_carrier_source_handles(feature: GISFeature) -> set[str]:
    """Return explicit source-cable handles for an evidence-linked carrier.

    Only infrastructure created from identified cable geometry is eligible.
    Source-drawn support such as Sling Wire therefore cannot be pulled merely
    because it crosses the same device point.
    """
    if feature.standard_code != "4204011":
        return set()
    props = feature.fixed_props or {}
    if str(props.get("SEMANTIC_STATUS") or "").upper() not in {
        "DERIVED_FROM_CABLE",
        "DERIVED_CONFIRMED_ENCASEMENT",
    }:
        return set()
    handles = {
        str(props.get("SOURCE_CABLE_HANDLE") or "").strip(),
    }
    raw_handles = props.get("SOURCE_CABLE_HANDLES")
    if isinstance(raw_handles, (list, tuple, set)):
        handles.update(str(item).strip() for item in raw_handles)
    elif str(raw_handles or "").strip():
        try:
            decoded = json.loads(str(raw_handles))
        except (TypeError, ValueError, json.JSONDecodeError):
            decoded = [item.strip() for item in str(raw_handles).split(",")]
        if isinstance(decoded, (list, tuple, set)):
            handles.update(str(item).strip() for item in decoded)
    return {handle for handle in handles if handle}


def _business_anchor_points(features: Sequence[GISFeature]) -> List[Point]:
    """Business point/centroid anchors used to select the true boundary face."""
    anchors: List[Point] = []
    for feature in features:
        if feature.standard_code not in {
            "4101011", "4102011", "4103011", "4104011", "4105011",
        }:
            continue
        geometry = feature.geometry
        if geometry is None or geometry.is_empty:
            continue
        anchors.append(geometry if geometry.geom_type == "Point" else geometry.centroid)
    return anchors


def _assemble_boundary_polygon(
    lines: Sequence[LineString],
    anchors: Sequence[Point],
) -> Optional[Polygon]:
    """Assemble the outer service boundary from loose boundary line segments.

    Nodes the segments, polygonizes the enclosed faces and returns the face
    that covers the most business anchors (ties broken by area).  Stray
    title/legend outlines drawn near the origin on the same layer cover no
    anchor and are dropped.
    """
    if len(lines) < 3:
        return None
    network = unary_union(lines)
    faces = list(polygonize(network))
    if not faces:
        return None
    region = unary_union(faces)
    polygons = (
        list(region.geoms) if region.geom_type == "MultiPolygon"
        else [region] if region.geom_type == "Polygon"
        else []
    )
    if not polygons:
        return None
    if anchors:
        def coverage(polygon: Polygon) -> int:
            return sum(1 for anchor in anchors if polygon.covers(anchor))
        return max(polygons, key=lambda polygon: (coverage(polygon), polygon.area))
    return max(polygons, key=lambda polygon: polygon.area)


def derive_service_zones(
    features: List[GISFeature],
    primitives: Sequence[CADPrimitive],
    region_code: str,
    source_file: str,
    source_crs: Optional[int],
    schematic_cut_y: Optional[float] = None,
    minimum_area: float = 1000.0,
    review_features: Optional[List[GISFeature]] = None,
    boundary_layer: Optional[str] = None,
    promote_validated_candidates: bool = False,
    complete_zone_pair: bool = False,
    assign_internal_region_codes: bool = False,
) -> Dict[str, Any]:
    """Recover service zones from explicit semantics or a validated plan boundary.

    The four Morocco reference projects establish three legitimate relations:
    nested ZPM/ZNRO polygons, coincident ZPM/ZNRO polygons, and several ZPMs
    covered by one ZNRO. Some source CADs retain those polygons but call them
    ``BOEDER`` or ``BOUNDARY CLUSTER``. Such generic frames are promoted only
    when they cover the operational assets and are outside schematic/table
    regions; an arbitrary sheet/title frame is still rejected.
    """

    zone_patterns = {
        "ZPM": re.compile(
            r"(?:^|[^A-Z0-9])(?:ZPM|ZAPM|ZONE[_\- ]*(?:PM|SRO)|ZONE[_\- ]*ARRIERE[_\- ]*PM)(?:$|[^A-Z0-9])",
            re.I,
        ),
        "ZNRO": re.compile(
            r"(?:^|[^A-Z0-9])(?:ZNRO|ZONE[_\- ]*NRO|ZONE[_\- ]*ARRIERE[_\- ]*NRO)(?:$|[^A-Z0-9])",
            re.I,
        ),
    }

    def source_tokens(primitive: CADPrimitive) -> str:
        attrs = getattr(primitive, "block_attrs", {}) or {}
        # Values may contain an operator's explicit ZAPM/ZNRO type even when
        # the generic CAD layer is called POLYGON or EMPRISE.
        values = " ".join(str(value) for value in attrs.values() if value is not None)
        return " ".join(filter(None, [
            str(primitive.layer or ""), str(primitive.block_name or ""),
            str(primitive.instance_code or ""), values,
        ]))

    def polygon_of(primitive: CADPrimitive) -> Optional[Polygon]:
        geometry = primitive.geometry
        if geometry is None or geometry.is_empty:
            return None
        if geometry.geom_type == "Polygon":
            return geometry
        if geometry.geom_type == "LineString" and geometry.is_ring:
            coordinates = list(geometry.coords)
            # GEOS can report a repeated two-point, zero-length line as a
            # ring. It cannot define a service area and must not crash intake.
            if len(coordinates) < 4 or len(set(coordinates)) < 3:
                return None
            polygon = Polygon(coordinates)
            return polygon if polygon.is_valid and polygon.area > 0 else None
        return None

    # Remove earlier geometry-only/routing-frame promotions.  Explicit source
    # zones are rebuilt below with auditable provenance.
    before = len(features)
    features[:] = [
        feature for feature in features
        if BUSINESS_LAYER_BY_CODE.get(feature.standard_code) not in {"ZPM", "ZNRO"}
    ]
    removed_weak = before - len(features)

    # Physical service boundary: a single TR drawing draws only its own SRO
    # footprint as a closed line loop (e.g. the "outline" layer).  Assemble it
    # into the ZPM polygon instead of promoting an arbitrary sheet/title frame.
    anchor_points = _business_anchor_points(features)
    physical_boundary_found = False
    if boundary_layer:
        boundary_primitives = [
            primitive for primitive in primitives
            if primitive.geometry is not None
            and primitive.geometry.geom_type == "LineString"
            and (primitive.layer or "").strip().upper() == boundary_layer.strip().upper()
        ]
        boundary_polygon = _assemble_boundary_polygon(
            [LineString(primitive.geometry.coords) for primitive in boundary_primitives],
            anchor_points,
        )
        if (
            boundary_polygon is not None
            and boundary_polygon.is_valid
            and boundary_polygon.area >= minimum_area
        ):
            features.append(GISFeature(
                handle="ZPM-PHYSICAL-BOUNDARY",
                feature_type="ZPM",
                standard_code="4304011",
                ext_code=5,
                geometry=boundary_polygon,
                layer="ZPM",
                source_file=source_file,
                confidence=0.98,
                category_type="stuff",
                instance_id=None,
                source_crs=source_crs,
                fixed_props={
                    "TYPE": "ZPM",
                    "LABEL_SOURCE": "PHYSICAL_BOUNDARY_QUADRILATERAL",
                    "LABEL_CONFIDENCE": 0.98,
                    "SEMANTIC_STATUS": "SOURCE_CONFIRMED",
                    "SOURCE_HANDLE": ",".join(
                        sorted({p.handle for p in boundary_primitives})
                    ),
                    "SOURCE_LAYER": boundary_layer.strip(),
                },
            ))
            physical_boundary_found = True

    candidates: List[Tuple[str, CADPrimitive, Polygon]] = []
    boundary_candidates: List[Tuple[CADPrimitive, Polygon, str]] = []
    rejected_frames = 0
    for primitive in primitives:
        polygon = polygon_of(primitive)
        if polygon is None or polygon.is_empty or not polygon.is_valid:
            continue
        if polygon.area < minimum_area:
            continue
        if schematic_cut_y is not None and polygon.centroid.y < schematic_cut_y:
            continue
        tokens = source_tokens(primitive)
        matched = next((layer for layer, pattern in zone_patterns.items() if pattern.search(tokens)), None)
        if matched:
            candidates.append((matched, primitive, polygon))
            continue

        upper = tokens.upper()
        is_boundary = bool(re.search(
            r"(?:BORDER|BOEDER|BOUNDARY(?:\s+CLUSTER)?|SERVICE[_\- ]*AREA|CADRE)",
            upper,
        ))
        is_layout = bool(re.search(
            r"(?:TITLE|LEGEND|TABLE|MATERIAL|BOM|FAT\s+INFO|FDT\s+INFO|COVER)",
            upper,
        ))
        role = _role(primitive)
        role_allowed = role not in NON_PHYSICAL_ROLES or "BOUNDARY CLUSTER" in upper
        if is_boundary and not is_layout and role_allowed:
            boundary_candidates.append((primitive, polygon, upper))
        elif is_boundary:
            rejected_frames += 1

    stats: Dict[str, Any] = {
        "candidates": len(candidates), "boundary_candidates": len(boundary_candidates),
        "zpm": 1 if physical_boundary_found else 0, "znro": 0,
        "removed_weak_zones": removed_weak,
        "rejected_routing_frames": rejected_frames,
        "physical_boundary": physical_boundary_found,
        "method": (
            "PHYSICAL_BOUNDARY_QUADRILATERAL"
            if physical_boundary_found else "EXPLICIT_OR_TEMPLATE_SUPPORTED_SERVICE_BOUNDARY"
        ),
    }
    counts: Counter[str] = Counter()

    def append_zone(
        layer: str,
        source: CADPrimitive,
        polygon: Polygon,
        *,
        source_confirmed: bool,
        confidence: float,
    ) -> None:
        counts[layer] += 1
        standard_code = "4304011" if layer == "ZPM" else "4305011"
        raw_code = str(source.instance_code or "").strip() if source_confirmed else ""
        attrs = getattr(source, "block_attrs", {}) or {}
        code = raw_code or (
            str(attrs.get("CODE") or attrs.get("ID") or "").strip()
            if source_confirmed else ""
        )
        if not code and source_confirmed:
            # An explicit source zone without an explicit business identifier
            # remains a real object with NULL CODE; project profile/manual data
            # may assign it later.
            code = ""
        label_source = (
            "EXPLICIT_SOURCE_SERVICE_ZONE"
            if source_confirmed else "TEMPLATE_SUPPORTED_SERVICE_BOUNDARY"
        )
        features.append(GISFeature(
            handle=f"{layer}-{source.handle}",
            feature_type=layer,
            standard_code=standard_code,
            ext_code=5,
            geometry=polygon,
            layer=layer,
            source_file=source_file,
            confidence=confidence,
            category_type="stuff",
            instance_id=code or None,
            source_crs=source_crs,
            fixed_props={
                "TYPE": layer,
                **({"CODE": code, "DISPLAY_LABEL": code} if code else {}),
                "LABEL_SOURCE": label_source,
                "LABEL_CONFIDENCE": confidence,
                "SEMANTIC_STATUS": "SOURCE_CONFIRMED" if source_confirmed else "INFERRED_REVIEW",
                "SOURCE_HANDLE": source.handle,
                "SOURCE_LAYER": source.layer,
            },
        ))
        stats[layer.lower()] += 1

    for layer, source, polygon in candidates:
        attrs = getattr(source, "block_attrs", {}) or {}
        confidence = 0.98 if source.instance_code or attrs else 0.94
        append_zone(
            layer, source, polygon,
            source_confirmed=True, confidence=confidence,
        )

    anchors: List[Point] = []
    for feature in features:
        if feature.standard_code not in {
            "4101011", "4102011", "4103011", "4104011", "4105011",
        }:
            continue
        geometry = feature.geometry
        if geometry is None or geometry.is_empty:
            continue
        anchors.append(geometry if geometry.geom_type == "Point" else geometry.centroid)

    qualified: List[Tuple[CADPrimitive, Polygon, float]] = []
    if anchors:
        for source, polygon, _tokens in boundary_candidates:
            tolerance = max(0.01, polygon.length * 1e-7)
            covered = sum(polygon.buffer(tolerance).covers(point) for point in anchors)
            coverage = covered / len(anchors)
            if coverage >= 0.80:
                qualified.append((source, polygon, coverage))
    stats["rejected_routing_frames"] += len(boundary_candidates) - len(qualified)

    need_zpm = stats["zpm"] == 0
    need_znro = stats["znro"] == 0
    if not physical_boundary_found and qualified and (need_zpm or need_znro):
        qualified.sort(key=lambda item: item[1].area, reverse=True)
        outer_source, outer, outer_coverage = qualified[0]
        inner_choice: Optional[Tuple[CADPrimitive, Polygon, float]] = None
        for item in qualified[1:]:
            _source, polygon, _coverage = item
            ratio = polygon.area / outer.area
            if 0.50 <= ratio <= 0.98 and outer.buffer(0.01).covers(polygon):
                inner_choice = item
                break

        candidate_targets = []
        if need_znro:
            candidate_targets.append(("ZNRO", outer_source, outer, outer_coverage))
        if need_zpm:
            zpm_source, zpm_polygon, zpm_coverage = inner_choice or qualified[0]
            candidate_targets.append(("ZPM", zpm_source, zpm_polygon, zpm_coverage))
        if review_features is not None:
            for layer, source, polygon, coverage in candidate_targets:
                candidate_id = f"{layer}-CAND-{source.handle}"
                review_features.append(GISFeature(
                    handle=candidate_id, feature_type="ZONE_CANDIDATE",
                    standard_code="", geometry=polygon, layer="ZONE_CANDIDATE",
                    source_file=source_file, confidence=min(0.88, 0.68 + 0.18 * coverage),
                    category_type="stuff", instance_id=None, source_crs=source_crs,
                    fixed_props={
                        "CANDIDATE_ID": candidate_id, "CANDIDATE_TYPE": layer,
                        "REVIEW_STATUS": "PENDING", "REVIEW_REASON": "GENERIC_BOUNDARY_REQUIRES_BUSINESS_CONFIRMATION",
                        "SOURCE_HANDLE": source.handle, "SOURCE_LAYER": source.layer,
                        "ASSET_COVERAGE": coverage,
                    },
                ))
        if promote_validated_candidates:
            for layer, source, polygon, coverage in candidate_targets:
                append_zone(
                    layer, source, polygon, source_confirmed=False,
                    confidence=min(0.88, 0.68 + 0.18 * coverage),
                )
        stats["zone_candidates"] = len(candidate_targets)
        stats["validated_boundary_candidates"] = len(qualified)
        stats["boundary_relation"] = "nested" if inner_choice else "coincident"

    formal_zones = [
        feature for feature in features
        if BUSINESS_LAYER_BY_CODE.get(feature.standard_code) in {"ZPM", "ZNRO"}
    ]
    present_layers = {
        BUSINESS_LAYER_BY_CODE.get(feature.standard_code) for feature in formal_zones
    }
    if complete_zone_pair and len(present_layers) == 1:
        source_zone = formal_zones[0]
        missing_layer = next(iter({"ZPM", "ZNRO"} - present_layers))
        source_props = source_zone.fixed_props or {}
        companion_props = {
            "TYPE": missing_layer,
            "LABEL_SOURCE": "PROVISIONAL_COINCIDENT_SERVICE_ZONE",
            "LABEL_CONFIDENCE": min(float(source_zone.confidence or 0.0), 0.72),
            "SEMANTIC_STATUS": "INFERRED_REVIEW",
            "REVIEW_STATUS": "PENDING",
            "REVIEW_REASON": "MISSING_PARENT_OR_CHILD_ZONE_COMPLETED_FROM_EXISTING_SERVICE_BOUNDARY",
            "ZONE_RELATION": "COINCIDENT_PROVISIONAL",
            "SOURCE_HANDLE": source_props.get("SOURCE_HANDLE") or source_zone.handle,
            "SOURCE_LAYER": source_props.get("SOURCE_LAYER") or source_zone.layer,
        }
        features.append(GISFeature(
            handle=f"{missing_layer}-PROVISIONAL-{source_zone.handle}",
            feature_type=missing_layer,
            standard_code="4304011" if missing_layer == "ZPM" else "4305011",
            ext_code=5,
            geometry=source_zone.geometry,
            layer=missing_layer,
            source_file=source_file,
            confidence=companion_props["LABEL_CONFIDENCE"],
            category_type="stuff",
            instance_id=None,
            source_crs=source_crs,
            fixed_props=companion_props,
        ))
        stats[missing_layer.lower()] += 1
        stats["completed_zone_pair"] = True
        formal_zones.append(features[-1])

    if assign_internal_region_codes:
        assigned = 0
        for zone in formal_zones:
            props = zone.fixed_props if isinstance(zone.fixed_props, dict) else {}
            if not str(props.get("CODE") or "").strip():
                props["CODE"] = region_code
                props["DISPLAY_LABEL"] = region_code
                props["CODE_SOURCE"] = "INTERNAL_PROJECT_REGION_CODE"
                props["CODE_STATUS"] = "PENDING_BUSINESS_CONFIRMATION"
                props["REVIEW_STATUS"] = "PENDING"
                zone.instance_id = region_code
                zone.fixed_props = props
                assigned += 1
        stats["internal_region_codes"] = assigned

    inferred_formal = any(
        str((feature.fixed_props or {}).get("SEMANTIC_STATUS") or "") == "INFERRED_REVIEW"
        for feature in formal_zones
    )
    if (candidates or physical_boundary_found) and not inferred_formal:
        stats["status"] = "source_confirmed"
    elif formal_zones and inferred_formal:
        stats["status"] = "inferred_review"
    elif stats.get("zone_candidates"):
        stats["status"] = "pending_review"
    else:
        stats["status"] = "not_detected"
    return stats


def align_pbos_to_cables(
    features: List[GISFeature],
    max_distance: float = 8.0,
) -> Dict[str, Any]:
    """Project every resolvable distribution box onto its source branch.

    Morocco calls the device PBO; the Indonesia source drawing calls it FAT.
    They share the same topology invariant without losing their local subtype.

    INSERT insertion points are not necessarily symbol centres.  Selecting a
    cable by point-to-line distance alone therefore crosses parallel branches
    in dense Morocco plans.  Selection order is deliberately evidence based:

    1. source block ``symbol_bounds`` touching a source cable;
    2. a unique branch already established by a schematic-supported PB family;
    3. point-to-line distance only as a final fallback.

    Paper-space topology and rooted-tree membership may break a tie between
    genuine source contacts or constrain a distance-only fallback.  They must
    never veto a source symbol boundary contact.
    """
    cables = [
        feature for feature in features
        if _is_optical_cable(feature)
        and feature.geometry is not None and feature.geometry.geom_type == "LineString"
    ]
    pbos = [
        feature for feature in features
        if feature.standard_code in {"4103011", "4105011"}
        and str((feature.fixed_props or {}).get("TYPE") or "").upper() in {"PBO", "FAT"}
        and feature.geometry is not None and feature.geometry.geom_type == "Point"
    ]
    moved = 0
    exact = 0
    boundary_selected = 0
    family_selected = 0
    framework_selected = 0
    nearest_selected = 0
    unresolved: List[str] = []
    distances: List[float] = []

    def family_token(feature: GISFeature) -> str:
        if not (feature.fixed_props or {}).get("SCHEMATIC_SUPPORTED"):
            return ""
        raw = str((feature.fixed_props or {}).get("ORIGINAL_ID") or "")
        match = _PB_RE.search(raw)
        if not match or len(match.group(1)) < 2:
            return ""
        # PB371/PB372 -> PB37.  This is used only as a conservative fallback
        # after a sibling has established a unique source-boundary contact.
        return f"PB{match.group(1)[:-1]}"

    boundary_candidates: Dict[int, List[GISFeature]] = {}
    family_votes: Dict[str, Counter] = defaultdict(Counter)
    cable_by_handle = {cable.handle: cable for cable in cables}
    for pbo in pbos:
        symbol = _symbol_footprint(pbo)
        candidates = [] if symbol is None else [
            cable for cable in cables
            if symbol.distance(cable.geometry) <= 1e-8
        ]
        boundary_candidates[id(pbo)] = candidates
        token = family_token(pbo)
        if token and len(candidates) == 1:
            family_votes[token][candidates[0].handle] += 1

    for pbo in pbos:
        candidates = boundary_candidates.get(id(pbo), [])
        token = family_token(pbo)
        family_choice = None
        if token and family_votes.get(token):
            ranked = family_votes[token].most_common()
            if len(ranked) == 1 or ranked[0][1] > ranked[1][1]:
                family_choice = cable_by_handle.get(ranked[0][0])

        if candidates:
            # The source symbol footprint is physical evidence.  A paper-space
            # topology framework may break a genuine tie, but must never remove
            # a cable that the source symbol actually touches.
            if family_choice in candidates:
                nearest = family_choice
            else:
                ranked_contacts = sorted(
                    candidates,
                    key=lambda cable: pbo.geometry.distance(cable.geometry),
                )
                best_distance = pbo.geometry.distance(ranked_contacts[0].geometry)
                tied = [
                    cable for cable in ranked_contacts
                    if pbo.geometry.distance(cable.geometry) <= best_distance + 1e-8
                ]
                framework_tied = _shared_tree_candidates(pbo, tied)
                nearest = framework_tied[0] if len(framework_tied) == 1 else ranked_contacts[0]
                if len(framework_tied) == 1 and len(tied) > 1:
                    framework_selected += 1
            selection = "SOURCE_SYMBOL_BOUNDARY_CONTACT"
            boundary_selected += 1
        elif (
            family_choice is not None
            and pbo.geometry.distance(family_choice.geometry) <= max_distance
        ):
            nearest = family_choice
            selection = "SCHEMATIC_FAMILY_BRANCH"
            family_selected += 1
        else:
            ranked = sorted(
                [cable for cable in cables if topology_compatible(pbo, cable)],
                key=lambda cable: pbo.geometry.distance(cable.geometry),
            )
            nearest = ranked[0] if ranked else None
            selection = "NEAREST_POINT_FALLBACK"
            if nearest is not None:
                best_distance = pbo.geometry.distance(nearest.geometry)
                tie_tolerance = max(1e-8, min(0.25, max_distance * 0.05))
                tied = [
                    cable for cable in ranked
                    if pbo.geometry.distance(cable.geometry)
                    <= best_distance + tie_tolerance
                ]
                framework_tied = _shared_tree_candidates(pbo, tied)
                if len(framework_tied) == 1:
                    nearest = framework_tied[0]
                    selection = "NEAR_EQUAL_PHYSICAL_TIE_BROKEN_BY_TOPOLOGY_LAYOUT"
                    framework_selected += 1
                elif len(tied) > 1:
                    # At a dense crossing the nearest-distance result is not a
                    # defensible branch identity.  Preserve the source point
                    # and report it instead of silently crossing routes.
                    nearest = None
                    selection = "AMBIGUOUS_DENSE_JUNCTION"
                else:
                    nearest_selected += 1
        if nearest is None:
            unresolved.append(str((pbo.fixed_props or {}).get("CODE") or pbo.handle))
            continue
        distance = float(pbo.geometry.distance(nearest.geometry))
        distances.append(distance)
        if distance > max_distance:
            unresolved.append(str((pbo.fixed_props or {}).get("CODE") or pbo.handle))
            continue
        projected = nearest.geometry.interpolate(nearest.geometry.project(pbo.geometry))
        props = pbo.fixed_props if isinstance(pbo.fixed_props, dict) else {}
        if distance > 1e-8:
            props["ORIGINAL_X"] = float(pbo.geometry.x)
            props["ORIGINAL_Y"] = float(pbo.geometry.y)
            pbo.geometry = projected
            moved += 1
        else:
            exact += 1
        nearest.geometry = _insert_vertex(nearest.geometry, projected)
        cable_props = nearest.fixed_props or {}
        cable_code = str(cable_props.get("CODE") or "").strip()
        props["CONNECTED_CABLE"] = cable_code or str(nearest.handle)
        props["CONNECTED_CABLE_HANDLE"] = str(nearest.handle or "")
        # CABLE_AMONT is a business cable reference, never a nearby pole code
        # or a CAD handle.  Leave it null when the source drawing has no cable
        # identifier rather than writing a convincing but false value.
        if cable_code:
            props["CABLE_AMONT"] = cable_code
        elif re.fullmatch(r"(?:P\d+|(?:EXT\.)?MR[.\-_ A-Z0-9]*P\d+)", str(props.get("CABLE_AMONT") or ""), re.I):
            props.pop("CABLE_AMONT", None)
        props["TOPOLOGY_STATUS"] = "ON_CABLE"
        props["TOPOLOGY_REPAIR"] = selection if distance > 1e-8 else "SOURCE_EXACT"
        props["TOPOLOGY_EVIDENCE"] = selection
        pbo.fixed_props = props
    return {
        "pbos": len(pbos),
        "moved": moved,
        "already_exact": exact,
        "boundary_selected": boundary_selected,
        "family_selected": family_selected,
        "framework_selected": framework_selected,
        "nearest_selected": nearest_selected,
        "unresolved": unresolved,
        "max_original_distance": max(distances) if distances else 0.0,
    }


def align_ptech_to_infrastructure(
    features: List[GISFeature], max_distance: float = 1.5
) -> Dict[str, Any]:
    """Node technical points into their physical carrier infrastructure.

    A pole/chamber symbol may be drawn beside the route centreline even though
    it represents a support on that route.  Only small, deterministic gaps are
    repaired.  The original coordinates are retained as evidence and the
    selected infrastructure receives an explicit vertex at the projected
    point.  Larger gaps remain unresolved rather than being guessed across
    nearby parallel routes.
    """
    carriers = [
        feature for feature in features
        if feature.standard_code == "4204011"
        and feature.geometry is not None
        and feature.geometry.geom_type == "LineString"
    ]
    points = [
        feature for feature in features
        if feature.standard_code == "4104011"
        and feature.geometry is not None
        and feature.geometry.geom_type == "Point"
    ]
    moved = 0
    exact = 0
    unresolved: List[str] = []
    distances: List[float] = []
    for point in points:
        nearest = min(
            carriers,
            key=lambda carrier: point.geometry.distance(carrier.geometry),
            default=None,
        )
        if nearest is None:
            unresolved.append(str((point.fixed_props or {}).get("CODE") or point.handle))
            continue
        distance = float(point.geometry.distance(nearest.geometry))
        distances.append(distance)
        if distance > max_distance:
            unresolved.append(str((point.fixed_props or {}).get("CODE") or point.handle))
            continue
        projected = nearest.geometry.interpolate(nearest.geometry.project(point.geometry))
        props = point.fixed_props if isinstance(point.fixed_props, dict) else {}
        if distance > 1e-8:
            props["ORIGINAL_X"] = float(point.geometry.x)
            props["ORIGINAL_Y"] = float(point.geometry.y)
            point.geometry = projected
            props["TOPOLOGY_REPAIR"] = "PROJECTED_TO_INFRASTRUCTURE"
            moved += 1
        else:
            props["TOPOLOGY_REPAIR"] = "SOURCE_EXACT"
            exact += 1
        nearest.geometry = _insert_vertex(nearest.geometry, projected)
        props["CONNECTED_INFRASTRUCTURE"] = str(
            (nearest.fixed_props or {}).get("CODE") or nearest.handle
        )
        props["TOPOLOGY_STATUS"] = "ON_INFRASTRUCTURE"
        props["TOPOLOGY_EVIDENCE"] = (
            "NEAREST_INFRASTRUCTURE_WITHIN_TOLERANCE"
            if distance > 1e-8 else "SOURCE_EXACT"
        )
        point.fixed_props = props
    return {
        "ptech": len(points),
        "moved": moved,
        "already_exact": exact,
        "unresolved": unresolved,
        "max_original_distance": max(distances) if distances else 0.0,
    }


def _is_pole_support(feature: GISFeature) -> bool:
    """Return whether a PTECH has source evidence that it is a pole."""
    if feature.standard_code != "4104011":
        return False
    props = feature.fixed_props or {}
    if str(props.get("TYPE") or "").upper() == "APPUI":
        return True
    if str(props.get("TOPOLOGY_ROLE") or "").upper() == "PHYSICAL_SUPPORT":
        return True
    source_label = " ".join([
        str(feature.layer or ""),
        str(props.get("SOURCE_LAYER") or ""),
        str(props.get("SOURCE_TYPE_LABEL") or ""),
    ])
    return bool(re.search(r"\bPOLE\b", source_label, re.I))


def link_boites_to_pole_supports(
    features: Sequence[GISFeature],
    max_distance: float = 1.0,
    ambiguity_margin: float = 0.25,
    mount_snap_distance: float = 8.0,
    require_fat_pole_colocation: bool = False,
    fat_max_distance: Optional[float] = None,
    reviewed_fat_defaults: Optional[Mapping[str, Any]] = None,
) -> Dict[str, int]:
    """Link mounted BOITE/PTECH records and safely co-locate shared symbols."""
    poles = [
        feature for feature in features
        if _is_pole_support(feature)
        and feature.geometry is not None and not feature.geometry.is_empty
    ]
    boites = [
        feature for feature in features
        if feature.standard_code in {"4103011", "4105011"}
        and feature.geometry is not None and not feature.geometry.is_empty
    ]
    stats = {
        "boites": len(boites), "linked": 0, "preserved": 0,
        "ambiguous": 0, "uncoded": 0, "unresolved": 0,
        "source_overlap": 0, "colocated": 0,
        "strict_fat_colocated": 0,
        "optical_tail_colocated": 0,
        "optical_route_vertex_colocated": 0,
        "optical_attachment_colocated": 0,
        "optical_route_parts_colocated": 0,
        "derived_carrier_route_parts_colocated": 0,
    }
    optical_cables = [
        feature for feature in features
        if _is_optical_cable(feature)
        and feature.geometry is not None
        and feature.geometry.geom_type == "LineString"
        and not feature.geometry.is_empty
    ]
    cables_by_handle = {str(feature.handle): feature for feature in optical_cables}
    derived_carriers = [
        feature for feature in features
        if _derived_carrier_source_handles(feature)
        and feature.geometry is not None
        and feature.geometry.geom_type == "LineString"
        and not feature.geometry.is_empty
    ]
    poles_by_code = {
        str((pole.fixed_props or {}).get("CODE") or "").strip(): pole
        for pole in poles
        if str((pole.fixed_props or {}).get("CODE") or "").strip()
    }
    for boite in boites:
        props = boite.fixed_props if isinstance(boite.fixed_props, dict) else {}
        point = (
            boite.geometry if boite.geometry.geom_type == "Point"
            else boite.geometry.representative_point()
        )
        existing_code = str(props.get("CODE_PTC") or "").strip()
        strict_fat = (
            require_fat_pole_colocation
            and str(props.get("TYPE") or "").strip().upper() == "FAT"
        )
        defaults = reviewed_fat_defaults or {}
        decision = str(defaults.get("decision_source") or "").strip()
        if strict_fat and decision:
            # Colocation is a structural rule; equipment material facts need
            # a separately authorized drawing decision, never a family default.
            for field, source_field in (("CAPACITE", "CAPACITY_SOURCE"), ("MODE_POSE", "MODE_POSE_SOURCE")):
                value = defaults.get(field)
                if value in (None, "") or profile_source_conflict(
                    boite, field, props.get(field), value, decision,
                ):
                    continue
                if props.get(field) != value:
                    props[field] = value
                    props[source_field] = str(defaults.get(source_field) or decision)
        if existing_code and existing_code not in poles_by_code:
            props["SUPPORT_LINK_STATUS"] = "PRESERVED_SOURCE_CODE_PTC"
            boite.fixed_props = props
            stats["preserved"] += 1
            continue
        footprint = _symbol_footprint(boite)
        overlap: List[Tuple[float, GISFeature]] = []
        if footprint is not None:
            for pole in poles:
                pole_point = (
                    pole.geometry if pole.geometry.geom_type == "Point"
                    else pole.geometry.representative_point()
                )
                pole_footprint = _symbol_footprint(pole)
                if (
                    footprint.covers(pole_point)
                    or (
                        pole_footprint is not None
                        and (
                            pole_footprint.covers(point)
                            or footprint.intersection(pole_footprint).area > 0
                        )
                    )
                ):
                    overlap.append((float(point.distance(pole_point)), pole))
        overlap.sort(key=lambda item: (item[0], item[1].handle))

        if existing_code and existing_code in poles_by_code:
            nearest = poles_by_code[existing_code]
            nearest_distance = float(point.distance(nearest.geometry))
            evidence = "PRESERVED_SOURCE_CODE_PTC"
            stats["preserved"] += 1
        elif len(overlap) == 1:
            nearest_distance, nearest = overlap[0]
            evidence = "UNIQUE_SOURCE_SYMBOL_FOOTPRINT_OVERLAP"
            stats["source_overlap"] += 1
        elif len(overlap) > 1 and not (
            strict_fat and overlap[1][0] - overlap[0][0] > ambiguity_margin
        ):
            props["SUPPORT_LINK_STATUS"] = "AMBIGUOUS_SOURCE_SYMBOL_POLES"
            props["SUPPORT_CANDIDATE_COUNT"] = len(overlap)
            boite.fixed_props = props
            stats["ambiguous"] += 1
            continue
        elif len(overlap) > 1:
            nearest_distance, nearest = overlap[0]
            evidence = "INDONESIA_DMPH_UNIQUE_SOURCE_OVERLAP"
            stats["source_overlap"] += 1
        else:
            search_distance = (
                float(fat_max_distance)
                if strict_fat and fat_max_distance is not None
                else max_distance
            )
            nearby = sorted(
                (
                    (float(point.distance(pole.geometry)), pole)
                    for pole in poles
                    if point.distance(pole.geometry) <= search_distance
                ),
                key=lambda item: (item[0], item[1].handle),
            )
            if not nearby:
                props["SUPPORT_LINK_STATUS"] = "NO_POLE_WITHIN_TOLERANCE"
                boite.fixed_props = props
                stats["unresolved"] += 1
                continue
            nearest_distance, nearest = nearby[0]
            if len(nearby) > 1 and nearby[1][0] - nearest_distance <= ambiguity_margin:
                props["SUPPORT_LINK_STATUS"] = "AMBIGUOUS_POLES"
                props["SUPPORT_CANDIDATE_COUNT"] = len(nearby)
                boite.fixed_props = props
                stats["ambiguous"] += 1
                continue
            evidence = (
                "INDONESIA_DMPH_UNIQUE_NEAREST_POLE"
                if strict_fat else "UNIQUE_NEAREST_POLE_WITHIN_TOLERANCE"
            )

        pole_code = str((nearest.fixed_props or {}).get("CODE") or "").strip()
        props["SUPPORT_DISTANCE"] = nearest_distance
        if not pole_code:
            props["SUPPORT_LINK_STATUS"] = "POLE_CODE_MISSING"
            props["SUPPORT_CANDIDATE_HANDLE"] = nearest.handle
            boite.fixed_props = props
            stats["uncoded"] += 1
            continue
        props["CODE_PTC"] = pole_code
        props["SUPPORT_POLE"] = pole_code
        props["SUPPORT_LINK_STATUS"] = "SOURCE_CODED_POLE"
        props["SUPPORT_LINK_EVIDENCE"] = evidence

        # Geometry is moved only on strong source evidence.  The source cable
        # HANDLE selects the route; a nearest arbitrary optical line is never
        # substituted at a road junction.
        if strict_fat:
            pole_point = (
                nearest.geometry if nearest.geometry.geom_type == "Point"
                else nearest.geometry.representative_point()
            )
            if not point.equals(pole_point):
                props.setdefault("ORIGINAL_X", float(point.x))
                props.setdefault("ORIGINAL_Y", float(point.y))
            boite.geometry = Point(float(pole_point.x), float(pole_point.y))
            props["MOUNT_GEOMETRY_STATUS"] = "COLOCATED_ON_PTECH"
            props["MOUNT_GEOMETRY_EVIDENCE"] = evidence
            # Keep the already evidenced optical attachment after the final
            # support mount is selected.  align_pbos_to_cables inserted the
            # selected projection as a route vertex; the exact source HANDLE
            # plus exact matching vertices is therefore sufficient for a
            # deterministic repair.  A retraced source polyline may already
            # have been split into several same-HANDLE route parts; every part
            # incident on this exact node must follow it or the later graph
            # assembler will recreate a gap.  Nearby, parallel and crossing
            # routes with another HANDLE are never substituted.
            connected_handle = str(
                props.get("CONNECTED_CABLE_HANDLE") or ""
            )
            attachment_candidates: List[Tuple[GISFeature, LineString, bool]] = []
            for cable_part in optical_cables:
                if str(cable_part.handle or "") != connected_handle:
                    continue
                if point.distance(cable_part.geometry) > 1e-6:
                    continue
                if pole_point.distance(cable_part.geometry) > mount_snap_distance:
                    continue
                updated, vertex_moved, is_endpoint = _move_matching_route_node(
                    cable_part.geometry, point, pole_point,
                )
                if vertex_moved:
                    attachment_candidates.append((cable_part, updated, is_endpoint))
            if attachment_candidates:
                for cable_part, updated, _is_endpoint in attachment_candidates:
                    cable_part.geometry = updated
                all_endpoints = all(
                    is_endpoint for _part, _updated, is_endpoint in attachment_candidates
                )
                is_single_tail = len(attachment_candidates) == 1 and all_endpoints
                if is_single_tail:
                    props["MOUNT_CABLE_STATUS"] = "EVIDENCED_TAIL_COLOCATED"
                    props["MOUNT_CABLE_EVIDENCE"] = (
                        "CONNECTED_CABLE_HANDLE_AND_UNIQUE_ENDPOINT"
                    )
                    stats["optical_tail_colocated"] += 1
                else:
                    props["MOUNT_CABLE_STATUS"] = "EVIDENCED_ROUTE_NODE_COLOCATED"
                    props["MOUNT_CABLE_EVIDENCE"] = (
                        "CONNECTED_CABLE_HANDLE_AND_EXACT_ROUTE_NODE"
                    )
                    stats["optical_route_vertex_colocated"] += 1
                stats["optical_attachment_colocated"] += 1
                stats["optical_route_parts_colocated"] += len(attachment_candidates)

                # ensure_infrastructure_coverage runs before the final FAT
                # mount and may have copied this exact source-cable geometry
                # into a derived carrier.  Apply the same evidenced node move
                # to that carrier so the delivered INF does not stop at the
                # pre-mount FAT position.  Matching source HANDLE and exact
                # old-node incidence are both mandatory; source-drawn Sling
                # Wire and nearby/crossing carriers remain untouched.
                carrier_parts_moved = 0
                for carrier in derived_carriers:
                    if connected_handle not in _derived_carrier_source_handles(carrier):
                        continue
                    if point.distance(carrier.geometry) > 1e-6:
                        continue
                    if pole_point.distance(carrier.geometry) > mount_snap_distance:
                        continue
                    updated_carrier, carrier_moved, _ = _move_matching_route_node(
                        carrier.geometry, point, pole_point,
                    )
                    if not carrier_moved:
                        continue
                    carrier_props = (
                        carrier.fixed_props
                        if isinstance(carrier.fixed_props, dict) else {}
                    )
                    carrier_props.setdefault(
                        "PRE_MOUNT_GEOMETRY_WKT", carrier.geometry.wkt,
                    )
                    carrier_props["GEOMETRY_REPAIR_STATUS"] = (
                        "SOURCE_CABLE_MOUNT_NODE_COLOCATED"
                    )
                    carrier_props["GEOMETRY_REPAIR_EVIDENCE"] = (
                        "SOURCE_CABLE_HANDLE_AND_EXACT_ROUTE_NODE"
                    )
                    carrier.fixed_props = carrier_props
                    carrier.geometry = updated_carrier
                    carrier_parts_moved += 1
                stats["derived_carrier_route_parts_colocated"] += carrier_parts_moved
            props["SUPPORT_LINK_STATUS"] = "SOURCE_CODED_POLE"
            stats["strict_fat_colocated"] += 1
            stats["colocated"] += 1
        elif evidence != "UNIQUE_NEAREST_POLE_WITHIN_TOLERANCE":
            cable = cables_by_handle.get(str(props.get("CONNECTED_CABLE_HANDLE") or ""))
            pole_point = (
                nearest.geometry if nearest.geometry.geom_type == "Point"
                else nearest.geometry.representative_point()
            )
            if cable is not None and pole_point.distance(cable.geometry) <= mount_snap_distance:
                mount_point = cable.geometry.interpolate(cable.geometry.project(pole_point))
                cable.geometry = _move_matching_vertex(
                    cable.geometry, point, mount_point,
                    tolerance=max(1e-6, max_distance),
                )
                boite.geometry = mount_point
                nearest.geometry = mount_point
                props["MOUNT_GEOMETRY_STATUS"] = "COLOCATED_ON_OPTICAL_CABLE"
                props["MOUNT_GEOMETRY_EVIDENCE"] = evidence
                stats["colocated"] += 1
        boite.fixed_props = props
        stats["linked"] += 1
    return stats


def heal_network_micro_gaps(
    features: Sequence[GISFeature], tolerance: float = 0.05,
) -> Dict[str, int]:
    """Close tiny same-framework gaps without inventing road junctions."""
    lines = [
        feature for feature in features
        if feature.standard_code == "4203011"
        and feature.geometry is not None
        and feature.geometry.geom_type == "LineString"
        and not feature.geometry.is_empty
    ]
    moved = ambiguous = 0

    def network_key(feature: GISFeature) -> str:
        if _is_optical_cable(feature):
            return "OPTICAL"
        props = feature.fixed_props or {}
        return str(props.get("TYPE_CABLE") or props.get("TYPE") or "NON_OPTICAL").upper()

    for line in lines:
        coords = list(line.geometry.coords)
        for endpoint_index in (0, -1):
            endpoint = Point(coords[endpoint_index])
            candidates: List[Tuple[float, GISFeature, Point]] = []
            for other in lines:
                if other is line or network_key(other) != network_key(line):
                    continue
                if not (_framework_ids(line) & _framework_ids(other)):
                    continue
                distance = float(endpoint.distance(other.geometry))
                if 1e-8 < distance <= tolerance:
                    projected = other.geometry.interpolate(other.geometry.project(endpoint))
                    candidates.append((distance, other, projected))
            candidates.sort(key=lambda item: (item[0], item[1].handle))
            if not candidates:
                continue
            if len(candidates) > 1 and candidates[1][0] - candidates[0][0] <= tolerance * 0.1:
                ambiguous += 1
                continue
            _distance, other, projected = candidates[0]
            coords[endpoint_index] = tuple(projected.coords[0])
            line.geometry = LineString(coords)
            other.geometry = _insert_vertex(other.geometry, projected)
            props = line.fixed_props if isinstance(line.fixed_props, dict) else {}
            props["MICRO_GAP_REPAIR"] = "SHARED_TOPOLOGY_FRAMEWORK_SAME_NETWORK"
            props["MICRO_GAP_PEER_HANDLE"] = other.handle
            line.fixed_props = props
            moved += 1
    return {"lines": len(lines), "repaired_endpoints": moved, "ambiguous": ambiguous}


def derive_cable_split_review_candidates(
    features: Sequence[GISFeature],
    source_file: str,
    source_crs: Optional[int],
    tolerance: float = 0.05,
) -> List[GISFeature]:
    """Derive review-only cable segments where a cable crosses a BOITE.

    Formal CABLE geometry and identifiers are untouched.  Endpoint contacts
    are already valid topology and therefore do not produce split candidates.
    """
    cables = [
        feature for feature in features
        if _is_optical_cable(feature)
        and feature.geometry is not None
        and feature.geometry.geom_type == "LineString"
        and feature.geometry.length > 2 * tolerance
    ]
    boites = [
        feature for feature in features
        if feature.standard_code in {"4103011", "4105011"}
        and feature.geometry is not None and not feature.geometry.is_empty
    ]
    result: List[GISFeature] = []
    for cable in cables:
        hits: List[Tuple[float, GISFeature, Point]] = []
        for boite in boites:
            point = (
                boite.geometry if boite.geometry.geom_type == "Point"
                else boite.geometry.representative_point()
            )
            if point.distance(cable.geometry) > tolerance:
                continue
            measure = float(cable.geometry.project(point))
            if measure <= tolerance or cable.geometry.length - measure <= tolerance:
                continue
            hits.append((measure, boite, cable.geometry.interpolate(measure)))

        # Two boxes at effectively the same crossing are ambiguous; no formal
        # choice is implied in the review layer.
        for measure, boite, split_point in sorted(hits, key=lambda item: item[0]):
            if any(
                other is not boite and abs(other_measure - measure) <= tolerance
                for other_measure, other, _ in hits
            ):
                continue
            segments = (
                substring(cable.geometry, 0.0, measure),
                substring(cable.geometry, measure, cable.geometry.length),
            )
            cable_token = re.sub(r"[^A-Za-z0-9]", "", str(cable.handle))[-16:] or "CABLE"
            boite_token = re.sub(r"[^A-Za-z0-9]", "", str(boite.handle))[-16:] or "BOITE"
            for index, segment in enumerate(segments, start=1):
                candidate_id = f"CABLE-SPLIT-{cable_token}-{boite_token}-{index}"
                result.append(GISFeature(
                    handle=candidate_id,
                    feature_type="CABLE_SPLIT_CANDIDATE",
                    standard_code="",
                    geometry=segment,
                    layer="CABLE_SPLIT_CANDIDATE",
                    source_file=source_file,
                    confidence=0.5,
                    category_type="thing",
                    instance_id=None,
                    source_crs=source_crs,
                    fixed_props={
                        "CANDIDATE_ID": candidate_id,
                        "REVIEW_STATUS": "PENDING",
                        "REVIEW_REASON": "CABLE_PASSES_THROUGH_BOITE",
                        "SOURCE_CABLE_HANDLE": cable.handle,
                        "SOURCE_CABLE_CODE": (cable.fixed_props or {}).get("CODE"),
                        "SPLIT_BOITE_HANDLE": boite.handle,
                        "SPLIT_BOITE_CODE": (boite.fixed_props or {}).get("CODE"),
                        "SPLIT_X": float(split_point.x),
                        "SPLIT_Y": float(split_point.y),
                        "SEGMENT_INDEX": index,
                    },
                ))
    return result


def normalize_telecom_identifiers(
    features: List[GISFeature],
    annotations: Sequence[CADPrimitive],
    region_code: str,
    schematic_hints: Optional[Dict[str, Any]] = None,
    annotation_distance: float = 8.0,
    identifier_settings: Optional[Mapping[str, Any]] = None,
) -> Dict[str, int]:
    """Normalize source identifiers and types without manufacturing CODEs."""
    all_annotations = list(annotations)
    annotations = physical_annotations(all_annotations)
    rules = dict(identifier_settings or {})
    source_asset_pattern = str(rules.get("source_asset_pattern") or "").strip()
    terminal_pattern = str(rules.get("terminal_asset_pattern") or source_asset_pattern).strip()
    pole_layer_pattern = str(rules.get("pole_layer_pattern") or r"\bPOLE\b")
    source_asset_re = re.compile(source_asset_pattern, re.I) if source_asset_pattern else None
    terminal_asset_re = re.compile(terminal_pattern, re.I) if terminal_pattern else None
    pole_layer_re = re.compile(pole_layer_pattern, re.I)
    recover_displaced = bool(rules.get("recover_displaced_source_identifiers", False))
    generate_standard_codes = (
        bool(rules.get("generate_standard_codes", True))
        and bool(str(region_code).strip())
        and str(region_code).upper() != "UNSPECIFIED"
    )
    source_pole_semantics = bool(rules.get("source_pole_semantics", False))
    reject_support_cable_codes = bool(rules.get("reject_support_identifiers_as_cable_codes", False))
    layout_root_identifiers = bool(rules.get("layout_root_identifiers", False))
    hinted = {str(value).upper() for value in (schematic_hints or {}).get("codes", [])}
    stats = {"pbo": 0, "fat": 0, "bpe": 0, "fdt": 0, "ptech": 0, "cable": 0}

    if rules.get('typed_layer_source_labels'):
        from .pole_label_ownership import resolve_pole_label_ownership
        from .field_evidence import FieldEvidence, attach_field_evidence

        poles = []
        for i, feature in enumerate(features):
            footprint = _symbol_footprint(feature)
            if feature.standard_code != '4104011' or not pole_layer_re.search(_source_layer(feature)) or footprint is None:
                continue
            poles.append((i, feature, footprint))
        for i, assignment in resolve_pole_label_ownership(poles, annotations).items():
            feature = features[i]
            annotation, value = assignment['annotation'], assignment['code']
            _set_code(feature, value, str(annotation.text_content).strip(), source_confirmed=True)
            if feature.fixed_props.get('CODE') != value:
                continue
            feature.fixed_props.update(LABEL_SOURCE=assignment['method'],
                LABEL_SOURCE_HANDLE=annotation.handle, LABEL_SOURCE_LAYER=annotation.layer,
                LABEL_DISTANCE=float(annotation.geometry.distance(feature.geometry)))
            if assignment['trace']:
                feature.fixed_props['LABEL_ASSIGNMENT_EVIDENCE_JSON'] = json.dumps(
                    assignment['trace'], sort_keys=True)
            attach_field_evidence(feature, FieldEvidence(field='CODE', value=value,
                evidence_level='SOURCE_STRICT', source_type='TEXT',
                rule_id='DRAWING_REPEATED_POLE_LABEL_OFFSET_V1' if assignment['trace'] else 'UNIQUE_TYPED_POLE_ID_TEXT',
                source_refs=tuple([f'DWG_INSERT:{feature.handle}', f'DWG_TEXT:{annotation.handle}',
                                   *assignment['calibration_refs']]),
                confidence=0.99, scope='DRAWING' if assignment['trace'] else 'OBJECT'))
        # A nearby pole/house annotation cannot name an optical device. Accept
        # only a complete source token on its own FDT/FAT annotation layer,
        # with a locally unique one-to-one object relation.
        typed_labels = [(a, re.fullmatch(r"[A-Z][A-Z0-9]{1,15}(?:[-.]\d+)+(?:[.][A-Z]\d+)?",
                                        str(a.text_content or '').strip(), re.I)) for a in annotations]
        candidates = {}
        for i, feature in enumerate(features):
            subtype = str((feature.fixed_props or {}).get('TYPE') or '').upper()
            if subtype not in {'FDT', 'FAT'} or feature.standard_code not in {'4103011', '4105011', '4102011'}:
                continue
            candidates[i] = [j for j, (a, match) in enumerate(typed_labels) if match
                and re.match(r'^' + subtype + r'(?:\b|_)', a.layer or '', re.I)
                and a.geometry is not None and feature.geometry is not None
                and a.geometry.distance(feature.geometry) <= 18.0]
        occurrences = Counter(j for values in candidates.values() for j in values)
        for i, values in candidates.items():
            if len(values) == 1 and occurrences[values[0]] == 1:
                annotation, match = typed_labels[values[0]]
                value = match.group().upper()
                _set_code(features[i], value, match.group(), source_confirmed=True)
                features[i].fixed_props.update(LABEL_SOURCE='UNIQUE_TYPED_SOURCE_LAYER_TEXT',
                    LABEL_SOURCE_HANDLE=annotation.handle, LABEL_SOURCE_LAYER=annotation.layer)

    if recover_displaced and source_asset_re is not None and terminal_asset_re is not None:
        # Exact Model-space identifiers may have been assigned an imperfect
        # layout role by the spatial partitioner.  The matcher itself is
        # deliberately strict (exact country pattern, source-layer identity,
        # class compatibility and one-to-one assignment), so retain all text
        # evidence here while explicitly excluding legend placeholders.
        _assign_source_identifiers(
            features,
            all_annotations,
            asset_pattern=source_asset_re,
            terminal_pattern=terminal_asset_re,
            pole_layer_pattern=pole_layer_re,
            terminal_max_distance=float(rules.get("terminal_label_distance", 18.0)),
            pole_max_distance=float(rules.get("pole_label_distance", 30.0)),
        )

    for feature in features:
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        if feature.standard_code in {"4103011", "4105011"}:
            raw = _raw_identifier(feature)
            all_evidence = _all_identifier_evidence(feature)
            source_asset = source_asset_re.search(all_evidence) if source_asset_re else None
            subtype = str(props.get("TYPE") or props.get("NATURE") or "").upper()
            is_fdt = subtype == "FDT" or "FDT" in raw.upper()
            # All BOITE records remain point business objects.  An FDT/rack
            # source footprint is preserved as audit WKT and is used for port
            # contact tests, but it must not become a giant black business
            # polygon in QGIS.
            if is_fdt:
                footprint = _symbol_footprint(feature)
                if footprint is not None:
                    props["SOURCE_FOOTPRINT_WKT"] = footprint.wkt
                    props["SOURCE_FOOTPRINT_ROLE"] = "AUDIT_AND_PORT_CONTACT_ONLY"
                if feature.geometry is not None and feature.geometry.geom_type != "Point":
                    feature.geometry = feature.geometry.representative_point()
            elif feature.geometry is not None and feature.geometry.geom_type != "Point":
                feature.geometry = feature.geometry.centroid
            pb = _PB_RE.search(raw)
            bj = _BJ_RE.search(raw)
            if not bj and "CLOSURE" in subtype:
                bj = _nearest_annotation_text(feature, annotations, _BJ_RE, annotation_distance)

            if is_fdt:
                props["TYPE"] = "FDT"
                match = re.search(r"(?i)\b(?:FDT|RACK)[-_ ]*0*(\d+)\b", raw)
                if source_asset:
                    source_code = re.sub(r"[ _]+", "-", source_asset.group(0).upper())
                    _set_code(feature, source_code, source_asset.group(0), True)
                elif match and generate_standard_codes:
                    _set_code(
                        feature,
                        f"FDT-{region_code}-{int(match.group(1)):04d}",
                        raw,
                        True,
                    )
                else:
                    _clear_unconfirmed_identifier(feature, props)
                stats["fdt"] += 1
            elif pb or subtype in {"SLIMBOX", "FAT", "PBO", "BLACKBOX"}:
                # FAT is a source equipment subtype, not an Indonesia-only
                # classification.  Country profiles may supply identifier
                # dialects, but they must not rewrite an explicit subtype.
                local_type = "FAT" if subtype == "FAT" else "PBO"
                props["TYPE"] = local_type
                if source_asset:
                    source_code = re.sub(r"[ _]+", "-", source_asset.group(0).upper())
                    _set_code(feature, source_code, source_asset.group(0), True)
                elif pb and generate_standard_codes:
                    _set_code(
                        feature,
                        f"PBO-{region_code}-{int(pb.group(1)):04d}",
                        raw,
                        True,
                    )
                elif confirmed_code := _confirmed_existing_code(props):
                    props.setdefault("DISPLAY_LABEL", confirmed_code)
                    props.setdefault("LABEL_SOURCE", "CONFIRMED_EXISTING_CODE")
                    props.setdefault("LABEL_CONFIDENCE", 1.0)
                    props.setdefault("SEMANTIC_STATUS", "SOURCE_CONFIRMED")
                    feature.instance_id = confirmed_code
                else:
                    _clear_unconfirmed_identifier(feature, props)
                stats[local_type.lower()] += 1
            elif bj or "CLOSURE" in subtype or subtype == "BPE":
                props["TYPE"] = "BPE"
                if confirmed_code := _confirmed_existing_code(props):
                    props.setdefault("DISPLAY_LABEL", confirmed_code)
                    props.setdefault("LABEL_SOURCE", "CONFIRMED_EXISTING_CODE")
                    props.setdefault("LABEL_CONFIDENCE", 1.0)
                    props.setdefault("SEMANTIC_STATUS", "SOURCE_CONFIRMED")
                    feature.instance_id = confirmed_code
                elif source_asset:
                    source_code = re.sub(r"[ _]+", "-", source_asset.group(0).upper())
                    _set_code(feature, source_code, source_asset.group(0), True)
                elif bj and generate_standard_codes:
                    _set_code(
                        feature,
                        f"BPE-{region_code}-{int(bj.group(1)):04d}",
                        raw,
                        True,
                    )
                else:
                    _clear_unconfirmed_identifier(feature, props)
                stats["bpe"] += 1
            feature.fixed_props = props

        elif feature.standard_code == "4104011":
            # A PTECH class name is not an asset identifier.  Preserve explicit
            # operator codes such as IAM-CHA/IAM-FAC when present, but never
            # manufacture PTECH-<region>-NNNN for unlabeled Indonesian poles.
            raw = _raw_identifier(feature)
            source_layer = _source_layer(feature)
            evidence = _all_identifier_evidence(feature)
            explicit = (
                source_asset_re.search(evidence)
                if source_asset_re else re.search(
                    r"\b(?:PTECH|IAM[-_ ]?(?:FAC|CHA)|INWI[-_ ]?(?:FAC|CHA))[-_ ]?\d+\b",
                    evidence,
                    re.I,
                )
            )
            source_type_label = (
                source_layer.replace("_", " ").title()
                if source_layer else "Technical Point"
            )
            is_source_pole = source_pole_semantics and bool(pole_layer_re.search(source_layer))
            props["TYPE"] = "APPUI" if is_source_pole else source_type_label
            if is_source_pole:
                props["SOURCE_TYPE_LABEL"] = source_type_label
            props["SOURCE_LAYER"] = source_layer
            if explicit:
                source_code = re.sub(r"[ _]+", "-", explicit.group(0).upper())
                _set_code(feature, source_code, explicit.group(0), source_confirmed=True)
            else:
                existing_code = str(props.get("CODE") or "").strip()
                for field in (() if existing_code else ("CODE", "ORIGINAL_ID")):
                    props.pop(field, None)
                if not existing_code:
                    # Preserve the type in attributes, but do not repeat a
                    # generic "Existing Pole" label over the entire map.
                    props.pop("DISPLAY_LABEL", None)
                    props["LABEL_SOURCE"] = "SOURCE_LAYER_TYPE_ONLY"
                    props["LABEL_CONFIDENCE"] = 0.0
                    props["SEMANTIC_STATUS"] = "SOURCE_CONFIRMED_TYPE_ONLY"
                    props["IDENTIFIER_STATUS"] = "SOURCE_NOT_PROVIDED"
            feature.fixed_props = props
            stats["ptech"] += 1

        elif feature.standard_code == "4203011":
            topology_role = str(props.get("TOPOLOGY_ROLE") or "").upper()
            cable_class = str(props.get("TYPE_CABLE") or "").upper()
            if cable_class == "SLING_WIRE":
                topology_role = "NON_OPTICAL_SUPPORT"
                props["TOPOLOGY_ROLE"] = topology_role
            elif cable_class in {"DROP_DUCT", "FEEDER_CABLE_ROUTE"}:
                topology_role = "NON_OPTICAL_ROUTE"
                props["TOPOLOGY_ROLE"] = topology_role

            if reject_support_cable_codes:
                existing_code = str(props.get("CODE") or "").strip()
                # Pole labels sit directly beside cable-family polylines in
                # APD. Pxxx/MR...Pxxx is a support identifier, never CABLE.CODE.
                if re.fullmatch(
                    r"P\d+|(?:EXT\.)?MR[.\-_ A-Z0-9]*P\d+",
                    existing_code,
                    re.I,
                ):
                    props["REJECTED_FALSE_CABLE_CODE"] = existing_code
                    for field in ("CODE", "NOM", "ORIGINAL_ID"):
                        props.pop(field, None)
                    feature.instance_id = None
            if topology_role in NON_OPTICAL_CABLE_TOPOLOGY_ROLES:
                props.pop("CAPACITE", None)
                props.pop("CAPACITY_SOURCE", None)
                props["CAPACITY_STATUS"] = "NOT_APPLICABLE"
                props["DISPLAY_LABEL"] = cable_class.replace("_", " ").title()
                props["LABEL_SOURCE"] = "DRAWING_LOCAL_CABLE_TYPE_TABLE"
                props["LABEL_CONFIDENCE"] = 1.0
                props["SEMANTIC_STATUS"] = "SOURCE_CONFIRMED_NON_OPTICAL_CABLE_CLASS"
                props.pop("ORIGINE", None)
                props.pop("EXTREMITE", None)
                feature.fixed_props = props
                stats["cable"] += 1
                continue

            capacity = props.get("CAPACITE")
            capacity_source = str(props.get("CAPACITY_SOURCE") or "")
            if capacity_source:
                try:
                    capacity = int(capacity)
                except (TypeError, ValueError):
                    capacity = None
            else:
                match = _CAPACITY_RE.search(" ".join([feature.layer, *_labels(feature)]))
                capacity = int(match.group(1)) if match else None
                if match:
                    capacity_source = "EXPLICIT_LAYER_OR_OBJECT_TEXT"
            if capacity is not None and capacity_source:
                props["CAPACITE"] = capacity
                props["CAPACITY_SOURCE"] = capacity_source
            else:
                props.pop("CAPACITE", None)
                props.pop("CAPACITY_SOURCE", None)

            role_source = str(props.get("ROLE_SOURCE") or "")
            role = str(props.get("NETWORK_ROLE") or props.get("TYPE_CABLE") or "").upper()
            if not role_source or role not in {"FEEDER", "DISTRIBUTION", "TRANSPORT"}:
                role = ""
                props.pop("TYPE_CABLE", None)
                props.pop("NETWORK_ROLE", None)
                props.pop("ROLE_SOURCE", None)

            parts = []
            if capacity is not None and capacity_source:
                parts.append(f"{capacity} FO")
            if role:
                parts.append(role)
            props["DISPLAY_LABEL"] = " · ".join(parts)
            props["LABEL_SOURCE"] = "+".join(
                value for value in (capacity_source, role_source if role else "") if value
            ) or "NO_SOURCE_EVIDENCE"
            props["LABEL_CONFIDENCE"] = 1.0 if parts else 0.0
            props["SEMANTIC_STATUS"] = "SOURCE_CONFIRMED" if parts else "UNRESOLVED"
            feature.fixed_props = props
            stats["cable"] += 1

        raw_upper = _raw_identifier(feature).upper()
        if hinted and any(token in raw_upper for token in hinted):
            feature.fixed_props["SCHEMATIC_SUPPORTED"] = True
    if layout_root_identifiers:
        _assign_layout_root_identifiers(features)
    return stats


def snap_network_topology(
    features: List[GISFeature], max_distance: float = 8.0
) -> Dict[str, Any]:
    """Snap endpoints while preserving every multi-port FDT/rack footprint.

    A source FDT is an area symbol with one or more physical cable ports.  The
    GeoPackage keeps that footprint, while the strict Morocco-style BOITE
    Shapefile must be a point layer.  Using the polygon centroid for that point
    is rendered from the original footprint in QGIS. We therefore retain every
    source port and never replace the rack centre with one arbitrarily chosen
    cable endpoint; no cable is moved and parallel routes are not collapsed.
    """
    points = [
        feature for feature in features
        if feature.standard_code in {"4101011", "4102011", "4103011", "4104011", "4105011"}
        and feature.geometry is not None and feature.geometry.geom_type == "Point"
    ]
    network_lines = [
        feature for feature in features
        if feature.standard_code in {"4203011", "4204011"}
        and feature.geometry is not None and feature.geometry.geom_type == "LineString"
    ]
    skipped_non_routing = sum(
        1 for feature in network_lines
        if str((feature.fixed_props or {}).get("TOPOLOGY_ROLE") or "").upper()
        in NON_OPTICAL_CABLE_TOPOLOGY_ROLES
    )
    lines = [
        feature for feature in network_lines
        if str((feature.fixed_props or {}).get("TOPOLOGY_ROLE") or "").upper()
        not in NON_OPTICAL_CABLE_TOPOLOGY_ROLES
    ]
    fdt_footprints = [
        (feature, footprint) for feature in features
        if feature.standard_code in {"4103011", "4105011"}
        and str((feature.fixed_props or {}).get("TYPE") or "").upper() == "FDT"
        and (footprint := _symbol_footprint(feature)) is not None
    ]
    snapped = 0
    source_contact_selected = 0
    preserved_ports = 0
    distances: List[float] = []
    remaining = 0
    rack_ports: Dict[int, List[Tuple[Point, str, str]]] = defaultdict(list)
    racks_by_id = {id(feature): feature for feature, _ in fdt_footprints}
    for line in lines:
        coords = list(line.geometry.coords)
        endpoint_codes: List[str] = []
        for index in (0, -1):
            endpoint = Point(coords[index])
            compatible_racks = [
                item for item in fdt_footprints if topology_compatible(line, item[0])
            ]
            rack_entry = min(
                compatible_racks,
                key=lambda item: endpoint.distance(item[1]),
                default=None,
            )
            rack, rack_footprint = rack_entry if rack_entry is not None else (None, None)
            # A rack is an area with multiple physical ports.  Keep the source
            # endpoint wherever it meets/approaches that footprint and only
            # attach the semantic origin/destination reference.
            if (
                line.standard_code == "4203011"
                and rack is not None
                and endpoint.distance(rack_footprint) <= 0.75
            ):
                rack_props = rack.fixed_props if isinstance(rack.fixed_props, dict) else {}
                node_ref = str(
                    rack_props.get("CODE")
                    or rack.instance_id
                    or (f"HANDLE:{rack.handle}" if rack.handle else "")
                )
                # ``HANDLE:...`` is a source-derived topology reference only.
                # It deliberately does not populate the business asset CODE.
                if node_ref:
                    rack_props["TOPOLOGY_NODE_REF"] = node_ref
                    rack.fixed_props = rack_props
                endpoint_codes.append(node_ref)
                rack_ports[id(rack)].append(
                    (endpoint, line.standard_code, str(line.handle or ""))
                )
                preserved_ports += 1
                continue
            if line.standard_code == "4203011":
                candidates = [
                    point for point in points
                    if point.standard_code in {"4101011", "4102011", "4103011", "4105011"}
                    and topology_compatible(line, point)
                ]
            else:
                candidates = [
                    point for point in points
                    if point.standard_code == "4104011" and topology_compatible(line, point)
                ]
            ranked = sorted(
                candidates,
                key=lambda item: endpoint.distance(item.geometry),
            )
            nearest = ranked[0] if ranked else None
            if nearest is not None and len(ranked) > 1:
                best_distance = endpoint.distance(nearest.geometry)
                tie_tolerance = max(1e-8, min(0.25, max_distance * 0.05))
                tied = [
                    item for item in ranked
                    if endpoint.distance(item.geometry)
                    <= best_distance + tie_tolerance
                ]
                source_contacts = [
                    item for item in tied
                    if (
                        (footprint := _symbol_footprint(item)) is not None
                        and endpoint.distance(footprint) <= 1e-8
                    )
                ]
                if len(source_contacts) == 1:
                    # A block insertion point can be offset from the drawn
                    # symbol.  The original symbol envelope touching the source
                    # endpoint is stronger evidence than a near-equal point
                    # distance and remains valid on unseen drawings.
                    nearest = source_contacts[0]
                    source_contact_selected += 1
                else:
                    framework_tied = _shared_tree_candidates(line, tied)
                    if len(framework_tied) == 1:
                        nearest = framework_tied[0]
                    elif len(tied) > 1:
                        nearest = None
            distance = float(endpoint.distance(nearest.geometry)) if nearest else float("inf")
            if nearest is not None and distance <= max_distance:
                coords[index] = tuple(nearest.geometry.coords[0])
                endpoint_codes.append(str((nearest.fixed_props or {}).get("CODE") or nearest.instance_id or ""))
                snapped += 1
                distances.append(distance)
            else:
                endpoint_codes.append("")
                remaining += 1
        line.geometry = LineString(coords)
        props = line.fixed_props if isinstance(line.fixed_props, dict) else {}
        if endpoint_codes[0]:
            props["ORIGINE"] = endpoint_codes[0]
        if endpoint_codes[1]:
            props["EXTREMITE"] = endpoint_codes[1]
        props["TOPOLOGY_STATUS"] = "SNAPPED" if all(endpoint_codes) else "PARTIAL"
        line.fixed_props = props

    anchored_racks = 0
    for rack_id, observations in rack_ports.items():
        rack = racks_by_id[rack_id]
        # CABLE is the business network whose visual/topological membership the
        # BOITE marker must express.  INFRASTRUCTURE observations are a valid
        # fallback for drawings that contain only a carrier route.
        cable_ports = [point for point, code, _ in observations if code == "4203011"]
        candidates = cable_ports or [point for point, _, _ in observations]
        coordinate_counts = Counter(
            (round(point.x, 12), round(point.y, 12)) for point in candidates
        )
        unique = set(coordinate_counts)
        props = rack.fixed_props if isinstance(rack.fixed_props, dict) else {}
        props["TOPOLOGY_PORT_COUNT"] = len(unique)
        props["CONNECTED_CABLE_COUNT"] = len(cable_ports)
        connected_handles = sorted({
            handle for _, code, handle in observations
            if code == "4203011" and handle
        })
        if connected_handles:
            props["CONNECTED_CABLE_HANDLES"] = ";".join(connected_handles)
        if unique:
            port_points = [Point(x, y) for x, y in sorted(unique)]
            props["TOPOLOGY_PORTS_WKT"] = MultiPoint(port_points).wkt
            props["TOPOLOGY_PORT_SOURCE"] = "SOURCE_CABLE_ENDPOINTS_AT_FDT_FOOTPRINT"
            ranked_ports = sorted(
                coordinate_counts.items(), key=lambda item: (-item[1], item[0])
            )
            dominant = ranked_ports[0]
            has_unique_dominant = (
                len(ranked_ports) == 1
                or dominant[1] > ranked_ports[1][1]
            )
            anchor = None
            anchor_status = ""
            anchor_evidence = ""
            if has_unique_dominant:
                anchor = Point(*dominant[0])
                anchor_status = "DOMINANT_SOURCE_PORT_ANCHOR"
                anchor_evidence = (
                    "UNIQUE_OR_STRICTLY_DOMINANT_FDT_PORT;ALL_PORTS_PRESERVED"
                )
            elif rack.geometry is not None and not rack.geometry.is_empty:
                # A BOITE layer remains Point-compatible for the eight-layer
                # delivery, but an FDT/rack can have several real boundary
                # contacts.  When no port is topologically dominant, use the
                # uniquely nearest *source contact* to the original block
                # insertion as the display/graph anchor.  This is not a port
                # deletion or a claim that the selected contact is the only
                # physical port: TOPOLOGY_PORTS_WKT keeps the complete set.
                by_source_insertion = sorted(
                    (
                        (float(rack.geometry.distance(point)), point)
                        for point in port_points
                    ),
                    key=lambda item: (item[0], item[1].x, item[1].y),
                )
                nearest_distance, nearest_port = by_source_insertion[0]
                second_distance = (
                    by_source_insertion[1][0]
                    if len(by_source_insertion) > 1 else float("inf")
                )
                distance_tolerance = max(1e-9, abs(nearest_distance) * 1e-9)
                if second_distance - nearest_distance > distance_tolerance:
                    anchor = nearest_port
                    anchor_status = "NEAREST_SOURCE_INSERTION_PORT_ANCHOR"
                    anchor_evidence = (
                        "UNIQUE_NEAREST_FDT_PORT_TO_SOURCE_INSERTION;"
                        "ALL_PORTS_PRESERVED"
                    )
            if anchor is not None:
                if rack.geometry is not None and not rack.geometry.equals(anchor):
                    props.setdefault("ORIGINAL_X", float(rack.geometry.x))
                    props.setdefault("ORIGINAL_Y", float(rack.geometry.y))
                    rack.geometry = anchor
                props["TOPOLOGY_ANCHOR_WKT"] = anchor.wkt
                props["MOUNT_GEOMETRY_STATUS"] = anchor_status
                props["MOUNT_GEOMETRY_EVIDENCE"] = anchor_evidence
        props["TOPOLOGY_STATUS"] = "ON_CABLE" if cable_ports else "ON_INFRASTRUCTURE"
        props["TOPOLOGY_REPAIR"] = "PRESERVE_FOOTPRINT_AND_SOURCE_PORTS"
        props["TOPOLOGY_EVIDENCE"] = (
            "SOURCE_CABLE_PORTS_TOUCH_DEVICE_FOOTPRINT"
            if cable_ports else "SOURCE_INFRASTRUCTURE_PORTS_TOUCH_DEVICE_FOOTPRINT"
        )
        rack.fixed_props = props
        anchored_racks += 1
    return {
        "lines": len(lines),
        "skipped_non_routing": skipped_non_routing,
        "snapped_endpoints": snapped,
        "source_symbol_contact_selected": source_contact_selected,
        "preserved_rack_ports": preserved_ports,
        "anchored_racks": anchored_racks,
        "remaining_endpoints": remaining,
        "max_snap_distance": max(distances) if distances else 0.0,
    }


def ensure_infrastructure_coverage(
    features: List[GISFeature],
    confirmed_encasement: bool = False,
    confirmation_source: str = "",
) -> int:
    """Create missing carriers without using INF as an unknown-CABLE bucket.

    Every derived carrier records its source cable.  When an external review
    confirms encasement, the caller supplies that evidence token explicitly;
    the algorithm itself does not recognize a project or country.
    """
    cables = [feature for feature in features if _is_optical_cable(feature)]
    infrastructure = [feature for feature in features if feature.standard_code == "4204011"]

    # A confirmed carrier is a network, not a one-record shadow of each cable.
    # Node and dissolve its uncovered cable linework so every emitted feature
    # is a stable link between junctions.  This is intentionally evidence-
    # gated: a cable alone still does not prove a duct/aerial/facade carrier.
    if confirmed_encasement and confirmation_source:
        explicit_infrastructure = [
            feature for feature in infrastructure
            if str((feature.fixed_props or {}).get("SEMANTIC_STATUS") or "")
            != "DERIVED_CONFIRMED_ENCASEMENT"
        ]
        explicit_union = unary_union([
            feature.geometry for feature in explicit_infrastructure
            if feature.geometry is not None and not feature.geometry.is_empty
        ]) if explicit_infrastructure else None
        uncovered = []
        for cable in cables:
            if cable.geometry is None or cable.geometry.is_empty:
                continue
            tolerance = 1e-10 if cable.source_crs == 4326 else 0.001
            if (
                explicit_union is not None
                and not explicit_union.is_empty
                and cable.geometry.difference(explicit_union.buffer(tolerance)).length
                <= tolerance
            ):
                continue
            uncovered.append(cable)
        if not uncovered:
            return 0

        noded = unary_union([feature.geometry for feature in uncovered])
        network = linemerge(noded) if noded.geom_type == "MultiLineString" else noded
        segments = list(network.geoms) if network.geom_type == "MultiLineString" else [network]
        added = 0
        for index, geometry in enumerate(segments, 1):
            if geometry.is_empty or geometry.geom_type != "LineString" or geometry.length <= 1e-12:
                continue
            sources = [
                cable for cable in uncovered
                if geometry.intersection(cable.geometry).length > 1e-12
            ]
            if not sources:
                # Numeric fallback only when exact attribution failed.  A
                # buffered point crossing must not make every incident cable
                # look like the owner of the whole carrier link.
                overlap_tolerance = (
                    1e-10 if any(item.source_crs == 4326 for item in uncovered) else 0.001
                )
                sources = [
                    cable for cable in uncovered
                    if geometry.intersection(
                        cable.geometry.buffer(overlap_tolerance)
                    ).length >= geometry.length * 0.5
                ]
            if not sources:
                continue
            source_handles = sorted(str(item.handle) for item in sources)
            family_text = " ".join(
                " ".join([
                    item.layer,
                    str((item.fixed_props or {}).get("CABLE_FAMILY") or ""),
                ])
                for item in sources
            ).upper()
            explicit_mode = "FACADE" if "FACADE" in family_text else (
                "AERIEN" if "ADSS" in family_text or "AERIEN" in family_text else None
            )
            derived_props = {
                "SOURCE_CABLE_HANDLES": json.dumps(source_handles, ensure_ascii=False),
                "SOURCE_CABLE_COUNT": len(source_handles),
                "SEMANTIC_STATUS": "DERIVED_CONFIRMED_ENCASEMENT",
                "ENCLOSURE_EVIDENCE": confirmation_source,
                "DERIVATION_RULE_VERSION": "INF-CARRIER-v4-NODED-NETWORK",
            }
            if len(sources) == 1:
                source_props = sources[0].fixed_props or {}
                derived_props.update({
                    "SOURCE_CABLE": source_props.get("CODE"),
                    "SOURCE_CABLE_HANDLE": sources[0].handle,
                    "TOPOLOGY_LAYOUTS": source_props.get("TOPOLOGY_LAYOUTS"),
                    "TOPOLOGY_LAYOUT_SOURCE": source_props.get("TOPOLOGY_LAYOUT_SOURCE"),
                    "TOPOLOGY_FRAMEWORK_IDS": source_props.get("TOPOLOGY_FRAMEWORK_IDS"),
                    "TOPOLOGY_FRAMEWORK_CONFIDENCE": source_props.get(
                        "TOPOLOGY_FRAMEWORK_CONFIDENCE"
                    ),
                })
            if explicit_mode:
                derived_props["TYPE"] = explicit_mode
                derived_props["TYPE_SOURCE"] = "EXPLICIT_CABLE_LAYER_MODE"
            else:
                derived_props["TYPE_NULL_REASON"] = (
                    "CARRIER_CONFIRMED_INSTALLATION_MODE_UNPROVEN"
                )
            feature = GISFeature(
                handle=f"INF-NODED-{index:04d}-{'-'.join(source_handles)[:48]}",
                feature_type="INFRASTRUCTURE",
                standard_code="4204011",
                ext_code=3,
                geometry=LineString(geometry.coords),
                layer="INFRASTRUCTURE",
                source_file=sources[0].source_file,
                confidence=0.95,
                category_type="stuff",
                source_crs=sources[0].source_crs,
                fixed_props=derived_props,
            )
            features.append(feature)
            added += 1
        return added

    added = 0
    for cable in cables:
        if cable.geometry is None or cable.geometry.is_empty:
            continue
        covered = any(
            infra.geometry is not None
            and not infra.geometry.is_empty
            and infra.geometry.equals_exact(cable.geometry, 0.001)
            for infra in infrastructure
        )
        if covered:
            continue
        cprops = cable.fixed_props or {}
        family_text = " ".join([cable.layer, str(cprops.get("CABLE_FAMILY") or "")]).upper()
        explicit_mode = "FACADE" if "FACADE" in family_text else (
            "AERIEN" if "ADSS" in family_text or "AERIEN" in family_text else None
        )
        derived_props = {
            "SOURCE_CABLE": cprops.get("CODE"),
            "SOURCE_CABLE_HANDLE": cable.handle,
            "ORIGINE": cprops.get("ORIGINE"),
            "EXTREMITE": cprops.get("EXTREMITE"),
            "SEMANTIC_STATUS": "DERIVED_FROM_CABLE",
            "TOPOLOGY_LAYOUTS": cprops.get("TOPOLOGY_LAYOUTS"),
            "TOPOLOGY_LAYOUT_SOURCE": cprops.get("TOPOLOGY_LAYOUT_SOURCE"),
            "TOPOLOGY_FRAMEWORK_IDS": cprops.get("TOPOLOGY_FRAMEWORK_IDS"),
            "TOPOLOGY_FRAMEWORK_CONFIDENCE": cprops.get("TOPOLOGY_FRAMEWORK_CONFIDENCE"),
        }
        if confirmed_encasement and confirmation_source:
            derived_props.update({
                "SOURCE_CABLE_HANDLES": json.dumps([str(cable.handle)], ensure_ascii=False),
                "SOURCE_CABLE_COUNT": 1,
                "SEMANTIC_STATUS": "DERIVED_CONFIRMED_ENCASEMENT",
                "ENCLOSURE_EVIDENCE": confirmation_source,
                "DERIVATION_RULE_VERSION": "INF-CARRIER-v3-EVIDENCE-DRIVEN",
            })
            if explicit_mode:
                derived_props["TYPE"] = explicit_mode
                derived_props["TYPE_SOURCE"] = "EXPLICIT_CABLE_LAYER_MODE"
            else:
                derived_props["TYPE_NULL_REASON"] = (
                    "CARRIER_CONFIRMED_INSTALLATION_MODE_UNPROVEN"
                )
        else:
            if explicit_mode:
                derived_props["TYPE"] = explicit_mode
                derived_props["TYPE_SOURCE"] = "EXPLICIT_CABLE_LAYER_MODE"
            else:
                derived_props["TYPE_NULL_REASON"] = "CARRIER_INSTALLATION_MODE_UNPROVEN"
        feature = GISFeature(
            handle=f"INF-{cable.handle}",
            feature_type="INFRASTRUCTURE",
            standard_code="4204011",
            ext_code=3,
            geometry=LineString(cable.geometry.coords),
            layer="INFRASTRUCTURE",
            source_file=cable.source_file,
            confidence=0.95,
            category_type="stuff",
            source_crs=cable.source_crs,
            fixed_props=derived_props,
        )
        features.append(feature)
        infrastructure.append(feature)
        added += 1
    return added


def remove_degenerate_network_edges(
    features: List[GISFeature],
    tolerance: float = 1e-9,
) -> int:
    """Remove delivery-only zero-length/self-loop cable artifacts.

    Endpoint snapping can collapse a tiny CAD symbol-boundary fragment onto a
    single enclosure.  Such a feature is not an operational cable, cannot carry
    a line label, and violates the Morocco topology model.  Source handles and
    raw geometry remain available in the CAD audit; only the clean eight-layer
    delivery list is filtered.
    """
    kept: List[GISFeature] = []
    removed = 0
    for feature in features:
        if feature.standard_code not in {"4203011", "4204011"}:
            kept.append(feature)
            continue
        geometry = feature.geometry
        props = feature.fixed_props or {}
        same_endpoint = bool(
            props.get("ORIGINE")
            and props.get("EXTREMITE")
            and props.get("ORIGINE") == props.get("EXTREMITE")
        )
        if geometry is None or geometry.is_empty or geometry.length <= tolerance or same_endpoint:
            removed += 1
            continue
        kept.append(feature)
    features[:] = kept
    return removed


def clean_business_features(features: Iterable[GISFeature]) -> List[GISFeature]:
    """Return only the exact eight-layer business model."""
    clean: List[GISFeature] = []
    for feature in features:
        layer = BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code))
        if not layer or (feature.fixed_props or {}).get("DATA_ROLE") == "RELATION":
            continue
        feature.layer = layer
        clean.append(feature)
    return clean
