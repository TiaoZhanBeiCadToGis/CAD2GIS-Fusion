from __future__ import annotations

from cad2gis.design import AssistedDesignStage, run_eja02_assisted_design
from tests.design.test_aggregation import MVP_CONFIG
from tests.design.test_eja02_routing import _reuse_scenario
from tests.design.test_pbo_planning import CONFIG, NOW, _scenario


def test_orchestrator_keeps_completed_stages_and_stops_each_option_after_hard_blocker() -> None:
    result = run_eja02_assisted_design(
        _scenario(), config_root=CONFIG, mvp_config_path=MVP_CONFIG, generated_at=NOW
    )

    assert len(result.options) == 3
    assert result.common_stage_runs[-1].stage is AssistedDesignStage.PBO_PLANNING
    for option in result.options:
        assert option.stage_runs[-1].stage is AssistedDesignStage.CARRIER_ROUTING
        assert option.stage_runs[-1].blocked_reason_codes == ("ROUTABLE_CARRIER_MISSING",)
        assert option.capacity is None


def test_orchestrator_reuse_scene_reaches_capacity_without_generating_fibre_detail() -> None:
    result = run_eja02_assisted_design(
        _reuse_scenario(), config_root=CONFIG, mvp_config_path=MVP_CONFIG, generated_at=NOW
    )

    assert len(result.options) == 3
    assert all(option.capacity is not None for option in result.options)
    assert all(option.capacity.report.metrics["fibre_detail_generated"] is False for option in result.options)
    assert all(option.final_review is not None for option in result.options)
    assert all(option.stage_runs[-1].stage is AssistedDesignStage.FINAL_REVIEW for option in result.options)
    assert all(
        option.final_review.report.unverifiable_codes == ("FIBRE_DETAIL_NOT_READY",)
        for option in result.options
    )
    assert len(result.scores) == 3
    assert all(score.eligible for score in result.scores)
    assert all(score.denominator == 6.0 for score in result.scores)
    assert all(score.score is not None for score in result.scores)
    assert all(score.missing_metrics == (
        "CONSTRUCTION_COST", "FORMAL_PRODUCT_COMPLIANCE",
        "OPTICAL_POWER_BUDGET", "PERMIT_FEASIBILITY",
    ) for score in result.scores)


def test_minimal_blocked_options_are_not_ranked() -> None:
    result = run_eja02_assisted_design(
        _scenario(), config_root=CONFIG, mvp_config_path=MVP_CONFIG, generated_at=NOW
    )

    assert len(result.scores) == 3
    assert all(not score.eligible and score.score is None and score.rank is None for score in result.scores)


