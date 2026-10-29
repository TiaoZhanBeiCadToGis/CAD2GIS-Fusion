"""Evidence-driven Homepass to FAT service-area relationship recovery."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

from shapely.geometry import Point, Polygon

from .models import CADPrimitive, GISFeature
from .network_postprocessor import BUSINESS_LAYER_BY_CODE
from .relation_matching import unique_complete_matching


def _layer_key(value: Any) -> str:
    return str(value or "").strip().casefold()


def _point_of(item: CADPrimitive) -> Optional[Point]:
    geometry = item.geometry
    if geometry is None or geometry.is_empty:
        return None
    if geometry.geom_type == "Point":
        return geometry
    return geometry.centroid


def _area_polygon(
    primitive: CADPrimitive,
    allow_ordered_open_area_closure: bool,
) -> Optional[Tuple[Polygon, str]]:
    geometry = primitive.geometry
    if geometry is None or geometry.is_empty:
        return None
    if geometry.geom_type == "Polygon":
        polygon = geometry
        evidence = "SOURCE_POLYGON"
    elif geometry.geom_type == "LineString" and geometry.is_ring:
        polygon = Polygon(geometry.coords)
        evidence = "SOURCE_CLOSED_POLYLINE"
    elif (
        geometry.geom_type == "LineString"
        and allow_ordered_open_area_closure
        and str(primitive.entity_type or "").upper() in {"LWPOLYLINE", "POLYLINE"}
        and len(geometry.coords) >= 3
    ):
        polygon = Polygon(geometry.coords)
        evidence = "ORDERED_SOURCE_POLYLINE_PROFILE_CONFIRMED"
    else:
        return None
    if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
        return None
    return polygon, evidence


def _ordered_open_polygon(primitive: CADPrimitive) -> Optional[Polygon]:
    geometry = primitive.geometry
    if (
        geometry is None
        or geometry.is_empty
        or geometry.geom_type != "LineString"
        or geometry.is_ring
        or str(primitive.entity_type or "").upper() not in {"LWPOLYLINE", "POLYLINE"}
        or len(geometry.coords) < 3
    ):
        return None
    polygon = Polygon(geometry.coords)
    if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
        return None
    return polygon


def _service_boites(
    features: Sequence[GISFeature], service_boite_types: Sequence[str],
) -> List[GISFeature]:
    allowed = {str(value).strip().upper() for value in service_boite_types}
    return [
        feature
        for feature in features
        if BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code)) == "BOITE"
        and feature.geometry is not None
        and not feature.geometry.is_empty
        and feature.geometry.geom_type == "Point"
        and str((feature.fixed_props or {}).get("TYPE") or "").strip().upper()
        in allowed
    ]


def backfill_service_relation_codes(features: Sequence[GISFeature]) -> Dict[str, int]:
    """Resolve IMB.BPE_CODE after formal BOITE CODE assignment.

    Geometric service resolution deliberately runs in source CAD coordinates,
    while project/source CODE finalization happens later.  The immutable source
    handle bridges those stages.  Duplicate handles or conflicting pre-existing
    references are never guessed through.
    """

    boite_by_source_handle: Dict[str, List[GISFeature]] = defaultdict(list)
    for feature in features:
        if BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code)) != "BOITE":
            continue
        props = feature.fixed_props or {}
        aliases = {
            str(feature.handle or "").strip(),
            str(props.get("SOURCE_HANDLE") or "").strip(),
        }
        for alias in aliases - {""}:
            boite_by_source_handle[alias].append(feature)

    stats = {"linked": 0, "unchanged": 0, "conflicts": 0, "unresolved": 0}
    for feature in features:
        if BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code)) != "IMB":
            continue
        props = feature.fixed_props or {}
        relation_handle = str(
            props.get("SERVICE_BOITE_SOURCE_HANDLE") or ""
        ).strip()
        if not relation_handle:
            continue
        candidates = boite_by_source_handle.get(relation_handle, [])
        if len(candidates) != 1:
            props["BPE_CODE_STATUS"] = "UNRESOLVED_NON_UNIQUE_SERVICE_BOITE_HANDLE"
            stats["unresolved"] += 1
            continue
        code = str((candidates[0].fixed_props or {}).get("CODE") or "").strip()
        if not code:
            props["BPE_CODE_STATUS"] = "UNRESOLVED_SERVICE_BOITE_WITHOUT_FORMAL_CODE"
            stats["unresolved"] += 1
            continue
        existing = str(props.get("BPE_CODE") or "").strip()
        if existing and existing != code:
            props["BPE_CODE_STATUS"] = "CONFLICT_REVIEW"
            props["BPE_CODE_RESOLVED_CANDIDATE"] = code
            stats["conflicts"] += 1
            continue
        if existing == code:
            props.setdefault("BPE_CODE_STATUS", "CONFIRMED_SERVICE_RELATION")
            stats["unchanged"] += 1
            continue
        props["BPE_CODE"] = code
        props["BPE_CODE_SOURCE"] = (
            "SERVICE_BOITE_SOURCE_HANDLE_AFTER_FORMAL_CODE_ASSIGNMENT"
        )
        props["BPE_CODE_STATUS"] = "CONFIRMED_SERVICE_RELATION"
        stats["linked"] += 1
    return stats


def _area_boite_assignments(
    areas: Sequence[Tuple[CADPrimitive, Polygon, str]],
    boites: Sequence[GISFeature],
    tolerance: float,
) -> Tuple[Dict[int, int], str, Dict[int, set[int]]]:
    candidates = {
        area_index: {
            boite_index
            for boite_index, boite in enumerate(boites)
            if float(polygon.distance(boite.geometry)) <= tolerance
        }
        for area_index, (_primitive, polygon, _evidence) in enumerate(areas)
    }
    complete = unique_complete_matching(candidates, set(range(len(boites))))
    if complete is not None:
        return complete, "UNIQUE_COMPLETE_AREA_BOITE_MATCHING", candidates

    boite_claims: Dict[int, List[int]] = defaultdict(list)
    for area_index, values in candidates.items():
        if len(values) == 1:
            boite_claims[next(iter(values))].append(area_index)
    local = {
        area_indices[0]: boite_index
        for boite_index, area_indices in boite_claims.items()
        if len(area_indices) == 1
    }
    return local, "LOCAL_INTRINSICALLY_UNIQUE_AREA_BOITE", candidates


def derive_homepass_service_imbs(
    features: List[GISFeature],
    annotations: Sequence[CADPrimitive],
    area_primitives: Sequence[CADPrimitive],
    source_file: str,
    source_crs: Optional[int],
    *,
    review_features: Optional[List[GISFeature]] = None,
    homepass_layers: Sequence[str] = ("Home Number",),
    area_layers: Sequence[str] = ("FAT AREA FDT 1",),
    service_boite_types: Sequence[str] = ("FAT",),
    area_boite_tolerance: float = 8.0,
    allow_ordered_open_area_closure: bool = False,
    code_prefix: str = "",
    require_service_plan_extent: bool = False,
) -> Dict[str, Any]:
    """Create source-anchored IMBs and recover their unique FAT relation."""

    homepass_layer_keys = {_layer_key(value) for value in homepass_layers}
    area_layer_keys = {_layer_key(value) for value in area_layers}
    homepasses = [
        (annotation, point, str(annotation.text_content or "").strip())
        for annotation in annotations
        if _layer_key(annotation.layer) in homepass_layer_keys
        and (point := _point_of(annotation)) is not None
        and str(annotation.text_content or "").strip()
    ]
    areas: List[Tuple[CADPrimitive, Polygon, str]] = []
    invalid_area_candidates: List[Tuple[CADPrimitive, Optional[Polygon], str]] = []
    invalid_area_handles: List[str] = []
    for primitive in area_primitives:
        if _layer_key(primitive.layer) not in area_layer_keys:
            continue
        result = _area_polygon(primitive, allow_ordered_open_area_closure)
        if result is None:
            invalid_area_handles.append(str(primitive.handle))
            open_polygon = _ordered_open_polygon(primitive)
            reason = (
                "OPEN_AREA_CLOSURE_NOT_AUTHORIZED"
                if open_polygon is not None and not allow_ordered_open_area_closure
                else "INVALID_ORDERED_AREA_POLYGON"
            )
            invalid_area_candidates.append((primitive, open_polygon, reason))
            continue
        polygon, evidence = result
        areas.append((primitive, polygon, evidence))

    boites = _service_boites(features, service_boite_types)
    area_to_boite, matching_evidence, area_boite_candidates = _area_boite_assignments(
        areas, boites, max(0.0, float(area_boite_tolerance)),
    )
    existing_source_handles = {
        str((feature.fixed_props or {}).get("SOURCE_HANDLE") or "")
        for feature in features
        if BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code)) == "IMB"
    }
    label_counts = Counter(text for _annotation, _point, text in homepasses)
    added = 0
    reviews = review_features if review_features is not None else []
    review_count = 0
    unique_homepass_area_assignments = 0
    accepted_assignments: List[Dict[str, Any]] = []
    from shapely.ops import unary_union
    extent_geometries = [p.geometry.envelope for p in area_primitives
                        if _layer_key(p.layer) in area_layer_keys and p.geometry is not None and not p.geometry.is_empty]
    plan_extent = unary_union(extent_geometries).envelope.buffer(
        max(0.0, float(area_boite_tolerance))) if extent_geometries and require_service_plan_extent else None
    excluded_plan_labels = []

    def add_review(
        source: CADPrimitive,
        point: Point,
        reason: str,
        *,
        candidate_area_handles: Sequence[str] = (),
        candidate_boite_handles: Sequence[str] = (),
    ) -> None:
        nonlocal review_count
        reviews.append(GISFeature(
            handle=f"HOMEPASS-REVIEW-{source.handle}-{review_count + 1}",
            feature_type="HOMEPASS_REVIEW",
            standard_code="",
            ext_code=1,
            geometry=point,
            layer="HOMEPASS_REVIEW",
            source_file=source_file,
            confidence=0.5,
            category_type="thing",
            instance_id=None,
            source_crs=source_crs,
            fixed_props={
                "CANDIDATE_ID": f"HOMEPASS-{source.handle}",
                "REVIEW_STATUS": "PENDING",
                "REVIEW_REASON": reason,
                "SOURCE_HANDLE": str(source.handle),
                "SOURCE_LAYER": str(source.layer),
                "CANDIDATE_AREA_SOURCE_HANDLES": json.dumps(
                    list(candidate_area_handles), ensure_ascii=False,
                ),
                "CANDIDATE_BOITE_SOURCE_HANDLES": json.dumps(
                    list(candidate_boite_handles), ensure_ascii=False,
                ),
            },
        ))
        review_count += 1

    for primitive, _candidate_polygon, reason in invalid_area_candidates:
        point = _point_of(primitive)
        if point is not None:
            add_review(primitive, point, reason)

    for annotation, point, raw_text in sorted(
        homepasses,
        key=lambda item: (
            0 if item[2].isdigit() else 1,
            int(item[2]) if item[2].isdigit() else item[2].casefold(),
            str(item[0].handle),
        ),
    ):
        if str(annotation.handle) in existing_source_handles:
            continue
        if plan_extent is not None and not plan_extent.covers(point):
            add_review(annotation, point, 'HOME_LABEL_OUTSIDE_SERVICE_PLAN_EXTENT')
            excluded_plan_labels.append(str(annotation.handle))
            continue
        candidate_areas = [
            area_index
            for area_index, (_primitive, polygon, _evidence) in enumerate(areas)
            if polygon.covers(point)
        ]
        area_index = candidate_areas[0] if len(candidate_areas) == 1 else None
        if area_index is not None:
            unique_homepass_area_assignments += 1

        duplicate_label = label_counts[raw_text] > 1
        code = ""
        if raw_text.isdigit() and not duplicate_label and str(code_prefix).strip():
            code = f"{str(code_prefix).strip()}-{int(raw_text):09d}"

        area_primitive = areas[area_index][0] if area_index is not None else None
        area_polygon = areas[area_index][1] if area_index is not None else None
        closure_evidence = areas[area_index][2] if area_index is not None else ""
        boite_index = area_to_boite.get(area_index) if area_index is not None else None
        boite = boites[boite_index] if boite_index is not None else None
        boite_props = boite.fixed_props if boite is not None else {}
        boite_code = str(boite_props.get("CODE") or "").strip()
        boite_source_handle = str(
            boite_props.get("SOURCE_HANDLE") or (boite.handle if boite is not None else "")
        )
        relation_reason = ""
        if len(candidate_areas) > 1:
            relation_reason = "AMBIGUOUS_HOME_LABEL_AREA"
        elif not candidate_areas:
            covered_by_invalid_candidate = any(
                polygon is not None and polygon.covers(point)
                for _primitive, polygon, _reason in invalid_area_candidates
            )
            if not covered_by_invalid_candidate:
                relation_reason = "HOME_LABEL_OUTSIDE_SERVICE_AREA"
        elif boite is None:
            relation_reason = "AMBIGUOUS_AREA_BOITE_RELATION"

        review_reason = "DUPLICATE_HOME_LABEL" if duplicate_label else relation_reason
        if review_reason:
            candidate_area_handles = [
                str(areas[index][0].handle) for index in candidate_areas
            ]
            candidate_boite_handles = sorted({
                str((boites[index].fixed_props or {}).get("SOURCE_HANDLE")
                    or boites[index].handle)
                for area_candidate in candidate_areas
                for index in area_boite_candidates.get(area_candidate, set())
            })
            add_review(
                annotation,
                point,
                review_reason,
                candidate_area_handles=candidate_area_handles,
                candidate_boite_handles=candidate_boite_handles,
            )

        props: Dict[str, Any] = {
            "ORIGINAL_ID": raw_text,
            "SOURCE_PREMISE_LABEL": raw_text,
            "NOM_BATIMENT": code or (raw_text if not raw_text.isdigit() else ""),
            # Keep the formal CODE in attributes/topology while using the
            # concise source premise label for dense-map cartography.
            "DISPLAY_LABEL": raw_text,
            "LABEL_SOURCE": "SOURCE_HOME_NUMBER_TEXT",
            "LABEL_CONFIDENCE": 0.99,
            "SEMANTIC_STATUS": "DERIVED_CANDIDATE",
            "HUMAN_VERIFICATION_STATUS": "NOT_VERIFIED",
            "SOURCE_HANDLE": str(annotation.handle),
            "SOURCE_LAYER": str(annotation.layer),
            "TEXT_X": float(point.x),
            "TEXT_Y": float(point.y),
            "PREMISE_GEOMETRY_EVIDENCE": "SOURCE_HOME_NUMBER_TEXT_ANCHOR",
            "SERVICE_RELATION_STATUS": (
                "PENDING_REVIEW" if relation_reason else "UNIQUE_CANDIDATE"
            ),
            "SERVICE_RELATION_REASON": relation_reason,
        }
        if raw_text.isdigit():
            props["NUMERO_VOIE"] = int(raw_text)
        if code:
            props.update({
                "CODE": code,
                "CODE_SOURCE": "SOURCE_HOME_NUMBER_WITH_DRAWING_PREFIX",
                "CODE_STATUS": "SOURCE_DERIVED",
            })
        else:
            props.update({
                "CODE_CANDIDATE": f"IMB-CAND-{annotation.handle}",
                "CODE_SOURCE": "UNAVAILABLE",
                "CODE_STATUS": "UNCONFIRMED_CANDIDATE",
            })
        if area_primitive is not None and area_polygon is not None:
            props.update({
                "SERVICE_AREA_SOURCE_HANDLE": str(area_primitive.handle),
                "SERVICE_AREA_SOURCE_LAYER": str(area_primitive.layer),
                "SERVICE_AREA_WKT": area_polygon.wkt,
                "SERVICE_AREA_SOURCE_IS_CLOSED": bool(area_primitive.is_closed),
                "AREA_CLOSURE_EVIDENCE": closure_evidence,
                "HOMEPASS_AREA_EVIDENCE": "SOURCE_POINT_UNIQUE_AREA",
            })
        if boite is not None:
            distance = float(area_polygon.distance(boite.geometry))
            props.update({
                "SERVICE_BOITE_SOURCE_HANDLE": boite_source_handle,
                "AREA_BOITE_DISTANCE": round(distance, 6),
                "AREA_BOITE_MATCHING_EVIDENCE": matching_evidence,
            })
            if boite_code:
                props["BPE_CODE"] = boite_code

        confidence = 0.92 if area_index is not None and boite is not None else 0.75
        features.append(GISFeature(
            handle=f"IMB-HOMEPASS-{annotation.handle}",
            feature_type="IMB",
            standard_code="4101011",
            ext_code=1,
            geometry=point,
            layer="IMB",
            source_file=source_file,
            confidence=confidence,
            category_type="thing",
            instance_id=code or None,
            source_crs=source_crs,
            fixed_props=props,
        ))
        existing_source_handles.add(str(annotation.handle))
        added += 1
        accepted_assignments.append({
            "source_handle": str(annotation.handle),
            "source_label": raw_text,
            "service_area_source_handle": (
                str(area_primitive.handle) if area_primitive is not None else ""
            ),
            "service_boite_source_handle": boite_source_handle,
            "bpe_code": boite_code,
        })

    return {
        "matched_homepasses": len(homepasses),
        "excluded_outside_service_plan": excluded_plan_labels,
        "service_areas": len(areas),
        "service_boites": len(boites),
        "invalid_area_handles": sorted(invalid_area_handles),
        "unique_homepass_area_assignments": unique_homepass_area_assignments,
        "unique_area_boite_assignments": len(area_to_boite),
        "area_boite_matching_evidence": matching_evidence,
        "area_boite_candidates": {
            str(areas[index][0].handle): [
                str((boites[boite_index].fixed_props or {}).get("SOURCE_HANDLE")
                    or boites[boite_index].handle)
                for boite_index in sorted(values)
            ]
            for index, values in area_boite_candidates.items()
        },
        "added": added,
        "review": review_count,
        "accepted_assignments": accepted_assignments,
    }
