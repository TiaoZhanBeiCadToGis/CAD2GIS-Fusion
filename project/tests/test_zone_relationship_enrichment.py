from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

from cad2gis.field_evidence import evidence_for
from fusion_test_helpers import feature


CONFIG = {
    "enabled": True,
    "split_multi_root_zpm": True,
    "single_nro_fallback": True,
    "single_pm_fallback": True,
    "pm_site_types": ["PM", "FDT", "SRO"],
    "decision_source": "USER_APPROVED_ZONE_RELATIONSHIP_20260905",
}


def apply(items, config=CONFIG):
    from cad2gis.zone_relationship_enrichment import enrich_zone_relationships

    return enrich_zone_relationships(items, config)


def _two_root_fixture():
    parent = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)])
    zpm = feature("ZPM", "ZPM-PARENT", parent, {
        "CODE": "IDN-GOR",
        "REF_PLAQUE": "IDN-GOR",
        "REF_NRO": "NRO-IDN-GOR",
    })
    znro = feature("ZNRO", "ZNRO-1", parent, {
        "CODE": "IDN-GOR",
        "REF_PLAQUE": "IDN-GOR",
        "REF_NRO": "NRO-IDN-GOR",
    })
    sites = [
        feature("SITE", "SITE-1", Point(2, 5), {"CODE": "FDT-01", "TYPE": "FDT"}),
        feature("SITE", "SITE-2", Point(8, 5), {"CODE": "FDT-02", "TYPE": "FDT"}),
    ]
    boxes = [
        feature("BOITE", "BOX-1", Point(3, 5), {
            "CODE": "B01", "TYPE": "FAT", "REF_PM": "FDT-01",
            "CODE_PTC": "P01", "CABLE_AMONT": "C01",
        }),
        feature("BOITE", "BOX-2", Point(7, 5), {
            "CODE": "B02", "TYPE": "FAT", "REF_PM": "FDT-02",
            "CODE_PTC": "P02", "CABLE_AMONT": "C02",
        }),
    ]
    cables = [
        feature("CABLE", "CABLE-1", LineString([(2, 5), (3, 5)]), {
            "CODE": "C01", "REF_PM": "FDT-01", "ORIGINE": "FDT-01",
            "EXTREMITE": "B01", "CODE_INFRA": "I01",
        }),
        feature("CABLE", "CABLE-2", LineString([(8, 5), (7, 5)]), {
            "CODE": "C02", "REF_PM": "FDT-02", "ORIGINE": "FDT-02",
            "EXTREMITE": "B02", "CODE_INFRA": "I02",
        }),
    ]
    homes = [
        feature("IMB", "HOME-1", Point(3, 6), {
            "CODE": "H01", "BPE_CODE": "B01", "NB_LOC_RES": 2,
        }),
        feature("IMB", "HOME-2", Point(7, 6), {
            "CODE": "H02", "BPE_CODE": "B02", "NB_LOC_RES": 3,
        }),
    ]
    poles = [
        feature("PTECH", "POLE-1", Point(3, 5), {"CODE": "P01"}),
        feature("PTECH", "POLE-2", Point(7, 5), {"CODE": "P02"}),
    ]
    infrastructure = [
        feature("INFRASTRUCTURE", "INFRA-1", LineString([(2, 5), (3, 5)]), {
            "CODE": "I01", "ORIGINE": "P01", "EXTREMITE": "P02",
        }),
        feature("INFRASTRUCTURE", "INFRA-2", LineString([(8, 5), (7, 5)]), {
            "CODE": "I02", "ORIGINE": "P02", "EXTREMITE": "P01",
        }),
    ]
    return [zpm, znro, *sites, *boxes, *cables, *homes, *poles, *infrastructure], parent


