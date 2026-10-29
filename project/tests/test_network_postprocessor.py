import json

from shapely.geometry import LineString, Point, Polygon

from cad2gis.models import CADPrimitive, GISFeature
from cad2gis.network_postprocessor import (
    align_pbos_to_cables,
    align_ptech_to_infrastructure,
    clean_business_features,
    collapse_retraced_network_routes,
    derive_cable_split_review_candidates,
    derive_service_zones,
    ensure_infrastructure_coverage,
    heal_network_micro_gaps,
    link_boites_to_pole_supports,
    normalize_telecom_identifiers,
    remove_degenerate_network_edges,
    snap_network_topology,
)
from cad2gis.topology_tree import apply_dmph_tree_constraints


DMPH_IDENTIFIER_SETTINGS = {
    "recover_displaced_source_identifiers": True,
    "source_asset_pattern": (
        r"(?:\b(?:EXT\.)?MR[.\-_ ]+[A-Z0-9.\-_]*P\d{2,4}\b|"
        r"\bDMPH[-.\-_ ]*\d+[.\-_ ]*\d+[.\-_ ]*[A-Z]\d{2}\b)"
    ),
    "terminal_asset_pattern": (
        r"\bDMPH[-.\-_ ]*\d+[.\-_ ]*\d+[.\-_ ]*[A-Z]\d{2}\b"
    ),
    "pole_layer_pattern": r"\bPOLE\b",
    "generate_standard_codes": False,
    "source_pole_semantics": True,
    "reject_support_identifiers_as_cable_codes": True,
    "layout_root_identifiers": True,
}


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
    normalize_telecom_identifiers(features, [], "AGA-ALB")
    stats = snap_network_topology(features, 2.0)
    assert features[0].fixed_props["CODE"] == "PBO-AGA-ALB-0242"
    assert features[1].fixed_props["CODE"] == "BPE-AGA-ALB-0001"
    assert list(features[2].geometry.coords) == [(0.0, 0.0), (10.0, 0.0)]
    assert stats["remaining_endpoints"] == 0
    assert ensure_infrastructure_coverage(features) == 1
    assert features[-1].standard_code == "4204011"
    assert features[-1].geometry.equals(features[2].geometry)
    assert {feature.layer for feature in clean_business_features(features)} <= {
        "BOITE", "CABLE", "INFRASTRUCTURE"
    }


def test_confirmed_infrastructure_is_noded_and_keeps_source_provenance():
    features = [
        _feature("4203011", LineString([(0, 0), (2, 0)]), "CABLE", {"CODE": "CAB-A"}),
        _feature("4203011", LineString([(1, -1), (1, 1)]), "CABLE", {"CODE": "CAB-B"}),
    ]

    added = ensure_infrastructure_coverage(
        features,
        confirmed_encasement=True,
        confirmation_source="SOURCE_CONFIRMED_CARRIER",
    )

    carriers = [item for item in features if item.standard_code == "4204011"]
    assert added == len(carriers) == 4
    assert all(
        item.fixed_props["DERIVATION_RULE_VERSION"]
        == "INF-CARRIER-v4-NODED-NETWORK"
        for item in carriers
    )
    assert {
        handle
        for item in carriers
        for handle in json.loads(item.fixed_props["SOURCE_CABLE_HANDLES"])
    } == {features[0].handle, features[1].handle}


def test_snap_uses_unique_source_symbol_contact_before_near_tie_abstention():
    cable = _feature("4203011", LineString([(0, 0), (10, 0)]), "CABLE")
    contacted = _feature(
        "4103011", Point(10, 0.1), "BOITE", {"TYPE": "PBO", "CODE": "PBO-A"}
    )
    contacted.block_attrs_json = json.dumps(
        {"symbol_bounds": [9.8, -0.2, 10.2, 0.2]}
    )
    adjacent = _feature(
        "4103011", Point(10, -0.1), "BOITE", {"TYPE": "PBO", "CODE": "PBO-B"}
    )
    adjacent.block_attrs_json = json.dumps(
        {"symbol_bounds": [10.3, -0.2, 10.5, 0.2]}
    )

    stats = snap_network_topology([cable, contacted, adjacent], max_distance=1.0)

    assert list(cable.geometry.coords)[-1] == (10.0, 0.1)
    assert cable.fixed_props["EXTREMITE"] == "PBO-A"
    assert stats["snapped_endpoints"] == 1


def test_retraced_parallel_route_collapses_to_unique_tree_edges():
    # CAD draws ROOT-JUNCTION-A-B and returns one metre to the side before
    # continuing JUNCTION-C.  It is one tree walk, not two parallel cables.
    anchors = [
        _feature("4103011", Point(0, 0), "BOITE", {"TYPE": "FDT", "CODE": "FDT-02"}),
        _feature("4104011", Point(0, 10), "PTECH", {"TYPE": "APPUI", "CODE": "P104"}),
        _feature("4104011", Point(10, 20), "PTECH", {"TYPE": "APPUI", "CODE": "P105"}),
        _feature("4104011", Point(20, 30), "PTECH", {"TYPE": "APPUI", "CODE": "P108"}),
        _feature("4104011", Point(-10, 20), "PTECH", {"TYPE": "APPUI", "CODE": "P112"}),
    ]
    cable = _feature(
        "4203011",
        LineString([
            (0, 0), (0, 10), (10, 20), (20, 30),
            (19.3, 30.7), (9.3, 20.7), (-0.7, 10.7), (-10, 20),
        ]),
        "CABLE",
        {"CAPACITE": 24, "ORIGINE": "FDT-02", "EXTREMITE": "DMPH-2.011.C04"},
        "source-route",
    )
    features = anchors + [cable]
    stats = collapse_retraced_network_routes(features, anchor_tolerance=1.5)
    repaired = [feature for feature in features if feature.standard_code == "4203011"]

    assert stats["repaired_routes"] == 1
    assert stats["collapsed_duplicate_edges"] == 2
    assert len(repaired) == 3
    assert all(feature.geometry.is_simple for feature in repaired)
    assert all(feature.fixed_props["SOURCE_ROUTE_HANDLE"] == cable.handle for feature in repaired)
    # The unique graph is FDT-P104, P104-P108 and P104-P112: no reverse edge.
    endpoints = {
        frozenset((feature.fixed_props.get("ORIGINE"), feature.fixed_props.get("EXTREMITE")))
        for feature in repaired
    }
    assert endpoints == {
        frozenset(("FDT-02", "P104")),
        frozenset(("P104", "P108")),
        frozenset(("P104", "P112")),
    }


