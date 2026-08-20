import json

from shapely.geometry import LineString, Point, Polygon

from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.network_postprocessor import (
    align_pbos_to_cables,
    align_ptech_to_infrastructure,
    clean_business_features,
    derive_cable_split_review_candidates,
    derive_service_zones,
    ensure_infrastructure_coverage,
    link_boites_to_pole_supports,
    normalize_morocco_identifiers,
    remove_degenerate_network_edges,
    snap_network_topology,
)


def _feature(code, geometry, layer, props=None, instance_id=None):
    return GISFeature(
        handle=f"h-{layer}-{len(str(geometry))}", feature_type=layer,
        standard_code=code, geometry=geometry, layer=layer,
        fixed_props=props or {}, instance_id=instance_id,
    )


def test_ids_snap_and_infrastructure_coverage():
    features = [
        _feature("4103011", Point(0, 0), "Slimbox 24fo", {"TYPE": "SLIMBOX"}, "PB242"),
        _feature("4103011", Point(10, 0), "144C New Closure", {"TYPE": "CLOSURE"}, "BJ01"),
        _feature("4203011", LineString([(1, 0), (9, 0)]), "Micro Cable 144FO", {"CAPACITE": 144}),
    ]
    normalize_morocco_identifiers(features, [], "AGA-ALB")
    stats = snap_network_topology(features, 2.0)
    assert features[0].fixed_props["CODE"] == "PB242"
    assert features[1].fixed_props["CODE"] == "BJ-01"
    assert list(features[2].geometry.coords) == [(0.0, 0.0), (10.0, 0.0)]
    assert stats["remaining_endpoints"] == 0
    assert ensure_infrastructure_coverage(features) == 1
    assert features[-1].standard_code == "4204011"
    assert features[-1].geometry.equals(features[2].geometry)
    assert {feature.layer for feature in clean_business_features(features)} <= {
        "BOITE", "CABLE", "INFRASTRUCTURE"
    }


def test_degenerate_self_loop_is_not_delivered_as_cable():
    valid = _feature(
        "4203011", LineString([(0, 0), (1, 0)]), "CABLE",
        {"ORIGINE": "BPE-X-0001", "EXTREMITE": "PBO-X-0001"},
    )
    collapsed = _feature(
        "4203011", LineString([(2, 2), (2, 2)]), "CABLE",
        {"ORIGINE": "BPE-X-0002", "EXTREMITE": "BPE-X-0002"},
    )
    features = [valid, collapsed]
    assert remove_degenerate_network_edges(features) == 1
    assert features == [valid]


def test_every_pbo_is_projected_onto_and_noded_into_nearest_cable():
    pbo = _feature("4103011", Point(5, 1), "PBO", {"TYPE": "PBO", "CODE": "PBO-X-0001"})
    cable = _feature("4203011", LineString([(0, 0), (10, 0)]), "CABLE", {"CODE": "CBL-1"})
    stats = align_pbos_to_cables([pbo, cable], max_distance=2.0)
    assert stats["moved"] == 1
    assert stats["unresolved"] == []
    assert pbo.geometry.equals(Point(5, 0))
    assert list(cable.geometry.coords) == [(0.0, 0.0), (5.0, 0.0), (10.0, 0.0)]
    assert pbo.fixed_props["TOPOLOGY_STATUS"] == "ON_CABLE"


def test_symbol_boundary_contact_beats_nearer_parallel_cable_center():
    """PB242 regression: INSERT point is nearer 144FO, symbol touches 48FO."""
    wrong = _feature(
        "4203011", LineString([(0, 0.5), (10, 0.5)]), "CABLE",
        {"CODE": "CAB-144", "CAPACITE": 144},
    )
    correct = _feature(
        "4203011", LineString([(4.0, 0), (4.0, 5.0)]), "CABLE",
        {"CODE": "CAB-48", "CAPACITE": 48},
    )
    pbo = _feature(
        "4103011", Point(2.0, 0.6), "BOITE",
        {"TYPE": "PBO", "CODE": "PBO-X-0242", "ORIGINAL_ID": "PB242"},
    )
    pbo.block_attrs_json = json.dumps({"symbol_bounds": [1.8, 0.8, 4.0, 2.8]})
    stats = align_pbos_to_cables([pbo, wrong, correct], max_distance=5.0)
    assert pbo.fixed_props["CONNECTED_CABLE"] == "CAB-48"
    assert pbo.fixed_props["TOPOLOGY_EVIDENCE"] == "SOURCE_SYMBOL_BOUNDARY_CONTACT"
    assert pbo.geometry.equals(Point(4.0, 0.6))
    assert stats["boundary_selected"] == 1


