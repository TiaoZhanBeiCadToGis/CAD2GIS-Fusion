import json

from shapely.geometry import LineString, Point, Polygon

import cad2gis.network_postprocessor as network_postprocessor
from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.network_postprocessor import (
    align_pbos_to_cables,
    align_ptech_to_infrastructure,
    clean_business_features,
    derive_cable_split_review_candidates,
    derive_building_service_imbs,
    derive_immeubles_from_annotations,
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
    assert ensure_infrastructure_coverage(
        features,
        confirmed_encasement=True,
        confirmation_source="AGA_CONFIRMED_ENCASEMENT_20260822",
    ) == 1
    assert features[-1].standard_code == "4204011"
    assert features[-1].geometry.equals(features[2].geometry)
    assert features[-1].fixed_props.get("TYPE") in (None, "")
    assert features[-1].fixed_props["SEMANTIC_STATUS"] == "DERIVED_CONFIRMED_ENCASEMENT"
    assert features[-1].fixed_props["ENCLOSURE_EVIDENCE"] == "AGA_CONFIRMED_ENCASEMENT_20260822"
    assert json.loads(features[-1].fixed_props["SOURCE_CABLE_HANDLES"])
    assert {feature.layer for feature in clean_business_features(features)} <= {
        "BOITE", "CABLE", "INFRASTRUCTURE"
    }


def test_infrastructure_is_not_derived_without_drawing_level_confirmation():
    cable = _feature(
        "4203011", LineString([(0, 0), (10, 0)]), "CABLE",
        {"CODE": "CDI-AGA-ALB-TR2-0001"},
    )
    features = [cable]
    assert ensure_infrastructure_coverage(features) == 0
    assert features == [cable]


def test_confirmed_contiguous_cables_form_a_continuous_carrier_segment():
    features = [
        _feature("4203011", LineString([(0, 0), (5, 0)]), "CABLE", {}, "C1"),
        _feature("4203011", LineString([(5, 0), (10, 0)]), "CABLE", {}, "C2"),
    ]
    assert ensure_infrastructure_coverage(
        features, confirmed_encasement=True, confirmation_source="AGA_CONFIRMED_ENCASEMENT_20260822",
    ) == 1
    infra = next(item for item in features if item.standard_code == "4204011")
    assert infra.geometry.equals(LineString([(0, 0), (5, 0), (10, 0)]))
    assert json.loads(infra.fixed_props["SOURCE_CABLE_HANDLES"]) == [features[0].handle, features[1].handle]


def test_wgs84_carrier_provenance_does_not_capture_nearby_parallel_cable():
    first = _feature("4203011", LineString([(0, 0), (1e-5, 0)]), "CABLE")
    second = _feature("4203011", LineString([(0, 1e-6), (1e-5, 1e-6)]), "CABLE")
    first.handle, second.handle = "C-WGS-A", "C-WGS-B"
    first.source_crs = second.source_crs = 4326
    features = [first, second]

    assert ensure_infrastructure_coverage(
        features, confirmed_encasement=True,
        confirmation_source="AGA_CONFIRMED_ENCASEMENT_20260822",
    ) == 2
    sources = {
        tuple(json.loads(item.fixed_props["SOURCE_CABLE_HANDLES"]))
        for item in features if item.standard_code == "4204011"
    }
    assert sources == {("C-WGS-A",), ("C-WGS-B",)}


def test_imm_text_point_is_never_used_as_formal_imb_geometry():
    cable = _feature(
        "4203011", LineString([(0, 0), (10, 0)]), "CABLE",
        {"CODE": "CDR-AGA-ALB-TR2-0001"},
    )
    annotation = CADPrimitive(
        handle="TXT-IMM-01", entity_type="TEXT", layer="TEXT",
        geometry=Point(10, 2), text_content="Imm 01", source_file="aga.dxf",
    )
    features = [cable]
    review = []
    stats = derive_immeubles_from_annotations(
        features, [annotation], "aga.dxf", 26192,
        review_features=review, endpoint_max_distance=3.0,
    )
    assert stats["added"] == 1
    imb = next(item for item in features if item.standard_code == "4101011")
    assert imb.geometry.equals(Point(10, 0))
    assert not imb.geometry.equals(annotation.geometry)
    assert imb.fixed_props["TEXT_X"] == 10.0
    assert imb.fixed_props["TEXT_Y"] == 2.0
    assert imb.fixed_props["ACCESS_EVIDENCE"] == "UNIQUE_CABLE_ENDPOINT"


def test_ambiguous_imm_connection_is_review_only():
    cables = [
        _feature("4203011", LineString([(0, 0), (10, 0)]), "CABLE", {"CODE": "C1"}),
        _feature("4203011", LineString([(0, 1), (10, 1)]), "CABLE", {"CODE": "C2"}),
    ]
    annotation = CADPrimitive(
        handle="TXT-IMM-02", entity_type="TEXT", layer="TEXT",
        geometry=Point(10, 0.5), text_content="Imm 02", source_file="aga.dxf",
    )
    review = []
    stats = derive_immeubles_from_annotations(
        cables, [annotation], "aga.dxf", 26192,
        review_features=review, endpoint_max_distance=2.0,
    )
    assert stats["added"] == 0
    assert stats["review"] == 1
    assert not any(item.standard_code == "4101011" for item in cables)
    assert review[0].fixed_props["REVIEW_REASON"] == "AMBIGUOUS_OR_MISSING_ACCESS_EVIDENCE"


def test_building_face_selects_the_last_in_face_boite_not_the_imm_text_point():
    boundary = [
        CADPrimitive(f"B-{i}", "LINE", "outline", geometry)
        for i, geometry in enumerate([
            LineString([(0, 0), (10, 0)]),
            LineString([(10, 0), (10, 10)]),
            LineString([(10, 10), (0, 10)]),
            LineString([(0, 10), (0, 0)]),
            LineString([(20, 20), (21, 20)]),
        ])
    ]
    annotation = CADPrimitive(
        handle="TXT-IMM-01", entity_type="TEXT", layer="TEXT",
        geometry=Point(5, 8), text_content="Imm 01", source_file="aga.dxf",
    )
    upstream = _feature(
        "4103011", Point(3, 5), "BOITE",
        {"TYPE": "PBO", "CODE": "PB111", "SOURCE_HANDLE": "PB111"},
    )
    terminal = _feature(
        "4103011", Point(8, 5), "BOITE",
        {"TYPE": "PBO", "CODE": "PB112", "SOURCE_HANDLE": "PB112"},
    )
    downstream_bpe = _feature(
        "4103011", Point(8.8, 5), "BOITE",
        {"TYPE": "BPE", "CODE": "BJ01", "SOURCE_HANDLE": "BJ01"},
    )
    cable = _feature("4203011", LineString([(-2, 5), (9, 5)]), "CABLE")
    cable.handle = "DROP-01"
    features = [upstream, terminal, downstream_bpe, cable]
    review = []

    stats = derive_building_service_imbs(
        features, [annotation], boundary, "aga.dxf", 26192,
        review_features=review, boundary_layers=["outline"],
        boundary_precision_grid=0.0, boite_route_tolerance=0.01,
        terminal_margin=0.5,
    )

    assert stats["added"] == 1
    assert not review
    imb = next(item for item in features if item.standard_code == "4101011")
    assert imb.geometry.equals(terminal.geometry)
    assert not imb.geometry.equals(annotation.geometry)
    assert imb.fixed_props["SERVICE_BOITE_SOURCE_HANDLE"] == "PB112"
    assert imb.fixed_props["ACCESS_CABLE_HANDLE"] == "DROP-01"
    assert imb.fixed_props["ACCESS_EVIDENCE"] == "BUILDING_FACE_LAST_BOITE"
    assert "POLYGON" in imb.fixed_props["BUILDING_FOOTPRINT_WKT"]
    assert json.loads(imb.fixed_props["BUILDING_BOUNDARY_HANDLES"]) == [
        "B-0", "B-1", "B-2", "B-3",
    ]
    assert stats["accepted_assignments"] == [{
        "imm": "Imm 01",
        "label_source_handle": "TXT-IMM-01",
        "face_index": 0,
        "service_boite_source_handle": "PB112",
        "access_cable_handle": "DROP-01",
        "terminal_order_evidence": "LOCAL_ROUTE_FROM_BUILDING_BOUNDARY",
        "review_status": "CANDIDATE_PENDING_HUMAN_VERIFICATION",
    }]


def test_building_face_with_two_imm_labels_is_review_only():
    boundary = [CADPrimitive(
        "B", "LWPOLYLINE", "outline",
        Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]).boundary,
    )]
    annotations = [
        CADPrimitive("T8", "TEXT", "TEXT", Point(3, 5), text_content="Imm 08"),
        CADPrimitive("T9", "TEXT", "TEXT", Point(7, 5), text_content="Imm 09"),
    ]
    features = [
        _feature("4103011", Point(8, 5), "BOITE", {"TYPE": "PBO", "CODE": "PB252"}),
        _feature("4203011", LineString([(-1, 5), (9, 5)]), "CABLE"),
    ]
    review = []

    stats = derive_building_service_imbs(
        features, annotations, boundary, "aga.dxf", 26192,
        review_features=review, boundary_layers=["outline"],
        boundary_precision_grid=0.0,
    )

    assert stats["added"] == 0
    assert stats["review"] == 2
    assert not any(item.standard_code == "4101011" for item in features)
    assert {item.fixed_props["CANDIDATE_ID"] for item in review} == {"IMM-08", "IMM-09"}
    assert {item.fixed_props["REVIEW_REASON"] for item in review} == {"MULTIPLE_IMM_LABELS_IN_BUILDING_FACE"}


