from __future__ import annotations

from dataclasses import replace
from types import MappingProxyType

import geopandas as gpd
import pytest
from cad2gis.survey_scenarios import (
    DemandSynthesisRule,
    FactStatus,
    PremiseModel,
    PublicLayerAction,
    ScenarioError,
    ScenarioVariant,
    SurveySynthesisPolicy,
    SynthesisOutputRule,
    normalize_homepass_demand,
    synthesize_building_access_demand,
)
from scripts.freeze_design_input import BUSINESS_LAYERS
from shapely.geometry import Point


def _policy(model: PremiseModel, demand: DemandSynthesisRule) -> SurveySynthesisPolicy:
    counts = {layer: 0 for layer in BUSINESS_LAYERS}
    actions = {layer: PublicLayerAction.EMPTY_SCHEMA for layer in BUSINESS_LAYERS}
    actions.update(SITE=PublicLayerAction.COPY_SOURCE, IMB=PublicLayerAction.COPY_SOURCE)
    return SurveySynthesisPolicy(
        schema_version="1.0",
        policy_version="1.0.0",
        scenario_id="fixture",
        profile_id="fixture-profile",
        variant=ScenarioVariant.MINIMAL,
        premise_model=model,
        random_seed=41,
        expected_full_counts=MappingProxyType(counts),
        public_layer_actions=MappingProxyType(actions),
        masked_fields=("IMB.BPE_CODE", "IMB.SERVICE_BOITE_SOURCE_HANDLE"),
        demand=demand,
        resources=None,
        degradation=None,
        output=SynthesisOutputRule("Fixture"),
    )


def _building_frame() -> gpd.GeoDataFrame:
    codes = ["BAT-0002", "BAT-0001", "BAT-0004", "BAT-0003"]
    return gpd.GeoDataFrame(
        {
            "CODE": codes,
            "TYPE_CLIENT": [None] * 4,
            "TYPE_BATIMENT": ["IMMEUBLE"] * 4,
            "NB_LOC_RES": [None] * 4,
            "NB_LOC_PRO": [None] * 4,
            "NB_LOC_TOT": [None] * 4,
            "NB_ETAGE": [None] * 4,
            "COL_MONTANTE": [None] * 4,
            "SOUS_SOL": [None] * 4,
            "SOUS_SOL_COMMUN": [None] * 4,
            "RACCORDEMENT": [None] * 4,
            "BPE_CODE": ["PBO-1"] * 4,
            "SERVICE_BOITE_SOURCE_HANDLE": ["HANDLE-1"] * 4,
        },
        geometry=[Point(2, 0), Point(1, 0), Point(4, 0), Point(3, 0)],
        crs="EPSG:4326",
    )


