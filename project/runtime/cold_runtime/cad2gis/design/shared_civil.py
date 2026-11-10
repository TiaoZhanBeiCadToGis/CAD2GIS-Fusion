"""Finite-graph research routing: build civil works once, pull each cable separately.

Physical branch chambers do not create optical splices, splitters or FAT devices.
No graph edge is evidence of land rights or of an existing underground asset.
"""
import math
from collections import Counter
from itertools import combinations, pairwise

import networkx as nx
import numpy as np
from pyproj import CRS
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix
from scipy.spatial import Delaunay
from shapely.geometry import LineString, Point, box

PENDING = ['LAND_AND_CROSSING_PERMISSION_UNVERIFIED', 'UNDERGROUND_METHOD_ASSUMED',
           'DUCT_CAPACITY_UNVERIFIED', 'PULL_LENGTH_BENDS_AND_ADDITIONAL_PITS_UNVERIFIED',
           'UTILITIES_WATER_TERRAIN_UNVERIFIED']


def _metric(crs):
    value = CRS.from_user_input(crs)
    if not value.is_projected or len(value.axis_info) < 2 or any(
            abs(a.unit_conversion_factor - 1) > 1e-9 for a in value.axis_info[:2]):
        raise ValueError('CIVIL_METRIC_CRS_REQUIRED')


def _prices(civil_per_m, cable_per_m, chamber_each):
    if any(not math.isfinite(v) or v < 0 for v in (civil_per_m, cable_per_m, chamber_each)):
        raise ValueError('CIVIL_INVALID_PRICE')
    if civil_per_m <= 0:
        raise ValueError('CIVIL_POSITIVE_CONSTRUCTION_PRICE_REQUIRED')


def _validate(g, root, terminals):
    _metric(g.graph.get('crs'))
    if g.is_directed() or g.is_multigraph() or not terminals or len(set(terminals)) != len(terminals):
        raise ValueError('CIVIL_SIMPLE_GRAPH_AND_DISTINCT_TERMINALS_REQUIRED')
    if root in terminals or any(t not in g for t in [root, *terminals]):
        raise ValueError('CIVIL_ROOT_OR_TERMINAL_IDENTITY')
    for n, data in g.nodes(data=True):
        if len(data.get('xy', ())) != 2 or not all(math.isfinite(v) for v in data['xy']):
            raise ValueError('CIVIL_FINITE_COORDINATES_REQUIRED')
    for a, b, data in g.edges(data=True):
        if a == b or not math.isfinite(data.get('length_m', math.nan)) or data['length_m'] <= 0:
            raise ValueError('CIVIL_POSITIVE_EDGE_LENGTH_REQUIRED')
    if any(not nx.has_path(g, root, t) for t in terminals):
        raise ValueError('CIVIL_DISCONNECTED_TERMINAL')


