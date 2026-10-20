"""Bounded simple facility paths; frontier stores identities, not copied geometry."""

import heapq


def bounded_paths(graph, first, last, policy, check):
    pending = [(0.0, (), (first,))]
    paths = []
    expanded = 0
    truncated = False
    while (
        pending and len(paths) < policy.max_paths and expanded < policy.max_expansions
    ):
        check()
        cost, segments, nodes = heapq.heappop(pending)
        expanded += 1
        if nodes[-1] == last and segments:
            paths.append((cost, segments, nodes))
            continue
        if len(segments) >= policy.max_hops:
            truncated |= any(edge[0] not in nodes for edge in graph[nodes[-1]])
            continue
        for neighbor, segment, length, _line, _proof in graph[nodes[-1]]:
            if neighbor in nodes:
                continue
            if len(pending) >= policy.max_frontier:
                truncated = True
                continue
            heapq.heappush(
                pending, (cost + length, (*segments, str(segment)), (*nodes, neighbor))
            )
    truncated |= bool(pending) and expanded >= policy.max_expansions
    return paths, truncated
