"""Independent replay of saved civil geometry, lineage, quantities and prices.

This verifier never calls the physical-design producer or accepts its PASS flag
as evidence. Source geometries and policy are supplied by the caller's frozen
source records, rather than recovered from the proposal itself.
"""
from collections import Counter
from collections.abc import Mapping
import math

from shapely.geometry import Point, shape
from shapely.affinity import translate
from shapely.ops import unary_union
from shapely.strtree import STRtree


_POLICY_FIELDS = ('max_span_m', 'turn_degrees', 'chamber_each',
                  'building_entry_each', 'civil_per_m')
_GEOMETRY_TOLERANCE = 1e-4
_POINT_TOLERANCE = 1e-4
_QUANTITY_TOLERANCE = 1e-4
_LINEAGE_TOLERANCE = 1e-5


def _fail(reason):
    raise ValueError('PHYSICAL_VERIFY_' + reason)


def _number(value, name, *, zero=False):
    if isinstance(value, bool):
        _fail(name)
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        _fail(name)
    if not math.isfinite(value) or (value < 0 if zero else value <= 0):
        _fail(name)
    return value


def _geometry(value, kind):
    try:
        geometry = shape(value) if isinstance(value, Mapping) else value
        if (geometry.geom_type != kind or geometry.is_empty or not geometry.is_valid
                or not all(math.isfinite(v) for xy in geometry.coords for v in xy)):
            _fail('INVALID_' + kind.upper())
    except (AttributeError, TypeError, KeyError):
        _fail('INVALID_' + kind.upper())
    return geometry


def _same(actual, expected, reason, *, tolerance=_QUANTITY_TOLERANCE):
    value = _number(actual, reason, zero=True)
    if abs(value - expected) > tolerance:
        _fail(reason)


def _covered(line, cover, *, tolerance=_GEOMETRY_TOLERANCE):
    # GEOS can collapse narrow buffers around million-metre projected
    # coordinates. Translating both geometries preserves the required tolerance.
    x, y = cover.bounds[:2]
    local_cover = translate(cover, xoff=-x, yoff=-y)
    local_line = translate(line, xoff=-x, yoff=-y)
    return local_cover.buffer(tolerance).covers(local_line)


def _has_linear_overlap(line, source):
    if line.intersection(source).length > 1e-6:
        return True
    # Complete coincident fragments can be shorter than coordinate roundoff's
    # angular effect. They still must lie on the actual frozen source geometry.
    if ((line.length > 1e-6 and _covered(line, source, tolerance=_LINEAGE_TOLERANCE)) or
            (source.length > 1e-6 and _covered(source, line, tolerance=_LINEAGE_TOLERANCE))):
        return True
    # Interpolation in large projected coordinates may lose exact collinearity.
    # A narrow buffer alone would mistake a shallow-angle crossing for overlap.
    # Its fallback therefore also requires parallel segment directions.
    for a, b in zip(line.coords, list(line.coords)[1:]):
        ux, uy = b[0]-a[0], b[1]-a[1]; length = math.hypot(ux, uy)
        if length <= 1e-6:
            continue
        for c, d in zip(source.coords, list(source.coords)[1:]):
            vx, vy = d[0]-c[0], d[1]-c[1]; other = math.hypot(vx, vy)
            if other <= 1e-6:
                continue
            angular_tolerance = min(1e-3, _LINEAGE_TOLERANCE/min(length, other))
            if abs(ux*vy-uy*vx)/(length*other) > angular_tolerance:
                continue
            if any(abs(ux*(p[1]-a[1])-uy*(p[0]-a[0]))/length > _LINEAGE_TOLERANCE
                   for p in (c, d)):
                continue
            offsets = [((p[0]-a[0])*ux+(p[1]-a[1])*uy)/length for p in (c, d)]
            if min(length, max(offsets))-max(0., min(offsets)) > 1e-6:
                return True
    return False


