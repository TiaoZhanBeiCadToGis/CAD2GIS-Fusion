import json

from shapely.geometry import LineString, Point, Polygon

from cad2gis.aga_delivery import (
    finalize_aga_delivery,
    quarantine_unresolved_aga_features,
    rebuild_formal_aga_infrastructure,
)
from cad2gis.models import GISFeature


def _feature(layer, handle, geometry, props=None):
    codes = {
        "SITE": "4102011", "BOITE": "4103011", "IMB": "4101011",
        "CABLE": "4203011", "INFRASTRUCTURE": "4204011", "ZPM": "4304011",
    }
    return GISFeature(
        handle=handle, feature_type=layer, standard_code=codes[layer],
        geometry=geometry, layer=layer, fixed_props=props or {},
    )


def test_aga_identity_direction_and_references_are_rebuilt_from_site_root():
    site = _feature("SITE", "SITE-H", Point(0, 0), {"CODE": "Rack 01"})
    bpe = _feature("BOITE", "BPE-H", Point(10, 0), {"CODE": "BJ-01", "TYPE": "BPE"})
    pbo = _feature("BOITE", "PBO-H", Point(20, 0), {"CODE": "PB242", "TYPE": "PBO"})
    imb = _feature("IMB", "IMB-H", Point(30, 0), {"CODE": "IMM-01", "NOM_BATIMENT": "Imm 01"})
    # Deliberately digitized downstream-to-upstream.
    transport = _feature("CABLE", "C-TRANSPORT", LineString([(10, 0), (0, 0)]), {"CAPACITE": 144})
    distribution = _feature("CABLE", "C-DIST", LineString([(20, 0), (10, 0)]), {"CAPACITE": 48})
    raccordement = _feature("CABLE", "C-RACC", LineString([(30, 0), (20, 0)]), {})
    zpm = _feature("ZPM", "ZPM-H", Point(0, 0).buffer(50), {})
    features = [site, bpe, pbo, imb, transport, distribution, raccordement, zpm]

    report = finalize_aga_delivery(features, "AGA-ALB-TR2")

    assert site.fixed_props["CODE"] == "AGA-ALB-TR2"
    assert zpm.fixed_props["CODE"] == "AGA-ALB-TR2"
    assert zpm.fixed_props["REF_SRO"] == "AGA-ALB-TR2"
    assert bpe.fixed_props["ORIGINAL_ID"] == "BJ-01"
    assert bpe.fixed_props["CODE"] == "BPE-AGA-ALB-TR2-01"
    assert pbo.fixed_props["ORIGINAL_ID"] == "PB242"
    assert pbo.fixed_props["CODE"] == "PBO-AGA-ALB-TR2-242"
    assert imb.fixed_props["ORIGINAL_ID"] == "IMM-01"
    assert imb.fixed_props["CODE"] == "AGA-ALB-TR2-BAT-0001"

    assert transport.fixed_props["TYPE_CABLE"] == "TRANSPORT"
    assert transport.fixed_props["CODE"].startswith("CTR-AGA-ALB-TR2-")
    assert transport.fixed_props["ORIGINE"] == "AGA-ALB-TR2"
    assert transport.fixed_props["EXTREMITE"] == bpe.fixed_props["CODE"]
    assert distribution.fixed_props["TYPE_CABLE"] == "DISTRIBUTION"
    assert distribution.fixed_props["CODE"].startswith("CDI-AGA-ALB-TR2-")
    assert distribution.fixed_props["ORIGINE"] == bpe.fixed_props["CODE"]
    assert distribution.fixed_props["EXTREMITE"] == pbo.fixed_props["CODE"]
    assert raccordement.fixed_props["TYPE_CABLE"] == "RACCORDEMENT"
    assert raccordement.fixed_props["CODE"].startswith("CDR-AGA-ALB-TR2-")
    assert raccordement.fixed_props["ORIGINE"] == pbo.fixed_props["CODE"]
    assert raccordement.fixed_props["EXTREMITE"] == imb.fixed_props["CODE"]
    assert bpe.fixed_props["REF_PM"] == "AGA-ALB-TR2"
    assert pbo.fixed_props["REF_PM"] == "AGA-ALB-TR2"
    assert pbo.fixed_props["CABLE_AMONT"] == distribution.fixed_props["CODE"]
    assert imb.fixed_props["BPE_CODE"] == pbo.fixed_props["CODE"]
    assert report["unresolved_cables"] == []


