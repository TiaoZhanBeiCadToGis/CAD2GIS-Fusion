from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import pytest
from cad2gis.design.models import ConstraintStatus
from cad2gis.design.stages import StageContractError
from cad2gis.design.unified_pipeline import (
    UnifiedDesignRequest,
    run_unified_assisted_design,
)
from tests.design.test_candidate_evidence import (
    CONFIG,
    NOW,
    eja02_reuse_scenario,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCORING_POLICY = (
    PROJECT_ROOT / "config" / "design" / "eja02_candidate_scoring_v1.yaml"
)


def _load_policy(path: Path):
    try:
        from cad2gis.design.engineering_scoring import (
            load_candidate_scoring_policy,
        )
    except ModuleNotFoundError:
        pytest.fail("Task 1 scoring-policy loader is not implemented")
    return load_candidate_scoring_policy(path)


def _workspace_api():
    try:
        from cad2gis.design.engineering_workspace_adapter import (
            EngineeringOptionArtifacts,
            build_engineering_options,
            build_engineering_scenario,
        )
    except ModuleNotFoundError:
        pytest.fail("Task 1 engineering-workspace adapter is not implemented")
    return EngineeringOptionArtifacts, build_engineering_options, build_engineering_scenario


@pytest.fixture(scope="module")
def eja02_result():
    return run_unified_assisted_design(
        UnifiedDesignRequest(
            "EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW
        )
    )


def _write_policy(path: Path, metrics: str, **overrides: str) -> Path:
    values = {
        "project_id": "EJA02-MRJ02",
        "detail_level": "BASE",
        "assignment_scope": "FULL_DEMAND",
        "authority": "RESEARCH_TEST_POLICY",
    }
    values.update(overrides)
    path.write_text(
        f"""schema_version: '1.0'
policy_id: EJA02-CANDIDATE-COMPARISON-V1
project_id: {values['project_id']}
detail_level: {values['detail_level']}
assignment_scope: {values['assignment_scope']}
authority: {values['authority']}
rule_refs:
  - MRC-EJA02-CANDIDATE-COMPARISON-001@1.0.0
metrics:
{metrics}
""",
        encoding="utf-8",
    )
    return path


def test_scoring_policy_loads_exact_research_weights_and_normalization() -> None:
    policy = _load_policy(SCORING_POLICY)

    assert policy.project_id == "EJA02-MRJ02"
    assert policy.detail_level == "BASE"
    assert policy.assignment_scope.value == "FULL_DEMAND"
    assert policy.authority == "RESEARCH_TEST_POLICY"
    assert dict(policy.metric_weights) == {
        "BOX_REUSE_RATIO": 0.15,
        "DEMAND_COVERAGE_RATIO": 0.35,
        "ROOT_REACHABLE_BOX_RATIO": 0.30,
        "ROUTE_BOX_COVERAGE_RATIO": 0.20,
    }
    assert {
        (item.metric_code, item.direction.value, item.lower_bound, item.upper_bound)
        for item in policy.normalization_rules
    } == {
        ("BOX_REUSE_RATIO", "HIGHER_IS_BETTER", 0.0, 1.0),
        ("DEMAND_COVERAGE_RATIO", "HIGHER_IS_BETTER", 0.0, 1.0),
        ("ROOT_REACHABLE_BOX_RATIO", "HIGHER_IS_BETTER", 0.0, 1.0),
        ("ROUTE_BOX_COVERAGE_RATIO", "HIGHER_IS_BETTER", 0.0, 1.0),
    }
    assert policy.rule_refs
    assert all(item.rule_refs for item in policy.normalization_rules)


@pytest.mark.parametrize(
    "metrics",
    [
        """  - code: DEMAND_COVERAGE_RATIO
    weight: 0.5
    direction: HIGHER_IS_BETTER
    minimum: 0.0
    maximum: 1.0
    rule_refs: [RULE@1]
  - code: DEMAND_COVERAGE_RATIO
    weight: 0.5
    direction: HIGHER_IS_BETTER
    minimum: 0.0
    maximum: 1.0
    rule_refs: [RULE@1]""",
        f"""  - code: DEMAND_COVERAGE_RATIO
    weight: {math.inf}
    direction: HIGHER_IS_BETTER
    minimum: 0.0
    maximum: 1.0
    rule_refs: [RULE@1]""",
        """  - code: DEMAND_COVERAGE_RATIO
    weight: 1.0
    direction: SIDEWAYS
    minimum: 0.0
    maximum: 1.0
    rule_refs: [RULE@1]""",
    ],
)
def test_scoring_policy_rejects_malformed_metrics(tmp_path: Path, metrics: str) -> None:
    path = _write_policy(tmp_path / "bad.yaml", metrics)

    with pytest.raises(
        StageContractError, match="CANDIDATE_SCORING_POLICY_FILE_INVALID"
    ):
        _load_policy(path)


@pytest.mark.parametrize(
    ("override", "value"),
    [
        ("project_id", "HCA02"),
        ("detail_level", "DETAILED"),
        ("assignment_scope", "INCREMENTAL_TARGET"),
    ],
)
def test_scoring_policy_preserves_scope_selectors_for_bridge_validation(
    tmp_path: Path, override: str, value: str
) -> None:
    metrics = """  - code: DEMAND_COVERAGE_RATIO
    weight: 1.0
    direction: HIGHER_IS_BETTER
    minimum: 0.0
    maximum: 1.0
    rule_refs: [RULE@1]"""
    path = _write_policy(tmp_path / "wrong_scope.yaml", metrics, **{override: value})
    policy = _load_policy(path)

    actual = getattr(policy, override)
    if override == "assignment_scope":
        actual = actual.value
    assert actual == value


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("project_id", "HCA02"),
        ("detail_level", "DETAILED"),
        ("assignment_scope", "INCREMENTAL_TARGET"),
    ],
)
def test_bridge_rejects_scoring_policy_scope_mismatch(
    eja02_result, field: str, value: str
) -> None:
    from cad2gis.design.candidate_evaluation import CandidateScoringPolicy

    _, build_options, _ = _workspace_api()
    base = _load_policy(SCORING_POLICY)
    values = {
        "policy_id": base.policy_id,
        "project_id": base.project_id,
        "detail_level": base.detail_level,
        "assignment_scope": base.assignment_scope,
        "metric_weights": base.metric_weights,
        "required_metric_codes": base.required_metric_codes,
        "normalization_rules": base.normalization_rules,
        "authority": base.authority,
        "rule_refs": base.rule_refs,
    }
    values[field] = value
    policy = CandidateScoringPolicy.create(**values)

    with pytest.raises(
        StageContractError, match="CANDIDATE_SCORING_POLICY_SCOPE_MISMATCH"
    ):
        build_options(eja02_result, policy)


