"""Evidence-preserving admission of explicitly reviewed research surfaces.

This module does not infer or approve real ground footprints. It consumes a
``layers`` record whose values are Feature lists or individual GeoJSON
FeatureCollections. Feature ``geometry_crs`` overrides collection ``crs``,
which overrides record ``crs``. Missing CRS is an error, never a guess.

Research ground features require review_status=ACCEPTED_RESEARCH,
ground_reference_status=INTERPRETED_NOT_SURVEYED (or
GROUND_REFERENCED_RESEARCH), traceable source_refs, and caller authorization.
An avoidance envelope additionally requires the explicit authorization token,
ground_uncertainty and reason. It is an obstacle, never a surveyed building.
``building_ownership_envelopes`` may expose an explicitly authorized envelope
in solver ``buildings`` solely for source-owned terminal rules. Its CODE must
match one immutable IMB point covered by the envelope. This is an ownership
and avoidance representation, not a ground-wall verification.
OSM envelopes and roof projections require that separate envelope declaration;
merely setting a review/verification flag cannot promote them to ground truth.

Source hashes describe declared bytes; this pure function does not read files,
verify provider accuracy, register imagery, buffer centerlines, or move assets.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from copy import deepcopy
from typing import Any

from pyproj import CRS, Transformer
from pyproj.exceptions import ProjError
from shapely.geometry import GeometryCollection, mapping, shape
from shapely.ops import transform, unary_union

TARGET_CRS = "EPSG:32629"
_LAYERS = (
    "design_scope", "building_ground_research", "building_ownership_envelopes", "roads_ground_research",
    "courtyard_voids", "unknown_ground", "routing_surface_candidates",
)
_ENVELOPE = "CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE"
_RESEARCH_GROUND = {"INTERPRETED_NOT_SURVEYED", "GROUND_REFERENCED_RESEARCH"}
_ROOF_ROLES = {"ROOF_PROJECTION", "VISIBLE_ROOF_PROJECTION", "OSM_CLOSED_ENVELOPE"}
_HASH = re.compile(r"[a-fA-F0-9]{64}\Z")
_BUILDING_LAYERS = {"building_ground_research", "building_ownership_envelopes"}


def _crs(value: Any) -> CRS:
    if isinstance(value, dict):
        value = value.get("properties", {}).get("name")
    if not value:
        raise ValueError("MISSING_GEOMETRY_CRS")
    return CRS.from_user_input(value)


def _attributes(feature: dict) -> dict:
    result = {key: deepcopy(value) for key, value in feature.items()
              if key not in {"type", "geometry", "properties", "crs"}}
    result.update(deepcopy(feature.get("properties", {})))
    return result


def _metric_analysis_crs(record: dict, metric_crs=None, analysis_crs=None) -> str:
    """Resolve explicit project metres while retaining the preset default."""
    supplied = [value for value in (metric_crs, analysis_crs) if value is not None]
    if len(supplied) == 2 and _crs(supplied[0]) != _crs(supplied[1]):
        raise ValueError('SURFACE_ANALYSIS_CRS_CONFLICT')
    value = supplied[0] if supplied else record.get('metric_crs') or record.get('analysis_crs') or TARGET_CRS
    target = _crs(value)
    if (not target.is_projected or len(target.axis_info) < 2 or
            any(not math.isfinite(axis.unit_conversion_factor) or abs(axis.unit_conversion_factor-1.) > 1e-9
                for axis in target.axis_info)):
        raise ValueError('SURFACE_ANALYSIS_CRS_REQUIRES_PROJECTED_METRES')
    return target.to_string()


def _geometry(feature: dict, attributes: dict, fallback_crs: Any, target_crs=TARGET_CRS):
    original_crs = (attributes.get("geometry_crs") or feature.get("crs") or fallback_crs)
    source_crs = _crs(original_crs)
    geometry = shape(feature["geometry"])
    if geometry.is_empty or not geometry.is_valid:
        raise ValueError("INVALID_GEOMETRY")
    if source_crs != CRS.from_user_input(target_crs):
        geometry = transform(
            Transformer.from_crs(source_crs, target_crs, always_xy=True).transform,
            geometry,
        )
    if geometry.is_empty or not geometry.is_valid or not all(math.isfinite(x) for x in geometry.bounds):
        raise ValueError("INVALID_TRANSFORMED_GEOMETRY")
    return geometry, source_crs.to_string()


def _source_reasons(refs: Any) -> list[str]:
    if not isinstance(refs, list) or not refs:
        return ["TRACEABLE_SOURCE_REFS_REQUIRED"]
    for ref in refs:
        if not isinstance(ref, dict) or not ref.get("path") or not ref.get("provider"):
            return ["TRACEABLE_SOURCE_REFS_REQUIRED"]
        # Upstream/metadata hashes are not substitutes for actual analysis bytes.
        actual_hash = ref.get("analysis_sha256") or ref.get("sha256")
        if not isinstance(actual_hash, str) or not _HASH.fullmatch(actual_hash):
            return ["ACTUAL_SOURCE_HASH_REQUIRED"]
        for key in ("sha256", "analysis_sha256", "upstream_sha256", "metadata_sha256"):
            if key in ref and (not isinstance(ref[key], str) or not _HASH.fullmatch(ref[key])):
                return ["INVALID_SOURCE_HASH"]
    return []


def _admission_reasons(layer: str, attributes: dict, geometry, authorized: bool) -> list[str]:
    reasons = _source_reasons(attributes.get("source_refs"))
    role = attributes.get("geometry_role")
    envelope = role == _ENVELOPE
    if geometry.geom_type not in {"Polygon", "MultiPolygon"}:
        reasons.append("ROAD_AREA_BOUNDARY_REQUIRED" if layer == "roads_ground_research" else "POLYGON_REQUIRED")
    if attributes.get("review_status") != "ACCEPTED_RESEARCH":
        reasons.append("EXPLICIT_RESEARCH_REVIEW_REQUIRED")
    if not authorized:
        reasons.append("RESEARCH_ASSUMPTION_NOT_ACCEPTED")
    if envelope:
        if layer not in _BUILDING_LAYERS:
            reasons.append("AVOIDANCE_ENVELOPE_IS_NOT_ROUTABLE_GROUND")
        if attributes.get("authorization") != "USER_ACCEPTED_RESEARCH_ASSUMPTION":
            reasons.append("EXPLICIT_ENVELOPE_AUTHORIZATION_REQUIRED")
        if not attributes.get("ground_uncertainty") or not attributes.get("reason"):
            reasons.append("ENVELOPE_UNCERTAINTY_AND_REASON_REQUIRED")
    elif layer != "design_scope":
        if attributes.get("ground_reference_status") not in _RESEARCH_GROUND:
            reasons.append("GROUND_REFERENCE_REVIEW_REQUIRED")
        if (role in _ROOF_ROLES or attributes.get("building_kind") in _ROOF_ROLES
                or attributes.get("evidence") == "ROOF_ONLY"):
            reasons.append("ROOF_OR_OSM_ENVELOPE_IS_NOT_GROUND_FOOTPRINT")
        allowed_roles = {
            "building_ground_research": {"GROUND_FOOTPRINT"},
            "roads_ground_research": {"GROUND_SURFACE", "ROAD_AREA"},
            "courtyard_voids": {"COURTYARD_VOID", "GROUND_SURFACE"},
            "routing_surface_candidates": {"GROUND_SURFACE", "RESEARCH_ROUTING_SURFACE"},
        }
        if role not in allowed_roles.get(layer, set()):
            reasons.append("GROUND_GEOMETRY_ROLE_REQUIRED")
    elif role != "DESIGN_SCOPE":
        reasons.append("DESIGN_SCOPE_ROLE_REQUIRED")
    if layer == "building_ownership_envelopes":
        if not envelope:
            reasons.append("OWNERSHIP_ENVELOPE_ROLE_REQUIRED")
        if not attributes.get("CODE"):
            reasons.append("OWNERSHIP_BUILDING_CODE_REQUIRED")
        if attributes.get("source_point_moved") or attributes.get("point_moved"):
            reasons.append("OWNERSHIP_FIXED_POINT_INCONSISTENT")
    return list(dict.fromkeys(reasons))


def _ownership_reference(code: str, geometry, fixed_assets: list[dict], fallback_crs: Any, target_crs=TARGET_CRS):
    matches = [asset for asset in fixed_assets if str(_attributes(asset).get("CODE")) == code]
    if len(matches) != 1:
        return ["UNIQUE_FIXED_OWNER_POINT_REQUIRED"], None
    asset = matches[0]
    attributes = _attributes(asset)
    if attributes.get("layer", attributes.get("feature_type", "IMB")) != "IMB":
        return ["FIXED_OWNER_MUST_BE_IMB_POINT"], None
    try:
        point, source_crs = _geometry(asset, attributes, asset.get("crs") or fallback_crs, target_crs)
    except (ValueError, TypeError, KeyError, AttributeError, ProjError):
        return ["FIXED_OWNER_GEOMETRY_OR_CRS_UNUSABLE"], None
    if point.geom_type != "Point" or not geometry.covers(point):
        return ["OWNERSHIP_FIXED_POINT_INCONSISTENT"], None
    return [], {
        "CODE": code, "source_crs": source_crs,
        "original_geometry": deepcopy(asset["geometry"]),
        "analysis_geometry": mapping(point), "geometry_moved": False,
        "interpretation": "OWNERSHIP_CONSISTENCY_NOT_GEODETIC_CONTROL",
    }


def _feature(code: str, geometry, attributes: dict) -> dict:
    properties = deepcopy(attributes)
    properties.update(CODE=code, field_verified=False, ground_wall_verified=False)
    properties.setdefault("height_m", None)
    properties.setdefault("access_permission_confirmed", False)
    properties.setdefault("construction_permission_confirmed", False)
    return {"type": "Feature", "properties": properties, "geometry": mapping(geometry)}


def _union(geometries):
    return unary_union(geometries) if geometries else GeometryCollection()


def _polygonal(geometry):
    """Drop zero-area contacts after clipping; solver layers require areas."""
    if geometry.geom_type in {"Polygon", "MultiPolygon"}:
        return geometry
    return _union([_polygonal(part) for part in getattr(geometry, "geoms", ())
                   if part.area > 0])


def build_surface_admission(
    record: dict, *, project_id: str, fixed_assets: list[dict],
    accepted_research_assumptions: bool,
    metric_crs=None, analysis_crs=None,
) -> dict:
    """Return solver layers plus original evidence, exclusions and terminal gaps.

    A BLOCKED result has no routing_surface_candidates. Rejected polygonal
    building/surface candidates become unknown exclusions rather than silently
    opened space. Unusable building/unknown exclusion geometry blocks the whole
    admission because its location cannot safely be excluded.
    Explicit ownership envelopes are required solver identities: failure to
    admit one blocks the package, rather than silently dropping that building.

    ``fixed_assets`` is returned unchanged. Separate transformed copies are
    used only for containment diagnostics. Permissions remain separate from
    research admission, and no quantitative positional accuracy is asserted.
    """
    target_crs = _metric_analysis_crs(record, metric_crs, analysis_crs)
    output = {
        "schema": "cad2gis.multisource_surface_admission.v1",
        "project_id": project_id, "crs": target_crs,
        "status": "BLOCKED", "quantitative_accuracy": None,
        "field_verified": False, "construction_permission_confirmed": False,
        "layers": {key: [] for key in (
            "buildings", "obstacles_static", "roads",
            "routing_surface_candidates", "design_scope",
        )},
        "provenance": [], "unknown_ground": [], "pending": [],
        "blocking_reasons": [], "fixed_assets": deepcopy(fixed_assets),
        "fixed_asset_reviews": [],
    }
    accepted: dict[str, list] = {key: [] for key in _LAYERS}
    unknown = []
    layers = record.get("layers", {})
    building_codes = []
    for layer in _BUILDING_LAYERS:
        collection = layers.get(layer, [])
        features = collection.get("features", []) if isinstance(collection, dict) else collection
        if isinstance(features, list):
            building_codes.extend(str(_attributes(feature)["CODE"]) for feature in features
                                  if _attributes(feature).get("CODE"))
    duplicate_codes = {code for code, count in Counter(building_codes).items() if count > 1}
    if duplicate_codes:
        output["blocking_reasons"].append("DUPLICATE_BUILDING_CODE")
    for layer in _LAYERS:
        collection = layers.get(layer, [])
        layer_crs = record.get("crs")
        if isinstance(collection, dict):
            layer_crs = collection.get("crs") or layer_crs
            features = collection.get("features", [])
        else:
            features = collection
        if not isinstance(features, list):
            output["blocking_reasons"].append("INVALID_LAYER_FEATURES:" + layer)
            continue
        for index, feature in enumerate(features):
            attributes = _attributes(feature)
            code = str(attributes.get("CODE") or attributes.get("feature_id")
                       or feature.get("id") or f"{layer}:{index}")
            entry = {
                "feature_id": code, "input_layer": layer,
                "source_refs": deepcopy(attributes.get("source_refs", [])),
                "source_properties": deepcopy(attributes),
                "original_geometry": deepcopy(feature.get("geometry")),
                "geometry_role": attributes.get("geometry_role"),
                "ground_reference_status": attributes.get("ground_reference_status"),
                "review_status": attributes.get("review_status"),
                "admitted": False, "field_verified": False, "reasons": [],
            }
            output["provenance"].append(entry)
            try:
                geometry, source_crs = _geometry(feature, attributes, layer_crs, target_crs)
                entry.update(source_crs=source_crs, analysis_crs=target_crs,
                             analysis_geometry=mapping(geometry))
            except (ValueError, TypeError, KeyError, AttributeError, ProjError) as error:
                entry["reasons"] = ["UNUSABLE_GEOMETRY", str(error)]
                if layer == "unknown_ground" or layer in _BUILDING_LAYERS:
                    output["blocking_reasons"].append("UNUSABLE_EXCLUSION_GEOMETRY")
                output["pending"].append({"feature_id": code, "reasons": entry["reasons"]})
                continue
            if layer == "unknown_ground":
                if geometry.geom_type not in {"Polygon", "MultiPolygon"}:
                    output["blocking_reasons"].append("UNUSABLE_EXCLUSION_GEOMETRY")
                    entry["reasons"] = ["POLYGON_REQUIRED"]
                else:
                    unknown.append(geometry)
                    output["unknown_ground"].append(_feature(code, geometry, attributes))
                    entry["reasons"] = ["UNKNOWN_GROUND_EXCLUDED_FROM_ROUTING"]
                output["pending"].append({"feature_id": code, "reasons": entry["reasons"]})
                continue
            reasons = _admission_reasons(layer, attributes, geometry, accepted_research_assumptions)
            if layer in _BUILDING_LAYERS and code in duplicate_codes:
                reasons.append("DUPLICATE_BUILDING_CODE")
            if layer == "building_ownership_envelopes":
                owner_reasons, owner_reference = _ownership_reference(code, geometry, fixed_assets, record.get("crs"), target_crs)
                reasons.extend(owner_reasons)
                if owner_reference is not None:
                    attributes["fixed_owner_reference"] = owner_reference
                    entry["fixed_owner_reference"] = deepcopy(owner_reference)
            entry["reasons"] = reasons
            if layer in _BUILDING_LAYERS and geometry.geom_type not in {"Polygon", "MultiPolygon"}:
                output["blocking_reasons"].append("UNUSABLE_EXCLUSION_GEOMETRY")
            if reasons:
                if layer == "building_ownership_envelopes":
                    output["blocking_reasons"].append("OWNERSHIP_ENVELOPE_NOT_ADMITTED")
                output["pending"].append({"feature_id": code, "reasons": reasons})
                if layer != "design_scope" and geometry.geom_type in {"Polygon", "MultiPolygon"}:
                    unknown.append(geometry)
                    output["unknown_ground"].append(_feature(
                        code, geometry, {**attributes, "exclusion_reason": "UNADMITTED_SURFACE_CANDIDATE"}))
                continue
            entry["admitted"] = True
            entry["admission_class"] = "NON_SURVEYED_RESEARCH"
            properties = deepcopy(attributes)
            if attributes.get("geometry_role") == _ENVELOPE:
                properties["ground_reference_status"] = "UNCERTAIN_RESEARCH_ENVELOPE"
                entry["ground_reference_status"] = "UNCERTAIN_RESEARCH_ENVELOPE"
                if layer == "building_ownership_envelopes":
                    properties["building_kind"] = "RESEARCH_AVOIDANCE_ENVELOPE"
                    accepted[layer].append((code, geometry, properties))
                else:
                    output["layers"]["obstacles_static"].append(_feature(code, geometry, properties))
            else:
                accepted[layer].append((code, geometry, properties))

    scope = _union([geometry for _, geometry, _ in accepted["design_scope"]])
    if scope.is_empty:
        output["blocking_reasons"].append("NO_ADMITTED_DESIGN_SCOPE")
    for code, geometry, attributes in accepted["design_scope"]:
        output["layers"]["design_scope"].append(_feature(code, geometry, attributes))
    for layer in ("building_ground_research", "building_ownership_envelopes"):
        for code, geometry, attributes in accepted[layer]:
            output["layers"]["buildings"].append(_feature(code, geometry, attributes))
    unknown_union = _union(unknown)
    obstacle_union = _union([
        shape(feature["geometry"])
        for layer in ("buildings", "obstacles_static") for feature in output["layers"][layer]
    ])
    exclusion = _union([obstacle_union, unknown_union])
    surface_geometries = []
    surface_ids = []
    surface_refs = []
    for layer in ("roads_ground_research", "courtyard_voids", "routing_surface_candidates"):
        for code, geometry, attributes in accepted[layer]:
            clipped = _polygonal(geometry.intersection(scope).difference(exclusion))
            if clipped.is_empty or clipped.area <= 0:
                output["pending"].append({"feature_id": code, "reasons": ["NO_AREA_AFTER_SCOPE_AND_EXCLUSIONS"]})
                continue
            surface_geometries.append(clipped)
            surface_ids.append(code)
            surface_refs.extend(deepcopy(attributes["source_refs"]))
            if layer == "roads_ground_research":
                output["layers"]["roads"].append(_feature(code, clipped, attributes))
    routable = _union(surface_geometries)
    if routable.is_empty or routable.area <= 0:
        output["blocking_reasons"].append("NO_ADMITTED_ROUTING_SURFACE")
    for index, asset in enumerate(fixed_assets):
        attributes = _attributes(asset)
        review = {
            "feature_id": str(attributes.get("CODE") or asset.get("id") or index),
            "geometry_moved": False, "original_geometry": deepcopy(asset.get("geometry")),
        }
        try:
            geometry, source_crs = _geometry(asset, attributes, asset.get("crs") or record.get("crs"), target_crs)
            review.update(
                source_crs=source_crs, analysis_geometry=mapping(geometry),
                inside_unknown_ground=bool(unknown_union.intersects(geometry)),
                intersects_avoidance=bool(obstacle_union.intersects(geometry)),
                on_admitted_surface=bool(routable.covers(geometry)),
            )
            if review["inside_unknown_ground"]:
                review["status"] = "FIXED_TERMINAL_IN_UNKNOWN_GROUND_REVIEW_REQUIRED"
            elif not review["on_admitted_surface"]:
                review["status"] = "FIXED_TERMINAL_ENTRY_REVIEW_REQUIRED"
            else:
                review["status"] = "RESEARCH_SURFACE_CONTACT_NOT_PERMISSION"
        except (ValueError, TypeError, KeyError, AttributeError, ProjError):
            review["status"] = "FIXED_ASSET_GEOMETRY_OR_CRS_UNUSABLE"
            output["blocking_reasons"].append("FIXED_ASSET_GEOMETRY_OR_CRS_UNUSABLE")
        output["fixed_asset_reviews"].append(review)
    output["blocking_reasons"] = list(dict.fromkeys(output["blocking_reasons"]))
    if not output["blocking_reasons"]:
        output["status"] = "ADMITTED_RESEARCH"
        scope_ids = [code for code, _, _ in accepted["design_scope"]]
        exclusion_ids = [feature["properties"]["CODE"] for layer in ("buildings", "obstacles_static")
                         for feature in output["layers"][layer]]
        exclusion_ids.extend(feature["properties"]["CODE"] for feature in output["unknown_ground"])
        # The derived geometry depends on the scope and all exclusions as well
        # as its positive surfaces. Keep those byte references in its lineage.
        all_ids = set(surface_ids + scope_ids + exclusion_ids)
        all_refs = surface_refs + [ref for entry in output["provenance"]
                                  if entry["feature_id"] in all_ids
                                  for ref in entry["source_refs"]]
        unique_refs = {json.dumps(ref, sort_keys=True): ref for ref in all_refs}
        derived = _feature(
            "ADMITTED_RESEARCH_SURFACE", routable, {
                "geometry_role": "RESEARCH_ROUTING_SURFACE",
                "ground_reference_status": "INTERPRETED_NOT_SURVEYED",
                "review_status": "ACCEPTED_RESEARCH", "source_refs": list(unique_refs.values()),
                "derived_from_feature_ids": surface_ids,
                "scope_feature_ids": scope_ids, "exclusion_feature_ids": exclusion_ids,
                "derivation": "UNION_EXPLICIT_SURFACES_INTERSECT_SCOPE_MINUS_BUILDINGS_AVOIDANCE_AND_UNKNOWN",
            },
        )
        output["layers"]["routing_surface_candidates"] = [derived]
        output["provenance"].append({
            "feature_id": "ADMITTED_RESEARCH_SURFACE", "input_layer": None,
            **deepcopy(derived["properties"]), "admitted": True,
            "analysis_crs": target_crs, "analysis_geometry": deepcopy(derived["geometry"]),
            "admission_class": "NON_SURVEYED_RESEARCH", "reasons": [],
        })
    return output
