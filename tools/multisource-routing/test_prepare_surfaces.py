"""Synthetic end-to-end tests for the research preparation CLI implementation."""
import importlib.util
import json
import sys
from hashlib import sha256
from pathlib import Path

import pytest
from shapely.geometry import Point, box, mapping, shape
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "project"))
spec = importlib.util.spec_from_file_location("prepare_surfaces", Path(__file__).with_name("prepare_surfaces.py"))
prepare_surfaces = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare_surfaces)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return str(path)


def feature(code, geometry, **properties):
    return {"type": "Feature", "properties": {"CODE": code, **properties}, "geometry": mapping(geometry)}


def fixture(tmp_path):
    old = tmp_path / "old"
    original = {"crs": "EPSG:32629", "layers": {
        "IMB": [{"CODE": "B", "geometry": mapping(Point(3, 3))}],
        "BOITE": [{"CODE": "PBO-B", "TYPE": "PBO", "geometry": mapping(Point(3, 3.5))}],
        "SITE": [{"CODE": "SITE", "geometry": mapping(Point(0.5, 0.5))}],
        "CABLE": [],
    }}
    write(old / "original-records.json", original)
    write(old / "buildings.json", {"B": {"source_pbo_codes": ["PBO-B"], "slots": [], "riser_geometries": []}})
    write(old / "design-surfaces.json", {"crs": "EPSG:32629", "layers": {
        "buildings": [feature("B", box(2, 2, 3.5, 4))],
        "design_scope": [feature("S", box(0, 0, 10, 10))],
    }})
    latest = {"crs": "EPSG:32629", "building_faces": [{"imb_code": "B", "geometry": mapping(box(2, 2, 4, 4))}],
              "carriageways": [mapping(box(0, 0, 10, 3))], "sidewalks_reference": [],
              "hard_roof_obstacles": [mapping(box(2, 2, 4, 4))]}
    request = {"project_id": "TEST", "old_input_directory": str(old),
               "latest_interpretation_file": write(tmp_path / "latest.json", latest),
               "fusion_policy": "STRICT_ALL_ROAD_INTERSECTION",
               "accepted_research_assumptions": True, "output_directory": str(tmp_path / "prepared"),
               "osm_buildings_file": write(tmp_path / "osm-buildings.geojson", {"type": "FeatureCollection", "crs": "EPSG:32629", "features": [feature("OSM-block", box(1, 1, 9, 9))]}),
               "osm_roads_file": write(tmp_path / "osm-roads.geojson", {"type": "FeatureCollection", "crs": "EPSG:32629", "features": [feature("OSM-road", Point(0, 1).buffer(0.01).boundary, highway="residential")]}),
               "sources": []}
    for provider, road in [("Google", box(0, 0, 10, 2)), ("Esri", box(0, 0, 10, 3))]:
        root = tmp_path / provider
        root.mkdir()
        image = root / "image.jpg"
        image.write_bytes(provider.encode())
        metadata = write(root / "metadata.json", {"bounds": [0, 0, 10, 10], "bounds_crs": "EPSG:32629"})
        source = {"provider": provider, "image_path": str(image), "image_metadata": metadata}
        for kind, geometry in [("building", box(2, 2, 4, 4)), ("road", road)]:
            contract = {"crs": "EPSG:32629", "source_image_sha256": sha256(image.read_bytes()).hexdigest(),
                        "source_metadata_sha256": sha256(Path(metadata).read_bytes()).hexdigest(),
                        "model_sha256": "a" * 64, "review_status": "UNREVIEWED",
                        "candidates": [{"candidate_id": kind + "-1", "geometry": mapping(geometry), "properties": {"candidate_class": kind.upper()}}]}
            source[kind + "_contract"] = write(root / (kind + ".json"), contract)
        request["sources"].append(source)
    return request, json.loads((old / "original-records.json").read_text())