def test_schematic_supported_sibling_keeps_unresolved_point_on_family_branch():
    branch_a = _feature(
        "4203011", LineString([(0, 0), (10, 0)]), "CABLE", {"CODE": "CAB-A"},
    )
    branch_b = _feature(
        "4203011", LineString([(0, 2), (10, 2)]), "CABLE", {"CODE": "CAB-B"},
    )
    branch_a.handle = "branch-a"
    branch_b.handle = "branch-b"
    seed = _feature(
        "4103011", Point(5, 0.8), "BOITE",
        {"TYPE": "PBO", "ORIGINAL_ID": "PB381", "SCHEMATIC_SUPPORTED": True},
    )
    seed.block_attrs_json = json.dumps({"symbol_bounds": [4.5, -0.1, 5.5, 0.2]})
    sibling = _feature(
        "4103011", Point(6, 1.2), "BOITE",
        {"TYPE": "PBO", "ORIGINAL_ID": "PB382", "SCHEMATIC_SUPPORTED": True},
    )
    stats = align_pbos_to_cables([seed, sibling, branch_a, branch_b], max_distance=3.0)
    assert seed.fixed_props["CONNECTED_CABLE"] == "CAB-A"
    assert sibling.fixed_props["CONNECTED_CABLE"] == "CAB-A"
    assert sibling.fixed_props["TOPOLOGY_EVIDENCE"] == "SCHEMATIC_FAMILY_BRANCH"
    assert stats["family_selected"] == 1


def test_indonesia_fat_keeps_local_subtype_code_and_topology_invariant():
    fat = _feature("4103011", Point(5, 1), "FAT DWG", {"TYPE": "FAT"})
    cable = _feature("4203011", LineString([(0, 0), (10, 0)]), "CABLE", {"CODE": "CBL-1"})
    stats = normalize_morocco_identifiers(
        [fat, cable], [], "IDN-GOR", drawing_profile="indonesia",
    )
    assert stats["fat"] == 1
    assert fat.fixed_props["TYPE"] == "FAT"
    assert "CODE" not in fat.fixed_props
    aligned = align_pbos_to_cables([fat, cable], max_distance=2.0)
    assert aligned["moved"] == 1
    assert fat.geometry.equals(Point(5, 0))


def test_fdt_uses_symbol_footprint_and_preserves_multiple_ports():
    fdt = _feature("4103011", Point(1, 1), "FDT", {"TYPE": "FDT"}, "FDT01")
    fdt.block_attrs_json = json.dumps({"symbol_bounds": [0, 0, 2, 2]})
    line_a = _feature("4203011", LineString([(0, 0.5), (-5, 0.5)]), "CABLE", {"CAPACITE": 144})
    line_b = _feature("4203011", LineString([(2, 1.5), (7, 1.5)]), "CABLE", {"CAPACITE": 144})
    features = [fdt, line_a, line_b]
    normalize_morocco_identifiers(features, [], "AGA-ALB")
    stats = snap_network_topology(features, max_distance=8.0)
    assert fdt.geometry.geom_type == "Polygon"
    assert list(line_a.geometry.coords)[0] == (0.0, 0.5)
    assert list(line_b.geometry.coords)[0] == (2.0, 1.5)
    assert stats["preserved_rack_ports"] == 2
    assert stats["anchored_racks"] == 1
    assert fdt.fixed_props["TOPOLOGY_STATUS"] == "ON_CABLE"
    assert fdt.fixed_props["TOPOLOGY_PORT_COUNT"] == 2
    assert fdt.fixed_props["TOPOLOGY_REPAIR"] == "PRESERVE_FOOTPRINT_AND_SOURCE_PORTS"


def test_fdt_anchor_prefers_shared_source_cable_port():
    fdt = _feature("4103011", Point(1, 1), "FDT", {"TYPE": "FDT"}, "FDT01")
    fdt.block_attrs_json = json.dumps({"symbol_bounds": [0, 0, 2, 2]})
    lines = [
        _feature("4203011", LineString([(0.5, 0), (0.5, -5)]), "CABLE"),
        _feature("4203011", LineString([(0.5, 0), (5, -5)]), "CABLE"),
        _feature("4203011", LineString([(2, 1.5), (7, 1.5)]), "CABLE"),
    ]
    features = [fdt, *lines]
    normalize_morocco_identifiers(features, [], "TEST")
    snap_network_topology(features)
    assert fdt.fixed_props["CONNECTED_CABLE_COUNT"] == 3
    assert fdt.fixed_props["TOPOLOGY_PORT_COUNT"] == 2


