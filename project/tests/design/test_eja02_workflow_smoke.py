from __future__ import annotations

from cad2gis.design import (
    AssistedDesignStage,
    freeze_eja02_option,
    plan_eja02_local_recompute,
    run_eja02_assisted_design,
)
from tests.design.test_aggregation import MVP_CONFIG
from tests.design.test_eja02_routing import _reuse_scenario
from tests.design.test_pbo_planning import CONFIG, NOW, _scenario


def test_minimal_and_reuse_workflows_preserve_the_research_delivery_boundary() -> None:
    minimal = run_eja02_assisted_design(
        _scenario(), config_root=CONFIG, mvp_config_path=MVP_CONFIG, generated_at=NOW
    )
    reuse = run_eja02_assisted_design(
        _reuse_scenario(), config_root=CONFIG, mvp_config_path=MVP_CONFIG, generated_at=NOW
    )

    assert all(option.capacity is None and option.final_review is None for option in minimal.options)
    assert all(option.stage_runs[-1].stage is AssistedDesignStage.CARRIER_ROUTING for option in minimal.options)
    assert all(len((*reuse.common_stage_runs, *option.stage_runs)) == 10 for option in reuse.options)
    assert all(option.final_review.report.hard_failure_codes == () for option in reuse.options)
    assert all(option.final_review.report.metrics["construction_grade"] is False for option in reuse.options)
    assert all(option.final_review.report.metrics["formal_engineering_ready"] is False for option in reuse.options)

    by_objective = {option.objective: option for option in reuse.options}
    balanced = by_objective["BALANCED_CAPACITY"]
    carrier = by_objective["CARRIER_AWARE"]
    assert {
        tuple(sorted(item.source_objects)) for item in balanced.aggregation.candidate_objects
    } != {
        tuple(sorted(item.source_objects)) for item in carrier.aggregation.candidate_objects
    }
    assert carrier.aggregation.report.metrics["grouping_strategy"] == "CARRIER_ANCHOR"
    assert all("RELATIVE_ROUTE_LENGTH" in dict(score.metric_scores) for score in reuse.scores)

    option = reuse.options[0]
    snapshot = freeze_eja02_option(reuse, option)
    premise = option.access.candidate_objects[0].attributes["premise_id"]
    recompute = plan_eja02_local_recompute(
        reuse, option, changed_premise_ids=(premise,)
    )
    assert snapshot.snapshot_digest
    assert recompute.invalidated_candidate_ids
    assert not any(item.code for item in option.aggregation.candidate_objects)

