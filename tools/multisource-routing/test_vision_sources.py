import importlib.util
from pathlib import Path
import pytest

spec = importlib.util.spec_from_file_location('vision_sources', Path(__file__).with_name('vision_sources.py'))
vision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vision)


def test_eja_native18_requires_exactly_24_tiles():
    bounds = [-950265.1356413104, 3925194.2765003713, -949653.639415029, 3926111.5208397936]
    plan = vision.tile_plan(bounds, 18)
    assert len(plan['tiles']) == 24
    assert plan['columns'] == 4 and plan['rows'] == 6
    assert plan['zoom'] == 18
    assert plan['bounds'][0] <= bounds[0] + 1e-6
    assert plan['bounds'][2] >= bounds[2] - 1e-6


def test_google_extent_order_is_explicit():
    assert vision.google_bounds({'extent_3857': [1, 5, 2, 8]}) == [1, 2, 5, 8]


def test_source_cache_requires_all_three_actual_hashes():
    contract = {'source_image_sha256': 'a', 'source_geotiff_sha256': 'b', 'source_metadata_sha256': 'c',
                'model_sha256': 'm', 'source_crop': [0, 0, 10, 20], 'source_size': [10, 20]}
    assert vision.cache_matches(contract, {'jpeg_sha256': 'a', 'geotiff_sha256': 'b', 'metadata_sha256': 'c'}, 'm')
    assert not vision.cache_matches(contract, {'jpeg_sha256': 'a', 'geotiff_sha256': 'wrong', 'metadata_sha256': 'c'}, 'm')


def test_no_blind_zoom_escalation():
    with pytest.raises(ValueError, match='NATIVE18'):
        vision.tile_plan([0, 0, 100, 100], 20)
