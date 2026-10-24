"""Deterministic, detached metre-coordinate analysis for the QGIS Agent.

No model, QGIS object, filesystem access or source mutation lives here. A road
crossing is an at-grade junction unless the caller has separated the networks.
Optical continuity, physical carrier connectivity and service relations differ.
"""
from collections import defaultdict
import heapq
import math
import unicodedata

from shapely.geometry import Point, LineString, shape, mapping
from shapely.ops import substring, unary_union
from shapely.strtree import STRtree


def _text(value):
    return '' if value is None else str(value).strip()


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def _tolerance(value, maximum):
    number = _number(value)
    if number is None or number > maximum:
        raise ValueError('INVALID_TOLERANCE')
    return number


def _geometry(row):
    geom = shape(row['geometry'])
    if geom.is_empty or not geom.is_valid or not all(math.isfinite(v) for v in geom.bounds):
        raise ValueError('INVALID_GEOMETRY: ' + str(row.get('id', '')))
    return geom


def _lines(geom):
    if geom.geom_type == 'LineString':
        return [geom]
    if geom.geom_type == 'MultiLineString':
        return list(geom.geoms)
    raise ValueError('LINE_GEOMETRY_REQUIRED')


def _single_line(geom):
    # OGR/QGIS commonly wraps a single continuous line in MultiLineString.
    # Unwrap that losslessly; never join genuinely separate parts across gaps.
    if geom.geom_type == 'MultiLineString' and len(geom.geoms) == 1:
        return geom.geoms[0]
    return geom


def _xy(point):
    if len(point) != 2 or not all(isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v) for v in point):
        raise ValueError('FINITE_XY_REQUIRED')
    return tuple(float(v) for v in point)


def _key(point):
    # Micrometre graph identity avoids floating arithmetic splitting a computed
    # intersection; it is not a user-facing endpoint snapping tolerance.
    return tuple(round(float(v), 6) for v in point[:2])