def build_candidate_graph(root, terminals, buildings, *, crs, spacing_m=20):
    """Planar Delaunay proposal mesh, with exterior candidates and terminal entry.

    Mesh coordinates are research junction candidates, not approved device sites.
    Edges intersecting another building or transiting an endpoint's building reject.
    """
    _metric(crs)
    if not math.isfinite(spacing_m) or spacing_m <= 0:
        raise ValueError('CIVIL_POSITIVE_SPACING_REQUIRED')
    if not terminals or 'root' in terminals:
        raise ValueError('CIVIL_ROOT_OR_TERMINAL_IDENTITY')
    endpoints = {'root': root, **terminals}
    if any(not isinstance(p, Point) or p.is_empty or not all(math.isfinite(v) for v in p.coords[0])
           for p in endpoints.values()):
        raise ValueError('CIVIL_FINITE_POINTS_REQUIRED')
    coords = {n: tuple(p.coords[0]) for n, p in endpoints.items()}
    if len(set(coords.values())) != len(coords):
        raise ValueError('CIVIL_DISTINCT_POINT_LOCATIONS_REQUIRED')
    xmin = min(p.x for p in endpoints.values()) - spacing_m
    xmax = max(p.x for p in endpoints.values()) + spacing_m
    ymin = min(p.y for p in endpoints.values()) - spacing_m
    ymax = max(p.y for p in endpoints.values()) + spacing_m
    area = box(xmin, ymin, xmax, ymax)
    if any(b.is_empty or not b.is_valid or b.geom_type not in {'Polygon', 'MultiPolygon'} for b in buildings):
        raise ValueError('CIVIL_VALID_BUILDINGS_REQUIRED')
    obstacles = [b for b in buildings if b.intersects(area)]
    candidates = []
    for x in np.arange(xmin, xmax + 1e-7, spacing_m):
        for y in np.arange(ymin, ymax + 1e-7, spacing_m):
            candidates.append((float(x), float(y)))
    for b in obstacles:
        # Buffer supplies exterior corner vertices, never put a civil hub inside a house.
        buffered = b.buffer(.75, join_style=2)
        parts = list(buffered.geoms) if buffered.geom_type == 'MultiPolygon' else [buffered]
        for part in parts:
            candidates.extend(tuple(c) for c in part.exterior.coords[:-1] if area.covers(Point(c)))
    occupied = set(coords.values())
    for xy in sorted(set(candidates)):
        p = Point(xy)
        if xy not in occupied and not any(b.covers(p) for b in obstacles):
            coords[f'junction:{len(coords)}'] = xy
            occupied.add(xy)
    if len(coords) > 1600:
        raise ValueError('CIVIL_RESEARCH_GRAPH_LIMIT')
    names = list(coords)
    mesh = Delaunay(np.asarray(list(coords.values())))
    pairs = set()
    for triangle in mesh.simplices:
        pairs.update(tuple(sorted((int(a), int(b)))) for a, b in combinations(triangle, 2))
    g = nx.Graph(crs=CRS.from_user_input(crs).to_string(), proposal_method='PLANAR_DELAUNAY_RESEARCH')
    for n, xy in coords.items():
        g.add_node(n, xy=xy, kind='endpoint' if n in endpoints else 'proposed_civil_junction')
    for i, j in sorted(pairs):
        a, b = names[i], names[j]
        line = LineString([coords[a], coords[b]])
        clear = True
        for footprint in obstacles:
            contact = line.intersection(footprint)
            if contact.length <= 1e-8:
                continue
            own_entry = any(footprint.covers(endpoints[n]) and contact.geom_type == 'LineString'
                            and contact.covers(endpoints[n]) for n in (a, b) if n in endpoints)
            if not own_entry:
                clear = False
                break
        if clear:
            g.add_edge(a, b, geometry=line, length_m=line.length)
    _validate(g, 'root', list(terminals))
    return g


def measure_paths(g, root, terminals, paths, *, civil_per_m, cable_per_m, chamber_each):
    """Independent quantities from complete per-premise node paths, never solver flows."""
    _validate(g, root, terminals)
    _prices(civil_per_m, cable_per_m, chamber_each)
    if set(paths) != set(terminals):
        raise ValueError('CIVIL_INCOMPLETE_PATHS')
    used = Counter()
    for terminal, path in paths.items():
        if not path or path[0] != root or path[-1] != terminal or len(set(path)) != len(path):
            raise ValueError('CIVIL_PATH_IDENTITY_OR_CYCLE')
        if any(n in terminals for n in path[1:-1]):
            raise ValueError('CIVIL_TERMINAL_TRANSIT')
        for a, b in pairwise(path):
            if not g.has_edge(a, b):
                raise ValueError('CIVIL_PATH_EDGE_MISSING')
            used[tuple(sorted((a, b)))] += 1
    h = nx.Graph(); h.add_edges_from(used)
    if not nx.is_connected(h) or any(h.degree(t) != 1 for t in terminals):
        raise ValueError('CIVIL_CONNECTIVITY_OR_TERMINAL_LEAF')
    chambers = sorted(n for n in h if n != root and n not in terminals and h.degree(n) >= 3)
    edges = [{'a': a, 'b': b, 'length_m': g[a][b]['length_m'], 'load': load,
              'coordinates': [g.nodes[a]['xy'], g.nodes[b]['xy']]} for (a, b), load in sorted(used.items())]
    civil = sum(e['length_m'] for e in edges)
    cable = sum(e['length_m'] * e['load'] for e in edges)
    return {'civil_m': civil, 'cable_m': cable, 'chambers': chambers, 'edges': edges, 'paths': paths,
            'total_cost': civil*civil_per_m + cable*cable_per_m + len(chambers)*chamber_each,
            'construction_grade': False, 'pending': list(PENDING), 'is_tree': nx.is_tree(h),
            'node_coordinates': {n: list(g.nodes[n]['xy']) for n in h}}