def test_retraced_apd_route_keeps_intermediate_poles_as_one_tree_branch():
    """1354F regression: the return walk must not erase P105/P106."""
    anchors = [
        _feature("4103011", Point(0, 0), "BOITE", {"TYPE": "FDT", "CODE": "FDT-02"}),
        _feature("4104011", Point(0, 10), "PTECH", {"TYPE": "APPUI", "CODE": "P104"}),
        _feature("4104011", Point(7, 17), "PTECH", {"TYPE": "APPUI", "CODE": "P105"}),
        _feature("4104011", Point(14, 24), "PTECH", {"TYPE": "APPUI", "CODE": "P106"}),
        _feature("4104011", Point(21, 31), "PTECH", {"TYPE": "APPUI", "CODE": "P108"}),
        _feature("4104011", Point(-10, 20), "PTECH", {"TYPE": "APPUI", "CODE": "P112"}),
    ]
    cable = _feature(
        "4203011",
        LineString([
            (0, 0), (0, 10), (7, 17), (14, 24), (21, 31),
            (20.2, 31.8), (13.2, 24.8), (6.2, 17.8), (-0.8, 10.8),
            (-10, 20),
        ]),
        "CABLE",
        {"CAPACITE": 24, "ORIGINE": "FDT-02", "EXTREMITE": "DMPH-2.011.C04"},
        "1354F",
    )
    features = anchors + [cable]

    stats = collapse_retraced_network_routes(
        features, anchor_tolerance=1.5, retrace_tolerance=2.0,
    )
    repaired = [feature for feature in features if feature.standard_code == "4203011"]

    assert stats["repaired_routes"] == 1
    assert stats["collapsed_duplicate_edges"] == 3
    assert len(repaired) == 3
    long_branch = next(
        feature for feature in repaired
        if {feature.fixed_props.get("ORIGINE"), feature.fixed_props.get("EXTREMITE")}
        == {"P104", "P108"}
    )
    assert list(long_branch.geometry.coords) == [
        (0.0, 10.0), (7.0, 17.0), (14.0, 24.0), (21.0, 31.0),
    ]


def test_distant_reverse_corridor_is_not_folded_as_a_retrace():
    """A broad loop between the same anchors is ambiguous, not a 1 m CAD return."""
    anchors = [
        _feature("4103011", Point(0, 0), "BOITE", {"TYPE": "FDT", "CODE": "FDT-02"}),
        _feature("4104011", Point(10, 0), "PTECH", {"TYPE": "APPUI", "CODE": "P104"}),
        _feature("4104011", Point(20, 0), "PTECH", {"TYPE": "APPUI", "CODE": "P112"}),
    ]
    cable = _feature(
        "4203011",
        LineString([
            (0, 0), (10, 0),
            (10, 8), (0, 8), (0, 0),
            (20, 0),
        ]),
        "CABLE",
        {"CAPACITE": 24, "ORIGINE": "FDT-02", "EXTREMITE": "P112"},
        "ambiguous-loop",
    )
    original = cable.geometry.wkt
    features = anchors + [cable]

    stats = collapse_retraced_network_routes(
        features, anchor_tolerance=1.5, retrace_tolerance=2.0,
    )

    assert stats["repaired_routes"] == 0
    assert stats["rejected_distant_retraces"] == 1
    assert cable.geometry.wkt == original
    assert [feature for feature in features if feature.standard_code == "4203011"] == [cable]


