"""Deterministic shortest source paths, independent of Euclidean device links."""

from collections import defaultdict
from heapq import heappop, heappush


def paths_from(root, edges, *, forbidden=None):
    adjacency = defaultdict(list)
    for key, edge in sorted(edges.items()):
        if key == forbidden:
            continue
        a, b, distance = edge[:3]
        adjacency[a].append((b, key, distance))
        adjacency[b].append((a, key, distance))
    distances, previous = {root: 0.0}, {}
    queue = [(0.0, root)]
    while queue:
        distance, node = heappop(queue)
        if distance != distances[node]:
            continue
        for other, key, weight in adjacency[node]:
            total = distance + weight
            if total < distances.get(other, float('inf')):
                distances[other] = total
                previous[other] = node, key
                heappush(queue, (total, other))
    return distances, previous


def path_to(root, target, previous):
    chosen = []
    while target != root:
        if target not in previous:
            raise ValueError('ECHO_LOCAL_DISCONNECTED_TERMINAL')
        target, key = previous[target]
        chosen.append(key)
    return chosen[::-1]


def connecting_scope(root, targets, edges, alternatives):
    distances, previous = paths_from(root, edges)
    selected = set()
    attempted = set()
    for target in sorted(set(targets)):
        baseline = path_to(root, target, previous)
        selected.update(baseline)
        added = 0
        for excluded in baseline[::-1]:
            if added >= alternatives:
                break
            trial = target, excluded
            if trial in attempted:
                continue
            attempted.add(trial)
            other_distances, other_previous = paths_from(root, edges, forbidden=excluded)
            if target not in other_distances or other_distances[target] > distances[target] * 1.5 + 1e-9:
                continue
            selected.update(path_to(root, target, other_previous))
            added += 1
    return selected
