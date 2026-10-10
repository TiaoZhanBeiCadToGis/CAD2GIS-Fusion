from __future__ import annotations

from cad2gis.design import Hca03DesignMode, run_hca03_detailed_assisted_design
from tests.design.test_hca03_corridor import _carrier_layers
from tests.design.test_hca03_incremental_planning import CONFIG, MVP, NOW, _scenario


def _run(scenario, mode):
    return run_hca03_detailed_assisted_design(
        scenario,
        config_root=CONFIG,
        mvp_config_path=MVP,
        design_mode=mode,
        generated_at=NOW,
    )


def test_reuse_produces_four_distinct_reviewable_design_intents() -> None:
    scenario = _carrier_layers()
    snapshots = {name: frame.copy(deep=True) for name, frame in scenario.public_layers.items()}
    result = _run(scenario, Hca03DesignMode.CONSERVATIVE)

    assert len(result.corridors) == 2
    assert len(result.options) == 4
    assert len({item.option_key for item in result.options}) == 4
    assert all(item.final_review.report.hard_failure_codes == () for item in result.options)
    assert all(item.fibre_draft.metrics["fibre_count"] == 0 for item in result.options)
    assert all(item.final_review.metrics["construction_grade"] is False for item in result.options)
    assert all(scenario.public_layers[name].equals(before) for name, before in snapshots.items())


def test_minimal_keeps_blocked_corridors_without_downstream_fabrication() -> None:
    result = _run(_scenario("minimal"), Hca03DesignMode.CONSERVATIVE)

    assert len(result.corridors) == 2
    assert result.options == ()
    assert all(
        item.report.hard_failure_codes == ("PUBLIC_CARRIER_GRAPH_MISSING",)
        for item in result.corridors
    )
    assert result.summary["blocked_corridor_count"] == 2


def test_scenario_mode_expands_candidate_matrices() -> None:
    result = _run(_carrier_layers(), Hca03DesignMode.SCENARIO_TEST)

    assert len(result.options) == 4
    assert all(len(item.fibre_draft.fibres) == 624 for item in result.options)
    assert all(len(item.fibre_draft.endpoints) == 1248 for item in result.options)
    assert all(len(item.fibre_draft.splices) == 0 for item in result.options)
    assert all(item.final_review.metrics["construction_grade"] is False for item in result.options)


def test_detailed_planning_is_deterministic_without_truth_input() -> None:
    left = _run(_carrier_layers(), Hca03DesignMode.CONSERVATIVE)
    right = _run(_carrier_layers(), Hca03DesignMode.CONSERVATIVE)

    assert [item.final_review.stage_run.business_digest for item in left.options] == [
        item.final_review.stage_run.business_digest for item in right.options
    ]
    assert [item.option_key for item in left.options] == [item.option_key for item in right.options]