def test_dmph_tree_removes_cross_viewport_pollution_before_snapping():
    fdt_01 = _feature(
        "4103011", Point(0, 0), "FDT",
        {
            "TYPE": "FDT", "CODE": "FDT-01",
            "TOPOLOGY_LAYOUTS": "FDT-01 TOPOLOGY",
            "TOPOLOGY_FRAMEWORK_IDS": "FDT-01 TOPOLOGY:C001:H1",
        },
    )
    fdt_02 = _feature(
        "4103011", Point(10, 0), "FDT",
        {
            "TYPE": "FDT", "CODE": "FDT-02",
            "TOPOLOGY_LAYOUTS": "FDT-01 TOPOLOGY|FDT-02 TOPOLOGY",
            "TOPOLOGY_FRAMEWORK_IDS": (
                "FDT-01 TOPOLOGY:C002:H2|FDT-02 TOPOLOGY:C001:H2"
            ),
        },
    )
    fat_01 = _feature(
        "4103011", Point(1, 0), "FAT",
        {
            "TYPE": "FAT", "CODE": "DMPH-1.010.A01",
            "TOPOLOGY_LAYOUTS": "FDT-01 TOPOLOGY|FDT-02 TOPOLOGY",
            "TOPOLOGY_FRAMEWORK_IDS": (
                "FDT-01 TOPOLOGY:C001:H1|FDT-02 TOPOLOGY:C001:H1"
            ),
        },
    )
    fat_02 = _feature(
        "4103011", Point(9, 0), "FAT",
        {
            "TYPE": "FAT", "CODE": "DMPH-2.011.A01",
            "TOPOLOGY_LAYOUTS": "FDT-01 TOPOLOGY|FDT-02 TOPOLOGY",
            "TOPOLOGY_FRAMEWORK_IDS": (
                "FDT-01 TOPOLOGY:C002:H2|FDT-02 TOPOLOGY:C001:H2"
            ),
        },
    )
    stats = apply_dmph_tree_constraints(
        [fdt_01, fdt_02, fat_01, fat_02],
        {"layout_tree_roots": {
            # Actual APD viewports expose both modelspace root labels.  The
            # named sheet/family crosswalk must remove that contamination.
            "FDT-01 TOPOLOGY": ["DMPH-1.010", "DMPH-2.011"],
            "FDT-02 TOPOLOGY": ["DMPH-1.010", "DMPH-2.011"],
        }},
        root_bindings={"DMPH-1.010": "FDT-01", "DMPH-2.011": "FDT-02"},
    )

    assert fat_01.fixed_props["TOPOLOGY_LAYOUTS"] == "FDT-01 TOPOLOGY"
    assert fat_02.fixed_props["TOPOLOGY_LAYOUTS"] == "FDT-02 TOPOLOGY"
    assert fdt_02.fixed_props["TOPOLOGY_LAYOUTS"] == "FDT-02 TOPOLOGY"
    assert fat_01.fixed_props["TOPOLOGY_TREE_ROOT"] == "DMPH-1.010"
    assert fat_02.fixed_props["TOPOLOGY_PARENT_REF"] == "DMPH-2.011"
    assert fdt_02.fixed_props["TOPOLOGY_TREE_ROOT"] == "DMPH-2.011"
    assert "FDT-01 TOPOLOGY:C002:H2" not in fdt_02.fixed_props["TOPOLOGY_FRAMEWORK_IDS"]
    assert stats["rejected_layout_memberships"] == 3
    assert stats["rejected_cross_viewport_roots"] == 2


def test_dmph_tree_removes_wrong_only_viewport_instead_of_leaving_pollution():
    fat = _feature(
        "4103011", Point(1, 0), "FAT",
        {
            "TYPE": "FAT", "CODE": "DMPH-1.010.A01",
            "TOPOLOGY_LAYOUTS": "FDT-02 TOPOLOGY",
            "TOPOLOGY_FRAMEWORK_IDS": "FDT-02 TOPOLOGY:C001:H1",
        },
    )
    stats = apply_dmph_tree_constraints(
        [fat],
        {"layout_tree_roots": {
            "FDT-01 TOPOLOGY": ["DMPH-1.010"],
            "FDT-02 TOPOLOGY": ["DMPH-2.011"],
        }},
    )
    assert "TOPOLOGY_LAYOUTS" not in fat.fixed_props
    assert "TOPOLOGY_FRAMEWORK_IDS" not in fat.fixed_props
    assert fat.fixed_props["TOPOLOGY_LAYOUTS_REJECTED"] == "FDT-02 TOPOLOGY"
    assert stats["rejected_layout_memberships"] == 1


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


def test_named_topology_framework_does_not_override_clear_physical_branch():
    """Layout evidence may corroborate, but cannot move an asset across branches."""
    wrong = _feature(
        "4203011", LineString([(0, 0), (10, 0)]), "CABLE",
        {"CODE": "WRONG", "TOPOLOGY_FRAMEWORK_IDS": "FDT-01:C001:H1"},
    )
    correct = _feature(
        "4203011", LineString([(0, 3), (10, 3)]), "CABLE",
        {"CODE": "RIGHT", "TOPOLOGY_FRAMEWORK_IDS": "FDT-02:C001:H2"},
    )
    fat = _feature(
        "4103011", Point(5, 0.2), "BOITE",
        {"TYPE": "FAT", "TOPOLOGY_FRAMEWORK_IDS": "FDT-02:C001:H2"},
    )
    stats = align_pbos_to_cables([fat, wrong, correct], max_distance=5.0)
    assert fat.fixed_props["CONNECTED_CABLE"] == "WRONG"
    assert fat.fixed_props["TOPOLOGY_EVIDENCE"] == "NEAREST_POINT_FALLBACK"
    assert fat.geometry.equals(Point(5, 0))
    assert stats["framework_selected"] == 0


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
    stats = normalize_telecom_identifiers(
        [fat, cable], [], "IDN-GOR", identifier_settings=DMPH_IDENTIFIER_SETTINGS,
    )
    assert stats["fat"] == 1
    assert fat.fixed_props["TYPE"] == "FAT"
    assert "CODE" not in fat.fixed_props
    aligned = align_pbos_to_cables([fat, cable], max_distance=2.0)
    assert aligned["moved"] == 1
    assert fat.geometry.equals(Point(5, 0))


def test_generic_profile_preserves_explicit_fat_subtype_without_country_gate():
    fat = _feature("4103011", Point(5, 1), "FAT", {"TYPE": "FAT"})

    stats = normalize_telecom_identifiers(
        [fat], [], "GENERIC",
    )

    assert stats["fat"] == 1
    assert fat.fixed_props["TYPE"] == "FAT"
    assert "CODE" not in fat.fixed_props


def test_generic_profile_preserves_source_confirmed_fat_code():
    fat = _feature(
        "4103011",
        Point(5, 1),
        "FAT",
        {
            "TYPE": "FAT",
            "CODE": "FAT-SOURCE-01",
            "CODE_SOURCE": "SOURCE",
            "CODE_STATUS": "CONFIRMED",
        },
        "FAT-SOURCE-01",
    )

    normalize_telecom_identifiers(
        [fat], [], "GENERIC",
    )

    assert fat.fixed_props["TYPE"] == "FAT"
    assert fat.fixed_props["CODE"] == "FAT-SOURCE-01"
    assert fat.instance_id == "FAT-SOURCE-01"


