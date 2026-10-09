from __future__ import annotations

import pytest
from cad2gis.design import (
    AggregationObjective,
    Eja02PlannerInput,
    RuleExecutionContext,
    RuleExecutionMode,
    StageContractError,
    audit_eja02_input,
    generate_eja02_aggregation_plans,
    load_engineering_rule_registry,
    normalize_eja02_demands,
    plan_eja02_pbos,
    plan_eja02_service_domain,
)
from tests.design.test_pbo_planning import CONFIG, NOW, _scenario

MVP_CONFIG = CONFIG / "design" / "eja02_mvp.yaml"


def _scenario_pipeline():
    planner_input = Eja02PlannerInput.from_scenario(
        _scenario(),
        project_id="EJA02-MRJ02",
        execution_mode=RuleExecutionMode.SCENARIO,
        public_source_roles=("SURVEY_INPUT",),
    )
    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="EJA02-MRJ02",
        scenario_id="eja02_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        CONFIG / "engineering_rules" / "base.yaml",
        CONFIG / "engineering_rules" / "research" / "morocco_observed.yaml",
        execution_context=context,
    )
    audit = audit_eja02_input(planner_input, rule_digest=registry.digest, generated_at=NOW)
    demand = normalize_eja02_demands(
        planner_input, audit.stage_run, rule_digest=registry.digest, generated_at=NOW
    )
    service = plan_eja02_service_domain(
        planner_input, demand, rule_digest=registry.digest, generated_at=NOW
    )
    pbo = plan_eja02_pbos(
        planner_input, demand, service, registry=registry, execution_context=context, generated_at=NOW
    )
    return planner_input, registry, context, pbo


def test_three_aggregation_objectives_generate_logical_bpes_without_fake_geometry() -> None:
    planner_input, registry, context, pbo = _scenario_pipeline()

    plans = generate_eja02_aggregation_plans(
        planner_input,
        pbo,
        registry=registry,
        execution_context=context,
        config_path=MVP_CONFIG,
        generated_at=NOW,
    )

    assert [item.objective for item in plans] == [
        AggregationObjective.BALANCED_CAPACITY,
        AggregationObjective.FEWER_AGGREGATORS,
        AggregationObjective.CARRIER_AWARE,
    ]
    assert [len(item.candidate_objects) for item in plans] == [12, 8, 12]
    assert all(8 <= len(item.candidate_objects) <= 24 for item in plans)
    assert all(
        candidate.feature_type == "BOITE"
        and candidate.attributes["TYPE"] == "BPE"
        and candidate.proposed_geometry is None
        and candidate.attributes["logical_location_only"] is True
        for plan in plans
        for candidate in plan.candidate_objects
    )
    carrier = plans[2]
    assert "CARRIER_EVIDENCE_UNAVAILABLE" in carrier.report.unverifiable_codes
    assert carrier.report.metrics["carrier_length"] is None
    assert "15" not in repr([item.report.metrics for item in plans])


def test_balanced_capacity_reduces_load_variance_instead_of_only_relabeling_groups() -> None:
    """Catches BALANCED_CAPACITY falling back to equal-count spatial slices."""
    planner_input, registry, context, pbo = _scenario_pipeline()

    plans = generate_eja02_aggregation_plans(
        planner_input, pbo, registry=registry, execution_context=context,
        config_path=MVP_CONFIG, generated_at=NOW,
    )
    by_objective = {item.objective: item for item in plans}

    balanced = by_objective[AggregationObjective.BALANCED_CAPACITY]
    carrier = by_objective[AggregationObjective.CARRIER_AWARE]
    assert balanced.report.metrics["grouping_strategy"] == "DEMAND_LPT"
    assert balanced.report.metrics["load_variance"] < carrier.report.metrics["load_variance"]


def test_every_pbo_has_one_bpe_parent_and_every_bpe_has_one_pm_parent() -> None:
    planner_input, registry, context, pbo = _scenario_pipeline()
    plans = generate_eja02_aggregation_plans(
        planner_input, pbo, registry=registry, execution_context=context,
        config_path=MVP_CONFIG, generated_at=NOW,
    )

    for plan in plans:
        pbo_parent = [item for item in plan.candidate_relations if item.relation_type == "AGGREGATES_PBO"]
        pm_parent = [item for item in plan.candidate_relations if item.relation_type == "PM_TO_BPE"]
        assert len(pbo_parent) == len(pbo.candidate_objects) == 93
        assert len({item.target_object_id for item in pbo_parent}) == 93
        assert len(pm_parent) == len(plan.candidate_objects)
        assert len({item.target_object_id for item in pm_parent}) == len(plan.candidate_objects)
        assert max(item.attributes["pbo_count"] for item in plan.candidate_objects) <= 12
        assert sum(item.attributes["aggregate_demand"] for item in plan.candidate_objects) == 804
        assert plan.report.hard_failure_codes == ()


def test_each_building_stays_with_one_bpe_in_every_objective() -> None:
    """Catches partition boundaries splitting one building across aggregation branches."""
    planner_input, registry, context, pbo = _scenario_pipeline()
    plans = generate_eja02_aggregation_plans(
        planner_input, pbo, registry=registry, execution_context=context,
        config_path=MVP_CONFIG, generated_at=NOW,
    )
    premise_by_pbo = {
        item.candidate_id: str(item.attributes["premise_id"])
        for item in pbo.candidate_objects
    }

    for plan in plans:
        parents_by_premise: dict[str, set[str]] = {}
        for relation in plan.candidate_relations:
            if relation.relation_type != "AGGREGATES_PBO":
                continue
            premise = premise_by_pbo[relation.target_object_id]
            parents_by_premise.setdefault(premise, set()).add(relation.source_object_id)
        assert all(len(parents) == 1 for parents in parents_by_premise.values())


def test_aggregation_is_deterministic_and_preserves_compatible_lock() -> None:
    planner_input, registry, context, pbo = _scenario_pipeline()
    first = generate_eja02_aggregation_plans(
        planner_input, pbo, registry=registry, execution_context=context,
        config_path=MVP_CONFIG, generated_at=NOW,
    )[0]
    relation = next(item for item in first.candidate_relations if item.relation_type == "AGGREGATES_PBO")
    lock = {relation.target_object_id: relation.source_object_id}

    second = generate_eja02_aggregation_plans(
        planner_input, pbo, registry=registry, execution_context=context,
        config_path=MVP_CONFIG, generated_at=NOW, locked_pbo_parents=lock,
        objectives=(AggregationObjective.BALANCED_CAPACITY,),
    )[0]

    assert [item.to_record() for item in first.candidate_objects] == [
        item.to_record() for item in second.candidate_objects
    ]
    assert any(
        item.target_object_id == relation.target_object_id
        and item.source_object_id == relation.source_object_id
        for item in second.candidate_relations
    )
    with pytest.raises(StageContractError) as caught:
        generate_eja02_aggregation_plans(
            planner_input, pbo, registry=registry, execution_context=context,
            config_path=MVP_CONFIG, generated_at=NOW,
            locked_pbo_parents={relation.target_object_id: "CAND-BPE-NOT-IN-PLAN"},
            objectives=(AggregationObjective.BALANCED_CAPACITY,),
        )
    assert caught.value.code == "LOCK_CONFLICT"