def solve_one_hub_family(root, terminals, hubs, buildings, *, crs,
                         civil_per_m, cable_per_m, chamber_each):
    """Enumerate direct / one physical hub layouts, with no unmodelled crossings.

    A small independent family ensures a coarse mesh never silently removes the
    original direct incumbent. Exact only for these supplied hub locations and
    straight visible spokes, NOT a proof for arbitrary multi-hub networks.
    """
    _metric(crs); _prices(civil_per_m, cable_per_m, chamber_each)
    if not terminals or len(terminals) > 12 or 'root' in terminals or 'civil-hub' in terminals:
        raise ValueError('CIVIL_ONE_HUB_TERMINAL_LIMIT_OR_IDENTITY')
    if len(hubs) > 400:
        raise ValueError('CIVIL_ONE_HUB_CANDIDATE_LIMIT')
    points = {'root': root, **terminals}
    def clear(line, a, b):
        for footprint in buildings:
            contact = line.intersection(footprint)
            if contact.length <= 1e-8:
                continue
            if not any(n in points and footprint.covers(points[n])
                       and contact.geom_type == 'LineString' and contact.covers(points[n]) for n in (a, b)):
                return False
        return True
    def planar(lines):
        for (a, b, left), (c, d, right) in combinations(lines, 2):
            hit = left.intersection(right)
            if hit.is_empty:
                continue
            common = {a, b}.intersection((c, d))
            if hit.geom_type != 'Point' or not any(hit.distance(points[n]) <= 1e-7 for n in common):
                return False
        return True
    direct = {t: LineString([root, p]) for t, p in terminals.items()}
    direct_ok = {t: clear(line, 'root', t) for t, line in direct.items()}
    def evaluate(hub, subset):
        g = nx.Graph(crs=crs)
        for n, p in points.items():
            g.add_node(n, xy=tuple(p.coords[0]))
        paths, lines = {}, []
        if hub is not None:
            g.add_node('civil-hub', xy=tuple(hub.coords[0]))
            line = LineString([root, hub]); lines.append(('root', 'civil-hub', line))
            g.add_edge('root', 'civil-hub', length_m=line.length)
        for t, p in terminals.items():
            origin = 'civil-hub' if t in subset else 'root'
            line = LineString([points[origin], p]); lines.append((origin, t, line))
            g.add_edge(origin, t, length_m=line.length)
            paths[t] = ['root', 'civil-hub', t] if t in subset else ['root', t]
        if not planar(lines):
            return None
        return measure_paths(g, 'root', list(terminals), paths, civil_per_m=civil_per_m,
                             cable_per_m=cable_per_m, chamber_each=chamber_each)
    best = evaluate(None, set()) if all(direct_ok.values()) else None
    names = list(terminals)
    for hub in hubs:
        if hub.is_empty or not all(math.isfinite(v) for v in hub.coords[0]):
            raise ValueError('CIVIL_FINITE_POINTS_REQUIRED')
        if any(hub.distance(p) <= 1e-7 for p in points.values()) or any(b.covers(hub) for b in buildings):
            continue
        points['civil-hub'] = hub
        feed = LineString([root, hub])
        if not clear(feed, 'root', 'civil-hub'):
            continue
        lengths = {t: hub.distance(p) for t, p in terminals.items()}
        visible = {t: clear(LineString([hub, p]), 'civil-hub', t) for t, p in terminals.items()}
        for mask in range(1 << len(names)):
            subset = {t for i, t in enumerate(names) if mask & (1 << i)}
            if len(subset) < 2 or any(not visible[t] for t in subset) or any(
                    not direct_ok[t] for t in names if t not in subset):
                continue
            civil = feed.length + sum(lengths[t] if t in subset else direct[t].length for t in names)
            cable = sum(feed.length+lengths[t] if t in subset else direct[t].length for t in names)
            cost = civil*civil_per_m + cable*cable_per_m + chamber_each
            if best is not None and cost >= best['total_cost']-1e-7:
                continue
            candidate = evaluate(hub, subset)
            if candidate is not None:
                best = candidate
    if best is not None:
        best.update(status='FINITE_ONE_HUB_FAMILY_OPTIMAL', candidate_hubs=len(hubs),
                    optimality_scope='DIRECT_OR_ONE_HUB_WITH_SUPPLIED_LOCATIONS_AND_VISIBLE_NONCROSSING_SPOKES')
    return best


def shortest_baseline(g, root, terminals, **prices):
    """Shortest cable paths on the same mesh, excluding transit through other homes."""
    _validate(g, root, terminals)
    paths = {}
    for t in terminals:
        h = g.subgraph([n for n in g if n not in terminals or n == t])
        try:
            paths[t] = nx.shortest_path(h, root, t, weight='length_m')
        except nx.NetworkXNoPath as exc:
            raise ValueError('CIVIL_INFEASIBLE_TERMINAL_LEAF') from exc
    result = measure_paths(g, root, terminals, paths, **prices)
    result['status'] = 'SHORTEST_CABLE_PATH_UNION'
    return result


