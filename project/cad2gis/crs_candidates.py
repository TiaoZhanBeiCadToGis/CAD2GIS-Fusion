"""Coordinate-magnitude hints, never declarations or transform parameters."""
from functools import lru_cache
import math


@lru_cache(maxsize=1)
def _gauss_catalog():
    from pyproj.database import query_crs_info
    return tuple((int(row.code), row.name) for row in query_crs_info(auth_name='EPSG')
                 if row.name.startswith(('CGCS2000 /', 'Xian 1980 /', 'Beijing 1954 /'))
                 and 'Gauss-Kruger zone ' in row.name)


@lru_cache(maxsize=128)
def _candidate_projection(epsg):
    from pyproj import CRS, Transformer
    crs = CRS.from_epsg(epsg)
    return crs.area_of_use, Transformer.from_crs(crs, crs.geodetic_crs, always_xy=True)


def _within_candidate_area(epsg, emin, emax, nmin, nmax):
    """Reject numeric collisions, such as Indonesian Web Mercator and zone 13.

    EPSG's area bounding box is only a plausibility filter, not proof of datum,
    survey accuracy or exact administrative coverage.
    """
    try:
        area, transform = _candidate_projection(epsg)
        if area is None:
            return False
        for easting, northing in ((emin, nmin), (emin, nmax), (emax, nmin), (emax, nmax)):
            lon, lat = transform.transform(easting, northing, errcheck=True)
            if not (area.west <= lon <= area.east and area.south <= lat <= area.north):
                return False
        return True
    except (ValueError, RuntimeError):
        return False


def gauss_candidates(extent):
    """Require one positive zone prefix across the whole extent, in either axis.

    Chinese surveying X/Y may mean northing/easting. A plausible numeric prefix
    cannot distinguish the datum or exclude other projected systems.
    """
    if not extent:
        return []
    xmin, ymin, xmax, ymax = (extent[k] for k in ('xmin', 'ymin', 'xmax', 'ymax'))
    if not all(math.isfinite(v) for v in (xmin, ymin, xmax, ymax)) or xmin > xmax or ymin > ymax:
        return []
    candidates = []
    for emin, emax, nmin, nmax, order in ((xmin, xmax, ymin, ymax, 'EAST_NORTH'),
                                         (ymin, ymax, xmin, xmax, 'NORTH_EAST')):
        zone = int(emin // 1000000)
        if int(emax // 1000000) != zone or not (0 <= nmin <= nmax <= 10000000):
            continue
        width = 3 if 25 <= zone <= 45 else 6 if 13 <= zone <= 23 else None
        if width is None or not (100000 <= emin % 1000000 <= emax % 1000000 <= 900000):
            continue
        for epsg, name in _gauss_catalog():
            expected = f'3-degree Gauss-Kruger zone {zone}' if width == 3 else f'Gauss-Kruger zone {zone}'
            if name.split(' / ', 1)[-1] != expected:
                continue
            if not _within_candidate_area(epsg, emin, emax, nmin, nmax):
                continue
            candidates.append(dict(epsg=epsg, name=name, axis_order=order, zone=zone,
                evidence='coordinate_magnitude_and_epsg_area_bounds', status='REQUIRES_CONFIRMATION',
                automatic_acceptance=False, datum_verified=False))
    return sorted(candidates, key=lambda row: (row['axis_order'], row['epsg']))