def shortest_path(lines, start, end, max_snap_m=25):
    limit = _tolerance(max_snap_m, 1000)
    start, end = Point(_xy(start)), Point(_xy(end))
    source = []
    for row in lines:
        direction = row.get('direction', 'BOTH')
        if direction not in ('BOTH', 'FORWARD', 'REVERSE'):
            raise ValueError('UNKNOWN_DIRECTION: ' + str(direction))
        for geom in _lines(_geometry(row)):
            if geom.has_z or getattr(geom, 'has_m', False):
                raise ValueError('UNSUPPORTED_ROUTE_DIMENSION: separate grade levels before 2D routing')
            # Each input segment has one occurrence of each intersection.
            # Splitting only the whole polyline via project() loses later
            # visits at a self crossing and silently misses a shorter route.
            for a, b in zip(geom.coords, list(geom.coords)[1:]):
                segment = LineString([a, b])
                if segment.length > 0:
                    source.append((str(row.get('id', '')), segment, direction))
    if not source:
        raise ValueError('NO_ROADS')
    if len(source) > 20000:
        raise ValueError('ROAD_LIMIT: select a smaller analysis area')
    union = unary_union([g for _, g, _ in source])
    all_lines = _lines(union)
    points = {_key(c) for line in all_lines for c in line.coords}
    if len(points) * len(source) > 10000000:
        raise ValueError('ROAD_COMPLEXITY_LIMIT: select a smaller analysis area')

    def snap(point):
        distances = [(g.distance(point), g.interpolate(g.project(point))) for _, g, _ in source]
        minimum = min(d for d, _ in distances)
        if minimum > limit + 1e-9:
            raise ValueError(f'SNAP_TOO_FAR: {minimum:.6f} m exceeds {limit:.6f} m')
        hits = {_key(p.coords[0]) for d, p in distances if abs(d-minimum) < 1e-7}
        if len(hits) > 1:
            raise ValueError('AMBIGUOUS_ROAD_SNAP')
        selected = next(iter(hits))
        points.add(selected)
        return selected, minimum

    a, da = snap(start)
    b, db = snap(end)
    # Real OSM extracts contain thousands of vertices. Query only cut points
    # near each segment instead of performing the full points x segments scan.
    # Keep the same micrometre identity and distance predicate as before.
    cut_points = [Point(coordinate) for coordinate in sorted(points)]
    cut_index = STRtree(cut_points)
    graph = defaultdict(list)
    for source_id, line, direction in source:
        cuts = {_key(line.coords[0]): 0.0, _key(line.coords[-1]): line.length}
        for index in cut_index.query(line.buffer(2e-6).envelope):
            point = cut_points[int(index)]
            if point.distance(line) <= 2e-6:
                # A rounded junction projected onto differently oriented road
                # segments can round back to different micrometre cells. Keep
                # its canonical identity instead of re-keying the projection.
                cuts.setdefault(_key(point.coords[0]), line.project(point))
        cuts = sorted((position, key) for key, position in cuts.items())
        for (lo, u), (hi, v) in zip(cuts, cuts[1:]):
            if hi-lo <= 1e-7:
                continue
            segment = substring(line, lo, hi)
            if u == v:
                continue
            if direction != 'REVERSE':
                graph[u].append((v, segment.length, source_id, segment))
            if direction != 'FORWARD':
                graph[v].append((u, segment.length, source_id, LineString(list(segment.coords)[::-1])))
    distance, previous, queue = {a: 0.0}, {}, [(0.0, a)]
    while queue:
        cost, node = heapq.heappop(queue)
        if cost != distance[node]:
            continue
        if node == b:
            break
        for target, length, source_id, geom in graph[node]:
            candidate = cost + length
            if candidate < distance.get(target, math.inf):
                distance[target] = candidate
                previous[target] = (node, source_id, geom)
                heapq.heappush(queue, (candidate, target))
    if b not in distance:
        raise ValueError('NO_ROUTE: disconnected or direction-restricted road network')
    segments, source_ids, node = [], [], b
    while node != a:
        node, source_id, geom = previous[node]
        segments.append(geom)
        source_ids.append(source_id)
    segments.reverse(); source_ids.reverse()
    if not segments:
        raise ValueError('SAME_NETWORK_POSITION: selected points snap to the same road position')
    coords = list(segments[0].coords)
    for segment in segments[1:]:
        coords.extend(list(segment.coords)[1:])
    route = LineString(coords)
    return {'geometry': mapping(route), 'length_m': distance[b],
        'snap_start_m': da, 'snap_end_m': db, 'total_with_access_m': distance[b]+da+db,
        'segments': [mapping(g) for g in segments], 'source_ids': source_ids,
        'source_feature_ids': list(dict.fromkeys(source_ids)),
        'source_feature_count': len(set(source_ids)),
        'method': 'Noded road graph, Dijkstra; length excludes off-road access connectors',
        'assumptions': 'Geometric crossings are at-grade; one-way directions follow source line order',
        'graph_identity_tolerance_m': 0.000001}


