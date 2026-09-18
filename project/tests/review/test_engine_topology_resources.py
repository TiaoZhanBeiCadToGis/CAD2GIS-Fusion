from __future__ import annotations

from dataclasses import replace

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point

from cad2gis.review.adapter import load_conversion_dataset
from cad2gis.review.catalog import load_rule_catalog
from cad2gis.review.engine import ReviewEngine


def _catalog(**settings):
    base = load_rule_catalog("eight_layer")
    return replace(base, settings={**base.settings, **settings})


def _dataset(review_job, **settings):
    return load_conversion_dataset(review_job, _catalog(**settings))


def _evaluation(run, rule_id):
    return next(item for item in run.evaluations if item.rule_id == rule_id)


def test_endpoint_rule_uses_profile_tolerance_and_never_invents_one(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    cable = layers["CABLE"].copy()
    cable.geometry = [LineString([(0, 0), (12, 0)])]
    dataset = replace(dataset, layers={**layers, "CABLE": cable})

    no_tolerance = ReviewEngine().run(dataset, _catalog(endpoint_tolerance_m=None))
    assert _evaluation(no_tolerance, "TOP-001").status.value == "UNVERIFIABLE"
    assert "endpoint_tolerance_m" in _evaluation(no_tolerance, "TOP-001").missing_evidence

    detached = ReviewEngine().run(dataset, _catalog(endpoint_tolerance_m=0.5))
    assert _evaluation(detached, "TOP-001").status.value == "FAIL"
    assert detached.findings_by_rule("TOP-001")[0].actual["distance_m"] == pytest.approx(2.0)


def test_endpoint_rule_reports_missing_nodes_without_crashing(review_job):
    dataset = _dataset(review_job)
    layers = {
        name: frame for name, frame in dataset.layers.items()
        if name not in {"SITE", "BOITE", "PTECH"}
    }

    run = ReviewEngine().run(
        replace(dataset, layers=layers), _catalog(endpoint_tolerance_m=0.5)
    )

    result = _evaluation(run, "TOP-001")
    assert result.status.value == "UNVERIFIABLE"
    assert result.execution_error is None
    assert result.missing_evidence == ("allowed_node_layers",)


def test_isolated_key_node_is_reported_by_exact_reference(review_job):
    run = ReviewEngine().run(_dataset(review_job), _catalog())

    assert _evaluation(run, "TOP-002").status.value == "FAIL"
    assert run.findings_by_rule("TOP-002")[0].feature_refs == ("PTECH:H-PTECH",)


def test_key_node_with_explicit_topology_status_is_not_reported_as_isolated(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    layers["PTECH"] = layers["PTECH"].assign(
        TOPOLOGY_STATUS=["ON_INFRASTRUCTURE"],
        CONNECTED_INFRASTRUCTURE=["INF-1"],
    )

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    assert _evaluation(run, "TOP-002").status.value == "PASS"
    assert run.findings_by_rule("TOP-002") == ()


def test_empty_serialized_connection_list_is_not_connection_evidence(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    layers["PTECH"] = layers["PTECH"].assign(CONNECTED_CABLE_HANDLES=["[]"])

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    assert _evaluation(run, "TOP-002").status.value == "FAIL"


def test_preserved_source_support_offset_remains_unverifiable(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    layers["PTECH"] = layers["PTECH"].assign(
        TOPOLOGY_STATUS="REVIEW_SOURCE_WALK_OFFSET",
        TOPOLOGY_EVIDENCE="DISTINCT_SOURCE_TRACES_DO_NOT_PROVE_EXACT_SUPPORT_CONTACT",
        SOURCE_WALK_OFFSET_DISTANCE=0.4,
    )
    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())
    assert _evaluation(run, "TOP-002").status.value == "UNVERIFIABLE"
    assert run.findings_by_rule("TOP-002")[0].feature_refs == ("PTECH:H-PTECH",)


def test_parallel_branch_without_identity_is_unverifiable(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    original = layers["CABLE"].iloc[0].to_dict()
    original["HANDLE"] = "H-CABLE-2"
    original["CODE"] = "CAB-2"
    layers["CABLE"] = gpd.GeoDataFrame(
        [layers["CABLE"].iloc[0].to_dict(), original], crs="EPSG:3857"
    )

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    result = _evaluation(run, "TOP-003")
    assert result.status.value == "UNVERIFIABLE"
    assert result.missing_evidence == ("CABLE.branch_identity",)


def test_service_object_outside_explicit_zone_fails(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    imb = layers["IMB"].copy()
    imb.geometry = [Point(30, 0)]
    layers["IMB"] = imb

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    assert _evaluation(run, "TOP-004").status.value == "FAIL"
    assert run.findings_by_rule("TOP-004")[0].feature_refs == ("IMB:H-IMB", "ZPM:H-ZPM")


def test_unconnected_household_is_a_resource_failure(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    imb = layers["IMB"].copy()
    imb.loc[:, "BPE_CODE"] = ""
    layers["IMB"] = imb

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog())

    assert _evaluation(run, "RES-001").status.value == "FAIL"
    assert run.findings_by_rule("RES-001")[0].actual == {"BPE_CODE": ""}


def test_capacity_rule_is_unverifiable_without_capacity_evidence(review_job):
    settings = {
        "capacity_evidence": {
            "facility_layer": "BOITE", "capacity_field": "CAPACITE",
            "demand_layer": "IMB", "demand_field": "NB_LOC_TOT",
            "relation_field": "BPE_CODE", "unit": "premises",
        }
    }
    dataset = _dataset(review_job, **settings)
    layers = dict(dataset.layers)
    layers["BOITE"] = layers["BOITE"].drop(columns=["CAPACITE"])

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog(**settings))

    result = _evaluation(run, "RES-002")
    assert result.status.value == "UNVERIFIABLE"
    assert "BOITE.CAPACITE" in result.missing_evidence


def test_capacity_rule_reports_evidence_based_overallocation(review_job):
    settings = {
        "capacity_evidence": {
            "facility_layer": "BOITE", "capacity_field": "CAPACITE",
            "demand_layer": "IMB", "demand_field": "NB_LOC_TOT",
            "relation_field": "BPE_CODE", "unit": "premises",
        }
    }
    dataset = _dataset(review_job, **settings)
    layers = dict(dataset.layers)
    layers["BOITE"] = layers["BOITE"].assign(CAPACITE=[5])
    layers["IMB"] = gpd.GeoDataFrame(
        {
            "CODE": ["IMB-1", "IMB-2"], "HANDLE": ["H-I1", "H-I2"],
            "BPE_CODE": ["BOX-1", "BOX-1"], "NB_LOC_TOT": [4, 4],
            "geometry": [Point(11, 0), Point(12, 0)],
        },
        crs="EPSG:3857",
    )

    run = ReviewEngine().run(replace(dataset, layers=layers), _catalog(**settings))

    assert _evaluation(run, "RES-002").status.value == "FAIL"
    assert run.findings_by_rule("RES-002")[0].actual == {
        "allocated_demand": 8.0, "capacity": 5.0, "unit": "premises"
    }


def test_design_fallback_requires_review(review_job):
    dataset = _dataset(review_job)
    candidates = gpd.GeoDataFrame(
        {
            "candidate_id": ["DROP-1"], "status": ["CANDIDATE"],
            "source_objects": ['["IMB:H-IMB"]'],
            "generation_rule": ["GEOMETRY_FALLBACK"],
            "constraint_result": ['[{"status":"PASS"}]'],
            "geometry": [LineString([(10, 0), (12, 0)])],
        },
        crs="EPSG:3857",
    )
    design = replace(
        dataset,
        target_type="DESIGN_VERSION",
        design_version_id="v1",
        design_manifest={"version_id": "v1"},
        layers={**dataset.layers, "candidate_objects": candidates},
    )

    run = ReviewEngine().run(design, _catalog())

    assert _evaluation(run, "RES-003").status.value == "FAIL"
    assert run.findings_by_rule("RES-003")[0].feature_refs == ("CANDIDATE:DROP-1",)


def test_cable_service_path_distinguishes_missing_and_wrong_evidence(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    cable = layers["CABLE"].copy()
    cable.loc[:, "EXTREMITE"] = ""
    missing = ReviewEngine().run(
        replace(dataset, layers={**layers, "CABLE": cable}), _catalog()
    )
    assert _evaluation(missing, "RES-004").status.value == "UNVERIFIABLE"

    cable.loc[:, "EXTREMITE"] = "UNKNOWN-BOX"
    wrong = ReviewEngine().run(
        replace(dataset, layers={**layers, "CABLE": cable}), _catalog()
    )
    assert _evaluation(wrong, "RES-004").status.value == "FAIL"


def test_candidate_provenance_is_checked_only_for_design_versions(review_job):
    dataset = _dataset(review_job)
    conversion = ReviewEngine().run(dataset, _catalog())
    assert _evaluation(conversion, "SRC-001").status.value == "NOT_APPLICABLE"

    candidates = gpd.GeoDataFrame(
        {
            "candidate_id": ["DROP-1"], "status": ["CANDIDATE"],
            "source_objects": ["[]"], "generation_rule": ["AUTO_DROP"],
            "constraint_result": ["[]"], "geometry": [Point(12, 0)],
        },
        crs="EPSG:3857",
    )
    design = replace(
        dataset,
        target_type="DESIGN_VERSION",
        design_version_id="v1",
        design_manifest={"version_id": "v1"},
        layers={**dataset.layers, "candidate_objects": candidates},
    )
    review = ReviewEngine().run(design, _catalog())
    assert _evaluation(review, "SRC-001").status.value == "FAIL"
    assert review.findings_by_rule("SRC-001")[0].feature_refs == ("CANDIDATE:DROP-1",)
