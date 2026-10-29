"""Deliver source FAT ranges and explicitly derived service envelopes.

Call after structural Homepass detection and before output reprojection.  The
caller supplies approved layer selectors; this module never guesses them from
country names, colours, filenames or proximity.  A delivery-layer assignment
does not prove that a FAT range is an engineering PM/NRO boundary.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from typing import Any, Sequence

from shapely.geometry import Polygon
from shapely.ops import unary_union
from shapely.validation import explain_validity

from .field_evidence import FieldEvidence, attach_field_evidence
from .models import CADPrimitive, GISFeature
from .network_postprocessor import BUSINESS_LAYER_BY_CODE, NON_PHYSICAL_ROLES


RULE_VERSION = "SOURCE_SERVICE_ZONE_DELIVERY_V1"
_CODES = {"ZPM": "4304011", "ZNRO": "4305011"}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _layer(feature: GISFeature) -> str:
    return BUSINESS_LAYER_BY_CODE.get(str(feature.standard_code), feature.feature_type)


def _protected(feature: GISFeature) -> bool:
    """Only explicitly provisional legacy zones may be superseded."""
    props = feature.fixed_props or {}
    status = str(props.get("SEMANTIC_STATUS") or "").upper()
    review = str(props.get("REVIEW_STATUS") or "").upper()
    if (
        props.get("HUMAN_VERIFIED") is True
        or review in {"HUMAN_CONFIRMED", "HUMAN_VERIFIED"}
        or status in {"HUMAN_CONFIRMED", "HUMAN_VERIFIED"}
    ):
        return True
    if props.get("ZONE_GENERATION_RULE") == RULE_VERSION:
        return False
    return status not in {"INFERRED_REVIEW", "DERIVED_CANDIDATE", "CANDIDATE"}


def _unit_scale(source_crs: Any, explicit: float | None) -> float | None:
    if explicit is not None:
        if isinstance(explicit, bool) or not math.isfinite(float(explicit)) or float(explicit) <= 0:
            raise ValueError("native_unit_to_metre must be finite and positive")
        return float(explicit)
    if source_crs is None:
        return None
    from pyproj import CRS
    from pyproj.exceptions import CRSError
    try:
        crs = CRS.from_user_input(source_crs)
    except (CRSError, ValueError, TypeError):
        return None
    if not crs.is_projected or len(crs.axis_info) < 2:
        return None
    factors = [axis.unit_conversion_factor for axis in crs.axis_info[:2]]
    return float(factors[0]) if factors[0] == factors[1] and factors[0] > 0 else None


def _source_polygon(primitive: CADPrimitive, allow_open: bool, closure_gap: float = 0) -> tuple[Polygon | None, str, str]:
    geom = primitive.geometry
    if geom is None or geom.is_empty:
        return None, "", "EMPTY_SOURCE_GEOMETRY"
    if geom.geom_type == "Polygon":
        polygon, method = geom, "SOURCE_POLYGON"
    elif geom.geom_type == "LineString":
        coordinates = list(geom.coords)
        if len(set(coordinates)) < 3:
            return None, "", "DEGENERATE_SOURCE_BOUNDARY"
        if geom.is_ring or primitive.is_closed or coordinates[0] == coordinates[-1]:
            method = "SOURCE_CLOSED_POLYLINE"
        elif allow_open and str(primitive.entity_type).upper() in {"LWPOLYLINE", "POLYLINE"}:
            method = "ORDERED_SOURCE_POLYLINE_PROFILE_CONFIRMED"
        elif (str(primitive.entity_type).upper() in {"LWPOLYLINE", "POLYLINE"}
              and closure_gap > 0
              and math.dist(coordinates[0][:2], coordinates[-1][:2]) <= min(closure_gap, geom.length * .001)):
            method = "SOURCE_ENDPOINT_GAP_CLOSURE"
        else:
            return None, "", "OPEN_SOURCE_POLYLINE"
        polygon = Polygon(coordinates)
    else:
        return None, "", "UNSUPPORTED_SOURCE_GEOMETRY"
    if not polygon.is_valid or polygon.area <= 0:
        return polygon, method, "INVALID_SOURCE_BOUNDARY"
    return polygon, method, ""


def _parts(geometry):
    if geometry.geom_type == "Polygon":
        return [geometry]
    if geometry.geom_type == "MultiPolygon":
        return list(geometry.geoms)
    return []


def _components(polygons: Sequence[Polygon], gap: float) -> list[list[int]]:
    # Bounding-box indexing avoids a full Cartesian product on large drawings.
    from shapely.strtree import STRtree
    tree = STRtree(polygons)
    adjacency = [set() for _ in polygons]
    for index, polygon in enumerate(polygons):
        search = polygon.buffer(gap) if gap > 0 else polygon
        for raw_other in tree.query(search):
            other = int(raw_other)
            if other > index and polygon.distance(polygons[other]) <= gap:
                adjacency[index].add(other)
                adjacency[other].add(index)
    remaining = set(range(len(polygons)))
    result = []
    while remaining:
        pending, component = [min(remaining)], []
        while pending:
            index = pending.pop()
            if index not in remaining:
                continue
            remaining.remove(index)
            component.append(index)
            pending.extend(sorted(adjacency[index] & remaining, reverse=True))
        result.append(sorted(component))
    return result


def _envelope(polygons: Sequence[Polygon], gap: float, scale: float | None):
    source = unary_union(polygons)
    if len(polygons) == 1 or gap <= 0:
        return source, source, "EXACT_SOURCE_UNION", 0.0
    # Component closing uses half the admitted gap plus a 0.5 m margin.
    # Preserve original coverage and explicit source holes; neither a hull nor
    # exterior-only reconstruction is allowed to erase surveyed exclusions.
    radius = gap / 2 + 0.5 / scale
    closed = source.buffer(radius).buffer(-radius)
    result = unary_union([source, closed])
    holes = [Polygon(ring) for polygon in polygons for ring in polygon.interiors]
    if holes:
        exclusions = unary_union(holes).difference(source)
        result = result.difference(exclusions)
    if not result.is_valid or not _parts(result):
        return source, source, "EXACT_SOURCE_UNION_CLOSING_REJECTED", radius
    return result, source, "COMPONENT_MORPHOLOGICAL_CLOSING", radius


def _new_feature(layer: str, geometry, *, source: CADPrimitive | None,
                 source_sha256: str, source_file: str, source_crs: Any,
                 props: dict[str, Any], identity: Any) -> GISFeature:
    digest = hashlib.sha256(_json({
        "rule": RULE_VERSION, "sha256": source_sha256, "identity": identity,
        "source_file": source.source_file if source else source_file,
        "geometry": geometry.wkb_hex,
    }).encode("utf-8")).hexdigest()[:20].upper()
    handle = f"{layer}-SERVICE-{digest}"
    refs = [f"SOURCE_SHA256:{source_sha256}"] if source_sha256 else []
    if source is not None:
        refs.append(f"CAD:{source.handle}")
    else:
        refs.extend(f"ZPM:{value}" for value in json.loads(props["SOURCE_ZPM_HANDLES_JSON"]))
    result = GISFeature(
        handle=handle, feature_type=layer, standard_code=_CODES[layer], ext_code=5,
        geometry=geometry, layer=layer, source_file=source.source_file if source else source_file,
        source_crs=source_crs, confidence=0.0,
        cad_xdata_json=_json(source.xdata) if source else "{}",
        block_attrs_json=_json(source.block_attrs) if source else "{}",
        fixed_props={
            "TYPE": layer, "ZONE_GENERATION_RULE": RULE_VERSION,
            "ZONE_VERSION_ID": digest, "SOURCE_SHA256": source_sha256,
            "SEMANTIC_STATUS": "INFERRED_REVIEW", "CONFIDENCE_STATUS": "NOT_CALIBRATED",
            "REVIEW_STATUS": "PENDING_HUMAN_REVIEW", "HUMAN_VERIFIED": False,
            "ENGINEERING_APPROVAL": False,
            "COMMENT": "Service-range delivery; role/method recorded; pending human review.",
            **props,
        },
    )
    for name in ("BOUNDARY_ROLE", "GEOMETRY_ROLE", "ZONE_METHOD"):
        attach_field_evidence(result, FieldEvidence(
            field=name, value=result.fixed_props[name], evidence_level="RULE_INFERRED",
            source_type="SOURCE_GEOMETRY" if source else "DERIVED_GEOMETRY",
            rule_id=RULE_VERSION, source_refs=tuple(refs), confidence=0.0,
            scope="SOURCE_SERVICE_RANGE_DELIVERY", decision_status="ACCEPTED",
        ))
    return result


def enrich_service_zone_delivery(
    primitives: Sequence[CADPrimitive], features: list[GISFeature], *,
    source_area_layers: Sequence[str], contract_confirmed: bool = False,
    outer_boundary_layers: Sequence[str] = (),
    allow_ordered_open_area_closure: bool = False,
    gap_bridge_m: float = 8.0, native_unit_to_metre: float | None = None,
    source_sha256: str = "", source_file: str = "", source_crs: Any = None,
    physical_service_area_handles: Sequence[str] = (), closure_gap_m: float = 0,
) -> dict[str, Any]:
    """Add/reconcile ZPM/ZNRO in place and return complete derivation evidence.

    ``contract_confirmed`` asserts an already detected physical Homepass/FAT
    source contract, not human verification of the delivered zone semantics.
    Unconfirmed units permit exact source unions only.  Invalid boundaries are
    reported with unchanged source WKT and never repaired here.  Source/manual
    zones take precedence; superseded provisional zones remain in the report.
    """
    if isinstance(gap_bridge_m, bool) or not math.isfinite(float(gap_bridge_m)) or gap_bridge_m < 0:
        raise ValueError("gap_bridge_m must be finite and non-negative")
    if isinstance(closure_gap_m, bool) or not math.isfinite(float(closure_gap_m)) or closure_gap_m < 0:
        raise ValueError("closure_gap_m must be finite and non-negative")
    report: dict[str, Any] = {
        "rule_version": RULE_VERSION, "source_sha256": source_sha256,
        "source_zpm_added": 0, "source_znro_added": 0, "derived_znro_added": 0,
        "withheld": [], "superseded_zones": [], "derivations": [],
        "contract_confirmed": bool(contract_confirmed), "human_verified": False,
    }
    if not contract_confirmed or not source_area_layers:
        report["status"] = "SOURCE_SERVICE_CONTRACT_NOT_CONFIRMED"
        return report
    scale = _unit_scale(source_crs, native_unit_to_metre)
    gap = float(gap_bridge_m) / scale if scale is not None else 0.0
    closure_gap = float(closure_gap_m) / scale if scale is not None else 0.0
    physical_handles = set(physical_service_area_handles)
    report.update(metric_gap_status="METRIC_UNITS_CONFIRMED" if scale else "UNVERIFIABLE_NATIVE_UNIT",
                  gap_bridge_m=float(gap_bridge_m), gap_bridge_native=gap,
                  native_unit_to_metre=scale)
    area_layers = {str(x).strip().casefold() for x in source_area_layers}
    outer_layers = {str(x).strip().casefold() for x in outer_boundary_layers}
    selected = sorted((x for x in primitives if str(x.layer).strip().casefold() in area_layers | outer_layers),
                      key=lambda x: (x.handle, x.layer))
    counts = Counter(x.handle for x in selected)
    areas, outers = [], []
    for primitive in selected:
        attrs = primitive.block_attrs or {}
        role = str(attrs.get("layout_role") or "").upper()
        polygon, method, reason = _source_polygon(primitive, allow_ordered_open_area_closure, closure_gap)
        # The old profile classified entire service-area layers as detail to
        # keep them out of equipment extraction. Only independently witnessed
        # physical ranges may bypass that layer-only flag; real sheets,
        # legends, title blocks and schematic regions retain their veto.
        layer_only_detail = (role == "DETAIL_LAYOUT" and attrs.get("layout_detector") == "profile_layout_layer"
                             and primitive.handle in physical_handles
                             and str(primitive.layer).strip().casefold() in area_layers)
        if counts[primitive.handle] != 1:
            reason = "AMBIGUOUS_SOURCE_HANDLE"
        elif role in NON_PHYSICAL_ROLES and not layer_only_detail:
            reason = "NON_PHYSICAL_REGION"
        if reason:
            geometry = primitive.geometry
            report["withheld"].append({
                "handle": primitive.handle, "source_layer": primitive.layer, "reason": reason,
                "source_geometry_wkt": geometry.wkt if geometry is not None else None,
                "validity": explain_validity(polygon) if polygon is not None else reason,
                "repair_applied": False, "geometry_changed": False,
            })
            continue
        target = areas if str(primitive.layer).strip().casefold() in area_layers else outers
        target.append((primitive, polygon, method))

    protected = {layer: [x for x in features if _layer(x) == layer and _protected(x)] for layer in _CODES}
    replacements: dict[str, list[GISFeature]] = {}
    source_file = source_file or (selected[0].source_file if selected else "")
    if not protected["ZPM"] and areas:
        replacements["ZPM"] = []
        for source, polygon, method in areas:
            ordered = method in {"ORDERED_SOURCE_POLYLINE_PROFILE_CONFIRMED", "SOURCE_ENDPOINT_GAP_CLOSURE"}
            props = {
                "BOUNDARY_ROLE": "FAT_SERVICE_AREA", "SOURCE_HANDLE": source.handle,
                "SOURCE_LAYER": source.layer, "SOURCE_GEOMETRY_WKT": source.geometry.wkt,
                "SOURCE_GEOMETRY_TYPE": source.geometry.geom_type,
                "GEOMETRY_ROLE": "DERIVED_ORDERED_CLOSURE" if ordered else "SOURCE_BOUNDARY",
                "ZONE_METHOD": method, "GEOMETRY_CHANGED": ordered,
                "SOURCE_GEOMETRY_VALID": True, "TARGET_SEMANTICS_VERIFIED": False,
                "SOURCE_LAYOUT_ROLE": (source.block_attrs or {}).get("layout_role", ""),
                "PHYSICAL_RANGE_EVIDENCE": "HOMEPASS_FAT_SPATIAL_WITNESSES" if source.handle in physical_handles else "SOURCE_PARTITION",
            }
            if method == "SOURCE_ENDPOINT_GAP_CLOSURE":
                props["GEOMETRY_ROLE"] = "DERIVED_ENDPOINT_CLOSURE"
                props["ENDPOINT_GAP_NATIVE"] = math.dist(list(source.geometry.coords)[0][:2], list(source.geometry.coords)[-1][:2])
                props["CLOSURE_GAP_LIMIT_M"] = float(closure_gap_m)
            replacements["ZPM"].append(_new_feature(
                "ZPM", polygon, source=source, source_sha256=source_sha256,
                source_file=source_file, source_crs=source_crs, props=props,
                identity={"source_handle": source.handle, "source_layer": source.layer, "method": method},
            ))
    zpm = protected["ZPM"] or replacements.get("ZPM", [])
    valid_zpm = [x for x in zpm if x.geometry is not None and x.geometry.is_valid
                 and x.geometry.geom_type == "Polygon" and not x.geometry.is_empty]
    if valid_zpm and not protected["ZNRO"]:
        all_ranges = unary_union([x.geometry for x in valid_zpm])
        enclosing = [(source, polygon, method) for source, polygon, method in outers if polygon.covers(all_ranges)]
        if enclosing:
            # Several enclosing boundaries are a semantic ambiguity, not an
            # invitation to select the biggest/smallest ring by appearance.
            unique = []
            for candidate in enclosing:
                if not any(candidate[1].equals(old[1]) for old in unique):
                    unique.append(candidate)
            if len(unique) == 1:
                source, polygon, method = unique[0]
                ordered = method == "ORDERED_SOURCE_POLYLINE_PROFILE_CONFIRMED"
                replacements["ZNRO"] = [_new_feature(
                    "ZNRO", polygon, source=source, source_sha256=source_sha256,
                    source_file=source_file, source_crs=source_crs,
                    identity={"source_handle": source.handle, "method": method},
                    props={"BOUNDARY_ROLE": "SOURCE_OUTER_SERVICE_BOUNDARY", "SOURCE_HANDLE": source.handle,
                           "SOURCE_LAYER": source.layer, "SOURCE_GEOMETRY_WKT": source.geometry.wkt,
                           "GEOMETRY_ROLE": "DERIVED_ORDERED_CLOSURE" if ordered else "SOURCE_BOUNDARY",
                           "ZONE_METHOD": method, "GEOMETRY_CHANGED": ordered,
                           "TARGET_SEMANTICS_VERIFIED": False},
                )]
            else:
                report["withheld"].append({"reason": "AMBIGUOUS_ENCLOSING_SOURCE_BOUNDARIES",
                                           "handles": [item[0].handle for item in unique]})
        if "ZNRO" not in replacements:
            replacements["ZNRO"] = []
            valid_zpm.sort(key=lambda x: x.handle)
            for indexes in _components([x.geometry for x in valid_zpm], gap):
                members = [valid_zpm[index] for index in indexes]
                envelope, union, method, radius = _envelope([x.geometry for x in members], gap, scale)
                handles = sorted(x.handle for x in members)
                source_handles = sorted({str(x.fixed_props.get("SOURCE_HANDLE") or x.handle) for x in members})
                for polygon in sorted(_parts(envelope), key=lambda x: (-x.area, x.wkb_hex)):
                    props = {
                        "BOUNDARY_ROLE": "DERIVED_SERVICE_AGGREGATION", "GEOMETRY_ROLE": "DERIVED_SERVICE_ENVELOPE",
                        "ZONE_METHOD": method, "SOURCE_ZPM_HANDLES_JSON": _json(handles),
                        "SOURCE_BOUNDARY_HANDLES_JSON": _json(source_handles),
                        "GAP_BRIDGE_M": float(gap_bridge_m), "GAP_BRIDGE_NATIVE": gap,
                        "NATIVE_UNIT_TO_METRE": scale, "METRIC_GAP_STATUS": report["metric_gap_status"],
                        "CLOSING_RADIUS_NATIVE": radius, "SOURCE_UNION_WKT": union.wkt,
                        "GEOMETRY_CHANGED": not envelope.equals(union),
                        "AREA_ADDED_NATIVE_SQ": float(envelope.difference(union).area),
                        "AREA_REMOVED_NATIVE_SQ": float(union.difference(envelope).area),
                        "BOUNDARY_HAUSDORFF_NATIVE": float(union.boundary.hausdorff_distance(envelope.boundary)),
                        "DERIVED_GEOMETRY_VALID": bool(polygon.is_valid), "TARGET_SEMANTICS_VERIFIED": False,
                    }
                    item = _new_feature("ZNRO", polygon, source=None, source_sha256=source_sha256,
                                        source_file=source_file, source_crs=source_crs, props=props,
                                        identity={"sources": handles, "method": method, "gap_native": gap})
                    replacements["ZNRO"].append(item)
                    report["derivations"].append({"handle": item.handle, **props})
    for layer, additions in replacements.items():
        if not additions:
            continue
        old = [x for x in features if _layer(x) == layer and not _protected(x)]
        for item in old:
            if item.fixed_props.get("ZONE_GENERATION_RULE") != RULE_VERSION:
                report["superseded_zones"].append({
                    "layer": layer, "handle": item.handle,
                    "geometry_wkt": item.geometry.wkt if item.geometry is not None else None,
                    "properties": dict(item.fixed_props), "reason": "SOURCE_SERVICE_RANGE_POLICY",
                })
        features[:] = [x for x in features if _layer(x) != layer or _protected(x)]
        features.extend(additions)
        if layer == "ZPM":
            report["source_zpm_added"] = len(additions)
        else:
            report["derived_znro_added"] = sum(x.fixed_props["GEOMETRY_ROLE"] == "DERIVED_SERVICE_ENVELOPE" for x in additions)
            report["source_znro_added"] = len(additions) - report["derived_znro_added"]
    report["status"] = "REVIEW_REQUIRED"
    report["preserved_source_zpm"] = len(protected["ZPM"])
    report["preserved_source_znro"] = len(protected["ZNRO"])
    return report


def apply_service_zone_delivery_policy(ctx, settings, relationships):
    policy = settings.get('service_zone_delivery_policy') or {}
    if policy.get('enabled') is not True:
        return {'status': 'POLICY_DISABLED'}
    candidates, rejected = [], []
    detection = ctx.stats.get('crs_detection') or {}
    embedded = detection.get('embedded_geodata') or {}
    if embedded.get('present') and embedded.get('horizontal_unit_scale'):
        candidates.append(('DXF_GEODATA:horizontal_unit_scale', float(embedded['horizontal_unit_scale'])))
    evidence = policy.get('native_unit_evidence') or {}
    if evidence.get('source_sha256') and evidence['source_sha256'] != ctx.stats.get('source_evidence_sha256'):
        rejected.append({'reason': 'SOURCE_DIGEST_MISMATCH'})
    elif (evidence.get('source_refs') and evidence.get('decision_status') in
          {'HUMAN_CONFIRMED', 'SOURCE_CONFIRMED', 'REVIEWED'} and evidence.get('scale_to_metre')):
        candidates.append(('PROFILE_NATIVE_UNIT_EVIDENCE', float(evidence['scale_to_metre'])))
    units = {1:.0254, 2:.3048, 4:.001, 5:.01, 6:1., 7:1000.}
    if detection.get('insunits') in units:
        candidates.append(('DXF_INSUNITS', units[detection['insunits']]))
    candidates = [(name, scale) for name, scale in candidates if math.isfinite(scale) and scale > 0]
    unit = candidates[0][1] if candidates else None
    contract = (relationships.get('strategy') or {}).get('evidence') or {}
    confirmed = all(contract.get(k, 0) > 0 for k in ('homepass_annotations', 'fat_area_primitives', 'fat_boites'))
    # Use the same source-ordered stream as the Homepass resolver. Cleaned
    # geometry can split a ring or duplicate its occurrence during exploding.
    primitives = ctx.primitives
    area_layers = settings.get('homepass_area_layers') or ['FAT AREA FDT 1']
    area_keys = {str(name).strip().casefold() for name in area_layers}
    homepass = relationships.get('homepass') or {}
    physical = {str(row.get('service_area_source_handle')) for row in homepass.get('accepted_assignments', [])
                if row.get('service_area_source_handle')}
    physical.update(str(handle) for handle, choices in homepass.get('area_boite_candidates', {}).items() if choices)
    closure_gap_m = float(policy.get('closure_gap_m', 0))
    closure_gap = closure_gap_m / unit if unit is not None else 0
    premises = [f.geometry for f in ctx.gis_features if _layer(f) == 'IMB' and f.geometry is not None]
    devices = [f.geometry for f in ctx.gis_features if _layer(f) == 'BOITE'
               and str(f.fixed_props.get('TYPE') or '').upper() in {'FAT', 'PBO'} and f.geometry is not None]
    physical_witnesses = []
    area_tolerance = max(0.0, float(settings.get('homepass_area_boite_tolerance', 8.0)))
    for primitive in primitives:
        if str(primitive.layer).strip().casefold() not in area_keys:
            continue
        polygon, method, reason = _source_polygon(primitive, False, closure_gap)
        near_devices = [] if reason else [point for point in devices if polygon.distance(point) <= area_tolerance]
        if not reason and any(polygon.covers(point) for point in premises) and len(near_devices) == 1:
            physical.add(primitive.handle)
            physical_witnesses.append(dict(source_handle=primitive.handle,
                premise_points_inside=sum(polygon.covers(point) for point in premises),
                unique_fat_distance_native=polygon.distance(near_devices[0]),
                tolerance_native=area_tolerance, ownership_assigned=False))
    report = enrich_service_zone_delivery(primitives, ctx.gis_features,
        source_area_layers=settings.get('homepass_area_layers') or ['FAT AREA FDT 1'],
        outer_boundary_layers=policy.get('outer_boundary_layers') or [],
        contract_confirmed=confirmed,
        allow_ordered_open_area_closure=bool(settings.get('homepass_allow_ordered_open_area_closure', False)),
        gap_bridge_m=float(policy.get('gap_bridge_m', 8)), native_unit_to_metre=unit,
        source_sha256=ctx.stats.get('source_evidence_sha256', ''), source_file=ctx.input_path,
        physical_service_area_handles=sorted(physical), closure_gap_m=closure_gap_m,
        source_crs=None)  # a provisional project EPSG cannot certify native CAD units
    report['unit_resolution'] = dict(selected_source=candidates[0][0] if candidates else None,
        conflicts=[{'source': name, 'scale_to_metre': value} for name,value in candidates[1:] if value != unit], rejected=rejected)
    report['physical_range_witnesses'] = physical_witnesses
    ctx.stats['service_zone_delivery'] = report
    return report


__all__ = ["RULE_VERSION", "enrich_service_zone_delivery", "apply_service_zone_delivery_policy"]
