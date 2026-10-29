"""Source service ranges and derived envelopes must keep different truth roles."""
from copy import deepcopy
import importlib.util
import json

import pytest
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from cad2gis.models import CADPrimitive
from fusion_test_helpers import feature


def source(handle, geometry, layer="FAT AREA", **kwargs):
    return CADPrimitive(handle=handle, entity_type="LWPOLYLINE", layer=layer,
                        geometry=geometry, source_file="drawing.dwg", **kwargs)


def apply(primitives, features=None, **kwargs):
    assert importlib.util.find_spec("cad2gis.service_zone_delivery") is not None, (
        "The evidence-preserving service-zone delivery module is missing"
    )
    from cad2gis.service_zone_delivery import enrich_service_zone_delivery
    features = [] if features is None else features
    config = dict(source_area_layers=["FAT AREA"], contract_confirmed=True,
                  source_sha256="a" * 64, native_unit_to_metre=1.0)
    config.update(kwargs)
    return features, enrich_service_zone_delivery(primitives, features, **config)


def zones(items, layer):
    return [x for x in items if x.feature_type == layer]


def test_source_fat_ranges_keep_geometry_handle_and_do_not_invent_pm_identity():
    original = source("A", box(0, 0, 10, 10))
    before = original.geometry.wkb
    items, report = apply([original])
    zone = zones(items, "ZPM")[0]
    assert zone.geometry.wkb == before == original.geometry.wkb
    assert zone.fixed_props["BOUNDARY_ROLE"] == "FAT_SERVICE_AREA"
    assert zone.fixed_props["SOURCE_HANDLE"] == "A"
    assert zone.fixed_props["SOURCE_SHA256"] == "a" * 64
    assert zone.fixed_props["REVIEW_STATUS"] == "PENDING_HUMAN_REVIEW"
    assert not zone.fixed_props.get("CODE")
    assert not zone.fixed_props.get("REF_PM")
    assert not zone.fixed_props.get("REF_SRO")
    assert not zone.fixed_props.get("REF_NRO")
    assert report["source_zpm_added"] == 1
    parent = zones(items, "ZNRO")[0]
    assert parent.geometry.equals(original.geometry)
    assert parent.fixed_props["GEOMETRY_ROLE"] == "DERIVED_SERVICE_ENVELOPE"
    assert json.loads(parent.fixed_props["SOURCE_ZPM_HANDLES_JSON"]) == [zone.handle]
    assert parent.fixed_props["HUMAN_VERIFIED"] is False


def test_narrow_gap_groups_close_without_bridging_distant_parcels():
    primitives = [source("A", box(0, 0, 10, 10)), source("B", box(14, 0, 24, 10)),
                  source("C", box(100, 0, 110, 10))]
    items, report = apply(primitives)
    parents = zones(items, "ZNRO")
    assert len(parents) == 2
    grouped = next(x for x in parents if x.geometry.covers(Point(5, 5)))
    assert grouped.geometry.covers(Point(12, 5))
    assert not unary_union([x.geometry for x in parents]).covers(Point(50, 5))
    assert grouped.fixed_props["GAP_BRIDGE_M"] == 8.0
    assert grouped.fixed_props["GAP_BRIDGE_NATIVE"] == 8.0
    assert grouped.fixed_props["ZONE_METHOD"] == "COMPONENT_MORPHOLOGICAL_CLOSING"
    assert report["derived_znro_added"] == 2


def test_unknown_units_disable_metric_bridging_and_never_assume_native_metres():
    items, report = apply([source("A", box(0, 0, 10, 10)), source("B", box(14, 0, 24, 10))],
                          native_unit_to_metre=None)
    assert len(zones(items, "ZNRO")) == 2
    assert report["metric_gap_status"] == "UNVERIFIABLE_NATIVE_UNIT"
    assert all(x.fixed_props["GAP_BRIDGE_NATIVE"] == 0 for x in zones(items, "ZNRO"))


