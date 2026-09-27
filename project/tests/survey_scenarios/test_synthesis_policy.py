from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import yaml

from cad2gis.survey_scenarios import (
    PremiseModel,
    ScenarioError,
    ScenarioVariant,
    load_survey_synthesis_policy,
)
from scripts.freeze_design_input import BUSINESS_LAYERS


def _payload() -> dict[str, object]:
    counts = {layer: 0 for layer in BUSINESS_LAYERS}
    counts.update({"SITE": 1, "IMB": 17, "BOITE": 46, "CABLE": 25})
    return {
        "schema_version": "1.0",
        "policy_version": "1.0.0",
        "scenario_id": "morocco_aga_minimal_v1",
        "profile_id": "morocco_aga_building_access",
        "variant": "MINIMAL",
        "premise_model": "BUILDING_ACCESS",
        "random_seed": 17,
        "expected_full_counts": counts,
        "public_layer_actions": {
            layer: ("COPY_SOURCE" if layer in {"SITE", "IMB"} else "EMPTY_SCHEMA")
            for layer in BUSINESS_LAYERS
        },
        "masked_fields": ["IMB.BPE_CODE", "IMB.SERVICE_BOITE_SOURCE_HANDLE"],
        "demand": {
            "strategy": "BUILDING_TIERS",
            "residential_tiers": [12, 16, 20, 24],
            "commercial_every": 5,
            "floors_divisor": 4,
            "access_mode": "IMMEUBLE",
        },
        "resources": None,
        "degradation": None,
        "output": {"project_title": "Morocco AGA minimal survey"},
    }


def _write(tmp_path: Path, payload: dict[str, object]) -> Path:
    path = tmp_path / "policy.yaml"
    path.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def _assert_code(code: str, action) -> None:
    with pytest.raises(ScenarioError) as exc_info:
        action()
    assert exc_info.value.code == code


def test_loads_minimal_building_access_policy(tmp_path: Path) -> None:
    policy = load_survey_synthesis_policy(_write(tmp_path, _payload()))

    assert policy.variant is ScenarioVariant.MINIMAL
    assert policy.premise_model is PremiseModel.BUILDING_ACCESS
    assert policy.random_seed == 17
    assert policy.demand.strategy == "BUILDING_TIERS"
    assert policy.demand.residential_tiers == (12, 16, 20, 24)
    assert policy.demand.commercial_every == 5
    assert policy.resources is None
    assert policy.degradation is None
    assert policy.output.project_title == "Morocco AGA minimal survey"
    assert tuple(policy.public_layer_actions) == BUSINESS_LAYERS


def test_rejects_unknown_synthesis_key(tmp_path: Path) -> None:
    payload = _payload()
    payload["country"] = "Morocco"

    _assert_code(
        "SYNTHESIS_POLICY_UNKNOWN_KEY",
        lambda: load_survey_synthesis_policy(_write(tmp_path, payload)),
    )


def test_rejects_negative_shift_limit(tmp_path: Path) -> None:
    payload = _payload()
    payload["variant"] = "CONFLICT"
    payload["degradation"] = {
        "nullable_fields": ["IMB.QUARTIER"],
        "missing_fraction": 0.05,
        "shift_fraction": 0.02,
        "max_shift_m": -1.0,
        "conflict_fields": ["IMB.TYPE_CLIENT"],
    }

    _assert_code(
        "SYNTHESIS_POLICY_VALUE_INVALID",
        lambda: load_survey_synthesis_policy(_write(tmp_path, payload)),
    )


def test_reuse_requires_resource_rule(tmp_path: Path) -> None:
    payload = _payload()
    payload["variant"] = "REUSE"

    _assert_code(
        "SYNTHESIS_POLICY_RESOURCE_REQUIRED",
        lambda: load_survey_synthesis_policy(_write(tmp_path, payload)),
    )


def test_conflict_requires_degradation_rule(tmp_path: Path) -> None:
    payload = deepcopy(_payload())
    payload["variant"] = "CONFLICT"
    payload["resources"] = {
        "strategy": "PUBLIC_GEOMETRY_TRUNK",
        "accepted_statuses": [],
        "anchor_count": 4,
        "spacing_m": 100.0,
    }

    _assert_code(
        "SYNTHESIS_POLICY_DEGRADATION_REQUIRED",
        lambda: load_survey_synthesis_policy(_write(tmp_path, payload)),
    )
