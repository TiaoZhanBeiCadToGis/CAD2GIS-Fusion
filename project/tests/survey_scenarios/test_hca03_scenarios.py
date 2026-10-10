from __future__ import annotations

from pathlib import Path
from types import MappingProxyType

import geopandas as gpd
import pandas as pd
import pytest
from cad2gis.survey_scenarios import (
    FullDesignSource,
    ScenarioVariant,
    load_survey_synthesis_policy,
    synthesize_survey_scenario,
    validate_synthesized_scenario,
)
from scripts.freeze_design_input import BUSINESS_LAYERS
from shapely.geometry import LineString, Point, Polygon


def _empty(crs: str = "EPSG:4326") -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"CODE": pd.Series(dtype="object")},
        geometry=gpd.GeoSeries([], crs=crs),
        crs=crs,
    )


def _points(prefix: str, count: int, *, status: str) -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {
            "CODE": [f"{prefix}-{index:03d}" for index in range(1, count + 1)],
            "STATUT": [status] * count,
        },
        geometry=[Point(-7.585 + index / 100000, 33.277) for index in range(count)],
        crs="EPSG:4326",
    )


def _hca03_like_source() -> FullDesignSource:
    deployed_demands = [8] * 55 + [4] * 11
    planned_demands = [8] * 34 + [4] * 5
    demands = deployed_demands + planned_demands
    statuses = ["DEPLOYE"] * 66 + ["EN PROJET"] * 39
    codes = [f"BRD02-HCA03-BAT-{index:04d}" for index in range(1, 106)]
    imb = gpd.GeoDataFrame(
        {
            "CODE": codes,
            "TYPE_BATIM": ["IMMEUBLE COLLECTIF"] * 105,
            "TYPE_CLIEN": ["PRIVE"] * 105,
            "NB_LOC_RES": demands,
            "NB_LOC_PRO": [0] * 105,
            "NB_LOC_TOT": demands,
            "NB_ETAGE": [3] * 105,
            "COL_MONTAN": ["OUI"] * 105,
            "SOUS_SOL": ["NON"] * 105,
            "SOUS_SOL_C": ["NON"] * 105,
            "RACCORDEME": ["COLONNE MONTANTE"] * 105,
            "STATUT": statuses,
            "BPE_CODE": [f"PBO-SECRET-{index:03d}" for index in range(1, 90)] + ["NR"] * 16,
        },
        geometry=[
            Point(-7.586 + (index % 15) / 10000, 33.276 + (index // 15) / 10000)
            for index in range(105)
        ],
        crs="EPSG:4326",
    )
    site = gpd.GeoDataFrame(
        {"CODE": ["BRD02-HCA03"], "TYPE": ["PM"], "STATUT": ["DEPLOYE"]},
        geometry=[Point(-7.5862, 33.2758)],
        crs="EPSG:4326",
    )
    ptech = gpd.GeoDataFrame(
        {
            "CODE": ["PT-001"] + [f"PT-PLAN-{index:03d}" for index in range(1, 126)],
            "TYPE": ["CHAMBRE"] * 126,
            "NATURE": ["PNS2"] * 126,
            "STATUT": ["DEPLOYE"] + ["EN PROJET"] * 125,
        },
        geometry=[Point(-7.5860, 33.2760)] * 126,
        crs="EPSG:4326",
    )
    boite_core = gpd.GeoDataFrame(
        {
            "CODE": ["BPE-001", "PBO-DEPLOYED-HOST", "PBO-PLANNED-HOST"],
            "CODE_PTC": ["PT-001", codes[0], codes[66]],
            "TYPE": ["BPE", "PBO", "PBO"],
            "MODE_POSE": ["CHAMBRE", "IMMEUBLE", "IMMEUBLE"],
            "CAPACITE": [72, 8, 8],
            "NB_LOGEMEN": [0, 8, 8],
            "CABLE_AMON": ["CB-ROOT", "CB-DIRECT", "CB-PLANNED-HOST"],
            "STATUT": ["DEPLOYE"] * 3,
        },
        geometry=[Point(-7.5860, 33.2760), imb.geometry.iloc[0], imb.geometry.iloc[66]],
        crs="EPSG:4326",
    )
    boite_fill = _points("BOX-PLAN", 79, status="EN COURS DE DEPMOIEMENT").assign(
        CODE_PTC="PT-PLAN-001",
        TYPE="PBO",
        MODE_POSE="IMMEUBLE",
        CAPACITE=8,
        NB_LOGEMEN=0,
        CABLE_AMON="CB-PLAN-001",
    )
    boite = gpd.GeoDataFrame(
        pd.concat([boite_core, boite_fill], ignore_index=True),
        geometry="geometry",
        crs="EPSG:4326",
    )
    cable_core = gpd.GeoDataFrame(
        {
            "CODE": ["CB-ROOT", "CB-DIRECT", "CB-PLANNED-HOST"],
            "ORIGINE": ["BRD02-HCA03", "BPE-001", "BPE-001"],
            "EXTREMITE": ["BPE-001", "PBO-DEPLOYED-HOST", "PBO-PLANNED-HOST"],
            "STATUT": ["DEPLOYE"] * 3,
            "CAPACITE": [64, 16, 16],
            "MODE_POSE": ["SOUTERRAIN", "IMMEUBLE", "IMMEUBLE"],
        },
        geometry=[
            LineString([site.geometry.iloc[0], boite_core.geometry.iloc[0]]),
            LineString([boite_core.geometry.iloc[0], boite_core.geometry.iloc[1]]),
            LineString([boite_core.geometry.iloc[0], boite_core.geometry.iloc[2]]),
        ],
        crs="EPSG:4326",
    )
    cable_fill = gpd.GeoDataFrame(
        {
            "CODE": [f"CB-PLAN-{index:03d}" for index in range(1, 85)],
            "ORIGINE": ["BPE-001"] * 84,
            "EXTREMITE": ["PBO-DEPLOYED-HOST"] * 84,
            "STATUT": ["EN PROJET"] * 84,
            "CAPACITE": [16] * 84,
            "MODE_POSE": ["IMMEUBLE"] * 84,
        },
        geometry=[LineString([boite_core.geometry.iloc[0], boite_core.geometry.iloc[1]])] * 84,
        crs="EPSG:4326",
    )
    cable = gpd.GeoDataFrame(
        pd.concat([cable_core, cable_fill], ignore_index=True),
        geometry="geometry",
        crs="EPSG:4326",
    )
    infra_core = gpd.GeoDataFrame(
        {
            "CODE": ["INF-001"],
            "ORIGINE": ["BRD02-HCA03"],
            "EXTREMITE": ["PT-001"],
            "TYPE": ["SOUTERRAIN"],
            "STATUT": ["DEPLOYE"],
            "COMPOSITIO": ["2 PVC 45/48"],
        },
        geometry=[LineString([site.geometry.iloc[0], ptech.geometry.iloc[0]])],
        crs="EPSG:4326",
    )
    infra_fill = gpd.GeoDataFrame(
        {
            "CODE": [f"INF-PLAN-{index:03d}" for index in range(1, 230)],
            "ORIGINE": ["PT-PLAN-001"] * 229,
            "EXTREMITE": ["PT-PLAN-002"] * 229,
            "TYPE": ["SOUTERRAIN"] * 229,
            "STATUT": ["EN PROJET"] * 229,
            "COMPOSITIO": ["NR"] * 229,
        },
        geometry=[LineString([(-7.5860, 33.2760), (-7.5859, 33.2760)])] * 229,
        crs="EPSG:4326",
    )
    infra = gpd.GeoDataFrame(
        pd.concat([infra_core, infra_fill], ignore_index=True),
        geometry="geometry",
        crs="EPSG:4326",
    )
    polygon = Polygon(
        [(-7.588, 33.274), (-7.582, 33.274), (-7.582, 33.281), (-7.588, 33.274)]
    )
    layers = {layer: _empty() for layer in BUSINESS_LAYERS}
    layers.update(
        SITE=site,
        IMB=imb,
        BOITE=boite,
        PTECH=ptech,
        CABLE=cable,
        INFRASTRUCTURE=infra,
        ZPM=gpd.GeoDataFrame({"CODE": ["ZPM-SECRET"]}, geometry=[polygon], crs="EPSG:4326"),
        ZNRO=gpd.GeoDataFrame({"CODE": ["ZNRO-SECRET"]}, geometry=[polygon], crs="EPSG:4326"),
    )
    counts = {layer: len(layers[layer]) for layer in BUSINESS_LAYERS}
    return FullDesignSource(
        source_name="hca03-fixture",
        layers=MappingProxyType(layers),
        counts=MappingProxyType(counts),
        crs="EPSG:4326",
        sha256="C" * 64,
        semantic_digest="D" * 64,
    )


def _policy_path(name: str) -> Path:
    return Path(__file__).parents[2] / "config" / "survey_scenarios" / f"{name}.yaml"


def test_hca03_three_policies_are_loadable_with_reviewed_counts() -> None:
    policies = [
        load_survey_synthesis_policy(_policy_path(name))
        for name in ("hca03_minimal", "hca03_reuse", "hca03_conflict")
    ]

    assert [policy.variant for policy in policies] == [
        ScenarioVariant.MINIMAL,
        ScenarioVariant.REUSE,
        ScenarioVariant.CONFLICT,
    ]
    assert all(
        dict(policy.expected_full_counts)
        == {
            "SITE": 1,
            "BOITE": 82,
            "PTECH": 126,
            "IMB": 105,
            "CABLE": 87,
            "INFRASTRUCTURE": 230,
            "ZPM": 1,
            "ZNRO": 1,
        }
        for policy in policies
    )


@pytest.mark.parametrize("name", ["hca03_minimal", "hca03_reuse", "hca03_conflict"])
def test_hca03_scenarios_preserve_demand_mask_answers_and_are_deterministic(name: str) -> None:
    source = _hca03_like_source()
    policy = load_survey_synthesis_policy(_policy_path(name))

    left = synthesize_survey_scenario(source, policy)
    right = synthesize_survey_scenario(source, policy)
    report = validate_synthesized_scenario(left, policy)

    assert report.ok, report.errors
    assert report.demand_totals == {"residential": 776, "business": 0, "total": 776}
    assert left.semantic_digest == right.semantic_digest
    assert len(left.public_layers["SITE"]) == 1
    assert len(left.public_layers["IMB"]) == 105
    assert left.public_layers["IMB"]["BPE_CODE"].isna().all()
    assert "PBO-SECRET" not in repr((left.evidence, left.transformations, left.source_fingerprints))


def test_hca03_minimal_exposes_no_designed_network_layers() -> None:
    scenario = synthesize_survey_scenario(
        _hca03_like_source(), load_survey_synthesis_policy(_policy_path("hca03_minimal"))
    )

    assert all(
        scenario.public_layers[layer].empty
        for layer in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")
    )


def test_hca03_reuse_retains_only_direct_mount_on_deployed_building() -> None:
    scenario = synthesize_survey_scenario(
        _hca03_like_source(), load_survey_synthesis_policy(_policy_path("hca03_reuse"))
    )

    assert set(scenario.public_layers["BOITE"]["CODE"]) == {"BPE-001", "PBO-DEPLOYED-HOST"}
    assert set(scenario.public_layers["CABLE"]["CODE"]) == {"CB-ROOT", "CB-DIRECT"}
    assert set(scenario.public_layers["PTECH"]["CODE"]) == {"PT-001"}
    assert set(scenario.public_layers["INFRASTRUCTURE"]["CODE"]) == {"INF-001"}
    assert "PBO-PLANNED-HOST" not in repr(scenario.public_layers)
    assert any(
        item.layer == "BOITE"
        and item.object_code == "PBO-PLANNED-HOST"
        and item.operation == "OMIT_UNRESOLVED_RESOURCE_REFERENCE"
        for item in scenario.transformations
    )


def test_hca03_conflict_is_controlled_and_does_not_reveal_answers() -> None:
    policy = load_survey_synthesis_policy(_policy_path("hca03_conflict"))
    scenario = synthesize_survey_scenario(_hca03_like_source(), policy)

    assert scenario.public_layers["IMB"]["BPE_CODE"].isna().all()
    assert scenario.public_layers["IMB"]["RACCORDEME"].isna().sum() > 0
    assert scenario.public_layers["BOITE"]["CAPACITE"].isna().sum() > 0
    assert any(item.operation == "SHIFT_GEOMETRY" for item in scenario.transformations)
