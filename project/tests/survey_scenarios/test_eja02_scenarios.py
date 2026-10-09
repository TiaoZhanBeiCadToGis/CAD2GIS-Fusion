from __future__ import annotations

from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import pytest
from cad2gis.survey_scenarios import (
    DemandSynthesisRule,
    FullDesignSource,
    PremiseModel,
    PublicLayerAction,
    ScenarioVariant,
    SurveySynthesisPolicy,
    SynthesisOutputRule,
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
    validate_synthesized_scenario,
)
from scripts.freeze_design_input import BUSINESS_LAYERS
from shapely.geometry import LineString, Point


def _empty(crs: str = "EPSG:4326") -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"CODE": pd.Series(dtype="object")},
        geometry=gpd.GeoSeries([], crs=crs),
        crs=crs,
    )


def _eja02_like_source() -> FullDesignSource:
    demands = [16] * 19 + [20] * 18 + [14] * 8 + [18, 10]
    imb = gpd.GeoDataFrame(
        {
            "CODE": [f"IMB-EJA02-{index:03d}" for index in range(1, 48)],
            "TYPE_CLIENT": ["RESIDENTIEL"] * 47,
            "TYPE_BATIMENT": ["IMMEUBLE"] * 47,
            "NB_LOC_RES": demands,
            "NB_LOC_PRO": [0] * 47,
            "NB_LOC_TOT": demands,
            "NB_ETAGE": [4] * 47,
            "COL_MONTANTE": ["OUI"] * 47,
            "SOUS_SOL": ["NON"] * 47,
            "SOUS_SOL_COMMUN": ["NON"] * 47,
            "RACCORDEME": ["COLONNE MONTANTE"] * 47,
            "BPE_CODE": [f"PBO-ANSWER-{index:03d}" for index in range(1, 48)],
        },
        geometry=[Point(-8.53 + index / 100000, 33.22) for index in range(47)],
        crs="EPSG:4326",
    )
    site = gpd.GeoDataFrame(
        {"CODE": ["EJA02-MRJ02"], "TYPE": ["PM"]},
        geometry=[Point(-8.5337, 33.2280)],
        crs="EPSG:4326",
    )
    layers = {layer: _empty() for layer in BUSINESS_LAYERS}
    ptech_codes = [f"PT-{index:03d}" for index in range(1, 123)]
    ptech = gpd.GeoDataFrame(
        {
            "CODE": ptech_codes,
            "TYPE": ["CHAMBRE"] * 6 + ["IMMEUBLE"] * 116,
            "NATURE": ["L2T"] * 6 + ["AUTRE"] * 116,
            "STATUT": ["DEPLOYE"] * 122,
        },
        geometry=[Point(-8.54 + index / 100000, 33.21) for index in range(122)],
        crs="EPSG:4326",
    )
    infra_codes = [f"INF-{index:03d}" for index in range(1, 170)]
    infra = gpd.GeoDataFrame(
        {
            "CODE": infra_codes,
            "TYPE": ["SOUTERRAIN"] * 5 + ["COLONNE MONTANTE"] * 164,
            "STATUT": ["DEPLOYE"] * 169,
            "ORIGINE": ["PT-001", "PT-002", "PT-001", "PT-004", "PT-099"] + [None] * 164,
            "EXTREMITE": ["PT-002", "PT-003", "PT-004", "PT-005", "PT-100"] + [None] * 164,
            "COMPOSITIO": ["2WAY"] * 5 + ["1WAY"] * 164,
        },
        geometry=[
            LineString([(-8.54 + index / 100000, 33.21), (-8.5399 + index / 100000, 33.21)])
            for index in range(169)
        ],
        crs="EPSG:4326",
    )
    layers.update(SITE=site, IMB=imb, PTECH=ptech, INFRASTRUCTURE=infra)
    hidden_counts = {"BOITE": 108, "CABLE": 155, "ZPM": 1, "ZNRO": 1}
    for layer, count in hidden_counts.items():
        layers[layer] = gpd.GeoDataFrame(
            {"CODE": [f"{layer}-ANSWER-{index:03d}" for index in range(1, count + 1)]},
            geometry=[Point(-8.55 + index / 100000, 33.20) for index in range(count)],
            crs="EPSG:4326",
        )
    counts = {layer: len(layers[layer]) for layer in BUSINESS_LAYERS}
    return FullDesignSource(
        source_name="eja02-fixture",
        layers=MappingProxyType(layers),
        counts=MappingProxyType(counts),
        crs="EPSG:4326",
        sha256="A" * 64,
        semantic_digest="B" * 64,
    )


