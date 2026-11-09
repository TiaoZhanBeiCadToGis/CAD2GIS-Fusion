"""Current obstacle geometry is checked again, not trusted from an old lead."""

from pyproj import CRS
from shapely.geometry import LineString, Point, shape


def obstacle_parts(package, extra=()):
    geometries = list(extra)
    for feature in package.context:
        if (feature.role == 'buildings' and feature.stage == 'NORMALIZED'
                and feature.geometry is not None
                and feature.geometry.type in {'Polygon', 'MultiPolygon'}):
            if (not feature.crs or CRS.from_user_input(feature.crs)
                    != CRS.from_user_input(package.manifest.project_crs)):
                raise ValueError('ECHO_LOCAL_OBSTACLE_CRS_MISMATCH')
            geometries.append(shape(feature.geometry.to_record()))
    parts = []
    for geometry in geometries:
        if geometry.geom_type not in {'Polygon', 'MultiPolygon'} or not geometry.is_valid:
            raise ValueError('ECHO_LOCAL_OBSTACLE_GEOMETRY_INVALID')
        parts.extend(geometry.geoms if geometry.geom_type == 'MultiPolygon' else [geometry])
    return parts


def lead_blocked(coordinates, targets, parts):
    lead = LineString(coordinates)
    target_points = [Point(xy) for xy in targets]
    return any(not any(part.covers(point) for point in target_points)
               and lead.intersects(part) for part in parts)
