# -*- coding: utf-8 -*-
"""Evidence-driven building/service-terminal relationship recovery.

The resolver is drawing-independent.  It combines source building faces,
``IMM`` labels, rooted cable order and terminal BOITE evidence while preserving
the source label as ``ORIGINAL_ID``.  Drawing-local layer names, tolerances and
human confirmations are supplied by configuration at the pipeline boundary.
"""

from __future__ import annotations

import heapq
import json
import re
from collections import defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

from shapely import set_precision
from shapely.geometry import LineString, Point
from shapely.ops import polygonize, unary_union

from .models import CADPrimitive, GISFeature
from .network_postprocessor import BUSINESS_LAYER_BY_CODE, physical_annotations


def _point_members(geometry: Any) -> List[Point]:
    """Return point members from a Shapely boundary intersection."""
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "Point":
        return [geometry]
    if geometry.geom_type == "MultiPoint":
        return list(geometry.geoms)
    if geometry.geom_type == "GeometryCollection":
        result: List[Point] = []
        for member in geometry.geoms:
            result.extend(_point_members(member))
        return result
    return []


def _unique_complete_face_matching(
    candidate_faces: Dict[int, set[int]],
    available_faces: set[int],
) -> Optional[Dict[int, int]]:
    """Return the sole complete label-to-face matching, if one exists.

    Shared-wall text anchors are common CAD artefacts.  A point-in-polygon
    decision can therefore give one label two adjacent candidate faces even
    though the drawing as a whole still has an unambiguous one-label-per-face
    solution.  We accept that solution only when every available service face
    participates and removing any selected edge destroys completeness.  This
    is a graph invariant; it does not depend on a drawing name, IMM number,
    source HANDLE or coordinate.
    """
    if not candidate_faces or len(candidate_faces) != len(available_faces):
        return None
    normalized = {
        label: set(faces) & available_faces
        for label, faces in candidate_faces.items()
    }
    if any(not faces for faces in normalized.values()):
        return None
    if set().union(*normalized.values()) != available_faces:
        return None

    def perfect_matching(
        forbidden: Optional[Tuple[int, int]] = None,
    ) -> Optional[Dict[int, int]]:
        face_to_label: Dict[int, int] = {}

        def augment(label: int, visited: set[int]) -> bool:
            for face in sorted(normalized[label]):
                if forbidden == (label, face) or face in visited:
                    continue
                visited.add(face)
                owner = face_to_label.get(face)
                if owner is None or augment(owner, visited):
                    face_to_label[face] = label
                    return True
            return False

        for label in sorted(normalized, key=lambda item: (len(normalized[item]), item)):
            if not augment(label, set()):
                return None
        return {label: face for face, label in face_to_label.items()}

    selected = perfect_matching()
    if selected is None or len(selected) != len(normalized):
        return None
    # A second complete solution after excluding any selected edge means the
    # relation is genuinely ambiguous and must stay in review.
    for edge in selected.items():
        if perfect_matching(edge) is not None:
            return None
    return selected


def _rooted_route_metric(
    cables: Sequence[GISFeature], root_geometry: Any, tolerance: float,
):
    """Build a noded route graph and return a point→root-distance metric."""
    if root_geometry is None or root_geometry.is_empty:
        return None
    merged = unary_union([item.geometry for item in cables])
    members = list(merged.geoms) if merged.geom_type == "MultiLineString" else [merged]
    adjacency: Dict[Tuple[float, float], List[Tuple[Tuple[float, float], float]]] = defaultdict(list)
    segments: List[Tuple[Tuple[float, float], Tuple[float, float], LineString]] = []

    def key(coordinate: Any) -> Tuple[float, float]:
        return (round(float(coordinate[0]), 8), round(float(coordinate[1]), 8))

    for member in members:
        if member.geom_type != "LineString":
            continue
        coords = list(member.coords)
        for first, second in zip(coords, coords[1:]):
            a, b = key(first), key(second)
            segment = LineString([a, b])
            length = float(segment.length)
            if length <= 0:
                continue
            adjacency[a].append((b, length))
            adjacency[b].append((a, length))
            segments.append((a, b, segment))
    seeds = [node for node in adjacency if Point(node).distance(root_geometry) <= tolerance]
    if not seeds and adjacency:
        nearest_distance = min(Point(node).distance(root_geometry) for node in adjacency)
        if nearest_distance <= tolerance:
            seeds = [node for node in adjacency if Point(node).distance(root_geometry) <= nearest_distance + 1e-9]
    if not seeds:
        return None
    distances = {node: 0.0 for node in seeds}
    queue = [(0.0, node) for node in seeds]
    heapq.heapify(queue)
    while queue:
        distance, node = heapq.heappop(queue)
        if distance > distances.get(node, float("inf")):
            continue
        for neighbour, weight in adjacency[node]:
            candidate = distance + weight
            if candidate < distances.get(neighbour, float("inf")):
                distances[neighbour] = candidate
                heapq.heappush(queue, (candidate, neighbour))

    def metric(point: Point) -> Optional[float]:
        values: List[float] = []
        for a, b, segment in segments:
            if point.distance(segment) > tolerance:
                continue
            measure = float(segment.project(point))
            if a in distances:
                values.append(distances[a] + measure)
            if b in distances:
                values.append(distances[b] + float(segment.length) - measure)
        return min(values) if values else None

    return metric


