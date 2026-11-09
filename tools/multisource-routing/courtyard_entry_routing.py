"""Single physical entry candidates over an already admitted public graph.

Group hulls are counting boundaries, never new building/ground geometry.
Every proposed segment still goes through the solver's existing validators.
"""
from copy import deepcopy
from itertools import product

import networkx as nx
from shapely.geometry import Point, shape, mapping
from shapely.ops import unary_union
from shapely.prepared import prep

EPS = .001
_GEOMETRY_CACHE = {}
DEFAULT_GROUPS = [dict(id='COURT_0225_0229', buildings=[f'EJA02-MRJ02-BAT-{n:05}' for n in range(225, 230)]),
                  dict(id='COURT_0248_0252', buildings=[f'EJA02-MRJ02-BAT-{n:05}' for n in range(248, 253)])]


def guide_spec(guide):
    values={'COURTYARD_NEAR':('NEAR','MST_NEAR',False),
            'COURTYARD_SINGLE_SHARED':('SHARED','MST_SHARED',False),
            'COURTYARD_SHARED':('SHARED','MST_SHARED',True),
            'COURTYARD_PAIRED_NEAR':('SHARED','MST_NEAR',True)}
    if guide not in values:
        raise ValueError('UNKNOWN_COURTYARD_GUIDE:'+str(guide))
    return values[guide]


def group_regions(building_rows, groups):
    inventory = {r['properties']['CODE']: shape(r['geometry']) for r in building_rows}
    result = []
    for group in groups:
        if not group.get('buildings') or any(c not in inventory for c in group['buildings']):
            raise ValueError('GROUP_BUILDING_MISSING:' + group['id'])
        hull = unary_union([inventory[c] for c in group['buildings']]).convex_hull
        result.append(dict(group, region=mapping(hull), region_basis='EXISTING_BUILDING_HULL_COUNTING_LINE_ONLY'))
    return result


def measure_shared_trunk(tree, gate_outside_nodes):
    if not nx.is_tree(tree) or not gate_outside_nodes:
        raise ValueError('SHARED_TRUNK_REQUIRES_TREE_AND_GATES')
    paths = [nx.shortest_path(tree, 'root', node) for node in gate_outside_nodes]
    common = []
    for nodes in zip(*paths):
        if len(set(nodes)) != 1:
            break
        common.append(nodes[0])
    metres = lambda path: sum(tree[a][b]['length_m'] for a, b in zip(path, path[1:]))
    return dict(shared_trunk_m=metres(common), shared_nodes=common,
                branch_lengths_m=[metres(path) for path in paths],
                measurement_basis='ACTUAL_SELECTED_PHYSICAL_TREE_NOT_SCREENING_PROXY')


def pair_entry_graph(graph, options, child_contract, *, region=None):
    """Treat the two selected courts as a paired branch with one upstream neck.

    This is a candidate topology choice, not a new exclusion/permission surface.
    The existing child gates cannot be reopened by the parent search.
    """
    if len(child_contract['groups']) != 2:
        raise ValueError('PAIRED_APPROACH_REQUIRES_TWO_GROUPS')
    if region is None:
        junction = child_contract['shared_junction_node']
        parts = [shape(g['region']) for g in child_contract['groups']]
        for group in child_contract['groups']:
            child = shape(group['region'])
            ext = next(n for n in group['gate_edge'] if not child.covers(shape(graph.nodes[n]['geometry'])))
            path = nx.shortest_path(graph, junction, ext, weight='length_m')
            parts.extend(shape(graph[a][b]['geometry']) for a, b in zip(path, path[1:]))
        # A 25cm counting-line margin prevents numerical coincidence with the
        # selected path. It changes neither buildings nor ground admission.
        region = unary_union(parts).convex_hull.buffer(.25, join_style=2)
    members = [c for group in child_contract['groups'] for c in group['members']]
    parent = dict(id='PAIRED_COMMON_APPROACH', buildings=members, region=mapping(region))
    restricted, filtered, parent_contract = single_entry_graph(graph, options, [parent], strategy='NEAR')
    combined = dict(child_contract, groups=deepcopy(child_contract['groups']) + parent_contract['groups'],
                    paired_approach=True, parent_counting_margin_m=.25,
                    parent_basis='CURRENT_ADMITTED_PATHS_AND_CHILD_HULLS_NO_NEW_GROUND_PERMISSION')
    restricted.graph['courtyard_entry_contract'] = combined
    return restricted, filtered, combined