def test_generic_profile_rejects_unproven_fat_code():
    fat = _feature(
        "4103011", Point(5, 1), "FAT",
        {"TYPE": "FAT", "CODE": "FAT-UNPROVEN-01"},
        "FAT-UNPROVEN-01",
    )

    normalize_telecom_identifiers(
        [fat], [], "GENERIC",
    )

    assert fat.fixed_props["TYPE"] == "FAT"
    assert "CODE" not in fat.fixed_props
    assert fat.instance_id is None


def test_indonesia_recovers_displaced_fat_label_on_same_source_layer():
    fat = _feature("4103011", Point(0, 0), "FAT", {"TYPE": "FAT"})
    fat.handle = "12CBA"
    annotation = CADPrimitive(
        handle="13639", entity_type="TEXT", layer="FAT",
        geometry=Point(11.59, 0), text_content="DMPH-2.011.B03",
        source_file="apd.dxf",
    )
    normalize_telecom_identifiers(
        [fat], [annotation], "IDN-GOR", identifier_settings=DMPH_IDENTIFIER_SETTINGS,
    )
    assert fat.fixed_props["CODE"] == "DMPH-2.011.B03"


def test_indonesia_treats_exporter_dwg_suffix_as_same_source_layer():
    fat = _feature(
        "4103011", Point(0, 0), "FAT DWG",
        {"TYPE": "FAT", "SOURCE_LAYER": "FAT DWG"},
    )
    annotation = CADPrimitive(
        handle="101", entity_type="TEXT", layer="FAT",
        geometry=Point(4, 0), text_content="DMPH-2.011.B03",
    )
    normalize_telecom_identifiers(
        [fat], [annotation], "IDN-GOR", identifier_settings=DMPH_IDENTIFIER_SETTINGS,
    )
    assert fat.fixed_props["CODE"] == "DMPH-2.011.B03"
    assert fat.fixed_props["LABEL_SOURCE"] == "SOURCE_SAME_LAYER_ONE_TO_ONE_TEXT"
    assert fat.fixed_props["DISPLAY_LABEL"] == "DMPH-2.011.B03"
    assert fat.fixed_props["LABEL_SOURCE"] == "SOURCE_SAME_LAYER_ONE_TO_ONE_TEXT"


def test_indonesia_ignores_legend_placeholder_asset_identifier():
    fat = _feature("4103011", Point(0, 0), "FAT", {"TYPE": "FAT"})
    placeholder = CADPrimitive(
        handle="200", entity_type="TEXT", layer="FAT",
        geometry=Point(1, 0), text_content="MR.XXX.P001",
        source_file="apd.dxf",
    )
    normalize_telecom_identifiers(
        [fat], [placeholder], "IDN-GOR", identifier_settings=DMPH_IDENTIFIER_SETTINGS,
    )
    assert "CODE" not in fat.fixed_props


def test_indonesia_pole_handle_adjacency_beats_nearer_wrong_label():
    pole = _feature("4104011", Point(0, 0), "EXISTING POLE", {"TYPE": "APPUI"})
    pole.handle = "13658"
    correct = CADPrimitive(
        handle="13659", entity_type="TEXT", layer="EXISTING POLE",
        geometry=Point(-21.54, 0.84), text_content="EXT.MR.MF.LBB.S02.P057",
        source_file="apd.dxf",
    )
    nearer_wrong = CADPrimitive(
        handle="1365D", entity_type="TEXT", layer="EXISTING POLE",
        geometry=Point(19.18, -7.9), text_content="EXT.MR.MF.LBB.S02.P058",
        source_file="apd.dxf",
    )
    normalize_telecom_identifiers(
        [pole], [correct, nearer_wrong], "IDN-GOR", identifier_settings=DMPH_IDENTIFIER_SETTINGS,
    )
    assert pole.fixed_props["CODE"] == "EXT.MR.MF.LBB.S02.P057"
    assert pole.fixed_props["LABEL_SOURCE"] == "SOURCE_HANDLE_ADJACENT_TEXT"


def test_indonesia_fdt_names_are_resolved_by_topology_layout_elimination():
    fdt_01 = _feature(
        "4103011", Point(0, 0), "FDT", {"TYPE": "FDT", "TOPOLOGY_LAYOUTS": "FDT-01 TOPOLOGY"},
    )
    fdt_02 = _feature(
        "4103011", Point(10, 0), "FDT",
        {"TYPE": "FDT", "TOPOLOGY_LAYOUTS": "FDT-01 TOPOLOGY|FDT-02 TOPOLOGY"},
    )
    normalize_telecom_identifiers(
        [fdt_01, fdt_02], [], "IDN-GOR", identifier_settings=DMPH_IDENTIFIER_SETTINGS,
    )
    assert fdt_01.fixed_props["CODE"] == "FDT-01"
    assert fdt_02.fixed_props["CODE"] == "FDT-02"
    assert fdt_02.fixed_props["LABEL_SOURCE"] == "NAMED_TOPOLOGY_LAYOUT_MEMBERSHIP"


def test_fdt_uses_symbol_footprint_and_preserves_multiple_ports():
    fdt = _feature("4103011", Point(1, 1), "FDT", {"TYPE": "FDT"}, "FDT01")
    fdt.block_attrs_json = json.dumps({"symbol_bounds": [0, 0, 2, 2]})
    line_a = _feature("4203011", LineString([(0, 0.5), (-5, 0.5)]), "CABLE", {"CAPACITE": 144})
    line_b = _feature("4203011", LineString([(2, 1.5), (7, 1.5)]), "CABLE", {"CAPACITE": 144})
    features = [fdt, line_a, line_b]
    normalize_telecom_identifiers(features, [], "AGA-ALB")
    stats = snap_network_topology(features, max_distance=8.0)
    assert fdt.geometry.geom_type == "Point"
    assert fdt.fixed_props["SOURCE_FOOTPRINT_ROLE"] == "AUDIT_AND_PORT_CONTACT_ONLY"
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
    normalize_telecom_identifiers(features, [], "TEST")
    snap_network_topology(features)
    assert fdt.fixed_props["CONNECTED_CABLE_COUNT"] == 3
    assert fdt.fixed_props["TOPOLOGY_PORT_COUNT"] == 2
    assert fdt.geometry.equals(Point(0.5, 0))
    assert fdt.fixed_props["MOUNT_GEOMETRY_STATUS"] == "DOMINANT_SOURCE_PORT_ANCHOR"
    assert fdt.fixed_props["TOPOLOGY_PORTS_WKT"].startswith("MULTIPOINT")