def test_bridge_builds_ranked_isolated_artifacts_for_every_option(
    eja02_result,
) -> None:
    artifacts_type, build_options, build_scenario = _workspace_api()
    policy = _load_policy(SCORING_POLICY)

    options = build_options(eja02_result, policy)
    reversed_result = replace(
        eja02_result,
        native_result=replace(
            eja02_result.native_result,
            options=tuple(reversed(eja02_result.native_result.options)),
        ),
    )
    reversed_options = build_options(reversed_result, policy)

    assert len(options) == eja02_result.option_count == 3
    assert all(isinstance(item, artifacts_type) for item in options)
    assert [item.scorecard.to_record() for item in options] == [
        item.scorecard.to_record() for item in reversed_options
    ]
    assert [item.candidate_package.option_key for item in options] == sorted(
        item.candidate_package.option_key for item in options
    )
    assert len({item.scenario.scenario_id for item in options}) == len(options)
    assert all(build_scenario(eja02_result, item).to_record() == item.scenario.to_record() for item in options)

    for item in options:
        service_relations = [
            relation
            for relation in item.scenario.candidate_relations
            if relation.relation_type == "SERVES_PREMISE"
        ]
        assert len(service_relations) == len(item.candidate_package.assignments)
        assert {relation.candidate_id for relation in service_relations} == {
            assignment.source_relation_id
            for assignment in item.candidate_package.assignments
        }
        assert {box.box_candidate_id for box in item.engineering_snapshot.boxes} <= {
            candidate.candidate_id for candidate in item.scenario.candidate_objects
        }
        assert item.scenario.metadata["option_key"] == item.candidate_package.option_key
        assert item.scenario.metadata["publication_status"] == "NOT_PUBLISHED"
        assert item.scenario.metadata["construction_grade"] is False

    overlapping = (
        {candidate.candidate_id for candidate in options[0].scenario.candidate_objects}
        & {candidate.candidate_id for candidate in options[1].scenario.candidate_objects}
    )
    assert overlapping
    shared_id = sorted(overlapping)[0]
    assert {
        (item.scenario.scenario_id, candidate.candidate_id)
        for item in options[:2]
        for candidate in item.scenario.candidate_objects
        if candidate.candidate_id == shared_id
    } == {
        (options[0].scenario.scenario_id, shared_id),
        (options[1].scenario.scenario_id, shared_id),
    }


