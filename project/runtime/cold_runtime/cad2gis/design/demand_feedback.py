"""Bounded demand-feedback proposals on an already admitted physical graph.

The root-distance surrogate generates alternatives, never substitutes for the
complete optical/resource replay and final monetary or price-free objective.
No route is invented: a replacement edge must already belong to ``public``.
"""
from copy import deepcopy
import math
import time

import networkx as nx
from shapely.geometry import shape


def demand_feedback_tree(tree, public, root, targets, *, distance_weight=1.,
                         civil_weight=340., seconds=10., max_passes=3,
                         max_evaluations=2000, on_progress=None):
    for value in [distance_weight, civil_weight, seconds]:
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError('FEEDBACK_POLICY')
    if seconds == 0 or civil_weight == 0 or type(max_passes) is not int or max_passes < 1:
        raise ValueError('FEEDBACK_POLICY')
    if type(max_evaluations) is not int or max_evaluations < 1:
        raise ValueError('FEEDBACK_POLICY')
    if (not nx.is_tree(tree) or root not in tree or not targets
            or not set(targets) <= set(tree) or root in targets):
        raise ValueError('FEEDBACK_INPUT')
    if any(tree.degree(n) != 1 for n in targets):
        raise ValueError('FEEDBACK_TARGET_LEAF')
    if any(type(d.get('units')) is not int or d['units'] <= 0 for d in targets.values()):
        raise ValueError('FEEDBACK_TARGET_LOAD')
    if tree.is_directed() or tree.is_multigraph() or public.is_directed() or public.is_multigraph():
        raise ValueError('FEEDBACK_UNDIRECTED_SIMPLE_GRAPH')
    if any(not isinstance(n, str) for n in set(tree) | set(public)):
        raise ValueError('FEEDBACK_STABLE_NODE_IDS')
    for graph in [tree, public]:
        if any(type(d.get('length_m')) not in (int, float) or not math.isfinite(d['length_m'])
               or d['length_m'] <= 0 for _, _, d in graph.edges(data=True)):
            raise ValueError('FEEDBACK_EDGE_LENGTH')
    start = time.monotonic()
    out = deepcopy(tree)
    fixed = {root, *targets}
    audit = dict(accepted_moves=[], evaluations=0, deadline_reached=False,
                 global_optimum_claimed=False, surrogate_is_final_quote=False,
                 civil_weight=civil_weight, distance_weight=distance_weight)

    def score(graph):
        distances = nx.single_source_dijkstra_path_length(graph, root, weight='length_m')
        return (civil_weight * math.fsum(d['length_m'] for _, _, d in graph.edges(data=True))
                + distance_weight * math.fsum(targets[n]['units'] * distances[n] for n in targets))

    def prune(graph):
        queue = [n for n in graph if n not in fixed and graph.degree(n) == 1]
        while queue:
            n = queue.pop()
            if n not in graph or n in fixed or graph.degree(n) != 1:
                continue
            other = next(iter(graph[n]))
            graph.remove_node(n)
            if other not in fixed and graph.degree(other) == 1:
                queue.append(other)

    current = score(out)
    audit['surrogate_before'] = current
    for _ in range(max_passes):
        distances = nx.single_source_dijkstra_path_length(out, root, weight='length_m')
        pool = []
        for a, b, data in public.edges(data=True):
            if a not in out or b not in out or a in targets or b in targets or out.has_edge(a, b):
                continue
            if data.get('private_building'):
                continue
            a, b = sorted([a, b])
            shortcut = min(distances[a] + data['length_m'] - distances[b],
                           distances[b] + data['length_m'] - distances[a])
            pool.append((shortcut, data['length_m'], a, b))
        best = None
        for _, _, a, b in sorted(pool):
            cycle_path = nx.shortest_path(out, a, b)
            for u, v in zip(cycle_path, cycle_path[1:]):
                if time.monotonic() - start >= seconds or audit['evaluations'] >= max_evaluations:
                    audit['deadline_reached'] = time.monotonic() - start >= seconds
                    break
                if out[u][v].get('private_building'):
                    continue
                candidate = out.copy()
                candidate.add_edge(a, b, **deepcopy(public[a][b]))
                candidate.remove_edge(u, v)
                prune(candidate)
                value = score(candidate)
                audit['evaluations'] += 1
                if value < current - 1e-6 and (best is None or value < best[0] - 1e-6):
                    best = (value, candidate, (a, b), (u, v))
            if audit['deadline_reached'] or audit['evaluations'] >= max_evaluations:
                break
        if best is None:
            break
        value, out, added, removed = best
        audit['accepted_moves'].append(dict(added=list(added), removed=list(removed),
                                             surrogate_before=current, surrogate_after=value))
        current = value
        if on_progress:
            on_progress(dict(evaluations=audit['evaluations'], moves=len(audit['accepted_moves']),
                             elapsed_seconds=time.monotonic() - start, surrogate=current))
        if audit['deadline_reached'] or audit['evaluations'] >= max_evaluations:
            break
    if not nx.is_tree(out) or not fixed <= set(out) or any(out.degree(n) != 1 for n in targets):
        raise ValueError('FEEDBACK_OUTPUT_INVARIANT')
    audit.update(surrogate_after=current, elapsed_seconds=time.monotonic() - start,
                 max_evaluations=max_evaluations)
    return out, audit


def partition_orders(tree, root, targets):
    """Deterministic feeder-order portfolio; source identifiers remain intact."""
    if not nx.is_tree(tree) or root not in tree or not targets or not set(targets) <= set(tree):
        raise ValueError('PARTITION_ORDER_INPUT')
    parent = {root: None}
    traversal = [root]
    for n in traversal:
        for child in sorted(tree[n]):
            if child == parent[n]:
                continue
            parent[child] = n
            traversal.append(child)
    load = {n: targets.get(n, {}).get('units', 0) for n in tree}
    for n in reversed(traversal[1:]):
        load[parent[n]] += load[n]
    origin = shape(tree.nodes[root]['geometry'])
    positions = {n: shape(d['geometry']) for n, d in tree.nodes(data=True)}
    keys = [lambda n: n,
            lambda n: (math.atan2(positions[n].y-origin.y, positions[n].x-origin.x), n),
            lambda n: (positions[n].x, positions[n].y, n),
            lambda n: (load[n], n)]
    orders, seen = [], set()
    for key in keys:
        for reverse in [False, True]:
            names = [n for n in nx.dfs_preorder_nodes(tree, root,
                     sort_neighbors=lambda ns: sorted(ns, key=key, reverse=reverse)) if n in targets]
            signature = tuple(names)
            if signature not in seen:
                seen.add(signature)
                orders.append(names)
    return orders
