"""Preserve explicit indoor routes and optionally propose legal planar infill.

This produces a planning copy. Generated two-dimensional routes never become
observations, measured risers, building heights or source-survey evidence.
"""
from copy import deepcopy
import hashlib
import heapq
import math

import networkx as nx
from pyproj import CRS, Transformer
from pyproj.exceptions import CRSError
from shapely.geometry import Point, LineString, shape, mapping
from shapely.ops import transform, unary_union


INDOOR_MODES = {'COLONNE MONTANTE', 'IMMEUBLE', 'FACADE'}
PROPOSAL_BASIS = 'SYSTEM_PROPOSED_INDOOR_PLAN_2D'
RESOURCE_BASIS = 'SOURCE_INFRASTRUCTURE_RESOURCE_DESIGN'
PATH_BASIS = 'SHORTEST_LEGAL_OWNED_BUILDING_PLAN_2D'
EPSILON_M = 1e-7


def _fail(code, detail=''):
    raise ValueError(code + (':' + str(detail) if detail else ''))


def _props(row):
    return row.get('properties', row)


def _rows(layer):
    return layer.get('features', []) if isinstance(layer, dict) else layer


def _polygons(geometry):
    if geometry.geom_type == 'Polygon':
        return [geometry]
    return [part for geometry in getattr(geometry, 'geoms', []) for part in _polygons(geometry)]


def _shortest_path(allowed, start, end, owner):
    if start.distance(end) <= EPSILON_M:
        _fail('INDOOR_ZERO_LENGTH_ROUTE', owner)
    if not allowed.covers(start) or not allowed.covers(end):
        _fail('INDOOR_ENDPOINT_OUTSIDE_OWNED_BUILDING', owner)
    coordinates = [tuple(start.coords[0][:2]), tuple(end.coords[0][:2])]
    for polygon in _polygons(allowed):
        coordinates.extend(tuple(value[:2]) for value in polygon.exterior.coords[:-1])
        for ring in polygon.interiors:
            coordinates.extend(tuple(value[:2]) for value in ring.coords[:-1])
    coordinates = list(dict.fromkeys(coordinates))
    adjacency = [[] for _ in coordinates]
    for first in range(len(coordinates)):
        for second in range(first + 1, len(coordinates)):
            line = LineString([coordinates[first], coordinates[second]])
            if line.length > 0 and allowed.covers(line):
                adjacency[first].append((second, line.length))
                adjacency[second].append((first, line.length))
    distances, previous, queue = {0: 0.}, {}, [(0., 0)]
    while queue:
        distance, node = heapq.heappop(queue)
        if distance != distances[node]:
            continue
        if node == 1:
            route = [1]
            while route[-1] != 0:
                route.append(previous[route[-1]])
            return LineString([coordinates[index] for index in reversed(route)])
        for target, length in adjacency[node]:
            candidate = distance + length
            if candidate < distances.get(target, math.inf):
                distances[target], previous[target] = candidate, node
                heapq.heappush(queue, (candidate, target))
    _fail('INDOOR_NO_LEGAL_PLANAR_PATH', owner)


