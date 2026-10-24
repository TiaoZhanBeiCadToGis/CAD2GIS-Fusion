from types import SimpleNamespace

import pytest
from shapely.geometry import Point, LineString, GeometryCollection

from cad2gis.exceptions import PreprocessError
from cad2gis.preprocessor import reproject_geometries


def item(handle, geometry):
    return SimpleNamespace(handle=handle, geometry=geometry)


def test_failed_later_geometry_rolls_back_entire_batch():
    items = [item('valid', Point(10, 20)), item('invalid', Point(10, 95))]
    before = [row.geometry.wkb for row in items]
    with pytest.raises(PreprocessError, match='invalid'):
        reproject_geometries(items, 4326, 3857)
    assert [row.geometry.wkb for row in items] == before


def test_interior_nonfinite_vertex_is_rejected_not_only_bounds():
    rows = [item('bad', LineString([(0, 0), (float('nan'), 1), (1, 1)]))]
    with pytest.raises(PreprocessError, match='non-finite'):
        reproject_geometries(rows, 4326, 3857)


def test_duplicate_object_is_transformed_once_and_z_survives():
    row = item('z', Point(10, 20, 4))
    rows = [row, row, item('empty', GeometryCollection())]
    reproject_geometries(rows, 4326, 3857)
    assert row.geometry.x == pytest.approx(1113194.9079, abs=.01)
    assert row.geometry.z == 4
    reproject_geometries([row], 3857, 4326)
    assert row.geometry.x == pytest.approx(10)
    assert row.geometry.y == pytest.approx(20)


def test_bad_crs_is_explicit_failure():
    row = item('one', Point(10, 20))
    with pytest.raises(PreprocessError):
        reproject_geometries([row], None, 4326)
    assert row.geometry.equals(Point(10, 20))
