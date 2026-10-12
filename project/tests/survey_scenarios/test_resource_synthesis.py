from __future__ import annotations

from types import MappingProxyType

import geopandas as gpd
import pytest
from cad2gis.survey_scenarios import (
    DemandSynthesisRule,
    FactStatus,
    FullDesignSource,
    PremiseModel,
    PublicLayerAction,
    ResourceSynthesisRule,
    ScenarioError,
    ScenarioVariant,
    SurveySynthesisPolicy,
    SynthesisOutputRule,
    add_partial_resources,
    synthesize_survey_scenario,
)
from scripts.freeze_design_input import BUSINESS_LAYERS
from shapely.geometry import LineString, Point


def _empty(layer: str, crs: str = "EPSG:4326") -> gpd.GeoDataFrame:
    schemas = {
        "SITE": ["CODE", "TYPE", "STATUT"],
        "BOITE": ["CODE", "TYPE", "STATUT"],
        "PTECH": ["CODE", "NOM", "TYPE", "NATURE", "STATUT", "REF_PLAQUE"],
        "IMB": [
            "CODE", "TYPE_CLIENT", "TYPE_BATIMENT", "NB_LOC_RES", "NB_LOC_PRO",
            "NB_LOC_TOT", "NB_ETAGE", "COL_MONTANTE", "SOUS_SOL",
            "SOUS_SOL_COMMUN", "RACCORDEMENT", "BPE_CODE",
            "SERVICE_BOITE_SOURCE_HANDLE",
        ],
        "CABLE": ["CODE", "STATUT"],
        "INFRASTRUCTURE": [
            "CODE", "NOM", "TYPE", "TYPE_LOG", "STATUT", "ORIGINE", "EXTREMITE", "REF_PLAQUE",
        ],
        "ZPM": ["CODE", "STATUT"],
        "ZNRO": ["CODE", "STATUT"],
    }
    geometry = gpd.GeoSeries([], crs=crs)
    return gpd.GeoDataFrame({field: [] for field in schemas[layer]}, geometry=geometry, crs=crs)


def _public_base() -> dict[str, gpd.GeoDataFrame]:
    layers = {layer: _empty(layer) for layer in BUSINESS_LAYERS}
    layers["SITE"] = gpd.GeoDataFrame(
        {"CODE": ["FDT-1"], "TYPE": ["FDT"], "STATUT": ["EN PROJET"]},
        geometry=[Point(-6.82, 34.02)],
        crs="EPSG:4326",
    )
    layers["IMB"] = gpd.GeoDataFrame(
        {
            "CODE": [f"BAT-{index:02d}" for index in range(1, 9)],
            "TYPE_CLIENT": ["RESIDENTIEL"] * 8,
            "TYPE_BATIMENT": ["IMMEUBLE"] * 8,
            "NB_LOC_RES": [12] * 8,
            "NB_LOC_PRO": [0] * 8,
            "NB_LOC_TOT": [12] * 8,
            "NB_ETAGE": [3] * 8,
            "COL_MONTANTE": ["OUI"] * 8,
            "SOUS_SOL": ["NON"] * 8,
            "SOUS_SOL_COMMUN": ["NON"] * 8,
            "RACCORDEMENT": ["IMMEUBLE"] * 8,
            "BPE_CODE": [None] * 8,
            "SERVICE_BOITE_SOURCE_HANDLE": [None] * 8,
        },
        geometry=[Point(-6.819 + index * 0.0002, 34.019 + (index % 3) * 0.0003) for index in range(8)],
        crs="EPSG:4326",
    )
    return layers


def _policy(strategy: str, *, model: PremiseModel = PremiseModel.BUILDING_ACCESS) -> SurveySynthesisPolicy:
    actions = {layer: PublicLayerAction.EMPTY_SCHEMA for layer in BUSINESS_LAYERS}
    actions.update(SITE=PublicLayerAction.COPY_SOURCE, IMB=PublicLayerAction.COPY_SOURCE)
    source_strategy = strategy in {"SOURCE_STATUS_FILTER", "SOURCE_RESOURCE_SUBSET"}
    actions["PTECH"] = PublicLayerAction.FILTER_SOURCE if source_strategy else PublicLayerAction.SYNTHESIZE_RESOURCE
    actions["INFRASTRUCTURE"] = (
        PublicLayerAction.FILTER_SOURCE
        if strategy == "SOURCE_RESOURCE_SUBSET"
        else PublicLayerAction.EMPTY_SCHEMA
        if strategy == "SOURCE_STATUS_FILTER"
        else PublicLayerAction.SYNTHESIZE_RESOURCE
    )
    return SurveySynthesisPolicy(
        schema_version="1.0",
        policy_version="1.0.0",
        scenario_id=f"resource-{strategy.lower()}",
        profile_id="fixture",
        variant=ScenarioVariant.REUSE,
        premise_model=model,
        random_seed=9,
        expected_full_counts=MappingProxyType({layer: 0 for layer in BUSINESS_LAYERS}),
        public_layer_actions=MappingProxyType(actions),
        masked_fields=("IMB.BPE_CODE", "IMB.SERVICE_BOITE_SOURCE_HANDLE"),
        demand=DemandSynthesisRule(
            "PRESERVE_HOMEPASS" if model is PremiseModel.HOMEPASS_FAT else "BUILDING_TIERS",
            () if model is PremiseModel.HOMEPASS_FAT else (12,),
            0,
            4,
            "AERIEN" if model is PremiseModel.HOMEPASS_FAT else "IMMEUBLE",
        ),
        resources=ResourceSynthesisRule(strategy, ("DEPLOYE",), 3, 80.0),
        degradation=None,
        output=SynthesisOutputRule("Resource fixture"),
    )