def infrastructure_connectivity(nodes, edges, tolerance_m=.5):
    tolerance = _tolerance(tolerance_m, 10)
    indexed, by_code, issues = {}, defaultdict(list), []
    for row in nodes:
        if row.get('role', 'PTECH') != 'PTECH':
            raise ValueError('ONLY_PTECH_NODES_ALLOWED')
        if row['id'] in indexed:
            raise ValueError('DUPLICATE_NODE_ID')
        geom = _geometry(row)
        if geom.geom_type != 'Point':
            raise ValueError('PTECH_POINT_REQUIRED')
        indexed[row['id']] = (row, geom)
        if _text(row.get('code')):
            by_code[_text(row['code'])].append(row['id'])
    if any(len(ids) > 1 for ids in by_code.values()):
        raise ValueError('DUPLICATE_PTECH_CODE')
    graph = {key: set() for key in indexed}
    segment_count = 0
    for row in edges:
        if row.get('role', 'INFRASTRUCTURE') != 'INFRASTRUCTURE':
            raise ValueError('ONLY_INFRASTRUCTURE_EDGES_ALLOWED')
        line = _single_line(_geometry(row))
        if line.geom_type != 'LineString':
            issues.append({'kind': 'MULTIPART_INFRA', 'id': row['id']}); continue
        contacts = {}
        props = row.get('properties', {})
        for field, coordinate in [('ORIGINE', line.coords[0]), ('EXTREMITE', line.coords[-1])]:
            point = Point(coordinate)
            ref = _text(props.get(field))
            if not ref:
                issues.append({'kind': 'MISSING_ENDPOINT_REFERENCE', 'id': row['id'], 'field': field,
                               'basis': 'Geometric contact may be evaluated separately; reference evidence is missing'})
            hits = by_code.get(ref, []) if ref else [key for key, (_, geom) in indexed.items() if geom.distance(point) <= tolerance]
            if len(hits) != 1 or indexed[hits[0]][1].distance(point) > tolerance:
                issues.append({'kind': 'UNRESOLVED_ENDPOINT', 'id': row['id'], 'field': field,
                               'reference': ref, 'candidate_ids': hits})
            else:
                key = hits[0]; contacts[key] = line.project(indexed[key][1])
        for key, (_, geom) in indexed.items():
            position = line.project(geom)
            # Intermediate physical supports count only where they actually
            # touch the carrier within the explicitly returned tolerance.
            if 1e-7 < position < line.length-1e-7 and geom.distance(line) <= tolerance:
                contacts[key] = position
        ordered = sorted(contacts, key=lambda key: (contacts[key], key))
        for a, b in zip(ordered, ordered[1:]):
            if abs(contacts[a]-contacts[b]) <= 1e-6:
                issues.append({'kind': 'COLOCATED_NODES', 'id': row['id'], 'node_ids': [a, b]}); continue
            graph[a].add(b); graph[b].add(a); segment_count += 1
    isolated = sorted(key for key, adjacent in graph.items() if not adjacent)
    components, remaining = [], set(graph)
    while remaining:
        seed = min(remaining); seen, pending = {seed}, [seed]
        while pending:
            for nxt in graph[pending.pop()]:
                if nxt not in seen:
                    seen.add(nxt); pending.append(nxt)
        remaining -= seen; components.append(sorted(seen))
    return {'node_count': len(nodes), 'edge_count': len(edges), 'segment_count': segment_count,
        'connected_node_count': len(nodes)-len(isolated), 'isolated_node_ids': isolated,
        'component_count': len(components), 'components': components, 'issues': issues,
        'tolerance_m': tolerance,
        'status': 'UNVERIFIABLE' if not nodes or not edges else 'ISSUES' if issues or isolated or len(components)>1 else 'CONNECTED',
        'meaning': 'Physical carrier/PTECH connectivity only; no optical splice or customer activation claim'}


def _index(objects, role):
    result = defaultdict(list)
    for row in objects:
        if row['role'] == role and _text(row.get('code')):
            result[_text(row['code'])].append(row)
    return result


def service_relations(objects):
    boxes = _index(objects, 'BOITE')
    relations, unresolved = [], []
    for row in objects:
        if row['role'] != 'IMB':
            continue
        code = _text(row.get('properties', {}).get('BPE_CODE'))
        hits = boxes.get(code, [])
        if len(hits) != 1:
            unresolved.append({'id': row['id'], 'reason': 'MISSING_OR_AMBIGUOUS_BPE_CODE', 'bpe_code': code}); continue
        box = hits[0]
        try:
            a, b = _geometry(row), _geometry(box)
            if a.geom_type != 'Point' or b.geom_type != 'Point':
                raise ValueError('POINT_REQUIRED')
        except (KeyError, ValueError, TypeError):
            unresolved.append({'id': row['id'], 'reason': 'INVALID_POINT_GEOMETRY'}); continue
        geom = LineString([a.coords[0], b.coords[0]])
        relations.append({'id': row['id'], 'premise_id': row['id'], 'boite_id': box['id'],
                          'bpe_code': code, 'geometry': mapping(geom), 'straight_distance_m': a.distance(b)})
    return {'kind': 'LOGICAL_SERVICE_RELATION_NOT_CONSTRUCTION_ROUTE', 'relation_count': len(relations),
            'relations': relations, 'unresolved': unresolved,
            'warning': 'Lines express candidate BPE_CODE allocation, not surveyed drop routes or fibre continuity'}


