import json

from shapely.geometry import LineString, Point, Polygon

from cad2gis.models import GISFeature
from cad2gis.rooted_network_delivery import (
    connect_fdt_sites_to_owned_cables,
    finalize_rooted_network_delivery,
    promote_fdt_devices_to_sites,
    quarantine_unresolved_rooted_features,
    root_device_ownership_geometry,
)


def _feature(layer, handle, geometry, props=None):
    codes = {
        "SITE": "4102011", "BOITE": "4103011", "IMB": "4101011",
        "CABLE": "4203011", "INFRASTRUCTURE": "4204011", "ZPM": "4304011",
    }
    return GISFeature(
        handle=handle, feature_type=layer, standard_code=codes[layer],
        geometry=geometry, layer=layer, fixed_props=props or {},
    )


def test_all_fdt_devices_are_promoted_without_project_or_uniqueness_dependency():
    first_footprint = Polygon([(-1, -1), (1, -1), (1, 1), (-1, 1)])
    first = _feature(
        "BOITE", "UNSEEN-HANDLE-77", first_footprint,
        {"TYPE": "FDT", "CODE": "FDT-NET-01", "ORIGINAL_ID": "Rack source 77"},
    )
    second = _feature(
        "BOITE", "UNSEEN-HANDLE-88", Point(100, 0),
        {"TYPE": "RACK", "CODE": "FDT-NET-02"},
    )
    ordinary_box = _feature(
        "BOITE", "UNSEEN-HANDLE-99", Point(50, 0),
        {"TYPE": "PBO", "CODE": "PBO-NET-01"},
    )

    report = promote_fdt_devices_to_sites([first, second, ordinary_box])

    assert report["status"] == "PROMOTED"
    assert report["matches"] == 2
    assert report["promoted"] == 2
    assert {item.layer for item in (first, second)} == {"SITE"}
    assert {item.standard_code for item in (first, second)} == {"4102011"}
    assert first.fixed_props["ORIGINAL_ID"] == "Rack source 77"
    assert first.fixed_props["SITE_SOURCE_FOOTPRINT_WKT"] == first_footprint.wkt
    assert first.fixed_props["CLASSIFICATION_SOURCE"] == "FDT_IS_SITE"
    assert first.fixed_props["TYPE"] == "FDT"
    assert second.fixed_props["TYPE"] == "FDT"
    assert ordinary_box.layer == "BOITE"


def test_all_owned_optical_cables_converge_on_each_fdt_site_point():
    first = _feature(
        "BOITE", "FDT-A", Polygon([(-1, -1), (1, -1), (1, 1), (-1, 1)]),
        {"TYPE": "FDT", "CODE": "FDT-A"},
    )
    second = _feature(
        "BOITE", "FDT-B", Polygon([(99, -1), (101, -1), (101, 1), (99, 1)]),
        {"TYPE": "FDT", "CODE": "FDT-B"},
    )
    cables = [
        _feature("CABLE", "A-LEFT", LineString([(-1, 0), (-20, 0)])),
        _feature("CABLE", "A-RIGHT", LineString([(1, 0.5), (20, 0.5)])),
        _feature("CABLE", "B-LEFT", LineString([(99, 0), (80, 0)])),
        _feature(
            "CABLE", "NON-OPTICAL", LineString([(101, 0), (120, 0)]),
            {"TYPE_CABLE": "SLING_WIRE", "TOPOLOGY_ROLE": "NON_OPTICAL_SUPPORT"},
        ),
    ]

    promote_fdt_devices_to_sites([first, second, *cables])
    report = connect_fdt_sites_to_owned_cables(
        [first, second, *cables], contact_tolerance=0.1,
    )

    assert report["sites"] == 2
    assert report["connected_cables"] == 3
    assert report["rewired_endpoints"] == 3
    assert first.geometry.equals(Point(0, 0))
    assert second.geometry.equals(Point(100, 0))
    assert [tuple(cable.geometry.coords[0]) for cable in cables[:3]] == [
        (0.0, 0.0), (0.0, 0.0), (100.0, 0.0),
    ]
    assert tuple(cables[3].geometry.coords[0]) == (101.0, 0.0)
    assert cables[0].fixed_props["ORIGINE"] == "FDT-A"
    assert cables[1].fixed_props["ORIGINE"] == "FDT-A"
    assert cables[2].fixed_props["ORIGINE"] == "FDT-B"
    assert first.fixed_props["CONNECTED_CABLE_COUNT"] == 2
    assert first.fixed_props["SITE_SOURCE_PORT_COUNT"] == 2
    assert json.loads(first.fixed_props["SITE_SOURCE_PORTS"])[0]["cable_handle"]


def test_root_ownership_uses_preserved_source_footprint_not_display_point():
    root = _feature(
        "SITE", "ROOT", Point(5, 5),
        {"SITE_SOURCE_FOOTPRINT_WKT": "POLYGON ((0 0, 2 0, 2 2, 0 2, 0 0))"},
    )

    geometry = root_device_ownership_geometry(root)

    assert geometry.geom_type == "Polygon"
    assert geometry.bounds == (0.0, 0.0, 2.0, 2.0)


