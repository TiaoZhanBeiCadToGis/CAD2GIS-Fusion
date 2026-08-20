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
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize, substring, unary_union

from .models import CADPrimitive, GISFeature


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


def _role(item: CADPrimitive) -> str:
    return str((getattr(item, "block_attrs", {}) or {}).get("layout_role") or "")


def physical_annotations(annotations: Iterable[CADPrimitive]) -> List[CADPrimitive]:
    return [a for a in annotations if _role(a) not in NON_PHYSICAL_ROLES]


def derive_immeubles_from_annotations(
    features: List[GISFeature],
    annotations: Sequence[CADPrimitive],
    source_file: str,
    source_crs: Optional[int],
) -> Dict[str, Any]:
    """Recover source-confirmed ``Imm NN`` building labels as IMB points.

    These labels are accepted only in physical space.  Duplicate numbers are
    reported and skipped instead of silently creating duplicate business CODEs.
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
    if original and original != code:
        props["ORIGINAL_ID"] = original
    props["CODE"] = code
    props["DISPLAY_LABEL"] = code
    props["LABEL_SOURCE"] = "SOURCE_IDENTIFIER" if source_confirmed else "DETERMINISTIC_FALLBACK"
    props["LABEL_CONFIDENCE"] = 1.0 if source_confirmed else 0.55
    props["SEMANTIC_STATUS"] = "SOURCE_CONFIRMED" if source_confirmed else "INFERRED_REVIEW"
    feature.fixed_props = props
    feature.instance_id = code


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
            return Polygon(geometry.coords)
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
        stats["zone_candidates"] = len(candidate_targets)
        stats["validated_boundary_candidates"] = len(qualified)
        stats["boundary_relation"] = "nested" if inner_choice else "coincident"

    if candidates or physical_boundary_found:
        stats["status"] = "source_confirmed"
    elif stats.get("zone_candidates"):
        stats["status"] = "pending_review"
    else:
        stats["status"] = "not_detected"
    return stats


def align_pbos_to_cables(
    features: List[GISFeature], max_distance: float = 8.0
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
    """
    cables = [
        feature for feature in features
        if feature.standard_code == "4203011"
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
    nearest_selected = 0
    unresolved: List[str] = []
    distances: List[float] = []

    def footprint(feature: GISFeature):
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
        symbol = footprint(pbo)
        candidates = [] if symbol is None else [
            cable for cable in cables if symbol.distance(cable.geometry) <= 1e-8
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
            if family_choice in candidates:
                nearest = family_choice
            else:
                nearest = min(
                    candidates,
                    key=lambda cable: pbo.geometry.distance(cable.geometry),
                )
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
            nearest = min(
                cables,
                key=lambda cable: pbo.geometry.distance(cable.geometry),
                default=None,
            )
            selection = "NEAREST_POINT_FALLBACK"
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
        props["CONNECTED_CABLE"] = str((nearest.fixed_props or {}).get("CODE") or nearest.handle)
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
) -> Dict[str, int]:
    """Fill ``BOITE.CODE_PTC`` only from one nearby source-coded pole.

    An uncoded or ambiguous pole remains audit evidence; this function never
    manufactures a pole identifier and never replaces an existing CODE_PTC.
    """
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
    }
    for boite in boites:
        props = boite.fixed_props if isinstance(boite.fixed_props, dict) else {}
        if str(props.get("CODE_PTC") or "").strip():
            stats["preserved"] += 1
            continue
        point = (
            boite.geometry if boite.geometry.geom_type == "Point"
            else boite.geometry.representative_point()
        )
        nearby = sorted(
            (
                (float(point.distance(pole.geometry)), pole)
                for pole in poles
                if point.distance(pole.geometry) <= max_distance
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
        pole_code = str((nearest.fixed_props or {}).get("CODE") or "").strip()
        props["SUPPORT_DISTANCE"] = nearest_distance
        if not pole_code:
            props["SUPPORT_LINK_STATUS"] = "POLE_CODE_MISSING"
            props["SUPPORT_CANDIDATE_HANDLE"] = nearest.handle
            boite.fixed_props = props
            stats["uncoded"] += 1
            continue
        props["CODE_PTC"] = pole_code
        props["SUPPORT_LINK_STATUS"] = "SOURCE_CODED_POLE"
        props["SUPPORT_LINK_EVIDENCE"] = "UNIQUE_NEAREST_POLE_WITHIN_TOLERANCE"
        boite.fixed_props = props
        stats["linked"] += 1
    return stats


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
        if feature.standard_code == "4203011"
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


def normalize_morocco_identifiers(
    features: List[GISFeature],
    annotations: Sequence[CADPrimitive],
    region_code: str,
    schematic_hints: Optional[Dict[str, Any]] = None,
    annotation_distance: float = 8.0,
    drawing_profile: str = "morocco",
) -> Dict[str, int]:
    """Normalize source identifiers and types without manufacturing CODEs."""
    annotations = physical_annotations(annotations)
    indonesia = str(drawing_profile or "").lower() == "indonesia"
    hinted = {str(value).upper() for value in (schematic_hints or {}).get("codes", [])}
    stats = {"pbo": 0, "fat": 0, "bpe": 0, "fdt": 0, "ptech": 0, "cable": 0}

    for feature in features:
        props = feature.fixed_props if isinstance(feature.fixed_props, dict) else {}
        if feature.standard_code in {"4103011", "4105011"}:
            raw = _raw_identifier(feature)
            subtype = str(props.get("TYPE") or props.get("NATURE") or "").upper()
            is_fdt = subtype == "FDT" or "FDT" in raw.upper()
            # Ordinary enclosures use their symbol centre.  FDT/rack symbols
            # retain a polygon footprint so several original boundary ports do
            # not collapse onto one artificial centre point.
            if is_fdt:
                bounds = _json_object(feature.block_attrs_json).get("symbol_bounds")
                if isinstance(bounds, list) and len(bounds) == 4:
                    try:
                        feature.geometry = box(*[float(value) for value in bounds])
                    except (TypeError, ValueError):
                        pass
            elif feature.geometry is not None and feature.geometry.geom_type != "Point":
                feature.geometry = feature.geometry.centroid
            pb = _PB_RE.search(raw)
            bj = _BJ_RE.search(raw)
            if not bj and "CLOSURE" in subtype:
                bj = _nearest_annotation_text(feature, annotations, _BJ_RE, annotation_distance)

            if is_fdt:
                props["TYPE"] = "FDT"
                match = re.search(r"(?i)\b(?:FDT|RACK)[-_ ]*0*(\d+)\b", raw)
                if match:
                    _set_code(feature, f"FDT-{int(match.group(1)):02d}", raw, True)
                else:
                    props.pop("CODE", None)
                    feature.instance_id = None
                stats["fdt"] += 1
            elif pb or subtype in {"SLIMBOX", "FAT", "PBO", "BLACKBOX"}:
                local_type = "FAT" if indonesia and subtype == "FAT" else "PBO"
                props["TYPE"] = local_type
                if pb:
                    _set_code(feature, re.sub(r"[_ ]+", "-", pb.group(0).upper()), raw, True)
                else:
                    props.pop("CODE", None)
                    feature.instance_id = None
                stats[local_type.lower()] += 1
            elif bj or "CLOSURE" in subtype or subtype == "BPE":
                props["TYPE"] = "BPE"
                if bj:
                    _set_code(feature, f"BJ-{int(bj.group(1)):02d}", raw, True)
                else:
                    props.pop("CODE", None)
                    feature.instance_id = None
                stats["bpe"] += 1
            feature.fixed_props = props

        elif feature.standard_code == "4104011":
            # A PTECH class name is not an asset identifier.  Preserve explicit
            # operator codes such as IAM-CHA/IAM-FAC when present, but never
            # manufacture PTECH-<region>-NNNN for unlabeled Indonesian poles.
            raw = _raw_identifier(feature)
            source_layer = str(feature.layer or "").strip()
            explicit = re.search(
                r"\b(?:PTECH|IAM[-_ ]?(?:FAC|CHA)|INWI[-_ ]?(?:FAC|CHA))[-_ ]?\d+\b",
                raw,
                re.I,
            )
            source_type_label = (
                source_layer.replace("_", " ").title()
                if source_layer else "Technical Point"
            )
            is_indonesia_pole = indonesia and bool(re.search(r"\bPOLE\b", source_layer, re.I))
            props["TYPE"] = "APPUI" if is_indonesia_pole else source_type_label
            if is_indonesia_pole:
                props["SOURCE_TYPE_LABEL"] = source_type_label
            props["SOURCE_LAYER"] = source_layer
            if explicit:
                source_code = re.sub(r"[_ ]+", "-", explicit.group(0).upper())
                _set_code(feature, source_code, explicit.group(0), source_confirmed=True)
            else:
                for field in ("CODE", "ORIGINAL_ID"):
                    props.pop(field, None)
                # The CAD layer is valid equipment-type evidence even when no
                # operator asset number is present.  Expose that source label
                # without fabricating a PTECH-... identifier.
                props["DISPLAY_LABEL"] = source_type_label
                props["LABEL_SOURCE"] = "SOURCE_LAYER_TYPE"
                props["LABEL_CONFIDENCE"] = 0.9
                props["SEMANTIC_STATUS"] = "SOURCE_CONFIRMED_TYPE_ONLY"
                props["IDENTIFIER_STATUS"] = "SOURCE_NOT_PROVIDED"
            feature.fixed_props = props
            stats["ptech"] += 1

        elif feature.standard_code == "4203011":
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
        == "NON_ROUTING_SUPPORT"
    )
    lines = [
        feature for feature in network_lines
        if str((feature.fixed_props or {}).get("TOPOLOGY_ROLE") or "").upper()
        != "NON_ROUTING_SUPPORT"
    ]
    fdt_footprints = [
        feature for feature in features
        if feature.standard_code in {"4103011", "4105011"}
        and str((feature.fixed_props or {}).get("TYPE") or "").upper() == "FDT"
        and feature.geometry is not None and feature.geometry.geom_type in {"Polygon", "MultiPolygon"}
    ]
    snapped = 0
    preserved_ports = 0
    distances: List[float] = []
    remaining = 0
    rack_ports: Dict[int, List[Tuple[Point, str]]] = defaultdict(list)
    racks_by_id = {id(feature): feature for feature in fdt_footprints}
    for line in lines:
        coords = list(line.geometry.coords)
        endpoint_codes: List[str] = []
        for index in (0, -1):
            endpoint = Point(coords[index])
            rack = min(
                fdt_footprints,
                key=lambda item: endpoint.distance(item.geometry),
                default=None,
            )
            # A rack is an area with multiple physical ports.  Keep the source
            # endpoint wherever it meets/approaches that footprint and only
            # attach the semantic origin/destination reference.
            if (
                line.standard_code == "4203011"
                and rack is not None
                and endpoint.distance(rack.geometry) <= 0.75
            ):
                endpoint_codes.append(str(
                    (rack.fixed_props or {}).get("CODE") or rack.instance_id or ""
                ))
                rack_ports[id(rack)].append((endpoint, line.standard_code))
                preserved_ports += 1
                continue
            if line.standard_code == "4203011":
                candidates = [
                    point for point in points
                    if point.standard_code in {"4101011", "4102011", "4103011", "4105011"}
                ]
            else:
                candidates = [point for point in points if point.standard_code == "4104011"]
            nearest = min(candidates, key=lambda item: endpoint.distance(item.geometry), default=None)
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
        cable_ports = [point for point, code in observations if code == "4203011"]
        candidates = cable_ports or [point for point, _ in observations]
        unique = {
            (round(point.x, 12), round(point.y, 12)) for point in candidates
        }
        props = rack.fixed_props if isinstance(rack.fixed_props, dict) else {}
        props["TOPOLOGY_PORT_COUNT"] = len(unique)
        props["CONNECTED_CABLE_COUNT"] = len(cable_ports)
        props["TOPOLOGY_STATUS"] = "ON_CABLE" if cable_ports else "ON_INFRASTRUCTURE"
        props["TOPOLOGY_REPAIR"] = "PRESERVE_FOOTPRINT_AND_SOURCE_PORTS"
        props["TOPOLOGY_EVIDENCE"] = (
            "SOURCE_CABLE_PORTS_TOUCH_FDT_FOOTPRINT"
            if cable_ports else "SOURCE_INFRASTRUCTURE_PORTS_TOUCH_FDT_FOOTPRINT"
        )
        rack.fixed_props = props
        anchored_racks += 1
    return {
        "lines": len(lines),
        "skipped_non_routing": skipped_non_routing,
        "snapped_endpoints": snapped,
        "preserved_rack_ports": preserved_ports,
        "anchored_racks": anchored_racks,
        "remaining_endpoints": remaining,
        "max_snap_distance": max(distances) if distances else 0.0,
    }


def ensure_infrastructure_coverage(features: List[GISFeature]) -> int:
    """Create a carrier line coincident with every cable if one is absent."""
    cables = [feature for feature in features if feature.standard_code == "4203011"]
    infrastructure = [feature for feature in features if feature.standard_code == "4204011"]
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
        infra_type = "FACADE" if "FACADE" in family_text else (
            "AERIAL" if "ADSS" in family_text or "AERIEN" in family_text else "UNDERGROUND"
        )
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
            fixed_props={
                "TYPE": infra_type,
                "SOURCE_CABLE": cprops.get("CODE"),
                "SOURCE_CABLE_HANDLE": cable.handle,
                "ORIGINE": cprops.get("ORIGINE"),
                "EXTREMITE": cprops.get("EXTREMITE"),
                "SEMANTIC_STATUS": "DERIVED_FROM_CABLE",
            },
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
