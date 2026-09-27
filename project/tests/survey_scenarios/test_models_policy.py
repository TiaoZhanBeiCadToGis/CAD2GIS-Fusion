from __future__ import annotations

from pathlib import Path

import pytest

from scripts.freeze_design_input import BUSINESS_LAYERS

PROJECT_ROOT = Path(__file__).parents[2]


def _policy_text(**overrides: str) -> str:
    values = {
        "schema_version": "1.0",
        "policy_version": "1.0.0",
        "scenario_id": "task1-jad-marjane-minimal",
        "profile_id": "task1_jad_marjane",
        "random_seed": "0",
    }
    values.update(overrides)
    layers = "\n".join(f"  - {layer}" for layer in BUSINESS_LAYERS)
    counts = "\n".join(f"  {layer}: {1 if layer in {'SITE', 'IMB'} else 0}" for layer in BUSINESS_LAYERS)
    full_counts = "\n".join(f"  {layer}: {index + 1}" for index, layer in enumerate(BUSINESS_LAYERS))
    actions = "\n".join(
        f"  {layer}: {'COPY_SURVEY' if layer in {'SITE', 'IMB'} else 'EMPTY_SURVEY_SCHEMA'}"
        for layer in BUSINESS_LAYERS
    )
    return f"""
schema_version: {values['schema_version']}
policy_version: {values['policy_version']}
scenario_id: {values['scenario_id']}
profile_id: {values['profile_id']}
business_layers:
{layers}
random_seed: {values['random_seed']}
expected_survey_counts:
{counts}
expected_full_counts:
{full_counts}
layer_actions:
{actions}
field_rules:
  IMB.BPE_CODE:
    action: MASK_NULL
    status: UNRESOLVED
    reason: design-result leakage
demand_rule:
  residential_field: NB_LOC_RES
  business_field: NB_LOC_PRO
  total_field: NB_LOC_TOT
  expected_residential: 982
  expected_business: 36
  expected_total: 1018
capacity_rules:
  - layer: BOITE
    capacity_field: CAPACITE
    allocation_fields: [NB_FIBRE]
""".lstrip()


def _write_policy(tmp_path: Path, text: str | None = None) -> Path:
    path = tmp_path / "policy.yaml"
    path.write_text(text or _policy_text(), encoding="utf-8")
    return path


def _load_api():
    from cad2gis.survey_scenarios import (
        FieldAction,
        LayerAction,
        load_survey_scenario_policy,
    )

    return FieldAction, LayerAction, load_survey_scenario_policy


def test_policy_loads_strict_task1_contract(tmp_path: Path) -> None:
    FieldAction, LayerAction, load_policy = _load_api()
    policy = load_policy(_write_policy(tmp_path))

    assert policy.business_layers == BUSINESS_LAYERS
    assert policy.layer_actions["SITE"] is LayerAction.COPY_SURVEY
    assert policy.layer_actions["IMB"] is LayerAction.COPY_SURVEY
    assert policy.field_rules["IMB.BPE_CODE"].action is FieldAction.MASK_NULL
    assert policy.demand_rule.total_field == "NB_LOC_TOT"
    assert policy.random_seed == 0


@pytest.mark.parametrize(
    ("text", "expected_code"),
    [
        (_policy_text() + "unexpected: true\n", "POLICY_UNKNOWN_KEY"),
        (_policy_text().replace("  - ZNRO\n", "  - NOT_A_LAYER\n"), "POLICY_LAYER_SET_INVALID"),
        (_policy_text().replace("status: UNRESOLVED", "status: GUESSED"), "POLICY_VALUE_INVALID"),
        (_policy_text() + "scenario_id: duplicate\n", "POLICY_DUPLICATE_KEY"),
        (_policy_text(random_seed="'0'"), "POLICY_SEED_INVALID"),
    ],
)
def test_policy_rejects_invalid_contract(
    tmp_path: Path, text: str, expected_code: str
) -> None:
    from cad2gis.survey_scenarios import ScenarioError, load_survey_scenario_policy

    with pytest.raises(ScenarioError) as exc_info:
        load_survey_scenario_policy(_write_policy(tmp_path, text))

    assert exc_info.value.code == expected_code
    assert isinstance(exc_info.value.context, dict)


def test_fact_status_values_are_exact() -> None:
    from cad2gis.survey_scenarios import FactStatus

    assert {item.value for item in FactStatus} == {
        "SOURCE",
        "HUMAN_CONFIRMED",
        "DERIVED",
        "SYNTHETIC",
        "UNRESOLVED",
    }


def test_repository_task1_policy_matches_observed_pair() -> None:
    from cad2gis.survey_scenarios import FieldAction, load_survey_scenario_policy

    policy = load_survey_scenario_policy(
        PROJECT_ROOT / "config/survey_scenarios/task1_jad_marjane_minimal.yaml"
    )

    assert dict(policy.expected_survey_counts) == {
        "SITE": 1,
        "IMB": 51,
        "BOITE": 0,
        "PTECH": 0,
        "CABLE": 0,
        "INFRASTRUCTURE": 0,
        "ZPM": 0,
        "ZNRO": 0,
    }
    assert dict(policy.expected_full_counts) == {
        "SITE": 3,
        "IMB": 51,
        "BOITE": 118,
        "PTECH": 141,
        "CABLE": 120,
        "INFRASTRUCTURE": 193,
        "ZPM": 2,
        "ZNRO": 1,
    }
    assert policy.field_rules["IMB.BPE_CODE"].action is FieldAction.MASK_NULL
