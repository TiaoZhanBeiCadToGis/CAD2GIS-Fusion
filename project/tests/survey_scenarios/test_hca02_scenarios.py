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
        geometry=[Point(-7.584 + index / 100000, 33.277) for index in range(count)],
        crs="EPSG:4326",
    )


def _hca02_like_source() -> FullDesignSource:
    deployed_demands = [1] * 34 + [8] * 19 + [24, 40]
    planned_demands = [1] * 16 + [8] * 29
    demands = deployed_demands + planned_demands
    statuses = ["DEPLOYE"] * 55 + ["EN PROJET"] * 45
    building_types = (
        ["VILLA"] * 34
        + ["IMMEUBLE COLLECTIF"] * 21
        + ["VILLA"] * 16
        + ["IMMEUBLE COLLECTIF"] * 29
    )
    access = ["SOUTERRAIN" if value == "VILLA" else "COLONNE MONTANTE" for value in building_types]
    imb = gpd.GeoDataFrame(
        {
            "CODE": [f"BRD02-HCA02-BAT-{index:04d}" for index in range(1, 101)],
            "TYPE_BATIM": building_types,
            "TYPE_CLIEN": ["PRIVE"] * 100,
            "NB_LOC_RES": demands,
            "NB_LOC_PRO": [0] * 100,
            "NB_LOC_TOT": demands,
            "NB_ETAGE": [1 if kind == "VILLA" else 4 for kind in building_types],
            "COL_MONTAN": ["OUI"] * 100,
            "SOUS_SOL": ["NON"] * 100,
            "SOUS_SOL_C": ["NON"] * 100,
            "RACCORDEME": access,
            "STATUT": statuses,
            "BPE_CODE": [f"PBO-SECRET-{index:03d}" for index in range(55)] + ["NR"] * 45,
        },
        geometry=[
            Point(-7.584 + (index % 20) / 10000, 33.277 + (index // 20) / 10000)
            for index in range(100)
        ],
        crs="EPSG:4326",
    )
    site = gpd.GeoDataFrame(
        {"CODE": ["BRD02-HCA02"], "TYPE": ["PM"], "STATUT": ["DEPLOYE"]},
        geometry=[Point(-7.5842, 33.2768)],
        crs="EPSG:4326",
    )

    ptech = _points("PT-PLAN", 102, status="EN PROJET")
    deployed_ptech = gpd.GeoDataFrame(
        {
            "CODE": ["PT-001", "PT-002", "PT-ORPHAN"],
            "TYPE": ["CHAMBRE", "CHAMBRE", "CHAMBRE"],
            "NATURE": ["PNS2", "PNS2", "PNS2"],
            "STATUT": ["DEPLOYE"] * 3,
        },
        geometry=[Point(-7.5840, 33.2770), Point(-7.5838, 33.2770), Point(-7.5836, 33.2770)],
        crs="EPSG:4326",
    )
    ptech = pd.concat([deployed_ptech, ptech], ignore_index=True)
    ptech = gpd.GeoDataFrame(ptech, geometry="geometry", crs="EPSG:4326")

    boite = _points("BOX-PLAN", 51, status="EN COURS DE DEPLOIEMENT")
    deployed_boite = gpd.GeoDataFrame(
        {
            "CODE": ["BPE-D1", "PBO-D1", "PBO-ORPHAN"],
            "CODE_PTC": ["PT-001", "PT-002", "PT-MISSING"],
            "TYPE": ["BPE", "PBO", "PBO"],
            "MODE_POSE": ["CHAMBRE", "AUTRE", "AUTRE"],
            "CAPACITE": [72, 8, 8],
            "NB_LOGEMEN": [0, 4, 0],
            "NB_FIBRE_U": [16, 4, 0],
            "CABLE_AMON": ["CB-D1", "CB-D2", "CB-DANGLING"],
            "STATUT": ["DEPLOYE"] * 3,
        },
        geometry=[Point(-7.5840, 33.2770), Point(-7.5838, 33.2770), Point(-7.5836, 33.2770)],
        crs="EPSG:4326",
    )
    boite = pd.concat([deployed_boite, boite], ignore_index=True)
    boite = gpd.GeoDataFrame(boite, geometry="geometry", crs="EPSG:4326")

    cable = gpd.GeoDataFrame(
        {
            "CODE": ["CB-D1", "CB-D2", "CB-DANGLING"],
            "ORIGINE": ["BRD02-HCA02", "BPE-D1", "BPE-D1"],
            "EXTREMITE": ["BPE-D1", "PBO-D1", "PBO-MISSING"],
            "STATUT": ["DEPLOYE"] * 3,
            "CAPACITE": [64, 16, 16],
            "MODE_POSE": ["SOUTERRAIN"] * 3,
        },
        geometry=[
            LineString([(-7.5842, 33.2768), (-7.5840, 33.2770)]),
            LineString([(-7.5840, 33.2770), (-7.5838, 33.2770)]),
            LineString([(-7.5840, 33.2770), (-7.5836, 33.2770)]),
        ],
        crs="EPSG:4326",
    )
    cable_fill = gpd.GeoDataFrame(
        {
            "CODE": [f"CB-PLAN-{index:03d}" for index in range(87)],
            "ORIGINE": ["BPE-D1"] * 87,
            "EXTREMITE": ["PBO-D1"] * 87,
            "STATUT": ["EN PROJET"] * 87,
            "CAPACITE": [16] * 87,
            "MODE_POSE": ["SOUTERRAIN"] * 87,
        },
        geometry=[LineString([(-7.5840, 33.2770), (-7.5838, 33.2770)])] * 87,
        crs="EPSG:4326",
    )
    cable = pd.concat([cable, cable_fill], ignore_index=True)
    cable = gpd.GeoDataFrame(cable, geometry="geometry", crs="EPSG:4326")

    infra = gpd.GeoDataFrame(
        {
            "CODE": ["INF-D1", "INF-DANGLING"],
            "ORIGINE": ["PT-001", "PT-001"],
            "EXTREMITE": ["PT-002", "PT-MISSING"],
            "TYPE": ["SOUTERRAIN", "SOUTERRAIN"],
            "STATUT": ["DEPLOYE", "DEPLOYE"],
            "COMPOSITIO": ["2 PVC 45/48", "1 PVC 45/48"],
        },
        geometry=[
            LineString([(-7.5840, 33.2770), (-7.5838, 33.2770)]),
            LineString([(-7.5840, 33.2770), (-7.5836, 33.2770)]),
        ],
        crs="EPSG:4326",
    )
    infra_fill = gpd.GeoDataFrame(
        {
            "CODE": [f"INF-PLAN-{index:03d}" for index in range(202)],
            "ORIGINE": ["PT-001"] * 202,
            "EXTREMITE": ["PT-002"] * 202,
            "TYPE": ["SOUTERRAIN"] * 202,
            "STATUT": ["EN PROJET"] * 202,
            "COMPOSITIO": ["NR"] * 202,
        },
        geometry=[LineString([(-7.5840, 33.2770), (-7.5838, 33.2770)])] * 202,
        crs="EPSG:4326",
    )
    infra = pd.concat([infra, infra_fill], ignore_index=True)
    infra = gpd.GeoDataFrame(infra, geometry="geometry", crs="EPSG:4326")

    polygon = Polygon([(-7.585, 33.276), (-7.581, 33.276), (-7.581, 33.280), (-7.585, 33.276)])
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
        source_name="hca02-fixture",
        layers=MappingProxyType(layers),
        counts=MappingProxyType(counts),
        crs="EPSG:4326",
        sha256="A" * 64,
        semantic_digest="B" * 64,
    )


def _policy_path(name: str) -> Path:
    return Path(__file__).parents[2] / "config" / "survey_scenarios" / f"{name}.yaml"


def test_hca02_three_policies_are_loadable_with_reviewed_counts() -> None:
    policies = [
        load_survey_synthesis_policy(_policy_path(name))
        for name in ("hca02_minimal", "hca02_reuse", "hca02_conflict")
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
            "BOITE": 54,
            "PTECH": 105,
            "IMB": 100,
            "CABLE": 90,
            "INFRASTRUCTURE": 204,
            "ZPM": 1,
            "ZNRO": 1,
        }
        for policy in policies
    )
    assert policies[1].resources.strategy == "SOURCE_DEPLOYED_NETWORK_CLOSURE"


