from __future__ import annotations

from importlib import import_module

import pytest
from cad2gis.design import (
    CandidateKind,
    CandidateObject,
    CandidateRelation,
    ConstraintResult,
    ConstraintStatus,
    DesignMode,
    Scenario,
    SpatialStatus,
)
from shapely.geometry import LineString, Point


def _design_api():
    try:
        constraints = import_module("cad2gis.design.constraints")
        scoring = import_module("cad2gis.design.scoring")
    except ModuleNotFoundError:
        pytest.fail("structural constraints and scoring modules are not implemented")
    return constraints.evaluate_structural_constraints, scoring.score_scenario


def _object(
    candidate_id: str,
    *,
    feature_type: str = "CABLE",
    input_version: str = "input-v1",
    geometry=None,
) -> CandidateObject:
    return CandidateObject(
        scenario_id="scenario-1",
        candidate_id=candidate_id,
        candidate_kind=CandidateKind.DESIGN_CANDIDATE,
        feature_type=feature_type,
        source_objects=[f"source-{candidate_id}"],
        generation_rule="RULE_V1",
        design_reason="Test an explicit structural contract.",
        input_version=input_version,
        rule_version="rule-v1",
        confidence=0.8,
        proposed_geometry=(
            geometry
            if geometry is not None
            else LineString([(0.0, 0.0), (2.0, 0.0)])
        ),
    )


def _relation(
    *,
    source_object_id: str = "source-a",
    target_object_id: str = "source-b",
) -> CandidateRelation:
    return CandidateRelation(
        scenario_id="scenario-1",
        candidate_id="relation-1",
        candidate_kind=CandidateKind.DERIVED_CANDIDATE,
        relation_type="LOGICAL_UPSTREAM",
        source_object_id=source_object_id,
        target_object_id=target_object_id,
        source_objects=[source_object_id, target_object_id],
        generation_rule="RULE_V1",
        design_reason="Test an explicit relation contract.",
        input_version="input-v1",
        rule_version="rule-v1",
        confidence=0.9,
    )


def _scenario(
    *,
    spatial_status: SpatialStatus = SpatialStatus.GEOREFERENCED,
    objects: list[CandidateObject] | None = None,
    relations: list[CandidateRelation] | None = None,
) -> Scenario:
    return Scenario(
        scenario_id="scenario-1",
        mode=DesignMode.COMPLETION,
        spatial_status=spatial_status,
        input_version="input-v1",
        rule_version="rule-v1",
        input_manifest_ref="design_inputs/input-v1/design_input_manifest.json",
        profile="morocco_aga",
        candidate_objects=objects or [],
        candidate_relations=relations or [],
    )


def _by_rule_and_candidate(results):
    return {
        (item.rule_id, item.candidate_ids[0] if item.candidate_ids else None): item
        for item in results
    }


def test_structural_constraints_detect_version_mismatch_and_self_loop_without_mutation():
    evaluate, _ = _design_api()
    candidate = _object("candidate-1", input_version="stale-input")
    relation = _relation(source_object_id="same", target_object_id="same")
    scenario = _scenario(objects=[candidate], relations=[relation])
    before = scenario.to_record()

    results = evaluate(
        scenario,
        known_object_ids={"same"},
        metric_outputs_requested=False,
    )
    indexed = _by_rule_and_candidate(results)

    assert indexed[("SCENARIO_VERSION_MATCH", "candidate-1")].status is ConstraintStatus.FAIL
    assert indexed[("NO_RELATION_SELF_LOOP", "relation-1")].status is ConstraintStatus.FAIL
    assert scenario.to_record() == before


def test_relation_references_are_unverifiable_until_explicit_object_ids_arrive():
    evaluate, _ = _design_api()
    scenario = _scenario(relations=[_relation()])

    unknown = _by_rule_and_candidate(evaluate(scenario))
    incomplete = _by_rule_and_candidate(
        evaluate(scenario, known_object_ids={"source-a"})
    )
    complete = _by_rule_and_candidate(
        evaluate(scenario, known_object_ids={"source-a", "source-b"})
    )

    key = ("RELATION_REFERENCES_EXIST", "relation-1")
    assert unknown[key].status is ConstraintStatus.UNVERIFIABLE
    assert unknown[key].details == {"missing_input": "known_object_ids"}
    assert incomplete[key].status is ConstraintStatus.FAIL
    assert incomplete[key].details == {"missing_object_ids": ["source-b"]}
    assert complete[key].status is ConstraintStatus.PASS