def test_nested_border_frames_are_not_service_zones():
    outer = CADPrimitive(
        handle="outer", entity_type="LWPOLYLINE", layer="BOEDER",
        geometry=Polygon([(0, 0), (100, 0), (100, 80), (0, 80)]), source_file="x.dxf",
    )
    inner = CADPrimitive(
        handle="inner", entity_type="LWPOLYLINE", layer="BOEDER",
        geometry=Polygon([(5, 5), (95, 5), (95, 75), (5, 75)]), source_file="x.dxf",
    )
    features = []
    stats = derive_service_zones(
        features, [outer, inner], "AGA-ALB", "x.dxf", 26192, minimum_area=1000,
    )
    assert stats["znro"] == 0 and stats["zpm"] == 0
    assert stats["status"] == "not_detected"
    assert stats["rejected_routing_frames"] == 2
    assert features == []


def test_nested_operational_boundaries_become_zpm_and_znro():
    outer = CADPrimitive(
        handle="outer", entity_type="LWPOLYLINE", layer="BOEDER",
        geometry=Polygon([(0, 0), (100, 0), (100, 80), (0, 80)]), source_file="x.dxf",
    )
    inner = CADPrimitive(
        handle="inner", entity_type="LWPOLYLINE", layer="BOEDER",
        geometry=Polygon([(5, 5), (95, 5), (95, 75), (5, 75)]), source_file="x.dxf",
    )
    features = [
        _feature("4103011", Point(20, 20), "BOITE", {"TYPE": "PBO"}),
        _feature("4103011", Point(80, 60), "BOITE", {"TYPE": "PBO"}),
    ]
    review = []
    stats = derive_service_zones(
        features, [outer, inner], "AGA-ALB", "x.dxf", 26192,
        minimum_area=1000, review_features=review,
    )
    zones = {feature.fixed_props["CANDIDATE_TYPE"]: feature for feature in review}
    assert stats["boundary_relation"] == "nested"
    assert zones["ZPM"].geometry.equals(inner.geometry)
    assert zones["ZNRO"].geometry.equals(outer.geometry)
    assert zones["ZPM"].fixed_props["REVIEW_STATUS"] == "PENDING"
    assert all(feature.layer == "ZONE_CANDIDATE" for feature in review)
    assert not any(feature.layer in {"ZPM", "ZNRO"} for feature in features)


def test_boundary_cluster_supports_coincident_template_zones():
    cluster = CADPrimitive(
        handle="cluster", entity_type="LWPOLYLINE", layer="BOUNDARY CLUSTER",
        geometry=Polygon([(0, 0), (100, 0), (100, 80), (0, 80)]),
        source_file="x.dxf", block_attrs={"layout_role": "DETAIL_LAYOUT"},
    )
    features = [
        _feature("4104011", Point(20, 20), "EXISTING POLE"),
        _feature("4103011", Point(80, 60), "FAT", {"TYPE": "FAT"}),
    ]
    review = []
    stats = derive_service_zones(
        features, [cluster], "IDN-GOR", "x.dxf", 3857,
        minimum_area=1000, review_features=review,
    )
    zones = review
    assert stats["boundary_relation"] == "coincident"
    assert {feature.fixed_props["CANDIDATE_TYPE"] for feature in zones} == {"ZPM", "ZNRO"}
    assert all(feature.geometry.equals(cluster.geometry) for feature in zones)


def test_indonesia_unlabelled_ptech_uses_source_type_without_fabricated_identifier():
    pole = _feature("4104011", Point(1, 2), "EXISTING POLE")
    stats = normalize_morocco_identifiers(
        [pole], [], "IDN-GOR", drawing_profile="indonesia",
    )
    assert stats["ptech"] == 1
    assert "CODE" not in pole.fixed_props
    assert pole.fixed_props["DISPLAY_LABEL"] == "Existing Pole"
    assert pole.fixed_props["TYPE"] == "APPUI"
    assert pole.fixed_props["SOURCE_TYPE_LABEL"] == "Existing Pole"
    assert pole.fixed_props["SEMANTIC_STATUS"] == "SOURCE_CONFIRMED_TYPE_ONLY"
    assert pole.fixed_props["LABEL_SOURCE"] == "SOURCE_LAYER_TYPE"
    assert pole.fixed_props["IDENTIFIER_STATUS"] == "SOURCE_NOT_PROVIDED"