def _logical_reachable(objects, services):
    # Device references plus coincident CAD geometry define a logical optical
    # graph. No synthetic business identity, source provenance or CRS is added.
    from cad2gis.design.live_network import _refs
    nodes, codes, issues = {}, defaultdict(list), []
    for row in objects:
        if row['role'] not in ('SITE', 'BOITE', 'IMB'):
            continue
        if row['id'] in nodes:
            return None, [{'kind': 'DUPLICATE_OBJECT_ID', 'id': row['id']}]
        try:
            geom = _geometry(row)
            if geom.geom_type != 'Point':
                raise ValueError('POINT_REQUIRED')
        except (KeyError, ValueError, TypeError):
            issues.append({'kind': 'INVALID_DEVICE_GEOMETRY', 'id': row['id']}); continue
        nodes[row['id']] = (row, geom)
        if _text(row.get('code')):
            codes[_text(row['code'])].append(row['id'])
    graph = defaultdict(set)
    for cable in objects:
        if cable['role'] != 'CABLE':
            continue
        try:
            line = _single_line(_geometry(cable))
            if line.geom_type == 'MultiLineString':
                issues.append({'kind': 'UNSUPPORTED_CABLE_MULTIPART', 'id': cable['id'],
                               'basis': 'Separate parts need explicit continuity evidence; not a geometry validity claim'})
                continue
            if line.geom_type != 'LineString':
                raise ValueError('LINE_REQUIRED')
        except (KeyError, ValueError, TypeError):
            issues.append({'kind': 'INVALID_CABLE_GEOMETRY', 'id': cable['id']}); continue
        props, contacts = cable.get('properties', {}), {}
        for field, coordinate in [('ORIGINE', line.coords[0]), ('EXTREMITE', line.coords[-1])]:
            ref = _text(props.get(field)); point = Point(coordinate)
            hits = codes.get(ref, []) if ref else [key for key, (_, g) in nodes.items() if g.distance(point) <= .5]
            if len(hits) == 1 and nodes[hits[0]][1].distance(point) <= .5:
                contacts[hits[0]] = line.project(nodes[hits[0]][1])
            else:
                issues.append({'kind': 'UNRESOLVED_CABLE_ENDPOINT', 'id': cable['id'], 'field': field})
        for key, (node, point) in nodes.items():
            if node['role'] != 'BOITE':
                continue
            refs = set().union(*(_refs(node.get('properties', {}).get(f)) for f in
                                ('CABLE_AMONT', 'CONNECTED_CABLE', 'CONNECTED_CABLES')))
            if _text(cable.get('code')) in refs and point.distance(line) <= .5:
                contacts[key] = line.project(point)
        ordered = sorted(contacts, key=lambda key: (contacts[key], key))
        for a, b in zip(ordered, ordered[1:]):
            if abs(contacts[a]-contacts[b]) <= 1e-6:
                issues.append({'kind': 'AMBIGUOUS_COLOCATED_DEVICES', 'id': cable['id']}); continue
            graph[a].add(b); graph[b].add(a)
    for relation in services['relations']:
        graph[relation['boite_id']].add(relation['premise_id'])
    reached = {key for key, (row, _) in nodes.items() if row['role']=='SITE'}
    pending = list(reached)
    while pending:
        for nxt in graph[pending.pop()]:
            if nxt not in reached:
                reached.add(nxt); pending.append(nxt)
    return reached, issues


