from __future__ import annotations

import json
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import pytest
from cad2gis.design import (
    Hca03DesignMode,
    TruthEvaluationHandle,
    evaluate_hca03_truth,
    freeze_hca03_option,
    run_hca03_detailed_assisted_design,
)
from cad2gis.fibre_topology import ServiceState
from cad2gis.survey_scenarios import (
    load_full_design_directory,
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
)

PROJECT = Path(__file__).parents[2]
CONFIG = PROJECT / "config"
SOURCE = PROJECT / "data" / "reference" / "golden" / "HCA03" / "Shape"
MVP = CONFIG / "design" / "hca03_mvp.yaml"
NOW = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)


@lru_cache
def _source_scenario():
    policy = load_survey_synthesis_policy(CONFIG / "survey_scenarios" / "hca03_reuse.yaml")
    source = load_full_design_directory(SOURCE, policy)
    return source, synthesize_survey_scenario(source, policy)


@lru_cache
def _run(mode: Hca03DesignMode):
    _, scenario = _source_scenario()
    return run_hca03_detailed_assisted_design(
        scenario,
        config_root=CONFIG,
        mvp_config_path=MVP,
        design_mode=mode,
        generated_at=NOW,
    )


def test_real_reuse_corridor_and_conservative_baseline() -> None:
    _, scenario = _source_scenario()
    result = _run(Hca03DesignMode.CONSERVATIVE)

    assert tuple(
        len(scenario.public_layers[name])
        for name in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE")
    ) == (54, 107, 56, 172)
    assert len(result.options) == 4
    for corridor in result.corridors:
        assert corridor.metrics["carrier_node_count"] == 29
        assert corridor.metrics["carrier_edge_count"] == 28
        assert corridor.metrics["carrier_component_count"] == 1
        assert corridor.metrics["eligible_bpe_count"] == 14
        assert corridor.metrics["target_pbo_count"] == 39
        assert corridor.metrics["access_gap_min_m"] == pytest.approx(8.0225, abs=0.01)
        assert corridor.metrics["access_gap_median_m"] == pytest.approx(28.7837, abs=0.01)
        assert corridor.metrics["access_gap_max_m"] == pytest.approx(58.7026, abs=0.01)
        assert corridor.metrics["end_to_end_complete"] is False
        assert corridor.metrics["construction_grade"] is False
    assert all(item.scheme.metrics["total_demand"] == 292 for item in result.options)
    assert all(len(item.fibre_draft.demand_slots) == 292 for item in result.options)
    assert all(item.fibre_draft.fibres == () for item in result.options)


def test_real_scenario_matrix_and_load_balancing_baseline() -> None:
    result = _run(Hca03DesignMode.SCENARIO_TEST)

    assert {item.option_key for item in result.options} == {
        "DIRECT_ATTACHMENT:CORE_LENGTH_MIN",
        "DIRECT_ATTACHMENT:LOAD_BALANCED",
        "INDOOR_PTECH:CORE_LENGTH_MIN",
        "INDOOR_PTECH:LOAD_BALANCED",
    }
    for item in result.options:
        assert len(item.capacity.requirements) == 39
        assert all(req.selected_capacity == 16 and req.module_size == 4 for req in item.capacity.requirements)
        assert len(item.fibre_draft.tubes) == 156
        assert len(item.fibre_draft.fibres) == 624
        assert len(item.fibre_draft.endpoints) == 1248
        assert sum(
            fibre.service_state is ServiceState.RESERVED for fibre in item.fibre_draft.fibres
        ) == 292
        assert item.fibre_draft.splices == ()
        assert item.fibre_draft.terminations == ()
        assert item.final_review.metrics["source_mutation_count"] == 0
        assert item.final_review.metrics["construction_grade"] is False
    shortest = next(item for item in result.options if item.option_key.endswith("CORE_LENGTH_MIN"))
    balanced = next(item for item in result.options if item.option_key.endswith("LOAD_BALANCED"))
    assert shortest.scheme.metrics["maximum_bpe_demand"] == 152
    assert balanced.scheme.metrics["maximum_bpe_demand"] == 56
    assert balanced.scheme.metrics["added_length_vs_shortest_m"] == pytest.approx(313.2819, abs=0.01)


def test_real_truth_evaluation_is_post_freeze_and_aggregate_only() -> None:
    source, _ = _source_scenario()
    result = _run(Hca03DesignMode.SCENARIO_TEST)
    option = result.options[0]
    snapshot = freeze_hca03_option(result, option)
    before = (
        snapshot.snapshot_digest,
        option.scheme.stage_run.business_digest,
        option.capacity.stage_run.business_digest,
        option.fibre_draft.stage_run.business_digest,
        option.final_review.stage_run.business_digest,
    )
    handle = TruthEvaluationHandle.from_layers(
        source.layers,
        public_scenario_digest=result.base.planner_input.public_digest,
    )
    report = evaluate_hca03_truth(snapshot, handle)

    assert report.metrics["comparable_count"] == 2
    assert report.metrics["unavailable_count"] == 37
    assert report.metrics["comparable_count"] + report.metrics["unavailable_count"] == 39
    assert report.metrics["unavailable_by_reason"] == {
        "INVALID_BOITE_REFERENCE": 21,
        "NR": 16,
    }
    serialized = json.dumps(dict(report.metrics), default=dict, sort_keys=True)
    assert "BPE-BRD02" not in serialized
    assert "PBO-BRD02" not in serialized
    after = (
        snapshot.snapshot_digest,
        option.scheme.stage_run.business_digest,
        option.capacity.stage_run.business_digest,
        option.fibre_draft.stage_run.business_digest,
        option.final_review.stage_run.business_digest,
    )
    assert after == before
