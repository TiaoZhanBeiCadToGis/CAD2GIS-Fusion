"""Exact OSM member joins; incomplete or ambiguous rings are never repaired."""

import math
from collections import defaultdict


def _coordinates(value):
    if not isinstance(value, list) or not 2 <= len(value) <= 200_000:
        raise ValueError("incomplete member geometry")
    result = []
    for point in value:
        x, y = point["lon"], point["lat"]
        if any(
            isinstance(n, bool)
            or not isinstance(n, (int, float))
            or not math.isfinite(n)
            for n in (x, y)
        ):
            raise ValueError("invalid member coordinate")
        if not (-180 <= x <= 180 and -90 <= y <= 90):
            raise ValueError("invalid member coordinate")
        result.append((x, y))
    return result


def _rings(parts):
    from shapely.geometry import Polygon

    rings, edges, adjacency = [], {}, defaultdict(list)
    for index, points in enumerate(parts):
        if points[0] == points[-1]:
            rings.append(points)
        else:
            edges[index] = points
            adjacency[points[0]].append(index)
            adjacency[points[-1]].append(index)
    if any(len(items) != 2 for items in adjacency.values()):
        raise ValueError("open or ambiguous member graph")
    unused = set(edges)
    while unused:
        key = min(unused)
        chain = list(edges[key])
        unused.remove(key)
        while chain[-1] != chain[0]:
            matches = [x for x in adjacency[chain[-1]] if x in unused]
            if len(matches) != 1:
                raise ValueError("open or ambiguous member graph")
            key = matches[0]
            other = edges[key]
            if other[0] != chain[-1]:
                other = list(reversed(other))
            chain.extend(other[1:])
            unused.remove(key)
        rings.append(chain)
    if len(rings) > 2048:
        raise ValueError("member complexity limit")
    for ring in rings:
        shape = Polygon(ring)
        if len(ring) < 4 or shape.is_empty or not shape.is_valid or shape.area <= 0:
            raise ValueError("invalid member ring")
    return rings


def building_relation(element, max_features):
    from shapely.errors import ShapelyError
    from shapely.geometry import MultiPolygon, Polygon

    try:
        if element["tags"].get("type") != "multipolygon":
            return None
        members = element["members"]
        if not isinstance(members, list) or not 1 <= len(members) <= min(
            20_000, max_features * 10
        ):
            return None
        parts = {"outer": [], "inner": []}
        identifiers, outer_refs, metadata = set(), set(), []
        vertex_count = 0
        for member in members:
            ref, role = member["ref"], member["role"]
            if (
                member["type"] != "way"
                or role not in parts
                or type(ref) is not int
                or ref <= 0
                or ref in identifiers
            ):
                return None
            identifiers.add(ref)
            points = _coordinates(member["geometry"])
            vertex_count += len(points)
            if vertex_count > 200_000:
                return None
            parts[role].append(points)
            metadata.append({"type": "way", "ref": ref, "role": role})
            if role == "outer":
                outer_refs.add(ref)
        shells, holes = _rings(parts["outer"]), _rings(parts["inner"])
        if not shells:
            return None
        polygons = [Polygon(ring) for ring in shells]
        assigned = [[] for _ in shells]
        for ring in holes:
            hole = Polygon(ring)
            minx, miny, maxx, maxy = hole.bounds
            matches = []
            for index, outer in enumerate(polygons):
                left, bottom, right, top = outer.bounds
                if (
                    left <= minx
                    and bottom <= miny
                    and right >= maxx
                    and top >= maxy
                    and outer.contains(hole)
                    and outer.boundary.disjoint(hole.boundary)
                ):
                    matches.append(index)
            if not matches:
                return None
            # An inner ring belongs to its smallest enclosing outer shell;
            # this also supports explicitly mapped islands within courtyards.
            matches.sort(key=lambda i: polygons[i].area)
            if (
                len(matches) > 1
                and polygons[matches[0]].area == polygons[matches[1]].area
            ):
                return None
            assigned[matches[0]].append(ring)
        polygons = [
            Polygon(shell, assigned[index]) for index, shell in enumerate(shells)
        ]
        shape = polygons[0] if len(polygons) == 1 else MultiPolygon(polygons)
        if shape.is_empty or not shape.is_valid or shape.area <= 0:
            return None
        return shape, metadata, outer_refs
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ShapelyError):
        return None
