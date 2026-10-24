import ezdxf

from cad2gis.crs_candidates import gauss_candidates
from cad2gis.intake import inspect_drawing


def test_zone_and_datum_are_candidates_not_declared_crs(tmp_path):
    doc = ezdxf.new()
    doc.modelspace().add_line((35594894, 3400000), (35594994, 3400100))
    path = tmp_path / 'zone.dxf'
    doc.saveas(path)
    inspected = inspect_drawing(path, cache_root=tmp_path / 'cache')
    detected = inspected['detection']
    assert inspected['source_epsg'] is None
    assert detected['coord_type'] == 'gauss_kruger_zone_candidate'
    assert 4523 in detected['candidate_epsg']
    assert len(detected['gauss_candidates']) >= 3
    assert all(not row['automatic_acceptance'] for row in detected['gauss_candidates'])


def test_swapped_axes_and_negative_or_mixed_zones():
    extent = dict(xmin=3400000, xmax=3400100, ymin=35594894, ymax=35594994)
    candidates = gauss_candidates(extent)
    assert candidates and all(row['axis_order'] == 'NORTH_EAST' for row in candidates)
    assert not gauss_candidates(dict(xmin=-35594994, xmax=-35594894, ymin=3400000, ymax=3400100))
    assert not gauss_candidates(dict(xmin=35594894, xmax=36594894, ymin=3400000, ymax=3400100))
    assert not gauss_candidates(dict(xmin=500000, xmax=500100, ymin=3400000, ymax=3400100))


def test_web_mercator_numeric_prefix_outside_china_is_not_a_gauss_candidate():
    assert not gauss_candidates(dict(xmin=13679000, xmax=13688000, ymin=67000, ymax=70000))
