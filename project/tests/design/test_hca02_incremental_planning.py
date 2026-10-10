from __future__ import annotations

from pathlib import Path
from types import MappingProxyType

from cad2gis.design import (
    Hca02Objective,
    RuleAuthorityLevel,
    RuleExecutionContext,
    RuleExecutionMode,
    audit_hca02_input,
    load_engineering_rule_registry,
    normalize_hca02_incremental_demands,
    plan_hca02_incremental_options,
)
from cad2gis.survey_scenarios import ProjectedSurveyScenario
from tests.design.test_hca02_input_audit import NOW, RULE_DIGEST, _input, _scenario

CONFIG = Path(__file__).parents[2] / "config"
BASE_RULES = CONFIG / "engineering_rules" / "base.yaml"
MOROCCO_RULES = CONFIG / "engineering_rules" / "research" / "morocco_observed.yaml"
MVP = CONFIG / "design" / "hca02_mvp.yaml"


def _plan(scenario=None):
    planner_input = _input(scenario)
    audit = audit_hca02_input(planner_input, rule_digest=RULE_DIGEST, generated_at=NOW)
    demand = normalize_hca02_incremental_demands(
        planner_input,
        audit.stage_run,
        rule_digest=RULE_DIGEST,
        generated_at=NOW,
    )
    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="HCA02",
        scenario_id="hca02_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        BASE_RULES,
        MOROCCO_RULES,
        execution_context=context,
    )
    return planner_input, demand, context, registry, plan_hca02_incremental_options(
        planner_input,
        demand,
        registry=registry,
        execution_context=context,
        config_path=MVP,
        generated_at=NOW,
    )


def _pbo(option):
    return [
        item
        for item in option.candidate_objects
        if item.feature_type == "BOITE" and item.attributes["TYPE"] == "PBO"
    ]


def test_hca02_scenario_activates_pbo8_and_villa_distance_assumptions_only() -> None:
    _, _, context, registry, _ = _plan()
    active = {rule.rule_id: rule for rule in registry.active_rules(execution_context=context)}

    assert active["MRC-HCA02-PBO8-001"].parameters["observed_capacity"] == 8
    assert active["MRC-HCA02-PBO8-001"].authority_level is RuleAuthorityLevel.RESEARCH_VALIDATED
    assert active["MRC-HCA02-VILLA-DROP-TEST-001"].parameters["maximum_m"] == 40.0
    assert active["MRC-HCA02-VILLA-DROP-TEST-001"].authority_level is RuleAuthorityLevel.TEST_ONLY


def test_collective_targets_receive_per_building_pbo8_and_vertical_access_candidates() -> None:
    _, _, _, _, options = _plan()

    for option in options:
        collective = [item for item in _pbo(option) if item.attributes["building_type"] == "IMMEUBLE COLLECTIF"]
        vertical_ptech = [
            item
            for item in option.candidate_objects
            if item.feature_type == "PTECH" and item.attributes["access_strategy"] == "INDOOR_VERTICAL"
        ]
        assert len(collective) == 29
        assert len(vertical_ptech) == 29
        assert {item.attributes["capacity"] for item in collective} == {8}
        assert {item.attributes["allocated_demand"] for item in collective} == {8}
        assert all(item.attributes["construction_grade"] is False for item in collective)


def test_villa_clusters_respect_capacity_distance_and_cover_each_target_once() -> None:
    _, demand, _, _, options = _plan()
    villa_ids = {
        item.premise_id for item in demand.target_demands if item.building_type == "VILLA"
    }

    for option in options:
        villa_pbos = [item for item in _pbo(option) if item.attributes["building_type"] == "VILLA"]
        assigned = [
            premise_id
            for item in villa_pbos
            for premise_id in item.attributes["premise_ids"]
        ]
        assert set(assigned) == villa_ids
        assert len(assigned) == len(set(assigned)) == 16
        assert all(item.attributes["allocated_demand"] <= 8 for item in villa_pbos)
        assert all(item.attributes["max_drop_distance_m"] <= 40.0 for item in villa_pbos)