def test_preparation_uses_both_models_and_latest_revisions_without_moving_assets(tmp_path):
    request, original = fixture(tmp_path)
    result = prepare_surfaces.prepare(request)
    output = Path(request["output_directory"])
    admission = json.loads((output / "admission.json").read_text())
    assert result["status"] == admission["status"] == "ADMITTED_RESEARCH"
    assert admission["fixed_assets"][0]["geometry"] == original["layers"]["IMB"][0]["geometry"]
    assert admission["design_surfaces"]["layers"]["buildings"][0]["properties"]["CODE"] == "B"
    assert admission["design_surfaces"]["layers"]["buildings"][0]["properties"]["building_kind"] == "RESEARCH_AVOIDANCE_ENVELOPE"
    surfaces = unary_union([shape(f["geometry"]) for f in admission["design_surfaces"]["layers"]["routing_surface_candidates"]])
    assert surfaces.area == pytest.approx(20)
    delta = json.loads((output / "difference_summary.json").read_text())
    assert delta["changed_buildings_vs_old_input"] == ["B"]
    assert (output / "boundary_segments.geojson").is_file()
    assert (output / "source_disagreement.geojson").is_file()
    # Altering only Esri's real road geometry must alter admitted geometry.
    esri = Path(request["sources"][1]["road_contract"])
    data = json.loads(esri.read_text())
    data["candidates"][0]["geometry"] = mapping(box(8, 0, 10, 3))
    write(esri, data)
    request["output_directory"] = str(tmp_path / "changed")
    prepare_surfaces.prepare(request)
    changed = json.loads((Path(request["output_directory"]) / "design-surfaces.json").read_text())
    assert unary_union([shape(f["geometry"]) for f in changed["layers"]["routing_surface_candidates"]]).area == pytest.approx(4)


def test_osm_closed_block_does_not_fill_internal_courtyard_and_conflict_is_excluded(tmp_path):
    request, _ = fixture(tmp_path)
    # A separate image-model building candidate overlaps the agreed road.
    contract = Path(request["sources"][1]["building_contract"])
    data = json.loads(contract.read_text())
    data["candidates"].append({"candidate_id": "building-extra", "geometry": mapping(box(0, 0, 1, 1)), "properties": {}})
    write(contract, data)
    prepare_surfaces.prepare(request)
    output = Path(request["output_directory"])
    surfaces = json.loads((output / "design-surfaces.json").read_text())
    routed = unary_union([shape(f["geometry"]) for f in surfaces["layers"]["routing_surface_candidates"]])
    assert routed.area == pytest.approx(19)
    assert not routed.covers(Point(0.5, 0.5))
    assert shape(surfaces["layers"]["buildings"][0]["geometry"]).area == pytest.approx(4)
    assert json.loads((output / "osm_buildings_reference.geojson").read_text())["features"]
    assert json.loads((output / "unknown_ground.geojson").read_text())["features"]


def test_mismatched_analysis_bytes_are_rejected_before_any_admission(tmp_path):
    request, _ = fixture(tmp_path)
    Path(request["sources"][0]["image_path"]).write_bytes(b"different bytes")
    with pytest.raises(ValueError, match="SOURCE_IMAGE_HASH_MISMATCH"):
        prepare_surfaces.prepare(request)


def test_outside_owner_point_is_retained_as_explicit_uncertain_extension_not_moved(tmp_path):
    request, _ = fixture(tmp_path)
    path = Path(request["old_input_directory"]) / "original-records.json"
    original = json.loads(path.read_text())
    original["layers"]["IMB"][0]["geometry"] = mapping(Point(4.2, 3))
    write(path, original)
    before = path.read_bytes()
    prepare_surfaces.prepare(request)
    output = Path(request["output_directory"])
    record = json.loads((output / "record.json").read_text())
    envelope = record["layers"]["building_ownership_envelopes"][0]
    assert shape(envelope["geometry"]).covers(Point(4.2, 3))
    assert envelope["properties"]["ownership_extension_area_m2"] > 0
    assert path.read_bytes() == before
    assert envelope["properties"]["field_verified"] is False


