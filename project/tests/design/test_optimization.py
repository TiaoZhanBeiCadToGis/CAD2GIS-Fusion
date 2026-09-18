from __future__ import annotations

from cad2gis.design.gap_analysis import analyze_engineering_gaps
from cad2gis.design.gaps import GapKind
from cad2gis.design.models import ConstraintStatus
from cad2gis.design.optimization import generate_optimization_scenario
from shapely.geometry import LineString

from .test_network_graph import routing_profile, supported_package


def _suspect_gap(inventory):
    gaps = [gap for gap in inventory.gaps if gap.kind is GapKind.SUSPECT_CABLE]
    assert len(gaps) == 1
    return gaps[0]


def _constraint(candidate, rule_id):
    return next(item for item in candidate.constraint_results if item.rule_id == rule_id)


def test_partial_cable_is_input_qualification_not_automatic_replacement():
    package = supported_package()
    package.layers["CABLE"].loc[0, "TOPOLOGY_STATUS"] = "PARTIAL"
    profile = routing_profile()
    profile["optimization"] = {
        "detour_ratio_threshold": None,
        "overlap_ratio_threshold": None,
    }
    inventory = analyze_engineering_gaps(package, profile)
    gap = _suspect_gap(inventory)

    scenario = generate_optimization_scenario(
        package, inventory, [gap.gap_id], profile
    )

    candidate = scenario.candidate_objects[0]
    assert candidate.candidate_kind.value == "CORRECTION_CANDIDATE"
    assert candidate.feature_type == "CABLE"
    assert candidate.original_geometry.equals(candidate.proposed_geometry)
    assert candidate.code is None
    assert candidate.extensions["purpose"] == "INPUT_QUALIFICATION"
    assert candidate.extensions["target_source_object"] == "CABLE:C-ROOT"
    assert candidate.extensions["publication_status"] == "NOT_PUBLISHED"
    unchanged = _constraint(candidate, "NO_AUTOMATIC_GEOMETRY_CHANGE")
    assert unchanged.status is ConstraintStatus.PASS


def test_missing_detour_threshold_reports_metric_as_unverifiable_not_optimal_line():
    package = supported_package()
    package.layers["CABLE"].loc[0, "TOPOLOGY_STATUS"] = "PARTIAL"
    profile = routing_profile()
    profile["optimization"] = {
        "detour_ratio_threshold": None,
        "overlap_ratio_threshold": None,
    }
    inventory = analyze_engineering_gaps(package, profile)
    gap = _suspect_gap(inventory)

    candidate = generate_optimization_scenario(
        package, inventory, [gap.gap_id], profile
    ).candidate_objects[0]
    constraint = _constraint(candidate, "DETOUR_THRESHOLD_EVIDENCE")

    assert constraint.status is ConstraintStatus.UNVERIFIABLE
    assert constraint.hard_constraint is True
    assert constraint.details == {
        "missing_input": "PROFILE_DETOUR_RATIO_THRESHOLD",
        "observed_length_m": 1.0,
    }
    assert candidate.extensions["replacement_geometry_status"] == "NOT_PROPOSED"


def test_zero_length_source_creates_review_record_without_fabricated_geometry():
    package = supported_package()
    package.layers["CABLE"].loc[0, "geometry"] = LineString([(0, 0), (0, 0)])
    profile = routing_profile()
    profile["optimization"] = {
        "detour_ratio_threshold": None,
        "overlap_ratio_threshold": None,
    }
    inventory = analyze_engineering_gaps(package, profile)
    gap = _suspect_gap(inventory)

    candidate = generate_optimization_scenario(
        package, inventory, [gap.gap_id], profile
    ).candidate_objects[0]

    assert candidate.original_geometry.length == 0.0
    assert candidate.proposed_geometry is None
    assert candidate.extensions["purpose"] == "TOPOLOGY_CORRECTION_REVIEW"
    missing = _constraint(candidate, "REPLACEMENT_GEOMETRY_EVIDENCE")
    assert missing.status is ConstraintStatus.UNVERIFIABLE
    assert missing.details == {"missing_input": "HUMAN_CORRECTION_GEOMETRY"}


def test_optimization_selection_is_deterministic_and_does_not_mutate_facts():
    package = supported_package()
    package.layers["CABLE"].loc[0, "TOPOLOGY_STATUS"] = "PARTIAL"
    profile = routing_profile()
    profile["optimization"] = {
        "detour_ratio_threshold": None,
        "overlap_ratio_threshold": None,
    }
    inventory = analyze_engineering_gaps(package, profile)
    before = {name: frame.to_json() for name, frame in package.layers.items()}

    empty = generate_optimization_scenario(package, inventory, [], profile)
    first = generate_optimization_scenario(
        package, inventory, [_suspect_gap(inventory).gap_id], profile
    )
    second = generate_optimization_scenario(
        package, inventory, [_suspect_gap(inventory).gap_id], profile
    )

    assert empty.candidate_objects == []
    assert first.to_record() == second.to_record()
    assert before == {name: frame.to_json() for name, frame in package.layers.items()}