def test_rack_footprint_becomes_one_site_node_and_preserves_all_source_ports():
    footprint = Polygon([(-1, -1), (1, -1), (1, 1), (-1, 1)])
    site = _feature(
        "SITE", "RACK", footprint,
        {"CODE": "Rack 01", "ORIGINAL_TYPE": "FDT", "TOPOLOGY_PORT_COUNT": 2},
    )
    left = _feature("BOITE", "BJ-01", Point(-10, -0.5), {"CODE": "BJ-01", "TYPE": "BPE"})
    right = _feature("BOITE", "BJ-02", Point(10, 0.5), {"CODE": "BJ-02", "TYPE": "BPE"})
    cable_left = _feature("CABLE", "C-LEFT", LineString([(-1, -0.5), (-10, -0.5)]), {})
    cable_right = _feature("CABLE", "C-RIGHT", LineString([(1, 0.5), (10, 0.5)]), {})
    features = [site, left, right, cable_left, cable_right]

    report = finalize_aga_delivery(features, "AGA-ALB-TR2", endpoint_tolerance=1e-8)

    assert site.geometry.equals(Point(0, 0))
    assert site.fixed_props["SITE_SOURCE_FOOTPRINT_WKT"] == footprint.wkt
    assert site.fixed_props["SITE_SOURCE_PORT_COUNT"] == 2
    ports = json.loads(site.fixed_props["SITE_SOURCE_PORTS"])
    assert {(item["x"], item["y"]) for item in ports} == {(-1.0, -0.5), (1.0, 0.5)}
    assert Point(cable_left.geometry.coords[0]).equals(site.geometry)
    assert Point(cable_right.geometry.coords[0]).equals(site.geometry)
    assert cable_left.fixed_props["SOURCE_SITE_PORT"] == [-1.0, -0.5]
    assert cable_right.fixed_props["SOURCE_SITE_PORT"] == [1.0, 0.5]
    assert report["site_logical_node"]["rewired_cable_endpoints"] == 2
    assert report["unresolved_cables"] == []

    # The finalizer is deliberately invoked twice by the project-profile
    # workflow; the second pass must not lose port evidence or change geometry.
    second = finalize_aga_delivery(features, "AGA-ALB-TR2", endpoint_tolerance=1e-8)
    assert second["site_logical_node"]["rewired_cable_endpoints"] == 0
    assert json.loads(site.fixed_props["SITE_SOURCE_PORTS"]) == ports


def test_cable_codes_are_stable_by_handle_not_input_order():
    def make(order):
        site = _feature("SITE", "SITE", Point(0, 0), {"CODE": "ROOT"})
        b1 = _feature("BOITE", "B1", Point(10, 0), {"CODE": "BJ-01", "TYPE": "BPE"})
        b2 = _feature("BOITE", "B2", Point(0, 10), {"CODE": "BJ-02", "TYPE": "BPE"})
        cables = {
            "H-B": _feature("CABLE", "H-B", LineString([(0, 0), (0, 10)]), {}),
            "H-A": _feature("CABLE", "H-A", LineString([(0, 0), (10, 0)]), {}),
        }
        result = [site, b1, b2] + [cables[key] for key in order]
        finalize_aga_delivery(result, "AGA-ALB-TR2")
        return {item.handle: item.fixed_props["CODE"] for item in cables.values()}

    assert make(["H-A", "H-B"]) == make(["H-B", "H-A"])


def test_rooted_tree_reaches_branch_from_boite_inside_upstream_cable():
    site = _feature("SITE", "SITE", Point(0, 0), {"CODE": "Rack 01"})
    branch_bpe = _feature("BOITE", "BJ-05", Point(10, 0), {"CODE": "BJ-05", "TYPE": "BPE"})
    trunk_end = _feature("BOITE", "BJ-06", Point(30, 0), {"CODE": "BJ-06", "TYPE": "BPE"})
    middle_pbo = _feature("BOITE", "PB252", Point(10, 10), {"CODE": "PB252", "TYPE": "PBO"})
    branch_end = _feature("BOITE", "PB251", Point(10, 20), {"CODE": "PB251", "TYPE": "PBO"})
    trunk = _feature("CABLE", "TRUNK", LineString([(0, 0), (30, 0)]), {})
    branch = _feature("CABLE", "BRANCH", LineString([(10, 0), (10, 20)]), {})
    features = [site, branch_bpe, trunk_end, middle_pbo, branch_end, trunk, branch]

    report = finalize_aga_delivery(features, "AGA-ALB-TR2", endpoint_tolerance=1e-8)

    assert report["unresolved_cables"] == []
    assert branch.fixed_props["TOPOLOGY_STATUS"] == "ROOT_ORIENTED"
    assert branch.fixed_props["ORIGINE"] == "BPE-AGA-ALB-TR2-05"
    assert branch.fixed_props["EXTREMITE"] == "PBO-AGA-ALB-TR2-251"
    assert middle_pbo.fixed_props["CABLE_AMONT"] == branch.fixed_props["CODE"]
    assert middle_pbo.fixed_props["CONNECTED_CABLES"] == f'["{branch.fixed_props["CODE"]}"]'


