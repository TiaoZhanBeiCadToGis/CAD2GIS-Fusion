"""Experimental line suggestions remain separate from converted GIS facts."""

from __future__ import annotations

from dataclasses import replace
from math import nan

import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from cad2gis.design.experimental import build_experimental_completion_scenario
from cad2gis.design.gap_analysis import analyze_engineering_gaps

from .test_network_graph import _frame, routing_profile, supported_package


def _scenario(package, profile=None):
    profile = profile or routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    return build_experimental_completion_scenario(package, inventory, profile)


def test_unique_bpe_yields_provisional_line():
    package = supported_package()
    profile = routing_profile()
    profile["carrier"]["allowed_types"] = []
    profile["carrier"]["allowed_source_subtypes"] = []

    scenario = _scenario(package, profile)

    assert scenario.metadata["experimental"] is True
    assert len(scenario.candidate_objects) == 1
    candidate = scenario.candidate_objects[0]
    assert candidate.design_status.value == "CANDIDATE"
    assert candidate.code is None
    assert candidate.attributes["premise"] == "IMB:I-1"
    assert candidate.attributes["proposed_endpoint"] == "BOITE:B-1"
    assert candidate.extensions["endpoint_basis"] == "SOURCE_BPE_CODE"
    assert candidate.extensions["route_basis"] == "GEOMETRY_ONLY"
    assert "CARRIER_UNVERIFIED" in candidate.extensions["risk_flags"]
    assert candidate.extensions["source_gpkg_sha256"] == "A" * 64
    assert list(candidate.proposed_geometry.coords) == [(0.0, 0.0), (10.0, 2.0)]
    assert "CODE" not in candidate.attributes
    assert "CAPACITE" not in candidate.attributes


def test_only_site_yields_high_risk_concept_line():
    package = supported_package()
    package = replace(package, layers={**package.layers, "BOITE": _frame([])})

    scenario = _scenario(package)

    assert len(scenario.candidate_objects) == 1
    candidate = scenario.candidate_objects[0]
    assert candidate.attributes["proposed_endpoint"] == "SITE:S-1"
    assert candidate.extensions["endpoint_basis"] == "UNIQUE_SITE_CONCEPT"
    assert candidate.extensions["route_basis"] == "GEOMETRY_ONLY"
    assert {"SITE_DIRECT_CONCEPT", "CARRIER_UNVERIFIED"} <= set(candidate.extensions["risk_flags"])
    assert list(candidate.proposed_geometry.coords) == [(0.0, 0.0), (10.0, 2.0)]


def test_missing_or_ambiguous_endpoint_reports_blocker():
    package = supported_package()
    package = replace(package, layers={**package.layers, "BOITE": _frame([]), "SITE": _frame([
        {"CODE": "S-1", "geometry": Point(0, 0)},
        {"CODE": "S-2", "geometry": Point(20, 0)},
    ])})

    scenario = _scenario(package)

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_premises"] == [
        {"premise": "IMB:I-1", "reason": "AMBIGUOUS_ENDPOINT"}
    ]


def test_duplicate_bpe_code_does_not_choose_nearest_boite():
    package = supported_package()
    package = replace(package, layers={**package.layers, "BOITE": _frame([
        {"CODE": "B-1", "HANDLE": "HB-1", "geometry": Point(0, 0)},
        {"CODE": "B-1", "HANDLE": "HB-2", "geometry": Point(9, 2)},
    ])})

    scenario = _scenario(package)

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_premises"] == [
        {"premise": "IMB:I-1", "reason": "AMBIGUOUS_ENDPOINT"}
    ]


def test_invalid_or_zero_length_geometry_is_not_a_candidate():
    package = supported_package()
    package.layers["IMB"].loc[0, "geometry"] = Point(0, 0)
    zero = _scenario(package)
    package.layers["IMB"].loc[0, "geometry"] = Point(nan, 0)
    invalid = _scenario(package)

    assert zero.candidate_objects == []
    assert zero.metadata["blocked_premises"][0]["reason"] == "INVALID_GEOMETRY"
    assert invalid.candidate_objects == []
    assert invalid.metadata["blocked_premises"][0]["reason"] == "INVALID_GEOMETRY"


def test_supported_carrier_precedes_straight_fallback():
    package = supported_package()

    scenario = _scenario(package)

    candidate = scenario.candidate_objects[0]
    assert candidate.extensions["route_basis"] == "SUPPORTED_CARRIER_PLUS_PROPOSED_SPAN"
    assert "CARRIER_UNVERIFIED" in candidate.extensions["risk_flags"]
    assert [segment["segment_kind"] for segment in candidate.extensions["segment_sources"]] == [
        "EXISTING_CARRIER", "EXISTING_CARRIER", "PROPOSED_PREMISE_SPAN",
    ]
    assert list(candidate.proposed_geometry.coords) == [
        (0.0, 0.0), (2.0, 0.0), (5.0, 0.0),
        (7.0, 0.0), (10.0, 0.0), (10.0, 2.0),
    ]
    assert "INFRASTRUCTURE:INF-A" in candidate.source_objects


def test_existing_explicit_drop_is_not_duplicated():
    package = supported_package()
    package = replace(package, layers={**package.layers, "CABLE": _frame([
        {"CODE": "DROP-1", "TYPE_CABLE": "DROP", "ORIGINE": "B-1", "EXTREMITE": "I-1",
         "geometry": LineString([(0, 0), (10, 2)])},
    ])})

    scenario = _scenario(package)

    assert scenario.candidate_objects == []
    assert scenario.metadata["blocked_premises"] == []


def test_missing_service_status_stays_reviewable_without_breaking_generation():
    package = supported_package()
    package.layers["IMB"].loc[0, "BPE_CODE_STATUS"] = pd.NA

    scenario = _scenario(package)

    assert len(scenario.candidate_objects) == 1
    assert "SERVICE_RELATION_UNVERIFIED" in scenario.candidate_objects[0].extensions["risk_flags"]


def test_profile_content_mismatch_rejects_scenario_generation():
    package = supported_package()
    profile = routing_profile()
    inventory = analyze_engineering_gaps(package, profile)
    profile["carrier"]["allowed_types"] = []

    with pytest.raises(ValueError, match="profile digest"):
        build_experimental_completion_scenario(package, inventory, profile)