def test_existing_type_cable_without_unique_root_is_not_role_evidence():
    roots = [
        _feature("SITE", "S1", Point(0, 0), {"CODE": "S1"}),
        _feature("SITE", "S2", Point(0, 1), {"CODE": "S2"}),
    ]
    cable = _feature(
        "CABLE", "C1", LineString([(0, 0), (10, 0)]),
        {"TYPE_CABLE": "TRANSPORT", "CODE": "STALE"},
    )
    boite = _feature(
        "BOITE", "B1", Point(10, 0), {"TYPE": "PBO", "CODE": "B1"},
    )

    result = finalize_rooted_network_delivery([*roots, boite, cable], "TEST")

    assert result["unresolved_cables"] == ["C1"]
    assert "CODE" not in cable.fixed_props
    assert "ORIGINE" not in cable.fixed_props
    assert "EXTREMITE" not in cable.fixed_props


def test_pbo_to_colocated_imb_does_not_manufacture_zero_length_drop():
    site = _feature("SITE", "S1", Point(0, 0), {"CODE": "S1"})
    pbo = _feature(
        "BOITE", "B1", Point(10, 0), {"TYPE": "PBO", "CODE": "B1"},
    )
    imb = _feature("IMB", "I1", Point(10, 0), {"ORIGINAL_ID": "IMM-1"})
    cable = _feature("CABLE", "C1", LineString([(0, 0), (10, 0)]))
    features = [site, pbo, imb, cable]

    finalize_rooted_network_delivery(features, "TEST")

    delivered_cables = [
        item for item in features if item.standard_code == "4203011"
    ]
    assert delivered_cables == [cable]
    assert cable.geometry.length == 10.0


def test_rooted_delivery_accepts_arbitrary_project_code_and_preserves_imm():
    site = _feature("SITE", "ROOT", Point(0, 0), {"CODE": "Source rack"})
    bpe = _feature("BOITE", "BPE", Point(10, 0), {"CODE": "BJ-01", "TYPE": "BPE"})
    pbo = _feature("BOITE", "PBO", Point(20, 0), {"CODE": "PB242", "TYPE": "PBO"})
    imb = _feature(
        "IMB", "IMB", Point(30, 0),
        {"CODE": "IMM-01", "ORIGINAL_ID": "IMM-01", "NOM_BATIMENT": "Imm 01"},
    )
    cables = [
        _feature("CABLE", "T", LineString([(10, 0), (0, 0)])),
        _feature("CABLE", "D", LineString([(20, 0), (10, 0)])),
        _feature("CABLE", "R", LineString([(30, 0), (20, 0)])),
    ]

    report = finalize_rooted_network_delivery(
        [site, bpe, pbo, imb, *cables], project_code="NET-ZONE-01",
    )

    assert report["unresolved_cables"] == []
    assert site.fixed_props["CODE"] == "NET-ZONE-01"
    assert imb.fixed_props["ORIGINAL_ID"] == "IMM-01"
    assert imb.fixed_props["CODE"] == "NET-ZONE-01-BAT-0001"
    assert [cable.fixed_props["TYPE_CABLE"] for cable in cables] == [
        "TRANSPORT", "DISTRIBUTION", "RACCORDEMENT",
    ]
    assert all("REF_PM" not in item.fixed_props for item in [bpe, pbo, *cables])


def test_fdt_distribution_hub_does_not_turn_site_cables_into_transport():
    site = _feature(
        "SITE", "ROOT", Point(0, 0),
        {"CODE": "FDT-01", "TYPE": "FDT", "EQUIPMENT_TYPE": "FDT"},
    )
    bpe = _feature("BOITE", "BPE", Point(10, 0), {"CODE": "BJ-01", "TYPE": "BPE"})
    pbo = _feature("BOITE", "PBO", Point(20, 0), {"CODE": "PB-01", "TYPE": "PBO"})
    cables = [
        _feature("CABLE", "C1", LineString([(0, 0), (10, 0)])),
        _feature("CABLE", "C2", LineString([(10, 0), (20, 0)])),
    ]

    finalize_rooted_network_delivery([site, bpe, pbo, *cables], "NET")

    assert [item.fixed_props["TYPE_CABLE"] for item in cables] == [
        "DISTRIBUTION", "DISTRIBUTION",
    ]
    assert [item.fixed_props["CODE"].split("-", 1)[0] for item in cables] == [
        "CDI", "CDI",
    ]


def test_rooted_delivery_writes_ref_pm_only_for_explicit_pm_site():
    site = _feature("SITE", "ROOT", Point(0, 0), {"CODE": "Source PM", "TYPE": "PM"})
    pbo = _feature("BOITE", "PBO", Point(10, 0), {"CODE": "PB1", "TYPE": "PBO"})
    cable = _feature("CABLE", "D", LineString([(0, 0), (10, 0)]))

    finalize_rooted_network_delivery(
        [site, pbo, cable], project_code="UNSEEN-NETWORK",
    )

    assert pbo.fixed_props["REF_PM"] == "UNSEEN-NETWORK"
    assert cable.fixed_props["REF_PM"] == "UNSEEN-NETWORK"


def test_source_imm_identity_survives_an_unresolved_service_relation():
    imb = _feature(
        "IMB", "IMB-SOURCE", Point(1, 2),
        {
            "CODE": "IMM-08",
            "TYPE_BATIMENT": "IMMEUBLE",
            "LABEL_SOURCE": "SOURCE_TEXT_IMM",
            "SEMANTIC_STATUS": "SOURCE_LABEL_RELATION_UNRESOLVED",
        },
    )
    formal = [imb]
    review = []

    counts = quarantine_unresolved_rooted_features(formal, review)

    assert counts["IMB"] == 0
    assert formal == [imb]
    assert not review
    assert "BPE_CODE" not in imb.fixed_props
    assert imb.fixed_props["REVIEW_STATUS"] == "PENDING"
    assert imb.fixed_props["REVIEW_REASON"] == "NO_VALID_SERVICE_BOITE_REFERENCE"