def _points(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == 'Point':
        return [geometry]
    if geometry.geom_type in {'LineString', 'LinearRing'}:
        return [Point(geometry.coords[0]), Point(geometry.coords[-1])]
    return [p for g in geometry.geoms for p in _points(g)]


def _crosses(line, region):
    # Touching or following the counting line does not alone enter a group.
    return (line.intersection(region.buffer(-EPS)).length > EPS
            and line.difference(region.buffer(EPS)).length > EPS)


def _contract_geometry(contract):
    key = id(contract)
    cached = _GEOMETRY_CACHE.get(key)
    if cached is not None and cached[0] is contract:
        return cached[1]
    values = []
    for group in contract['groups']:
        region = shape(group['region'])
        inner, outer = region.buffer(-EPS), region.buffer(EPS)
        values.append((region, inner, outer, prep(inner), prep(outer), Point(group['gate_point'])))
    if len(_GEOMETRY_CACHE) >= 16:
        _GEOMETRY_CACHE.pop(next(iter(_GEOMETRY_CACHE)))
    _GEOMETRY_CACHE[key] = (contract, values)
    return values


def line_allowed(line, contract):
    if not contract:
        return True
    for region, inner, outer, prepared_inner, prepared_outer, gate in _contract_geometry(contract):
        if not prepared_inner.intersects(line) or prepared_outer.covers(line):
            continue
        if line.intersection(inner).length <= EPS or line.difference(outer).length <= EPS:
            continue
        if any(p.distance(gate) > EPS * 2 for p in _points(line.intersection(region.boundary))):
            return False
    return True


def audit_entries(geometries, contract):
    rows = []
    lines = unary_union([shape(g) if isinstance(g, dict) else g for g in geometries])
    for group in contract['groups']:
        region = shape(group['region'])
        contacts = _points(lines.intersection(region.boundary))
        unique = []
        for point in contacts:
            # Ignore pure exterior tangent contacts with no interior branch.
            local = lines.intersection(point.buffer(EPS * 4))
            if (local.intersection(region.buffer(-EPS)).is_empty
                    or local.difference(region.buffer(EPS)).is_empty):
                continue
            if all(point.distance(other) > EPS * 2 for other in unique):
                unique.append(point)
        correct = len(unique) == 1 and unique[0].distance(Point(group['gate_point'])) <= EPS * 2
        rows.append(dict(id=group['id'], members=group['members'], entry_count=len(unique),
                         entry_points=[list(p.coords[0]) for p in unique], status='PASS' if correct else 'FAIL'))
    return dict(status='PASS' if all(r['status'] == 'PASS' for r in rows) else 'FAIL', groups=rows,
                duplicate_cable_geometry_deduplicated=True, counting_boundary_is_not_building=True)


def restrict_to_contract(graph, options, contract):
    """Reapply an immutable selected gate for feedback and relocated candidates."""
    result = graph.copy()
    regions = [(g, shape(g['region'])) for g in contract['groups']]
    removed = []
    for a, b, data in result.edges(data=True):
        line = shape(data['geometry'])
        if not line_allowed(line, contract):
            removed.append((a, b))
        else:
            for group, _ in regions:
                if set((a, b)) == set(group['gate_edge']):
                    # A gate on ordinary public ground is a counting/search
                    # constraint, not an authorized shared-building core.
                    data['courtyard_entry_id'] = group['id']
    result.remove_edges_from(removed)
    for group, region in regions:
        inside = {n for n, d in graph.nodes(data=True) if region.covers(shape(d['geometry']))}
        result.remove_edges_from([(a, b) for a, b in result.edges()
                                  if (a in inside) != (b in inside) and set((a, b)) != set(group['gate_edge'])])
    filtered = deepcopy(options)
    for code, rows in filtered.items():
        rows[:] = [o for o in rows if line_allowed(shape(o['geometry']), contract)]
        for group, region in regions:
            if code in group['members']:
                rows[:] = [o for o in rows if region.buffer(EPS).covers(shape(o['geometry']))
                           and region.covers(shape(graph.nodes[o['node']]['geometry']))]
        if not rows:
            raise ValueError('NO_INTERNAL_ENTRY_OPTIONS:' + code)
    result.graph['courtyard_entry_contract'] = deepcopy(contract)
    return result, filtered


def single_entry_graph(graph, options, groups, *, strategy, candidate_offset=0):
    if strategy not in {'NEAR', 'SHARED'}:
        raise ValueError('COURTYARD_STRATEGY')
    all_members, regions = set(), []
    for group in groups:
        members = group['buildings']
        if not members or any(c not in options for c in members):
            raise ValueError('GROUP_BUILDING_MISSING:' + group['id'])
        if all_members.intersection(members):
            raise ValueError('OVERLAPPING_GROUP_BUILDING')
        all_members.update(members)
        region = shape(group['region'])
        if any(region.intersection(other[1]).area > EPS for other in regions):
            raise ValueError('OVERLAPPING_GROUP_REGIONS')
        regions.append((group, region))
    points = {n: shape(d['geometry']) for n, d in graph.nodes(data=True)}
    classified = [{n for n, p in points.items() if region.covers(p)} for _, region in regions]
    all_inside = set().union(*classified)
    outside = graph.subgraph(set(graph) - all_inside).copy()
    if 'root' not in outside:
        raise ValueError('GROUP_CONTAINS_ROOT')
    prepared_regions = [prep(region) for _, region in regions]
    edge_lines = {(a, b): shape(d['geometry']) for a, b, d in graph.edges(data=True)}
    outside.remove_edges_from([(a, b) for a, b in outside.edges()
                              if any(prepared.intersects(edge_lines.get((a, b), edge_lines.get((b, a))))
                                     and edge_lines.get((a, b), edge_lines.get((b, a))).intersection(region.buffer(-EPS)).length > EPS
                                     for prepared, (_, region) in zip(prepared_regions, regions))])
    root_dist, root_paths = nx.single_source_dijkstra(outside, 'root', weight='length_m')
    candidate_sets = []
    for (group, region), inside in zip(regions, classified):
        inner = graph.subgraph(inside).copy()
        covered = prep(region.buffer(EPS))
        inner.remove_edges_from([(a, b) for a, b in inner.edges()
                                 if not covered.covers(edge_lines.get((a, b), edge_lines.get((b, a))))])
        internal_options = {}
        for code in group['buildings']:
            rows = [o for o in options[code] if o['node'] in inside and covered.covers(shape(o['geometry']))]
            if not rows:
                raise ValueError('NO_INTERNAL_ENTRY_OPTIONS:' + code)
            internal_options[code] = rows
        components = [component for component in nx.connected_components(inner)
                      if all(any(o['node'] in component for o in rows) for rows in internal_options.values())]
        if not components:
            raise ValueError('GROUP_INTERNAL_NETWORK_DISCONNECTED:' + group['id'])
        feasible_nodes = set().union(*components)
        # A virtual source permits true multi-source distances including private length.
        distances, paths = {}, {}
        for code, rows in internal_options.items():
            augmented = inner.copy()
            virtual = '__courtyard_source__'
            for row in rows:
                augmented.add_edge(virtual, row['node'], length_m=row['length_m'])
            distances[code], paths[code] = nx.single_source_dijkstra(augmented, virtual, weight='length_m')
        candidates = []
        for a, b, data in graph.edges(data=True):
            if (a in inside) == (b in inside):
                continue
            inn, ext = (a, b) if a in inside else (b, a)
            if inn not in feasible_nodes or ext not in root_paths:
                continue
            line = edge_lines.get((a, b), edge_lines.get((b, a)))
            contact = line.intersection(region.boundary)
            if contact.geom_type != 'Point':
                continue
            if any(line.intersection(other.buffer(-EPS)).length > EPS
                   for _, other in regions if other is not region):
                continue
            internal_edges, private_sum = set(), 0.
            for code in internal_options:
                path = paths[code].get(inn)
                if path is None:
                    break
                private_sum += next(o['length_m'] for o in internal_options[code] if o['node'] == path[1])
                internal_edges.update(tuple(sorted(pair)) for pair in zip(path[1:], path[2:]))
            else:
                internal_m = sum(inner[x][y]['length_m'] for x, y in internal_edges) + private_sum
                path = root_paths[ext]
                outside_edges = {tuple(sorted(pair)) for pair in zip(path, path[1:])}
                candidates.append(dict(edge=[a, b], inside=inn, outside=ext, point=list(contact.coords[0]),
                                       internal_m=internal_m, gate_m=data['length_m'], root_m=root_dist[ext],
                                       outside_edges=outside_edges))
        candidates.sort(key=lambda c: (c['root_m'] + c['gate_m'] + c['internal_m'], c['edge']))
        diverse = []
        for candidate in candidates:
            if all(Point(candidate['point']).distance(Point(c['point'])) >= 6. for c in diverse):
                diverse.append(candidate)
            if len(diverse) >= 8:
                break
        if not diverse:
            raise ValueError('NO_LEGAL_SINGLE_GATE:' + group['id'])
        candidate_sets.append(diverse)
    assignments = []
    # For the two confirmed groups, evaluate a true three-terminal shared
    # junction. Union of two independently shortest root paths misses sharing.
    exterior_distances = {}
    if strategy == 'SHARED' and len(candidate_sets) == 2:
        for choices in candidate_sets:
            for candidate in choices:
                exterior_distances.setdefault(candidate['outside'], None)
        for node in exterior_distances:
            exterior_distances[node] = nx.single_source_dijkstra_path_length(outside, node, weight='length_m')
    for choices in product(*candidate_sets):
        merged = set().union(*(c['outside_edges'] for c in choices))
        outside_union = sum(outside[a][b]['length_m'] for a, b in merged)
        separate = sum(c['root_m'] for c in choices)
        junction = None
        if exterior_distances:
            first, second = [exterior_distances[c['outside']] for c in choices]
            junction = min(root_dist, key=lambda n: (root_dist[n] + first.get(n, float('inf')) + second.get(n, float('inf')), n))
            outside_union = root_dist[junction] + first[junction] + second[junction]
        score = sum(c['gate_m'] + c['internal_m'] for c in choices) + (separate if strategy == 'NEAR' else outside_union)
        assignments.append((score, tuple(tuple(c['edge']) for c in choices), choices, outside_union, separate, junction))
    assignments.sort(key=lambda row: row[:2])
    score, _, chosen, outside_union, separate, junction = assignments[min(candidate_offset, len(assignments) - 1)]
    contract = dict(strategy=strategy, price_reads=False, search_is_bounded=True, candidate_offset=candidate_offset,
                    score_proxy_m=score, outside_union_proxy_m=outside_union,
                    outside_shared_proxy_m=separate-outside_union, assignments_evaluated=len(assignments), groups=[])
    contract['shared_junction_node'] = junction
    for (group, _), candidate in zip(regions, chosen):
        contract['groups'].append(dict(id=group['id'], members=group['buildings'], region=group['region'],
                                      gate_point=candidate['point'], gate_edge=candidate['edge'],
                                      counting_basis='CURRENT_BUILDING_HULL_NOT_SURVEYED_PARCEL_BOUNDARY',
                                      max_physical_entries=1))
    restricted, filtered = restrict_to_contract(graph, options, contract)
    # Graph-level removal also rejects outside-to-outside chords through the group.
    restricted.remove_edges_from([(a, b) for a, b, d in restricted.edges(data=True)
                                  if not line_allowed(shape(d['geometry']), contract)])
    for group in contract['groups']:
        gate = set(group['gate_edge'])
        region = shape(group['region'])
        inside = {n for n, p in points.items() if region.covers(p)}
        restricted.remove_edges_from([(a, b) for a, b in restricted.edges()
                                      if (a in inside) != (b in inside) and set((a, b)) != gate])
    reachable = nx.node_connected_component(restricted, 'root')
    for code, rows in filtered.items():
        rows[:] = [o for o in rows if o['node'] in reachable]
        if not rows:
            raise ValueError('SINGLE_ENTRY_LOST_BUILDING:' + code)
    return restricted, filtered, contract