def derive_building_service_imbs(
    features: List[GISFeature],
    annotations: Sequence[CADPrimitive],
    boundary_primitives: Sequence[CADPrimitive],
    source_file: str,
    source_crs: Optional[int],
    review_features: Optional[List[GISFeature]] = None,
    boundary_layers: Sequence[str] = ("outline",),
    boundary_precision_grid: float = 0.0,
    boite_route_tolerance: float = 0.25,
    terminal_margin: float = 0.5,
    service_boite_types: Sequence[str] = ("PBO",),
    network_root_geometry: Any = None,
    root_connection_tolerance: float = 0.75,
    label_boundary_tolerance: float = 0.05,
    human_verified_assignments: Optional[Dict[str, Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Derive IMB only from a building face and its last in-face BOITE.

    The algorithm is drawing-independent.  Drawing profiles supply only the
    boundary-layer names and calibrated tolerances.  Service evidence is
    evaluated face-first: a face needs a uniquely ordered terminal BOITE, then
    ``Imm NN`` labels must identify one face.  A shared-wall label may be
    resolved by the complete label↔service-face graph only when that graph has
    exactly one bijection; multiple complete matchings remain ambiguous.  A
    drawing-scoped human verification may also select one PBO already present
    in the automatic candidate-face set.  A uniquely resolved IMB is a Point
    exactly coincident with the selected terminal PBO.  An explicit ``Imm NN``
    source label is never discarded merely because its face or service
    relation is ambiguous: it remains an IMB at the source text anchor, without
    a fabricated BPE_CODE, while all candidate faces are retained for review.
    """
    pattern = re.compile(r"^\s*Imm\s*0*(\d{1,3})\s*$", re.I)
    layer_keys = {str(value).casefold() for value in boundary_layers}
    lines: List[LineString] = []
    boundary_handles: List[str] = []
    for primitive in boundary_primitives:
        if str(primitive.layer or "").casefold() not in layer_keys:
            continue
        geometry = primitive.geometry
        if geometry is None or geometry.is_empty:
            continue
        members = list(geometry.geoms) if geometry.geom_type == "MultiLineString" else [geometry]
        for member in members:
            if member.geom_type != "LineString":
                continue
            lines.append(
                set_precision(member, boundary_precision_grid)
                if boundary_precision_grid > 0 else member
            )
            boundary_handles.append(str(primitive.handle))

    faces = list(polygonize(unary_union(lines))) if lines else []
    labels: List[Tuple[int, CADPrimitive, Point]] = []
    for annotation in physical_annotations(annotations):
        match = pattern.match(str(annotation.text_content or ""))
        geometry = annotation.geometry
        if match and geometry is not None and not geometry.is_empty:
            point = geometry if geometry.geom_type == "Point" else geometry.centroid
            labels.append((int(match.group(1)), annotation, point))

    existing = {
        int(match.group(1))
        for feature in features
        if BUSINESS_LAYER_BY_CODE.get(feature.standard_code) == "IMB"
        for match in [pattern.match(str((feature.fixed_props or {}).get("NOM_BATIMENT") or ""))]
        if match
    }
    allowed_service_types = {str(value).upper() for value in service_boite_types}
    boites = [
        feature for feature in features
        if BUSINESS_LAYER_BY_CODE.get(feature.standard_code) == "BOITE"
        and feature.geometry is not None and not feature.geometry.is_empty
        and feature.geometry.geom_type == "Point"
        and str((feature.fixed_props or {}).get("TYPE") or "").upper() in allowed_service_types
    ]
    cables = [
        feature for feature in features
        if feature.standard_code == "4203011"
        and feature.geometry is not None and not feature.geometry.is_empty
        and feature.geometry.geom_type == "LineString"
        and str((feature.fixed_props or {}).get("TOPOLOGY_ROLE") or "").upper()
        != "NON_ROUTING_SUPPORT"
    ]
    rooted_metric = _rooted_route_metric(cables, network_root_geometry, root_connection_tolerance)
    reviews = review_features if review_features is not None else []
    added = review_count = human_verified_count = 0
    accepted_assignments: List[Dict[str, Any]] = []
    invalid_human_verified_assignments: List[str] = []

    def add_review(
        number: int,
        annotation: CADPrimitive,
        point: Point,
        reason: str,
        face: Any = None,
        candidate_faces: Sequence[Tuple[int, Any]] = (),
    ) -> None:
        nonlocal review_count
        face_evidence = [
            {"face_index": face_index, "wkt": candidate_face.wkt}
            for face_index, candidate_face in candidate_faces
        ]
        reviews.append(GISFeature(
            handle=f"IMB-REVIEW-{annotation.handle}", feature_type="IMB_REVIEW",
            standard_code="", ext_code=1, geometry=point, layer="IMB_REVIEW",
            source_file=source_file, confidence=0.5, category_type="thing",
            instance_id=None, source_crs=source_crs,
            fixed_props={
                "CANDIDATE_ID": f"IMM-{number:02d}", "REVIEW_STATUS": "PENDING",
                "REVIEW_REASON": reason, "SOURCE_HANDLE": annotation.handle,
                "SOURCE_LAYER": annotation.layer, "TEXT_X": float(point.x),
                "TEXT_Y": float(point.y),
                "BUILDING_FOOTPRINT_WKT": face.wkt if face is not None else "",
                "CANDIDATE_FACE_INDICES": json.dumps(
                    [item["face_index"] for item in face_evidence], ensure_ascii=False,
                ),
                "CANDIDATE_BUILDING_FOOTPRINTS": json.dumps(
                    face_evidence, ensure_ascii=False,
                ),
            },
        ))
        review_count += 1

    def terminal_for_face(face: Any) -> Optional[Tuple[float, str, GISFeature]]:
        in_face_boites = [item for item in boites if face.buffer(boite_route_tolerance).covers(item.geometry)]
        ranked: List[Tuple[float, str, GISFeature, GISFeature]] = []
        for boite in in_face_boites:
            rooted_distance = rooted_metric(boite.geometry) if rooted_metric is not None else None
            if rooted_distance is not None:
                matching_cables = [
                    cable for cable in cables
                    if float(boite.geometry.distance(cable.geometry)) <= boite_route_tolerance
                ]
                terminal_cables: List[GISFeature] = []
                for cable in matching_cables:
                    has_downstream_pbo = any(
                        other is not boite
                        and (other_distance := rooted_metric(other.geometry)) is not None
                        and other_distance - rooted_distance > terminal_margin
                        and float(other.geometry.distance(cable.geometry)) <= boite_route_tolerance
                        for other in boites
                    )
                    if not has_downstream_pbo:
                        terminal_cables.append(cable)
                # More than one eligible route at the device is a branch
                # ambiguity, not evidence that HANDLE order may resolve.
                if len(terminal_cables) == 1:
                    access_cable = terminal_cables[0]
                    ranked.append((rooted_distance, str(access_cable.handle), boite, access_cable))
                # Rooted evidence is available, so zero or multiple terminal
                # routes are a real ambiguity.  Never fall back to local line
                # ordering in that case.
                continue
            best: Optional[Tuple[float, str, GISFeature, GISFeature]] = None
            for cable in cables:
                line = cable.geometry
                if float(boite.geometry.distance(line)) > boite_route_tolerance:
                    continue
                start_inside = face.covers(Point(line.coords[0]))
                end_inside = face.covers(Point(line.coords[-1]))
                # A service route has one exterior and one interior endpoint.
                # Pass-through and wholly internal drafting lines are not
                # sufficient to establish a root-facing ingress direction.
                if start_inside == end_inside:
                    continue
                crossings = _point_members(line.intersection(face.boundary))
                if not crossings:
                    continue
                measure = float(line.project(boite.geometry))
                ingress_measure = min(
                    (float(line.project(point)) for point in crossings),
                    key=lambda value: abs(value - (0.0 if end_inside else float(line.length))),
                )
                score = abs(measure - ingress_measure)
                candidate = (score, str(cable.handle), boite, cable)
                if best is None or candidate[:2] > best[:2]:
                    best = candidate
            if best is not None:
                ranked.append(best)
        ranked.sort(key=lambda item: (-item[0], item[1], str(item[2].handle)))
        unique = bool(ranked) and (
            len(ranked) == 1 or ranked[0][0] - ranked[1][0] > terminal_margin
        )
        if not unique:
            return None
        score, cable_handle, service_boite, _ = ranked[0]
        return score, cable_handle, service_boite

    service_faces: Dict[int, Tuple[Any, float, str, GISFeature]] = {}
    for face_index, face in enumerate(faces):
        terminal = terminal_for_face(face)
        if terminal is not None:
            score, cable_handle, service_boite = terminal
            service_faces[face_index] = (face, score, cable_handle, service_boite)

    pending_labels = [
        item for item in sorted(labels, key=lambda item: (item[0], str(item[1].handle)))
        if item[0] not in existing
    ]
    tolerance = max(0.0, float(label_boundary_tolerance))
    candidates: Dict[int, set[int]] = {}
    for label_index, (_number, _annotation, text_point) in enumerate(pending_labels):
        candidates[label_index] = {
            face_index for face_index, (face, _score, _cable, _boite) in service_faces.items()
            if face.covers(text_point) or float(face.distance(text_point)) <= tolerance
        }

    verified_rules: Dict[int, Dict[str, str]] = {}
    for raw_label, raw_rule in (human_verified_assignments or {}).items():
        match = re.match(r"^\s*IMM?[\s_-]*0*(\d{1,3})\s*$", str(raw_label), re.I)
        if not match or not isinstance(raw_rule, dict):
            continue
        verified_rules[int(match.group(1))] = {
            "service_boite_source_handle": str(
                raw_rule.get("service_boite_source_handle") or ""
            ).strip(),
            "confirmation_source": str(
                raw_rule.get("confirmation_source") or ""
            ).strip(),
        }

    # Only an intrinsically unique label→face relation may be accepted.  Do not
    # turn a shared-wall ambiguity into apparent truth merely because another
    # label consumes one of its candidate faces.
    assignments: Dict[int, int] = {}
    verified_assignments: Dict[int, Dict[str, str]] = {}
    assignment_evidence: Dict[int, str] = {}
    invalid_verified_labels: set[int] = set()
    for label_index, (number, _annotation, _text_point) in enumerate(pending_labels):
        rule = verified_rules.get(number)
        if rule is None:
            continue
        requested_handle = rule["service_boite_source_handle"]
        matching_faces = [
            face_index for face_index in sorted(candidates.get(label_index, set()))
            if str(
                (service_faces[face_index][3].fixed_props or {}).get("SOURCE_HANDLE")
                or service_faces[face_index][3].handle
            ) == requested_handle
        ]
        if len(matching_faces) == 1 and rule["confirmation_source"]:
            assignments[label_index] = matching_faces[0]
            verified_assignments[label_index] = rule
            assignment_evidence[label_index] = "HUMAN_VERIFIED_CANDIDATE_FACE"
        else:
            invalid_verified_labels.add(label_index)
            invalid_human_verified_assignments.append(f"IMM-{number:02d}")

    unassigned_labels = {
        label_index: set(candidates.get(label_index, set()))
        for label_index in range(len(pending_labels))
        if label_index not in assignments and label_index not in invalid_verified_labels
    }
    available_faces = set(service_faces) - set(assignments.values())
    complete_matching = _unique_complete_face_matching(
        unassigned_labels, available_faces,
    )
    if complete_matching is not None:
        assignments.update(complete_matching)
        assignment_evidence.update({
            label_index: (
                "SOURCE_LABEL_UNIQUE_FACE"
                if len(unassigned_labels[label_index]) == 1
                else "GLOBAL_UNIQUE_LABEL_FACE_MATCHING"
            )
            for label_index in complete_matching
        })

    singleton_claims: Dict[int, List[int]] = {}
    for label_index, face_set in candidates.items():
        if label_index not in assignments and label_index not in invalid_verified_labels and len(face_set) == 1:
            singleton_claims.setdefault(next(iter(face_set)), []).append(label_index)
    for face_index, label_indices in singleton_claims.items():
        if len(label_indices) == 1:
            assignments[label_indices[0]] = face_index
            assignment_evidence[label_indices[0]] = "SOURCE_LABEL_UNIQUE_FACE"

    for label_index, (number, annotation, text_point) in enumerate(pending_labels):
        face_index = assignments.get(label_index)
        if face_index is None:
            available = candidates.get(label_index, set())
            candidate_face = service_faces[next(iter(available))][0] if len(available) == 1 else None
            if label_index in invalid_verified_labels:
                reason = "INVALID_HUMAN_VERIFIED_ASSIGNMENT"
            elif not candidates.get(label_index):
                reason = "MISSING_OR_AMBIGUOUS_BUILDING_FACE"
            elif len(candidates[label_index]) == 1:
                reason = "MULTIPLE_IMM_LABELS_IN_BUILDING_FACE"
            else:
                reason = "AMBIGUOUS_IMM_TO_SERVICE_FACE_ASSIGNMENT"
            add_review(
                number, annotation, text_point, reason, candidate_face,
                [
                    (candidate_index, service_faces[candidate_index][0])
                    for candidate_index in sorted(available)
                ],
            )
            candidate_face_evidence = [
                {
                    "face_index": candidate_index,
                    "wkt": service_faces[candidate_index][0].wkt,
                }
                for candidate_index in sorted(available)
            ]
            # ``Imm NN`` is itself source evidence for a building record, but
            # not for which PBO serves it and not for that PBO's installation
            # mode.  Preserve the object at the text anchor and leave those
            # cross-layer fields empty until the ambiguity is resolved.
            features.append(GISFeature(
                handle=f"IMB-{annotation.handle}", feature_type="IMB",
                standard_code="4101011", ext_code=1, geometry=text_point,
                layer="IMB", source_file=source_file, confidence=0.70,
                category_type="thing", instance_id=f"IMM-{number:02d}",
                source_crs=source_crs,
                fixed_props={
                    "CODE": f"IMM-{number:02d}",
                    "ORIGINAL_ID": f"IMM-{number:02d}",
                    "NOM_BATIMENT": f"Imm {number:02d}",
                    "TYPE_BATIMENT": "IMMEUBLE",
                    "BUILDING_TYPE_STATUS": "SOURCE_TEXT",
                    "DISPLAY_LABEL": f"IMM-{number:02d}",
                    "LABEL_SOURCE": "SOURCE_TEXT_IMM",
                    "LABEL_CONFIDENCE": 0.99,
                    "SEMANTIC_STATUS": "SOURCE_LABEL_RELATION_UNRESOLVED",
                    "SOURCE_HANDLE": annotation.handle,
                    "SOURCE_LAYER": annotation.layer,
                    "TEXT_X": float(text_point.x),
                    "TEXT_Y": float(text_point.y),
                    "BUILDING_RELATION_STATUS": "PENDING_REVIEW",
                    "BUILDING_RELATION_REASON": reason,
                    "CANDIDATE_FACE_INDICES": json.dumps(
                        [item["face_index"] for item in candidate_face_evidence],
                        ensure_ascii=False,
                    ),
                    "CANDIDATE_BUILDING_FOOTPRINTS": json.dumps(
                        candidate_face_evidence, ensure_ascii=False,
                    ),
                },
            ))
            added += 1
            existing.add(number)
            continue

        face, score, cable_handle, service_boite = service_faces[face_index]
        verification = verified_assignments.get(label_index)
        candidate_face_evidence = [
            {"face_index": candidate_index, "wkt": service_faces[candidate_index][0].wkt}
            for candidate_index in sorted(candidates.get(label_index, set()))
        ]
        props = service_boite.fixed_props or {}
        source_handle = str(props.get("SOURCE_HANDLE") or service_boite.handle)
        features.append(GISFeature(
            handle=f"IMB-{annotation.handle}", feature_type="IMB",
            standard_code="4101011", ext_code=1, geometry=service_boite.geometry,
            layer="IMB", source_file=source_file,
            confidence=1.0 if verification is not None else 0.85,
            category_type="thing", instance_id=f"IMM-{number:02d}", source_crs=source_crs,
            fixed_props={
                "CODE": f"IMM-{number:02d}", "NOM_BATIMENT": f"Imm {number:02d}",
                "DISPLAY_LABEL": f"IMM-{number:02d}", "LABEL_SOURCE": "SOURCE_TEXT_IMM",
                "LABEL_CONFIDENCE": 0.99,
                "SEMANTIC_STATUS": "HUMAN_VERIFIED" if verification is not None else "DERIVED_CANDIDATE",
                "SOURCE_HANDLE": annotation.handle, "SOURCE_LAYER": annotation.layer,
                "TEXT_X": float(text_point.x), "TEXT_Y": float(text_point.y),
                "BUILDING_FOOTPRINT_WKT": face.wkt,
                "CANDIDATE_FACE_INDICES": json.dumps(
                    [item["face_index"] for item in candidate_face_evidence],
                    ensure_ascii=False,
                ),
                "CANDIDATE_BUILDING_FOOTPRINTS": json.dumps(
                    candidate_face_evidence, ensure_ascii=False,
                ),
                "BUILDING_BOUNDARY_HANDLES": json.dumps(sorted({
                    handle for line, handle in zip(lines, boundary_handles)
                    if float(line.intersection(face.boundary).length) > 1e-8
                }), ensure_ascii=False),
                "BUILDING_FACE_EVIDENCE": "POLYGONIZED_SOURCE_BOUNDARY",
                "BUILDING_PRECISION_GRID": float(boundary_precision_grid),
                "SERVICE_BOITE_SOURCE_HANDLE": source_handle,
                "ACCESS_CABLE_HANDLE": cable_handle,
                "ACCESS_DISTANCE": round(score, 6),
                "ACCESS_EVIDENCE": "BUILDING_FACE_LAST_BOITE",
                "BUILDING_ASSIGNMENT_EVIDENCE": assignment_evidence.get(
                    label_index, "SOURCE_LABEL_UNIQUE_FACE",
                ),
                "HUMAN_VERIFICATION_SOURCE": (
                    verification["confirmation_source"] if verification is not None else ""
                ),
                "HUMAN_VERIFIED_SERVICE_BOITE_SOURCE_HANDLE": (
                    source_handle if verification is not None else ""
                ),
                "TERMINAL_ORDER_EVIDENCE": (
                    "SHORTEST_PATH_FROM_NETWORK_ROOT" if rooted_metric is not None
                    else "LOCAL_ROUTE_FROM_BUILDING_BOUNDARY"
                ),
            },
        ))
        accepted_assignment = {
            "imm": f"Imm {number:02d}",
            "label_source_handle": str(annotation.handle),
            "face_index": face_index,
            "service_boite_source_handle": source_handle,
            "access_cable_handle": cable_handle,
            "terminal_order_evidence": (
                "SHORTEST_PATH_FROM_NETWORK_ROOT" if rooted_metric is not None
                else "LOCAL_ROUTE_FROM_BUILDING_BOUNDARY"
            ),
            "review_status": (
                "HUMAN_VERIFIED" if verification is not None
                else "CANDIDATE_PENDING_HUMAN_VERIFICATION"
            ),
            "assignment_evidence": assignment_evidence.get(
                label_index, "SOURCE_LABEL_UNIQUE_FACE",
            ),
        }
        if verification is not None:
            accepted_assignment["confirmation_source"] = verification["confirmation_source"]
        accepted_assignments.append(accepted_assignment)
        if verification is not None:
            human_verified_count += 1
        existing.add(number)
        added += 1

    return {
        "matched_labels": len(labels), "building_faces": len(faces),
        "added": added, "review": review_count,
        "boundary_layers": sorted(layer_keys),
        "boundary_precision_grid": float(boundary_precision_grid),
        "service_boite_types": sorted(allowed_service_types),
        "rooted_network_order": rooted_metric is not None,
        "label_boundary_tolerance": tolerance,
        "service_face_count": len(service_faces),
        "human_verified": human_verified_count,
        "global_unique_assignments": sum(
            evidence == "GLOBAL_UNIQUE_LABEL_FACE_MATCHING"
            for evidence in assignment_evidence.values()
        ),
        "invalid_human_verified_assignments": sorted(invalid_human_verified_assignments),
        "accepted_assignments": accepted_assignments,
        "service_faces": [
            {
                "face_index": face_index,
                "bounds": [round(float(value), 6) for value in face.bounds],
                "service_boite_source_handle": str(
                    (service_boite.fixed_props or {}).get("SOURCE_HANDLE") or service_boite.handle
                ),
            }
            for face_index, (face, _score, _cable, service_boite) in sorted(service_faces.items())
        ],
        "label_face_candidates": {
            f"IMM-{number:02d}": sorted(candidates.get(label_index, set()))
            for label_index, (number, _annotation, _point) in enumerate(pending_labels)
        },
    }
