from cad2gis.design_checker import DesignChecker
from cad2gis.context import PipelineContext
from cad2gis.models import GISFeature
from cad2gis.report_writer import ReportWriter
from shapely.geometry import Point


def test_missing_required_fields_reduce_attribute_completeness_truthfully():
    checker = DesignChecker()
    feature = GISFeature(
        handle="PBO-1", feature_type="BOITE", standard_code="4103011",
        geometry=Point(0, 0), layer="BOITE", fixed_props={"CODE": "PBO-X-001"},
    )
    health, items = checker.check_all({"BOITE": [feature]})
    field_missing = [item for item in items if item.category == "字段检查"]
    assert field_missing
    health_dict = ReportWriter()._health_dict(health)
    integrity = health_dict["error_analysis"]["integrity"]
    assert integrity["missing_attribute"] == len(field_missing)
    assert integrity["required_attribute_total"] >= len(field_missing)
    assert health_dict["attribute_completeness_score"] < 1.0
    assert health_dict["error_analysis"]["total_errors"] == len(field_missing)


def test_report_counts_gis_review_layers_separately_from_active_learning_queue():
    ctx = PipelineContext(input_path="aga.dwg", output_path="out")
    ctx.stats["review_queue"] = []
    ctx.review_features = [
        GISFeature(
            handle="I-07", feature_type="IMB_REVIEW", standard_code="",
            layer="IMB_REVIEW", geometry=Point(0, 0),
            fixed_props={"REVIEW_REASON": "AMBIGUOUS_OR_MISSING_ACCESS_EVIDENCE"},
        ),
        GISFeature(
            handle="P-01", feature_type="PTECH_CANDIDATE", standard_code="",
            layer="PTECH_CANDIDATE", geometry=Point(1, 0),
            fixed_props={"REVIEW_REASON": "SOURCE_IDENTITY_UNPROVEN"},
        ),
    ]

    report = ReportWriter()._build_report(ctx)

    assert report["counters"]["review_required"] == 2
    assert report["counters"]["active_learning_review_required"] == 0
    assert report["counters"]["gis_review_objects"] == 2
    assert report["gis_review_summary"] == {
        "count": 2,
        "layer_counts": {"IMB_REVIEW": 1, "PTECH_CANDIDATE": 1},
        "reason_counts": {
            "AMBIGUOUS_OR_MISSING_ACCESS_EVIDENCE": 1,
            "SOURCE_IDENTITY_UNPROVEN": 1,
        },
    }
    html = ReportWriter()._render_html(report)
    assert "GIS复核层对象: 2" in html
    assert "IMB_REVIEW" in html
    assert "AMBIGUOUS_OR_MISSING_ACCESS_EVIDENCE" in html


def test_report_filename_uses_resolved_delivery_basename():
    ctx = PipelineContext(input_path="D:/drawings/AGA-Al Baraka TR2-含坐标系.dwg")
    ctx.stats["delivery_basename"] = "AGA-ALB-TR2"

    assert ReportWriter()._delivery_stem(ctx) == "AGA-ALB-TR2"
