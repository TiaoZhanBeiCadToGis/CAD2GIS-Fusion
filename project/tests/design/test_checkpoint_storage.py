"""A restarted process reuses validated real stage payloads, never pickles."""

import importlib.util
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta

import pytest

from cad2gis.design.staged_generation import generate_staged
from cad2gis.design.stages import StageContractError
from cad2gis.scene.models import fingerprint
from tests.design.test_staged_generation import request


def api():
    assert importlib.util.find_spec("cad2gis.design.checkpoint_storage"), (
        "durable typed staged checkpoint missing"
    )
    from cad2gis.design import checkpoint_storage

    return checkpoint_storage


@pytest.fixture(scope="module")
def checkpoint():
    return generate_staged(request())


def test_real_checkpoint_roundtrip_runs_only_requested_downstream(checkpoint):
    storage = api()
    encoded = storage.checkpoint_to_record(checkpoint)
    restored = storage.checkpoint_from_record(encoded, config_root=request().config_root)
    restored.verify()
    assert restored.content_digest == checkpoint.content_digest
    updated = generate_staged(
        replace(request(), generated_at=request().generated_at + timedelta(minutes=1)),
        previous=restored, changed_stages=["CARRIER_ROUTING"],
    )
    assert updated.executed_stages == ("CARRIER_ROUTING", "CABLE_CAPACITY", "FINAL_REVIEW")
    assert updated.result.native_result.common_stage_runs == checkpoint.result.native_result.common_stage_runs
    assert updated.nodes["pbo"].stage_run.generated_at == checkpoint.nodes["pbo"].stage_run.generated_at


def test_reopened_checkpoint_is_detached_from_original_frames_and_candidates(checkpoint):
    storage = api()
    encoded = storage.checkpoint_to_record(checkpoint)
    restored = storage.checkpoint_from_record(encoded, config_root=request().config_root)
    restored.result.request.scenario.public_layers["IMB"].loc[0, "CODE"] = "TAMPERED"
    checkpoint.verify()
    with pytest.raises(StageContractError):
        restored.verify()


def test_unknown_type_cannot_request_arbitrary_python_import(checkpoint):
    storage = api()
    encoded = deepcopy(storage.checkpoint_to_record(checkpoint))
    encoded["payload"]["type"] = "os:system"
    encoded["payload_digest"] = fingerprint(encoded["payload"])
    with pytest.raises(StageContractError) as error:
        storage.checkpoint_from_record(encoded, config_root=request().config_root)
    assert error.value.code == "STAGED_CHECKPOINT_TYPE_UNSUPPORTED"


def test_rehashed_codec_record_cannot_hide_changed_checkpoint_basis(checkpoint):
    storage = api()
    encoded = deepcopy(storage.checkpoint_to_record(checkpoint))
    encoded["payload"]["fields"]["content_digest"] = "0" * 64
    encoded["payload_digest"] = fingerprint(encoded["payload"])
    with pytest.raises(StageContractError):
        storage.checkpoint_from_record(encoded, config_root=request().config_root)


def test_registered_config_root_is_required_before_executable_cache_reuse(checkpoint, tmp_path):
    storage = api()
    with pytest.raises(StageContractError) as error:
        storage.checkpoint_from_record(storage.checkpoint_to_record(checkpoint), config_root=tmp_path)
    assert error.value.code == "STAGED_CHECKPOINT_CONFIG_SCOPE_CONFLICT"


def test_file_roundtrip_preserves_exact_digest_and_refuses_overwrite(checkpoint, tmp_path):
    storage = api()
    target = tmp_path / "checkpoint.json"
    storage.write_checkpoint(target, checkpoint)
    original = target.read_bytes()
    loaded = storage.read_checkpoint(target, expected_digest=checkpoint.content_digest,
                                     config_root=request().config_root)
    assert loaded.content_digest == checkpoint.content_digest
    storage.write_checkpoint(target, checkpoint)
    assert target.read_bytes() == original
    changed = generate_staged(
        replace(request(), generated_at=request().generated_at + timedelta(minutes=1)),
        previous=checkpoint,
    )
    with pytest.raises(StageContractError) as error:
        storage.write_checkpoint(target, changed)
    assert error.value.code == "STAGED_CHECKPOINT_DESTINATION_CONFLICT"
    assert target.read_bytes() == original


def test_reader_rejects_duplicate_json_keys(checkpoint, tmp_path):
    storage = api()
    target = tmp_path / "checkpoint.json"
    target.write_text('{"schema_version":"1.0","schema_version":"1.0"}', encoding="utf-8")
    with pytest.raises(StageContractError) as error:
        storage.read_checkpoint(target, expected_digest=checkpoint.content_digest,
                                config_root=request().config_root)
    assert error.value.code == "STAGED_CHECKPOINT_INVALID"


def test_reader_enforces_limit_before_json_decode(checkpoint, tmp_path, monkeypatch):
    storage = api()
    monkeypatch.setattr(storage, "MAX_CHECKPOINT_BYTES", 128)
    target = tmp_path / "checkpoint.json"
    target.write_bytes(b" " * 129)
    with pytest.raises(StageContractError) as error:
        storage.read_checkpoint(target, expected_digest=checkpoint.content_digest,
                                config_root=request().config_root)
    assert error.value.code == "STAGED_CHECKPOINT_SIZE_LIMIT"


def test_wrong_expected_digest_refuses_otherwise_valid_cache(checkpoint, tmp_path):
    storage = api()
    target = tmp_path / "checkpoint.json"
    storage.write_checkpoint(target, checkpoint)
    with pytest.raises(StageContractError) as error:
        storage.read_checkpoint(target, expected_digest="0" * 64,
                                config_root=request().config_root)
    assert error.value.code == "STAGED_CHECKPOINT_DIGEST_MISMATCH"


@pytest.mark.parametrize('kind', ['geometry', 'frame'])
def test_invalid_library_payload_is_a_typed_checkpoint_error(checkpoint, kind):
    storage = api()
    encoded = deepcopy(storage.checkpoint_to_record(checkpoint))
    def find(value):
        if isinstance(value, dict):
            if value.get('kind') == kind:
                return value
            for child in value.values():
                found = find(child)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = find(child)
                if found is not None:
                    return found
        return None
    payload = find(encoded['payload'])
    assert payload is not None
    if kind == 'geometry':
        payload['wkb'] = '00'
    else:
        payload['crs'] = 'INVALID:CRS'
    encoded['payload_digest'] = fingerprint(encoded['payload'])
    with pytest.raises(StageContractError) as error:
        storage.checkpoint_from_record(encoded, config_root=request().config_root)
    assert error.value.code == 'STAGED_CHECKPOINT_INVALID'


@pytest.mark.parametrize('decision', ['ACCEPT', 'REJECT', 'LOCK', 'NEEDS_INFORMATION'])
def test_typed_checkpoint_keeps_every_stage_decision_enum(checkpoint, decision):
    from cad2gis.design.staged_generation import with_stage_decisions
    from cad2gis.design.stages import StageDecision
    storage = api()
    run = next(x for x in checkpoint.result.native_result.common_stage_runs if x.candidate_ids)
    intent = StageDecision(run.stage_run_id, run.candidate_ids[0], decision, 'owner',
                           'Persist original decision', checkpoint.result.request.generated_at)
    reviewed = with_stage_decisions(checkpoint, decisions=[intent])
    restored = storage.checkpoint_from_record(storage.checkpoint_to_record(reviewed), config_root=request().config_root)
    assert restored.decisions == (intent,)
    assert restored.content_digest == reviewed.content_digest