def test_public_geometry_trunk_creates_bounded_synthetic_resources() -> None:
    layers = _public_base()

    result, evidence, transformations = add_partial_resources(
        layers,
        _policy("PUBLIC_GEOMETRY_TRUNK"),
    )

    assert result["BOITE"].empty and result["CABLE"].empty
    assert 1 <= len(result["INFRASTRUCTURE"]) <= 3
    assert 1 <= len(result["PTECH"]) <= 12
    assert all(str(code).startswith("SYN-RESOURCE-PUBLIC-GEOMETRY-TRUNK") for code in result["PTECH"]["CODE"])
    assert all(str(code).startswith("SYN-RESOURCE-PUBLIC-GEOMETRY-TRUNK") for code in result["INFRASTRUCTURE"]["CODE"])
    assert {item.status for item in evidence} == {FactStatus.SYNTHETIC}
    assert transformations


def _full_source(hidden_line_offset: float) -> tuple[FullDesignSource, SurveySynthesisPolicy]:
    public = _public_base()
    layers = {layer: frame.copy(deep=True) for layer, frame in public.items()}
    layers["CABLE"] = gpd.GeoDataFrame(
        {"CODE": ["SECRET-CABLE"], "STATUT": ["EN PROJET"]},
        geometry=[LineString([(-6.82, 34.02 + hidden_line_offset), (-6.81, 34.02 + hidden_line_offset)])],
        crs="EPSG:4326",
    )
    layers["INFRASTRUCTURE"] = gpd.GeoDataFrame(
        {
            "CODE": ["SECRET-INFRA"], "NOM": ["SECRET-INFRA"], "TYPE": ["SOUTERRAIN"],
            "TYPE_LOG": ["ARTERE"], "STATUT": ["EN PROJET"], "ORIGINE": [None],
            "EXTREMITE": [None], "REF_PLAQUE": [None],
        },
        geometry=[LineString([(-6.82, 34.03 + hidden_line_offset), (-6.81, 34.03 + hidden_line_offset)])],
        crs="EPSG:4326",
    )
    counts = {layer: len(frame) for layer, frame in layers.items()}
    policy = _policy("PUBLIC_GEOMETRY_TRUNK")
    policy = SurveySynthesisPolicy(**{**policy.__dict__, "expected_full_counts": MappingProxyType(counts)})
    source = FullDesignSource(
        source_name="fixture.gpkg",
        layers=MappingProxyType(layers),
        counts=MappingProxyType(counts),
        crs="EPSG:4326",
        sha256=("A" if hidden_line_offset == 0 else "C") * 64,
        semantic_digest=("B" if hidden_line_offset == 0 else "D") * 64,
    )
    return source, policy


def test_hidden_network_changes_do_not_change_public_trunk_or_semantic_digest() -> None:
    source_a, policy_a = _full_source(0.0)
    source_b, policy_b = _full_source(0.5)

    left = synthesize_survey_scenario(source_a, policy_a)
    right = synthesize_survey_scenario(source_b, policy_b)

    assert left.public_layers["PTECH"].geometry.to_wkb().tolist() == right.public_layers["PTECH"].geometry.to_wkb().tolist()
    assert left.public_layers["INFRASTRUCTURE"].geometry.to_wkb().tolist() == right.public_layers["INFRASTRUCTURE"].geometry.to_wkb().tolist()
    assert left.semantic_digest == right.semantic_digest