def test_boundary_anchored_imm_label_remains_review_when_face_is_ambiguous():
    """One-to-one elimination must not promote shared-wall evidence to truth."""
    boundary = [
        CADPrimitive(f"B-{i}", "LINE", "outline", geometry)
        for i, geometry in enumerate([
            LineString([(0, 0), (20, 0)]),
            LineString([(20, 0), (20, 10)]),
            LineString([(20, 10), (0, 10)]),
            LineString([(0, 10), (0, 0)]),
            LineString([(10, 0), (10, 10)]),
        ])
    ]
    annotations = [
        CADPrimitive("T-LEFT", "TEXT", "TEXT", Point(5, 8), text_content="Imm 09"),
        CADPrimitive("T-RIGHT", "TEXT", "TEXT", Point(9.98, 5), text_content="Imm 08"),
    ]
    left_pbo = _feature(
        "4103011", Point(8, 4), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "LEFT-PBO"},
    )
    right_pbo = _feature(
        "4103011", Point(15, 4), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "RIGHT-PBO"},
    )
    left_cable = _feature("4203011", LineString([(-2, 4), (8, 4)]), "CABLE")
    left_cable.handle = "LEFT-ROUTE"
    right_cable = _feature("4203011", LineString([(15, 4), (22, 4)]), "CABLE")
    right_cable.handle = "RIGHT-ROUTE"
    features = [left_pbo, right_pbo, left_cable, right_cable]
    review = []

    stats = derive_building_service_imbs(
        features, annotations, boundary, "aga.dxf", 26192,
        review_features=review, boundary_layers=["outline"],
        boundary_precision_grid=0.0, boite_route_tolerance=0.01,
        terminal_margin=0.5, label_boundary_tolerance=0.05,
    )

    assert stats["added"] == 1
    assert stats["review"] == 1
    imbs = {item.fixed_props["NOM_BATIMENT"]: item for item in features if item.standard_code == "4101011"}
    assert imbs["Imm 09"].fixed_props["SERVICE_BOITE_SOURCE_HANDLE"] == "LEFT-PBO"
    assert imbs["Imm 09"].geometry.equals(left_pbo.geometry)
    assert "Imm 08" not in imbs
    assert review[0].fixed_props["CANDIDATE_ID"] == "IMM-08"
    assert review[0].fixed_props["REVIEW_REASON"] == "AMBIGUOUS_IMM_TO_SERVICE_FACE_ASSIGNMENT"
    assert json.loads(review[0].fixed_props["CANDIDATE_FACE_INDICES"]) == [0, 1]
    candidate_footprints = json.loads(
        review[0].fixed_props["CANDIDATE_BUILDING_FOOTPRINTS"]
    )
    assert [item["face_index"] for item in candidate_footprints] == [0, 1]
    assert all(item["wkt"].startswith("POLYGON") for item in candidate_footprints)