def test_fdt_multiport_point_anchors_to_unique_nearest_source_contact():
    fdt = _feature("4103011", Point(0.25, 0.25), "FDT", {"TYPE": "FDT"}, "FDT01")
    fdt.block_attrs_json = json.dumps({"symbol_bounds": [0, 0, 4, 4]})
    lines = [
        _feature("4203011", LineString([(0, 0.5), (-5, 0.5)]), "CABLE"),
        _feature("4203011", LineString([(4, 3.5), (9, 3.5)]), "CABLE"),
    ]
    snap_network_topology([fdt, *lines])
    assert fdt.fixed_props["TOPOLOGY_PORT_COUNT"] == 2
    assert fdt.geometry.equals(Point(0, 0.5))
    assert (
        fdt.fixed_props["MOUNT_GEOMETRY_STATUS"]
        == "NEAREST_SOURCE_INSERTION_PORT_ANCHOR"
    )
    assert "ALL_PORTS_PRESERVED" in fdt.fixed_props["MOUNT_GEOMETRY_EVIDENCE"]
    assert fdt.fixed_props["TOPOLOGY_PORTS_WKT"].startswith("MULTIPOINT")


def test_network_snap_never_anchors_a_line_to_a_different_dmph_tree():
    wrong = _feature(
        "4103011", Point(0, 0), "FDT",
        {"TYPE": "FDT", "CODE": "FDT-02", "TOPOLOGY_TREE_ROOT": "DMPH-2.011"},
    )
    correct = _feature(
        "4103011", Point(0.4, 0), "FDT",
        {"TYPE": "FDT", "CODE": "FDT-01", "TOPOLOGY_TREE_ROOT": "DMPH-1.010"},
    )
    line = _feature(
        "4203011", LineString([(0.1, 0), (5, 0)]), "CABLE",
        {"TOPOLOGY_TREE_ROOT": "DMPH-1.010"},
    )
    snap_network_topology([wrong, correct, line], max_distance=1.0)
    assert list(line.geometry.coords)[0] == (0.4, 0.0)
    assert line.fixed_props["ORIGINE"] == "FDT-01"


def test_uncoded_fdt_uses_source_handle_only_as_topology_reference():
    fdt = _feature("4103011", Point(1, 1), "FDT", {"TYPE": "FDT"}, "129BD")
    fdt.handle = "129BD"
    fdt.block_attrs_json = json.dumps({"symbol_bounds": [0, 0, 2, 2]})
    cable = _feature("4203011", LineString([(0, 0.5), (-5, 0.5)]), "CABLE")
    cable.handle = "4B64"
    normalize_telecom_identifiers(
        [fdt, cable], [], "IDN-GOR", identifier_settings=DMPH_IDENTIFIER_SETTINGS,
    )
    snap_network_topology([fdt, cable])
    assert "CODE" not in fdt.fixed_props
    assert fdt.fixed_props["TOPOLOGY_NODE_REF"] == "HANDLE:129BD"
    assert fdt.fixed_props["CONNECTED_CABLE_HANDLES"] == "4B64"
    assert cable.fixed_props["ORIGINE"] == "HANDLE:129BD"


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


def test_degenerate_closed_line_is_not_a_service_area():
    primitive = CADPrimitive(handle='zero', entity_type='LWPOLYLINE', layer='ZPM',
                             geometry=LineString([(1, 1), (1, 1)]), source_file='x.dxf')
    features = []
    derive_service_zones(features, [primitive], '', 'x.dxf', None)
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


def test_validated_boundary_can_be_promoted_as_audited_provisional_zone_pair():
    cluster = CADPrimitive(
        handle="cluster", entity_type="LWPOLYLINE", layer="BOUNDARY CLUSTER",
        geometry=Polygon([(0, 0), (100, 0), (100, 80), (0, 80)]),
        source_file="idn.dxf", block_attrs={"layout_role": "DETAIL_LAYOUT"},
    )
    features = [
        _feature("4104011", Point(20, 20), "EXISTING POLE"),
        _feature("4103011", Point(80, 60), "FAT", {"TYPE": "FAT"}),
    ]
    stats = derive_service_zones(
        features, [cluster], "IDN-GOR", "idn.dxf", 3857,
        minimum_area=1000, promote_validated_candidates=True,
        complete_zone_pair=True, assign_internal_region_codes=True,
    )
    zones = [feature for feature in features if feature.layer in {"ZPM", "ZNRO"}]
    assert stats["zpm"] == 1 and stats["znro"] == 1
    assert {feature.layer for feature in zones} == {"ZPM", "ZNRO"}
    assert all(feature.geometry.equals(cluster.geometry) for feature in zones)
    assert all(feature.fixed_props["CODE"] == "IDN-GOR" for feature in zones)
    assert all(feature.fixed_props["CODE_STATUS"] == "PENDING_BUSINESS_CONFIRMATION" for feature in zones)
    assert all(feature.fixed_props["SEMANTIC_STATUS"] == "INFERRED_REVIEW" for feature in zones)