def test_three_objectives_are_distinct_and_distance_balanced_never_increases_max_drop() -> None:
    _, _, _, _, options = _plan()
    by_objective = {option.objective: option for option in options}

    assert set(by_objective) == set(Hca02Objective)
    assert by_objective[Hca02Objective.FEWER_NEW_DEVICES].metrics["villa_pbo_count"] <= by_objective[
        Hca02Objective.DISTANCE_BALANCED
    ].metrics["villa_pbo_count"]
    assert by_objective[Hca02Objective.DISTANCE_BALANCED].metrics["max_drop_distance_m"] <= by_objective[
        Hca02Objective.FEWER_NEW_DEVICES
    ].metrics["max_drop_distance_m"]
    assert {
        option.metrics["objective"] for option in options
    } == {item.value for item in Hca02Objective}


def test_planning_is_stable_when_public_building_rows_are_shuffled() -> None:
    original = _scenario()
    source = _scenario()
    layers = dict(source.public_layers)
    layers["IMB"] = layers["IMB"].sample(frac=1.0, random_state=99)
    shuffled = ProjectedSurveyScenario(
        scenario_id=source.scenario_id,
        profile_id=source.profile_id,
        random_seed=source.random_seed,
        public_layers=MappingProxyType(layers),
        hidden_layers=source.hidden_layers,
        evidence=source.evidence,
        correspondences=source.correspondences,
        masked_fields=source.masked_fields,
        source_fingerprints=source.source_fingerprints,
        semantic_digest=source.semantic_digest,
        transformations=source.transformations,
    )

    _, _, _, _, left = _plan(original)
    _, _, _, _, right = _plan(shuffled)

    assert [option.objective for option in left] == [option.objective for option in right]
    assert [
        sorted(item.candidate_id for item in option.candidate_objects) for option in left
    ] == [
        sorted(item.candidate_id for item in option.candidate_objects) for option in right
    ]
    assert [option.metrics for option in left] == [option.metrics for option in right]


def test_planning_does_not_mutate_public_deployed_resources_and_reports_unknown_bpe_capacity() -> None:
    planner_input, _, _, _, options = _plan()
    snapshots = {
        layer: planner_input.public_layers[layer].copy(deep=True)
        for layer in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
    }

    for option in options:
        assert "BPE_CAPACITY_UNCONFIRMED" in {item.code for item in option.findings}
        assert option.metrics["construction_grade"] is False
        assert option.metrics["target_count"] == 45
        assert option.metrics["target_demand"] == 248
        assert option.metrics["new_ptech_count"] == option.metrics["total_pbo_count"]
        assert option.metrics["new_infrastructure_count"] == option.metrics["total_pbo_count"]
        assert option.metrics["logical_uplink_count"] == option.metrics["total_pbo_count"]
        assert option.metrics["carrier_uncovered_pbo_count"] == option.metrics["total_pbo_count"]
        assert option.metrics["review_gap_total_m"] == 0.0
    for layer, before in snapshots.items():
        assert planner_input.public_layers[layer].equals(before)


def test_planning_reports_missing_and_mismatched_surveyed_access() -> None:
    scenario = _scenario()
    scenario.public_layers["IMB"].at[71, "RACCORDEME"] = "SOUTERRAIN"
    scenario.public_layers["IMB"].at[72, "RACCORDEME"] = None

    _, _, _, _, options = _plan(scenario)

    for option in options:
        codes = {item.code for item in option.findings}
        assert "ACCESS_STRATEGY_MISMATCH" in codes
        assert "ACCESS_EVIDENCE_MISSING" in codes
        assert option.metrics["access_mismatch_count"] == 1
        assert option.metrics["access_unknown_count"] == 1