def test_building_access_assigns_deterministic_demand_and_survey_fields() -> None:
    policy = _policy(
        PremiseModel.BUILDING_ACCESS,
        DemandSynthesisRule("BUILDING_TIERS", (12, 16), 2, 4, "IMMEUBLE"),
    )

    result, evidence = synthesize_building_access_demand(_building_frame(), policy)
    by_code = result.set_index("CODE")

    assert by_code.loc["BAT-0001", ["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].tolist() == [12, 0, 12]
    assert by_code.loc["BAT-0002", ["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].tolist() == [16, 1, 17]
    assert by_code.loc["BAT-0003", ["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].tolist() == [12, 0, 12]
    assert by_code.loc["BAT-0004", ["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].tolist() == [16, 1, 17]
    assert by_code.loc["BAT-0001", "NB_ETAGE"] == 3
    assert by_code.loc["BAT-0002", "TYPE_CLIENT"] == "MIXTE"
    assert set(result["COL_MONTANTE"]) == {"OUI"}
    assert set(result["SOUS_SOL_COMMUN"]) == {"NON"}
    assert by_code.loc["BAT-0004", "SOUS_SOL"] == "OUI"
    assert set(result["RACCORDEMENT"]) == {"IMMEUBLE"}
    synthetic_keys = {(item.object_code, item.field) for item in evidence if item.status is FactStatus.SYNTHETIC}
    for code in result["CODE"]:
        assert (code, "NB_LOC_TOT") in synthetic_keys
        assert (code, "NB_ETAGE") in synthetic_keys


def test_building_access_same_seed_is_reproducible() -> None:
    policy = _policy(
        PremiseModel.BUILDING_ACCESS,
        DemandSynthesisRule("BUILDING_TIERS", (12, 16, 20), 3, 4, "IMMEUBLE"),
    )

    left, left_evidence = synthesize_building_access_demand(_building_frame(), policy)
    right, right_evidence = synthesize_building_access_demand(_building_frame(), policy)

    assert left.drop(columns="geometry").equals(right.drop(columns="geometry"))
    assert left.geometry.to_wkb().tolist() == right.geometry.to_wkb().tolist()
    assert left_evidence == right_evidence


def test_building_access_preserves_source_demand_and_masks_design_relations() -> None:
    policy = _policy(
        PremiseModel.BUILDING_ACCESS,
        DemandSynthesisRule("PRESERVE_SOURCE", (), 0, 1, "COLONNE MONTANTE"),
    )
    frame = _building_frame()
    frame[["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]] = [
        [10, 0, 10],
        [14, 0, 14],
        [16, 0, 16],
        [20, 0, 20],
    ]
    frame["TYPE_CLIENT"] = ["RESIDENTIEL"] * 4
    frame["NB_ETAGE"] = [4] * 4
    frame["COL_MONTANTE"] = ["OUI"] * 4
    frame["SOUS_SOL"] = ["NON"] * 4
    frame["SOUS_SOL_COMMUN"] = ["NON"] * 4
    frame["RACCORDEMENT"] = ["COLONNE MONTANTE"] * 4
    source_values = frame[["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].copy(deep=True)

    result, evidence = synthesize_building_access_demand(frame, policy)

    assert result[["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].equals(source_values)
    assert result["BPE_CODE"].isna().all()
    assert result["SERVICE_BOITE_SOURCE_HANDLE"].isna().all()
    assert {item.status for item in evidence if item.field == "NB_LOC_TOT"} == {
        FactStatus.SOURCE
    }


@pytest.mark.parametrize("bad_value", [None, -1, 1.5])
def test_building_access_rejects_invalid_source_demand(bad_value: object) -> None:
    policy = _policy(
        PremiseModel.BUILDING_ACCESS,
        DemandSynthesisRule("PRESERVE_SOURCE", (), 0, 1, "COLONNE MONTANTE"),
    )
    frame = _building_frame()
    frame[["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]] = [[10, 0, 10]] * 4
    frame["NB_LOC_RES"] = frame["NB_LOC_RES"].astype(object)
    frame.loc[0, "NB_LOC_RES"] = bad_value

    with pytest.raises(ScenarioError) as exc_info:
        synthesize_building_access_demand(frame, policy)

    assert exc_info.value.code == "SYNTHESIS_DEMAND_INVALID"
    assert exc_info.value.context == {
        "object_code": "BAT-0002",
        "field": "NB_LOC_RES",
        "reason": "NOT_NON_NEGATIVE_INTEGER",
    }


def test_building_access_rejects_unbalanced_source_demand() -> None:
    policy = _policy(
        PremiseModel.BUILDING_ACCESS,
        DemandSynthesisRule("PRESERVE_SOURCE", (), 0, 1, "COLONNE MONTANTE"),
    )
    frame = _building_frame()
    frame[["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]] = [[10, 0, 10]] * 4
    frame.loc[0, "NB_LOC_TOT"] = 11

    with pytest.raises(ScenarioError) as exc_info:
        synthesize_building_access_demand(frame, policy)

    assert exc_info.value.code == "SYNTHESIS_DEMAND_INVALID"
    assert exc_info.value.context == {
        "object_code": "BAT-0002",
        "residential": 10,
        "business": 0,
        "total": 11,
        "reason": "DEMAND_BALANCE",
    }


def _homepass_frame() -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {
            "CODE": ["HOME-1", "SCHOOL-1"],
            "TYPE_CLIENT": ["residentiel", "administration"],
            "TYPE_BATIMENT": ["BATIMENT", "BATIMENT PUBLIC"],
            "NB_LOC_RES": [1, 0],
            "NB_LOC_PRO": [0, 1],
            "NB_LOC_TOT": [1, 1],
            "BPE_CODE": ["FAT-1", "FAT-2"],
            "SERVICE_BOITE_SOURCE_HANDLE": ["H-1", "H-2"],
        },
        geometry=[Point(120.1, 0.5), Point(120.2, 0.6)],
        crs="EPSG:4326",
    )


def test_homepass_preserves_points_and_demand_but_masks_design_relations() -> None:
    policy = _policy(
        PremiseModel.HOMEPASS_FAT,
        DemandSynthesisRule("PRESERVE_HOMEPASS", (), 0, 1, "AERIEN"),
    )
    source = _homepass_frame()

    result, evidence = normalize_homepass_demand(source, policy)

    assert result.geometry.to_wkb().tolist() == source.geometry.to_wkb().tolist()
    assert result[["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].to_dict("records") == [
        {"NB_LOC_RES": 1, "NB_LOC_PRO": 0, "NB_LOC_TOT": 1},
        {"NB_LOC_RES": 0, "NB_LOC_PRO": 1, "NB_LOC_TOT": 1},
    ]
    assert result["TYPE_CLIENT"].tolist() == ["RESIDENTIEL", "ADMINISTRATION"]
    assert result["BPE_CODE"].isna().all()
    assert result["SERVICE_BOITE_SOURCE_HANDLE"].isna().all()
    assert {item.status for item in evidence if item.field == "NB_LOC_TOT"} == {FactStatus.SOURCE}
    assert {item.status for item in evidence if item.field == "TYPE_CLIENT"} == {FactStatus.DERIVED}


def test_homepass_rejects_unbalanced_demand() -> None:
    policy = _policy(
        PremiseModel.HOMEPASS_FAT,
        DemandSynthesisRule("PRESERVE_HOMEPASS", (), 0, 1, "AERIEN"),
    )
    frame = _homepass_frame()
    frame.loc[0, "NB_LOC_TOT"] = 2

    with pytest.raises(ScenarioError) as exc_info:
        normalize_homepass_demand(frame, policy)
    assert exc_info.value.code == "SYNTHESIS_DEMAND_INVALID"


def test_homepass_masks_numeric_design_relation_with_typed_null() -> None:
    policy = replace(
        _policy(
            PremiseModel.HOMEPASS_FAT,
            DemandSynthesisRule("PRESERVE_HOMEPASS", (), 0, 1, "AERIEN"),
        ),
        masked_fields=("IMB.AREA_BOITE_DISTANCE",),
    )
    frame = _homepass_frame()
    frame["AREA_BOITE_DISTANCE"] = [1.25, 2.5]

    result, _ = normalize_homepass_demand(frame, policy)

    assert result["AREA_BOITE_DISTANCE"].isna().all()


def test_masking_rejects_unknown_configured_field() -> None:
    policy = replace(
        _policy(
            PremiseModel.HOMEPASS_FAT,
            DemandSynthesisRule("PRESERVE_HOMEPASS", (), 0, 1, "AERIEN"),
        ),
        masked_fields=("IMB.NOT_A_REAL_FIELD",),
    )

    with pytest.raises(ScenarioError) as exc_info:
        normalize_homepass_demand(_homepass_frame(), policy)

    assert exc_info.value.code == "SYNTHESIS_MASK_FIELD_INVALID"
