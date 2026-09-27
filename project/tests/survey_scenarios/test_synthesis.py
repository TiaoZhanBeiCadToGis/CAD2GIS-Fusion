from __future__ import annotations

from types import MappingProxyType

import geopandas as gpd
from shapely.geometry import LineString, Point, Polygon

from cad2gis.survey_scenarios import (
    DemandSynthesisRule,
    FullDesignSource,
    PremiseModel,
    PublicLayerAction,
    ScenarioVariant,
    SurveySynthesisPolicy,
    SynthesisOutputRule,
    synthesize_survey_scenario,
)
from scripts.freeze_design_input import BUSINESS_LAYERS


def _frame(layer: str) -> gpd.GeoDataFrame:
    geometry = {
        "SITE": Point(0, 0),
        "BOITE": Point(1, 0),
        "PTECH": Point(2, 0),
        "IMB": Point(3, 0),
        "CABLE": LineString([(0, 0), (1, 0)]),
        "INFRASTRUCTURE": LineString([(0, 0), (2, 0)]),
        "ZPM": Polygon([(0, 0), (2, 0), (0, 2), (0, 0)]),
        "ZNRO": Polygon([(-1, -1), (4, -1), (-1, 4), (-1, -1)]),
    }[layer]
    data: dict[str, list[object]] = {"CODE": [f"{layer}-1"]}
    if layer == "IMB":
        data.update(
            {
                "TYPE_CLIENT": [None],
                "TYPE_BATIMENT": ["IMMEUBLE"],
                "NB_LOC_RES": [None],
                "NB_LOC_PRO": [None],
                "NB_LOC_TOT": [None],
                "NB_ETAGE": [None],
                "COL_MONTANTE": [None],
                "SOUS_SOL": [None],
                "SOUS_SOL_COMMUN": [None],
                "RACCORDEMENT": [None],
                "BPE_CODE": ["BOITE-1"],
                "SERVICE_BOITE_SOURCE_HANDLE": ["BOITE-HANDLE"],
            }
        )
    return gpd.GeoDataFrame(data, geometry=[geometry], crs="EPSG:4326")


def _source() -> FullDesignSource:
    layers = {layer: _frame(layer) for layer in BUSINESS_LAYERS}
    return FullDesignSource(
        source_name="fixture.gpkg",
        layers=MappingProxyType(layers),
        counts=MappingProxyType({layer: 1 for layer in BUSINESS_LAYERS}),
        crs="EPSG:4326",
        sha256="A" * 64,
        semantic_digest="B" * 64,
    )


def _policy() -> SurveySynthesisPolicy:
    actions = {
        layer: (PublicLayerAction.COPY_SOURCE if layer in {"SITE", "IMB"} else PublicLayerAction.EMPTY_SCHEMA)
        for layer in BUSINESS_LAYERS
    }
    return SurveySynthesisPolicy(
        schema_version="1.0",
        policy_version="1.0.0",
        scenario_id="minimal",
        profile_id="building-access",
        variant=ScenarioVariant.MINIMAL,
        premise_model=PremiseModel.BUILDING_ACCESS,
        random_seed=7,
        expected_full_counts=MappingProxyType({layer: 1 for layer in BUSINESS_LAYERS}),
        public_layer_actions=MappingProxyType(actions),
        masked_fields=("IMB.BPE_CODE", "IMB.SERVICE_BOITE_SOURCE_HANDLE"),
        demand=DemandSynthesisRule("BUILDING_TIERS", (12,), 0, 4, "IMMEUBLE"),
        resources=None,
        degradation=None,
        output=SynthesisOutputRule("Minimal"),
    )


def test_minimal_scenario_exposes_only_site_and_demand_premises() -> None:
    scenario = synthesize_survey_scenario(_source(), _policy())

    assert {layer: len(frame) for layer, frame in scenario.public_layers.items()} == {
        layer: (1 if layer in {"SITE", "IMB"} else 0) for layer in BUSINESS_LAYERS
    }
    assert {layer: len(frame) for layer, frame in scenario.hidden_layers.items()} == {
        layer: 1 for layer in BUSINESS_LAYERS
    }
    assert all(frame.crs.to_string().upper() == "EPSG:4326" for frame in scenario.public_layers.values())
    assert scenario.public_layers["IMB"]["BPE_CODE"].isna().all()
    assert scenario.public_layers["IMB"]["SERVICE_BOITE_SOURCE_HANDLE"].isna().all()


def test_minimal_correspondence_and_evidence_do_not_leak_hidden_network() -> None:
    scenario = synthesize_survey_scenario(_source(), _policy())

    assert {(item.layer, item.public_code) for item in scenario.correspondences} == {
        ("SITE", "SITE-1"),
        ("IMB", "IMB-1"),
    }
    public_text = "\n".join(
        f"{item.layer}|{item.object_code}|{item.field}|{item.source_ref}|{item.rule_id}"
        for item in scenario.evidence
        if item.visibility == "PUBLIC"
    )
    assert "BOITE-1" not in public_text
    assert "CABLE-1" not in public_text
    assert len(scenario.semantic_digest) == 64