def test_status_filter_keeps_only_explicit_deployed_ptech_with_source_evidence() -> None:
    layers = _public_base()
    layers["PTECH"] = gpd.GeoDataFrame(
        {
            "CODE": ["PT-1", "PT-2", "PT-3", "PT-4"],
            "NOM": ["PT-1", "PT-2", "PT-3", "PT-4"],
            "TYPE": ["APPUI"] * 4,
            "NATURE": ["AUTRE"] * 4,
            "STATUT": ["DEPLOYE", "deploye", "EN PROJET", None],
            "REF_PLAQUE": ["IDN-GOR"] * 4,
        },
        geometry=[Point(123 + index, 0.5) for index in range(4)],
        crs="EPSG:4326",
    )

    result, evidence, _ = add_partial_resources(layers, _policy("SOURCE_STATUS_FILTER", model=PremiseModel.HOMEPASS_FAT))

    assert result["PTECH"]["CODE"].tolist() == ["PT-1", "PT-2"]
    assert result["PTECH"].geometry.to_wkb().tolist() == layers["PTECH"].iloc[:2].geometry.to_wkb().tolist()
    assert {item.status for item in evidence} == {FactStatus.SOURCE}


def test_source_resource_subset_keeps_stable_connected_deployed_underground_network() -> None:
    layers = _public_base()
    layers["PTECH"] = gpd.GeoDataFrame(
        {
            "CODE": ["PT-4", "PT-2", "PT-1", "PT-3", "PT-X", "PT-Y"],
            "NOM": ["PT-4", "PT-2", "PT-1", "PT-3", "PT-X", "PT-Y"],
            "TYPE": ["CHAMBRE", "CHAMBRE", "CHAMBRE", "CHAMBRE", "APPUI", "CHAMBRE"],
            "NATURE": ["L2T", "L2T", "L2T", "L2T", "AUTRE", "L2T"],
            "STATUT": ["DEPLOYE", "DEPLOYE", "DEPLOYE", "DEPLOYE", "DEPLOYE", "EN PROJET"],
            "REF_PLAQUE": ["EJA02"] * 6,
        },
        geometry=[Point(index, 0) for index in range(6)],
        crs="EPSG:4326",
    )
    layers["INFRASTRUCTURE"] = gpd.GeoDataFrame(
        {
            "CODE": ["INF-04", "INF-02", "INF-01", "INF-03", "INF-X", "INF-Y"],
            "NOM": ["INF-04", "INF-02", "INF-01", "INF-03", "INF-X", "INF-Y"],
            "TYPE": ["SOUTERRAIN", "SOUTERRAIN", "SOUTERRAIN", "SOUTERRAIN", "AERIEN", "SOUTERRAIN"],
            "TYPE_LOG": ["ARTERE"] * 6,
            "STATUT": ["DEPLOYE", "DEPLOYE", "DEPLOYE", "DEPLOYE", "DEPLOYE", "EN PROJET"],
            "ORIGINE": ["PT-3", "PT-2", "PT-1", "PT-1", "PT-1", "PT-3"],
            "EXTREMITE": ["PT-4", "PT-3", "PT-2", "PT-4", "PT-X", "PT-Y"],
            "REF_PLAQUE": ["EJA02"] * 6,
        },
        geometry=[LineString([(index, 0), (index + 1, 0)]) for index in range(6)],
        crs="EPSG:4326",
    )

    result, evidence, transformations = add_partial_resources(
        layers,
        _policy("SOURCE_RESOURCE_SUBSET"),
    )

    assert result["INFRASTRUCTURE"]["CODE"].tolist() == ["INF-01", "INF-02", "INF-03"]
    assert result["PTECH"]["CODE"].tolist() == ["PT-1", "PT-2", "PT-3", "PT-4"]
    assert all(result["INFRASTRUCTURE"]["TYPE"] == "SOUTERRAIN")
    assert all(result["PTECH"]["TYPE"] == "CHAMBRE")
    selected = [item for item in evidence if item.field == "__SELECTION__"]
    assert selected
    assert {item.status for item in selected} == {FactStatus.SYNTHETIC}
    assert {item.rule_id for item in selected} == {"TEST_ASSUMPTION:SOURCE_RESOURCE_SUBSET"}
    assert {
        item.status for item in evidence if item.field not in {"__SELECTION__"}
    } == {FactStatus.SOURCE}
    assert {item.operation for item in transformations} == {
        "RETAIN_SOURCE_RESOURCE_TEST_ASSUMPTION"
    }


def test_source_resource_subset_rejects_missing_endpoint_fields() -> None:
    layers = _public_base()
    layers["PTECH"] = gpd.GeoDataFrame(
        {
            "CODE": ["PT-1"], "NOM": ["PT-1"], "TYPE": ["CHAMBRE"],
            "NATURE": ["L2T"], "STATUT": ["DEPLOYE"], "REF_PLAQUE": ["EJA02"],
        },
        geometry=[Point(0, 0)],
        crs="EPSG:4326",
    )
    layers["INFRASTRUCTURE"] = layers["INFRASTRUCTURE"].drop(columns=["EXTREMITE"])

    with pytest.raises(ScenarioError) as exc_info:
        add_partial_resources(layers, _policy("SOURCE_RESOURCE_SUBSET"))

    assert exc_info.value.code == "SYNTHESIS_RESOURCE_INPUT_INVALID"