def prepare_indoor_inputs(original, buildings, surfaces, *, allow_generated=False):
    """Return ``(planning_source, report)`` without changing caller inputs.

    Building ownership comes only from explicit slot bindings. Missing ordered
    PBO-chain components and a terminal are filled only when generation is
    explicitly enabled. Existing infrastructure can supply a resource proposal
    without drawing any new route, even with generation disabled.
    """
    try:
        metric = CRS.from_user_input(surfaces.get('metric_crs', surfaces['crs']))
        if not metric.is_projected or len(metric.axis_info) < 2 or any(
                abs(axis.unit_conversion_factor - 1.) > 1e-12
                for axis in metric.axis_info[:2]):
            _fail('INDOOR_METRIC_CRS_REQUIRED')
        source_crs = CRS.from_user_input(original['crs'])
        surface_crs = CRS.from_user_input(surfaces['crs'])
    except (KeyError, TypeError, ValueError, CRSError) as error:
        _fail('INDOOR_METRIC_CRS_REQUIRED', str(error))
    project = Transformer.from_crs(source_crs, metric, always_xy=True).transform
    unproject = Transformer.from_crs(metric, source_crs, always_xy=True).transform
    surface_project = Transformer.from_crs(surface_crs, metric, always_xy=True).transform
    planning = deepcopy(original)
    layers = planning['layers']
    for layer, rows in list(layers.items()):
        layers[layer] = _rows(rows)
    imbs = {_props(row)['CODE']: row for row in layers['IMB']}
    pbos = {_props(row)['CODE']: row for row in layers['BOITE']
            if _props(row).get('TYPE') == 'PBO'}
    ptech = {_props(row)['CODE']: row for row in layers['PTECH']}
    carriers = {_props(row)['CODE']: row for row in layers['INFRASTRUCTURE']}
    footprints = {}
    for row in _rows(surfaces['layers']['buildings']):
        code = _props(row).get('CODE')
        if code in footprints:
            _fail('INDOOR_BUILDING_GEOMETRY_DUPLICATE', code)
        polygon = transform(surface_project, shape(row['geometry']))
        if polygon.is_empty or not polygon.is_valid or polygon.geom_type not in ('Polygon', 'MultiPolygon'):
            _fail('INDOOR_BUILDING_GEOMETRY_INVALID', code)
        footprints[code] = polygon
    owners, ordered = {}, {}
    for owner, building in buildings.items():
        if owner not in imbs or owner not in footprints:
            _fail('INDOOR_BUILDING_SOURCE_OR_FOOTPRINT_MISSING', owner)
        ordered[owner] = []
        for slot in building.get('slots', []):
            keys = slot.get('source_pbo_codes')
            if not isinstance(keys, list) or len(keys) != 1 or keys[0] not in pbos:
                _fail('INDOOR_PBO_BINDING_INVALID', owner)
            code = keys[0]
            if code in owners:
                _fail('INDOOR_PBO_BINDING_DUPLICATE', code)
            owners[code] = owner
            ordered[owner].append(code)
        if not ordered[owner]:
            _fail('INDOOR_PBO_BINDING_EMPTY', owner)
    if set(owners) != set(pbos) or set(buildings) != set(imbs):
        _fail('INDOOR_SOURCE_BINDING_COVERAGE')
    points = {code: transform(project, shape(row['geometry'])) for code, row in {**imbs, **pbos}.items()}
    if any(point.geom_type != 'Point' or point.is_empty for point in points.values()):
        _fail('INDOOR_FIXED_POINT_REQUIRED')
    allowed = {};source_allowed={};source_reviews=[]
    explicit_ground=unary_union([transform(surface_project,shape(row['geometry']))for row in
        _rows(surfaces['layers'].get('routing_surface_candidates',[]))])
    unknown=unary_union([transform(surface_project,shape(row['geometry']))for name in ['unknown_ground','unconfirmed_ground','obstacles_static','roads']
        for row in _rows(surfaces['layers'].get(name,[]))])
    for owner in buildings:
        foreign = unary_union([polygon for code, polygon in footprints.items() if code != owner])
        allowed[owner] = footprints[owner].difference(foreign)
        source_allowed[owner]=allowed[owner].union(explicit_ground).difference(foreign).difference(unknown)
    used = {_props(row)['CODE'] for rows in layers.values() for row in rows}
    ledger, generated_codes, derived_codes = [], [], []
    fixed_count = 0
    graphs = {owner: nx.Graph() for owner in buildings}
    for owner, graph in graphs.items():
        graph.add_nodes_from(ordered[owner] + [owner])

    def new_code(prefix, identity):
        serial = 0
        while True:
            digest = hashlib.sha256((identity + ':' + str(serial)).encode('utf8')).hexdigest()
            code = prefix + digest[:20 - len(prefix)]
            if code not in used:
                used.add(code)
                return code
            serial += 1

    def emit(layer, code, geometry, basis, **values):
        properties = dict(CODE=code, _geometry_basis=basis,
            _object_origin='SYSTEM_GENERATED_PROPOSAL', _source_refs=None,
            _original_source_code=None, **values)
        record = dict(type='Feature', properties=properties, geometry=geometry)
        layers[layer].append(record)
        return record

    def legal_source(row, owner, start, end):
        line = transform(project, shape(row['geometry']))
        if line.geom_type != 'LineString' or line.is_empty or not line.is_simple:
            _fail('INDOOR_SOURCE_ROUTE_INVALID', _props(row)['CODE'])
        if not allowed[owner].buffer(EPSILON_M).covers(line):
            if not source_allowed[owner].buffer(EPSILON_M).covers(line):
                _fail('INDOOR_SOURCE_ROUTE_OUTSIDE_OWNER', _props(row)['CODE'])
            # An observed owned route may run along a facade outside the
            # interpreted footprint. Keep its exact source geometry on known
            # ground; this is never a new public/foreign-building permission.
            source_reviews.append(dict(code=_props(row)['CODE'],owner=owner,status='PENDING_FOOTPRINT_REVIEW',
                outside_owner_length_m=line.difference(allowed[owner]).length,
                basis='EXACT_SOURCE_OWNED_ROUTE_ON_EXPLICIT_ADMITTED_GROUND',geometry_modified=False,
                new_routing_permission_created=False))
        a, b = Point(line.coords[0]), Point(line.coords[-1])
        forward = a.distance(points[start]) <= .001 and b.distance(points[end]) <= .001
        reverse = a.distance(points[end]) <= .001 and b.distance(points[start]) <= .001
        if not (forward or reverse):
            _fail('INDOOR_SOURCE_ENDPOINT_GEOMETRY', _props(row)['CODE'])
        return reverse and not forward

    existing_pairs = set()
    for cable in list(layers['CABLE']):
        properties = _props(cable)
        start, end = properties.get('ORIGINE'), properties.get('EXTREMITE')
        if properties.get('MODE_POSE') not in INDOOR_MODES or start not in owners:
            continue
        owner = owners[start]
        if end != owner and owners.get(end) != owner:
            _fail('INDOOR_FOREIGN_SOURCE_CONNECTION', properties['CODE'])
        carrier = carriers.get(properties.get('CODE_INFRA'))
        if carrier is None or _props(carrier).get('TYPE') not in INDOOR_MODES:
            _fail('INDOOR_SOURCE_CARRIER_MISSING', properties['CODE'])
        legal_source(cable, owner, start, end)
        legal_source(carrier, owner, start, end)
        graphs[owner].add_edge(start, end)
        existing_pairs.add(frozenset((start, end)))
        fixed_count += 1

    # Resolve infrastructure endpoints solely through explicit CODE_PTC links.
    support_pbos = {}
    for code, row in pbos.items():
        support = _props(row).get('CODE_PTC')
        if support:
            support_pbos.setdefault(support, []).append(code)

    def infra_endpoint(value):
        if value in owners or value in imbs:
            return value
        candidates = support_pbos.get(value, [])
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            _fail('INDOOR_SOURCE_SUPPORT_AMBIGUOUS', value)
        return None

    for carrier in list(layers['INFRASTRUCTURE']):
        properties = _props(carrier)
        if properties.get('TYPE') not in INDOOR_MODES:
            continue
        start = infra_endpoint(properties.get('ORIGINE'))
        end = infra_endpoint(properties.get('EXTREMITE'))
        if start in imbs and end in owners:
            start, end = end, start
        if start not in owners or end is None:
            continue
        owner = owners[start]
        if end != owner and owners.get(end) != owner:
            _fail('INDOOR_FOREIGN_SOURCE_CONNECTION', properties['CODE'])
        if frozenset((start, end)) in existing_pairs:
            continue
        reverse = legal_source(carrier, owner, start, end)
        geometry = deepcopy(carrier['geometry'])
        if reverse:
            geometry['coordinates'] = list(reversed(geometry['coordinates']))
        code = new_code('ID', properties['CODE'] + ':' + start + ':' + end)
        record = emit('CABLE', code, geometry, RESOURCE_BASIS, ORIGINE=start, EXTREMITE=end,
                      CODE_INFRA=properties['CODE'], MODE_POSE=properties['TYPE'])
        _props(record)['_source_refs'] = [{'layer': 'INFRASTRUCTURE', 'code': properties['CODE']}]
        derived_codes.append(code)
        graphs[owner].add_edge(start, end)
        existing_pairs.add(frozenset((start, end)))
        ledger.append(dict(layer='CABLE', code=code, owner=owner, geometry_basis=RESOURCE_BASIS,
                           source_infrastructure_code=properties['CODE'], original_source_cable_code=None))

    missing = []
    for owner in buildings:
        graph = graphs[owner]
        terminal_count = graph.degree(owner)
        if terminal_count > 1:
            _fail('INDOOR_SOURCE_TERMINAL_AMBIGUOUS', owner)
        if terminal_count == 0 or any(not nx.has_path(graph, node, owner) for node in ordered[owner]):
            missing.append(owner)
    if missing and allow_generated is not True:
        _fail('INDOOR_ROUTE_INPUTS_MISSING', ','.join(sorted(missing)))

    def support_for(pbo):
        properties = _props(pbos[pbo])
        support = properties.get('CODE_PTC')
        if support:
            if support not in ptech:
                _fail('INDOOR_SOURCE_SUPPORT_MISSING', pbo + ':' + support)
            support_point = transform(project, shape(ptech[support]['geometry']))
            if support_point.geom_type != 'Point' or support_point.distance(points[pbo]) > .0001:
                _fail('INDOOR_SOURCE_SUPPORT_POSITION_MISMATCH', pbo + ':' + support)
            return support
        code = new_code('IP', pbo)
        record = emit('PTECH', code, deepcopy(pbos[pbo]['geometry']), PROPOSAL_BASIS,
                      TYPE=None, STATUT='EN PROJET')
        ptech[code] = record
        properties['CODE_PTC'] = code
        generated_codes.append(code)
        ledger.append(dict(layer='PTECH', code=code, owner=owners[pbo], fixed_pbo_code=pbo,
                           geometry_basis=PROPOSAL_BASIS, source_refs=None))
        return code

    proposed_segments = 0

    def propose(owner, start, end):
        nonlocal proposed_segments
        line = _shortest_path(allowed[owner], points[start], points[end], owner)
        carrier_code = new_code('II', owner + ':' + start + ':' + end)
        cable_code = new_code('IC', owner + ':' + start + ':' + end)
        geometry = mapping(transform(unproject, line))
        start_support = support_for(start)
        end_support = owner if end == owner else support_for(end)
        mode = 'IMMEUBLE'
        emit('INFRASTRUCTURE', carrier_code, deepcopy(geometry), PROPOSAL_BASIS,
             ORIGINE=start_support, EXTREMITE=end_support, TYPE=mode, STATUT='EN PROJET')
        emit('CABLE', cable_code, deepcopy(geometry), PROPOSAL_BASIS,
             ORIGINE=start, EXTREMITE=end, CODE_INFRA=carrier_code, MODE_POSE=mode, STATUT='EN PROJET')
        generated_codes.extend([carrier_code, cable_code])
        for layer, code in [('CABLE', cable_code), ('INFRASTRUCTURE', carrier_code)]:
            ledger.append(dict(layer=layer, code=code, owner=owner, from_code=start,
                to_code=end, geometry_basis=PROPOSAL_BASIS, source_refs=None,
                length_plan_2d_m=line.length, actual_height_inferred=False))
        graphs[owner].add_edge(start, end)
        proposed_segments += 1

    for owner in sorted(missing):
        graph = graphs[owner]
        for start, end in zip(ordered[owner], ordered[owner][1:]):
            if not nx.has_path(graph, start, end):
                propose(owner, start, end)
        if graph.degree(owner) == 0:
            propose(owner, ordered[owner][-1], owner)
        if any(not nx.has_path(graph, node, owner) for node in ordered[owner]):
            _fail('INDOOR_TERMINAL_COVERAGE', owner)
    report = dict(status='PASS', source_fixed_segment_count=fixed_count,
        source_fixed_infrastructure_count=sum(_props(row).get('TYPE') in INDOOR_MODES
            for row in _rows(original['layers']['INFRASTRUCTURE'])),
        proposed_segment_count=proposed_segments,
        source_infrastructure_derived_segment_count=len(derived_codes),
        proposed_source_codes=generated_codes, derived_source_codes=derived_codes,
        proposal_ledger=ledger, original_source_modified=False, actual_height_inferred=False,
        path_basis=PATH_BASIS, metric_crs=metric.to_string(),
        source_fixed_geometry_preserved=True, proposed_routes_are_source_survey=False,
        source_outside_owner_review_count=len(source_reviews),source_outside_owner_reviews=source_reviews,
        terminal_building_codes=sorted(buildings))
    return planning, report
