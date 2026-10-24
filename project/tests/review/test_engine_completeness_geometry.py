from __future__ import annotations

from dataclasses import replace

import geopandas as gpd
import pytest
from shapely.geometry import Point, Polygon

from cad2gis.review.adapter import load_conversion_dataset
from cad2gis.review.catalog import load_rule_catalog
from cad2gis.review.engine import ReviewEngine


def _catalog(required_fields=None):
    base = load_rule_catalog("eight_layer")
    return replace(base, settings={
        **base.settings,
        "required_fields": required_fields or {"IMB": ["CODE"]},
    })


def _evaluation(run, rule_id):
    return next(item for item in run.evaluations if item.rule_id == rule_id)


def _dataset(review_job):
    return load_conversion_dataset(review_job, _catalog())


def test_engine_returns_one_evaluation_for_every_catalog_rule(review_job):
    catalog = _catalog()
    run = ReviewEngine().run(_dataset(review_job), catalog)

    assert [item.rule_id for item in run.evaluations] == [
        item.rule_id for item in catalog.rules
    ]
    assert run.decision_authority == "RULE_ENGINE"


def test_missing_business_layer_fails_cmp_002(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    layers.pop("ZNRO")
    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    result = _evaluation(run, "CMP-002")
    assert result.status.value == "FAIL"
    assert result.evaluated_object_count == 7
    assert run.findings_by_rule("CMP-002")[0].actual == {"missing_layers": ["ZNRO"]}


def test_missing_crs_is_unverifiable_not_failed(review_job):
    dataset = _dataset(review_job)
    crs = dict(dataset.crs_by_layer)
    crs["IMB"] = None
    run = ReviewEngine().run(replace(dataset, crs_by_layer=crs), _catalog())

    result = _evaluation(run, "CMP-003")
    assert result.status.value == "UNVERIFIABLE"
    assert result.missing_evidence == ("IMB.CRS",)


def test_missing_required_field_fails_cmp_004(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    layers["IMB"] = layers["IMB"].drop(columns=["CODE"])
    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    assert _evaluation(run, "CMP-004").status.value == "FAIL"
    assert run.findings_by_rule("CMP-004")[0].actual == {
        "missing_fields": ["IMB.CODE"]
    }


def test_empty_values_are_one_grouped_finding_per_layer_field(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    layers["IMB"] = gpd.GeoDataFrame(
        {
            "CODE": [""] * 100,
            "HANDLE": [f"H-{index}" for index in range(100)],
            "geometry": [Point(index, 0) for index in range(100)],
        },
        crs="EPSG:3857",
    )
    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    result = _evaluation(run, "CMP-005")
    findings = run.findings_by_rule("CMP-005")
    assert result.status.value == "UNVERIFIABLE"
    assert len(findings) == 1
    assert findings[0].actual["affected_count"] == 100
    assert len(findings[0].actual["sample_feature_refs"]) == 10
    assert len(findings[0].feature_refs) == 100


@pytest.mark.parametrize("infra_type,role,expected_count", [
    ("AERIEN", "PHYSICAL_SUPPORT", 0),
    (None, "PHYSICAL_SUPPORT", 1),
    ("AERIEN", None, 1),
    ("SOUTERRAIN", None, 1),
])
def test_pipe_composition_is_not_required_for_explicit_aerial_physical_support(
    review_job, infra_type, role, expected_count,
):
    dataset = _dataset(review_job)
    dataset.layers["INFRASTRUCTURE"] = dataset.layers["INFRASTRUCTURE"].assign(
        TYPE=infra_type, TOPOLOGY_ROLE=role, COMPOSITION=None,
    )
    run = ReviewEngine().run(dataset, _catalog({"INFRASTRUCTURE": ["COMPOSITION"]}))
    result = _evaluation(run, "CMP-005")
    assert len(run.findings_by_rule("CMP-005")) == expected_count
    assert result.applicable_object_count == expected_count
    assert result.status.value == ("UNVERIFIABLE" if expected_count else "PASS")


def test_empty_geometry_fails_geo_001(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    frame = layers["IMB"].copy()
    frame.geometry = [None]
    layers["IMB"] = frame

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    assert _evaluation(run, "GEO-001").status.value == "FAIL"
    assert run.findings_by_rule("GEO-001")[0].feature_refs == ("IMB:H-IMB",)


def test_invalid_geometry_fails_geo_002(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    layers["ZPM"] = gpd.GeoDataFrame(
        {"CODE": ["SITE-1"], "HANDLE": ["H-ZPM"],
         "geometry": [Polygon([(0, 0), (2, 2), (0, 2), (2, 0), (0, 0)])]},
        crs="EPSG:3857",
    )

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    assert _evaluation(run, "GEO-002").status.value == "FAIL"
    assert run.findings_by_rule("GEO-002")[0].actual["reason"] == "Self-intersection[1 1]"


def test_duplicate_identifier_fails_geo_003(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    layers["IMB"] = gpd.GeoDataFrame(
        {"CODE": ["IMB-1", "IMB-1"], "HANDLE": ["H-1", "H-2"],
         "geometry": [Point(1, 0), Point(2, 0)]}, crs="EPSG:3857"
    )

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    assert _evaluation(run, "GEO-003").status.value == "FAIL"
    finding = run.findings_by_rule("GEO-003")[0]
    assert finding.actual == {"duplicate_code": "IMB-1", "count": 2}
    assert finding.feature_refs == ("IMB:H-1", "IMB:H-2")
