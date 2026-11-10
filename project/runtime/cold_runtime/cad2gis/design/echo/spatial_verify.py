"""Independent source, geometry, path and shared load checks for 2D proposals."""

import math
from collections import Counter

from shapely.geometry import LineString, Point, shape
from shapely.ops import transform as project_shape

from cad2gis.scene.models import fingerprint

from .indoor_verify import verify_indoor
from .network import line_length
from .spatial_geometry import assumed_area, bearing, pending, reference, transforms
from .spatial_models import SpatialBuildingPlan


def _check(plan, indoor, rules):
    errors = verify_indoor(indoor, rules)
    inputs = plan.inputs
    if (rules.spatial_layout is None or plan.building_uuid != indoor.building_uuid
            or plan.indoor_source_digest != indoor.source_fact_digest
            or plan.indoor_rules_digest != indoor.rules_digest
            or fingerprint(inputs) != plan.input_digest
            or inputs.entry != indoor.source_fact.geometry):
        return [*errors, 'SPATIAL_SOURCE_BINDING']
    entry, ref_id, source_area, obstacles = reference(inputs)
    spatial = rules.spatial_layout
    basis = 'NORMALIZED_FOOTPRINT_REFERENCE' if source_area is not None else 'ASSUMED_LOCAL_BUILDING_AREA'
    if (plan.basis != basis or plan.reference_uuid != ref_id
            or plan.missing_items != pending(basis, inputs.approach)):
        errors.append('SPATIAL_PENDING_OR_REFERENCE')
    if (not plan.layouts or set(plan.layouts) & set(plan.excluded_layouts)
            or set(plan.layouts) | set(plan.excluded_layouts) != set(indoor.layouts)
            or any(v != 'NO_REGISTERED_GEOMETRIC_PLACEMENT' for v in plan.excluded_layouts.values())):
        return [*errors, 'SPATIAL_LAYOUT_BINDING']
    forward, _ = transforms(inputs)
    base = math.degrees(bearing(inputs, spatial))
    others = []
    for other in inputs.other_building_points.values():
        if other.type != 'Point' or len(other.coordinates) != 2:
            return [*errors, 'SPATIAL_OTHER_BUILDING_POINT']
        others.append(Point(forward.transform(*other.coordinates, errcheck=True)))
    for key, layout in plan.layouts.items():
        interior = indoor.layouts[key]
        angle = math.radians(layout.orientation_degrees)
        offset = (layout.orientation_degrees - base) % 360
        if (layout.scale_factor not in spatial.scale_factors
                or not math.isclose(offset / spatial.angle_step_degrees,
                                    round(offset / spatial.angle_step_degrees), abs_tol=1e-8)):
            errors.append('SPATIAL_SEARCH_RULE')
        area = project_shape(forward.transform, shape(layout.area.to_record()))
        allowed = source_area if source_area is not None else assumed_area(entry, angle, spatial)
        if (area.geom_type not in {'Polygon', 'MultiPolygon'} or not area.is_valid
                or area.symmetric_difference(allowed).area > 1e-6):
            errors.append('SPATIAL_AREA_BINDING')
        nodes = {}
        for identity, value in layout.nodes.items():
            if value.type != 'Point' or len(value.coordinates) != 2:
                return [*errors, 'SPATIAL_POINT_GEOMETRY']
            nodes[identity] = Point(forward.transform(*value.coordinates, errcheck=True))
        expected = {'ENTRY': entry}
        step = spatial.step_m * layout.scale_factor
        lateral = spatial.lateral_m * layout.scale_factor
        if (step * len(interior.boxes) > spatial.max_depth_m
                or min(step, lateral) < spatial.clearance_m):
            errors.append('SPATIAL_DIMENSION_BOUND')
        expected_edges = set()
        previous = 'ENTRY'
        for i, box in enumerate(interior.boxes):
            depth = (i + 1) * step
            hub = Point(entry.x + depth * math.cos(angle), entry.y + depth * math.sin(angle))
            if rules.connection_mode == 'PARALLEL':
                hub_id = f'RISER-{i+1:03d}'
                expected[hub_id] = hub
                expected_edges.add((previous, hub_id))
                expected_edges.add((hub_id, box.box_id))
                previous = hub_id
                side = lateral * (-1 if i % 2 == 0 else 1)
                hub = Point(hub.x - side * math.sin(angle), hub.y + side * math.cos(angle))
            else:
                expected_edges.add((previous, box.box_id))
                previous = box.box_id
            expected[box.box_id] = hub
        if (nodes.keys() != expected.keys()
                or any(nodes[k].distance(p) > 1e-6 for k, p in expected.items())):
            errors.append('SPATIAL_NODE_PLACEMENT'); continue
        inner = allowed.buffer(-spatial.clearance_m)
        if any(not inner.buffer(1e-6).covers(p) for k, p in nodes.items() if k != 'ENTRY'):
            errors.append('SPATIAL_NODE_OUTSIDE_AREA')
        by_id = {c.segment_id: c for c in layout.carriers}
        if len(by_id) != len(layout.carriers) or len(by_id) != len(nodes) - 1:
            errors.append('SPATIAL_CARRIER_TREE')
        if {(c.from_id, c.to_id) for c in layout.carriers} != expected_edges:
            errors.append('SPATIAL_REGISTERED_CARRIER_TOPOLOGY')
        if sum(c.service_units for c in layout.carriers if c.from_id == 'ENTRY') != indoor.total_units:
            errors.append('SPATIAL_ROOT_LOAD')
        parent = {}
        for carrier in layout.carriers:
            a, b = carrier.from_id, carrier.to_id
            if a not in nodes or b not in nodes or a == b or b == 'ENTRY' or b in parent:
                errors.append('SPATIAL_CARRIER_ENDPOINT'); continue
            parent[b] = a
            curve = carrier.geometry
            if curve.type != 'LineString' or curve.coordinates != [layout.nodes[a].coordinates, layout.nodes[b].coordinates]:
                errors.append('SPATIAL_CARRIER_GEOMETRY'); continue
            line = LineString([nodes[a], nodes[b]])
            if (line.length < spatial.clearance_m or not allowed.buffer(1e-6).covers(line)
                    or any(line.intersects(o) for o in obstacles)
                    or any(line.distance(p) < spatial.clearance_m for p in others)):
                errors.append('SPATIAL_CARRIER_OBSTACLE')
            if not math.isclose(carrier.drawing_length_m, line_length(curve, forward), abs_tol=1e-6):
                errors.append('SPATIAL_CARRIER_LENGTH')
        for node in nodes:
            seen = set()
            while node != 'ENTRY' and node in parent and node not in seen:
                seen.add(node); node = parent[node]
            if node != 'ENTRY':
                errors.append('SPATIAL_CARRIER_DISCONNECTED')
        connections = {c.to_id: c for c in interior.connections}
        if layout.feeds.keys() != connections.keys():
            errors.append('SPATIAL_FEED_COVERAGE'); continue
        used = Counter()
        for identity, feed in layout.feeds.items():
            logical = connections[identity]
            if (feed.from_id != logical.from_id or feed.to_id != logical.to_id
                    or feed.service_units != logical.units or not feed.segments
                    or len(set(feed.segments)) != len(feed.segments)):
                errors.append('SPATIAL_FEED_BINDING'); continue
            current = feed.from_id
            points = [layout.nodes[current].coordinates]
            for segment_id in feed.segments:
                carrier = by_id.get(segment_id)
                if carrier is None or current not in {carrier.from_id, carrier.to_id}:
                    errors.append('SPATIAL_FEED_DISCONNECTED'); break
                current = carrier.to_id if current == carrier.from_id else carrier.from_id
                points.append(layout.nodes[current].coordinates)
                used[segment_id] += feed.service_units
            if current != feed.to_id or feed.geometry.type != 'LineString' or feed.geometry.coordinates != points:
                errors.append('SPATIAL_FEED_CURVE')
            if not math.isclose(feed.drawing_length_m, line_length(feed.geometry, forward), abs_tol=1e-6):
                errors.append('SPATIAL_FEED_LENGTH')
        if any(used[k] != c.service_units or not 0 < c.service_units <= rules.riser_capacity
               for k, c in by_id.items()):
            errors.append('SPATIAL_SHARED_CARRIER_FLOW')
    return sorted(set(errors))


def verify_spatial(plan, indoor, rules):
    try:
        plan = SpatialBuildingPlan.model_validate(plan.to_record())
        return _check(plan, indoor, rules)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        return ['SPATIAL_INVALID_RECORD:' + type(exc).__name__]