def test_physical_zpm_can_gain_a_provisional_coincident_znro():
    boundary = [
        CADPrimitive(
            handle=f"edge-{index}", entity_type="LINE", layer="outline",
            geometry=LineString([start, end]), source_file="aga.dxf",
        )
        for index, (start, end) in enumerate([
            ((0, 0), (100, 0)), ((100, 0), (100, 80)),
            ((100, 80), (0, 80)), ((0, 80), (0, 0)),
        ])
    ]
    features = [_feature("4103011", Point(50, 40), "BOITE", {"TYPE": "PBO"})]
    stats = derive_service_zones(
        features, boundary, "AGA-ALB", "aga.dxf", 26192,
        minimum_area=1000, boundary_layer="outline",
        complete_zone_pair=True, assign_internal_region_codes=True,
    )
    zones = {feature.layer: feature for feature in features if feature.layer in {"ZPM", "ZNRO"}}
    assert stats["zpm"] == 1 and stats["znro"] == 1
    assert zones["ZPM"].geometry.equals(zones["ZNRO"].geometry)
    assert zones["ZPM"].fixed_props["SEMANTIC_STATUS"] == "SOURCE_CONFIRMED"
    assert zones["ZNRO"].fixed_props["SEMANTIC_STATUS"] == "INFERRED_REVIEW"
    assert zones["ZNRO"].fixed_props["ZONE_RELATION"] == "COINCIDENT_PROVISIONAL"


def test_indonesia_unlabelled_ptech_uses_source_type_without_fabricated_identifier():
    pole = _feature("4104011", Point(1, 2), "EXISTING POLE")
    stats = normalize_telecom_identifiers(
        [pole], [], "IDN-GOR", identifier_settings=DMPH_IDENTIFIER_SETTINGS,
    )
    assert stats["ptech"] == 1
    assert "CODE" not in pole.fixed_props
    assert "DISPLAY_LABEL" not in pole.fixed_props
    assert pole.fixed_props["TYPE"] == "APPUI"
    assert pole.fixed_props["SOURCE_TYPE_LABEL"] == "Existing Pole"
    assert pole.fixed_props["SEMANTIC_STATUS"] == "SOURCE_CONFIRMED_TYPE_ONLY"
    assert pole.fixed_props["LABEL_SOURCE"] == "SOURCE_LAYER_TYPE_ONLY"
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


def test_indonesia_fat_mount_rule_colocates_every_uniquely_nearest_dmph_pole():
    fats = [
        _feature("4103011", Point(0, 0), "FAT", {"TYPE": "FAT", "CODE": "DMPH-1.010.A01"}),
        _feature("4103011", Point(50, 0), "FAT", {"TYPE": "FAT", "CODE": "DMPH-1.010.A02"}),
    ]
    poles = [
        _feature("4104011", Point(4.9, 0), "EXISTING POLE", {"TYPE": "APPUI", "CODE": "MR.DMPH.P001"}),
        _feature("4104011", Point(61.5, 0), "NEW POLE", {"TYPE": "APPUI", "CODE": "MR.DMPH.P002"}),
    ]
    stats = link_boites_to_pole_supports(
        [*fats, *poles], max_distance=1.0,
        require_fat_pole_colocation=True, fat_max_distance=15.0,
        reviewed_fat_defaults={"CAPACITE": 16, "MODE_POSE": "APPUI", "decision_source": "REVIEWED_DMPH_SYMBOL"},
    )
    assert stats["strict_fat_colocated"] == 2
    assert [fat.fixed_props["CODE_PTC"] for fat in fats] == ["MR.DMPH.P001", "MR.DMPH.P002"]
    assert all(fat.fixed_props["MOUNT_GEOMETRY_STATUS"] == "COLOCATED_ON_PTECH" for fat in fats)
    assert all(fat.fixed_props["CAPACITE"] == 16 for fat in fats)
    assert all(fat.fixed_props["MODE_POSE"] == "APPUI" for fat in fats)
    assert fats[0].geometry.equals(poles[0].geometry)
    assert fats[1].geometry.equals(poles[1].geometry)


def test_support_colocation_keeps_evidenced_optical_tail_attached():
    cable = _feature(
        "4203011", LineString([(0, 0), (10, 0)]), "CABLE",
        {"CAPACITE": 24},
    )
    cable.handle = "source-optical-tail"
    unrelated = _feature(
        "4203011", LineString([(0, 0.2), (10, 0.2)]), "CABLE",
        {"CAPACITE": 48},
    )
    # Route repair can split one source HANDLE into several output parts.
    # Only the part whose unique endpoint is the old device point may move.
    unrelated.handle = cable.handle
    derived_carrier = _feature(
        "4204011", LineString([(0, 0), (10, 0)]), "INFRASTRUCTURE",
        {
            "SEMANTIC_STATUS": "DERIVED_FROM_CABLE",
            "SOURCE_CABLE_HANDLE": cable.handle,
        },
    )
    source_sling = _feature(
        "4204011", LineString([(0, 0), (0, 10)]), "SLING WIRE",
        {
            "SEMANTIC_STATUS": "SOURCE_CONFIRMED_NON_OPTICAL_CABLE_CLASS",
            "TOPOLOGY_ROLE": "PHYSICAL_SUPPORT",
        },
    )
    other_carrier = _feature(
        "4204011", LineString([(0, 0), (-10, 0)]), "INFRASTRUCTURE",
        {
            "SEMANTIC_STATUS": "DERIVED_FROM_CABLE",
            "SOURCE_CABLE_HANDLE": "other-route",
        },
    )
    fat = _feature(
        "4103011", Point(0, 0), "FAT",
        {
            "TYPE": "FAT",
            "CODE": "DMPH-1.010.C01",
            "CONNECTED_CABLE_HANDLE": cable.handle,
            "TOPOLOGY_EVIDENCE": "SOURCE_SYMBOL_BOUNDARY_CONTACT",
        },
    )
    pole = _feature(
        "4104011", Point(0, 0.4), "EXISTING POLE",
        {"TYPE": "APPUI", "CODE": "MR.DMPH.P053"},
    )

    stats = link_boites_to_pole_supports(
        [cable, unrelated, derived_carrier, source_sling, other_carrier, fat, pole],
        require_fat_pole_colocation=True,
        fat_max_distance=15.0,
        mount_snap_distance=8.0,
    )

    assert fat.geometry.equals(pole.geometry)
    assert cable.geometry.distance(fat.geometry) == 0
    assert list(cable.geometry.coords)[0] == (0.0, 0.4)
    assert list(unrelated.geometry.coords) == [(0.0, 0.2), (10.0, 0.2)]
    assert list(derived_carrier.geometry.coords)[0] == (0.0, 0.4)
    assert list(source_sling.geometry.coords) == [(0.0, 0.0), (0.0, 10.0)]
    assert list(other_carrier.geometry.coords) == [(0.0, 0.0), (-10.0, 0.0)]
    assert derived_carrier.fixed_props["GEOMETRY_REPAIR_STATUS"] == (
        "SOURCE_CABLE_MOUNT_NODE_COLOCATED"
    )
    assert derived_carrier.fixed_props["PRE_MOUNT_GEOMETRY_WKT"] == (
        "LINESTRING (0 0, 10 0)"
    )
    assert fat.fixed_props["MOUNT_CABLE_STATUS"] == "EVIDENCED_TAIL_COLOCATED"
    assert stats["optical_tail_colocated"] == 1
    assert stats["optical_route_vertex_colocated"] == 0
    assert stats["optical_attachment_colocated"] == 1
    assert stats["derived_carrier_route_parts_colocated"] == 1