def test_unique_coded_pole_is_written_to_boite_code_ptc():
    boite = _feature("4103011", Point(0.2, 0), "FAT", {"TYPE": "FAT"})
    pole = _feature(
        "4104011", Point(0, 0), "EXISTING POLE",
        {"TYPE": "APPUI", "CODE": "POLE-01"},
    )
    stats = link_boites_to_pole_supports([boite, pole], max_distance=1.0)
    assert boite.fixed_props["CODE_PTC"] == "POLE-01"
    assert boite.fixed_props["SUPPORT_LINK_STATUS"] == "SOURCE_CODED_POLE"
    assert stats["linked"] == 1


def test_ambiguous_poles_do_not_create_boite_support_link():
    boite = _feature("4103011", Point(0, 0), "FAT", {"TYPE": "FAT"})
    poles = [
        _feature("4104011", Point(-0.2, 0), "EXISTING POLE", {"TYPE": "APPUI", "CODE": "P-1"}),
        _feature("4104011", Point(0.2, 0), "NEW POLE", {"TYPE": "APPUI", "CODE": "P-2"}),
    ]
    stats = link_boites_to_pole_supports([boite, *poles], max_distance=1.0)
    assert "CODE_PTC" not in boite.fixed_props
    assert boite.fixed_props["SUPPORT_LINK_STATUS"] == "AMBIGUOUS_POLES"
    assert stats["ambiguous"] == 1


def test_uncoded_pole_is_a_review_candidate_not_a_fabricated_link():
    boite = _feature("4103011", Point(0.1, 0), "FAT", {"TYPE": "FAT"})
    pole = _feature("4104011", Point(0, 0), "EXISTING POLE", {"TYPE": "APPUI"})
    pole.handle = "pole-source-handle"
    stats = link_boites_to_pole_supports([boite, pole], max_distance=1.0)
    assert "CODE_PTC" not in boite.fixed_props
    assert boite.fixed_props["SUPPORT_LINK_STATUS"] == "POLE_CODE_MISSING"
    assert boite.fixed_props["SUPPORT_CANDIDATE_HANDLE"] == "pole-source-handle"
    assert stats["uncoded"] == 1


def test_non_pole_ptech_and_existing_code_ptc_are_preserved():
    linked = _feature(
        "4103011", Point(0, 0), "FAT",
        {"TYPE": "FAT", "CODE_PTC": "OPERATOR-PTC-7"},
    )
    unlinked = _feature("4103011", Point(2, 0), "FAT", {"TYPE": "FAT"})
    chamber = _feature(
        "4104011", Point(2, 0), "CHAMBER",
        {"TYPE": "CHAMBRE", "CODE": "CH-1"},
    )
    stats = link_boites_to_pole_supports([linked, unlinked, chamber], max_distance=1.0)
    assert linked.fixed_props["CODE_PTC"] == "OPERATOR-PTC-7"
    assert "CODE_PTC" not in unlinked.fixed_props
    assert stats["preserved"] == 1
    assert stats["unresolved"] == 1


def test_cable_passing_through_boite_creates_review_segments_only():
    cable = _feature(
        "4203011", LineString([(0, 0), (10, 0)]), "CABLE",
        {"CODE": "CAB-01"},
    )
    cable.handle = "cable-handle"
    boite = _feature("4103011", Point(5, 0), "BOITE", {"CODE": "PB-01"})
    boite.handle = "boite-handle"
    original = cable.geometry
    candidates = derive_cable_split_review_candidates(
        [cable, boite], "drawing.dxf", 3857, tolerance=0.05,
    )
    assert len(candidates) == 2
    assert cable.geometry.equals(original)
    assert [round(item.geometry.length, 6) for item in candidates] == [5.0, 5.0]
    assert {item.fixed_props["SEGMENT_INDEX"] for item in candidates} == {1, 2}
    assert all(item.layer == "CABLE_SPLIT_CANDIDATE" for item in candidates)
    assert all(item.fixed_props["REVIEW_STATUS"] == "PENDING" for item in candidates)
    assert all(item.fixed_props["SPLIT_BOITE_HANDLE"] == "boite-handle" for item in candidates)