def test_human_verified_shared_wall_assignment_promotes_only_named_candidate_pbo():
    boundary = [
        CADPrimitive(f"B-{i}", "LINE", "outline", geometry)
        for i, geometry in enumerate([
            LineString([(0, 0), (20, 0)]),
            LineString([(20, 0), (20, 10)]),
            LineString([(20, 10), (0, 10)]),
            LineString([(0, 10), (0, 0)]),
            LineString([(10, 0), (10, 10)]),
        ])
    ]
    annotation = CADPrimitive(
        "T-SHARED", "TEXT", "TEXT", Point(10, 5), text_content="Imm 08",
    )
    left_pbo = _feature(
        "4103011", Point(8, 4), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "LEFT-PBO"},
    )
    right_pbo = _feature(
        "4103011", Point(15, 4), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "RIGHT-PBO"},
    )
    left_cable = _feature("4203011", LineString([(-2, 4), (8, 4)]), "CABLE")
    left_cable.handle = "LEFT-ROUTE"
    right_cable = _feature("4203011", LineString([(15, 4), (22, 4)]), "CABLE")
    right_cable.handle = "RIGHT-ROUTE"
    features = [left_pbo, right_pbo, left_cable, right_cable]
    review = []

    stats = derive_building_service_imbs(
        features, [annotation], boundary, "aga.dxf", 26192,
        review_features=review, boundary_layers=["outline"],
        boundary_precision_grid=0.0, boite_route_tolerance=0.01,
        terminal_margin=0.5, label_boundary_tolerance=0.05,
        human_verified_assignments={
            "IMM-08": {
                "service_boite_source_handle": "RIGHT-PBO",
                "confirmation_source": "USER_CONFIRMED_20260823",
            },
        },
    )

    assert stats["added"] == 1
    assert stats["review"] == 0
    assert stats["human_verified"] == 1
    assert not review
    imb = next(item for item in features if item.standard_code == "4101011")
    assert imb.geometry.equals(right_pbo.geometry)
    assert imb.fixed_props["SERVICE_BOITE_SOURCE_HANDLE"] == "RIGHT-PBO"
    assert imb.fixed_props["SEMANTIC_STATUS"] == "HUMAN_VERIFIED"
    assert imb.fixed_props["HUMAN_VERIFICATION_SOURCE"] == "USER_CONFIRMED_20260823"
    assert json.loads(imb.fixed_props["CANDIDATE_FACE_INDICES"]) == [0, 1]
    assert len(json.loads(imb.fixed_props["CANDIDATE_BUILDING_FOOTPRINTS"])) == 2
    assert stats["accepted_assignments"][0]["review_status"] == "HUMAN_VERIFIED"