def verify_physical_design(physical, source_geometries, *, selected_carriers=None,
                           device_points=(), building_points=(), expected_policy=None):
    """Recompute saved physical records against frozen sources; raise on drift.

    Without ``expected_policy`` this checks internal price consistency only.
    Supply the frozen competition policy to verify externally approved prices.
    All distances are in the caller's metric coordinate system. Numerical
    tolerances accommodate projected-coordinate GEOS roundoff, not snapping.
    """
    policy = physical.get('policy', {})
    prices = {name: _number(policy.get(name), 'POLICY_' + name.upper())
              for name in _POLICY_FIELDS}
    if prices['turn_degrees'] > 180:
        _fail('POLICY_TURN_DEGREES')
    if expected_policy is not None:
        for name in _POLICY_FIELDS:
            wanted = _number(expected_policy.get(name), 'EXPECTED_POLICY_' + name.upper())
            if not math.isclose(prices[name], wanted, rel_tol=0., abs_tol=1e-9):
                _fail('FROZEN_POLICY_' + name.upper())
    selected = set(source_geometries if selected_carriers is None else selected_carriers)
    if not selected or not selected <= set(source_geometries):
        _fail('SELECTED_CARRIERS')
    sources = {key: _geometry(source_geometries[key], 'LineString') for key in selected}
    if any(g.length <= 0 for g in sources.values()):
        _fail('SOURCE_LENGTH')
    civil = unary_union(list(sources.values()))
    points = physical.get('points', {})
    links = physical.get('links', [])
    if not isinstance(points, Mapping) or not points or not links:
        _fail('EMPTY_NETWORK')
    locations = {}; counts = Counter(); points_cost = 0.
    for identifier, row in points.items():
        point = _geometry(row.get('geometry'), 'Point')
        if point.distance(civil) > _POINT_TOLERANCE:
            _fail('POINT_OFF_SELECTED_CARRIERS')
        kind = row.get('type')
        if kind not in {'CHAMBRE', 'IMMEUBLE'}:
            _fail('POINT_TYPE')
        price = prices['chamber_each' if kind == 'CHAMBRE' else 'building_entry_each']
        _same(row.get('unit_cost'), price, 'POINT_UNIT_COST', tolerance=1e-8)
        locations[identifier] = point; counts[kind] += 1; points_cost += price
    point_list = list(locations.values()); point_tree = STRtree(point_list)
    for index, point in enumerate(point_list):
        if any(int(j) != index and point.distance(point_list[int(j)]) <= _GEOMETRY_TOLERANCE
               for j in point_tree.query(point.buffer(_GEOMETRY_TOLERANCE))):
            _fail('DUPLICATE_POINT_GEOMETRY')
    if physical.get('counts') != dict(counts):
        _fail('COUNTS')
    for required_points, building in ((device_points, False), (building_points, True)):
        for value in required_points:
            point = _geometry(value, 'Point')
            matches = [key for key, actual in locations.items()
                       if actual.distance(point) <= _POINT_TOLERANCE]
            if len(matches) != 1:
                _fail('BUILDING_SUPPORT' if building else 'DEVICE_SUPPORT')
            if building and points[matches[0]]['type'] != 'IMMEUBLE':
                _fail('BUILDING_SUPPORT_TYPE')
    ids = set(); listed = set(); used_points = set(); geometries = []; total_length = 0.
    for link in links:
        identifier = link.get('link_id')
        if not identifier or identifier in ids:
            _fail('DUPLICATE_OR_EMPTY_LINK_ID')
        ids.add(identifier)
        line = _geometry(link.get('geometry'), 'LineString')
        length = _number(link.get('length_m'), 'LINK_LENGTH')
        if line.length <= 0 or abs(length-line.length) > _QUANTITY_TOLERANCE:
            _fail('LINK_LENGTH')
        if line.length > prices['max_span_m'] + _QUANTITY_TOLERANCE:
            _fail('MAX_SPAN')
        for field, xy in (('from_id', line.coords[0]), ('to_id', line.coords[-1])):
            key = link.get(field)
            if key not in locations or locations[key].distance(Point(xy)) > _POINT_TOLERANCE:
                _fail('LINK_SUPPORT_ENDPOINT')
            used_points.add(key)
        parents = link.get('source_carriers', [])
        if not parents or len(set(parents)) != len(parents) or not set(parents) <= selected:
            _fail('LINK_SOURCE_CARRIERS')
        for key in parents:
            # A crossing point alone cannot substantiate carrier provenance.
            if not _has_linear_overlap(line, sources[key]):
                _fail('LINK_FALSE_SOURCE_OVERLAP')
        if not _covered(line, unary_union([sources[key] for key in parents])):
            _fail('LINK_LINEAGE_COVERAGE')
        listed.update(parents); geometries.append(line); total_length += length
    if used_points != set(points):
        _fail('UNUSED_SUPPORT')
    linked = unary_union(geometries)
    # A deleted sub-0.1mm self-link may be the only carrier reference for a
    # numerical source fragment. Check that source independently, without
    # trusting its producer's removal label or expanding any geometry.
    consolidation = physical.get('numerical_consolidation', {})
    removed_carriers = set(); removed_ids = set(); removed_length = 0.
    if consolidation:
        tolerance = _number(consolidation.get('tolerance_m'), 'CONSOLIDATION_TOLERANCE')
        if tolerance > _QUANTITY_TOLERANCE:
            _fail('CONSOLIDATION_TOLERANCE')
        if any(target not in points for target in consolidation.get('aliases', {}).values()):
            _fail('CONSOLIDATION_ALIAS')
        for row in consolidation.get('removed_numerical_links', []):
            identifier = row.get('link_id')
            length = _number(row.get('length_m'), 'REMOVED_LINK_LENGTH')
            parents = set(row.get('source_carriers', []))
            if (not identifier or identifier in ids or identifier in removed_ids or
                    length > tolerance or not parents or not parents <= selected):
                _fail('REMOVED_NUMERICAL_LINK')
            removed_ids.add(identifier); removed_carriers.update(parents); removed_length += length
        if removed_length > _QUANTITY_TOLERANCE:
            _fail('REMOVED_NUMERICAL_TOTAL')
    omitted = selected-listed
    if (not omitted <= removed_carriers or any(
            sources[key].length > _QUANTITY_TOLERANCE or not _covered(sources[key], linked)
            for key in omitted)):
        _fail('SELECTED_LINEAGE_COVERAGE')
    if not _covered(linked, civil) or not _covered(civil, linked):
        _fail('SELECTED_GEOMETRY_COVERAGE')
    if abs(total_length - civil.length) > _QUANTITY_TOLERANCE or abs(linked.length-civil.length) > _QUANTITY_TOLERANCE:
        _fail('CIVIL_COUNTED_ONCE')
    _same(physical.get('civil_m'), civil.length, 'CIVIL_QUANTITY')
    expected_cost = dict(civil_base=civil.length * prices['civil_per_m'],
                         technical_points=points_cost, chamber_amortization=0.)
    for name, value in expected_cost.items():
        # A metric roundtrip inside the 1e-4m quantity tolerance can produce
        # several milli-MAD after multiplication by the fixed civil unit price.
        # Only that geometric civil amount permits currency-cent rounding.
        tolerance = .01 if name == 'civil_base' else _QUANTITY_TOLERANCE
        _same(physical.get('cost', {}).get(name), value, 'COST_' + name.upper(),
              tolerance=tolerance)
    if physical.get('optical_splices_created') is not False:
        _fail('OPTICAL_SPLICE_CLAIM')
    return dict(status='PASS', verifier='INDEPENDENT_SAVED_PHYSICAL_RECORD_REPLAY_V1',
                counts=dict(counts), civil_m=civil.length, cost=expected_cost,
                policy=prices, frozen_policy_checked=expected_policy is not None,
                selected_carriers=sorted(selected), link_count=len(links),
                numerical_tolerances_m=dict(geometry=_GEOMETRY_TOLERANCE,
                    support=_POINT_TOLERANCE, quantity=_QUANTITY_TOLERANCE,
                    lineage_parallel_overlap=_LINEAGE_TOLERANCE, minimum_linear_overlap=1e-6),
                verified_numerical_removals=dict(link_count=len(removed_ids), length_m=removed_length,
                    source_ids_only_in_removed_links=sorted(omitted)),
                numerical_tolerances_mad=dict(civil_base=.01,
                    technical_points=_QUANTITY_TOLERANCE, chamber_amortization=_QUANTITY_TOLERANCE),
                point_count=len(points), checks=['SOURCE_CARRIER_LINEAGE', 'EXACT_SELECTED_UNION',
                    'CIVIL_COUNTED_ONCE', 'SUPPORT_ENDPOINTS', 'DEVICE_AND_BUILDING_SUPPORTS',
                    'MAX_SPAN', 'POINT_COUNTS', 'DECLARED_UNIT_PRICES_AND_COST'])
