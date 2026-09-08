"""Exact geometry/provenance and graph equivalence for accelerated preprocessing."""
import copy
import random

import pytest
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

from cad2gis import preprocessor
from cad2gis.models import CADPrimitive
from cad2gis.spatial_zone import _union_find, spatial_dbscan


def snapshot(primitives):
    return [(p.handle, p.geometry.wkb, p.layer, p.block_attrs, p.attributes)
            for p in primitives]


@pytest.mark.parametrize("tolerance", [0.001, 0.01, 0.02])
def test_indexed_matching_equals_exhaustive_scalar_reference(monkeypatch, tolerance):
    rng = random.Random(72)
    coords = [[(0, 0), (5, 0)], [(5, 0), (10, 0)],
              [(5, -5), (5, 5)], [(0, 0.5), (10, 0.5)],
              [(0, 0), (5, 2), (10, 0)], [(40, 0), (40, 0), (41, 0)]]
    for _ in range(80):
        x, y = rng.uniform(-30, 30), rng.uniform(-30, 30)
        coords.append([(x, y), (x + rng.uniform(-5, 5), y + rng.uniform(-5, 5))])
    primitives = [CADPrimitive(str(i), "LINE", "route", LineString(c),
                               block_attrs={"source": str(i)}) for i, c in enumerate(coords)]
    actual = preprocessor.merge_broken_lines(copy.deepcopy(primitives), tolerance)

    class ExhaustiveTree:
        def __init__(self, geoms):
            self.count = len(geoms)

        def query(self, _):
            return range(self.count)

    # This restores the old exhaustive candidate search and scalar GEOS metric.
    real_distance = preprocessor.shapely.distance

    def scalar_distance(geom, points):
        import numpy as np
        return np.array([real_distance(geom, point) for point in points])

    monkeypatch.setattr(preprocessor, "STRtree", ExhaustiveTree)
    monkeypatch.setattr(preprocessor.shapely, "distance", scalar_distance)
    expected = preprocessor.merge_broken_lines(copy.deepcopy(primitives), tolerance)
    assert snapshot(actual) == snapshot(expected)


@pytest.mark.parametrize("eps", [0, 0.05, 1.0, 2.0])
def test_vectorized_neighbourhood_matches_original_roots_and_members(eps):
    rng = random.Random(35)
    points = [(0, 0), (0, 0), (1, 0), (2, 0), (1, 1)]
    points += [(rng.random() * 5, rng.random() * 5) for _ in range(200)]
    geoms = [Point(p) for p in points]
    tree = STRtree(geoms)
    find, union = _union_find(len(points))
    for i, geom in enumerate(geoms):
        for j in tree.query(geom.buffer(eps)):
            if i != j and geom.distance(geoms[j]) <= eps:
                union(i, int(j))
    expected_labels = {i: find(i) for i in range(len(points))}
    labels, groups = spatial_dbscan(points, eps)
    assert labels == expected_labels
    assert sorted(i for members in groups.values() for i in members) == list(range(len(points)))


def test_sparse_lines_do_not_evaluate_all_pairs(monkeypatch):
    lines = [CADPrimitive(str(i), "LINE", "route", LineString([(i * 10, 0), (i * 10 + 1, 0)]))
             for i in range(300)]
    real_distance = preprocessor.shapely.distance
    calls = []

    def counted(*args):
        calls.append(1)
        return real_distance(*args)

    monkeypatch.setattr(preprocessor.shapely, "distance", counted)
    result = preprocessor.merge_broken_lines(lines)
    assert len(result) == 300
    assert len(calls) <= 300


def test_empty_neighbourhood():
    assert spatial_dbscan([], 1.0) == ({}, {})