def test_support_colocation_keeps_evidenced_interior_cable_vertex_attached():
    cable = _feature(
        "4203011", LineString([(0, 0), (5, 0), (10, 0)]), "CABLE",
        {"CAPACITE": 24},
    )
    cable.handle = "source-optical-route"
    fat = _feature(
        "4103011", Point(5, 0), "FAT",
        {
            "TYPE": "FAT",
            "CODE": "DMPH-1.010.C02",
            "CONNECTED_CABLE_HANDLE": cable.handle,
            "TOPOLOGY_EVIDENCE": "SOURCE_SYMBOL_BOUNDARY_CONTACT",
        },
    )
    pole = _feature(
        "4104011", Point(5, 0.4), "EXISTING POLE",
        {"TYPE": "APPUI", "CODE": "MR.DMPH.P054"},
    )

    stats = link_boites_to_pole_supports(
        [cable, fat, pole],
        require_fat_pole_colocation=True,
        fat_max_distance=15.0,
        mount_snap_distance=8.0,
    )

    assert fat.geometry.equals(pole.geometry)
    assert cable.geometry.distance(fat.geometry) == 0
    assert list(cable.geometry.coords) == [(0.0, 0.0), (5.0, 0.4), (10.0, 0.0)]
    assert fat.fixed_props["MOUNT_CABLE_STATUS"] == "EVIDENCED_ROUTE_NODE_COLOCATED"
    assert stats["optical_tail_colocated"] == 0
    assert stats["optical_route_vertex_colocated"] == 1
    assert stats["optical_attachment_colocated"] == 1


def test_support_colocation_moves_all_evidenced_same_handle_junction_parts():
    branches = [
        _feature("4203011", LineString([(0, 0), (10, 0)]), "CABLE"),
        _feature("4203011", LineString([(0, 0), (0, 10)]), "CABLE"),
    ]
    for branch in branches:
        branch.handle = "shared-source-route"
    fat = _feature(
        "4103011", Point(0, 0), "FAT",
        {
            "TYPE": "FAT",
            "CONNECTED_CABLE_HANDLE": "shared-source-route",
        },
    )
    pole = _feature(
        "4104011", Point(0.4, 0.4), "EXISTING POLE",
        {"TYPE": "APPUI", "CODE": "POLE-01"},
    )

    stats = link_boites_to_pole_supports(
        [*branches, fat, pole],
        require_fat_pole_colocation=True,
        fat_max_distance=15.0,
        mount_snap_distance=8.0,
    )

    assert fat.geometry.equals(pole.geometry)
    assert [list(branch.geometry.coords) for branch in branches] == [
        [(0.4, 0.4), (10.0, 0.0)],
        [(0.4, 0.4), (0.0, 10.0)],
    ]
    assert fat.fixed_props["MOUNT_CABLE_STATUS"] == "EVIDENCED_ROUTE_NODE_COLOCATED"
    assert stats["optical_tail_colocated"] == 0
    assert stats["optical_route_vertex_colocated"] == 1
    assert stats["optical_attachment_colocated"] == 1
    assert stats["optical_route_parts_colocated"] == 2


def test_support_colocation_never_pulls_crossing_route_with_another_handle():
    selected = _feature(
        "4203011", LineString([(0, 0), (10, 0)]), "CABLE", {"CAPACITE": 24},
    )
    selected.handle = "selected-route"
    crossing = _feature(
        "4203011", LineString([(0, 0), (0, 10)]), "CABLE", {"CAPACITE": 48},
    )
    crossing.handle = "crossing-route"
    fat = _feature(
        "4103011", Point(0, 0), "FAT",
        {"TYPE": "FAT", "CONNECTED_CABLE_HANDLE": selected.handle},
    )
    pole = _feature(
        "4104011", Point(0.4, 0.4), "EXISTING POLE",
        {"TYPE": "APPUI", "CODE": "POLE-01"},
    )

    stats = link_boites_to_pole_supports(
        [selected, crossing, fat, pole],
        require_fat_pole_colocation=True,
        fat_max_distance=15.0,
        mount_snap_distance=8.0,
    )

    assert list(selected.geometry.coords) == [(0.4, 0.4), (10.0, 0.0)]
    assert list(crossing.geometry.coords) == [(0.0, 0.0), (0.0, 10.0)]
    assert stats["optical_attachment_colocated"] == 1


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


