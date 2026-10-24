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


def test_exact_endpoints_are_verifiable_without_an_engineering_tolerance(review_job):
    run = ReviewEngine().run(_dataset(review_job), _catalog())
    result = _evaluation(run, "TOP-001")
    assert result.status.value == "PASS"
    assert result.evaluated_object_count == 2
    assert result.missing_evidence == ()


def test_tiny_nonzero_endpoint_gap_does_not_invent_a_tolerance(review_job):
    dataset = _dataset(review_job)
    cable = dataset.layers["CABLE"].copy()
    cable.geometry = [LineString([(0, 0), (10 + 1e-12, 0)])]
    run = ReviewEngine().run(
        replace(dataset, layers={**dataset.layers, "CABLE": cable}), _catalog()
    )
    result = _evaluation(run, "TOP-001")
    assert result.status.value == "UNVERIFIABLE"
    assert result.evaluated_object_count == 1
    assert "endpoint_tolerance_m" in result.missing_evidence


@pytest.mark.parametrize("tolerance", [float("nan"), float("inf"), -1, True])
def test_endpoint_rule_rejects_invalid_engineering_tolerances(review_job, tolerance):
    run = ReviewEngine().run(_dataset(review_job), _catalog(endpoint_tolerance_m=tolerance))
    assert _evaluation(run, "TOP-001").status.value == "ERROR"


@pytest.mark.parametrize("geometry", [None, LineString()])
def test_missing_cable_geometry_is_not_a_vacuous_endpoint_pass(review_job, geometry):
    dataset = _dataset(review_job)
    cable = dataset.layers["CABLE"].copy()
    cable.geometry = [geometry]
    run = ReviewEngine().run(
        replace(dataset, layers={**dataset.layers, "CABLE": cable}),
        _catalog(endpoint_tolerance_m=0.5),
    )
    result = _evaluation(run, "TOP-001")
    assert result.status.value == "UNVERIFIABLE"
    assert result.evaluated_object_count == 0
    assert "CABLE.geometry" in result.missing_evidence


def test_endpoint_rule_never_compares_degrees_to_a_metre_tolerance(review_job):
    dataset = _dataset(review_job)
    layers = {name: frame.set_crs(4326, allow_override=True)
              for name, frame in dataset.layers.items()}
    layers["CABLE"].geometry = [LineString([(0, 0), (10.1, 0)])]
    run = ReviewEngine().run(
        replace(dataset, layers=layers,
                crs_by_layer={name: "EPSG:4326" for name in layers}),
        _catalog(endpoint_tolerance_m=0.5),
    )
    result = _evaluation(run, "TOP-001")
    assert result.status.value == "UNVERIFIABLE"
    assert result.evaluated_object_count == 1
    assert "metric_crs" in result.missing_evidence


def test_endpoint_rule_rejects_coincident_coordinates_in_different_crs(review_job):
    dataset = _dataset(review_job)
    run = ReviewEngine().run(
        replace(dataset, crs_by_layer={**dataset.crs_by_layer, "BOITE": "EPSG:4326"}),
        _catalog(endpoint_tolerance_m=0.5),
    )
    result = _evaluation(run, "TOP-001")
    assert result.status.value == "UNVERIFIABLE"
    assert "consistent_layer_crs" in result.missing_evidence


def test_unparseable_declared_crs_is_missing_evidence_not_a_rule_crash(review_job):
    dataset = _dataset(review_job)
    dataset = replace(dataset, crs_by_layer={**dataset.crs_by_layer, "CABLE": "NOT_A_CRS"})
    result = _evaluation(ReviewEngine().run(dataset, _catalog()), "TOP-001")
    assert result.status.value == "UNVERIFIABLE"
    assert result.execution_error is None


def test_missing_node_geometry_cannot_prove_a_detached_endpoint(review_job):
    dataset = _dataset(review_job)
    dataset.layers["BOITE"].geometry = [None]
    run = ReviewEngine().run(dataset, _catalog(endpoint_tolerance_m=0.5))
    result = _evaluation(run, "TOP-001")
    assert result.status.value == "UNVERIFIABLE"
    assert result.evaluated_object_count == 1
    assert "allowed_node_geometry" in result.missing_evidence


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


def _official_service_dataset(review_job):
    dataset = _dataset(review_job)
    layers = dict(dataset.layers)
    layers["IMB"] = layers["IMB"].drop(columns=["REF_PM"])
    # A zone's own code need not be its service-root code.
    layers["ZPM"] = layers["ZPM"].assign(CODE="ZONE-1", REF_SRO="SITE-1")
    return replace(dataset, layers=layers)


def test_official_imb_service_chain_resolves_zone_without_mutating_input(review_job):
    dataset = _official_service_dataset(review_job)
    run = ReviewEngine().run(dataset, _catalog())
    result = _evaluation(run, "TOP-004")
    assert result.status.value == "PASS"
    assert result.evaluated_object_count == 1
    assert "REF_PM" not in dataset.layers["IMB"].columns


def test_conflicting_explicit_pm_and_service_box_stays_unverifiable(review_job):
    dataset = _official_service_dataset(review_job)
    dataset.layers["IMB"]["REF_PM"] = "OTHER-SITE"
    run = ReviewEngine().run(dataset, _catalog())
    result = _evaluation(run, "TOP-004")
    assert result.status.value == "UNVERIFIABLE"
    assert result.evaluated_object_count == 0
    assert run.findings_by_rule("TOP-004")[0].feature_refs == ("IMB:H-IMB",)


