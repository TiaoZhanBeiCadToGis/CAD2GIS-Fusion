# -*- coding: utf-8 -*-
"""Evidence-bounded finalisation for rooted telecom networks.

Nothing in this module identifies a country, project or drawing.  Callers must
provide the project code and promotion/quarantine policy explicitly.  Source
identifiers, footprints and ports remain provenance throughout normalisation.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict, deque
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Tuple

from pyproj import CRS, Transformer
from shapely import wkt as shapely_wkt
from shapely.geometry import LineString, MultiPoint, Point
from shapely.ops import transform as transform_geometry

from .models import GISFeature
from .delivery_overrides import profile_source_conflict


LAYER_BY_STANDARD_CODE = {
    "4101011": "IMB", "4102011": "SITE", "4103011": "BOITE",
    "4104011": "PTECH", "4203011": "CABLE", "4204011": "INFRASTRUCTURE",
    "4304011": "ZPM", "4305011": "ZNRO",
}


def _layer(feature: GISFeature) -> str:
    return LAYER_BY_STANDARD_CODE.get(str(feature.standard_code), str(feature.layer or "").upper())


def _props(feature: GISFeature) -> Dict[str, Any]:
    if not isinstance(feature.fixed_props, dict):
        feature.fixed_props = {}
    return feature.fixed_props


def _text(value: Any) -> str:
    return str(value or "").strip()


def _apply_fields(feature: GISFeature, changes: Dict[str, Any], rule: str) -> bool:
    """Commit one derived-field transaction only if source evidence permits it."""
    props = _props(feature)
    conflicts = [profile_source_conflict(feature, field, props.get(field), value, f"ROOTED_{rule}")
                 for field, value in changes.items()]
    if any(conflicts):
        return False
    for field, value in changes.items():
        if value is None:
            props.pop(field, None)
        else:
            props[field] = value
    return True


def _source_handle(feature: GISFeature) -> str:
    return _text(_props(feature).get("SOURCE_HANDLE") or feature.handle)


def _identity_geometry(geometry):
    return geometry


def _delivery_measurement(features, geometry_epsg, metres, unknown_crs_tolerance, measurement_epsg=None):
    """Return a contact radius and a non-mutating local metric geometry view.

    Measure declared coordinates in a local azimuthal equidistant plane. This
    avoids both unequal geographic axis scales and projected scale distortion
    (notably Web Mercator). Stored geometries and source port coordinates stay
    in their delivery CRS. Unknown CRS retains the legacy coordinate-unit gate.
    """
    if geometry_epsg is None:
        return unknown_crs_tolerance, _identity_geometry
    crs = CRS.from_epsg(measurement_epsg or geometry_epsg)
    if not (crs.is_projected or crs.is_geographic):
        raise ValueError("Rooted delivery requires a projected or geographic CRS")
    point = next((item.geometry.representative_point() for item in features
                  if item.geometry is not None and not item.geometry.is_empty), None)
    if point is None:
        return unknown_crs_tolerance, _identity_geometry
    to_source = (Transformer.from_crs(geometry_epsg, crs, always_xy=True)
                 if crs != CRS.from_epsg(geometry_epsg) else None)
    if to_source is not None:
        point = transform_geometry(to_source.transform, point)
    to_wgs84 = Transformer.from_crs(crs, 4326, always_xy=True)
    longitude, latitude = to_wgs84.transform(point.x, point.y)
    metric_crs = CRS.from_proj4(
        f"+proj=aeqd +lat_0={latitude} +lon_0={longitude} +datum=WGS84 +units=m"
    )
    transformer = Transformer.from_crs(crs, metric_crs, always_xy=True)
    # A projected straight source segment generally becomes a curve in the
    # measuring plane. Densify only the measurement copy, otherwise joining
    # transformed endpoints can manufacture millimetre gaps along long lines.
    unit_factor = float(crs.axis_info[0].unit_conversion_factor)
    segment_length = 10.0 / (6_371_000.0 * unit_factor if crs.is_geographic else unit_factor)
    period = 2 * math.pi / unit_factor if crs.is_geographic else None

    def unwrap(x, y, z=None):
        def longitude_near_anchor(value):
            return point.x + (value - point.x + period / 2) % period - period / 2
        adjusted = (tuple(longitude_near_anchor(value) for value in x)
                    if hasattr(x, '__iter__') else longitude_near_anchor(x))
        return (adjusted, y) if z is None else (adjusted, y, z)

    @lru_cache(maxsize=4096)
    def measure(geometry):
        # Recover source vertices before densification: target-CRS straight
        # interpolation would otherwise invent gaps along long source lines.
        if to_source is not None:
            geometry = transform_geometry(to_source.transform, geometry)
        if not geometry.is_empty and not all(math.isfinite(value) for value in geometry.bounds):
            raise ValueError("Geometry cannot be measured in the declared delivery CRS")
        if period is not None:
            geometry = transform_geometry(unwrap, geometry)
        return transform_geometry(transformer.transform, geometry.segmentize(segment_length))

    return metres, measure


def root_device_ownership_geometry(feature: GISFeature):
    """Return the source footprint that owns root ports, if it is preserved.

    SITE is rendered as a Point in the strict eight-layer schema, but a rack or
    FDT may have several real boundary ports.  Tree traversal and service-face
    ordering must start from that source footprint, not from an arbitrary
    display anchor selected among the ports.
    """
    props = _props(feature)
    for field_name in (
        "SITE_SOURCE_FOOTPRINT_WKT",
        "SOURCE_FOOTPRINT_WKT",
        "DELIVERY_FOOTPRINT_WKT",
    ):
        value = _text(props.get(field_name))
        if not value:
            continue
        try:
            geometry = shapely_wkt.loads(value)
        except Exception:
            continue
        if geometry is not None and not geometry.is_empty:
            return geometry
    return feature.geometry


def _original_id_key(feature: GISFeature) -> str:
    return re.sub(r"[^A-Z0-9]", "", _text(_props(feature).get("ORIGINAL_ID")).upper())


def _remember_original(feature: GISFeature, value: str, project_code: str) -> None:
    if value and value != project_code:
        _props(feature).setdefault("ORIGINAL_ID", value)


def _numeric_identifier(*values: Any) -> Optional[int]:
    for value in values:
        match = re.search(r"(\d{1,6})", _text(value))
        if match:
            return int(match.group(1))
    return None


def _device_for_endpoint(
    endpoint: Point,
    devices: Iterable[GISFeature],
    tolerance: float,
    measure=_identity_geometry,
) -> Optional[GISFeature]:
    candidates: List[Tuple[int, float, str, GISFeature]] = []
    priority = {"SITE": 0, "BOITE": 1, "IMB": 2}
    for device in devices:
        geometry = device.geometry
        if geometry is None or geometry.is_empty:
            continue
        # A confirmed multi-port root is represented by one logical SITE point,
        # while its source cable ports remain on the preserved footprint.
        # Use that footprint only as a topology ownership envelope; never move
        # the exterior source cable geometry to a manufactured centroid.
        match_geometry = geometry
        if _layer(device) == "SITE":
            footprint_candidates = [geometry]
            for field_name in (
                "DELIVERY_FOOTPRINT_WKT",
                "SITE_SOURCE_FOOTPRINT_WKT",
                "SOURCE_FOOTPRINT_WKT",
            ):
                footprint_wkt = _text(_props(device).get(field_name))
                if not footprint_wkt:
                    continue
                try:
                    footprint = shapely_wkt.loads(footprint_wkt)
                    if not footprint.is_empty:
                        # Raw source footprint evidence can intentionally retain
                        # CAD coordinates. An unmeasurable optional footprint
                        # cannot own a port in the delivery CRS; keep its WKT.
                        measure(footprint)
                        footprint_candidates.append(footprint)
                except Exception:
                    pass
            match_geometry = min(
                footprint_candidates, key=lambda item: measure(endpoint).distance(measure(item))
            )
        distance = float(measure(endpoint).distance(measure(match_geometry)))
        if distance <= tolerance:
            candidates.append((priority.get(_layer(device), 9), distance, _source_handle(device), device))
    return min(candidates, default=(0, 0.0, "", None))[3]


def _standardize_device_codes(features: List[GISFeature], project_code: str) -> None:
    from .service_zone_identity import is_service_range
    features = [item for item in features if not is_service_range(item)]
    imbs = sorted(
        (item for item in features if _layer(item) == "IMB"),
        key=_source_handle,
    )
    imb_sequence = {id(item): index for index, item in enumerate(imbs, 1)}
    for feature in features:
        layer, original = _layer(feature), _props(feature)
        props = dict(original)
        old = _text(props.get("ORIGINAL_ID") or props.get("CODE") or feature.instance_id)
        if layer in {"SITE", "ZPM"}:
            if old and old != project_code:
                props.setdefault("ORIGINAL_ID", old)
            props["CODE"] = project_code
        elif layer == "BOITE":
            number = _numeric_identifier(old, props.get("DISPLAY_LABEL"))
            if number is None:
                props["CODE_STATUS"] = "REVIEW_MISSING_SOURCE_IDENTIFIER"
                _apply_fields(feature, {"CODE": None, "CODE_STATUS": props["CODE_STATUS"]}, "DEVICE_IDENTITY")
                feature.instance_id = _props(feature).get("CODE")
                continue
            upper = old.upper()
            box_type = _text(props.get("TYPE")).upper()
            prefix = "BPE" if box_type == "BPE" or upper.startswith("BJ") else "PBO"
            width = 2 if prefix == "BPE" else max(3, len(str(number)))
            if old and old != project_code:
                props.setdefault("ORIGINAL_ID", old)
            props["TYPE"] = prefix
            props["CODE"] = f"{prefix}-{project_code}-{number:0{width}d}"
            props["CODE_SOURCE"] = "STANDARDIZED_FROM_SOURCE_IDENTIFIER"
        elif layer == "IMB":
            number = _numeric_identifier(
                props.get("NOM_BATIMENT"), props.get("ORIGINAL_ID"), old,
            ) or imb_sequence[id(feature)]
            if old and old != project_code:
                props.setdefault("ORIGINAL_ID", old)
            props["CODE"] = f"{project_code}-BAT-{number:04d}"
            props["CODE_SOURCE"] = "STANDARDIZED_FROM_SOURCE_IMM_NUMBER"
        else:
            continue
        _apply_fields(feature, {key: value for key, value in props.items() if key not in original or original[key] != value}, "DEVICE_IDENTITY")
        feature.instance_id = _props(feature).get("CODE")


def _fdt_equipment_type(feature: GISFeature) -> str:
    props = _props(feature)
    return _text(props.get("EQUIPMENT_TYPE") or props.get("TYPE")).upper()


def _is_optical_cable(feature: GISFeature) -> bool:
    if _layer(feature) != "CABLE":
        return False
    props = _props(feature)
    role = _text(props.get("TOPOLOGY_ROLE")).upper()
    cable_type = _text(props.get("TYPE_CABLE") or props.get("TYPE")).upper()
    return (
        role not in {"NON_ROUTING_SUPPORT", "NON_OPTICAL_SUPPORT", "NON_OPTICAL_ROUTE"}
        and cable_type not in {"SLING_WIRE", "DROP_DUCT", "FEEDER_CABLE_ROUTE"}
    )


def promote_fdt_devices_to_sites(
    features: List[GISFeature],
    *,
    equipment_types: Iterable[str] = ("FDT", "RACK"),
    rule_id: str = "FDT_IS_SITE",
) -> Dict[str, Any]:
    """Map every source-identified FDT/rack to the SITE business layer.

    This is a telecom identity rule, not a drawing-specific root heuristic.
    The source device geometry, type and identifiers remain explicit evidence;
    the later topology step converts its delivery geometry to one logical point
    and connects every source-owned optical cable to that point.
    """
    allowed_types = {_text(value).upper() for value in equipment_types if _text(value)}
    matches = [
        item for item in features
        if _layer(item) in {"BOITE", "SITE"}
        and _fdt_equipment_type(item) in allowed_types
    ]
    promoted = 0
    already_site = 0
    for feature in matches:
        props = _props(feature)
        equipment = _fdt_equipment_type(feature)
        old_layer = _layer(feature)
        old_code = _text(props.get("CODE") or feature.instance_id)
        source_geometry = feature.geometry
        footprint = _text(
            props.get("SITE_SOURCE_FOOTPRINT_WKT")
            or props.get("SOURCE_FOOTPRINT_WKT")
            or props.get("DELIVERY_FOOTPRINT_WKT")
        )
        if (
            not footprint and source_geometry is not None
            and not source_geometry.is_empty
            and source_geometry.geom_type in {"Polygon", "MultiPolygon"}
        ):
            footprint = source_geometry.wkt
            props.setdefault("SOURCE_FOOTPRINT_WKT", footprint)
        props.setdefault("ORIGINAL_STANDARD_CODE", str(feature.standard_code))
        props.setdefault("ORIGINAL_BUSINESS_LAYER", old_layer)
        props.setdefault("ORIGINAL_TYPE", equipment)
        props["EQUIPMENT_TYPE"] = equipment
        # FDT and rack are delivery aliases of the same SITE subtype.  Keep the
        # exact source spelling in ORIGINAL_TYPE and use one stable subtype for
        # queries, styling and validation.
        props["TYPE"] = "FDT"
        if old_code:
            props.setdefault("ORIGINAL_ID", old_code)
        if footprint:
            props["SITE_SOURCE_FOOTPRINT_WKT"] = footprint
        props["SITE_SOURCE_PORTS_WKT"] = _text(
            props.get("SITE_SOURCE_PORTS_WKT")
            or props.get("TOPOLOGY_PORTS_WKT")
            or props.get("DELIVERY_PORTS_WKT")
        )
        props["SEMANTIC_STATUS"] = "SOURCE_CONFIRMED"
        props["CLASSIFICATION_SOURCE"] = rule_id
        props["ROOT_PROMOTION_RULE_ID"] = rule_id
        props["CLASSIFICATION_NOTES"] = (
            "Source-identified FDT/rack mapped to SITE; source footprint and "
            "cable ports retained as provenance"
        )
        if old_layer == "SITE":
            already_site += 1
        else:
            promoted += 1
        feature.standard_code = "4102011"
        feature.feature_type = "SITE"
        feature.layer = "SITE"
    return {
        "status": "PROMOTED" if matches else "NO_FDT_FOUND",
        "matches": len(matches),
        "promoted": promoted,
        "already_site": already_site,
        "source_handles": sorted(_source_handle(item) for item in matches),
    }


def connect_fdt_sites_to_owned_cables(
    features: List[GISFeature],
    *,
    contact_tolerance: float = 0.75,
    point_tolerance: float = 8.0,
) -> Dict[str, Any]:
    """Collapse FDT ports to SITE points and attach all owned optical cables.

    Ownership is established from the source footprint contact or an existing
    endpoint reference written by the earlier topology pass.  Original cable
    endpoints and the full port set are retained for audit.  Non-optical CABLE
    classes are deliberately excluded from this optical graph operation.
    """
    sites = [
        item for item in features
        if _layer(item) == "SITE" and _fdt_equipment_type(item) in {"FDT", "RACK"}
        and item.geometry is not None and not item.geometry.is_empty
    ]
    site_records: List[Dict[str, Any]] = []
    for site in sites:
        props = _props(site)
        delivery_geometry = site.geometry
        ownership = root_device_ownership_geometry(site)
        if delivery_geometry.geom_type in {"Polygon", "MultiPolygon"}:
            node = delivery_geometry.centroid
            if not delivery_geometry.covers(node):
                node = delivery_geometry.representative_point()
            props.setdefault("SITE_SOURCE_FOOTPRINT_WKT", delivery_geometry.wkt)
            props["SITE_POINT_METHOD"] = "SOURCE_FOOTPRINT_CENTROID"
        elif delivery_geometry.geom_type == "Point":
            node = delivery_geometry
            props.setdefault("SITE_POINT_METHOD", "SOURCE_DEVICE_POINT")
        else:
            continue
        refs = {
            value for value in (
                _text(props.get("CODE")),
                _text(props.get("TOPOLOGY_NODE_REF")),
                _text(site.instance_id),
                f"HANDLE:{_source_handle(site)}" if _source_handle(site) else "",
            ) if value
        }
        node_ref = (
            _text(props.get("CODE"))
            or _text(props.get("TOPOLOGY_NODE_REF"))
            or _text(site.instance_id)
            or (f"HANDLE:{_source_handle(site)}" if _source_handle(site) else "")
        )
        if node_ref:
            props["TOPOLOGY_NODE_REF"] = node_ref
        site_records.append({
            "feature": site,
            "props": props,
            "ownership": ownership,
            "node": node,
            "refs": refs,
            "node_ref": node_ref,
            "ports": [],
            "cables": set(),
        })

    rewired = 0
    connected_handles = set()
    for cable in sorted((item for item in features if _is_optical_cable(item)), key=_source_handle):
        line = cable.geometry
        if line is None or line.is_empty or line.geom_type != "LineString":
            continue
        coords = list(line.coords)
        cable_props = _props(cable)
        changed = False
        for endpoint_index, endpoint_field in ((0, "ORIGINE"), (-1, "EXTREMITE")):
            endpoint = Point(coords[endpoint_index])
            existing_ref = _text(cable_props.get(endpoint_field))
            ranked = []
            for record in site_records:
                ref_match = bool(existing_ref and existing_ref in record["refs"])
                ownership = record["ownership"]
                distance = float(endpoint.distance(ownership))
                threshold = (
                    point_tolerance if ownership.geom_type == "Point"
                    else contact_tolerance
                )
                if ref_match or distance <= threshold:
                    ranked.append((0 if ref_match else 1, distance, _source_handle(record["feature"]), record))
            if not ranked:
                continue
            _, _, _, owner = min(ranked, key=lambda item: item[:3])
            node = owner["node"]
            original = [float(endpoint.x), float(endpoint.y)]
            endpoint_name = "START" if endpoint_index == 0 else "END"
            owner["ports"].append({
                "cable_handle": _source_handle(cable),
                "endpoint": endpoint_name,
                "x": original[0], "y": original[1],
            })
            owner["cables"].add(_source_handle(cable))
            cable_props["SOURCE_SITE_PORT"] = original
            cable_props["SOURCE_SITE_PORT_END"] = endpoint_name
            cable_props["SITE_TOPOLOGY_REPAIR"] = "SOURCE_PORT_TO_LOGICAL_SITE_POINT"
            if owner["node_ref"]:
                cable_props[endpoint_field] = owner["node_ref"]
            if tuple(coords[endpoint_index]) != (float(node.x), float(node.y)):
                coords[endpoint_index] = (float(node.x), float(node.y))
                rewired += 1
                changed = True
            connected_handles.add(_source_handle(cable))
        if changed:
            cable.geometry = LineString(coords)

    per_site = []
    for record in site_records:
        site, props, node = record["feature"], record["props"], record["node"]
        unique_ports = {}
        for port in record["ports"]:
            key = (round(port["x"], 12), round(port["y"], 12), port["cable_handle"], port["endpoint"])
            unique_ports[key] = port
        ports = [unique_ports[key] for key in sorted(unique_ports)]
        props["SITE_SOURCE_PORTS"] = json.dumps(ports, ensure_ascii=False)
        props["SITE_SOURCE_PORT_COUNT"] = len(ports)
        props["CONNECTED_CABLE_COUNT"] = len(record["cables"])
        if ports:
            props["SITE_SOURCE_PORTS_WKT"] = MultiPoint([
                Point(port["x"], port["y"]) for port in ports
            ]).wkt
        props["TOPOLOGY_REPAIR"] = "COLLAPSE_FDT_PORTS_TO_LOGICAL_SITE_POINT"
        props["TOPOLOGY_STATUS"] = "ON_OPTICAL_CABLE" if record["cables"] else "UNCONNECTED"
        site.geometry = node
        per_site.append({
            "source_handle": _source_handle(site),
            "node_ref": record["node_ref"],
            "connected_cables": len(record["cables"]),
            "source_ports": len(ports),
        })
    return {
        "sites": len(site_records),
        "connected_cables": len(connected_handles),
        "rewired_endpoints": rewired,
        "per_site": per_site,
    }
def _collapse_site_footprint_to_logical_node(
    features: List[GISFeature], tolerance: float,
    measure=_identity_geometry,
) -> Dict[str, Any]:
    """Convert a source rack footprint to a rooted-network SITE point.

    The exterior cable geometry remains source-faithful.  Only the short
    equipment-internal segment between each recorded source port and the
    logical SITE node is introduced.  Every original port coordinate remains
    auditable on both SITE and CABLE records.
    """
    sites = [item for item in features if _layer(item) == "SITE"]
    if len(sites) != 1:
        return {"site_count": len(sites), "rewired_cable_endpoints": 0, "source_port_count": 0}
    site = sites[0]
    geometry = site.geometry
    props = _props(site)
    if geometry is None or geometry.is_empty:
        return {"site_count": 1, "rewired_cable_endpoints": 0, "source_port_count": 0}
    if geometry.geom_type == "Point":
        try:
            ports = json.loads(_text(props.get("SITE_SOURCE_PORTS")) or "[]")
        except json.JSONDecodeError:
            ports = []
        if not ports:
            ports_wkt = _text(
                props.get("SITE_SOURCE_PORTS_WKT")
                or props.get("TOPOLOGY_PORTS_WKT")
            )
            if ports_wkt:
                try:
                    source_ports = shapely_wkt.loads(ports_wkt)
                    members = (
                        list(source_ports.geoms)
                        if source_ports.geom_type == "MultiPoint"
                        else [source_ports]
                    )
                    ports = [
                        {"x": float(member.x), "y": float(member.y)}
                        for member in members if member.geom_type == "Point"
                    ]
                    props["SITE_SOURCE_PORTS"] = json.dumps(ports, ensure_ascii=False)
                except Exception:
                    ports = []
        return {
            "site_count": 1, "rewired_cable_endpoints": 0,
            "source_port_count": int(props.get("SITE_SOURCE_PORT_COUNT") or len(ports)),
            "already_point": True, "source_geometry_preserved": True,
        }
    if geometry.geom_type not in {"Polygon", "MultiPolygon"}:
        return {
            "site_count": 1, "rewired_cable_endpoints": 0,
            "source_port_count": 0, "unsupported_geometry": geometry.geom_type,
        }

    footprint = geometry
    node = footprint.centroid
    if not footprint.covers(node):
        node = footprint.representative_point()
    ports: List[Dict[str, Any]] = []
    rewired = 0
    for cable in sorted(
        (item for item in features if _layer(item) == "CABLE"),
        key=_source_handle,
    ):
        line = cable.geometry
        if line is None or line.is_empty or line.geom_type != "LineString":
            continue
        coords = list(line.coords)
        endpoint_candidates = []
        for endpoint_index in (0, -1):
            endpoint = Point(coords[endpoint_index])
            if float(measure(endpoint).distance(measure(footprint))) <= tolerance:
                endpoint_candidates.append((endpoint_index, endpoint))
        if len(endpoint_candidates) != 1:
            continue
        endpoint_index, endpoint = endpoint_candidates[0]
        port = {
            "cable_handle": _source_handle(cable),
            "endpoint": "START" if endpoint_index == 0 else "END",
            "x": float(endpoint.x), "y": float(endpoint.y),
        }
        ports.append(port)
        cable_props = _props(cable)
        cable_props["SOURCE_SITE_PORT"] = [float(endpoint.x), float(endpoint.y)]
        cable_props["SOURCE_SITE_PORT_END"] = port["endpoint"]
        cable_props["SITE_TOPOLOGY_REPAIR"] = "SOURCE_PORT_TO_LOGICAL_SITE_POINT"
        coords[endpoint_index] = (float(node.x), float(node.y))
        cable.geometry = LineString(coords)
        rewired += 1

    props["SITE_SOURCE_FOOTPRINT_WKT"] = footprint.wkt
    props["SITE_SOURCE_PORTS"] = json.dumps(ports, ensure_ascii=False)
    props["SITE_SOURCE_PORT_COUNT"] = len(ports)
    props["SITE_POINT_METHOD"] = "SOURCE_FOOTPRINT_CENTROID"
    props["SOURCE_TOPOLOGY_REPAIR"] = _text(props.get("TOPOLOGY_REPAIR"))
    props["TOPOLOGY_REPAIR"] = "COLLAPSE_MULTI_PORT_FOOTPRINT_TO_LOGICAL_SITE_POINT"
    site.geometry = node
    return {
        "site_count": 1, "rewired_cable_endpoints": rewired,
        "source_port_count": len(ports), "already_point": False,
    }
def _build_rooted_cable_tree(
    features: List[GISFeature], tolerance: float,
    measure=_identity_geometry,
) -> Tuple[Dict[int, Tuple[GISFeature, GISFeature]], List[str]]:
    devices = [item for item in features if _layer(item) in {"SITE", "BOITE", "IMB"}]
    cables = [item for item in features if _layer(item) == "CABLE"]
    service_imbs: Dict[str, List[GISFeature]] = defaultdict(list)
    for device in devices:
        if _layer(device) != "IMB":
            continue
        access_handle = _text(_props(device).get("ACCESS_CABLE_HANDLE"))
        if access_handle:
            service_imbs[access_handle].append(device)
    endpoint_devices: Dict[int, Tuple[GISFeature, GISFeature]] = {}
    interior_devices: Dict[int, List[GISFeature]] = {}
    adjacency: Dict[int, List[Tuple[GISFeature, GISFeature]]] = defaultdict(list)
    unresolved: List[str] = []
    for cable in cables:
        geometry = cable.geometry
        if geometry is None or geometry.is_empty or geometry.geom_type != "LineString":
            unresolved.append(_source_handle(cable))
            continue
        coords = list(geometry.coords)
        start = _device_for_endpoint(Point(coords[0]), devices, tolerance, measure)
        end = _device_for_endpoint(Point(coords[-1]), devices, tolerance, measure)
        linked_imbs = service_imbs.get(_source_handle(cable), []) + service_imbs.get(_text(cable.handle), [])
        linked_imbs = list({id(item): item for item in linked_imbs}.values())
        # A building service relation may terminate at the last BOITE while
        # the source cable line continues past the symbol.  Preserve that
        # physical geometry and use the face-backed IMB as the logical missing
        # endpoint only when the relation is unique.
        if len(linked_imbs) == 1:
            if start is None and end is not None:
                start = linked_imbs[0]
            elif end is None and start is not None:
                end = linked_imbs[0]
        if start is None or end is None or start is end:
            unresolved.append(_source_handle(cable))
            continue
        endpoint_devices[id(cable)] = (start, end)
        measured_line = measure(geometry)
        length = float(measured_line.length)
        interior_devices[id(cable)] = sorted(
            (
                device for device in devices
                if device is not start
                and device is not end
                and device.geometry is not None
                and not device.geometry.is_empty
                and device.geometry.geom_type == "Point"
                and float(measure(device.geometry).distance(measured_line)) <= tolerance
                and tolerance < float(measured_line.project(measure(device.geometry))) < length - tolerance
            ),
            key=lambda device: (float(measured_line.project(measure(device.geometry))), _source_handle(device)),
        )
        adjacency[id(start)].append((cable, end))
        adjacency[id(end)].append((cable, start))

    roots = [item for item in devices if _layer(item) == "SITE"]
    if len(roots) != 1:
        return {}, sorted(set(unresolved + [_source_handle(item) for item in cables]))
    root = roots[0]
    oriented: Dict[int, Tuple[GISFeature, GISFeature]] = {}
    visited = {id(root)}
    queue = deque([root])
    while queue:
        upstream = queue.popleft()
        for cable, downstream in sorted(adjacency.get(id(upstream), []), key=lambda pair: _source_handle(pair[0])):
            if id(cable) in oriented or id(downstream) in visited:
                continue
            oriented[id(cable)] = (upstream, downstream)
            visited.add(id(downstream))
            queue.append(downstream)
            for interior in interior_devices.get(id(cable), []):
                if id(interior) not in visited:
                    visited.add(id(interior))
                    queue.append(interior)
    unresolved.extend(
        _source_handle(item) for item in cables if id(item) not in oriented
    )
    return oriented, sorted(set(unresolved))


def _cable_role(upstream: GISFeature, downstream: GISFeature) -> Optional[str]:
    up_layer, down_layer = _layer(upstream), _layer(downstream)
    if up_layer == "SITE" and down_layer == "BOITE":
        site_type = _text(
            _props(upstream).get("EQUIPMENT_TYPE") or _props(upstream).get("TYPE")
        ).upper()
        if site_type in {"FDT", "RACK"}:
            return "DISTRIBUTION"
        return "TRANSPORT"
    if up_layer == "BOITE" and down_layer == "BOITE":
        if _text(_props(downstream).get("TYPE")).upper() == "PBO":
            return "DISTRIBUTION"
    if up_layer == "BOITE" and down_layer == "IMB":
        return "RACCORDEMENT"
    return None


def _orient_and_code_cables(
    features: List[GISFeature], project_code: str, tolerance: float,
    measure=_identity_geometry,
) -> Tuple[Dict[int, Tuple[GISFeature, GISFeature]], List[str]]:
    oriented, unresolved = _build_rooted_cable_tree(features, tolerance, measure)
    prefixes = {"TRANSPORT": "CTR", "DISTRIBUTION": "CDI", "RACCORDEMENT": "CDR"}
    groups: Dict[str, List[GISFeature]] = defaultdict(list)
    for feature in (item for item in features if _layer(item) == "CABLE"):
        relation = oriented.get(id(feature))
        props = _props(feature)
        if relation is None:
            props["TOPOLOGY_STATUS"] = "REVIEW_UNRESOLVED_ROOT_DIRECTION"
            _apply_fields(feature, {"CODE": None}, "UNRESOLVED_DIRECTION")
            feature.instance_id = props.get("CODE")
            continue
        upstream, downstream = relation
        role = _cable_role(upstream, downstream)
        if role is None:
            props["TOPOLOGY_STATUS"] = "REVIEW_UNPROVEN_HIERARCHY"
            _apply_fields(feature, {"TYPE_CABLE": None, "CODE": None}, "UNPROVEN_HIERARCHY")
            feature.instance_id = props.get("CODE")
            unresolved.append(_source_handle(feature))
            continue
        changes = {"ORIGINE": _text(_props(upstream).get("CODE")),
                   "EXTREMITE": _text(_props(downstream).get("CODE")), "TYPE_CABLE": role}
        if not _apply_fields(feature, changes, "CABLE_DIRECTION"):
            props["TOPOLOGY_STATUS"] = "REVIEW_SOURCE_TOPOLOGY_CONFLICT"
            oriented.pop(id(feature), None)
            unresolved.append(_source_handle(feature))
            continue
        coords = list(feature.geometry.coords)
        if measure(Point(coords[0])).distance(measure(upstream.geometry)) > tolerance:
            feature.geometry = LineString(list(reversed(coords)))
        props["DIRECTION_EVIDENCE"] = "BFS_FROM_UNIQUE_SITE_ROOT"
        props["TOPOLOGY_STATUS"] = "ROOT_ORIENTED"
        groups[prefixes[role]].append(feature)
    for prefix, items in groups.items():
        for sequence, feature in enumerate(sorted(items, key=_source_handle), 1):
            code = f"{prefix}-{project_code}-{sequence:04d}"
            _apply_fields(feature, {"CODE": code, "CODE_SOURCE": "HANDLE_BOUND_STABLE_SEQUENCE"}, "CABLE_IDENTITY")
            feature.instance_id = _props(feature).get("CODE")
    return oriented, sorted(set(unresolved))


def _fill_references(
    features: List[GISFeature],
    oriented: Dict[int, Tuple[GISFeature, GISFeature]],
    project_code: str,
    tolerance: float,
    measure=_identity_geometry,
) -> None:
    explicit_pm_codes = [
        _text(_props(item).get("CODE"))
        for item in features
        if _layer(item) == "SITE"
        and _text(_props(item).get("TYPE")).upper() == "PM"
        and _text(_props(item).get("CODE"))
    ]
    explicit_pm_code = explicit_pm_codes[0] if len(explicit_pm_codes) == 1 else ""
    incoming: Dict[int, GISFeature] = {}
    interior_incoming: Dict[int, List[GISFeature]] = defaultdict(list)
    touching_cables: Dict[int, List[GISFeature]] = defaultdict(list)
    devices = [item for item in features if _layer(item) in {"BOITE", "IMB"}]
    cables_by_handle = {
        _source_handle(item): item
        for item in features if _layer(item) == "CABLE" and id(item) in oriented
    }
    pbo_devices = [
        item for item in devices
        if _layer(item) == "BOITE" and _text(_props(item).get("TYPE")).upper() == "PBO"
    ]
    boites_by_handle: Dict[str, GISFeature] = {}
    for boite in pbo_devices:
        boites_by_handle[_source_handle(boite)] = boite
        boites_by_handle[_text(boite.handle)] = boite
    for cable in (item for item in features if _layer(item) == "CABLE"):
        relation = oriented.get(id(cable))
        if relation and _text(_props(cable).get("CODE")):
            incoming[id(relation[1])] = cable
            geometry = cable.geometry
            if geometry is None or geometry.is_empty or geometry.geom_type != "LineString":
                continue
            measured_line = measure(geometry)
            length = float(measured_line.length)
            for device in devices:
                point = device.geometry
                if point is None or point.is_empty or point.geom_type != "Point":
                    continue
                if float(measure(point).distance(measured_line)) > tolerance:
                    continue
                touching_cables[id(device)].append(cable)
                position = float(measured_line.project(measure(point)))
                if tolerance < position < length - tolerance:
                    interior_incoming[id(device)].append(cable)
    for feature in features:
        layer, original = _layer(feature), _props(feature)
        props = dict(original)
        from .service_zone_identity import is_service_range
        if is_service_range(feature):
            continue
        if layer == "ZPM":
            props["REF_SRO"] = project_code
            if explicit_pm_code:
                props["REF_PM"] = explicit_pm_code
            else:
                props.pop("REF_PM", None)
            props.pop("REF_NRO", None)
        elif layer == "BOITE":
            if explicit_pm_code:
                props["REF_PM"] = explicit_pm_code
            else:
                props.pop("REF_PM", None)
            props.pop("REF_NRO", None)
            contacts = sorted(
                touching_cables.get(id(feature), []),
                key=lambda item: _text(_props(item).get("CODE")),
            )
            if contacts:
                codes = [_text(_props(item).get("CODE")) for item in contacts]
                props["CONNECTED_CABLE"] = codes[0]
                props["CONNECTED_CABLES"] = json.dumps(codes, ensure_ascii=False)
            interior_candidates = interior_incoming.get(id(feature), [])
            cable = incoming.get(id(feature))
            if cable is None and len(interior_candidates) == 1:
                cable = interior_candidates[0]
            if cable:
                props["CABLE_AMONT"] = _text(_props(cable).get("CODE"))
        elif layer == "IMB":
            cable = incoming.get(id(feature))
            relation = oriented.get(id(cable)) if cable else None
            if relation and _layer(relation[0]) == "BOITE":
                props["BPE_CODE"] = _text(_props(relation[0]).get("CODE"))
            service_handle = _text(props.get("SERVICE_BOITE_SOURCE_HANDLE"))
            service_boite = boites_by_handle.get(service_handle)
            if service_boite is not None:
                props["BPE_CODE"] = _text(_props(service_boite).get("CODE"))
                props["SERVICE_BOITE_EVIDENCE"] = "BUILDING_FACE_LAST_BOITE"
                props["SERVICE_BOITE_DISTANCE"] = 0.0
            access_cable = cables_by_handle.get(_text(props.get("ACCESS_CABLE_HANDLE")))
            if service_boite is None and access_cable is not None and feature.geometry is not None:
                service_candidates = sorted(
                    (
                        (float(measure(feature.geometry).distance(measure(pbo.geometry))), _source_handle(pbo), pbo)
                        for pbo in pbo_devices
                        if pbo.geometry is not None
                        and not pbo.geometry.is_empty
                        and float(measure(pbo.geometry).distance(measure(access_cable.geometry))) <= tolerance
                    ),
                    key=lambda item: (item[0], item[1]),
                )
                unique_service = bool(service_candidates) and (
                    len(service_candidates) == 1
                    or service_candidates[1][0] - service_candidates[0][0] > tolerance
                )
                if unique_service:
                    service_distance, _, service_pbo = service_candidates[0]
                    props["BPE_CODE"] = _text(_props(service_pbo).get("CODE"))
                    props["SERVICE_BOITE_EVIDENCE"] = "LAST_PBO_ON_ACCESS_CABLE"
                    # Preserve this existing field's delivery-coordinate units.
                    props["SERVICE_BOITE_DISTANCE"] = float(feature.geometry.distance(service_pbo.geometry))
        elif layer == "CABLE":
            if explicit_pm_code:
                props["REF_PM"] = explicit_pm_code
            else:
                props.pop("REF_PM", None)
            props.pop("REF_NRO", None)
        elif layer == "SITE":
            props.pop("REF_NRO", None)
        changes = {key: value for key, value in props.items() if key not in original or original[key] != value}
        changes.update({key: None for key in original if key not in props})
        _apply_fields(feature, changes, "REFERENCES")

    infrastructures = sorted(
        (item for item in features if _layer(item) == "INFRASTRUCTURE"),
        key=_source_handle,
    )
    for sequence, infra in enumerate(infrastructures, 1):
        props = _props(infra)
        _apply_fields(infra, {"CODE": f"INF-{project_code}-{sequence:04d}",
                             "CODE_SOURCE": "HANDLE_BOUND_STABLE_SEQUENCE"}, "INFRASTRUCTURE_IDENTITY")
        infra.instance_id = props.get("CODE")
        if _text(props.get("TYPE")).upper() == "UNDERGROUND":
            _apply_fields(infra, {"TYPE": None, "TYPE_NULL_REASON": "CARRIER_CONFIRMED_INSTALLATION_MODE_UNPROVEN"}, "INFRASTRUCTURE_TYPE")
    has_formal_ptech = any(_layer(item) == "PTECH" for item in features)
    for cable in (item for item in features if _layer(item) == "CABLE"):
        if not has_formal_ptech:
            _apply_fields(cable, {"CODE_INFRA": None}, "UNPROVEN_CARRIER_REFERENCE")


def finalize_rooted_network_delivery(
    features: List[GISFeature],
    project_code: str,
    endpoint_tolerance: Optional[float] = None,
    *,
    geometry_epsg: Optional[int] = None,
    measurement_epsg: Optional[int] = None,
) -> Dict[str, Any]:
    """Apply project identity, root direction and legal references.

    With a declared CRS the default contact radius is measured as 1 cm in a
    local metric view. An explicit ``endpoint_tolerance`` is already in geometry
    units. Without CRS evidence retain the legacy 1e-7 exact-contact gate.
    """
    project_code = _text(project_code)
    if not project_code:
        raise ValueError("project_code is required for rooted delivery")
    measure = _identity_geometry
    if endpoint_tolerance is None:
        endpoint_tolerance, measure = _delivery_measurement(features, geometry_epsg, 0.01, 1e-7, measurement_epsg)
    site_logical_node = _collapse_site_footprint_to_logical_node(
        features, endpoint_tolerance, measure,
    )
    _standardize_device_codes(features, project_code)
    oriented, unresolved = _orient_and_code_cables(features, project_code, endpoint_tolerance, measure)
    _fill_references(features, oriented, project_code, endpoint_tolerance, measure)
    source_conflicts = []
    for feature in features:
        raw = _props(feature).get("PROFILE_CONFLICTS_JSON") or "[]"
        try:
            rows = json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            rows = []
        if isinstance(rows, list):
            source_conflicts.extend(row for row in rows if isinstance(row, dict)
                                    and str(row.get("rule_id", "")).startswith("ROOTED_"))
    return {
        "project_code": project_code,
        "root_count": sum(_layer(item) == "SITE" for item in features),
        "site_logical_node": site_logical_node,
        "oriented_cables": len(oriented),
        "unresolved_cables": unresolved,
        "source_conflicts": source_conflicts,
        "geometry_epsg": geometry_epsg,
        "measurement_epsg": measurement_epsg or geometry_epsg,
        "endpoint_tolerance": endpoint_tolerance,
        "endpoint_tolerance_units": "m" if measure is not _identity_geometry else "geometry_units",
    }


def complete_rooted_infrastructure(
    features: List[GISFeature],
    project_code: str,
    confirmation_source: str,
    *,
    geometry_epsg: Optional[int] = None,
    measurement_epsg: Optional[int] = None,
) -> Dict[str, int]:
    """Rebuild confirmed carrier links after unresolved branches are removed.

    Derived carriers are intermediate network projections. Rebuilding them
    from the accepted optical CABLE set prevents a quarantined branch from
    surviving inside a merged carrier and produces node-to-node INF links
    instead of one opaque shadow feature per source cable.
    """
    from .network_postprocessor import ensure_infrastructure_coverage

    discarded = [
        item for item in features
        if _layer(item) == "INFRASTRUCTURE"
        and _text(_props(item).get("SEMANTIC_STATUS"))
        == "DERIVED_CONFIRMED_ENCASEMENT"
    ]
    discarded_ids = {id(item) for item in discarded}
    features[:] = [item for item in features if id(item) not in discarded_ids]
    added = ensure_infrastructure_coverage(
        features,
        confirmed_encasement=True,
        confirmation_source=confirmation_source,
    )
    finalize_rooted_network_delivery(features, project_code, geometry_epsg=geometry_epsg,
                                    measurement_epsg=measurement_epsg)
    return {
        "retained_post_quarantine": 0,
        "discarded_pre_quarantine": len(discarded),
        "rebuilt_formal": added,
    }


def quarantine_unresolved_rooted_features(
    formal_features: List[GISFeature],
    review_features: List[GISFeature],
    *,
    allowed_pending_original_ids: Iterable[str] = (),
    geometry_epsg: Optional[int] = None,
    measurement_epsg: Optional[int] = None,
) -> Dict[str, int]:
    """Move unproven rooted-network objects out of the formal eight layers.

    Object identity and network relations are separate decisions.  A caller
    may keep explicitly confirmed BOITE identities formal while their network
    relation stays pending; those source identifiers are a profile input, not
    module knowledge.
    """
    allowed_pending = {
        re.sub(r"[^A-Z0-9]", "", _text(value).upper())
        for value in allowed_pending_original_ids if _text(value)
    }
    removed_cable_handles = {
        _source_handle(item)
        for item in formal_features
        if _layer(item) == "CABLE" and (
            not _text(_props(item).get("CODE"))
            or not _text(_props(item).get("ORIGINE"))
            or not _text(_props(item).get("EXTREMITE"))
            or _text(_props(item).get("TOPOLOGY_STATUS")) != "ROOT_ORIENTED"
        )
    }
    formal_cables = [
        item for item in formal_features
        if _layer(item) == "CABLE" and _source_handle(item) not in removed_cable_handles
    ]
    contact_tolerance, measure = _delivery_measurement(formal_features, geometry_epsg, 0.001, 1e-8, measurement_epsg)
    disconnected_boites = {
        id(item) for item in formal_features if _layer(item) == "BOITE" and (
            item.geometry is None or item.geometry.is_empty
            or not any(
                cable.geometry is not None
                and measure(item.geometry).distance(measure(cable.geometry)) <= contact_tolerance
                for cable in formal_cables
            )
        )
    }
    confirmed_pending_boites = {
        id(item) for item in formal_features
        if id(item) in disconnected_boites
        and item.geometry is not None
        and not item.geometry.is_empty
        and _original_id_key(item) in allowed_pending
    }
    quarantined_boites = disconnected_boites - confirmed_pending_boites
    for item in formal_features:
        if id(item) not in confirmed_pending_boites:
            continue
        props = _props(item)
        props["REVIEW_STATUS"] = "PENDING"
        props["REVIEW_REASON"] = "NO_ROOT_ORIENTED_FORMAL_CABLE"
    boite_codes = {
        _text(_props(item).get("CODE"))
        for item in formal_features
        if _layer(item) == "BOITE" and id(item) not in quarantined_boites
    }
    selected: List[Tuple[GISFeature, str, str]] = []
    for feature in formal_features:
        layer, props = _layer(feature), _props(feature)
        reason = ""
        if layer == "IMB" and _text(props.get("BPE_CODE")) not in boite_codes:
            source_label_only = all((
                _text(props.get("LABEL_SOURCE")).upper() in {
                    "SOURCE_TEXT_IMM", "SOURCE_TEXT_IMMEUBLE",
                },
                _text(props.get("TYPE_BATIMENT")).upper() == "IMMEUBLE",
                _text(props.get("SEMANTIC_STATUS")).upper()
                == "SOURCE_LABEL_RELATION_UNRESOLVED",
            ))
            if source_label_only:
                # Object identity is explicit even though its service edge is
                # not.  Keep the IMB formal, keep BPE_CODE empty, and expose
                # the unresolved relation without inventing a BOITE link.
                props["REVIEW_STATUS"] = "PENDING"
                props["REVIEW_REASON"] = "NO_VALID_SERVICE_BOITE_REFERENCE"
            else:
                reason = "NO_VALID_SERVICE_BOITE_REFERENCE"
        elif layer == "BOITE" and id(feature) in quarantined_boites:
            reason = "NO_ROOT_ORIENTED_FORMAL_CABLE"
        elif layer == "CABLE" and _source_handle(feature) in removed_cable_handles:
            reason = "ROOT_DIRECTION_OR_HIERARCHY_UNPROVEN"
        elif layer == "INFRASTRUCTURE":
            try:
                source_handles = set(json.loads(_text(props.get("SOURCE_CABLE_HANDLES")) or "[]"))
            except json.JSONDecodeError:
                source_handles = set()
            legacy_source = _text(props.get("SOURCE_CABLE_HANDLE"))
            if not source_handles and legacy_source:
                source_handles = {legacy_source}
            if source_handles and source_handles <= removed_cable_handles:
                reason = "SOURCE_CABLE_NOT_FORMAL"
        if reason:
            selected.append((feature, layer, reason))

    counts = {"BOITE": 0, "IMB": 0, "CABLE": 0, "INFRASTRUCTURE": 0}
    selected_ids = {id(item[0]) for item in selected}
    formal_features[:] = [item for item in formal_features if id(item) not in selected_ids]
    for feature, layer, reason in selected:
        props = _props(feature)
        props["ORIGINAL_STANDARD_CODE"] = str(feature.standard_code)
        props["REVIEW_STATUS"] = "PENDING"
        props["REVIEW_REASON"] = reason
        feature.standard_code = ""
        feature.feature_type = f"{layer}_REVIEW"
        feature.layer = f"{layer}_REVIEW"
        review_features.append(feature)
        counts[layer] += 1
    return counts
