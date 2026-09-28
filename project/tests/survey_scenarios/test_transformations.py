from __future__ import annotations

import math
from dataclasses import replace
from types import MappingProxyType

import geopandas as gpd
from shapely.geometry import Point

from cad2gis.survey_scenarios import (
    DegradationRule,
    DemandSynthesisRule,
    PremiseModel,
    PublicLayerAction,
    ResourceSynthesisRule,
    ScenarioVariant,
    SurveySynthesisPolicy,
    SynthesisOutputRule,
    apply_controlled_degradation,
)
from scripts.freeze_design_input import BUSINESS_LAYERS


def _layers() -> dict[str, gpd.GeoDataFrame]:
    empty = {
        layer: gpd.GeoDataFrame({"CODE": []}, geometry=gpd.GeoSeries([], crs="EPSG:4326"), crs="EPSG:4326")
        for layer in BUSINESS_LAYERS
    }
    empty["IMB"] = gpd.GeoDataFrame(
        {
            "CODE": [f"IMB-{index:03d}" for index in range(20)],
            "TYPE_CLIENT": ["RESIDENTIEL"] * 20,
            "QUARTIER": [f"Q-{index % 4}" for index in range(20)],
            "COMPLEMENT_NUM": [f"ENTRY-{index}" for index in range(20)],
            "NB_LOC_RES": [1] * 20,
            "NB_LOC_PRO": [0] * 20,
            "NB_LOC_TOT": [1] * 20,
            "BPE_CODE": [None] * 20,
        },
        geometry=[Point(120 + index * 0.0001, 0.5 + (index % 3) * 0.0001) for index in range(20)],
        crs="EPSG:4326",
    )
    return empty


def _policy(seed: int = 22) -> SurveySynthesisPolicy:
    actions = {layer: PublicLayerAction.EMPTY_SCHEMA for layer in BUSINESS_LAYERS}
    actions["IMB"] = PublicLayerAction.COPY_SOURCE
    return SurveySynthesisPolicy(
        schema_version="1.0",
        policy_version="1.0.0",
        scenario_id="controlled-conflict",
        profile_id="homepass",
        variant=ScenarioVariant.CONFLICT,
        premise_model=PremiseModel.HOMEPASS_FAT,
        random_seed=seed,
        expected_full_counts=MappingProxyType({layer: 0 for layer in BUSINESS_LAYERS}),
        public_layer_actions=MappingProxyType(actions),
        masked_fields=("IMB.BPE_CODE",),
        demand=DemandSynthesisRule("PRESERVE_HOMEPASS", (), 0, 1, "AERIEN"),
        resources=ResourceSynthesisRule("SOURCE_STATUS_FILTER", ("DEPLOYE",), 0, 0.0),
        degradation=DegradationRule(
            ("IMB.QUARTIER", "IMB.COMPLEMENT_NUM"),
            0.20,
            0.25,
            5.0,
            ("IMB.TYPE_CLIENT",),
        ),
        output=SynthesisOutputRule("Controlled conflict"),
    )


def _record_codes(records, operation: str) -> set[str]:
    return {record.object_code for record in records if record.operation == operation}


def test_degradation_is_deterministic_bounded_and_preserves_formal_facts() -> None:
    source = _layers()
    before_demand = source["IMB"][["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].copy()
    before_codes = source["IMB"]["CODE"].tolist()

    result, evidence, records = apply_controlled_degradation(source, _policy())

    assert int(result["IMB"]["QUARTIER"].isna().sum()) == math.ceil(20 * 0.20)
    assert int(result["IMB"]["COMPLEMENT_NUM"].isna().sum()) == math.ceil(20 * 0.20)
    assert len(_record_codes(records, "SHIFT_GEOMETRY")) == math.ceil(20 * 0.25)
    distances = [dict(record.parameters)["distance_m"] for record in records if record.operation == "SHIFT_GEOMETRY"]
    assert all(0 < float(distance) <= 5.0 for distance in distances)
    assert all(
        "original" not in dict(record.parameters)
        for record in records
        if record.operation == "MASK_OPTIONAL_FIELD"
    )
    assert all(
        "original_wkt" not in dict(record.parameters)
        for record in records
        if record.operation == "SHIFT_GEOMETRY"
    )
    assert result["IMB"][["NB_LOC_RES", "NB_LOC_PRO", "NB_LOC_TOT"]].equals(before_demand)
    assert result["IMB"]["CODE"].tolist() == before_codes
    conflicts = [record for record in records if record.operation == "ALTERNATE_VALUE_CONFLICT"]
    assert len(conflicts) == 1
    assert result["IMB"].set_index("CODE").loc[conflicts[0].object_code, "TYPE_CLIENT"] == "RESIDENTIEL"
    assert any(item.field == "geometry" for item in evidence)


def test_same_seed_repeats_and_different_seed_changes_selection() -> None:
    left, _, left_records = apply_controlled_degradation(_layers(), _policy(22))
    repeated, _, repeated_records = apply_controlled_degradation(_layers(), _policy(22))
    right, _, right_records = apply_controlled_degradation(_layers(), _policy(23))

    assert left["IMB"].drop(columns="geometry").equals(repeated["IMB"].drop(columns="geometry"))
    assert left["IMB"].geometry.to_wkb().tolist() == repeated["IMB"].geometry.to_wkb().tolist()
    assert left_records == repeated_records
    assert _record_codes(left_records, "SHIFT_GEOMETRY") != _record_codes(right_records, "SHIFT_GEOMETRY")
