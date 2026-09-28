from __future__ import annotations

from types import MappingProxyType

import geopandas as gpd
from shapely.geometry import Point, Polygon

from cad2gis.survey_scenarios import (
    DemandSynthesisRule,
    FactStatus,
    PremiseModel,
    PublicLayerAction,
    ScenarioVariant,
    ScenarioError,
    SurveyRegisterRule,
    SurveySynthesisPolicy,
    SynthesisOutputRule,
    enrich_survey_register,
    synthesize_building_access_demand,
)
import pytest
from scripts.freeze_design_input import BUSINESS_LAYERS


def _policy(register: SurveyRegisterRule, model: PremiseModel) -> SurveySynthesisPolicy:
    return SurveySynthesisPolicy(
        schema_version="1.0",
        policy_version="2.0.0",
        scenario_id="fixture",
        profile_id="fixture-profile",
        variant=ScenarioVariant.MINIMAL,
        premise_model=model,
        random_seed=37,
        expected_full_counts=MappingProxyType({layer: 0 for layer in BUSINESS_LAYERS}),
        public_layer_actions=MappingProxyType(
            {layer: PublicLayerAction.EMPTY_SCHEMA for layer in BUSINESS_LAYERS}
        ),
        masked_fields=("IMB.BPE_CODE",),
        demand=DemandSynthesisRule(
            "BUILDING_TIERS" if model is PremiseModel.BUILDING_ACCESS else "PRESERVE_HOMEPASS",
            (8, 12, 16, 20) if model is PremiseModel.BUILDING_ACCESS else (),
            2 if model is PremiseModel.BUILDING_ACCESS else 0,
            4 if model is PremiseModel.BUILDING_ACCESS else 1,
            "SOUTERRAIN" if model is PremiseModel.BUILDING_ACCESS else "AERIEN",
        ),
        resources=None,
        degradation=None,
        output=SynthesisOutputRule("Fixture"),
        survey_register=register,
    )


def _base_columns(count: int) -> dict[str, list[object]]:
    return {
        "REGION": [None] * count,
        "PROVINCE": [None] * count,
        "VILLE": [None] * count,
        "COMMUNE": [None] * count,
        "QUARTIER": [None] * count,
        "CODE_POSTAL": [None] * count,
        "NUMERO_VOIE": [None] * count,
        "COMPLEMENT_NUM": [None] * count,
        "CODE_VOIE": [None] * count,
        "TYPE_VOIE": [None] * count,
        "NOM_VOIE": [None] * count,
        "COMPLEMENT_VOIE": [None] * count,
        "GESTION": [None] * count,
        "NUM_GESTIONNAIRE": [None] * count,
        "NB_ETAGE": [None] * count,
        "COL_MONTANTE": [None] * count,
        "SOUS_SOL": [None] * count,
        "SOUS_SOL_COMMUN": [None] * count,
    }


