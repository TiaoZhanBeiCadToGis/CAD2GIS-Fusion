from __future__ import annotations

from dataclasses import replace

from cad2gis.design import (
    CandidateRelation,
    build_eja02_logical_tree,
    generate_eja02_aggregation_plans,
)
from tests.design.test_aggregation import MVP_CONFIG, NOW, _scenario_pipeline


def test_logical_tree_is_single_rooted_reachable_acyclic_and_complete() -> None:
    planner_input, registry, context, pbo = _scenario_pipeline()
    aggregation = generate_eja02_aggregation_plans(
        planner_input, pbo, registry=registry, execution_context=context,
        config_path=MVP_CONFIG, generated_at=NOW,
    )[0]

    tree = build_eja02_logical_tree(
        planner_input,
        pbo,
        aggregation,
        rule_digest=registry.digest,
        generated_at=NOW,
    )

    assert tree.report.hard_failure_codes == ()
    assert tree.report.metrics["root_count"] == 1
    assert tree.report.metrics["reachable_pbo_count"] == 93
    assert tree.report.metrics["pbo_count"] == 93
    assert tree.report.metrics["cycle_count"] == 0
    assert tree.report.metrics["multi_parent_equipment_count"] == 0
    assert tree.report.metrics["orphan_demand_count"] == 0
    assert len(tree.candidate_relations) == (
        len(pbo.candidate_relations)
        + 93
        + len(aggregation.candidate_objects)
    )


def test_logical_tree_detects_cycle_even_when_component_is_disconnected_from_root() -> None:
    planner_input, registry, context, pbo = _scenario_pipeline()
    aggregation = generate_eja02_aggregation_plans(
        planner_input, pbo, registry=registry, execution_context=context,
        config_path=MVP_CONFIG, generated_at=NOW,
    )[0]
    relations = list(aggregation.candidate_relations)
    pm_position = next(
        index for index, item in enumerate(relations) if item.relation_type == "PM_TO_BPE"
    )
    bpe_id = relations[pm_position].target_object_id
    member_pbo = next(
        item.target_object_id
        for item in relations
        if item.relation_type == "AGGREGATES_PBO" and item.source_object_id == bpe_id
    )
    record = relations[pm_position].to_record()
    record["source_object_id"] = member_pbo
    relations[pm_position] = CandidateRelation.from_record(record)
    corrupt = replace(aggregation, candidate_relations=tuple(relations))

    tree = build_eja02_logical_tree(
        planner_input, pbo, corrupt, rule_digest=registry.digest, generated_at=NOW
    )

    assert "LOGICAL_TREE_CYCLE" in tree.report.hard_failure_codes
    assert "LOGICAL_TREE_UNREACHABLE" in tree.report.hard_failure_codes
