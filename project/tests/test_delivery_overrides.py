from __future__ import annotations

from shapely.geometry import LineString

from cad2gis.delivery_overrides import apply_delivery_class_overrides
from cad2gis.models import GISFeature


SLING_OVERRIDE = {
    "SLING_WIRE": {
        "from_layer": "CABLE",
        "target_layer": "INFRASTRUCTURE",
        "target_standard_code": "4204011",
        "target_type": "AERIEN",
        "topology_role": "PHYSICAL_SUPPORT",
    }
}


def _line(handle: str, props: dict) -> GISFeature:
    return GISFeature(
        handle=handle,
        feature_type="CABLE",
        standard_code="4203011",
        layer="CABLE",
        source_file="gorontalo.dwg",
        geometry=LineString([(0, 0), (10, 0)]),
        fixed_props=props,
    )


def test_sling_wire_becomes_aerial_infrastructure_without_optical_fields() -> None:
    sling = _line("SL-01", {
        "TYPE_CABLE": "SLING_WIRE",
        "CAPACITE": 48,
        "NB_FIBRE_UTIL": 12,
        "NB_FIBRE_DISP": 36,
        "ORIGINE": "PBO-01",
        "EXTREMITE": "IMB-01",
        "SOURCE_LAYER": "SLING WIRE",
        "SOURCE_HANDLE": "SL-01",
    })

    report = apply_delivery_class_overrides([sling], SLING_OVERRIDE)

    assert sling.standard_code == "4204011"
    assert sling.layer == "INFRASTRUCTURE"
    assert sling.feature_type == "INFRASTRUCTURE"
    assert sling.fixed_props["TYPE"] == "AERIEN"
    assert sling.fixed_props["SOURCE_SUBTYPE"] == "SLING_WIRE"
    assert sling.fixed_props["TOPOLOGY_ROLE"] == "PHYSICAL_SUPPORT"
    assert sling.fixed_props["SOURCE_LAYER"] == "SLING WIRE"
    assert sling.fixed_props["SOURCE_HANDLE"] == "SL-01"
    for field in (
        "TYPE_CABLE", "CAPACITE", "NB_FIBRE_UTIL", "NB_FIBRE_DISP",
        "ORIGINE", "EXTREMITE",
    ):
        assert field not in sling.fixed_props
    assert report == {
        "configured_rules": 1,
        "matched": 1,
        "by_semantic_key": {"SLING_WIRE": 1},
        "by_target_layer": {"INFRASTRUCTURE": 1},
    }


def test_empty_override_is_a_noop_for_optical_cable() -> None:
    cable = _line("CB-01", {"TYPE_CABLE": "DISTRIBUTION", "CAPACITE": 48})
    before = dict(cable.fixed_props)

    report = apply_delivery_class_overrides([cable], {})

    assert cable.standard_code == "4203011"
    assert cable.layer == "CABLE"
    assert cable.fixed_props == before
    assert report["matched"] == 0


def test_override_does_not_reclassify_wrong_source_layer() -> None:
    infrastructure = GISFeature(
        handle="INF-01",
        feature_type="INFRASTRUCTURE",
        standard_code="4204011",
        layer="INFRASTRUCTURE",
        source_file="gorontalo.dwg",
        geometry=LineString([(0, 0), (10, 0)]),
        fixed_props={"SOURCE_SUBTYPE": "SLING_WIRE", "TYPE": "AERIEN"},
    )

    report = apply_delivery_class_overrides([infrastructure], SLING_OVERRIDE)

    assert infrastructure.standard_code == "4204011"
    assert infrastructure.layer == "INFRASTRUCTURE"
    assert report["matched"] == 0


def test_override_uses_standard_code_when_feature_layer_is_still_source_cad_layer() -> None:
    sling = _line("SL-02", {"TYPE_CABLE": "SLING_WIRE"})
    sling.layer = "GRT.100.SLING WIRE - AE"

    report = apply_delivery_class_overrides([sling], SLING_OVERRIDE)

    assert sling.standard_code == "4204011"
    assert sling.layer == "INFRASTRUCTURE"
    assert report["matched"] == 1
