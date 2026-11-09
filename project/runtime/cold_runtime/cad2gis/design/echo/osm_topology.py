"""Prepare source-pinned node maps; source geometry grants no routing permission."""

import hashlib
import json
import math
import xml.etree.ElementTree as ET

from pyproj import Transformer

from cad2gis.scene.models import fingerprint

from .network import NetworkLine


def _identifier(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or value <= 0:
        raise ValueError("ECHO_OSM_IDENTITY_INVALID")
    return value


def _point(lon, lat):
    if isinstance(lon, bool) or isinstance(lat, bool):
        raise TypeError("ECHO_OSM_COORDINATE_INVALID")
    x, y = float(lon), float(lat)
    if not math.isfinite(x) or not math.isfinite(y) or not -180 <= x <= 180 or not -90 <= y <= 90:
        raise ValueError("ECHO_OSM_COORDINATE_INVALID")
    return [x, y]


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("ECHO_OSM_DUPLICATE_IDENTITY")
        result[key] = value
    return result


def _parse(raw):
    nodes, ways, seen = {}, {}, set()
    if raw.lstrip().startswith(b"<"):
        if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            raise ValueError("ECHO_OSM_XML_UNSAFE")
        root = ET.fromstring(raw)
        if root.tag != "osm" or root.attrib.get("version") != "0.6":
            raise ValueError("ECHO_OSM_FORMAT_INVALID")
        rows = list(root)
    else:
        body = json.loads(raw, object_pairs_hook=_pairs)
        if not isinstance(body, dict):
            raise ValueError("ECHO_OSM_FORMAT_INVALID")
        if body.get("remark"):
            raise ValueError("ECHO_OSM_PARTIAL_RESPONSE")
        rows = body["elements"]
    if not isinstance(rows, list) or len(rows) > 100000:
        raise ValueError("ECHO_OSM_INPUT_LIMIT")
    for row in rows:
        xml = isinstance(row, ET.Element)
        kind = row.tag if xml else row["type"]
        if kind not in {"node", "way"}:
            continue
        attrs = row.attrib if xml else row
        key = _identifier(attrs["id"])
        if (kind, key) in seen:
            raise ValueError("ECHO_OSM_DUPLICATE_IDENTITY")
        seen.add((kind, key))
        if kind == "node":
            point = _point(attrs["lon"], attrs["lat"])
            if key in nodes and nodes[key] != point:
                raise ValueError("ECHO_OSM_NODE_POSITION_CONFLICT")
            nodes[key] = point
        else:
            raw_refs = row.findall("nd") if xml else row["nodes"]
            if not isinstance(raw_refs, list) or not 2 <= len(raw_refs) <= 10000:
                raise ValueError("ECHO_OSM_INPUT_LIMIT")
            refs = ([_identifier(x.attrib["ref"]) for x in row.findall("nd")]
                    if xml else [_identifier(x) for x in row["nodes"]])
            tags = ({x.attrib["k"]: x.attrib["v"] for x in row.findall("tag")}
                    if xml else row.get("tags", {}))
            if not xml and "geometry" in row:
                if len(row["geometry"]) != len(refs):
                    raise ValueError("ECHO_OSM_NODE_REFERENCE_MISSING")
                for ref, point in zip(refs, row["geometry"]):
                    point = _point(point["lon"], point["lat"])
                    if ref in nodes and nodes[ref] != point:
                        raise ValueError("ECHO_OSM_NODE_POSITION_CONFLICT")
                    nodes[ref] = point
            ways[key] = (refs, tags)
    return nodes, ways


def _claim(feature, way_id):
    for properties in (feature.properties, feature.properties.get("source_properties", {})):
        if not isinstance(properties, dict):
            continue
        claim = properties.get("osm_id")
        if claim is None:
            continue
        if isinstance(claim, str) and claim.startswith("way/"):
            claim = claim[4:]
        if _identifier(claim) != way_id:
            raise ValueError("ECHO_OSM_WAY_ID_MISMATCH")


def osm_node_lines(package, raw, *, expected_sha256, feature_way_ids, topology_ref):
    """Match complete normalized ways; clipped/repaired geometry needs review.

    ``feature_way_ids`` is a trusted mapping, never a geometric nearest match.
    Returned lines start disallowed. The host must explicitly review their use.
    The complete reviewed node map and raw digest then survive source-offline use.
    """
    if not isinstance(raw, bytes) or len(raw) > 32 * 1024 * 1024:
        raise ValueError("ECHO_OSM_INPUT_LIMIT")
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("ECHO_OSM_RAW_SOURCE_CHANGED")
    if not feature_way_ids or len(feature_way_ids) > 4096:
        raise ValueError("ECHO_OSM_INPUT_LIMIT")
    try:
        nodes, ways = _parse(raw)
        features = {x.fw_uuid: x for x in package.context}
        result = []
        for feature_id, way_id in sorted(feature_way_ids.items(), key=lambda x: str(x[0])):
            feature = features[feature_id]
            way_id = _identifier(way_id)
            _claim(feature, way_id)
            refs, tags = ways[way_id]
            if not isinstance(tags, dict) or not isinstance(tags.get("highway"), str) or not tags["highway"].strip():
                raise ValueError("ECHO_OSM_ROAD_WAY_REQUIRED")
            if any(ref not in nodes for ref in refs):
                raise ValueError("ECHO_OSM_NODE_REFERENCE_MISSING")
            if (feature.role != "roads" or feature.stage != "NORMALIZED" or not feature.crs
                    or feature.geometry is None or feature.geometry.type != "LineString"):
                raise ValueError("ECHO_OSM_NORMALIZED_ROAD_REQUIRED")
            transform = Transformer.from_crs("EPSG:4326", feature.crs, always_xy=True)
            expected = [list(transform.transform(*nodes[ref], errcheck=True)) for ref in refs]
            actual = feature.geometry.coordinates
            if expected != actual:
                if expected[::-1] == actual:
                    refs.reverse()
                else:
                    raise ValueError("ECHO_OSM_NODE_REVIEW_REQUIRED")
            result.append(NetworkLine(
                line_id="osm-feature:" + str(feature.fw_uuid), feature_uuid=feature.fw_uuid,
                feature_sha256=fingerprint(feature), node_keys=["osm/node/" + str(n) for n in refs],
                topology_ref=topology_ref + ":OSM_SHA256:" + expected_sha256,
                mode="NEW_BUILD", allowed=False,
            ))
        return result
    except (KeyError, TypeError, ET.ParseError) as exc:
        raise ValueError("ECHO_OSM_MAPPING_INCOMPLETE") from exc
    except ValueError as exc:
        if str(exc).startswith("ECHO_"):
            raise
        raise ValueError("ECHO_OSM_FORMAT_INVALID") from exc
