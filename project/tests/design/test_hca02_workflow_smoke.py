from __future__ import annotations

from pathlib import Path

from cad2gis.design import run_hca02_assisted_design
from cad2gis.survey_scenarios import (
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
)
from tests.design.test_hca02_input_audit import NOW
from tests.survey_scenarios.test_hca02_scenarios import _hca02_like_source

CONFIG = Path(__file__).parents[2] / "config"
MVP = CONFIG / "design" / "hca02_mvp.yaml"
SCENARIOS = CONFIG / "survey_scenarios"


def _run(name: str):
    source = _hca02_like_source()
    policy = load_survey_synthesis_policy(SCENARIOS / f"{name}.yaml")
    scenario = synthesize_survey_scenario(source, policy)
    snapshots = {
        layer: scenario.public_layers[layer].copy(deep=True)
        for layer in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
    }
    result = run_hca02_assisted_design(
        scenario,
        config_root=CONFIG,
        mvp_config_path=MVP,
        generated_at=NOW,
    )
    return scenario, snapshots, result


def test_minimal_workflow_covers_all_incremental_demand_and_keeps_route_gap_explicit() -> None:
    _, _, result = _run("hca02_minimal")

    assert len(result.common_stage_runs) == 2
    assert len(result.options) == 3
    assert result.summary == {
        "total_count": 100,
        "total_demand": 498,
        "frozen_count": 55,
        "frozen_demand": 250,
        "target_count": 45,
        "target_demand": 248,
        "option_count": 3,
        "construction_grade": False,
    }
    for option in result.options:
        service_relations = [
            item for item in option.candidate_relations if item.relation_type == "PBO_TO_IMB"
        ]
        assert len(service_relations) == 45
        assert len({item.target_object_id for item in service_relations}) == 45
        assert sum(int(item.attributes["allocated_demand"]) for item in service_relations) == 248
        assert "CARRIER_ROUTE_MISSING" in {item.code for item in option.findings}
        assert option.metrics["construction_grade"] is False


def test_reuse_workflow_reads_only_reference_closed_deployed_resources() -> None:
    scenario, snapshots, result = _run("hca02_reuse")

    assert len(result.options) == 3
    assert all(option.metrics["carrier_anchor_count"] == 2 for option in result.options)
    assert all(option.metrics["carrier_covered_pbo_count"] > 0 for option in result.options)
    for layer, before in snapshots.items():
        assert scenario.public_layers[layer].equals(before)
    serialized = repr(result)
    assert "PBO-SECRET" not in serialized
    assert "ZPM-SECRET" not in serialized
    assert "ZNRO-SECRET" not in serialized
    assert "BOX-PLAN" not in serialized
    assert "CB-PLAN" not in serialized
    assert "INF-PLAN" not in serialized


def test_conflict_workflow_keeps_review_gaps_explicit_without_stopping_safe_candidates() -> None:
    _, _, result = _run("hca02_conflict")

    assert len(result.options) == 3
    assert all(option.metrics["access_unknown_count"] > 0 for option in result.options)
    assert all(option.metrics["construction_grade"] is False for option in result.options)
    assert all(
        "ACCESS_EVIDENCE_MISSING" in {item.code for item in option.findings}
        for option in result.options
    )


def test_workflow_is_deterministic_for_the_same_public_scenario() -> None:
    _, _, left = _run("hca02_reuse")
    _, _, right = _run("hca02_reuse")

    assert left.summary == right.summary
    assert [
        (option.objective, option.metrics, tuple(item.candidate_id for item in option.candidate_objects))
        for option in left.options
    ] == [
        (option.objective, option.metrics, tuple(item.candidate_id for item in option.candidate_objects))
        for option in right.options
    ]


def test_reuse_workflow_excludes_reference_closed_but_root_disconnected_island() -> None:
    source = _hca02_like_source()
    infrastructure = source.layers["INFRASTRUCTURE"]
    island = infrastructure["CODE"] == "INF-DANGLING"
    infrastructure.loc[island, "ORIGINE"] = "PT-ORPHAN"
    infrastructure.loc[island, "EXTREMITE"] = "PT-ORPHAN"
    policy = load_survey_synthesis_policy(SCENARIOS / "hca02_reuse.yaml")
    scenario = synthesize_survey_scenario(source, policy)

    assert "PT-ORPHAN" in set(scenario.public_layers["PTECH"]["CODE"])
    result = run_hca02_assisted_design(
        scenario,
        config_root=CONFIG,
        mvp_config_path=MVP,
        generated_at=NOW,
    )

    assert all(option.metrics["carrier_anchor_count"] == 2 for option in result.options)
