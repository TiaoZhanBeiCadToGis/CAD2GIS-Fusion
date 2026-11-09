from pathlib import Path
from hashlib import sha256
import importlib.util
import json

import pytest
from shapely.geometry import box, LineString, Point, mapping, shape
from shapely.ops import unary_union

HERE = Path(__file__).parent


def module():
    path = HERE / 'road_review.py'
    assert path.exists(), 'OSM/image road-review implementation is missing'
    spec = importlib.util.spec_from_file_location('road_review_tested', path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def feature(code, geometry, **properties):
    return dict(type='Feature', properties=dict(CODE=code, **properties), geometry=mapping(geometry))


def inputs():
    return dict(legacy_geometry=box(0, 0, 10, 4),
                legacy_classification='EXPLICIT_IMAGE_CARRIAGEWAY',
                primary_candidates=[feature('NEW-IMAGE-ROAD', box(20, 0, 30, 4))],
                osm_roads=[feature('OSM-ROAD', LineString([(20, 2), (30, 2)]), osm_id='123', highway='residential')],
                scope=box(-5, -5, 40, 20), exclusions=unary_union([]), refs=[])


def evidence(tmp_path):
    image = tmp_path / 'paired.png'
    image.write_bytes(b'paired crop bytes')
    sources = {}
    for provider in ['Google', 'Esri']:
        tif = tmp_path / (provider + '.tif')
        tif.write_bytes(provider.encode())
        sources[provider] = dict(raster_path=str(tif), raster_sha256=sha256(tif.read_bytes()).hexdigest(),
                                 raster_crs='EPSG:32629', source_affine=[1, 0, -5, 0, -1, 20, 0, 0, 1],
                                 native_width_height=[45, 25])
    index = tmp_path / 'crops.json'
    index.write_text(json.dumps(dict(crops=[dict(number=1, image=str(image), image_sha256=sha256(image.read_bytes()).hexdigest(),
                                                window_bounds_32629=[-5, -5, 40, 20], sources=sources)])), 'utf8')
    return [dict(crop_index=str(index), crop_number=1)]


def patch(tmp_path, geometry=None):
    return dict(id='NEW-ROAD-EXPLICIT-REVIEW', operation='ADD_CARRIAGEWAY',
                geometry=mapping(geometry if geometry is not None else box(20, 0, 30, 4)),
                osm_reference_ids=['123'], evidence=evidence(tmp_path),
                rationale='Both image sources show this bounded road at the OSM location.',
                uncertainties=['Edges are assistant research interpretation, not surveyed width.'],
                width_surveyed=False, centerline_buffer_used=False)


def roads(result):
    return unary_union([shape(f['geometry']) for f in result['roads']])


def test_osm_located_primary_positive_not_silently_ignored_or_automatically_promoted():
    result = module().review_road_areas(**inputs())
    assert roads(result).equals(box(0, 0, 10, 4))
    assert result['report']['osm_presence_location_used']
    assert result['report']['pending_osm_road_ids'] == ['123']
    assert result['report']['primary_candidate_reviews'][0]['matched_motor_osm_ids'] == ['123']
    assert result['report']['primary_candidate_reviews'][0]['automatic_carriageway_adoption'] is False


def test_explicit_paired_image_review_actually_adds_osm_located_road_geometry(tmp_path):
    data = inputs()
    data['review'] = dict(accepted_research_assumptions=True, patches=[patch(tmp_path)])
    result = module().review_road_areas(**data)
    assert roads(result).covers(Point(25, 2))
    assert roads(result).area == pytest.approx(80)
    assert result['report']['pending_osm_road_ids'] == []
    assert result['report']['new_reviewed_road_area_m2'] == pytest.approx(40)
    assert all(f['properties']['field_verified'] is False for f in result['roads'])
    assert result['roads'][-1]['properties']['road_surface_class'] == 'PROVISIONAL_IMAGE_CARRIAGEWAY_NOT_SURVEYED'


def test_access_corridor_is_retained_as_caution_guard_not_renamed_confirmed_carriageway():
    data = inputs()
    data['legacy_classification'] = 'ACCESS_CORRIDOR_NOT_CARRIAGEWAY'
    result = module().review_road_areas(**data)
    assert roads(result).equals(data['legacy_geometry'])
    assert result['roads'][0]['properties']['road_surface_class'] == 'CAUTION_ROAD_ENVELOPE_NOT_MEASURED'
    assert result['roads'][0]['properties']['carriageway_confirmed'] is False
    assert result['non_carriageway_access_corridors']
    assert result['report']['routing_guard_retained'] is True


def test_classification_distinguishes_plan_carriageways_and_eja_access_corridor():
    review = module()
    assert review.classify_legacy_roads(dict(carriageways=[])) == 'EXPLICIT_IMAGE_CARRIAGEWAY'
    assert review.classify_legacy_roads(dict(layers=dict(roads=[feature('ROAD', box(0, 0, 2, 2), surface_class='STREET_ACCESS_CORRIDOR')]))) == 'ACCESS_CORRIDOR_NOT_CARRIAGEWAY'


def test_model_negative_does_not_remove_legacy_road_under_shadows_or_cars():
    data = inputs()
    data['primary_candidates'] = []
    result = module().review_road_areas(**data)
    assert roads(result).equals(data['legacy_geometry'])
    assert result['report']['model_negative_does_not_erase_legacy'] is True


def test_explicit_road_is_clipped_by_building_static_unknown_exclusion(tmp_path):
    data = inputs()
    data['exclusions'] = box(24, 0, 26, 4)
    data['review'] = dict(accepted_research_assumptions=True, patches=[patch(tmp_path)])
    result = module().review_road_areas(**data)
    assert not roads(result).covers(Point(25, 2))
    assert roads(result).area == pytest.approx(72)


def test_forged_image_hash_cannot_change_road_geometry(tmp_path):
    data = inputs()
    proposal = patch(tmp_path)
    index_path = Path(proposal['evidence'][0]['crop_index'])
    index = json.loads(index_path.read_text())
    Path(index['crops'][0]['sources']['Google']['raster_path']).write_bytes(b'changed')
    data['review'] = dict(accepted_research_assumptions=True, patches=[proposal])
    with pytest.raises(ValueError, match='RESEARCH_EVIDENCE_HASH_MISMATCH'):
        module().review_road_areas(**data)


def test_footway_reference_does_not_justify_motor_carriageway(tmp_path):
    data = inputs()
    data['osm_roads'][0]['properties']['highway'] = 'footway'
    data['review'] = dict(accepted_research_assumptions=True, patches=[patch(tmp_path)])
    with pytest.raises(ValueError, match='MOTOR_OSM_REFERENCE_REQUIRED'):
        module().review_road_areas(**data)


def test_centerline_buffer_is_not_accepted_as_image_boundary_review(tmp_path):
    data = inputs()
    proposal = patch(tmp_path)
    proposal['centerline_buffer_used'] = True
    data['review'] = dict(accepted_research_assumptions=True, patches=[proposal])
    with pytest.raises(ValueError, match='EXPLICIT_IMAGE_BOUNDARY_NOT_CENTERLINE_BUFFER_REQUIRED'):
        module().review_road_areas(**data)


def test_osm_median_relation_uses_explicit_image_review_region_not_invented_lane_width(tmp_path):
    data = inputs()
    proposal = patch(tmp_path, box(20, 4, 30, 6))
    proposal['osm_relationship'] = 'AXIS_IN_MEDIAN_BETWEEN_VISIBLE_CARRIAGEWAYS'
    proposal['reference_review_region'] = mapping(box(19, 0, 31, 7))
    data['review'] = dict(accepted_research_assumptions=True, patches=[proposal])
    result = module().review_road_areas(**data)
    assert roads(result).covers(Point(25, 5))
    assert result['report']['reviewed_patches'][0]['centerline_buffer_used'] is False


def test_missing_legacy_uses_osm_located_image_caution_instead_of_releasing_road_guard():
    data = inputs()
    data['legacy_geometry'] = unary_union([])
    result = module().review_road_areas(**data)
    assert roads(result).covers(Point(25, 2))
    assert result['roads'][0]['properties']['road_surface_class'] == 'CAUTION_ROAD_ENVELOPE_NOT_MEASURED'
    assert result['report']['routing_guard_ready'] is True


def test_no_bounded_road_geometry_is_reported_without_inventing_osm_width():
    data = inputs()
    data['legacy_geometry'] = unary_union([])
    data['primary_candidates'] = []
    result = module().review_road_areas(**data)
    assert roads(result).is_empty
    assert result['report']['no_bounded_road_geometry_evidence'] is True


def test_motor_references_outside_routing_scope_do_not_create_missing_road_guard():
    data = inputs()
    data['legacy_geometry'] = unary_union([])
    data['primary_candidates'] = []
    data['scope'] = box(0, 10, 10, 20)
    result = module().review_road_areas(**data)
    assert result['report']['osm_location_reviews'] == []
    assert result['report']['routing_guard_ready'] is True
    assert result['report']['no_bounded_road_geometry_evidence'] is False