def test_splits_one_parent_zpm_into_one_nonoverlapping_zone_per_service_root():
    items, parent = _two_root_fixture()

    report = apply(items)

    zones = sorted(
        (item for item in items if item.feature_type == "ZPM"),
        key=lambda item: item.fixed_props["CODE"],
    )
    assert [zone.fixed_props["CODE"] for zone in zones] == ["FDT-01", "FDT-02"]
    assert [zone.fixed_props["REF_SRO"] for zone in zones] == ["FDT-01", "FDT-02"]
    assert [zone.fixed_props["REF_PM"] for zone in zones] == ["FDT-01", "FDT-02"]
    assert all(zone.fixed_props["REF_PLAQUE"] == "IDN-GOR" for zone in zones)
    assert all(zone.fixed_props["REF_NRO"] == "NRO-IDN-GOR" for zone in zones)
    assert zones[0].geometry.intersection(zones[1].geometry).area < 1e-9
    assert unary_union([zone.geometry for zone in zones]).symmetric_difference(parent).area < 1e-9
    assert zones[0].geometry.covers(Point(2, 5))
    assert zones[0].geometry.covers(Point(3, 6))
    assert zones[1].geometry.covers(Point(8, 5))
    assert zones[1].geometry.covers(Point(7, 6))
    assert [zone.fixed_props["NB_PRISES"] for zone in zones] == [2, 3]
    assert evidence_for(zones[0], "CODE").evidence_level == "TOPOLOGY_STRICT"
    assert report["split_zpm"] == 2


def test_propagates_zone_identity_through_existing_network_relations():
    items, _ = _two_root_fixture()

    apply(items)

    for item in items:
        layer = item.feature_type
        if layer in {"SITE", "BOITE", "CABLE"}:
            assert item.fixed_props["REF_PLAQUE"] == "IDN-GOR"
            assert item.fixed_props["REF_NRO"] == "NRO-IDN-GOR"
        elif layer in {"IMB", "PTECH", "INFRASTRUCTURE"}:
            assert item.fixed_props["REF_PLAQUE"] == "IDN-GOR"
    boxes = {item.fixed_props.get("CODE"): item for item in items if item.feature_type == "BOITE"}
    assert boxes["B01"].fixed_props["REF_PM"] == "FDT-01"
    assert boxes["B02"].fixed_props["REF_PM"] == "FDT-02"
    cable = next(item for item in items if item.handle == "CABLE-1")
    assert evidence_for(cable, "REF_NRO").evidence_level == "TOPOLOGY_STRICT"


def test_conflicting_root_relations_do_not_create_a_pm_reference():
    zpm1 = feature("ZPM", "Z1", Polygon([(0, 0), (5, 0), (5, 5), (0, 5)]), {
        "CODE": "FDT-01", "REF_SRO": "FDT-01", "REF_PM": "FDT-01",
        "REF_PLAQUE": "P", "REF_NRO": "N",
    })
    zpm2 = feature("ZPM", "Z2", Polygon([(5, 0), (10, 0), (10, 5), (5, 5)]), {
        "CODE": "FDT-02", "REF_SRO": "FDT-02", "REF_PM": "FDT-02",
        "REF_PLAQUE": "P", "REF_NRO": "N",
    })
    sites = [
        feature("SITE", "S1", Point(1, 1), {"CODE": "FDT-01", "TYPE": "FDT"}),
        feature("SITE", "S2", Point(9, 1), {"CODE": "FDT-02", "TYPE": "FDT"}),
    ]
    cable = feature("CABLE", "C", LineString([(1, 1), (9, 1)]), {
        "CODE": "C01", "ORIGINE": "FDT-01", "EXTREMITE": "FDT-02",
    })
    items = [zpm1, zpm2, *sites, cable]

    report = apply(items)

    assert "REF_PM" not in cable.fixed_props
    assert any(
        row["handle"] == "C" and row["field"] == "REF_PM"
        and row["reason"] == "CONFLICTING_SERVICE_ROOTS"
        for row in report["unresolved"]
    )


def test_single_root_zone_relation_corroborates_existing_ref_sro_with_evidence():
    site = feature(
        "SITE", "SITE-1", Point(1, 1),
        {"CODE": "PM-01", "TYPE": "PM"},
    )
    zone = feature(
        "ZPM", "ZPM-1", Polygon([(0, 0), (2, 0), (2, 2), (0, 2)]),
        {
            "CODE": "PM-01",
            "REF_PLAQUE": "PLAQUE-01",
            "REF_NRO": "NRO-01",
            "REF_SRO": "PM-01",
            "REF_PM": "PM-01",
        },
    )

    apply([site, zone])

    assert evidence_for(zone, "REF_SRO").evidence_level == "TOPOLOGY_STRICT"
    assert evidence_for(zone, "REF_PM").evidence_level == "TOPOLOGY_STRICT"
