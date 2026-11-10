import importlib.util
import json
from hashlib import sha256
from pathlib import Path

import pytest
from shapely.geometry import Point, box, mapping, shape
from shapely.ops import unary_union

spec = importlib.util.spec_from_file_location("research_review", Path(__file__).with_name("research_ground_review.py"))
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def feat(code, geom, **properties):
    return {"type": "Feature", "properties": {"CODE": code, **properties}, "geometry": mapping(geom)}


def fixture(tmp_path):
    baseline = tmp_path / "v2"
    baseline.mkdir()
    layers = {"design_scope": [feat("S", box(0, 0, 10, 10))],
              "buildings": [feat("A", box(6, 6, 8, 8), source_pbo_codes=["PBO-A"])],
              "obstacles_static": [], "roads": [feat("ROAD", box(0, 0, 10, 1))],
              "routing_surface_candidates": [feat("BASE", box(0, 0, 10, 2))]}
    policy = {"road_boundary_tolerance_m": 1, "building_boundary_tolerance_m": 0,
              "fixed_entry_endpoint_exceptions": [{"owner": "OLD", "foreign_building": "OLD2", "max_depth_m": 0.151,
                                                   "authorization": "USER_CONFIRMED", "source_pbo_code": "OLD-PBO",
                                                   "target": mapping(Point(20, 20))}]}
    solver = {"crs": "EPSG:32629", "layers": layers, "routing_policy": policy,
              "private_fixed_indoor_evidence": [], "surface_admission_status": "ADMITTED_RESEARCH"}
    fixed = [{"layer": "IMB", "crs": "EPSG:32629", "properties": {"CODE": "A"}, "geometry": mapping(Point(7, 7))},
             {"layer": "BOITE", "crs": "EPSG:32629", "properties": {"CODE": "PBO-A", "TYPE": "PBO"}, "geometry": mapping(Point(7.5, 7))}]
    admission = {"status": "ADMITTED_RESEARCH", "crs": "EPSG:32629", "layers": layers, "fixed_assets": fixed,
                 "unknown_ground": [feat("U", box(0, 2, 10, 10))], "design_surfaces": solver}
    write(baseline / "design-surfaces.json", solver)
    write(baseline / "admission.json", admission)
    image = tmp_path / "crop.png"
    image.write_bytes(b"synthetic crop bytes")
    tif = tmp_path / "source.tif"
    tif.write_bytes(b"synthetic georeferenced source bytes")
    evidence = {"number": 1, "image": str(image), "image_sha256": sha256(image.read_bytes()).hexdigest(),
                "window_bounds_32629": [0, 0, 10, 10], "sources": {
                    provider: {"raster_path": str(tif), "raster_sha256": sha256(tif.read_bytes()).hexdigest(),
                               "raster_crs": "EPSG:32629", "source_affine": [1, 0, 0, 0, -1, 10, 0, 0, 1]}
                    for provider in ("Google", "Esri")}}
    index = tmp_path / "crops.json"
    write(index, {"crops": [evidence]})
    request = {"project_id": "SYNTHETIC", "baseline_directory": str(baseline), "output_directory": str(tmp_path / "v3"),
               "accepted_research_assumptions": True, "ground_hypotheses": [], "owner_patches": []}
    return request, [{"crop_index": str(index), "crop_number": 1}]


def ground(evidence, geometry=None):
    return {"id": "SIDEWALK-RESEARCH", "kind": "SIDEWALK_HYPOTHESIS", "geometry": mapping(geometry or box(0, 2, 7, 9)),
            "evidence": evidence, "rationale": "Synthetic assistant visual research interpretation, not a measurement.",
            "uncertainties": ["Wall-foot location not measured."]}