def test_building_register_uses_footprints_for_demand_and_frontage() -> None:
    footprints = [
        Polygon([(-5, 9), (5, 9), (5, 19), (-5, 19)]),
        Polygon([(9, -5), (29, -5), (29, 5), (9, 5)]),
        Polygon([(-15, -29), (15, -29), (15, -9), (-15, -9)]),
        Polygon([(-39, -20), (-9, -20), (-9, 20), (-39, 20)]),
    ]
    frame = gpd.GeoDataFrame(
        {
            "CODE": ["BAT-N", "BAT-E", "BAT-S", "BAT-W"],
            "BPE_CODE": ["ANSWER"] * 4,
            "TYPE_CLIENT": [None] * 4,
            "TYPE_BATIMENT": ["IMMEUBLE"] * 4,
            "NB_LOC_RES": [None] * 4,
            "NB_LOC_PRO": [None] * 4,
            "NB_LOC_TOT": [None] * 4,
            "RACCORDEMENT": [None] * 4,
            "BUILDING_FOOTPRINT_WKT": [item.wkt for item in footprints],
            **_base_columns(4),
        },
        geometry=[Point(0, 14), Point(19, 0), Point(0, -19), Point(-24, 0)],
        crs="EPSG:4326",
    )
    register = SurveyRegisterRule(
        strategy="BUILDING_FOOTPRINT_REGISTER",
        fixed_fields=MappingProxyType(
            {
                "REGION": "SOUSS-MASSA",
                "PROVINCE": "AGADIR IDA-OUTANANE",
                "VILLE": "Agadir",
                "COMMUNE": "AGADIR",
                "QUARTIER": "AL BARAKA",
                "CODE_POSTAL": "80000",
                "TYPE_VOIE": "RUE",
            }
        ),
        applicable_fields=(
            "REGION", "PROVINCE", "VILLE", "COMMUNE", "QUARTIER", "CODE_POSTAL",
            "NUMERO_VOIE", "COMPLEMENT_NUM", "CODE_VOIE", "TYPE_VOIE", "NOM_VOIE",
        ),
        unresolved_fields=("GESTION", "NUM_GESTIONNAIRE"),
        not_applicable_fields=("COMPLEMENT_VOIE",),
        frontage_labels=("NORTH", "EAST", "SOUTH", "WEST"),
        district_labels=(),
        footprint_field="BUILDING_FOOTPRINT_WKT",
    )
    policy = _policy(register, PremiseModel.BUILDING_ACCESS)

    demanded, demand_evidence = synthesize_building_access_demand(frame, policy)
    result, register_evidence = enrich_survey_register(demanded, gpd.GeoDataFrame(), policy)
    by_code = result.set_index("CODE")

    assert by_code["NB_LOC_RES"].to_dict() == {
        "BAT-N": 8,
        "BAT-E": 12,
        "BAT-S": 16,
        "BAT-W": 20,
    }
    assert by_code["NOM_VOIE"].to_dict() == {
        "BAT-N": "NORTH",
        "BAT-E": "EAST",
        "BAT-S": "SOUTH",
        "BAT-W": "WEST",
    }
    assert set(result["NUMERO_VOIE"]) == {1}
    assert set(result["REGION"]) == {"SOUSS-MASSA"}
    assert result["BPE_CODE"].isna().all()
    statuses = {(item.field, item.status) for item in (*demand_evidence, *register_evidence)}
    assert ("NB_LOC_TOT", FactStatus.SYNTHETIC) in statuses
    assert ("NUMERO_VOIE", FactStatus.DERIVED) in statuses
    assert ("NOM_VOIE", FactStatus.SYNTHETIC) in statuses
    assert ("GESTION", FactStatus.UNRESOLVED) in statuses


def test_homepass_register_preserves_demand_and_uses_nearest_public_site() -> None:
    frame = gpd.GeoDataFrame(
        {
            "CODE": ["HOME-1", "HOME-2"],
            "BPE_CODE": [None, None],
            "TYPE_CLIENT": ["RESIDENTIEL", "RESIDENTIEL"],
            "TYPE_BATIMENT": ["BATIMENT", "BATIMENT"],
            "NB_LOC_RES": [1, 1],
            "NB_LOC_PRO": [0, 0],
            "NB_LOC_TOT": [1, 1],
            "RACCORDEMENT": ["AERIEN", "AERIEN"],
            **_base_columns(2),
        },
        geometry=[Point(0.1, 0), Point(9.9, 0)],
        crs="EPSG:4326",
    )
    sites = gpd.GeoDataFrame(
        {"CODE": ["FDT-02", "FDT-01"]},
        geometry=[Point(10, 0), Point(0, 0)],
        crs="EPSG:4326",
    )
    register = SurveyRegisterRule(
        strategy="HOMEPASS_SITE_REGISTER",
        fixed_fields=MappingProxyType(
            {"TYPE_VOIE": "NR", "COL_MONTANTE": "NON", "SOUS_SOL": "NON", "SOUS_SOL_COMMUN": "NON"}
        ),
        applicable_fields=("QUARTIER", "TYPE_VOIE", "NB_ETAGE", "COL_MONTANTE", "SOUS_SOL", "SOUS_SOL_COMMUN"),
        unresolved_fields=("NOM_VOIE", "GESTION"),
        not_applicable_fields=("COMPLEMENT_NUM", "COMPLEMENT_VOIE"),
        frontage_labels=(),
        district_labels=("DUSUN MENARA", "PUSAT HUTABOHU"),
        footprint_field="BUILDING_FOOTPRINT_WKT",
    )
    policy = _policy(register, PremiseModel.HOMEPASS_FAT)

    result, evidence = enrich_survey_register(frame, sites, policy)

    assert result["NB_LOC_TOT"].tolist() == [1, 1]
    assert result["QUARTIER"].tolist() == ["DUSUN MENARA", "PUSAT HUTABOHU"]
    assert result["NB_ETAGE"].tolist() == [1, 1]
    assert set(result["COL_MONTANTE"]) == {"NON"}
    assert {(item.field, item.status) for item in evidence} >= {
        ("QUARTIER", FactStatus.DERIVED),
        ("NB_ETAGE", FactStatus.DERIVED),
        ("NOM_VOIE", FactStatus.UNRESOLVED),
    }