def test_imb_references_last_pbo_on_access_cable_not_upstream_bpe():
    site = _feature("SITE", "SITE", Point(0, 0), {"CODE": "Rack 01"})
    bpe = _feature("BOITE", "BJ-01", Point(10, 0), {"CODE": "BJ-01", "TYPE": "BPE"})
    terminal_pbo = _feature("BOITE", "PB231", Point(28, 0), {"CODE": "PB231", "TYPE": "PBO"})
    imb = _feature(
        "IMB", "IMB-06", Point(30, 0),
        {"CODE": "IMM-06", "NOM_BATIMENT": "Imm 06", "ACCESS_CABLE_HANDLE": "DROP"},
    )
    feeder = _feature("CABLE", "FEEDER", LineString([(0, 0), (10, 0)]), {})
    drop = _feature("CABLE", "DROP", LineString([(10, 0), (30, 0)]), {})
    features = [site, bpe, terminal_pbo, imb, feeder, drop]

    finalize_aga_delivery(features, "AGA-ALB-TR2", endpoint_tolerance=1e-8)

    assert imb.fixed_props["BPE_CODE"] == "PBO-AGA-ALB-TR2-231"
    assert imb.fixed_props["SERVICE_BOITE_EVIDENCE"] == "LAST_PBO_ON_ACCESS_CABLE"
    assert imb.fixed_props["SERVICE_BOITE_DISTANCE"] == 2.0


def test_building_service_handle_drives_reference_and_logical_drop_endpoint():
    site = _feature("SITE", "SITE", Point(0, 0), {"CODE": "Rack 01"})
    bpe = _feature("BOITE", "BJ-01", Point(10, 0), {"CODE": "BJ-01", "TYPE": "BPE"})
    terminal_pbo = _feature("BOITE", "PB231", Point(28, 0), {"CODE": "PB231", "TYPE": "PBO"})
    imb = _feature(
        "IMB", "IMB-06", Point(28, 0),
        {
            "CODE": "IMM-06", "NOM_BATIMENT": "Imm 06",
            "ACCESS_CABLE_HANDLE": "DROP",
            "SERVICE_BOITE_SOURCE_HANDLE": "PB231",
        },
    )
    feeder = _feature("CABLE", "FEEDER", LineString([(0, 0), (10, 0)]), {})
    # The physical route continues beyond the terminal BOITE symbol.  The
    # building relation is semantic evidence; geometry is not shortened.
    drop = _feature("CABLE", "DROP", LineString([(10, 0), (30, 0)]), {})
    features = [site, bpe, terminal_pbo, imb, feeder, drop]

    report = finalize_aga_delivery(features, "AGA-ALB-TR2", endpoint_tolerance=1e-8)

    assert report["unresolved_cables"] == []
    assert drop.geometry.equals(LineString([(10, 0), (30, 0)]))
    assert drop.fixed_props["TYPE_CABLE"] == "RACCORDEMENT"
    assert drop.fixed_props["EXTREMITE"] == imb.fixed_props["CODE"]
    assert imb.fixed_props["BPE_CODE"] == terminal_pbo.fixed_props["CODE"]
    assert imb.fixed_props["SERVICE_BOITE_EVIDENCE"] == "BUILDING_FACE_LAST_BOITE"


def test_unresolved_cables_carriers_and_unserved_imbs_are_review_only():
    service_boite = _feature("BOITE", "B-OK", Point(0, 0), {"CODE": "PBO-X", "TYPE": "PBO"})
    valid_cable = _feature(
        "CABLE", "C-OK", LineString([(0, 0), (0, 1)]),
        {"CODE": "CDR-X", "ORIGINE": "PBO-X", "EXTREMITE": "BAT-X", "TOPOLOGY_STATUS": "ROOT_ORIENTED"},
    )
    valid_imb = _feature("IMB", "I-OK", Point(0, 0), {"CODE": "AGA-ALB-TR2-BAT-0001", "BPE_CODE": "PBO-X"})
    bad_imb = _feature("IMB", "I-BAD", Point(1, 0), {"CODE": "AGA-ALB-TR2-BAT-0002"})
    bad_cable = _feature("CABLE", "C-BAD", LineString([(1, 0), (2, 0)]), {"TOPOLOGY_STATUS": "REVIEW_UNRESOLVED_ROOT_DIRECTION"})
    bad_infra = _feature(
        "INFRASTRUCTURE", "INF-C-BAD", LineString([(1, 0), (2, 0)]),
        {"SOURCE_CABLE_HANDLE": "C-BAD"},
    )
    formal = [service_boite, valid_imb, valid_cable, bad_imb, bad_cable, bad_infra]
    review = []
    stats = quarantine_unresolved_aga_features(formal, review)
    assert formal == [service_boite, valid_imb, valid_cable]
    assert stats == {"BOITE": 0, "IMB": 1, "CABLE": 1, "INFRASTRUCTURE": 1}
    assert {item.layer for item in review} == {"IMB_REVIEW", "CABLE_REVIEW", "INFRASTRUCTURE_REVIEW"}
    assert all(item.fixed_props["REVIEW_STATUS"] == "PENDING" for item in review)