def test_zero_length_rule_applies_only_to_linear_business_candidates():
    evaluate, _ = _design_api()
    zero_cable = _object(
        "zero-cable",
        geometry=LineString([(1.0, 1.0), (1.0, 1.0)]),
    )
    point_boite = _object(
        "point-boite",
        feature_type="BOITE",
        geometry=Point(1.0, 1.0),
    )

    results = _by_rule_and_candidate(
        evaluate(_scenario(objects=[zero_cable, point_boite]))
    )

    assert results[("NO_ZERO_LENGTH_LINEAR_GEOMETRY", "zero-cable")].status is ConstraintStatus.FAIL
    assert results[("NO_ZERO_LENGTH_LINEAR_GEOMETRY", "point-boite")].status is ConstraintStatus.NOT_APPLICABLE


def test_relative_space_blocks_metric_outputs_but_allows_logical_topology():
    evaluate, _ = _design_api()
    scenario = _scenario(spatial_status=SpatialStatus.RELATIVE_SPACE)

    logical = _by_rule_and_candidate(
        evaluate(scenario, metric_outputs_requested=False)
    )
    metric = _by_rule_and_candidate(
        evaluate(scenario, metric_outputs_requested=True)
    )

    key = ("METRIC_ENGINEERING_OUTPUT_ALLOWED", None)
    assert logical[key].status is ConstraintStatus.NOT_APPLICABLE
    assert metric[key].status is ConstraintStatus.FAIL
    assert metric[key].details == {"spatial_status": "RELATIVE_SPACE"}


@pytest.mark.parametrize(
    "blocking_status",
    [ConstraintStatus.FAIL, ConstraintStatus.UNVERIFIABLE, ConstraintStatus.ERROR],
)
def test_hard_constraint_cannot_be_masked_by_high_score(blocking_status):
    _, score_scenario = _design_api()
    constraint = ConstraintResult(
        rule_id="CAPACITY_EVIDENCE",
        status=blocking_status,
        hard_constraint=True,
        candidate_ids=["candidate-1"],
    )

    score = score_scenario(
        constraints=[constraint],
        components={"coverage": 1.0, "reuse": 1.0},
        weights={"coverage": 0.5, "reuse": 0.5},
    )

    assert score.eligible is False
    assert score.total_score is None
    assert score.ineligible_reasons == [
        f"CAPACITY_EVIDENCE:{blocking_status.value}"
    ]


def test_scoring_needs_explicit_complete_weights_and_preserves_unknown_components():
    _, score_scenario = _design_api()
    constraints = [
        ConstraintResult(
            rule_id="NO_SELF_LOOP",
            status=ConstraintStatus.PASS,
            hard_constraint=True,
        )
    ]

    unknown = score_scenario(
        constraints=constraints,
        components={"coverage": 0.8, "risk": None},
        weights={"coverage": 0.7, "risk": 0.3},
    )
    without_weights = score_scenario(
        constraints=constraints,
        components={"coverage": 0.8, "reuse": 0.5},
        weights=None,
    )
    explicit = score_scenario(
        constraints=constraints,
        components={"coverage": 0.8, "reuse": 0.5},
        weights={"coverage": 0.5, "reuse": 0.5},
    )

    assert unknown.eligible is True
    assert unknown.total_score is None
    assert without_weights.total_score is None
    assert explicit.total_score == pytest.approx(0.65)
    with pytest.raises(ValueError, match="same component names"):
        score_scenario(
            constraints=constraints,
            components={"coverage": 0.8, "reuse": 0.5},
            weights={"coverage": 1.0},
        )


def test_constraint_and_scoring_functions_are_public_design_api():
    evaluate, score_scenario = _design_api()
    design = import_module("cad2gis.design")

    assert design.evaluate_structural_constraints is evaluate
    assert design.score_scenario is score_scenario