def test_cable_endpoint_contact_does_not_create_split_candidate():
    cable = _feature("4203011", LineString([(0, 0), (10, 0)]), "CABLE")
    boite = _feature("4103011", Point(0, 0), "BOITE")
    assert derive_cable_split_review_candidates(
        [cable, boite], "drawing.dxf", 3857, tolerance=0.05,
    ) == []


def test_network_snap_keeps_cable_endpoints_off_poles():
    pole = _feature("4104011", Point(0, 0), "EXISTING POLE", {"TYPE": "APPUI", "CODE": "P-1"})
    boite = _feature("4103011", Point(1, 0), "FAT", {"TYPE": "FAT", "CODE": "B-1"})
    far_boite = _feature("4103011", Point(9, 0), "FAT", {"TYPE": "FAT", "CODE": "B-2"})
    cable = _feature("4203011", LineString([(0.1, 0), (9, 0)]), "CABLE")
    snap_network_topology([pole, boite, far_boite, cable], max_distance=2.0)
    assert list(cable.geometry.coords)[0] == (1.0, 0.0)
    assert cable.fixed_props["ORIGINE"] == "B-1"


def test_network_snap_keeps_infrastructure_endpoints_off_boites():
    boite = _feature("4103011", Point(0, 0), "FAT", {"TYPE": "FAT", "CODE": "B-1"})
    pole = _feature("4104011", Point(1, 0), "EXISTING POLE", {"TYPE": "APPUI", "CODE": "P-1"})
    far_pole = _feature("4104011", Point(9, 0), "NEW POLE", {"TYPE": "APPUI", "CODE": "P-2"})
    infra = _feature("4204011", LineString([(0.1, 0), (9, 0)]), "INFRASTRUCTURE")
    snap_network_topology([boite, pole, far_pole, infra], max_distance=2.0)
    assert list(infra.geometry.coords)[0] == (1.0, 0.0)
    assert infra.fixed_props["ORIGINE"] == "P-1"


def test_non_routing_sling_wire_is_not_endpoint_snapped():
    pole = _feature("4104011", Point(0, 0), "EXISTING POLE", {"TYPE": "APPUI", "CODE": "P-1"})
    sling = _feature(
        "4204011", LineString([(0.2, 0), (5, 0)]), "SLING WIRE",
        {"TYPE": "AERIEN", "COMPOSITION": "SLING_WIRE", "TOPOLOGY_ROLE": "NON_ROUTING_SUPPORT"},
    )
    original = sling.geometry
    stats = snap_network_topology([pole, sling], max_distance=2.0)
    assert sling.geometry.equals(original)
    assert "ORIGINE" not in sling.fixed_props and "EXTREMITE" not in sling.fixed_props
    assert stats["skipped_non_routing"] == 1


def test_ptech_small_gap_is_noded_into_infrastructure_without_guessing_large_gap():
    infrastructure = _feature(
        "4204011", LineString([(0, 0), (10, 0)]), "INFRASTRUCTURE", {"CODE": "INF-1"},
    )
    exact = _feature("4104011", Point(2, 0), "EXISTING POLE")
    slight = _feature("4104011", Point(5, 0.6), "NEW POLE 7-3")
    far = _feature("4104011", Point(8, 3), "EXISTING POLE")
    stats = align_ptech_to_infrastructure(
        [infrastructure, exact, slight, far], max_distance=1.0,
    )
    assert stats["moved"] == 1
    assert stats["already_exact"] == 1
    assert stats["unresolved"] == [far.handle]
    assert slight.geometry.equals(Point(5, 0))
    assert list(infrastructure.geometry.coords) == [
        (0.0, 0.0), (2.0, 0.0), (5.0, 0.0), (10.0, 0.0),
    ]
    assert slight.fixed_props["TOPOLOGY_STATUS"] == "ON_INFRASTRUCTURE"


def test_ptech_preserves_explicit_operator_identifier():
    pole = _feature("4104011", Point(1, 2), "CHAMBER")
    pole.fixed_props["ORIGINAL_ID"] = "IAM-CHA-031"
    normalize_morocco_identifiers([pole], [], "AGA-ALB")
    assert pole.fixed_props["CODE"] == "IAM-CHA-031"
    assert pole.fixed_props["DISPLAY_LABEL"] == "IAM-CHA-031"
    assert pole.fixed_props["SEMANTIC_STATUS"] == "SOURCE_CONFIRMED"