def test_ground_patch_preserves_road_policy_fixed_points_and_exact_unknown_partition(tmp_path):
    request, evidence = fixture(tmp_path)
    request["ground_hypotheses"] = [ground(evidence)]
    baseline = Path(request["baseline_directory"])
    before = {path.name: path.read_bytes() for path in baseline.iterdir()}
    result = review.apply_review(request)
    output = Path(request["output_directory"])
    old = json.loads(before["design-surfaces.json"])
    solver = json.loads((output / "design-surfaces.json").read_text(encoding="utf-8"))
    admission = json.loads((output / "admission.json").read_text(encoding="utf-8"))
    assert solver["routing_policy"] == old["routing_policy"]
    assert solver["layers"]["roads"] == old["layers"]["roads"]
    assert admission["fixed_assets"] == json.loads(before["admission.json"])["fixed_assets"]
    assert {path.name: path.read_bytes() for path in baseline.iterdir()} == before
    assert result["public_building_intrusion_area_m2"] == 0
    assert result["resolved_unknown_area_m2"] == pytest.approx(47)  # 7*7 minus 1*2 roof overlap.
    assert result["unresolved_unknown_area_m2"] == pytest.approx(33)
    assert result["unknown_partition_verified"] is True
    assert result["requires_review"] is True
    assert result["HUMAN_REVIEWED"] is False
    assert result["field_verified"] is False


def test_ledger_contains_reversible_geometry_and_real_pixel_world_evidence(tmp_path):
    request, evidence = fixture(tmp_path)
    request["ground_hypotheses"] = [ground(evidence, box(0, 2, 4, 4))]
    review.apply_review(request)
    ledger = json.loads((Path(request["output_directory"]) / "patch_ledger.json").read_text(encoding="utf-8"))
    entry = ledger["patches"][0]
    assert entry["origin"] == "ASSISTANT_VISUAL_RESEARCH_THIS_SESSION"
    assert entry["requires_review"] is True and entry["HUMAN_REVIEWED"] is False
    assert shape(entry["requested_world_geometry"]).area == 8
    assert shape(entry["accepted_world_geometry"]).area == 8
    for source in entry["evidence"][0]["sources"].values():
        assert shape(source["source_pixel_geometry"]).bounds == pytest.approx((0, 6, 4, 8))
        assert source["raster_sha256"]


def test_research_geometry_outside_actual_reviewed_crops_is_rejected(tmp_path):
    request, evidence = fixture(tmp_path)
    request["ground_hypotheses"] = [ground(evidence, box(9, 9, 12, 12))]
    with pytest.raises(ValueError, match="OUTSIDE_REVIEW_CROPS"):
        review.apply_review(request)


def test_width_is_measured_from_patch_cross_sections_and_stays_a_research_upper_bound(tmp_path):
    request, evidence = fixture(tmp_path)
    from shapely.geometry import LineString
    hypothesis = ground(evidence, box(0, 2, 4, 5))
    hypothesis.update(width_upper_bound_m=3, width_cross_sections=[mapping(LineString([(x, 0), (x, 8)])) for x in [1, 2, 3]])
    request["ground_hypotheses"] = [hypothesis]
    review.apply_review(request)
    ledger = json.loads((Path(request["output_directory"]) / "patch_ledger.json").read_text(encoding="utf-8"))
    assert ledger["patches"][0]["geometric_width_interval_m"] == [3, 3]
    assert ledger["patches"][0]["width_is_field_measurement"] is False
    hypothesis["width_upper_bound_m"] = 2
    with pytest.raises(ValueError, match="GEOMETRIC_WIDTH_EXCEEDS_RESEARCH_CAP"):
        review.apply_review(request)


def owner_fixture(tmp_path):
    request, evidence = fixture(tmp_path)
    baseline = Path(request["baseline_directory"])
    admission = json.loads((baseline / "admission.json").read_text(encoding="utf-8"))
    solver = json.loads((baseline / "design-surfaces.json").read_text(encoding="utf-8"))
    owners = [feat("A", box(0, 2, 5.5, 8), source_pbo_codes=["PBO-A"]), feat("B", box(5, 2, 9, 8), source_pbo_codes=["PBO-B"])]
    fixed = [{"layer": "IMB", "crs": "EPSG:32629", "properties": {"CODE": code}, "geometry": mapping(point)}
             for code, point in [("A", Point(3, 5)), ("B", Point(7, 5))]]
    fixed += [{"layer": "BOITE", "crs": "EPSG:32629", "properties": {"CODE": code, "TYPE": "PBO"}, "geometry": mapping(point)}
              for code, point in [("PBO-A", Point(5.2, 5)), ("PBO-B", Point(7.2, 5))]]
    admission["fixed_assets"] = fixed
    admission["layers"]["buildings"] = owners
    solver["layers"]["buildings"] = owners
    admission["design_surfaces"] = solver
    write(baseline / "admission.json", admission)
    write(baseline / "design-surfaces.json", solver)
    return request, evidence


