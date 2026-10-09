from __future__ import annotations

import json

import geopandas as gpd
import pandas as pd
import pytest
from cad2gis.design import (
    StageContractError,
    TruthEvaluationHandle,
    evaluate_eja02_truth,
    freeze_eja02_option,
    run_eja02_assisted_design,
)
from tests.design.test_aggregation import MVP_CONFIG
from tests.design.test_eja02_routing import _reuse_scenario
from tests.design.test_pbo_planning import CONFIG, NOW


def _empty(crs="EPSG:4326"):
    return gpd.GeoDataFrame(
        {"CODE": pd.Series(dtype="object")}, geometry=gpd.GeoSeries([], crs=crs), crs=crs
    )


def _truth(result):
    imb = result.planner_input.public_layers["IMB"].copy()
    pbo_geometries = []
    for option_access in result.options[0].access.candidate_objects:
        pbo_geometries.append(option_access.proposed_geometry)
    boite = gpd.GeoDataFrame(
        {
            "CODE": [f"SECRET-PBO-{i}" for i in range(93)] + [f"SECRET-BPE-{i}" for i in range(15)],
            "TYPE": ["PBO"] * 93 + ["BPE"] * 15,
        },
        geometry=pbo_geometries + [imb.geometry.iloc[0]] * 15,
        crs=imb.crs,
    )
    layers = {name: _empty() for name in (
        "SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO"
    )}
    layers["IMB"] = imb
    layers["BOITE"] = boite
    return TruthEvaluationHandle.from_layers(
        layers, public_scenario_digest=result.planner_input.public_digest
    )


def test_truth_evaluation_requires_frozen_matching_snapshot_and_returns_only_aggregates() -> None:
    result = run_eja02_assisted_design(
        _reuse_scenario(), config_root=CONFIG, mvp_config_path=MVP_CONFIG, generated_at=NOW
    )
    snapshot = freeze_eja02_option(result, result.options[0])
    report = evaluate_eja02_truth(snapshot, _truth(result))

    assert report.metrics["candidate_pbo_count"] == 93
    assert report.metrics["truth_pbo_count"] == 93
    assert report.metrics["pbo_count_difference"] == 0
    assert report.metrics["truth_bpe_count"] == 15
    assert report.metrics["bpe_count_difference"] == -3
    assert report.metrics["per_building_pbo_count_accuracy"] == 1.0
    assert report.metrics["per_building_pbo_match_basis"] == "NEAREST_GEOMETRY_PROXY"
    assert report.metrics["per_building_pbo_identity_confirmed"] is False
    assert report.engineering_hard_failure_codes == ()
    serialized = json.dumps(snapshot.to_record(), sort_keys=True)
    assert "SECRET-PBO" not in serialized
    assert "SECRET-BPE" not in serialized


def test_truth_handle_digest_mismatch_is_rejected_before_evaluation() -> None:
    result = run_eja02_assisted_design(
        _reuse_scenario(), config_root=CONFIG, mvp_config_path=MVP_CONFIG, generated_at=NOW
    )
    snapshot = freeze_eja02_option(result, result.options[0])
    handle = _truth(result)
    wrong = TruthEvaluationHandle.from_layers(handle.layers_copy(), public_scenario_digest="A" * 64)

    with pytest.raises(StageContractError) as caught:
        evaluate_eja02_truth(snapshot, wrong)
    assert caught.value.code == "TRUTH_SCENARIO_MISMATCH"

