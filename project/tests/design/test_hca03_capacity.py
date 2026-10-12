from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from cad2gis.design import (
    Hca03DesignMode,
    Hca03RoutingObjective,
    RuleExecutionContext,
    RuleExecutionMode,
    load_engineering_rule_registry,
    plan_hca03_capacity,
    select_hca03_schemes,
)
from tests.design.test_hca03_corridor import _corridor
from tests.design.test_hca03_incremental_planning import NOW, RULE_DIGEST

PROJECT = Path(__file__).parents[2]
CONFIG = PROJECT / "config"


def _inputs():
    planner_input, option, corridor = _corridor()
    scheme = next(
        item
        for item in select_hca03_schemes(
            planner_input,
            option,
            corridor,
            rule_digest=RULE_DIGEST,
            generated_at=NOW,
        )
        if item.routing_objective is Hca03RoutingObjective.LOAD_BALANCED
    )
    context = RuleExecutionContext(
        mode=RuleExecutionMode.SCENARIO,
        profile_id="MOROCCO_OBSERVED",
        project_id="HCA03",
        scenario_id="hca03_mvp_v1",
    )
    registry = load_engineering_rule_registry(
        CONFIG / "engineering_rules" / "base.yaml",
        CONFIG / "engineering_rules" / "research" / "morocco_observed.yaml",
        execution_context=context,
    )
    return planner_input, scheme, context, registry


def _codes(result) -> set[str]:
    return {item.code for item in result.findings}


def test_conservative_capacity_keeps_unknown_product_values_empty() -> None:
    planner_input, scheme, context, registry = _inputs()
    result = plan_hca03_capacity(
        planner_input,
        scheme,
        mode=Hca03DesignMode.CONSERVATIVE,
        registry=registry,
        execution_context=context,
        generated_at=NOW,
    )

    demand_by_pbo = {item.pbo_candidate_id: item.allocated_demand for item in scheme.assignments}
    assert len(result.requirements) == len(scheme.assignments) == 39
    assert all(
        item.required_service_units == demand_by_pbo[item.pbo_candidate_id]
        for item in result.requirements
    )
    assert all(item.required_fibres is None for item in result.requirements)
    assert all(item.selected_capacity is None for item in result.requirements)
    assert all(item.module_size is None for item in result.requirements)
    assert result.assumption_manifest == ()
    assert {
        "SPLITTER_RULE_MISSING",
        "PORT_RULE_MISSING",
        "CABLE_CATALOGUE_MISSING",
        "UPSTREAM_FIBRE_UNRESOLVED",
    } <= _codes(result)


def test_capacity_does_not_consume_observed_cable_fibre_counts() -> None:
    planner_input, scheme, context, registry = _inputs()
    baseline = plan_hca03_capacity(
        planner_input,
        scheme,
        mode=Hca03DesignMode.CONSERVATIVE,
        registry=registry,
        execution_context=context,
        generated_at=NOW,
    )
    layers = dict(planner_input.public_layers)
    cable = layers["CABLE"].copy(deep=True)
    cable["NB_FIBRE_U"] = 123456
    cable["NB_FIBRE_D"] = 654321
    layers["CABLE"] = cable
    altered = replace(planner_input, public_layers=type(planner_input.public_layers)(layers))
    repeated = plan_hca03_capacity(
        altered,
        scheme,
        mode=Hca03DesignMode.CONSERVATIVE,
        registry=registry,
        execution_context=context,
        generated_at=NOW,
    )

    assert repeated.requirements == baseline.requirements
    assert repeated.bpe_loads == baseline.bpe_loads


def test_scenario_capacity_uses_only_declared_test_assumptions() -> None:
    planner_input, scheme, context, registry = _inputs()
    result = plan_hca03_capacity(
        planner_input,
        scheme,
        mode=Hca03DesignMode.SCENARIO_TEST,
        registry=registry,
        execution_context=context,
        generated_at=NOW,
    )

    assert result.report.hard_failure_codes == ()
    assert result.assumption_manifest == (
        "MRC-HCA03-BPE-PBO16-TEST-001@1.0.0",
        "MRC-HCA03-FIBRE-UNIT-TEST-001@1.0.0",
    )
    assert all(item.required_fibres == item.required_service_units for item in result.requirements)
    assert all(item.selected_capacity == 16 for item in result.requirements)
    assert all(item.module_size == 4 for item in result.requirements)
    assert all(item.authority == "TEST_ASSUMPTION" for item in result.requirements)
    assert all(item.candidate_branch_capacity == 16 for item in result.bpe_loads)
    assert "UPSTREAM_FIBRE_UNRESOLVED" in _codes(result)


def test_scenario_capacity_blocks_branch_above_catalogue() -> None:
    planner_input, scheme, context, registry = _inputs()
    oversized = replace(
        scheme,
        assignments=(replace(scheme.assignments[0], allocated_demand=17), *scheme.assignments[1:]),
    )

    result = plan_hca03_capacity(
        planner_input,
        oversized,
        mode=Hca03DesignMode.SCENARIO_TEST,
        registry=registry,
        execution_context=context,
        generated_at=NOW,
    )

    requirement = next(
        item for item in result.requirements if item.pbo_candidate_id == scheme.assignments[0].pbo_candidate_id
    )
    assert requirement.required_fibres == 17
    assert requirement.selected_capacity is None
    assert "BRANCH_CAPACITY_EXCEEDED" in result.report.hard_failure_codes


def test_scenario_capacity_rejects_non_scenario_execution() -> None:
    planner_input, scheme, _, registry = _inputs()
    formal = RuleExecutionContext(mode=RuleExecutionMode.FORMAL)

    result = plan_hca03_capacity(
        planner_input,
        scheme,
        mode=Hca03DesignMode.SCENARIO_TEST,
        registry=registry,
        execution_context=formal,
        generated_at=NOW,
    )

    assert result.requirements == ()
    assert result.report.hard_failure_codes == ("TEST_ASSUMPTION_REQUIRED",)