def test_explicit_source_service_zone_is_preserved():
    zone = CADPrimitive(
        handle="zapm-1", entity_type="LWPOLYLINE", layer="ZONE_ZAPM",
        geometry=Polygon([(0, 0), (100, 0), (100, 80), (0, 80)]),
        instance_code="ZAPM-OPERATOR-17", source_file="x.dxf",
    )
    features = []
    stats = derive_service_zones(
        features, [zone], "AGA-ALB", "x.dxf", 26192, minimum_area=1000,
    )
    assert stats["zpm"] == 1 and stats["znro"] == 0
    assert features[0].layer == "ZPM"
    assert features[0].fixed_props["SEMANTIC_STATUS"] == "SOURCE_CONFIRMED"
    assert features[0].fixed_props["CODE"] == "ZAPM-OPERATOR-17"


def test_physical_boundary_quadrilateral_becomes_zpm():
    # Four "outline" lines close into the SRO footprint; a stray title square
    # drawn at the origin on the same layer covers no anchor and must not win.
    a, b, c, d = (0, 0), (100, 0), (100, 80), (0, 80)
    boundary_lines = [
        CADPrimitive(handle="f1", entity_type="LINE", layer="outline",
                     geometry=LineString([a, b]), source_file="x.dxf"),
        CADPrimitive(handle="f2", entity_type="LINE", layer="outline",
                     geometry=LineString([b, c]), source_file="x.dxf"),
        CADPrimitive(handle="f3", entity_type="LINE", layer="outline",
                     geometry=LineString([c, d]), source_file="x.dxf"),
        CADPrimitive(handle="f4", entity_type="LINE", layer="outline",
                     geometry=LineString([d, a]), source_file="x.dxf"),
    ]
    stray = [
        CADPrimitive(handle="s1", entity_type="LINE", layer="outline",
                     geometry=LineString([(500, 500), (510, 500)]), source_file="x.dxf"),
        CADPrimitive(handle="s2", entity_type="LINE", layer="outline",
                     geometry=LineString([(510, 500), (510, 510)]), source_file="x.dxf"),
        CADPrimitive(handle="s3", entity_type="LINE", layer="outline",
                     geometry=LineString([(510, 510), (500, 510)]), source_file="x.dxf"),
        CADPrimitive(handle="s4", entity_type="LINE", layer="outline",
                     geometry=LineString([(500, 510), (500, 500)]), source_file="x.dxf"),
    ]
    features = [
        _feature("4103011", Point(20, 20), "BOITE", {"TYPE": "PBO"}),
        _feature("4103011", Point(80, 60), "BOITE", {"TYPE": "PBO"}),
    ]
    review = []
    stats = derive_service_zones(
        features, boundary_lines + stray, "AGA-ALB", "x.dxf", 26192,
        minimum_area=1000, review_features=review, boundary_layer="outline",
    )
    assert stats["zpm"] == 1 and stats["znro"] == 0
    assert stats["physical_boundary"] is True
    assert stats["method"] == "PHYSICAL_BOUNDARY_QUADRILATERAL"
    assert stats["status"] == "source_confirmed"
    zpm = [feature for feature in features if feature.layer == "ZPM"]
    assert len(zpm) == 1
    assert zpm[0].fixed_props["SEMANTIC_STATUS"] == "SOURCE_CONFIRMED"
    assert zpm[0].fixed_props["LABEL_SOURCE"] == "PHYSICAL_BOUNDARY_QUADRILATERAL"
    assert zpm[0].geometry.equals(Polygon([a, b, c, d]))
    # No frame-based review candidates are emitted once the physical boundary wins.
    assert review == []


def test_physical_boundary_without_anchors_falls_back_to_largest_face():
    a, b, c, d = (0, 0), (100, 0), (100, 80), (0, 80)
    boundary_lines = [
        CADPrimitive(handle="f1", entity_type="LINE", layer="outline",
                     geometry=LineString([a, b]), source_file="x.dxf"),
        CADPrimitive(handle="f2", entity_type="LINE", layer="outline",
                     geometry=LineString([b, c]), source_file="x.dxf"),
        CADPrimitive(handle="f3", entity_type="LINE", layer="outline",
                     geometry=LineString([c, d]), source_file="x.dxf"),
        CADPrimitive(handle="f4", entity_type="LINE", layer="outline",
                     geometry=LineString([d, a]), source_file="x.dxf"),
    ]
    stats = derive_service_zones(
        [], boundary_lines, "AGA-ALB", "x.dxf", 26192,
        minimum_area=1000, boundary_layer="outline",
    )
    assert stats["zpm"] == 1 and stats["znro"] == 0
    assert stats["physical_boundary"] is True
