"""Conservative way geometry projection; original response retains everything."""

import json
import math
from collections import Counter
from datetime import datetime

from ..service import SceneError


def timestamp(value):
    if (
        not isinstance(value, str)
        or datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is None
    ):
        raise ValueError("timezone-aware source snapshot time required")
    return value


def _count(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return int(value)
    raise ValueError("invalid completion count")


def _row(element, geometry, members=None):
    result = {
        "osm_id": f"{element['type']}/{element['id']}",
        "name": element["tags"].get("name"),
        "osm_version": element.get("version"),
        "osm_timestamp": element.get("timestamp"),
        "osm_tags": json.dumps(element["tags"], ensure_ascii=False, sort_keys=True),
        "geometry": geometry,
    }
    if members is not None:
        result["osm_relation_members"] = json.dumps(members, sort_keys=True)
    return result


def interpret(body, request):
    from shapely.geometry import LineString, Polygon

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError("nonfinite JSON number")

    try:
        data = json.loads(
            body.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid
        )
        if data.get("version") != 0.6 or data.get("remark"):
            raise ValueError("unexpected format or server error")
        captured = timestamp(data["osm3s"]["timestamp_osm_base"])
        elements = data["elements"]
        if (
            not isinstance(elements, list)
            or not elements
            or elements[-1].get("type") != "count"
        ):
            raise ValueError("missing completion count")
        counts = elements[-1]["tags"]
        actual = Counter(x["type"] for x in elements[:-1])
        if (
            actual.keys() - {"node", "way", "relation"}
            or any(
                _count(counts[key]) != actual.get(kind, 0)
                for key, kind in (
                    ("nodes", "node"),
                    ("ways", "way"),
                    ("relations", "relation"),
                )
            )
            or _count(counts["total"]) != len(elements) - 1
        ):
            raise ValueError("incomplete count")
        if len(elements) - 1 > request.max_features:
            raise SceneError("IMPORT_FAILED", reason="OSM_FEATURE_LIMIT")
        rows, losses, seen = [], [], set()
        relations, represented_outer_ways = {}, set()
        if request.role == "buildings":
            from .osm_geometry import building_relation

            for element in elements[:-1]:
                if element["type"] == "relation":
                    geometry = building_relation(element, request.max_features)
                    if geometry is not None:
                        relations[f"relation/{element['id']}"] = geometry
                        represented_outer_ways.update(geometry[2])
        for element in elements[:-1]:
            kind, identifier = element["type"], element["id"]
            if (
                isinstance(identifier, bool)
                or not isinstance(identifier, int)
                or identifier <= 0
            ):
                raise ValueError("invalid OSM identity")
            native_id = f"{kind}/{identifier}"
            if native_id in seen:
                raise ValueError("duplicate OSM identity")
            seen.add(native_id)
            tags = element["tags"]
            if not isinstance(tags, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in tags.items()
            ):
                raise ValueError("invalid tags")
            role_tag = "highway" if request.role == "roads" else "building"
            if not tags.get(role_tag) or (
                request.role == "buildings" and tags[role_tag] == "no"
            ):
                raise ValueError("query scope mismatch")
            if kind == "relation" and request.role == "buildings":
                relation = relations.get(native_id)
                if relation is None:
                    losses.append("UNSUPPORTED_BUILDING_RELATION:" + native_id)
                else:
                    rows.append(_row(element, relation[0], relation[1]))
                continue
            if kind != "way":
                raise ValueError("query scope mismatch")
            if request.role == "buildings" and identifier in represented_outer_ways:
                continue
            nodes, geometry = element["nodes"], element["geometry"]
            if (
                not isinstance(nodes, list)
                or len(nodes) < 2
                or len(nodes) != len(geometry)
                or not all(
                    isinstance(x, int) and not isinstance(x, bool) and x > 0
                    for x in nodes
                )
            ):
                raise ValueError("incomplete geometry")
            coordinates = []
            for point in geometry:
                lon, lat = point["lon"], point["lat"]
                if any(
                    isinstance(x, bool)
                    or not isinstance(x, (float, int))
                    or not math.isfinite(x)
                    for x in (lon, lat)
                ) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
                    raise ValueError("invalid coordinate")
                coordinates.append((lon, lat))
            if request.role == "buildings" and (
                len(nodes) < 4
                or nodes[0] != nodes[-1]
                or coordinates[0] != coordinates[-1]
            ):
                losses.append("OPEN_BUILDING_WAY:" + native_id)
                continue
            shape = (
                LineString(coordinates)
                if request.role == "roads"
                else Polygon(coordinates)
            )
            if (
                shape.is_empty
                or not shape.is_valid
                or (request.role == "roads" and shape.length == 0)
            ):
                losses.append("INVALID_WAY_GEOMETRY:" + native_id)
                continue
            rows.append(_row(element, shape))
        return rows, sorted(losses), captured, len(elements) - 1
    except SceneError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise SceneError(
            "IMPORT_FAILED", reason="OSM_PARTIAL_OR_INVALID_RESULT"
        ) from exc
