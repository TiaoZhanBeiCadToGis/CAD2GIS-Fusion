"""Source/reference geometry and projection utilities; no position generation."""

import json
import math
from functools import lru_cache

import numpy as np
from pyproj import CRS, Transformer
from shapely.geometry import Point, Polygon, mapping, shape
from shapely.ops import transform as project_shape

from cad2gis.scene.models import Geometry

from .network import metric_transform


class _RoundTripInverse:
    """Correct approximate datum inverses against the exact forward operation."""

    def __init__(self, forward, inverse):
        self.forward = forward
        self.inverse = inverse

    def transform(self, x, y):
        target_x, target_y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
        anchor_x, anchor_y = self.inverse.transform(target_x, target_y, errcheck=True)
        current_x, current_y = np.asarray(anchor_x).copy(), np.asarray(anchor_y).copy()
        for _ in range(8):
            px, py = self.forward.transform(current_x, current_y, errcheck=True)
            if np.all(np.hypot(px-target_x, py-target_y) < 1e-7):
                return (float(current_x), float(current_y)) if current_x.ndim == 0 else (current_x, current_y)
            back_x, back_y = self.inverse.transform(px, py, errcheck=True)
            current_x += anchor_x - back_x
            current_y += anchor_y - back_y
        raise ValueError('ECHO_SPATIAL_INVERSE_CONVERGENCE')


@lru_cache(maxsize=32)
def _transforms(project_crs, metric_crs):
    forward = metric_transform(project_crs, metric_crs)
    inverse = Transformer.from_crs(metric_crs, project_crs, always_xy=True)
    return forward, _RoundTripInverse(forward, inverse)


def transforms(inputs):
    return _transforms(inputs.project_crs, inputs.metric_crs)


def geometry(metric_shape, inverse):
    return Geometry.model_validate(json.loads(json.dumps(mapping(project_shape(inverse.transform, metric_shape)))))


def _entry(inputs):
    forward, _ = transforms(inputs)
    if inputs.entry.type != 'Point' or len(inputs.entry.coordinates) != 2:
        raise ValueError('ECHO_SPATIAL_ENTRY_REQUIRED')
    entry = Point(forward.transform(*inputs.entry.coordinates, errcheck=True))
    if not all(math.isfinite(c) for c in entry.coords[0]):
        raise ValueError('ECHO_SPATIAL_ENTRY_REQUIRED')
    return entry


def _footprints(inputs):
    forward, _ = transforms(inputs)
    ids = set()
    for feature in inputs.footprints:
        if (feature.fw_uuid in ids or feature.source_uuid not in inputs.source_digests
                or feature.role != 'buildings' or feature.stage != 'NORMALIZED'
                or feature.geometry is None or feature.geometry.type not in {'Polygon','MultiPolygon'}
                or not feature.crs or CRS.from_user_input(feature.crs) != CRS.from_user_input(inputs.project_crs)):
            raise ValueError('ECHO_SPATIAL_REFERENCE_SOURCE_INVALID')
        ids.add(feature.fw_uuid)
        original = shape(feature.geometry.to_record())
        if not original.is_valid or original.is_empty or original.has_z:
            raise ValueError('ECHO_SPATIAL_REFERENCE_GEOMETRY_INVALID')
        polygon = project_shape(forward.transform, original)
        if (not polygon.is_valid or polygon.is_empty
                or not all(math.isfinite(c) for c in polygon.bounds)):
            raise ValueError('ECHO_SPATIAL_REFERENCE_GEOMETRY_INVALID')
        parts = list(polygon.geoms) if polygon.geom_type == 'MultiPolygon' else [polygon]
        yield feature, parts


def compact_footprints(inputs, rules):
    """Keep whole features touching the disk of all possible registered carriers.

    Every generated node is at depth <= max_depth_m and lateral <= lateral_m;
    straight segments stay in their convex disk. Include assumed-area corners too.
    Validate ALL features before discarding distant references. Source pins remain.
    """
    entry = _entry(inputs)
    reach = math.hypot(rules.max_depth_m, max(rules.lateral_m, rules.half_width_m)) + 1e-5
    return [feature for feature, parts in _footprints(inputs)
            if any(part.distance(entry) <= reach for part in parts)]


def reference(inputs):
    forward, _ = transforms(inputs)
    entry = _entry(inputs)
    containing, obstacles = [], []
    for feature, parts in _footprints(inputs):
        for part in parts:
            if part.covers(entry):containing.append((feature.fw_uuid,part))
            else:obstacles.append(part)
    if len(containing) > 1:
        raise ValueError('ECHO_SPATIAL_REFERENCE_AMBIGUOUS')
    chosen = containing[0] if containing else (None,None)
    for item in inputs.obstacles:
        if item.type not in {'Polygon', 'MultiPolygon'}:
            raise ValueError('ECHO_SPATIAL_OBSTACLE_POLYGON_REQUIRED')
        original = shape(item.to_record())
        if not original.is_valid or original.is_empty or original.has_z:
            raise ValueError('ECHO_SPATIAL_OBSTACLE_INVALID')
        obstacles.append(project_shape(forward.transform, original))
    return entry, chosen[0], chosen[1], obstacles


def assumed_area(entry, angle, rules):
    ux,uy = math.cos(angle),math.sin(angle);vx,vy = -uy,ux
    return Polygon([(entry.x+u*ux+v*vx,entry.y+u*uy+v*vy)
        for u,v in [(0,-rules.half_width_m),(rules.max_depth_m,-rules.half_width_m),
                    (rules.max_depth_m,rules.half_width_m),(0,rules.half_width_m)]])


def bearing(inputs, rules):
    if inputs.approach is None:
        return math.radians(rules.default_bearing_degrees)
    if (inputs.approach.type != 'LineString'
            or inputs.approach.coordinates[-1] != inputs.entry.coordinates):
        raise ValueError('ECHO_SPATIAL_APPROACH_ENDPOINT')
    forward,_ = transforms(inputs);end = forward.transform(*inputs.entry.coordinates)
    for p in reversed(inputs.approach.coordinates[:-1]):
        if len(p) != 2:raise ValueError('ECHO_SPATIAL_2D_REQUIRED')
        start = forward.transform(*p,errcheck=True)
        if math.dist(start,end)>1e-6:return math.atan2(end[1]-start[1],end[0]-start[0])
    raise ValueError('ECHO_SPATIAL_APPROACH_DEGENERATE')


def pending(basis, approach):
    from .spatial_models import SPATIAL_PENDING
    result = [*SPATIAL_PENDING, 'INDOOR_BUILDING_AREA_ASSUMED' if basis=='ASSUMED_LOCAL_BUILDING_AREA'
              else 'INDOOR_FOOTPRINT_ASSOCIATION_UNCONFIRMED']
    if approach is None:result.append('INDOOR_BEARING_ASSUMED')
    return sorted(result)
