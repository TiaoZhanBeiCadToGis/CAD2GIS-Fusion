from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from cad2gis.design import run_hca02_assisted_design
from cad2gis.survey_scenarios import (
    load_full_design_directory,
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
    validate_synthesized_scenario,
)

PROJECT = Path(__file__).parents[2]
CONFIG = PROJECT / "config"
SOURCE = PROJECT / "data" / "reference" / "golden" / "HCA02" / "Shape"
NOW = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("name", "resource_counts", "access_unknown_count"),
    [
        ("minimal", (0, 0, 0, 0), 0),
        ("reuse", (37, 54, 37, 53), 0),
        ("conflict", (37, 54, 37, 53), 6),
    ],
)
def test_real_hca02_source_runs_through_all_research_scenarios(
    name: str,
    resource_counts: tuple[int, int, int, int],
    access_unknown_count: int,
) -> None:
    policy = load_survey_synthesis_policy(CONFIG / "survey_scenarios" / f"hca02_{name}.yaml")
    source = load_full_design_directory(SOURCE, policy)
    scenario = synthesize_survey_scenario(source, policy)
    validation = validate_synthesized_scenario(scenario, policy)

    result = run_hca02_assisted_design(
        scenario,
        config_root=CONFIG,
        mvp_config_path=CONFIG / "design" / "hca02_mvp.yaml",
        generated_at=NOW,
    )

    assert validation.ok, validation.errors
    assert tuple(
        len(scenario.public_layers[layer])
        for layer in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
    ) == resource_counts
    assert dict(result.summary) == {
        "total_count": 100,
        "total_demand": 498,
        "frozen_count": 55,
        "frozen_demand": 250,
        "target_count": 45,
        "target_demand": 248,
        "option_count": 3,
        "construction_grade": False,
    }
    assert [option.metrics["total_pbo_count"] for option in result.options] == [35, 35, 39]
    assert all(
        option.metrics["access_unknown_count"] == access_unknown_count
        for option in result.options
    )
    assert all(option.metrics["construction_grade"] is False for option in result.options)
    assert scenario.public_layers["IMB"]["BPE_CODE"].isna().all()