def test_invalid_crs_is_an_unknown_unit_not_an_intake_crash():
    items, report = apply([source("A", box(0, 0, 10, 10))],
                          native_unit_to_metre=None, source_crs="not-a-real-crs")
    assert len(zones(items, "ZNRO")) == 1
    assert report["metric_gap_status"] == "UNVERIFIABLE_NATIVE_UNIT"


def test_native_feet_are_converted_before_metric_grouping():
    items, _ = apply([source("A", box(0, 0, 10, 10)), source("B", box(30, 0, 40, 10))],
                     native_unit_to_metre=0.3048)
    assert len(zones(items, "ZNRO")) == 1
    assert zones(items, "ZNRO")[0].fixed_props["GAP_BRIDGE_NATIVE"] == pytest.approx(8 / 0.3048)


def test_explicit_source_or_human_confirmed_zones_take_precedence():
    zpm = feature("ZPM", "EXPLICIT-ZPM", box(-1, -1, 20, 20),
                  {"SEMANTIC_STATUS": "SOURCE_CONFIRMED", "REF_SRO": "PM-A"})
    znro = feature("ZNRO", "EXPLICIT-ZNRO", box(-2, -2, 30, 30),
                   {"SEMANTIC_STATUS": "HUMAN_CONFIRMED", "REF_NRO": "NRO-A"})
    before = deepcopy([zpm, znro])
    items, report = apply([source("A", box(0, 0, 10, 10))], [zpm, znro])
    assert len(items) == 2
    assert [(x.handle, x.geometry.wkb, x.fixed_props) for x in items] == [
        (x.handle, x.geometry.wkb, x.fixed_props) for x in before]
    assert report["source_zpm_added"] == report["derived_znro_added"] == 0


def test_legacy_inferred_zone_replacement_is_audited_and_idempotent():
    old = feature("ZPM", "OLD", box(-10, -10, 30, 30), {"SEMANTIC_STATUS": "INFERRED_REVIEW"})
    primitives = [source("A", box(0, 0, 10, 10))]
    items, report = apply(primitives, [old])
    assert report["superseded_zones"][0]["handle"] == "OLD"
    assert report["superseded_zones"][0]["geometry_wkt"] == old.geometry.wkt
    before = [(x.handle, x.geometry.wkb, deepcopy(x.fixed_props)) for x in items]
    items, _ = apply(primitives, items)
    assert [(x.handle, x.geometry.wkb, x.fixed_props) for x in items] == before


def test_human_confirmation_of_a_generated_zone_survives_regeneration():
    primitives = [source("A", box(0, 0, 10, 10))]
    items, _ = apply(primitives)
    original = zones(items, "ZPM")[0]
    original.fixed_props.update(HUMAN_VERIFIED=True, CODE="HUMAN-ZONE-A")
    _, report = apply(primitives, items)
    assert zones(items, "ZPM")[0] is original
    assert report["preserved_source_zpm"] == 1


def test_contract_layout_and_open_polyline_gates_are_preserved():
    ring = source("R", box(0, 0, 10, 10))
    assert apply([ring], contract_confirmed=False)[0] == []
    legend = source("L", box(0, 0, 10, 10), block_attrs={"layout_role": "LEGEND"})
    open_area = source("O", LineString([(20, 0), (30, 0), (30, 10), (20, 10)]))
    items, report = apply([legend, open_area])
    assert items == []
    assert {x["reason"] for x in report["withheld"]} == {"NON_PHYSICAL_REGION", "OPEN_SOURCE_POLYLINE"}
    items, _ = apply([open_area], allow_ordered_open_area_closure=True)
    assert zones(items, "ZPM")[0].fixed_props["GEOMETRY_ROLE"] == "DERIVED_ORDERED_CLOSURE"