def test_shared_boundary_patch_preserves_union_and_resolves_source_ownership_without_moving_points(tmp_path):
    request, evidence = owner_fixture(tmp_path)
    request["owner_patches"] = [{"id": "JOINT-WALL-RESEARCH", "donor": "B", "recipient": "A", "transfer_geometry": mapping(box(5, 2, 5.7, 8)),
                                "evidence": evidence, "rationale": "Synthetic visual seam plus source indoor ownership.", "uncertainties": ["Not a measured wall-foot."]}]
    result = review.apply_review(request)
    output = Path(request["output_directory"])
    solver = json.loads((output / "design-surfaces.json").read_text(encoding="utf-8"))
    owners = {f["properties"]["CODE"]: shape(f["geometry"]) for f in solver["layers"]["buildings"]}
    assert owners["A"].covers(Point(5.2, 5)) and not owners["B"].covers(Point(5.2, 5))
    assert unary_union(list(owners.values())).area == pytest.approx(54)
    assert result["new_foreign_fixed_asset_intrusions"] == []
    assert result["owner_union_symmetric_difference_area_m2"] == 0
    ledger = json.loads((output / "patch_ledger.json").read_text(encoding="utf-8"))
    assert ledger["patches"][0]["old_owner_geometries"]
    assert ledger["patches"][0]["new_owner_geometries"]


def test_owner_patch_that_covers_foreign_fixed_terminal_is_not_applied(tmp_path):
    request, evidence = owner_fixture(tmp_path)
    request["owner_patches"] = [{"id": "UNSAFE", "donor": "B", "recipient": "A", "transfer_geometry": mapping(box(5, 2, 7.5, 8)),
                                "evidence": evidence, "rationale": "Synthetic unsafe patch.", "uncertainties": ["Ownership conflict."]}]
    result = review.apply_review(request)
    ledger = json.loads((Path(request["output_directory"]) / "patch_ledger.json").read_text(encoding="utf-8"))
    assert ledger["patches"][0]["status"] == "REJECTED_FOREIGN_FIXED_ASSET_INTRUSION"
    assert result["rejected_owner_patch_ids"] == ["UNSAFE"]
    solver = json.loads((Path(request["output_directory"]) / "design-surfaces.json").read_text(encoding="utf-8"))
    owners = {f["properties"]["CODE"]: shape(f["geometry"]) for f in solver["layers"]["buildings"]}
    assert owners["B"].covers(Point(5.2, 5))


def test_preexisting_unassigned_bpe_overlap_is_review_evidence_not_invented_foreign_ownership(tmp_path):
    request, evidence = fixture(tmp_path)
    path = Path(request["baseline_directory"]) / "admission.json"
    admission = json.loads(path.read_text(encoding="utf-8"))
    admission["fixed_assets"].append({"layer": "BOITE", "crs": "EPSG:32629", "properties": {"CODE": "BPE-UNMAPPED", "TYPE": "BPE"},
                                       "geometry": mapping(Point(7, 7.5))})
    write(path, admission)
    request["ground_hypotheses"] = [ground(evidence, box(0, 2, 4, 4))]
    result = review.apply_review(request)
    assert result["remaining_unauthorized_ownership_conflicts"] == []
    assert result["preexisting_unassigned_fixed_asset_overlap_review"][0]["source_fixed_code"] == "BPE-UNMAPPED"