def test_invalid_human_verified_shared_wall_assignment_stays_in_review():
    boundary = [
        CADPrimitive(f"B-{i}", "LINE", "outline", geometry)
        for i, geometry in enumerate([
            LineString([(0, 0), (20, 0)]),
            LineString([(20, 0), (20, 10)]),
            LineString([(20, 10), (0, 10)]),
            LineString([(0, 10), (0, 0)]),
            LineString([(10, 0), (10, 10)]),
        ])
    ]
    annotation = CADPrimitive(
        "T-SHARED", "TEXT", "TEXT", Point(10, 5), text_content="Imm 08",
    )
    left_pbo = _feature(
        "4103011", Point(8, 4), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "LEFT-PBO"},
    )
    right_pbo = _feature(
        "4103011", Point(15, 4), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "RIGHT-PBO"},
    )
    left_cable = _feature("4203011", LineString([(-2, 4), (8, 4)]), "CABLE")
    left_cable.handle = "LEFT-ROUTE"
    right_cable = _feature("4203011", LineString([(15, 4), (22, 4)]), "CABLE")
    right_cable.handle = "RIGHT-ROUTE"
    features = [left_pbo, right_pbo, left_cable, right_cable]
    review = []

    stats = derive_building_service_imbs(
        features, [annotation], boundary, "aga.dxf", 26192,
        review_features=review, boundary_layers=["outline"],
        boundary_precision_grid=0.0, boite_route_tolerance=0.01,
        terminal_margin=0.5, label_boundary_tolerance=0.05,
        human_verified_assignments={
            "IMM-08": {
                "service_boite_source_handle": "NOT-A-CANDIDATE",
                "confirmation_source": "USER_CONFIRMED_20260823",
            },
        },
    )

    assert stats["added"] == 0
    assert stats["human_verified"] == 0
    assert stats["invalid_human_verified_assignments"] == ["IMM-08"]
    assert len(review) == 1
    assert review[0].fixed_props["REVIEW_REASON"] == "INVALID_HUMAN_VERIFIED_ASSIGNMENT"
    assert not any(item.standard_code == "4101011" for item in features)


def test_building_terminal_is_leaf_pbo_not_farther_pass_through_pbo():
    """Root distance alone must not select a PBO on a continuing trunk."""
    boundary = [CADPrimitive(
        "B", "LWPOLYLINE", "outline",
        Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]).boundary,
    )]
    annotation = CADPrimitive(
        "T1", "TEXT", "TEXT", Point(5, 9), text_content="Imm 01",
    )
    pass_through = _feature(
        "4103011", Point(8, 5), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "PASS-PBO"},
    )
    leaf = _feature(
        "4103011", Point(3, 8), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "LEAF-PBO"},
    )
    downstream = _feature(
        "4103011", Point(11, 5), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "DOWNSTREAM-PBO"},
    )
    trunk = _feature("4203011", LineString([(-5, 5), (12, 5)]), "CABLE")
    trunk.handle = "TRUNK"
    drop = _feature("4203011", LineString([(3, 5), (3, 8)]), "CABLE")
    drop.handle = "DROP"
    features = [pass_through, leaf, downstream, trunk, drop]
    review = []

    stats = derive_building_service_imbs(
        features, [annotation], boundary, "aga.dxf", 26192,
        review_features=review, boundary_layers=["outline"],
        boundary_precision_grid=0.0, boite_route_tolerance=0.01,
        terminal_margin=0.5, network_root_geometry=Point(-5, 5),
        root_connection_tolerance=0.01,
    )

    assert stats["added"] == 1
    assert not review
    imb = next(item for item in features if item.standard_code == "4101011")
    assert imb.geometry.equals(leaf.geometry)
    assert imb.fixed_props["SERVICE_BOITE_SOURCE_HANDLE"] == "LEAF-PBO"
    assert imb.fixed_props["ACCESS_CABLE_HANDLE"] == "DROP"
    assert imb.fixed_props["SEMANTIC_STATUS"] == "DERIVED_CANDIDATE"
    assert imb.confidence < 0.99