def _minimal_policy(source: FullDesignSource) -> SurveySynthesisPolicy:
    actions = {layer: PublicLayerAction.EMPTY_SCHEMA for layer in BUSINESS_LAYERS}
    actions.update(SITE=PublicLayerAction.COPY_SOURCE, IMB=PublicLayerAction.COPY_SOURCE)
    return SurveySynthesisPolicy(
        schema_version="1.0",
        policy_version="1.0.0",
        scenario_id="eja02_minimal_v1",
        profile_id="eja02_building_access",
        variant=ScenarioVariant.MINIMAL,
        premise_model=PremiseModel.BUILDING_ACCESS,
        random_seed=201,
        expected_full_counts=source.counts,
        public_layer_actions=MappingProxyType(actions),
        masked_fields=("IMB.BPE_CODE",),
        demand=DemandSynthesisRule(
            "PRESERVE_SOURCE", (), 0, 1, "COLONNE MONTANTE"
        ),
        resources=None,
        degradation=None,
        output=SynthesisOutputRule("EJA02 minimal fixture"),
        survey_register=None,
    )


def test_eja02_minimal_preserves_47_buildings_and_804_source_demand() -> None:
    source = _eja02_like_source()

    scenario = synthesize_survey_scenario(source, _minimal_policy(source))

    assert len(scenario.public_layers["SITE"]) == 1
    assert len(scenario.public_layers["IMB"]) == 47
    assert sum(len(scenario.public_layers[layer]) for layer in BUSINESS_LAYERS) == 48
    assert int(scenario.public_layers["IMB"]["NB_LOC_RES"].sum()) == 804
    assert int(scenario.public_layers["IMB"]["NB_LOC_PRO"].sum()) == 0
    assert int(scenario.public_layers["IMB"]["NB_LOC_TOT"].sum()) == 804
    assert scenario.public_layers["IMB"]["BPE_CODE"].isna().all()


def _policy_path(name: str):
    return Path(__file__).parents[2] / "config" / "survey_scenarios" / f"{name}.yaml"


def test_eja02_three_reviewed_policies_are_loadable_and_use_hidden_truth_counts() -> None:
    policies = [
        load_survey_synthesis_policy(_policy_path(name))
        for name in ("eja02_minimal", "eja02_reuse", "eja02_conflict")
    ]

    assert [policy.variant for policy in policies] == [
        ScenarioVariant.MINIMAL,
        ScenarioVariant.REUSE,
        ScenarioVariant.CONFLICT,
    ]
    assert all(dict(policy.expected_full_counts) == {
        "SITE": 1, "BOITE": 108, "PTECH": 122, "IMB": 47,
        "CABLE": 155, "INFRASTRUCTURE": 169, "ZPM": 1, "ZNRO": 1,
    } for policy in policies)
    assert policies[0].resources is None
    assert policies[1].resources.strategy == "SOURCE_RESOURCE_SUBSET"
    assert policies[2].resources.strategy == "SOURCE_RESOURCE_SUBSET"


@pytest.mark.parametrize(
    ("name", "expected_counts"),
    [
        ("eja02_minimal", {"SITE": 1, "IMB": 47, "PTECH": 0, "INFRASTRUCTURE": 0}),
        ("eja02_reuse", {"SITE": 1, "IMB": 47, "PTECH": 5, "INFRASTRUCTURE": 4}),
        ("eja02_conflict", {"SITE": 1, "IMB": 47, "PTECH": 5, "INFRASTRUCTURE": 4}),
    ],
)
def test_eja02_scenarios_are_deterministic_non_leaking_and_valid(name, expected_counts) -> None:
    source = _eja02_like_source()
    policy = load_survey_synthesis_policy(_policy_path(name))

    left = synthesize_survey_scenario(source, policy)
    right = synthesize_survey_scenario(source, policy)
    report = validate_synthesized_scenario(left, policy)

    assert report.ok, report.errors
    assert report.demand_totals == {"residential": 804, "business": 0, "total": 804}
    assert left.semantic_digest == right.semantic_digest
    assert {layer: len(left.public_layers[layer]) for layer in expected_counts} == expected_counts
    assert all(left.public_layers[layer].empty for layer in ("BOITE", "CABLE", "ZPM", "ZNRO"))
    assert left.public_layers["IMB"]["BPE_CODE"].isna().all()
    exposed_metadata = repr((left.evidence, left.transformations, left.source_fingerprints))
    assert "PBO-ANSWER" not in exposed_metadata


def test_eja02_conflict_records_missing_shift_state_and_composition_conflicts() -> None:
    source = _eja02_like_source()
    policy = load_survey_synthesis_policy(_policy_path("eja02_conflict"))

    scenario = synthesize_survey_scenario(source, policy)
    operations = {(item.layer, item.operation) for item in scenario.transformations}
    conflict_fields = {
        dict(item.parameters)["field"]
        for item in scenario.transformations
        if item.operation == "ALTERNATE_VALUE_CONFLICT"
    }

    assert ("IMB", "MASK_OPTIONAL_FIELD") in operations
    assert ("IMB", "SHIFT_GEOMETRY") in operations
    assert conflict_fields == {"STATUT", "COMPOSITIO"}