def scope_request(tmp_path):
    request, evidence = fixture(tmp_path)
    index_path = Path(evidence[0]["crop_index"])
    index = json.loads(index_path.read_text(encoding="utf-8"))
    for item in index["crops"][0]["sources"].values():
        item["native_width_height"] = [10, 10]
    write(index_path, index)
    baseline = Path(request["baseline_directory"])
    for name in ("admission.json", "design-surfaces.json"):
        doc = json.loads((baseline / name).read_text(encoding="utf-8"))
        doc["layers"]["design_scope"] = [feat("OLD", box(0, 0, 5, 10))]
        write(baseline / name, doc)
    admin = tmp_path / "original.json"
    write(admin, {"crs": "EPSG:32629", "layers": {"ZNRO": [feat("PARENT", box(1, 1, 3, 3))], "ZPM": []}})
    request["scope_patches"] = [{"id": "VISIBLE-RESEARCH-AOI", "geometry": mapping(box(4, 2, 9, 5)),
        "authorization": "USER_ACCEPTED_RESEARCH_ASSUMPTION", "administrative_boundaries_unchanged": True,
        "coverage_mode": "COMMON_EVIDENCE_TIFF_AFFINE_FOOTPRINT", "evidence": evidence,
        "administrative_boundary_source_refs": [{"provider": "IMMUTABLE_SOURCE_RECORDS", "path": str(admin), "sha256": sha256(admin.read_bytes()).hexdigest()}],
        "rationale": "Synthetic explicitly visible ground AOI, not an administrative zone.", "uncertainties": ["Research only."]}]
    request["ground_hypotheses"] = [ground(evidence, box(4, 2, 9, 5))]
    return request, evidence, admin


def test_scope_extension_replays_before_ground_with_exact_delta_and_no_admin_or_fixed_change(tmp_path):
    request, _, admin = scope_request(tmp_path)
    admin_bytes = admin.read_bytes()
    result = review.apply_review(request)
    output = Path(request["output_directory"])
    solver = json.loads((output / "design-surfaces.json").read_text(encoding="utf-8"))
    scope = unary_union([shape(f["geometry"]) for f in solver["layers"]["design_scope"]])
    assert scope.area == 62  # 50 original + 4*3 new, inside exact 10x10 TIFF coverage.
    assert result["routing_research_scope_added_area_m2"] == 12
    assert solver["routing_policy"]["road_boundary_tolerance_m"] == 1
    assert admin.read_bytes() == admin_bytes
    ledger = json.loads((output / "scope_patch_ledger.json").read_text(encoding="utf-8"))
    assert shape(ledger["added_research_scope_geometry"]).area == 12
    assert ledger["original_ZNRO_ZPM_unchanged"] is True
    assert ledger["field_verified"] is False and ledger["HUMAN_REVIEWED"] is False
    assert ledger["requires_review"] is True
    assert solver["research_assumptions"]["assumptions"][0]["id"] == "VISIBLE-RESEARCH-AOI"


def test_scope_patch_requires_separate_authorization_and_actual_per_file_tiff_coverage(tmp_path):
    request, _, _ = scope_request(tmp_path)
    request["scope_patches"][0]["authorization"] = "ROLE_ONLY"
    with pytest.raises(ValueError, match="SCOPE_RESEARCH_AUTHORIZATION_REQUIRED"):
        review.apply_review(request)
    request["scope_patches"][0]["authorization"] = "USER_ACCEPTED_RESEARCH_ASSUMPTION"
    # Review crop still covers this geometry, but Esri true affine footprint does not.
    index = Path(request["scope_patches"][0]["evidence"][0]["crop_index"])
    data = json.loads(index.read_text(encoding="utf-8"))
    data["crops"][0]["sources"]["Esri"]["native_width_height"] = [7, 10]
    write(index, data)
    with pytest.raises(ValueError, match="SCOPE_PATCH_OUTSIDE_COMMON_SOURCE_COVERAGE"):
        review.apply_review(request)


def test_source_shared_core_registry_preserves_groups_without_making_ground_or_width(tmp_path):
    request, _ = fixture(tmp_path)
    refs_path = tmp_path / "source-roofs.json"
    source = [feat("L", box(0, 3, 3, 7)), feat("R", box(3, 3, 6, 7))]
    write(refs_path, source)
    request["shared_boundary_registry"] = {"authorization": "USER_CONFIRMED_SHARED_BOUNDARY_ENTRY", "crs": "EPSG:32629",
        "groups": [{"id": "G1", "members": ["L", "R"]}], "maximum_shared_boundary_entries_per_group": 2,
        "source_buildings": source, "source_refs": [{"provider": "IMMUTABLE_SOURCE_OWNERSHIP", "path": str(refs_path), "sha256": sha256(refs_path.read_bytes()).hexdigest()}]}
    review.apply_review(request)
    solver = json.loads((Path(request["output_directory"]) / "design-surfaces.json").read_text(encoding="utf-8"))
    core = solver["layers"]["shared_boundary_corridors"]
    assert len(core) == 1
    assert shape(core[0]["geometry"]).length == 4
    assert core[0]["properties"]["owners"] == ["L", "R"]
    assert core[0]["properties"]["width_m"] is None
    assert core[0]["properties"]["endpoint_extension_m"] == 0
    assert sorted(core[0]["properties"]["endpoint_public_gaps_m"]) == [1, 5]
    assert len(solver["layers"]["shared_boundary_source_roofs"]) == 2
    assert unary_union([shape(f["geometry"]) for f in solver["layers"]["routing_surface_candidates"]]).area == 20
    assert solver["source_authorized_shared_boundary_registry"]["automatically_admitted_by_registry"] is False
    manifest = json.loads((Path(request["output_directory"]) / "review_assets_manifest.json").read_text(encoding="utf-8"))
    assert any(f["path"] == str(refs_path) and f["sha256"] for f in manifest["files"])


