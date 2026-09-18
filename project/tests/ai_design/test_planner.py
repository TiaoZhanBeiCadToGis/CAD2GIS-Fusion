from __future__ import annotations

from dataclasses import dataclass
import json

import pytest

from cad2gis.ai_design.planner import AiPlanner, AiPlanningError
from cad2gis import local_models


@dataclass(frozen=True)
class _Call:
    model: str
    system: str
    prompt: str
    schema: dict
    temperature: int | float


class RecordingModelClient:
    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.calls: list[_Call] = []

    def chat_json(self, model, system, prompt, *, schema, options, telemetry, timeout):
        self.calls.append(_Call(model, system, prompt, schema, options["temperature"]))
        telemetry.append({"eval_count": 32, "done_reason": "stop"})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def planner_config() -> dict:
    return {
        "model": "qwen3:4b",
        "model_digest": "fixture-model-digest",
        "knowledge_index_digest": "fixture-index-digest",
        "prompt_version": "ai-design-test-v1",
        "temperature": 0,
        "seed": 42,
        "num_predict": 1024,
        "num_ctx": 8192,
        "timeout_seconds": 30,
        "max_alternatives": 3,
        "max_revisions": 2,
    }


def valid_model_response(packet, valid_intent) -> str:
    return json.dumps({"alternatives": [valid_intent(packet)]})


def hard_failure() -> dict:
    return {
        "round": 1,
        "hard_failures": [{"code": "ROUTE_NOT_REACHABLE", "refs": ["IMB:1"]}],
        "unverifiable": [],
    }


def test_planner_uses_qwen3_4b_and_records_actual_call(packet, valid_intent) -> None:
    client = RecordingModelClient([valid_model_response(packet, valid_intent)])
    run = AiPlanner(client, planner_config()).plan(packet)

    assert client.calls[0].model == "qwen3:4b"
    assert client.calls[0].temperature == 0
    assert run.actual_model_inference is True
    assert run.model_digest == "fixture-model-digest"
    assert len(run.intents) == 1
    assert run.status == "PLANNED"
    assert json.loads(client.calls[0].prompt)["evidence_packet"]["packet_id"] == packet.packet_id


def test_planner_stops_after_two_constraint_revisions(packet, valid_intent) -> None:
    response = valid_model_response(packet, valid_intent)
    client = RecordingModelClient([response, response, response])
    planner = AiPlanner(client, planner_config())
    run = planner.plan(packet)
    run = planner.revise(run, hard_failure())
    run = planner.revise(run, hard_failure())

    with pytest.raises(AiPlanningError, match="AI_REVISION_LIMIT"):
        planner.revise(run, hard_failure())
    assert run.revision_count == 2
    assert len(client.calls) == 3


def test_guardrail_failure_gets_one_bounded_correction(packet, valid_intent) -> None:
    invalid = valid_intent(packet)
    invalid["anchor_refs"] = ["BOITE:MADE-UP"]
    client = RecordingModelClient([
        json.dumps({"alternatives": [invalid]}),
        valid_model_response(packet, valid_intent),
    ])

    run = AiPlanner(client, planner_config()).plan(packet)

    assert run.status == "PLANNED"
    assert run.revision_count == 1
    assert any("AI_REFERENCE_INVALID" in item for item in run.guardrail_errors)
    assert len(run.response_digests) == 2


def test_repeated_invalid_output_is_explicit_failure(packet, valid_intent) -> None:
    invalid = valid_intent(packet)
    invalid["proposed_actions"][0]["coordinates"] = [[0, 0], [5, 0]]
    response = json.dumps({"alternatives": [invalid]})

    run = AiPlanner(RecordingModelClient([response, response]), planner_config()).plan(packet)

    assert run.status == "FAILED"
    assert run.actual_model_inference is True
    assert run.intents == ()
    assert run.revision_count == 1
    assert any("AI_GEOMETRY_FORBIDDEN" in item for item in run.guardrail_errors)


def test_model_error_never_becomes_a_deterministic_ai_plan(packet) -> None:
    run = AiPlanner(
        RecordingModelClient([TimeoutError("fixture timeout")]), planner_config()
    ).plan(packet)

    assert run.status == "FAILED"
    assert run.actual_model_inference is False
    assert run.intents == ()
    assert run.guardrail_errors == ("AI_MODEL_ERROR:TimeoutError",)


def test_local_model_accepts_only_deterministic_tested_options(monkeypatch) -> None:
    captured = {}

    def request(path, payload, **kwargs):
        captured.update(payload)
        return {"message": {"content": '{"ready":true}'}, "done_reason": "stop"}

    monkeypatch.setattr(local_models, "request_json", request)
    result = local_models.chat_json(
        "qwen3:4b", "system", "prompt",
        options={"temperature": 0, "seed": 7, "num_predict": 1024, "num_ctx": 8192},
    )

    assert json.loads(result) == {"ready": True}
    assert captured["options"] == {
        "temperature": 0, "seed": 7, "num_predict": 1024, "num_ctx": 8192,
    }
    with pytest.raises(ValueError, match="温度必须为 0"):
        local_models.chat_json("qwen3:4b", "system", "prompt", options={"temperature": 0.2})
    with pytest.raises(ValueError, match="不支持"):
        local_models.chat_json("qwen3:4b", "system", "prompt", options={"remote_url": "x"})


def test_standard_retrieval_uses_configured_bounded_chunk_count(
    ai_workspace, standard_chunks, tmp_path, monkeypatch
) -> None:
    index = tmp_path / "knowledge.sqlite3"
    index.write_bytes(b"fixture")
    observed = {}

    def retrieve(_index, _query, **kwargs):
        observed.update(kwargs)
        return standard_chunks

    monkeypatch.setattr("cad2gis.knowledge.retriever.retrieve", retrieve)
    config = {
        **planner_config(),
        "knowledge_index_path": str(index),
        "enable_standard_references": True,
        "max_standard_chunks": 3,
    }
    planner = AiPlanner(RecordingModelClient([]), config)
    gap_id = ai_workspace._inventory.gaps[0].gap_id

    assert planner.standard_chunks_for(ai_workspace, [gap_id]) == standard_chunks
    assert observed["limit"] == 3
