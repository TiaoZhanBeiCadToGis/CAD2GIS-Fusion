"""Exact ordered fragments of pinned source lines, without geometry override."""

import math

from cad2gis.scene.models import Geometry


def source_section(geometry, interval):
    if interval is None:
        return geometry.model_copy(deep=True)
    start, end = interval
    if (geometry.type != 'LineString' or not all(math.isfinite(x) for x in interval)
            or not 0 <= start < end <= len(geometry.coordinates) - 1):
        raise ValueError('ECHO_NETWORK_SOURCE_INTERVAL_INVALID')

    def point(position):
        index = int(position)
        if position == index:
            return geometry.coordinates[index]
        a, b = geometry.coordinates[index:index + 2]
        fraction = position - index
        return [a[i] + fraction * (b[i] - a[i]) for i in range(len(a))]

    positions = [start, *range(math.floor(start) + 1, math.ceil(end)), end]
    return Geometry(type='LineString', coordinates=[point(p) for p in positions])


def nonoverlapping_sections(lines, feature_sizes):
    occupied = {}
    for line in lines:
        if line.feature_uuid is None:
            continue
        interval = line.source_interval or (0.0, float(feature_sizes.get(line.feature_uuid, 0) - 1))
        for old in occupied.setdefault(line.feature_uuid, []):
            if max(old[0], interval[0]) < min(old[1], interval[1]):
                raise ValueError('ECHO_NETWORK_SOURCE_OVERLAP_DUPLICATE_SOURCE_SECTION')
        occupied[line.feature_uuid].append(interval)
