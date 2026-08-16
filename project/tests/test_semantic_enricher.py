# -*- coding: utf-8 -*-
"""语义标签与拓扑断连候选测试。"""

from shapely.geometry import LineString, Point

from cad2gis.models import GISFeature
from cad2gis.semantic_enricher import (
    build_topology_gap_features,
    enrich_semantic_labels,
    parse_business_identifier,
)


def _feature(handle, layer, code, geom, **props):
    return GISFeature(
        handle=handle,
        feature_type=layer,
        standard_code=code,
        geometry=geom,
        layer=layer,
        fixed_props=props,
    )


def test_parse_three_morocco_identifier_orders():
    assert parse_business_identifier("IAM-CHA-031")["OPERATOR"] == "IAM"
    pbo = parse_business_identifier("PBO-JAD-MAR-0040")
    assert pbo["RAW_TYPE"] == "PBO" and pbo["REGION_CODE"] == "JAD-MAR"
    bat = parse_business_identifier("JAD-MAR-BAT-0009")
    assert bat["RAW_TYPE"] == "BAT" and bat["SEQUENCE"] == "0009"


def test_labels_preserve_source_vs_inference():
    source = _feature("p1", "BOITE", "4103011", Point(0, 0), CODE="PBO-JAD-MAR-0040")
    inferred = _feature("p2", "BOITE", "4103011", Point(1, 0), TYPE="FDT")
    stats = enrich_semantic_labels([source, inferred])
    assert source.fixed_props["DISPLAY_LABEL"] == "PBO-JAD-MAR-0040"
    assert source.fixed_props["SEMANTIC_STATUS"] == "SOURCE_CONFIRMED"
    assert "[推断]" not in inferred.fixed_props["DISPLAY_LABEL"]
    assert inferred.fixed_props["DISPLAY_LABEL"] == "FDT"
    assert stats["source_labels"] == 1 and stats["inferred_labels"] == 1


def test_topology_gap_is_review_layer_and_does_not_move_source():
    cable = _feature("l1", "CABLE", "4203011", LineString([(0, 0), (10, 0)]), CAPACITE=48)
    box = _feature("p1", "BOITE", "4103011", Point(12, 0), CODE="PBO-TEST-001")
    original = list(cable.geometry.coords)
    enrich_semantic_labels([cable, box])
    gaps, stats = build_topology_gap_features(
        [cable, box], max_distance=5.0, exact_tolerance=0.01
    )
    assert stats["gap_candidates"] == 1
    assert gaps[0].layer == "TOPOLOGY_GAP"
    assert gaps[0].fixed_props["AUTO_APPLIED"] is False
    assert gaps[0].fixed_props["GAP_DISTANCE"] == 2.0
    assert list(cable.geometry.coords) == original


def test_exact_connection_does_not_create_gap():
    cable = _feature("l1", "CABLE", "4203011", LineString([(0, 0), (10, 0)]))
    box = _feature("p1", "BOITE", "4103011", Point(10, 0), CODE="PBO-TEST-001")
    gaps, stats = build_topology_gap_features([cable, box], max_distance=5.0)
    assert gaps == []
    assert stats["exact_connections"] == 1
