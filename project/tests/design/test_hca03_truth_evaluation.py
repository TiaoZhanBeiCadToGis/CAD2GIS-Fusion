from __future__ import annotations

import json
from dataclasses import replace
from functools import lru_cache

import geopandas as gpd
import pandas as pd
import pytest
from cad2gis.design import (
    Hca03DesignMode,
    StageContractError,
    TruthEvaluationHandle,
    evaluate_hca03_truth,
    freeze_hca03_option,
    run_hca03_detailed_assisted_design,
)
from shapely.geometry import LineString
from tests.design.test_hca03_corridor import _carrier_layers
from tests.design.test_hca03_incremental_planning import CONFIG, MVP, NOW

LAYERS = ("SITE", "BOITE", "PTECH", "IMB", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")


@lru_cache
def _result():
    return run_hca03_detailed_assisted_design(
        _carrier_layers(),
        config_root=CONFIG,
        mvp_config_path=MVP,
        design_mode=Hca03DesignMode.SCENARIO_TEST,
        generated_at=NOW,
    )


def _truth(snapshot, *, variant: int = 0):
    result = _result()
    public = result.base.planner_input.public_layers
    layers = {name: public[name].copy(deep=True) for name in LAYERS}
    imb = layers["IMB"].copy(deep=True)
    by_code = {str(code): index for index, code in zip(imb.index, imb["CODE"], strict=True)}
    bpe_rows = layers["BOITE"].loc[layers["BOITE"]["TYPE"].astype(str).str.upper().eq("BPE")]
    bpe_geometry = {str(row["CODE"]): row.geometry for _, row in bpe_rows.iterrows()}
    secret_rows = []
    cable_rows = []
    comparable = list(snapshot.premises[:35])
    for offset, item in enumerate(comparable):
        secret = f"SECRET-PBO-{variant}-{offset:02d}"
        truth_bpe = item.selected_bpe
        if offset == 0 and len(item.top3_bpes) > 1:
            truth_bpe = item.top3_bpes[1]
        point = imb.loc[by_code[item.premise_id]].geometry
        secret_rows.append((secret, point))
        cable_rows.append(
            {
                "CODE": f"SECRET-CABLE-{variant}-{offset:02d}",
                "ORIGINE": secret,
                "EXTREMITE": truth_bpe,
                "STATUT": "DEPLOYE",
                "SUPPORT_IDS": "|".join(item.selected_support_ids),
                "CAPACITE": item.selected_capacity,
                "geometry": LineString([point, bpe_geometry[truth_bpe]]),
            }
        )
        imb.loc[by_code[item.premise_id], "BPE_CODE"] = secret
    unavailable = list(snapshot.premises[35:])
    imb.loc[by_code[unavailable[0].premise_id], "BPE_CODE"] = "NR"
    imb.loc[by_code[unavailable[1].premise_id], "BPE_CODE"] = None
    imb.loc[by_code[unavailable[2].premise_id], "BPE_CODE"] = "SECRET-INVALID"
    ambiguous = unavailable[3]
    secret = f"SECRET-PBO-{variant}-AMB"
    point = imb.loc[by_code[ambiguous.premise_id]].geometry
    secret_rows.append((secret, point))
    for branch, bpe in enumerate(ambiguous.top3_bpes[:2]):
        cable_rows.append(
            {
                "CODE": f"SECRET-CABLE-{variant}-AMB-{branch}",
                "ORIGINE": secret,
                "EXTREMITE": bpe,
                "STATUT": "DEPLOYE",
                "SUPPORT_IDS": "",
                "CAPACITE": 16,
                "geometry": LineString([point, bpe_geometry[bpe]]),
            }
        )
    imb.loc[by_code[ambiguous.premise_id], "BPE_CODE"] = secret
    secret_boxes = gpd.GeoDataFrame(
        {
            "CODE": [item[0] for item in secret_rows],
            "TYPE": ["PBO"] * len(secret_rows),
            "STATUT": ["DEPLOYE"] * len(secret_rows),
        },
        geometry=[item[1] for item in secret_rows],
        crs=imb.crs,
    )
    layers["IMB"] = imb
    layers["BOITE"] = gpd.GeoDataFrame(
        pd.concat([layers["BOITE"], secret_boxes], ignore_index=True),
        geometry="geometry",
        crs=imb.crs,
    )
    layers["CABLE"] = gpd.GeoDataFrame(cable_rows, geometry="geometry", crs=imb.crs)
    return TruthEvaluationHandle.from_layers(
        {name: layers[name] for name in LAYERS},
        public_scenario_digest=result.base.planner_input.public_digest,
    )


def test_freeze_boundary_is_opaque_and_digest_protected() -> None:
    result = _result()
    snapshot = freeze_hca03_option(result, result.options[0])
    serialized = json.dumps(snapshot.to_record(), sort_keys=True)

    assert "SECRET-PBO" not in serialized
    assert "SECRET-CABLE" not in serialized
    with pytest.raises(StageContractError, match="TRUTH_SNAPSHOT_REQUIRED"):
        evaluate_hca03_truth(result.options[0], _truth(snapshot))
    wrong = TruthEvaluationHandle.from_layers(
        _truth(snapshot).layers_copy(), public_scenario_digest="A" * 64
    )
    with pytest.raises(StageContractError, match="TRUTH_SCENARIO_MISMATCH"):
        evaluate_hca03_truth(snapshot, wrong)
    mutated = replace(snapshot)
    object.__setattr__(mutated, "option_key", "MUTATED")
    with pytest.raises(StageContractError, match="TRUTH_CANDIDATE_DIGEST_MISMATCH"):
        evaluate_hca03_truth(mutated, _truth(snapshot))


def test_truth_evaluation_excludes_unresolvable_buildings_from_denominators() -> None:
    result = _result()
    snapshot = freeze_hca03_option(result, result.options[0])
    report = evaluate_hca03_truth(snapshot, _truth(snapshot))

    assert report.metrics["premise_count"] == 39
    assert report.metrics["comparable_count"] == 35
    assert report.metrics["unavailable_count"] == 4
    assert report.metrics["comparable_count"] + report.metrics["unavailable_count"] == 39
    assert report.metrics["unavailable_by_reason"] == {
        "AMBIGUOUS_BPE_PATH": 1,
        "INVALID_BOITE_REFERENCE": 1,
        "MISSING_BPE_CODE": 1,
        "NR": 1,
    }
    assert report.metrics["top1_bpe_hit_rate"] == pytest.approx(34 / 35)
    assert report.metrics["top3_bpe_hit_rate"] == 1.0
    assert report.metrics["mean_support_jaccard"] == 1.0
    assert report.metrics["branch_capacity_modulo_conformity"] == 1.0


def test_unavailable_evidence_is_named_instead_of_scored_as_zero() -> None:
    result = _result()
    snapshot = freeze_hca03_option(result, result.options[0])
    handle = _truth(snapshot)
    layers = dict(handle.layers_copy())
    cable = layers["CABLE"].drop(columns=["SUPPORT_IDS", "CAPACITE"])
    layers["CABLE"] = cable
    missing = TruthEvaluationHandle.from_layers(
        {name: layers[name] for name in LAYERS},
        public_scenario_digest=result.base.planner_input.public_digest,
    )

    report = evaluate_hca03_truth(snapshot, missing)

    assert report.metrics["mean_support_jaccard"] is None
    assert report.metrics["branch_capacity_modulo_conformity"] is None
    assert {"selected_path_support_jaccard", "branch_capacity_modulo_conformity"} <= set(
        report.unavailable_metrics
    )


def test_truth_handles_have_no_feedback_path_into_frozen_candidate() -> None:
    result = _result()
    option = result.options[0]
    snapshot = freeze_hca03_option(result, option)
    before = (
        option.scheme.stage_run.business_digest,
        option.capacity.stage_run.business_digest,
        option.fibre_draft.stage_run.business_digest,
        option.final_review.stage_run.business_digest,
        snapshot.snapshot_digest,
    )

    evaluate_hca03_truth(snapshot, _truth(snapshot, variant=1))
    evaluate_hca03_truth(snapshot, _truth(snapshot, variant=2))

    after = (
        option.scheme.stage_run.business_digest,
        option.capacity.stage_run.business_digest,
        option.fibre_draft.stage_run.business_digest,
        option.final_review.stage_run.business_digest,
        snapshot.snapshot_digest,
    )
    assert after == before
