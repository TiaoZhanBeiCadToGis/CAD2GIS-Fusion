# -*- coding: utf-8 -*-
"""Safety tests for the candidate-first automatic-rate improvement routes."""

from shapely.geometry import LineString, Point

from cad2gis.auto_rate_metrics import compute_auto_rate_metrics
from cad2gis.context_inference import ContextInferenceEngine
from cad2gis.models import CADPrimitive, GISFeature, SemanticResult
from cad2gis.object_assembler import assemble_objects


def test_effective_auto_rate_excludes_unclassified_placeholder(app_config):
    features = [
        GISFeature(handle="ok", feature_type="光缆", standard_code="4203011"),
        GISFeature(
            handle="placeholder", feature_type="未分类线", standard_code="4202012"
        ),
    ]
    results = [
        SemanticResult(
            handle="ok",
            feature_type="光缆",
            standard_code="4203011",
            review_required=False,
        ),
        SemanticResult(
            handle="placeholder",
            feature_type="未分类线",
            standard_code="4202012",
            review_required=False,
        ),
    ]
    metrics = compute_auto_rate_metrics(features, results, app_config)
    assert metrics["auto_conversion_rate"] == 1.0
    assert metrics["effective_auto_rate"] == 0.5
    assert metrics["unclassified_features"] == 1


def test_object_assembler_groups_touching_symbol_components():
    primitives = [
        CADPrimitive(
            handle="a",
            entity_type="LINE",
            layer="FDT STRUCTURE",
            geometry=LineString([(0, 0), (1, 0)]),
        ),
        CADPrimitive(
            handle="b",
            entity_type="LINE",
            layer="FDT STRUCTURE",
            geometry=LineString([(1, 0), (1, 1)]),
        ),
    ]
    stats = assemble_objects(primitives, tolerance=0.01)
    assert primitives[0].attributes["object_id"] == primitives[1].attributes["object_id"]
    assert primitives[0].attributes["object_role"] == "component"
    assert primitives[0].attributes["source_handles"] == ["a", "b"]
    assert stats["component_members"] == 2
    assert stats["filtered_features"] == 0


def test_spatial_route_adds_candidate_without_promoting(app_config):
    app_config._raw["auto_rate_profile"] = "indonesia"
    primitive = CADPrimitive(
        handle="line",
        entity_type="LINE",
        layer="Service Core",
        geometry=LineString([(0, 0), (10, 0)]),
        attributes={"object_id": "cad:line", "object_role": "object"},
    )
    result = SemanticResult(
        handle="line",
        feature_type="未分类线",
        standard_code="4202012",
        review_required=True,
    )
    features = [
        GISFeature(
            handle="line",
            feature_type="未分类线",
            standard_code="4202012",
            geometry=primitive.geometry,
        ),
        GISFeature(
            handle="left",
            feature_type="箱体",
            standard_code="4103011",
            geometry=Point(0, 0),
        ),
        GISFeature(
            handle="right",
            feature_type="箱体",
            standard_code="4103011",
            geometry=Point(10, 0),
        ),
    ]
    stats = ContextInferenceEngine(app_config).run(
        [primitive], [result], features
    )
    candidates = result.attributes["auto_rate_candidates"]
    assert {candidate["route"] for candidate in candidates} == {
        "geometry",
        "spatial",
    }
    assert all(candidate["code"] == "4203011" for candidate in candidates)
    assert result.standard_code == "4202012"
    assert result.review_required is True
    assert stats["promotion_enabled"] is False