def test_direct_zone_code_and_service_root_alias_can_identify_the_same_zone(review_job):
    dataset = _official_service_dataset(review_job)
    dataset.layers["IMB"]["REF_PM"] = "ZONE-1"
    run = ReviewEngine().run(dataset, _catalog())
    result = _evaluation(run, "TOP-004")
    assert result.status.value == "PASS"
    assert result.evaluated_object_count == 1


def test_direct_unique_zone_relation_does_not_require_a_redundant_box_chain(review_job):
    dataset = _official_service_dataset(review_job)
    dataset.layers["IMB"]["REF_PM"] = "ZONE-1"
    dataset.layers["IMB"] = dataset.layers["IMB"].drop(columns=["BPE_CODE"])
    dataset.layers.pop("BOITE")
    dataset.layers.pop("SITE")
    run = ReviewEngine().run(dataset, _catalog())
    assert _evaluation(run, "TOP-004").status.value == "PASS"


def test_direct_unique_zone_relation_survives_missing_optional_box_pm(review_job):
    dataset = _official_service_dataset(review_job)
    dataset.layers["IMB"]["REF_PM"] = "ZONE-1"
    dataset.layers["BOITE"]["REF_PM"] = None
    run = ReviewEngine().run(dataset, _catalog())
    assert _evaluation(run, "TOP-004").status.value == "PASS"


def test_explicit_dangling_box_reference_is_not_hidden_by_direct_zone_reference(review_job):
    dataset = _official_service_dataset(review_job)
    dataset.layers["IMB"]["REF_PM"] = "ZONE-1"
    dataset.layers["IMB"]["BPE_CODE"] = "MISSING-BOX"
    run = ReviewEngine().run(dataset, _catalog())
    assert _evaluation(run, "TOP-004").status.value == "UNVERIFIABLE"


@pytest.mark.parametrize("layer", ["BOITE", "ZPM", "SITE"])
def test_ambiguous_service_chain_never_selects_the_first_identity(review_job, layer):
    dataset = _official_service_dataset(review_job)
    frame = dataset.layers[layer]
    dataset.layers[layer] = gpd.GeoDataFrame(
        [frame.iloc[0].to_dict(), frame.iloc[0].to_dict()], crs=frame.crs
    )
    run = ReviewEngine().run(dataset, _catalog())
    result = _evaluation(run, "TOP-004")
    assert result.status.value == "UNVERIFIABLE"
    assert result.evaluated_object_count == 0
    assert run.findings_by_rule("TOP-004")[0].feature_refs == ("IMB:H-IMB",)


@pytest.mark.parametrize("missing", ["box", "box_pm", "relation", "geometry", "zone_geometry"])
def test_incomplete_service_chain_remains_locatable_and_unverifiable(review_job, missing):
    dataset = _official_service_dataset(review_job)
    if missing == "box":
        dataset.layers["BOITE"] = dataset.layers["BOITE"].iloc[0:0].copy()
    elif missing == "box_pm":
        dataset.layers["BOITE"]["REF_PM"] = None
    elif missing == "relation":
        dataset.layers["IMB"]["BPE_CODE"] = None
        dataset.layers["IMB"]["REF_PM_CANDIDATE"] = "SITE-1"
    elif missing == "geometry":
        dataset.layers["IMB"].geometry = [None]
    else:
        dataset.layers["ZPM"].geometry = [None]
    run = ReviewEngine().run(dataset, _catalog())
    result = _evaluation(run, "TOP-004")
    assert result.status.value == "UNVERIFIABLE"
    assert result.evaluated_object_count == 0
    assert run.findings_by_rule("TOP-004")[0].feature_refs == ("IMB:H-IMB",)


def test_enclosing_parent_nro_does_not_hide_wrong_service_zone(review_job):
    dataset = _official_service_dataset(review_job)
    dataset.layers["IMB"].geometry = [Point(20.5, 0)]
    dataset.layers["ZNRO"]["CODE"] = "SITE-1"
    run = ReviewEngine().run(dataset, _catalog())
    assert _evaluation(run, "TOP-004").status.value == "FAIL"
    assert run.findings_by_rule("TOP-004")[0].feature_refs == ("IMB:H-IMB", "ZPM:H-ZPM")


def test_zone_boundary_is_covered_but_mixed_crs_is_not_comparable(review_job):
    dataset = _official_service_dataset(review_job)
    dataset.layers["IMB"].geometry = [Point(20, 0)]
    assert _evaluation(ReviewEngine().run(dataset, _catalog()), "TOP-004").status.value == "PASS"
    dataset = replace(dataset, crs_by_layer={**dataset.crs_by_layer, "ZPM": "EPSG:4326"})
    assert _evaluation(ReviewEngine().run(dataset, _catalog()), "TOP-004").status.value == "UNVERIFIABLE"


def test_conflicting_zone_root_aliases_are_not_resolved_by_one_matching_field(review_job):
    dataset = _official_service_dataset(review_job)
    dataset.layers["ZPM"]["REF_PM"] = "OTHER-SITE"
    run = ReviewEngine().run(dataset, _catalog())
    result = _evaluation(run, "TOP-004")
    assert result.status.value == "UNVERIFIABLE"
    assert "ZPM.conflicting_service_root" in result.missing_evidence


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
