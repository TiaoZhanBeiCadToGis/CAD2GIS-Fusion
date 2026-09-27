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