def test_source_symbol_contact_is_not_vetoed_by_topology_partition():
    """Paper-space membership may break ties, not erase physical contact."""
    pbo = _feature(
        "4103011", Point(0, 0.2), "PBO",
        {
            "TYPE": "PBO",
            "TOPOLOGY_TREE_ROOT": "TREE-A",
        },
    )
    pbo.block_attrs_json = json.dumps({"symbol_bounds": [-0.5, -0.5, 0.5, 0.5]})
    physically_touched = _feature(
        "4203011", LineString([(-2, 0), (2, 0)]), "CABLE",
        {"TOPOLOGY_TREE_ROOT": "TREE-B", "CODE": "PHYSICAL"},
    )
    framework_only = _feature(
        "4203011", LineString([(-2, 1.0), (2, 1.0)]), "CABLE",
        {"TOPOLOGY_TREE_ROOT": "TREE-A", "CODE": "FRAMEWORK"},
    )

    stats = align_pbos_to_cables(
        [pbo, physically_touched, framework_only], max_distance=2.0,
    )

    assert stats["boundary_selected"] == 1
    assert pbo.fixed_props["CONNECTED_CABLE"] == "PHYSICAL"
    assert pbo.geometry.equals(Point(0, 0))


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


def test_shared_fat_pole_symbol_emits_one_mounted_point():
    cable = _feature(
        "4203011", LineString([(-2, 0), (0.2, 0), (2, 0)]), "CABLE",
        {"CAPACITE": 24},
    )
    cable.handle = "cable-source-handle"
    boite = _feature(
        "4103011", Point(0.2, 0), "FAT",
        {"TYPE": "FAT", "CONNECTED_CABLE_HANDLE": cable.handle},
    )
    boite.block_attrs_json = json.dumps({"symbol_bounds": [-1, -1, 1, 1]})
    pole = _feature(
        "4104011", Point(0, 0), "EXISTING POLE",
        {"TYPE": "APPUI", "CODE": "MR.DMPH.P104"},
    )
    stats = link_boites_to_pole_supports([cable, boite, pole])
    assert boite.geometry.equals(pole.geometry)
    assert cable.geometry.distance(boite.geometry) == 0
    assert boite.fixed_props["SUPPORT_POLE"] == "MR.DMPH.P104"
    assert boite.fixed_props["MOUNT_GEOMETRY_STATUS"] == "COLOCATED_ON_OPTICAL_CABLE"
    assert stats["source_overlap"] == stats["colocated"] == 1


def test_micro_gap_repair_requires_shared_framework_and_same_network():
    left = _feature(
        "4203011", LineString([(0, 0), (1, 0)]), "CABLE",
        {"TOPOLOGY_FRAMEWORK_IDS": "FDT-01:branch-a"},
    )
    right = _feature(
        "4203011", LineString([(1.03, 0), (2, 0)]), "CABLE",
        {"TOPOLOGY_FRAMEWORK_IDS": "FDT-01:branch-a"},
    )
    sling = _feature(
        "4203011", LineString([(1.02, 0), (1.02, 1)]), "CABLE",
        {
            "TOPOLOGY_FRAMEWORK_IDS": "FDT-01:branch-a",
            "TYPE_CABLE": "SLING_WIRE",
            "TOPOLOGY_ROLE": "NON_OPTICAL_SUPPORT",
        },
    )
    stats = heal_network_micro_gaps([left, right, sling], tolerance=0.05)
    assert stats["repaired_endpoints"] >= 1
    assert Point(list(left.geometry.coords)[-1]).distance(right.geometry) == 0
    assert sling.geometry.equals(LineString([(1.02, 0), (1.02, 1)]))


def test_indonesia_sling_normalization_clears_capacity_and_nearby_pole_code():
    sling = _feature(
        "4203011", LineString([(0, 0), (2, 0)]), "SLING WIRE",
        {"TYPE_CABLE": "SLING_WIRE", "CAPACITE": 48, "CODE": "P065"},
        "P065",
    )
    normalize_telecom_identifiers(
        [sling], [], "IDN-GOR", identifier_settings=DMPH_IDENTIFIER_SETTINGS,
    )
    assert sling.fixed_props["TOPOLOGY_ROLE"] == "NON_OPTICAL_SUPPORT"
    assert sling.fixed_props["CAPACITY_STATUS"] == "NOT_APPLICABLE"
    assert "CAPACITE" not in sling.fixed_props
    assert "CODE" not in sling.fixed_props and sling.instance_id is None
    assert sling.fixed_props["REJECTED_FALSE_CABLE_CODE"] == "P065"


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
    normalize_telecom_identifiers([pole], [], "AGA-ALB")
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


def test_generic_frame_without_zone_semantics_is_not_promoted():
    frame = CADPrimitive(
        handle="FRAME-1", entity_type="LWPOLYLINE", layer="FRAME",
        geometry=Polygon([(0, 0), (100, 0), (100, 100), (0, 100)]),
        is_closed=True, source_file="test.dxf",
    )
    site = _feature(
        "4102011", Point(50, 50), "SITE", {"CODE": "SITE-1"},
    )
    features = [site]
    reviews = []

    stats = derive_service_zones(
        features, [frame], "TEST", "test.dxf", None,
        minimum_area=1000.0,
        review_features=reviews,
        promote_validated_candidates=False,
    )

    assert stats["status"] == "not_detected"
    assert all(
        item.standard_code not in {"4304011", "4305011"}
        for item in features
    )
    assert reviews == []