def test_bridge_exposes_hard_failures_and_unverifiable_constraints(
    eja02_result,
) -> None:
    _, build_options, _ = _workspace_api()
    item = build_options(eja02_result, _load_policy(SCORING_POLICY))[0]

    expected = set(item.scorecard.hard_failure_codes) | set(
        item.scorecard.hard_unverifiable_codes
    )
    assert expected
    assert item.scenario.metadata["option_hard_failure_codes"] == list(
        item.scorecard.hard_failure_codes
    )
    assert item.scenario.metadata["option_hard_unverifiable_codes"] == list(
        item.scorecard.hard_unverifiable_codes
    )
    assert all(
        expected <= {constraint.rule_id for constraint in candidate.constraint_results}
        for candidate in item.scenario.candidate_objects
    )
    route_gate_codes = {"ROOT_REACHABILITY", "ROUTE_COMPLETENESS"} & expected
    assert route_gate_codes
    assert all(
        route_gate_codes.isdisjoint(
            constraint.rule_id for constraint in relation.constraint_results
        )
        for relation in item.scenario.candidate_relations
    )
    assert all(
        "LOGICAL_ASSIGNMENT_SCOPE"
        in {constraint.rule_id for constraint in relation.constraint_results}
        for relation in item.scenario.candidate_relations
    )
    assert all(
        not any(
            constraint.hard_constraint
            and constraint.status
            in {
                ConstraintStatus.FAIL,
                ConstraintStatus.UNVERIFIABLE,
                ConstraintStatus.ERROR,
            }
            for constraint in relation.constraint_results
        )
        for relation in item.scenario.candidate_relations
    )


def test_missing_native_route_geometry_stays_explicit_and_never_becomes_a_line(
    eja02_result,
) -> None:
    _, build_options, _ = _workspace_api()
    result = eja02_result
    option = result.native_result.options[0]
    native_route = option.routing.candidate_objects[0]
    proposed_geometry = native_route.proposed_geometry
    original_geometry = native_route.original_geometry
    try:
        native_route.proposed_geometry = None
        native_route.original_geometry = None
        options = build_options(result, _load_policy(SCORING_POLICY))
    finally:
        native_route.proposed_geometry = proposed_geometry
        native_route.original_geometry = original_geometry
    item = next(
        artifact
        for artifact in options
        if artifact.candidate_package.option_key == option.objective
    )
    route = next(
        candidate
        for candidate in item.scenario.candidate_objects
        if candidate.candidate_id == native_route.candidate_id
    )

    assert route.feature_type == "CABLE"
    assert route.proposed_geometry is None
    assert route.original_geometry is None
    assert route.attributes["geometry_status"] == "GEOMETRY_UNAVAILABLE"

