from __future__ import annotations

from dataclasses import replace
from types import MappingProxyType

import pytest

from cad2gis.survey_scenarios import ScenarioError, project_source_pair
from cad2gis.survey_scenarios.sources import load_source_pair


@pytest.fixture
def projected(source_pair, policy):
    return project_source_pair(load_source_pair(source_pair.survey, source_pair.full, policy), policy)


def _with_public_layer(projected, layer: str, frame):
    layers = dict(projected.public_layers)
    layers[layer] = frame
    return replace(projected, public_layers=MappingProxyType(layers))


def _error_codes(report) -> set[str]:
    return {issue.code for issue in report.errors}


def test_valid_baseline_passes_demand_and_leakage_checks(projected, policy) -> None:
    from cad2gis.survey_scenarios import validate_projected_scenario

    report = validate_projected_scenario(projected, policy)

    assert report.ok is True
    assert report.demand_totals == {"residential": 3, "business": 1, "total": 4}
    assert report.masked_fields == ["IMB.BPE_CODE"]
    assert report.errors == []


def test_row_level_demand_imbalance_is_reported(projected, policy) -> None:
    from cad2gis.survey_scenarios import validate_projected_scenario

    frame = projected.public_layers["IMB"].copy()
    frame.loc[0, "NB_LOC_TOT"] = 99
    report = validate_projected_scenario(_with_public_layer(projected, "IMB", frame), policy)
    assert "DEMAND_BALANCE_FAILED" in _error_codes(report)


@pytest.mark.parametrize("value", [-1, 1.5])
def test_invalid_demand_values_are_reported(projected, policy, value) -> None:
    from cad2gis.survey_scenarios import validate_projected_scenario

    frame = projected.public_layers["IMB"].copy()
    if isinstance(value, float):
        frame["NB_LOC_RES"] = frame["NB_LOC_RES"].astype(float)
    frame.loc[0, "NB_LOC_RES"] = value
    report = validate_projected_scenario(_with_public_layer(projected, "IMB", frame), policy)
    assert "DEMAND_VALUE_INVALID" in _error_codes(report)


def test_duplicate_public_code_is_reported(projected, policy) -> None:
    from cad2gis.survey_scenarios import validate_projected_scenario

    frame = projected.public_layers["IMB"].copy()
    frame.loc[1, "CODE"] = frame.loc[0, "CODE"]
    report = validate_projected_scenario(_with_public_layer(projected, "IMB", frame), policy)
    assert "PUBLIC_CODE_DUPLICATE" in _error_codes(report)


def test_non_null_masked_field_is_reported(projected, policy) -> None:
    from cad2gis.survey_scenarios import validate_projected_scenario

    frame = projected.public_layers["IMB"].copy()
    frame.loc[0, "BPE_CODE"] = "BPE-LEAK"
    report = validate_projected_scenario(_with_public_layer(projected, "IMB", frame), policy)
    assert "DESIGN_LEAKAGE_DETECTED" in _error_codes(report)


def test_changed_public_crs_is_reported(projected, policy) -> None:
    from cad2gis.survey_scenarios import validate_projected_scenario

    changed = projected.public_layers["IMB"].to_crs("EPSG:3857")
    report = validate_projected_scenario(_with_public_layer(projected, "IMB", changed), policy)
    assert "PUBLIC_CRS_CHANGED" in _error_codes(report)


def test_missing_evidence_is_reported(projected, policy) -> None:
    from cad2gis.survey_scenarios import validate_projected_scenario

    evidence = tuple(
        item
        for item in projected.evidence
        if not (
            item.visibility == "PUBLIC"
            and item.layer == "IMB"
            and item.object_code == "IMB-1"
            and item.field == "NB_LOC_RES"
        )
    )
    report = validate_projected_scenario(replace(projected, evidence=evidence), policy)
    assert "PUBLIC_EVIDENCE_MISSING" in _error_codes(report)


def test_missing_public_layer_is_reported_and_require_raises(projected, policy) -> None:
    from cad2gis.survey_scenarios import require_valid_scenario, validate_projected_scenario

    layers = dict(projected.public_layers)
    layers.pop("ZNRO")
    changed = replace(projected, public_layers=MappingProxyType(layers))

    report = validate_projected_scenario(changed, policy)
    assert "PUBLIC_LAYER_SET_INVALID" in _error_codes(report)
    with pytest.raises(ScenarioError) as exc_info:
        require_valid_scenario(changed, policy)
    assert exc_info.value.code == "SCENARIO_VALIDATION_FAILED"
    assert exc_info.value.context["issues"]


