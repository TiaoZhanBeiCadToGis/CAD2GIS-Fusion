"""Explicit incremental review contracts keep older consumers unchanged."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]


def api():
    assert importlib.util.find_spec("cad2gis.commands.v1_9"), "wire1.9 missing"
    from cad2gis.commands import v1_9

    return v1_9


def stage(**changes):
    return {
        "generation_execution_id": uuid4(), "candidate_uuid": uuid4(),
        "stage_run_id": "SR-" + "1" * 20, "decision": "REJECT",
        "reason": "Explicit stage review", "apply_to_all_occurrences": True,
        **changes,
    }


def test_new_commands_are_negotiated_and_writes_remain_unavailable_to_agent():
    rows = {x.command_id: x for x in api().descriptors()}
    for key in ("review.apply_stage_decision", "review.unlock_persisted", "design.regenerate_affected"):
        assert rows[key].contract_version == "1.9"
        assert rows[key].risk == "WRITE" and rows[key].agent_exposure == "NONE"
    assert rows["design.read_generation"].risk == "READ"
    assert rows["design.read_generation"].agent_exposure == "READ"


@pytest.mark.parametrize("changes", [
    {"decision": "NEEDS_INFORMATION"},
    {"decision": "NEEDS_INFORMATION", "missing_information": ["Capacity"]},
    {"responsible_role": "ENGINEER"},
    {"missing_information": ["Capacity"]},
    {"apply_to_all_occurrences": False},
    {"apply_to_all_occurrences": 1},
    {"stage_run_id": "arbitrary"},
    {"decision": "REJECT", "resolution_evidence_uuids": [uuid4()]},
])
def test_stage_intents_cannot_silently_ignore_information_or_shared_scope(changes):
    model = api().StageReviewParameters
    with pytest.raises(ValidationError):
        model.model_validate(stage(**changes))


def test_information_intent_keeps_facts_and_responsible_role():
    value = api().StageReviewParameters.model_validate(stage(
        decision="NEEDS_INFORMATION", missing_information=["Confirmed remaining duct capacity"],
        responsible_role="SITE_ENGINEER",
    ))
    assert value.missing_information == ["Confirmed remaining duct capacity"]
    assert value.responsible_role == "SITE_ENGINEER"


@pytest.mark.parametrize("changes", [
    {"changed_stages": ["CARRIER_ROUTING", "CARRIER_ROUTING"]},
    {"changed_stages": ["FIBRE_DRAFT"]},
    {"changed_stages": []},
    {"output_name": "../outside"},
])
def test_partial_generation_declares_supported_unique_stages_and_safe_output(changes):
    model = api().AffectedRegenerationParameters
    with pytest.raises(ValidationError):
        model.model_validate({
            "base_execution_id": uuid4(), "changed_stages": ["CARRIER_ROUTING"],
            "output_name": "next_copy", "reason": "partial regeneration", **changes,
        })


@pytest.mark.parametrize("limit", [0, 101, True])
def test_generated_candidate_reads_are_bounded(limit):
    model = api().GenerationReadParameters
    with pytest.raises(ValidationError):
        model(generation_execution_id=uuid4(), limit=limit)


def test_unlock_requires_exact_source_proof_and_keeps_separate_working_lock_proof():
    model = api().PersistedUnlockParameters
    with pytest.raises(ValidationError):
        model(candidate_uuid=uuid4(), reason="release")
    value = model(candidate_uuid=uuid4(), lock_digest="1" * 64,
                  working_lock_digest="2" * 64, reason="original owner releases both")
    assert value.lock_digest == "1" * 64
    assert value.working_lock_digest == "2" * 64


def test_assets_match_saved_portable_schemas():
    assert importlib.util.find_spec("cad2gis.commands.assets_v1_9"), "1.9 assets missing"
    from cad2gis.commands.assets_v1_9 import schema_assets

    for relative, expected in schema_assets().items():
        assert json.loads((ROOT / relative).read_text(encoding="utf-8")) == expected


def test_incremental_gate_validates_actual_goldens_without_runtime_algorithms():
    gate = ROOT / "scripts/check_g1_incremental_contracts.py"
    assert gate.is_file(), "incremental gate missing"
    result = subprocess.run([sys.executable, str(gate)], cwd=ROOT, capture_output=True,
                            text=True, encoding="utf-8", timeout=30, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "G1 INCREMENTAL PASS:1.9" in result.stdout


@pytest.mark.parametrize('changes', [
    {'generation_execution_id': uuid4()},
    {'generation_execution_id': uuid4(), 'apply_to_all_occurrences': 1},
    {'generation_execution_id': uuid4(), 'apply_to_all_occurrences': False},
    {'generation_execution_id': uuid4(), 'apply_to_all_occurrences': True, 'working_lock_digest': '2' * 64},
    {'apply_to_all_occurrences': True},
])
def test_generated_stage_release_does_not_mix_native_or_implicit_scope(changes):
    with pytest.raises(ValidationError):
        api().PersistedUnlockParameters.model_validate({
            'candidate_uuid': uuid4(), 'lock_digest': '1' * 64, 'reason': 'Exact scope', **changes,
        })


def test_generated_stage_release_accepts_explicit_all_occurrences_proof():
    value = api().PersistedUnlockParameters.model_validate({
        'candidate_uuid': uuid4(), 'generation_execution_id': uuid4(),
        'lock_digest': '1' * 64, 'apply_to_all_occurrences': True, 'reason': 'Exact shared release',
    })
    assert value.apply_to_all_occurrences is True
