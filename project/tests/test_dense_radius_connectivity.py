"""Large-drawing acceleration must preserve bridges and exact radius edges."""
import math
import numpy as np
from cad2gis.spatial_zone import _radius_components_grid, spatial_dbscan


def partition(result):
    return {frozenset(group) for group in result[1].values()}


def brute(points, eps):
    remaining = set(range(len(points)))
    groups = set()
    while remaining:
        frontier = [remaining.pop()]
        component = set(frontier)
        while frontier:
            a = frontier.pop()
            adjacent = {b for b in remaining if math.dist(points[a], points[b]) <= eps}
            remaining -= adjacent
            component |= adjacent
            frontier.extend(adjacent)
        groups.add(frozenset(component))
    return groups


def test_grid_matches_independent_radius_graph():
    for seed in range(6):
        points = np.random.default_rng(seed).uniform(-20, 20, (200, 2)).tolist()
        for eps in (0.1, 1, 3, 12):
            assert partition(_radius_components_grid(points, eps)) == brute(points, eps)


def test_boundary_duplicate_bridge_and_large_offsets():
    points = [(0, 0), (0, 0), (1, 0), (2, 0), (3, 0), (4.0000001, 0),
              (6, 2), (6.5, 2.5), (7, 3), (8, 4)]
    for offset in (0, 3_000_000):
        shifted = [(x + offset, y + offset) for x, y in points]
        assert partition(_radius_components_grid(shifted, 1)) == brute(shifted, 1)


def test_dense_dispatch_keeps_sparse_bridge_and_outlier():
    points = [(0.0, 0.0)] * 10000 + [(1, 0), (2, 0), (3, 0), (10, 10)]
    groups = list(spatial_dbscan(points, 1)[1].values())
    assert sorted(map(len, groups)) == [1, 10003]