def test_building_terminal_with_two_eligible_routes_is_review_only():
    """A rooted junction must not fall through to arbitrary local cable order."""
    boundary = [CADPrimitive(
        "B", "LWPOLYLINE", "outline",
        Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]).boundary,
    )]
    annotation = CADPrimitive(
        "T1", "TEXT", "TEXT", Point(5, 8), text_content="Imm 01",
    )
    pbo = _feature(
        "4103011", Point(5, 5), "BOITE",
        {"TYPE": "PBO", "SOURCE_HANDLE": "JUNCTION-PBO"},
    )
    first = _feature("4203011", LineString([(-1, 5), (5, 5)]), "CABLE")
    first.handle = "FIRST"
    second = _feature("4203011", LineString([(5, 5), (5, 9)]), "CABLE")
    second.handle = "SECOND"
    features = [pbo, first, second]
    review = []

    stats = derive_building_service_imbs(
        features, [annotation], boundary, "aga.dxf", 26192,
        review_features=review, boundary_layers=["outline"],
        boundary_precision_grid=0.0, boite_route_tolerance=0.01,
        terminal_margin=0.5, network_root_geometry=Point(-1, 5),
        root_connection_tolerance=0.01,
    )

    assert stats["added"] == 0
    assert stats["review"] == 1
    assert not any(item.standard_code == "4101011" for item in features)
    assert review[0].fixed_props["REVIEW_REASON"] == "MISSING_OR_AMBIGUOUS_BUILDING_FACE"


def test_rooted_network_orders_pbos_on_a_pass_through_building_route():
    boundary = [CADPrimitive(
        "B", "LWPOLYLINE", "outline",
        Polygon([(0, 0), (10, 0), (10, 10), (0, 10)]).boundary,
    )]
    annotation = CADPrimitive("T3", "TEXT", "TEXT", Point(5, 8), text_content="Imm 03")
    first = _feature("4103011", Point(3, 5), "BOITE", {"TYPE": "PBO", "SOURCE_HANDLE": "PB391"})
    last = _feature("4103011", Point(8, 5), "BOITE", {"TYPE": "PBO", "SOURCE_HANDLE": "PB392"})
    cable = _feature("4203011", LineString([(-5, 5), (15, 5)]), "CABLE")
    cable.handle = "PASS-THROUGH"
    features = [first, last, cable]

    stats = derive_building_service_imbs(
        features, [annotation], boundary, "aga.dxf", 26192,
        boundary_layers=["outline"], boundary_precision_grid=0.0,
        boite_route_tolerance=0.01, terminal_margin=0.5,
        network_root_geometry=Point(-5, 5), root_connection_tolerance=0.01,
    )

    assert stats["added"] == 1
    imb = next(item for item in features if item.standard_code == "4101011")
    assert imb.geometry.equals(last.geometry)
    assert imb.fixed_props["SERVICE_BOITE_SOURCE_HANDLE"] == "PB392"
    assert imb.fixed_props["TERMINAL_ORDER_EVIDENCE"] == "SHORTEST_PATH_FROM_NETWORK_ROOT"


def test_aga_imb_endpoint_search_extension_is_drawing_scoped():
    assert network_postprocessor.resolve_imb_endpoint_search_distance(
        "AGA-Al Baraka TR2-含坐标系.dwg", 8.0,
    ) == 20.0
    assert network_postprocessor.resolve_imb_endpoint_search_distance(
        "EJA02 Morocco.dwg", 8.0,
    ) == 8.0
    assert network_postprocessor.resolve_imb_endpoint_search_distance(
        "AGA-Al Baraka TR2-含坐标系.dwg", 25.0,
    ) == 25.0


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