def test_confirmed_aga_boite_identities_stay_formal_when_topology_needs_review():
    confirmed_specs = [
        ("BJ-05", "BPE-AGA-ALB-TR2-05", "BPE"),
        ("BJ-07", "BPE-AGA-ALB-TR2-07", "BPE"),
        ("PB251", "PBO-AGA-ALB-TR2-251", "PBO"),
        ("PB252", "PBO-AGA-ALB-TR2-252", "PBO"),
        ("PB311", "PBO-AGA-ALB-TR2-311", "PBO"),
        ("PB312", "PBO-AGA-ALB-TR2-312", "PBO"),
        ("PB321", "PBO-AGA-ALB-TR2-321", "PBO"),
        ("PB322", "PBO-AGA-ALB-TR2-322", "PBO"),
        ("PB331", "PBO-AGA-ALB-TR2-331", "PBO"),
        ("PB332", "PBO-AGA-ALB-TR2-332", "PBO"),
    ]
    confirmed = [
        _feature(
            "BOITE", source_id, Point(index, 0),
            {
                "ORIGINAL_ID": source_id,
                "CODE": code,
                "TYPE": boite_type,
            },
        )
        for index, (source_id, code, boite_type) in enumerate(confirmed_specs, 1)
    ]
    unconfirmed = _feature(
        "BOITE", "UNCONFIRMED", Point(99, 0),
        {"ORIGINAL_ID": "PB999", "CODE": "PBO-AGA-ALB-TR2-999", "TYPE": "PBO"},
    )
    formal = [*confirmed, unconfirmed]
    review = []

    stats = quarantine_unresolved_aga_features(formal, review)

    assert formal == confirmed
    assert stats == {"BOITE": 1, "IMB": 0, "CABLE": 0, "INFRASTRUCTURE": 0}
    assert review == [unconfirmed]
    assert unconfirmed.layer == "BOITE_REVIEW"
    for boite in confirmed:
        assert boite.layer == "BOITE"
        assert boite.standard_code == "4103011"
        assert boite.fixed_props["REVIEW_STATUS"] == "PENDING"
        assert boite.fixed_props["REVIEW_REASON"] == "NO_ROOT_ORIENTED_FORMAL_CABLE"


def test_infrastructure_is_rebuilt_only_from_post_quarantine_formal_cables():
    site = _feature("SITE", "SITE", Point(0, 0), {"CODE": "AGA-ALB-TR2"})
    bpe = _feature("BOITE", "BPE", Point(10, 0), {"CODE": "BJ-01", "TYPE": "BPE"})
    cable = _feature("CABLE", "C-GOOD", LineString([(0, 0), (10, 0)]), {})
    mixed = _feature(
        "INFRASTRUCTURE", "INF-MIXED", LineString([(0, 0), (20, 0)]),
        {
            "SEMANTIC_STATUS": "DERIVED_CONFIRMED_ENCASEMENT",
            "SOURCE_CABLE_HANDLES": '["C-GOOD", "C-REMOVED"]',
        },
    )
    features = [site, bpe, cable, mixed]

    stats = rebuild_formal_aga_infrastructure(features)

    infrastructure = [item for item in features if item.layer == "INFRASTRUCTURE"]
    assert stats == {"discarded_pre_quarantine": 1, "rebuilt_formal": 1}
    assert len(infrastructure) == 1
    assert infrastructure[0].geometry.equals(cable.geometry)
    assert infrastructure[0].fixed_props["SOURCE_CABLE_HANDLES"] == '["C-GOOD"]'
    assert infrastructure[0].fixed_props["CODE"].startswith("INF-AGA-ALB-TR2-")
    assert "CODE_INFRA" not in cable.fixed_props