def test_unapproved_request_and_single_source_cannot_become_multisource_admission(tmp_path):
    request, _ = fixture(tmp_path)
    request["accepted_research_assumptions"] = False
    with pytest.raises(ValueError, match="RESEARCH_ASSUMPTIONS_NOT_ACCEPTED"):
        prepare_surfaces.prepare(request)
    request["accepted_research_assumptions"] = True
    request["sources"] = request["sources"][:1]
    with pytest.raises(ValueError, match="TWO_DISTINCT_IMAGERY_SOURCES_REQUIRED"):
        prepare_surfaces.prepare(request)


def test_explicit_metadata_extent_does_not_require_a_rasterio_runtime(tmp_path):
    # Existing EJA metadata uses x-min,x-max,y-min,y-max. Its pixel dimensions
    # and spacing unambiguously identify that order; do not guess from signs.
    image = tmp_path / "image.jpg"
    image.write_bytes(b"source")
    extent, _ = prepare_surfaces.source_extent({"image_path": str(image)}, {
        "extent_3857": [1000, 1020, 2000, 2030], "pixel_width": 20,
        "pixel_height": 30, "nominal_projected_pixel_spacing_m": 1,
    })
    expected = prepare_surfaces.project(box(1000, 2000, 1020, 2030), "EPSG:3857")
    assert extent.equals_exact(expected, 1e-8)


def test_fixed_point_in_known_roof_hole_is_pending_instead_of_filling_courtyard(tmp_path):
    request, _ = fixture(tmp_path)
    latest_path = Path(request["latest_interpretation_file"])
    latest = json.loads(latest_path.read_text())
    ring = box(1, 1, 6, 6).difference(box(2, 2, 4, 4))
    latest["building_faces"][0]["geometry"] = mapping(ring)
    latest["hard_roof_obstacles"] = [mapping(ring)]
    write(latest_path, latest)
    result = prepare_surfaces.prepare(request)
    assert result["status"] == "BLOCKED"
    prepared = json.loads((Path(request["output_directory"]) / "record.json").read_text())
    envelope = shape(prepared["layers"]["building_ownership_envelopes"][0]["geometry"])
    assert len(envelope.interiors) == 1
    assert not envelope.covers(Point(3, 3))


def test_original_osm_inner_ring_survives_as_reference_not_a_filled_obstacle(tmp_path):
    request, _ = fixture(tmp_path)
    osm = box(0, 0, 10, 10).difference(box(4, 4, 8, 8))
    write(Path(request["osm_buildings_file"]), {"type": "FeatureCollection", "crs": "EPSG:32629",
                                               "features": [feature("OSM-block", osm)]})
    prepare_surfaces.prepare(request)
    reference = json.loads((Path(request["output_directory"]) / "osm_buildings_reference.geojson").read_text())
    assert len(shape(reference["features"][0]["geometry"]).interiors) == 1
    surfaces = json.loads((Path(request["output_directory"]) / "design-surfaces.json").read_text())
    assert shape(surfaces["layers"]["buildings"][0]["geometry"]).area == pytest.approx(4)


def primary_request(tmp_path):
    request, _ = fixture(tmp_path)
    request.pop("fusion_policy")  # The complementary policy is the default.
    request["primary_provider"] = "Esri"
    return request