def _synthetic_validation_fixture():
    import geopandas as gpd
    from shapely.geometry import Point

    from cad2gis.survey_scenarios import (
        DegradationRule,
        DemandSynthesisRule,
        EvidenceRecord,
        FactStatus,
        PremiseModel,
        ProjectedSurveyScenario,
        PublicLayerAction,
        ResourceSynthesisRule,
        ScenarioVariant,
        SurveySynthesisPolicy,
        SynthesisOutputRule,
        apply_controlled_degradation,
    )
    from scripts.freeze_design_input import BUSINESS_LAYERS

    layers = {
        layer: gpd.GeoDataFrame({"CODE": []}, geometry=gpd.GeoSeries([], crs="EPSG:4326"), crs="EPSG:4326")
        for layer in BUSINESS_LAYERS
    }
    layers["IMB"] = gpd.GeoDataFrame(
        {
            "CODE": ["IMB-1", "IMB-2", "IMB-3", "IMB-4"],
            "TYPE_CLIENT": ["RESIDENTIEL"] * 4,
            "QUARTIER": ["Q1", "Q2", "Q3", "Q4"],
            "NB_LOC_RES": [1] * 4,
            "NB_LOC_PRO": [0] * 4,
            "NB_LOC_TOT": [1] * 4,
            "BPE_CODE": [None] * 4,
        },
        geometry=[Point(120 + index * 0.001, 0.5) for index in range(4)],
        crs="EPSG:4326",
    )
    actions = {layer: PublicLayerAction.EMPTY_SCHEMA for layer in BUSINESS_LAYERS}
    actions["IMB"] = PublicLayerAction.COPY_SOURCE
    synthesis_policy = SurveySynthesisPolicy(
        "1.0", "1.0.0", "validation", "homepass", ScenarioVariant.CONFLICT,
        PremiseModel.HOMEPASS_FAT, 4, MappingProxyType({layer: len(frame) for layer, frame in layers.items()}),
        MappingProxyType(actions), ("IMB.BPE_CODE",),
        DemandSynthesisRule("PRESERVE_HOMEPASS", (), 0, 1, "AERIEN"),
        ResourceSynthesisRule("SOURCE_STATUS_FILTER", ("DEPLOYE",), 0, 0.0),
        DegradationRule(("IMB.QUARTIER",), 0.25, 0.50, 3.0, ("IMB.TYPE_CLIENT",)),
        SynthesisOutputRule("Validation"),
    )
    transformed, transformation_evidence, transformations = apply_controlled_degradation(layers, synthesis_policy)
    evidence = list(transformation_evidence)
    synthetic_keys = {(item.layer, item.object_code, item.field) for item in evidence}
    for layer, frame in transformed.items():
        for index, row in frame.iterrows():
            code = str(row.get("CODE") or index)
            for field, value in row.items():
                if value is not None and (layer, code, str(field)) not in synthetic_keys:
                    evidence.append(EvidenceRecord(layer, code, str(field), FactStatus.SOURCE, "fixture", "COPY", "PUBLIC"))
    scenario = ProjectedSurveyScenario(
        "validation", "homepass", 4, MappingProxyType(transformed), MappingProxyType(layers),
        tuple(evidence), (), ("IMB.BPE_CODE",), MappingProxyType({"fixture": "A" * 64}), "B" * 64,
        transformations,
    )
    return scenario, synthesis_policy


def test_synthesis_validation_rejects_demand_mutation() -> None:
    from cad2gis.survey_scenarios import validate_synthesized_scenario

    scenario, synthesis_policy = _synthetic_validation_fixture()
    frame = scenario.public_layers["IMB"].copy()
    frame.loc[0, "NB_LOC_TOT"] = 9
    changed = _with_public_layer(scenario, "IMB", frame)

    assert "DEMAND_BALANCE_FAILED" in _error_codes(validate_synthesized_scenario(changed, synthesis_policy))


def test_synthesis_validation_rejects_excessive_recorded_shift() -> None:
    from cad2gis.survey_scenarios import TransformationRecord, validate_synthesized_scenario

    scenario, synthesis_policy = _synthetic_validation_fixture()
    records = list(scenario.transformations)
    position = next(index for index, record in enumerate(records) if record.operation == "SHIFT_GEOMETRY")
    record = records[position]
    params = dict(record.parameters)
    params["distance_m"] = 99.0
    records[position] = TransformationRecord(record.layer, record.object_code, record.operation, record.rule_id, tuple(sorted(params.items())))

    report = validate_synthesized_scenario(replace(scenario, transformations=tuple(records)), synthesis_policy)
    assert "DEGRADATION_SHIFT_EXCEEDED" in _error_codes(report)


def test_synthesis_validation_requires_synthetic_shift_evidence() -> None:
    from cad2gis.survey_scenarios import FactStatus, validate_synthesized_scenario

    scenario, synthesis_policy = _synthetic_validation_fixture()
    shifted_code = next(record.object_code for record in scenario.transformations if record.operation == "SHIFT_GEOMETRY")
    evidence = tuple(
        item for item in scenario.evidence
        if not (
            item.layer == "IMB" and item.object_code == shifted_code and item.field == "geometry"
            and item.status is FactStatus.SYNTHETIC
        )
    )

    report = validate_synthesized_scenario(replace(scenario, evidence=evidence), synthesis_policy)
    assert "SYNTHETIC_EVIDENCE_MISSING" in _error_codes(report)
