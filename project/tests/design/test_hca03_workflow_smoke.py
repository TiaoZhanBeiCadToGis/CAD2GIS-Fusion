from __future__ import annotations

from pathlib import Path

from cad2gis.design import run_hca03_assisted_design, run_hca03_dual_track_research
from cad2gis.survey_scenarios import (
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
)
from tests.design.test_hca03_anomaly_review import NOW, _layers
from tests.survey_scenarios.test_hca03_scenarios import _hca03_like_source

PROJECT = Path(__file__).parents[2]
CONFIG = PROJECT / "config"
MVP = CONFIG / "design" / "hca03_mvp.yaml"


def _scenario(name: str = "minimal"):
    policy = load_survey_synthesis_policy(CONFIG / "survey_scenarios" / f"hca03_{name}.yaml")
    return synthesize_survey_scenario(_hca03_like_source(), policy)


def test_hca03_planning_only_workflow_covers_public_status_cohort() -> None:
    result = run_hca03_assisted_design(
        _scenario(),
        config_root=CONFIG,
        mvp_config_path=MVP,
        generated_at=NOW,
    )

    assert dict(result.summary) == {
        "total_count": 105,
        "total_demand": 776,
        "frozen_count": 66,
        "frozen_demand": 484,
        "target_count": 39,
        "target_demand": 292,
        "option_count": 2,
        "construction_grade": False,
    }
    assert [item.metrics["total_pbo_count"] for item in result.options] == [39, 39]
    assert all(item.metrics["construction_grade"] is False for item in result.options)


def test_review_anomalies_never_change_public_planning_candidates() -> None:
    scenario = _scenario("reuse")
    left = run_hca03_dual_track_research(
        scenario,
        _layers(),
        config_root=CONFIG,
        mvp_config_path=MVP,
        generated_at=NOW,
    )
    changed_review = _layers(proximity_only=True, second_bpe=True)
    right = run_hca03_dual_track_research(
        scenario,
        changed_review,
        config_root=CONFIG,
        mvp_config_path=MVP,
        generated_at=NOW,
    )

    left_ids = [
        sorted(candidate.candidate_id for candidate in option.candidate_objects)
        for option in left.assisted_design.options
    ]
    right_ids = [
        sorted(candidate.candidate_id for candidate in option.candidate_objects)
        for option in right.assisted_design.options
    ]
    assert left_ids == right_ids
    assert left.review.result_digest != right.review.result_digest
    assert left.summary["planning_review_identity_overlap_count"] == 0
    assert right.summary["planning_review_identity_overlap_count"] == 0
    assert left.summary["construction_grade"] is False


def test_dual_track_summary_keeps_review_and_design_metrics_separate() -> None:
    result = run_hca03_dual_track_research(
        _scenario(),
        _layers(),
        config_root=CONFIG,
        mvp_config_path=MVP,
        generated_at=NOW,
    )

    assert result.summary["target_count"] == 39
    assert result.summary["target_demand"] == 292
    assert result.summary["repair_candidate_count"] == 4
    assert result.summary["unique_supported_count"] == 2
    assert result.summary["source_mutation_count"] == 0
    assert result.summary["auto_overwrite_source"] is False