def test_primary_default_retains_explicit_sidewalk_despite_both_road_model_negatives(tmp_path):
    request = primary_request(tmp_path)
    latest_path = Path(request["latest_interpretation_file"])
    latest = json.loads(latest_path.read_text())
    latest["sidewalks_reference"] = [mapping(box(0, 3, 1, 6))]
    write(latest_path, latest)
    # An unreviewed building response on that explicit sidewalk is a conflict
    # to inspect, not sufficient authority to erase the interpreted ground.
    path = Path(request["sources"][1]["building_contract"])
    source = json.loads(path.read_text())
    source["candidates"].append({"candidate_id": "uncertain-building", "geometry": mapping(box(0, 3, 1, 4)), "properties": {}})
    write(path, source)
    result = prepare_surfaces.prepare(request)
    solver = json.loads((Path(request["output_directory"]) / "design-surfaces.json").read_text())
    ground = unary_union([shape(item["geometry"]) for item in solver["layers"]["routing_surface_candidates"]])
    assert ground.covers(Point(0.5, 5))
    assert ground.covers(Point(0.5, 3.5))
    assert ground.area == pytest.approx(31)  # 30 road + 3 sidewalk - 2 source-owned roof.
    assert result["unknown_ground_area_m2"] == 0
    assert result["primary_provider"] == "Esri"
    assert result["fusion_policy"] == "PRIMARY_WITH_INTERPRETED_GROUND_SUPPORT"


def test_primary_road_response_adds_candidates_without_promoting_old_scope_minus_roof(tmp_path):
    request = primary_request(tmp_path)
    path = Path(request["latest_interpretation_file"])
    latest = json.loads(path.read_text())
    latest["carriageways"] = [mapping(box(0, 0, 10, 1))]
    write(path, latest)
    first = prepare_surfaces.prepare(request)
    assert first["surface_area_m2"] == pytest.approx(28)
    request["primary_provider"] = "Google"
    request["output_directory"] = str(tmp_path / "google-primary")
    second = prepare_surfaces.prepare(request)
    assert second["surface_area_m2"] == pytest.approx(20)
    assert second["surface_area_m2"] < 100  # The old scope has area 100.


def test_explicit_unknown_is_excluded_but_semantic_model_negatives_are_not_unknown(tmp_path):
    request = primary_request(tmp_path)
    path = Path(request["latest_interpretation_file"])
    latest = json.loads(path.read_text())
    latest["sidewalks_reference"] = [mapping(box(0, 3, 1, 6))]
    latest["unknown_ground"] = [feature("UNCONFIRMED", box(0, 4, 1, 5))]
    write(path, latest)
    result = prepare_surfaces.prepare(request)
    assert result["unknown_ground_area_m2"] == pytest.approx(1)
    solver = json.loads((Path(request["output_directory"]) / "design-surfaces.json").read_text())
    ground = unary_union([shape(item["geometry"]) for item in solver["layers"]["routing_surface_candidates"]])
    assert not ground.covers(Point(0.5, 4.5))
    assert ground.covers(Point(0.5, 5.5))


def test_primary_unique_owner_building_support_can_extend_avoidance_but_not_over_explicit_ground(tmp_path):
    request = primary_request(tmp_path)
    path = Path(request["sources"][1]["building_contract"])
    source = json.loads(path.read_text())
    source["candidates"][0]["geometry"] = mapping(box(2, 2, 5, 4))
    write(path, source)
    prepare_surfaces.prepare(request)
    prepared = json.loads((Path(request["output_directory"]) / "record.json").read_text())
    envelope = prepared["layers"]["building_ownership_envelopes"][0]
    assert envelope["properties"]["primary_provider"] == "Esri"
    assert envelope["properties"]["primary_supported_addition_area_m2"] == pytest.approx(1)
    assert shape(envelope["geometry"]).covers(Point(4.5, 3.5))
    assert not shape(envelope["geometry"]).covers(Point(4.5, 2.5))  # Explicit interpreted road is retained.
    assert envelope["properties"]["ground_wall_verified"] is False


COMPLEMENT = "PRIMARY_WITH_INTERPRETED_GROUND_AND_SECONDARY_COMPLEMENT"