@pytest.mark.parametrize("name", ["hca02_minimal", "hca02_reuse", "hca02_conflict"])
def test_hca02_scenarios_preserve_demand_mask_answers_and_are_deterministic(name: str) -> None:
    source = _hca02_like_source()
    policy = load_survey_synthesis_policy(_policy_path(name))

    left = synthesize_survey_scenario(source, policy)
    right = synthesize_survey_scenario(source, policy)
    report = validate_synthesized_scenario(left, policy)

    assert report.ok, report.errors
    assert report.demand_totals == {"residential": 498, "business": 0, "total": 498}
    assert left.semantic_digest == right.semantic_digest
    assert len(left.public_layers["SITE"]) == 1
    assert len(left.public_layers["IMB"]) == 100
    assert left.public_layers["IMB"]["BPE_CODE"].isna().all()
    assert "PBO-SECRET" not in repr((left.evidence, left.transformations, left.source_fingerprints))


def test_hca02_minimal_exposes_no_designed_network_layers() -> None:
    scenario = synthesize_survey_scenario(
        _hca02_like_source(), load_survey_synthesis_policy(_policy_path("hca02_minimal"))
    )

    assert all(
        scenario.public_layers[layer].empty
        for layer in ("BOITE", "PTECH", "CABLE", "INFRASTRUCTURE", "ZPM", "ZNRO")
    )