def coverage(objects, capacity_unit=None):
    if capacity_unit not in (None, 'premises'):
        raise ValueError('UNSUPPORTED_CAPACITY_UNIT')
    services = service_relations(objects)
    premises = [r for r in objects if r['role']=='IMB']
    boxes = {r['id']: r for r in objects if r['role']=='BOITE'}
    zones = [r for r in objects if r['role']=='ZPM']
    by_premise = {r['premise_id']: r for r in services['relations']}
    spatial, outside, missing_zone, missing_codes, unverified = [], [], [], [], []
    demands = defaultdict(list)
    for row in premises:
        props = row.get('properties', {})
        if not _text(row.get('code')):
            missing_codes.append(row['id'])
        if _text(props.get('HUMAN_VERIFICATION_STATUS')).upper() not in ('VERIFIED','APPROVED','CONFIRMED'):
            unverified.append(row['id'])
        relation = by_premise.get(row['id'])
        if relation:
            demands[relation['boite_id']].append(row)
        box = boxes.get(relation['boite_id']) if relation else None
        ref = _text(props.get('REF_PM')) or _text(box.get('properties', {}).get('REF_PM')) if box else _text(props.get('REF_PM'))
        matching = [z for z in zones if ref and ref in {_text(z.get('code')),
            _text(z.get('properties', {}).get('REF_PM')), _text(z.get('properties', {}).get('REF_SRO'))}]
        if len(matching) != 1:
            missing_zone.append(row['id']); continue
        try:
            point, zone = _geometry(row), _geometry(matching[0])
            if zone.geom_type not in ('Polygon','MultiPolygon'):
                raise ValueError('ZONE_POLYGON_REQUIRED')
            if zone.covers(point):
                spatial.append(row['id'])
            else:
                outside.append({'id': row['id'], 'zone_id': matching[0]['id'], 'distance_m': zone.distance(point)})
        except (KeyError, ValueError, TypeError):
            missing_zone.append(row['id'])
    reachable, network_issues = _logical_reachable(objects, services)
    capacity_rows = []
    for key, rows in sorted(demands.items()):
        box = boxes[key]; props = box.get('properties', {})
        unit = capacity_unit or _text(props.get('CAPACITY_UNIT')).lower()
        values = [_number(r.get('properties', {}).get('NB_LOGEMENT')) for r in rows]
        cap = _number(props.get('CAPACITE')) if unit == 'premises' else None
        demand = sum(values) if all(v is not None and v == int(v) for v in values) else None
        state = 'UNKNOWN' if cap is None or cap != int(cap) or demand is None else 'OVERLOADED' if demand > cap else 'WITHIN_CAPACITY'
        capacity_rows.append({'boite_id': key, 'code': box.get('code'), 'assigned_objects': len(rows),
            'demand': demand, 'capacity': cap, 'unit': unit or None, 'status': state,
            'basis': 'Explicit unit plus NB_LOGEMENT; object count is not household demand'})
    states = {r['status'] for r in capacity_rows}
    capacity_state = 'OVERLOADED' if 'OVERLOADED' in states else 'UNKNOWN' if not states or 'UNKNOWN' in states or services['unresolved'] else 'WITHIN_CAPACITY'
    logical = sum(r['id'] in reachable for r in premises) if reachable is not None else None
    return {'premises': len(premises), 'assigned': len(services['relations']), 'unassigned': services['unresolved'],
        'spatially_covered': len(spatial), 'outside_zones': outside, 'zone_unverifiable_ids': missing_zone,
        'logically_reachable': logical, 'logical_network_issues': network_issues, 'logical_endpoint_tolerance_m': 0.5,
        'capacity_status': capacity_state, 'capacity_by_boite': capacity_rows,
        'unverified_assignments': len(unverified), 'unverified_ids': unverified, 'missing_business_code_ids': missing_codes,
        'delivery_ready': False,
        'meaning': 'Independent evidence dimensions. Logical SERVICE reachability is not installed fibre, actual ports or activation. Physical drop routes and manual acceptance are still required.'}


def reuse_summary(objects):
    physical = [r for r in objects if r['role'] in ('SITE','BOITE','PTECH','CABLE','INFRASTRUCTURE')]
    if len({r['id'] for r in physical}) != len(physical):
        raise ValueError('DUPLICATE_ASSET_ID')
    for row in physical:
        if row['role'] in ('CABLE', 'INFRASTRUCTURE'):
            _lines(_geometry(row))
    groups = defaultdict(list)
    for row in physical:
        props = row.get('properties', {})
        status = unicodedata.normalize('NFKD', _text(props.get('STATUT'))).encode('ascii','ignore').decode().upper()
        decision = _text(props.get('REUSE_STATUS')).upper()
        if status in ('REUSED','REUTILISE','REUSE') or decision in ('REUSED','APPROVED_REUSE'):
            kind = 'reused'
        elif status in ('EN PROJET','PLANNED','PROPOSED','A CONSTRUIRE','NEW'):
            kind = 'new'
        elif status in ('EXISTANT','EXISTING','DEPLOYE','INSTALLED','EN SERVICE','BUILT'):
            kind = 'existing'
        else:
            kind = 'unknown'
        groups[kind].append(row)
    lengths = {}
    for role in ('CABLE','INFRASTRUCTURE'):
        lines = [_geometry(r) for r in groups['reused'] if r['role']==role]
        lengths[role] = unary_union(lines).length if lines else 0.0
    decided = len(groups['reused'])+len(groups['new'])
    return {'physical_assets': len(physical), 'reused_assets': len(groups['reused']),
        'new_assets': len(groups['new']), 'existing_without_reuse_decision': len(groups['existing']),
        'unknown_assets': len(groups['unknown']), 'decided_assets_denominator': decided,
        'reuse_rate_among_decided_assets': len(groups['reused'])/decided if decided else None,
        'reused_length_m_by_role': lengths,
        'reused_ids': [r['id'] for r in groups['reused']],
        'unknown_ids': [r['id'] for r in groups['unknown']],
        'basis': 'Explicit STATUT/REUSE_STATUS, not names. Existing assets without a reuse decision remain separate. Length deduplicated geometrically within each role; no cross-role sum.'}