def complement_request(tmp_path):
    request = primary_request(tmp_path)
    request["fusion_policy"] = COMPLEMENT
    request["unknown_resolution_policy"] = "DIRECT_NEW_POSITIVE_EVIDENCE"
    path = Path(request["latest_interpretation_file"])
    latest = json.loads(path.read_text())
    latest["carriageways"] = [mapping(box(8, 0, 10, 1))]
    write(path, latest)
    esri = Path(request["sources"][1]["road_contract"])
    contract = json.loads(esri.read_text())
    contract["candidates"][0]["geometry"] = mapping(box(2, 0, 10, 2))
    write(esri, contract)
    from shapely.geometry import LineString
    write(Path(request["osm_roads_file"]), {"type": "FeatureCollection", "crs": "EPSG:32629", "features": [
        feature("OSM-parking-aisle", LineString([(0, 1), (10, 1)]), highway="service", service="parking_aisle")]})
    return request


def test_secondary_complement_adopts_real_mask_faces_with_osm_semantics_and_ground_contact(tmp_path):
    request = complement_request(tmp_path)
    result = prepare_surfaces.prepare(request)
    assert result["surface_area_m2"] == pytest.approx(20)
    prepared = json.loads((Path(request["output_directory"]) / "record.json").read_text())
    parts = prepared["layers"]["routing_surface_candidates"]
    assert {item["properties"]["face_adoption_class"] for item in parts} == {"PRIMARY", "INTERPRETED", "SECONDARY_COMPLEMENT"}
    secondary = [item for item in parts if item["properties"]["face_adoption_class"] == "SECONDARY_COMPLEMENT"]
    assert unary_union([shape(item["geometry"]) for item in secondary]).covers(Point(0.5, 0.5))
    assert all(item["properties"]["centerline_buffer_used"] is False for item in secondary)


def test_secondary_component_without_direct_ground_contact_is_not_bridged(tmp_path):
    request = complement_request(tmp_path)
    path = Path(request["sources"][0]["road_contract"])
    data = json.loads(path.read_text())
    data["candidates"][0]["geometry"] = mapping(box(0, 0, 1, 2))  # A real 1m gap to primary.
    write(path, data)
    result = prepare_surfaces.prepare(request)
    assert result["surface_area_m2"] == pytest.approx(16)
    assert result["secondary_complement_area_m2"] == 0


def test_unknown_reclassification_only_subtracts_direct_positive_intersection(tmp_path):
    request = complement_request(tmp_path)
    path = Path(request["latest_interpretation_file"])
    data = json.loads(path.read_text())
    data["unknown_ground"] = [feature("OLD-UNCLASSIFIED", box(0, 0, 2, 3))]
    write(path, data)
    result = prepare_surfaces.prepare(request)
    assert result["original_unknown_ground_area_m2"] == pytest.approx(6)
    assert result["resolved_unknown_ground_area_m2"] == pytest.approx(4)
    assert result["unknown_ground_area_m2"] == pytest.approx(2)
    output = Path(request["output_directory"])
    assert json.loads((output / "original_unknown_ground.geojson").read_text())["features"]
    resolved = json.loads((output / "resolved_unknown_ground.geojson").read_text())["features"]
    assert unary_union([shape(item["geometry"]) for item in resolved]).area == pytest.approx(4)


def test_primary_addition_is_rejected_when_it_covers_a_foreign_owned_fixed_pbo(tmp_path):
    request = primary_request(tmp_path)
    original_path = Path(request["old_input_directory"]) / "original-records.json"
    original = json.loads(original_path.read_text())
    original["layers"]["IMB"].append({"CODE": "C", "geometry": mapping(Point(8, 8))})
    original["layers"]["BOITE"].append({"CODE": "PBO-C", "TYPE": "PBO", "geometry": mapping(Point(4.5, 3.5))})
    write(original_path, original)
    building_path = Path(request["old_input_directory"]) / "buildings.json"
    buildings = json.loads(building_path.read_text())
    buildings["C"] = {"source_pbo_codes": ["PBO-C"]}
    write(building_path, buildings)
    latest_path = Path(request["latest_interpretation_file"])
    latest = json.loads(latest_path.read_text())
    latest["building_faces"].append({"imb_code": "C", "geometry": mapping(box(7, 7, 9, 9))})
    write(latest_path, latest)
    path = Path(request["sources"][1]["building_contract"])
    source = json.loads(path.read_text())
    source["candidates"][0]["geometry"] = mapping(box(2, 2, 5, 4))
    write(path, source)
    result = prepare_surfaces.prepare(request)
    record = json.loads((Path(request["output_directory"]) / "record.json").read_text())
    b = next(item for item in record["layers"]["building_ownership_envelopes"] if item["properties"]["CODE"] == "B")
    assert b["properties"]["primary_supported_addition_area_m2"] == 0
    assert not shape(b["geometry"]).covers(Point(4.5, 3.5))
    assert any(item["reason"] == "PRIMARY_ADDITION_CONFLICTS_WITH_FOREIGN_FIXED_PBO" for item in result["primary_candidates_without_unique_ownership"])