def solve_shared_civil(g, root, terminals, *, civil_per_m, cable_per_m, chamber_each, time_limit=30):
    """Fixed-charge civil edges + aggregate cable flow + physical branch activation.

    Capacity N is only a mathematical bound, NOT a verified 40mm duct capacity.
    Positive civil costs permit auditing a rooted tree after removing unused edges.
    """
    _validate(g, root, terminals)
    _prices(civil_per_m, cable_per_m, chamber_each)
    if not math.isfinite(time_limit) or time_limit <= 0:
        raise ValueError('CIVIL_POSITIVE_TIME_LIMIT_REQUIRED')
    g = g.subgraph(nx.node_connected_component(g, root)).copy()
    nodes, edges = list(g), list(g.edges)
    branch_nodes = [n for n in nodes if n != root and n not in terminals and g.degree(n) >= 3]
    branch_index = {n: i for i, n in enumerate(branch_nodes)}
    E, N, B = len(edges), len(terminals), len(branch_nodes)
    size = 3*E+B
    objective = np.zeros(size)
    for i, (a, b) in enumerate(edges):
        length = g[a][b]['length_m']
        objective[i] = civil_per_m * length
        objective[E+i] = objective[2*E+i] = cable_per_m * length
    objective[3*E:] = chamber_each
    scale = max(1, civil_per_m, cable_per_m, chamber_each/100)
    objective /= scale
    rows, lower, upper = [], [], []
    def row(values, lo, hi):
        rows.append(values); lower.append(lo); upper.append(hi)
    incident = {n: [] for n in nodes}
    flows = {n: {} for n in nodes}
    for i, (a, b) in enumerate(edges):
        incident[a].append(i); incident[b].append(i)
        row({i: -N, E+i: 1, 2*E+i: 1}, -np.inf, 0)
        for n, sign in [(a, 1), (b, -1)]:
            flows[n][E+i] = sign; flows[n][2*E+i] = -sign
    for n in nodes:
        balance = N if n == root else -1 if n in terminals else 0
        row(flows[n], balance, balance)
        if n in terminals:
            row({i: 1 for i in incident[n]}, 1, 1)
        elif n in branch_index:
            row({**{i: 1 for i in incident[n]}, 3*E+branch_index[n]: -(len(incident[n])-2)}, -np.inf, 2)
    matrix = lil_matrix((len(rows), size))
    for i, values in enumerate(rows):
        for j, value in values.items():
            matrix[i, j] = value
    integrality = np.zeros(size); integrality[:E] = 1; integrality[3*E:] = 1
    bounds = np.full(size, N, dtype=float); bounds[:E] = 1; bounds[3*E:] = 1
    answer = milp(objective, integrality=integrality, bounds=Bounds(0, bounds),
                  constraints=LinearConstraint(matrix.tocsc(), lower, upper),
                  options={'time_limit': float(time_limit), 'mip_rel_gap': 1e-7})
    if answer.x is None:
        raise ValueError(f'CIVIL_INFEASIBLE_OR_NO_INCUMBENT: {answer.message}')
    selected = nx.Graph(); selected.add_nodes_from(nodes)
    for i, (a, b) in enumerate(edges):
        if answer.x[i] > .5:
            selected.add_edge(a, b, **g[a][b])
    paths = {t: nx.shortest_path(selected, root, t, weight='length_m') for t in terminals}
    result = measure_paths(g, root, terminals, paths, civil_per_m=civil_per_m,
                           cable_per_m=cable_per_m, chamber_each=chamber_each)
    # Never call a recosted extraction optimal if it does not match the MILP witness.
    witness_cost = float(answer.fun)*scale
    matches = abs(result['total_cost'] - witness_cost) <= max(.01, abs(witness_cost)*1e-6)
    result.update(status='FINITE_GRAPH_OPTIMAL' if answer.status == 0 and matches else 'AUDITED_INCUMBENT',
                  solver_status=int(answer.status), solver_message=str(answer.message),
                  solver_objective=witness_cost, solver_bound=float(answer.mip_dual_bound)*scale,
                  solver_gap=float(answer.mip_gap), extraction_matches_witness=matches,
                  candidate_nodes=len(nodes), candidate_edges=E)
    if not result['is_tree']:
        result['pending'].append('PATH_UNION_CONTAINS_CYCLE')
    return result
