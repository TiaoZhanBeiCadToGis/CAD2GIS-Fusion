from __future__ import annotations

from cad2gis.design import (
    build_eja02_logical_tree,
    generate_eja02_aggregation_plans,
    plan_eja02_access_points,
)
from tests.design.test_aggregation import MVP_CONFIG, NOW, _scenario_pipeline


def _access_pipeline():
    planner_input, registry, context, pbo = _scenario_pipeline()
    aggregation = generate_eja02_aggregation_plans(
        planner_input, pbo, registry=registry, execution_context=context,
        config_path=MVP_CONFIG, generated_at=NOW,
    )[0]
    tree = build_eja02_logical_tree(
        planner_input, pbo, aggregation, rule_digest=registry.digest, generated_at=NOW
    )
    access = plan_eja02_access_points(
        planner_input, pbo, tree, rule_digest=registry.digest, generated_at=NOW
    )
    return planner_input, registry, context, pbo, aggregation, tree, access


def test_each_pbo_gets_distinct_logical_indoor_ptech_even_when_colocated() -> None:
    _, _, _, pbo, _, _, access = _access_pipeline()

    assert access.report.hard_failure_codes == ()
    assert len(access.candidate_objects) == len(pbo.candidate_objects) == 93
    assert len({item.candidate_id for item in access.candidate_objects}) == 93
    assert all(item.feature_type == "PTECH" for item in access.candidate_objects)
    assert all(item.attributes["TYPE"] == "IMMEUBLE" for item in access.candidate_objects)
    assert all(item.attributes["logical_location_only"] is True for item in access.candidate_objects)
    first_premise = pbo.candidate_objects[0].attributes["premise_id"]
    colocated = [
        item for item in access.candidate_objects if item.attributes["premise_id"] == first_premise
    ]
    assert len(colocated) == 2
    assert colocated[0].candidate_id != colocated[1].candidate_id
    assert colocated[0].proposed_geometry.equals(colocated[1].proposed_geometry)