def test_source_indoor_evidence_never_turns_owner_union_or_private_lines_into_public_ground(tmp_path):
    request = complement_request(tmp_path)
    from shapely.geometry import LineString
    path = Path(request["old_input_directory"]) / "original-records.json"
    original = json.loads(path.read_text())
    original["layers"]["CABLE"] = [{"CODE": "INDOOR", "MODE_POSE": "COLONNE MONTANTE", "CODE_INFRA": "INDOOR-INF",
                                      "ORIGINE": "PBO-B", "EXTREMITE": "PBO-B2", "geometry": mapping(LineString([(3, 3.5), (3, 4)]))}]
    original["layers"]["INFRASTRUCTURE"] = [{"CODE": "INDOOR-INF", "TYPE": "COLONNE MONTANTE",
                                               "geometry": mapping(LineString([(3, 3.5), (3, 4)]))}]
    write(path, original)
    path = Path(request["latest_interpretation_file"])
    latest = json.loads(path.read_text())
    latest["unknown_ground"] = [feature("INDOOR-UNCLASSIFIED", box(2, 2, 4, 4))]
    write(path, latest)
    result = prepare_surfaces.prepare(request)
    assert result["unknown_ground_area_m2"] == pytest.approx(4)
    assert result["resolved_unknown_ground_area_m2"] == 0
    output = Path(request["output_directory"])
    private = json.loads((output / "private_fixed_indoor_evidence.geojson").read_text())["features"]
    assert any(item["properties"]["source_layer"] == "INFRASTRUCTURE" for item in private)
    assert all(item["properties"]["evidence_role"] == "PRIVATE_FIXED_INDOOR_EVIDENCE" for item in private)
    assert all(item["properties"]["public_ground_authorized"] is False for item in private)


def test_anchor_extension_cannot_enclose_an_unowned_foreign_fixed_pbo(tmp_path):
    request = primary_request(tmp_path)
    path = Path(request["old_input_directory"]) / "original-records.json"
    original = json.loads(path.read_text())
    original["layers"]["IMB"][0]["geometry"] = mapping(Point(4.2, 3))
    original["layers"]["BOITE"].append({"CODE": "PBO-UNOWNED", "TYPE": "PBO", "geometry": mapping(Point(4.1, 3))})
    write(path, original)
    result = prepare_surfaces.prepare(request)
    assert result["status"] == "BLOCKED"
    prepared = json.loads((Path(request["output_directory"]) / "record.json").read_text())
    envelope = prepared["layers"]["building_ownership_envelopes"][0]
    assert envelope["properties"]["ownership_extension_area_m2"] == 0
    assert not shape(envelope["geometry"]).covers(Point(4.1, 3))