def test_invalid_building_footprint_uses_deterministic_middle_demand_tier() -> None:
    frame = gpd.GeoDataFrame(
        {
            "CODE": ["BAT-BROKEN"],
            "BPE_CODE": ["ANSWER"],
            "TYPE_CLIENT": [None],
            "TYPE_BATIMENT": ["IMMEUBLE"],
            "NB_LOC_RES": [None],
            "NB_LOC_PRO": [None],
            "NB_LOC_TOT": [None],
            "RACCORDEMENT": [None],
            "BUILDING_FOOTPRINT_WKT": ["POLYGON ((broken))"],
            **_base_columns(1),
        },
        geometry=[Point(0, 0)],
        crs="EPSG:4326",
    )
    register = SurveyRegisterRule(
        strategy="BUILDING_FOOTPRINT_REGISTER",
        fixed_fields=MappingProxyType({}),
        applicable_fields=("NUMERO_VOIE", "COMPLEMENT_NUM", "CODE_VOIE", "NOM_VOIE"),
        unresolved_fields=(),
        not_applicable_fields=(),
        frontage_labels=("NORTH", "EAST", "SOUTH", "WEST"),
        district_labels=(),
        footprint_field="BUILDING_FOOTPRINT_WKT",
    )
    policy = _policy(register, PremiseModel.BUILDING_ACCESS)

    result, _ = synthesize_building_access_demand(frame, policy)

    assert result.loc[0, "NB_LOC_RES"] == 16


def test_enrichment_rejects_unknown_applicable_field() -> None:
    frame = gpd.GeoDataFrame(
        {
            "CODE": ["HOME-1"],
            "QUARTIER": [None],
            "NB_ETAGE": [None],
        },
        geometry=[Point(0, 0)],
        crs="EPSG:4326",
    )
    sites = gpd.GeoDataFrame({"CODE": ["FDT-1"]}, geometry=[Point(0, 0)], crs="EPSG:4326")
    register = SurveyRegisterRule(
        strategy="HOMEPASS_SITE_REGISTER",
        fixed_fields=MappingProxyType({}),
        applicable_fields=("QUARTIER", "NB_ETAGE", "MISSPELLED_FIELD"),
        unresolved_fields=(),
        not_applicable_fields=(),
        frontage_labels=(),
        district_labels=("DISTRICT",),
        footprint_field="BUILDING_FOOTPRINT_WKT",
    )

    with pytest.raises(ScenarioError) as exc_info:
        enrich_survey_register(frame, sites, _policy(register, PremiseModel.HOMEPASS_FAT))

    assert exc_info.value.code == "SYNTHESIS_SURVEY_FIELD_MISSING"
