"""Geometry guesses must never seed the business topology on unseen drawings."""
import pytest
from shapely.geometry import LineString

from cad2gis.context import PipelineContext
from cad2gis.models import CADPrimitive, Evidence, SemanticResult
from cad2gis.pipeline import Pipeline


@pytest.mark.parametrize("layer", ["D-GRNP-GREEN", "arbitrary-unseen-layer"])
def test_geometry_only_pipe_is_retained_as_review_before_topology(layer):
    geometry = LineString([(0, 0), (30, 0)])
    primitive = CADPrimitive(handle="AB12", entity_type="LINE", layer=layer,
                             geometry=geometry, source_file="external.dxf")
    semantic = SemanticResult(handle="AB12", feature_type="管道", standard_code="4204011",
                              confidence=0.95, review_required=True,
                              evidence=[Evidence("geometry_pattern", "LineString")])
    context = PipelineContext(cleaned_primitives=[primitive], semantic_results=[semantic])
    Pipeline()._stage5_build_features(context)
    assert context.gis_features == []
    assert len(context.review_features) == 1
    candidate = context.review_features[0]
    assert candidate.geometry.wkb == geometry.wkb
    assert candidate.handle == "AB12"
    assert candidate.fixed_props["SOURCE_LAYER"] == layer
    assert candidate.fixed_props["CANDIDATE_STANDARD_CODE"] == "4204011"
    assert context.stats["semantic_evidence_gate"]["geometry_only_quarantined"] == 1


def test_explicit_source_semantics_are_not_rejected_by_low_numeric_confidence():
    primitive = CADPrimitive(handle="CD34", entity_type="LINE", layer="DUCT",
                             geometry=LineString([(0, 0), (30, 0)]))
    semantic = SemanticResult(handle="CD34", feature_type="管道", standard_code="4204011",
                              confidence=0.2, review_required=False,
                              evidence=[Evidence("exact_layer", "DUCT")])
    context = PipelineContext(cleaned_primitives=[primitive], semantic_results=[semantic])
    Pipeline()._stage5_build_features(context)
    assert len(context.gis_features) == 1
    assert context.review_features == []