def test_existing_source_roof_foreign_pbo_conflict_is_reported_without_new_exception(tmp_path):
    request = primary_request(tmp_path)
    path = Path(request["old_input_directory"]) / "original-records.json"
    original = json.loads(path.read_text())
    original["layers"]["BOITE"].append({"CODE": "PBO-UNOWNED", "TYPE": "PBO", "geometry": mapping(Point(3.5, 3.5))})
    write(path, original)
    result = prepare_surfaces.prepare(request)
    assert result["ownership_hard_rule_preflight_status"] == "BLOCKED_SOURCE_OWNERSHIP_CONFLICT"
    assert result["source_base_ownership_conflicts"][0]["source_base_foreign_pbo_hits"]
    solver = json.loads((Path(request["output_directory"]) / "design-surfaces.json").read_text())
    assert solver["routing_policy"].get("fixed_entry_endpoint_exceptions", []) == []


def test_preparation_retains_access_caution_without_mislabeling_it_carriageway(tmp_path):
    request = primary_request(tmp_path)
    path = Path(request['latest_interpretation_file'])
    latest = json.loads(path.read_text())
    latest = dict(crs='EPSG:32629', layers=dict(
        buildings=[feature('B', shape(latest['building_faces'][0]['geometry']))],
        roads=[feature('ACCESS', box(0, 0, 10, 2), surface_class='STREET_ACCESS_CORRIDOR')],
        obstacles_static=[]))
    write(path, latest)
    result = prepare_surfaces.prepare(request)
    solver = json.loads((Path(request['output_directory'])/'design-surfaces.json').read_text('utf8'))
    assert result['status'] == 'ADMITTED_RESEARCH'
    assert solver['layers']['roads'][0]['properties']['road_surface_class'] == 'CAUTION_ROAD_ENVELOPE_NOT_MEASURED'
    assert solver['layers']['non_carriageway_access_corridors']
    assert solver['road_review']['osm_presence_location_used'] is True
    assert (Path(request['output_directory'])/'road_review.json').is_file()


def test_preparation_applies_hash_checked_osm_image_road_addition_to_solver_input(tmp_path):
    request = primary_request(tmp_path)
    from shapely.geometry import LineString
    write(Path(request['osm_roads_file']), dict(type='FeatureCollection', crs='EPSG:32629', features=[
        feature('AXIS', LineString([(.5, 0), (.5, 8)]), osm_id='123', highway='residential')]))
    image = tmp_path/'road-pair.png'
    image.write_bytes(b'reviewed paired road pixels')
    sources = {}
    for provider in ['Google', 'Esri']:
        tif = tmp_path/(provider+'-road.tif')
        tif.write_bytes(provider.encode())
        sources[provider] = dict(raster_path=str(tif), raster_sha256=sha256(tif.read_bytes()).hexdigest(),
                                raster_crs='EPSG:32629', source_affine=[1, 0, 0, 0, -1, 10, 0, 0, 1],
                                native_width_height=[10, 10])
    crop_index = tmp_path/'road-crops.json'
    write(crop_index, dict(crops=[dict(number=1, image=str(image), image_sha256=sha256(image.read_bytes()).hexdigest(),
                                     window_bounds_32629=[0, 0, 10, 10], sources=sources)]))
    request['road_review'] = dict(accepted_research_assumptions=True, patches=[dict(
        id='PAIRED-ROAD-ADDITION', operation='ADD_CARRIAGEWAY', geometry=mapping(box(0, 3, 1, 6)),
        osm_reference_ids=['123'], evidence=[dict(crop_index=str(crop_index), crop_number=1)],
        rationale='Visible bounded road at the authoritative OSM road location.',
        uncertainties=['Not surveyed width.'], width_surveyed=False, centerline_buffer_used=False)])
    prepare_surfaces.prepare(request)
    solver = json.loads((Path(request['output_directory'])/'design-surfaces.json').read_text('utf8'))
    roads = unary_union([shape(f['geometry']) for f in solver['layers']['roads']])
    assert roads.covers(Point(.5, 5))
    assert solver['layers']['roads'][0]['properties']['CODE'] == 'SUPPORTED_INTERPRETED_CARRIAGEWAY'
    assert solver['road_review']['new_reviewed_road_area_m2'] == pytest.approx(3)
    assert all(f['properties']['field_verified'] is False for f in solver['layers']['roads'])
