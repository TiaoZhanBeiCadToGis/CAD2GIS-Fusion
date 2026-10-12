from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from cad2gis.design import (
    Hca03AnomalyClass,
    Hca03DesignMode,
    run_hca03_detailed_assisted_design,
    run_hca03_dual_track_research,
)
from cad2gis.survey_scenarios import (
    load_full_design_directory,
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
    validate_synthesized_scenario,
)

PROJECT = Path(__file__).parents[2]
CONFIG = PROJECT / "config"
SOURCE = PROJECT / "data" / "reference" / "golden" / "HCA03" / "Shape"
MVP = CONFIG / "design" / "hca03_mvp.yaml"
NOW = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("name", "resource_counts"),
    [
        ("minimal", (0, 0, 0, 0)),
        ("reuse", (54, 107, 56, 172)),
        ("conflict", (54, 107, 56, 172)),
    ],
)
def test_real_hca03_source_runs_through_both_isolated_tracks(
    name: str,
    resource_counts: tuple[int, int, int, int],
) -> None:
    policy = load_survey_synthesis_policy(CONFIG / "survey_scenarios" / f"hca03_{name}.yaml")
    source = load_full_design_directory(SOURCE, policy)
    snapshots = {layer: frame.copy(deep=True) for layer, frame in source.layers.items()}
    scenario = synthesize_survey_scenario(source, policy)
    validation = validate_synthesized_scenario(scenario, policy)

    result = run_hca03_dual_track_research(
        scenario,
        source.layers,
        config_root=CONFIG,
        mvp_config_path=MVP,
        generated_at=NOW,
    )

    assert validation.ok, validation.errors
    assert tuple(
        len(scenario.public_layers[layer])
        for layer in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
    ) == resource_counts
    assert dict(result.assisted_design.summary) == {
        "total_count": 105,
        "total_demand": 776,
        "frozen_count": 66,
        "frozen_demand": 484,
        "target_count": 39,
        "target_demand": 292,
        "option_count": 2,
        "construction_grade": False,
    }
    assert [item.metrics["total_pbo_count"] for item in result.assisted_design.options] == [39, 39]
    assert scenario.public_layers["IMB"]["BPE_CODE"].isna().all()
    assert result.review.metrics["unassigned_marker_count"] == 16
    assert sum(
        item.layer == "IMB"
        and item.field == "BPE_CODE"
        and item.anomaly_class is Hca03AnomalyClass.UNRESOLVED
        for item in result.review.repair_candidates
    ) == 22
    assert result.review.metrics["unique_supported_count"] == 2
    assert result.review.metrics["unresolved_count"] == 27
    assert result.review.metrics["coordinate_conflict_count"] == 101
    assert result.review.metrics["coordinate_high_count"] == 25
    assert result.review.metrics["source_mutation_count"] == 0
    assert all(source.layers[layer].equals(before) for layer, before in snapshots.items())


def test_real_hca03_review_and_design_digests_are_deterministic() -> None:
    policy = load_survey_synthesis_policy(CONFIG / "survey_scenarios" / "hca03_reuse.yaml")
    source = load_full_design_directory(SOURCE, policy)
    scenario = synthesize_survey_scenario(source, policy)

    left = run_hca03_dual_track_research(
        scenario,
        source.layers,
        config_root=CONFIG,
        mvp_config_path=MVP,
        generated_at=NOW,
    )
    right = run_hca03_dual_track_research(
        scenario,
        source.layers,
        config_root=CONFIG,
        mvp_config_path=MVP,
        generated_at=NOW,
    )

    assert left.review.result_digest == right.review.result_digest
    assert [item.stage_run.business_digest for item in left.assisted_design.options] == [
        item.stage_run.business_digest for item in right.assisted_design.options
    ]


def test_real_hca03_detailed_entry_preserves_legacy_base_summary() -> None:
    policy = load_survey_synthesis_policy(CONFIG / "survey_scenarios" / "hca03_reuse.yaml")
    source = load_full_design_directory(SOURCE, policy)
    scenario = synthesize_survey_scenario(source, policy)

    result = run_hca03_detailed_assisted_design(
        scenario,
        config_root=CONFIG,
        mvp_config_path=MVP,
        design_mode=Hca03DesignMode.CONSERVATIVE,
        generated_at=NOW,
    )

    assert result.base.summary["option_count"] == 2
    assert result.summary["detailed_option_count"] == 4
    assert result.summary["construction_grade"] is False
