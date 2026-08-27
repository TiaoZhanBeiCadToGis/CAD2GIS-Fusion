# -*- coding: utf-8 -*-
"""Evidence-bounded finalisation for the Morocco AGA-Al Baraka TR2 drawing.

This module is intentionally project-scoped.  It must not be reused for an
unconfirmed Morocco drawing merely because that drawing has similar layers.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from typing import Any, Dict, Iterable, List, Optional, Tuple

from shapely.geometry import LineString, Point

from .models import GISFeature


PROJECT_CODE = "AGA-ALB-TR2"
AGA_CONFIRMED_BOITE_PENDING_TOPOLOGY = frozenset({
    "BJ05", "BJ07",
    "PB251", "PB252", "PB311", "PB312", "PB321", "PB322", "PB331", "PB332",
})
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


def _source_handle(feature: GISFeature) -> str:
    return _text(_props(feature).get("SOURCE_HANDLE") or feature.handle)


def _aga_original_id_key(feature: GISFeature) -> str:
    return re.sub(r"[^A-Z0-9]", "", _text(_props(feature).get("ORIGINAL_ID")).upper())


def _remember_original(feature: GISFeature, value: str) -> None:
    if value and value != PROJECT_CODE:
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
) -> Optional[GISFeature]:
    candidates: List[Tuple[int, float, str, GISFeature]] = []
    priority = {"SITE": 0, "BOITE": 1, "IMB": 2}
    for device in devices:
        geometry = device.geometry
        if geometry is None or geometry.is_empty:
            continue
        distance = float(endpoint.distance(geometry))
        if distance <= tolerance:
            candidates.append((priority.get(_layer(device), 9), distance, _source_handle(device), device))
    return min(candidates, default=(0, 0.0, "", None))[3]


def _standardize_device_codes(features: List[GISFeature], project_code: str) -> None:
    imbs = sorted(
        (item for item in features if _layer(item) == "IMB"),
        key=_source_handle,
    )
    imb_sequence = {id(item): index for index, item in enumerate(imbs, 1)}
    for feature in features:
        layer, props = _layer(feature), _props(feature)
        old = _text(props.get("ORIGINAL_ID") or props.get("CODE") or feature.instance_id)
        if layer in {"SITE", "ZPM"}:
            _remember_original(feature, old)
            props["CODE"] = project_code
            feature.instance_id = project_code
        elif layer == "BOITE":
            number = _numeric_identifier(old, props.get("DISPLAY_LABEL"))
            if number is None:
                props["CODE_STATUS"] = "REVIEW_MISSING_SOURCE_IDENTIFIER"
                props.pop("CODE", None)
                feature.instance_id = None
                continue
            upper = old.upper()
            box_type = _text(props.get("TYPE")).upper()
            prefix = "BPE" if box_type == "BPE" or upper.startswith("BJ") else "PBO"
            width = 2 if prefix == "BPE" else max(3, len(str(number)))
            _remember_original(feature, old)
            props["TYPE"] = prefix
            props["CODE"] = f"{prefix}-{project_code}-{number:0{width}d}"
            props["CODE_SOURCE"] = "STANDARDIZED_FROM_SOURCE_IDENTIFIER"
            feature.instance_id = props["CODE"]
        elif layer == "IMB":
            number = _numeric_identifier(
                props.get("NOM_BATIMENT"), props.get("ORIGINAL_ID"), old,
            ) or imb_sequence[id(feature)]
            _remember_original(feature, old)
            props["CODE"] = f"{project_code}-BAT-{number:04d}"
            props["CODE_SOURCE"] = "STANDARDIZED_FROM_SOURCE_IMM_NUMBER"
            feature.instance_id = props["CODE"]


def _collapse_site_footprint_to_logical_node(
    features: List[GISFeature], tolerance: float,
) -> Dict[str, Any]:
    """Convert a source Rack footprint to the Point topology used by Morocco GIS.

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
        return {
            "site_count": 1, "rewired_cable_endpoints": 0,
            "source_port_count": len(ports), "already_point": True,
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
            if float(endpoint.distance(footprint)) <= tolerance:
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
        start = _device_for_endpoint(Point(coords[0]), devices, tolerance)
        end = _device_for_endpoint(Point(coords[-1]), devices, tolerance)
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
        length = float(geometry.length)
        interior_devices[id(cable)] = sorted(
            (
                device for device in devices
                if device is not start
                and device is not end
                and device.geometry is not None
                and not device.geometry.is_empty
                and device.geometry.geom_type == "Point"
                and float(device.geometry.distance(geometry)) <= tolerance
                and tolerance < float(geometry.project(device.geometry)) < length - tolerance
            ),
            key=lambda device: (float(geometry.project(device.geometry)), _source_handle(device)),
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
        return "TRANSPORT"
    if up_layer == "BOITE" and down_layer == "BOITE":
        if _text(_props(downstream).get("TYPE")).upper() == "PBO":
            return "DISTRIBUTION"
    if up_layer == "BOITE" and down_layer == "IMB":
        return "RACCORDEMENT"
    return None


def _orient_and_code_cables(
    features: List[GISFeature], project_code: str, tolerance: float,
) -> Tuple[Dict[int, Tuple[GISFeature, GISFeature]], List[str]]:
    oriented, unresolved = _build_rooted_cable_tree(features, tolerance)
    prefixes = {"TRANSPORT": "CTR", "DISTRIBUTION": "CDI", "RACCORDEMENT": "CDR"}
    groups: Dict[str, List[GISFeature]] = defaultdict(list)
    for feature in (item for item in features if _layer(item) == "CABLE"):
        relation = oriented.get(id(feature))
        props = _props(feature)
        if relation is None:
            props["TOPOLOGY_STATUS"] = "REVIEW_UNRESOLVED_ROOT_DIRECTION"
            props.pop("CODE", None)
            feature.instance_id = None
            continue
        upstream, downstream = relation
        role = _cable_role(upstream, downstream)
        if role is None:
            props["TOPOLOGY_STATUS"] = "REVIEW_UNPROVEN_HIERARCHY"
            props.pop("TYPE_CABLE", None)
            props.pop("CODE", None)
            feature.instance_id = None
            unresolved.append(_source_handle(feature))
            continue
        coords = list(feature.geometry.coords)
        if Point(coords[0]).distance(upstream.geometry) > tolerance:
            feature.geometry = LineString(list(reversed(coords)))
        props["ORIGINE"] = _text(_props(upstream).get("CODE"))
        props["EXTREMITE"] = _text(_props(downstream).get("CODE"))
        props["TYPE_CABLE"] = role
        props["REF_PM"] = project_code
        props["DIRECTION_EVIDENCE"] = "BFS_FROM_UNIQUE_SITE_ROOT"
        props["TOPOLOGY_STATUS"] = "ROOT_ORIENTED"
        groups[prefixes[role]].append(feature)
    for prefix, items in groups.items():
        for sequence, feature in enumerate(sorted(items, key=_source_handle), 1):
            code = f"{prefix}-{project_code}-{sequence:04d}"
            _props(feature)["CODE"] = code
            _props(feature)["CODE_SOURCE"] = "HANDLE_BOUND_STABLE_SEQUENCE"
            feature.instance_id = code
    return oriented, sorted(set(unresolved))


def _fill_references(
    features: List[GISFeature],
    oriented: Dict[int, Tuple[GISFeature, GISFeature]],
    project_code: str,
    tolerance: float,
) -> None:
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
            length = float(geometry.length)
            for device in devices:
                point = device.geometry
                if point is None or point.is_empty or point.geom_type != "Point":
                    continue
                if float(point.distance(geometry)) > tolerance:
                    continue
                touching_cables[id(device)].append(cable)
                measure = float(geometry.project(point))
                if tolerance < measure < length - tolerance:
                    interior_incoming[id(device)].append(cable)
    for feature in features:
        layer, props = _layer(feature), _props(feature)
        if layer == "ZPM":
            props["REF_SRO"] = project_code
            props["REF_PM"] = project_code
            props.pop("REF_NRO", None)
        elif layer == "BOITE":
            props["REF_PM"] = project_code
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
                        (float(feature.geometry.distance(pbo.geometry)), _source_handle(pbo), pbo)
                        for pbo in pbo_devices
                        if pbo.geometry is not None
                        and not pbo.geometry.is_empty
                        and float(pbo.geometry.distance(access_cable.geometry)) <= tolerance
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
                    props["SERVICE_BOITE_DISTANCE"] = service_distance
        elif layer in {"CABLE", "SITE"}:
            props.pop("REF_NRO", None)

    infrastructures = sorted(
        (item for item in features if _layer(item) == "INFRASTRUCTURE"),
        key=_source_handle,
    )
    for sequence, infra in enumerate(infrastructures, 1):
        props = _props(infra)
        props["CODE"] = f"INF-{project_code}-{sequence:04d}"
        props["CODE_SOURCE"] = "HANDLE_BOUND_STABLE_SEQUENCE"
        infra.instance_id = props["CODE"]
        if _text(props.get("TYPE")).upper() == "UNDERGROUND":
            props.pop("TYPE", None)
            props["TYPE_NULL_REASON"] = "CARRIER_CONFIRMED_INSTALLATION_MODE_UNPROVEN"
    has_formal_ptech = any(_layer(item) == "PTECH" for item in features)
    for cable in (item for item in features if _layer(item) == "CABLE"):
        if not has_formal_ptech:
            _props(cable).pop("CODE_INFRA", None)


def finalize_aga_delivery(
    features: List[GISFeature],
    project_code: str = PROJECT_CODE,
    endpoint_tolerance: float = 1e-7,
) -> Dict[str, Any]:
    """Apply AGA-only identity, rooted direction and legal references.

    ``endpoint_tolerance`` defaults to a sub-centimetre-scale angular tolerance
    after WGS84 reprojection.  Tests using source coordinates may pass a larger
    explicit value; exact noded endpoints require no guessing.
    """
    if project_code != PROJECT_CODE:
        raise ValueError("AGA finalizer is restricted to project code AGA-ALB-TR2")
    site_logical_node = _collapse_site_footprint_to_logical_node(
        features, endpoint_tolerance,
    )
    _standardize_device_codes(features, project_code)
    oriented, unresolved = _orient_and_code_cables(features, project_code, endpoint_tolerance)
    _fill_references(features, oriented, project_code, endpoint_tolerance)
    return {
        "project_code": project_code,
        "root_count": sum(_layer(item) == "SITE" for item in features),
        "site_logical_node": site_logical_node,
        "oriented_cables": len(oriented),
        "unresolved_cables": unresolved,
    }


def rebuild_formal_aga_infrastructure(
    features: List[GISFeature],
    project_code: str = PROJECT_CODE,
) -> Dict[str, int]:
    """Rebuild derived carriers after unresolved cables have been quarantined.

    Pre-quarantine carriers may span both formal and rejected cable branches.
    They are intermediate derived objects, so discard and deterministically
    rebuild them from the surviving formal cable network only.
    """
    from .network_postprocessor import ensure_infrastructure_coverage

    discarded = [
        item for item in features
        if _layer(item) == "INFRASTRUCTURE"
        and _text(_props(item).get("SEMANTIC_STATUS")) == "DERIVED_CONFIRMED_ENCASEMENT"
    ]
    discarded_ids = {id(item) for item in discarded}
    features[:] = [item for item in features if id(item) not in discarded_ids]
    added = ensure_infrastructure_coverage(
        features,
        confirmed_encasement=True,
        confirmation_source="AGA_CONFIRMED_ENCASEMENT_20260822",
    )
    finalize_aga_delivery(features, project_code)
    return {"discarded_pre_quarantine": len(discarded), "rebuilt_formal": added}


def quarantine_unresolved_aga_features(
    formal_features: List[GISFeature],
    review_features: List[GISFeature],
) -> Dict[str, int]:
    """Move unproven AGA network objects out of the formal eight layers.

    Object identity and network relations are separate decisions.  The ten
    AGA boxes confirmed from source identifiers remain formal BOITE records
    while their unresolved topology stays explicitly pending review.
    """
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
    disconnected_boites = {
        id(item) for item in formal_features if _layer(item) == "BOITE" and (
            item.geometry is None or item.geometry.is_empty
            or not any(
                cable.geometry is not None
                and item.geometry.distance(cable.geometry) <= 1e-8
                for cable in formal_cables
            )
        )
    }
    confirmed_pending_boites = {
        id(item) for item in formal_features
        if id(item) in disconnected_boites
        and item.geometry is not None
        and not item.geometry.is_empty
        and _aga_original_id_key(item) in AGA_CONFIRMED_BOITE_PENDING_TOPOLOGY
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