def test_invalid_outer_boundary_is_not_silently_buffer_repaired():
    invalid = source("BATAS-1", Polygon([(0, 0), (20, 20), (0, 20), (20, 0), (0, 0)]), layer="BATAS")
    original = invalid.geometry.wkb
    items, report = apply([source("A", box(1, 1, 3, 3)), invalid], outer_boundary_layers=["BATAS"])
    assert invalid.geometry.wkb == original
    rejected = next(x for x in report["withheld"] if x["handle"] == "BATAS-1")
    assert rejected["reason"] == "INVALID_SOURCE_BOUNDARY"
    assert rejected["repair_applied"] is False
    assert "Self-intersection" in rejected["validity"]
    assert zones(items, "ZNRO")[0].fixed_props["GEOMETRY_ROLE"] == "DERIVED_SERVICE_ENVELOPE"


def test_self_intersecting_closed_line_is_invalid_not_treated_as_an_open_gap():
    source_line = source("BAD", LineString([(0, 0), (20, 20), (0, 20), (20, 0), (0, 0)]))
    items, report = apply([source_line])
    assert items == []
    assert report["withheld"][0]["reason"] == "INVALID_SOURCE_BOUNDARY"


def test_valid_source_outer_boundary_wins_over_derived_envelope():
    outer = source("OUT", box(-1, -1, 20, 20), layer="BATAS")
    items, _ = apply([source("A", box(0, 0, 10, 10)), outer], outer_boundary_layers=["BATAS"])
    parent = zones(items, "ZNRO")[0]
    assert parent.geometry.wkb == outer.geometry.wkb
    assert parent.fixed_props["GEOMETRY_ROLE"] == "SOURCE_BOUNDARY"
    assert parent.fixed_props["BOUNDARY_ROLE"] == "SOURCE_OUTER_SERVICE_BOUNDARY"


def test_source_holes_and_source_coverage_survive_derived_envelope():
    donut = Polygon([(0, 0), (20, 0), (20, 20), (0, 20)],
                    [[(5, 5), (15, 5), (15, 15), (5, 15)]])
    items, _ = apply([source("A", donut), source("B", box(22, 0, 32, 20))])
    envelope = unary_union([x.geometry for x in zones(items, "ZNRO")])
    assert envelope.covers(donut)
    assert not envelope.covers(Point(10, 10))


def test_order_independent_version_identity_and_no_duplicate_handle_guessing():
    sources = [source("B", box(14, 0, 24, 10)), source("A", box(0, 0, 10, 10))]
    left, _ = apply(sources)
    right, _ = apply(list(reversed(sources)))
    assert [(x.handle, x.geometry.wkb) for x in left] == [(x.handle, x.geometry.wkb) for x in right]
    duplicate = source("A", box(50, 0, 60, 10))
    items, report = apply([sources[1], duplicate])
    assert items == []
    assert report["withheld"][0]["reason"] == "AMBIGUOUS_SOURCE_HANDLE"


def test_small_source_endpoint_gap_is_explicit_derived_closure_not_source_polygon():
    boundary = source('GAP', LineString([(0, 0), (100, 0), (100, 100), (0, 100), (.07, .01)]))
    original = boundary.geometry.wkb
    items, report = apply([boundary], closure_gap_m=.25)
    area = zones(items, 'ZPM')[0]
    assert area.fixed_props['ZONE_METHOD'] == 'SOURCE_ENDPOINT_GAP_CLOSURE'
    assert area.fixed_props['GEOMETRY_ROLE'] == 'DERIVED_ENDPOINT_CLOSURE'
    assert area.fixed_props['ENDPOINT_GAP_NATIVE'] == pytest.approx(.0707106781)
    assert boundary.geometry.wkb == original
    assert report['source_zpm_added'] == 1
    assert not apply([boundary], closure_gap_m=.25, native_unit_to_metre=None)[0]


def test_gap_limit_cannot_close_a_large_missing_side_or_invalid_ring():
    large = source('LARGE', LineString([(0, 0), (100, 0), (100, 100), (0, 100)]))
    crossed = source('CROSS', LineString([(0, 0), (100, 100), (0, 100), (100, 0), (.07, .01)]))
    items, report = apply([large, crossed], closure_gap_m=.25)
    assert not items
    assert {r['reason'] for r in report['withheld']} == {'OPEN_SOURCE_POLYLINE', 'INVALID_SOURCE_BOUNDARY'}