def test_hca02_reuse_keeps_only_deployed_reference_closed_network() -> None:
    scenario = synthesize_survey_scenario(
        _hca02_like_source(), load_survey_synthesis_policy(_policy_path("hca02_reuse"))
    )

    assert set(scenario.public_layers["BOITE"]["CODE"]) == {"BPE-D1", "PBO-D1"}
    assert set(scenario.public_layers["PTECH"]["CODE"]) == {"PT-001", "PT-002"}
    assert set(scenario.public_layers["CABLE"]["CODE"]) == {"CB-D1", "CB-D2"}
    assert set(scenario.public_layers["INFRASTRUCTURE"]["CODE"]) == {"INF-D1"}
    omitted = {
        (item.layer, item.object_code)
        for item in scenario.transformations
        if item.operation == "OMIT_UNRESOLVED_RESOURCE_REFERENCE"
    }
    assert {
        ("BOITE", "PBO-ORPHAN"),
        ("CABLE", "CB-DANGLING"),
        ("INFRASTRUCTURE", "INF-DANGLING"),
    } <= omitted


def test_hca02_reuse_keeps_ptech_referenced_only_by_a_deployed_cable() -> None:
    source = _hca02_like_source()
    layers = dict(source.layers)
    cable = layers["CABLE"].copy(deep=True)
    cable.loc[cable["CODE"] == "CB-DANGLING", "EXTREMITE"] = "PT-ORPHAN"
    layers["CABLE"] = cable
    source = FullDesignSource(
        source_name=source.source_name,
        layers=MappingProxyType(layers),
        counts=source.counts,
        crs=source.crs,
        sha256=source.sha256,
        semantic_digest=source.semantic_digest,
    )

    scenario = synthesize_survey_scenario(
        source, load_survey_synthesis_policy(_policy_path("hca02_reuse"))
    )

    assert "CB-DANGLING" in set(scenario.public_layers["CABLE"]["CODE"])
    assert "PT-ORPHAN" in set(scenario.public_layers["PTECH"]["CODE"])


def test_hca02_conflict_records_missing_shift_capacity_and_source_conflicts() -> None:
    scenario = synthesize_survey_scenario(
        _hca02_like_source(), load_survey_synthesis_policy(_policy_path("hca02_conflict"))
    )
    operations = {(item.layer, item.operation) for item in scenario.transformations}
    conflict_fields = {
        dict(item.parameters)["field"]
        for item in scenario.transformations
        if item.operation == "ALTERNATE_VALUE_CONFLICT"
    }

    assert ("IMB", "MASK_OPTIONAL_FIELD") in operations
    assert ("BOITE", "MASK_OPTIONAL_FIELD") in operations
    assert ("IMB", "SHIFT_GEOMETRY") in operations
    assert conflict_fields == {"STATUT", "COMPOSITIO"}
