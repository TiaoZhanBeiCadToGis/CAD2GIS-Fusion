from __future__ import annotations

from cad2gis.design import plan_eja02_cable_capacity
from tests.design.test_eja02_routing import _full_pipeline, _reuse_scenario
from tests.design.test_pbo_planning import NOW


def test_logical_tree_produces_conserved_cable_and_raccordement_requirements() -> None:
    planner_input, registry, aggregation, access = _full_pipeline(_reuse_scenario())
    from cad2gis.design import plan_eja02_carrier_routes

    routing = plan_eja02_carrier_routes(
        planner_input, aggregation, access, rule_digest=registry.digest, generated_at=NOW
    )
    capacity = plan_eja02_cable_capacity(
        planner_input,
        aggregation,
        access,
        routing,
        rule_digest=registry.digest,
        generated_at=NOW,
    )

    assert capacity.report.hard_failure_codes == ()
    assert capacity.report.unverifiable_codes == ("CAPACITY_RULE_MISSING",)
    assert len(capacity.requirements) == 12 + 93 + 93
    assert {item.requirement_type for item in capacity.requirements} == {
        "PM_TO_BPE", "BPE_TO_PBO", "RACCORDEMENT"
    }
    assert all(item.required_capacity > 0 for item in capacity.requirements)
    assert all(item.selected_capacity is None for item in capacity.requirements)
    assert capacity.report.metrics["root_required_capacity"] == 804
    assert capacity.report.metrics["demand_conservation_error"] == 0
    assert capacity.report.metrics["fibre_detail_generated"] is False


def test_capacity_stage_stops_when_carrier_routing_is_hard_blocked() -> None:
    from cad2gis.design import plan_eja02_carrier_routes
    from tests.design.test_pbo_planning import _scenario

    planner_input, registry, aggregation, access = _full_pipeline(_scenario())
    routing = plan_eja02_carrier_routes(
        planner_input, aggregation, access, rule_digest=registry.digest, generated_at=NOW
    )
    capacity = plan_eja02_cable_capacity(
        planner_input,
        aggregation,
        access,
        routing,
        rule_digest=registry.digest,
        generated_at=NOW,
    )

    assert capacity.requirements == ()
    assert capacity.report.hard_failure_codes == ("UPSTREAM_BLOCKED",)