def test_scope_coverage_uses_each_files_crs_and_affine(tmp_path):
    from pyproj import Transformer
    request, evidence, _ = scope_request(tmp_path)
    path = Path(evidence[0]["crop_index"])
    doc = json.loads(path.read_text(encoding="utf-8"))
    left, bottom, right, top = Transformer.from_crs(32629, 3857, always_xy=True).transform_bounds(0, 0, 10, 10)
    source = doc["crops"][0]["sources"]["Esri"]
    source.update(raster_crs="EPSG:3857", source_affine=[(right-left)/10, 0, left, 0, -(top-bottom)/10, top, 0, 0, 1])
    write(path, doc)
    records = review.evidence_for(request["scope_patches"][0], box(4, 2, 9, 5), {})
    coverage = review.common_evidence_coverage(records)
    assert coverage.area == pytest.approx(100, abs=.001)
    assert coverage.covers(box(1, 1, 9, 9))


def test_shared_registry_refuses_unbacked_source_roof_and_quota_relaxation(tmp_path):
    request, _ = fixture(tmp_path)
    path = tmp_path / "roofs.json"
    source = [feat("L", box(0, 3, 3, 7)), feat("R", box(3, 3, 6, 7))]
    write(path, source)
    spec = {"authorization": "USER_CONFIRMED_SHARED_BOUNDARY_ENTRY", "crs": "EPSG:32629", "groups": [{"id": "G1", "members": ["L", "R"]}],
        "maximum_shared_boundary_entries_per_group": 3, "source_buildings": source,
        "source_refs": [{"provider": "SOURCE", "path": str(path), "sha256": sha256(path.read_bytes()).hexdigest()}]}
    request["shared_boundary_registry"] = spec
    with pytest.raises(ValueError, match="MAXIMUM_TWO_SOURCE_SHARED_ENTRIES_PER_GROUP"):
        review.apply_review(request)
    spec["maximum_shared_boundary_entries_per_group"] = 2
    spec["source_buildings"] = [feat("L", box(0, 3, 3, 7)), feat("R", box(3, 3, 8, 7))]
    with pytest.raises(ValueError, match="SOURCE_SHARED_ROOF_NOT_SUPPORTED"):
        review.apply_review(request)


def test_shared_registry_cannot_change_members_from_hashed_user_group_source(tmp_path):
    request, _ = fixture(tmp_path)
    path = tmp_path / "roofs.json"
    source = [feat("L", box(0, 3, 3, 7)), feat("R", box(3, 3, 6, 7))]
    write(path, source)
    groups = tmp_path / "confirmed-groups.json"
    write(groups, {"groups": [{"id": "G1", "members": ["L"]}]})
    request["shared_boundary_registry"] = {"authorization": "USER_CONFIRMED_SHARED_BOUNDARY_ENTRY", "crs": "EPSG:32629",
        "groups": [{"id": "G1", "members": ["L", "R"]}], "maximum_shared_boundary_entries_per_group": 2, "source_buildings": source,
        "source_refs": [{"provider": "SOURCE", "path": str(p), "sha256": sha256(p.read_bytes()).hexdigest()} for p in (path, groups)]}
    with pytest.raises(ValueError, match="SOURCE_SHARED_GROUP_MEMBERSHIP_MISMATCH"):
        review.apply_review(request)
