from __future__ import annotations

from pathlib import Path
import pytest

from cad2gis.ai_design.models import AiPlanningRun
from cad2gis.ai_design.guardrails import validate_design_intent
from cad2gis.knowledge.models import StandardChunk, StandardDocument
from tests.test_design_api import design_api  # noqa: F401


def _chunk() -> StandardChunk:
    document = StandardDocument(
        document_id="fixture-standard",
        title="Fixture telecom standard",
        version="v1",
        source_path=Path("fixture.pdf"),
        sha256="C" * 64,
        profiles=("*",),
        review_status="REVIEWED_REFERENCE",
        object_types=("IMB", "BOITE", "CABLE"),
        rule_ids=("*",),
    )
    return StandardChunk.create(
        chunk_id="KCH-API-1",
        document=document,
        section="Connection",
        page_start=7,
        page_end=7,
        text="Synthetic evidence with no invented threshold.",
        extraction_status="EXTRACTED",
    )


class _ApiPlanner:
    def __init__(self, *args, **kwargs) -> None:
        self.standard_chunks = (_chunk(),)

    def standard_chunks_for(self, workspace, selected_gap_ids):
        return self.standard_chunks

    def plan(self, packet):
        target = next(ref for ref in packet.fact_refs if ref.startswith("IMB:"))
        anchor = next(ref for ref in packet.fact_refs if ref.startswith("BOITE:"))
        intent = validate_design_intent({
            "task_kind": "PREMISE_CONNECTION",
            "target_refs": [target],
            "anchor_refs": [anchor],
            "via_refs": [],
            "route_policy": "REUSE_FIRST",
            "proposed_actions": [{"action": "CONNECT_TO_ANCHOR", "source_ref": target}],
            "assumptions": [],
            "blocking_inputs": [],
            "standard_refs": [packet.standard_chunk_ids[0]],
            "evidence_refs": [packet.selected_gap_ids[0], target, anchor],
            "rationale": "Fixture plan uses only packet references.",
            "expected_benefits": ["Creates a reviewable candidate."],
            "risks": ["Human approval remains required."],
            "alternative_rank": 1,
        }, packet)
        return AiPlanningRun.create(
            status="PLANNED",
            actual_model_inference=True,
            model="qwen3:4b",
            model_digest="fixture-model-digest",
            knowledge_index_digest="fixture-index-digest",
            intents=(intent,),
            packet_id=packet.packet_id,
            prompt_version="fixture-api-v1",
        )

    def revise(self, run, feedback):
        return run

    def plan_with_feedback(self, packet, feedback):
        return self.plan(packet)


def test_ai_scenario_endpoint_reports_real_model_and_relative_artifacts(
    design_api, monkeypatch
):
    client, api, job_id = design_api
    summary = client.post(f"/jobs/{job_id}/design/analyze").json()
    gap_id = next(
        item["gap_id"] for item in summary["gaps"]
        if item["kind"] == "UNCONNECTED_PREMISE"
    )
    monkeypatch.setattr(api, "AiPlanner", _ApiPlanner)
    monkeypatch.setattr(api.local_model_runtime, "require_model", lambda model: {
        "models": [{"id": model, "installed": True, "digest": "fixture-model-digest"}]
    })

    response = client.post(
        f"/jobs/{job_id}/design/ai/scenarios",
        json={"selected_gap_ids": [gap_id], "model": "qwen3:4b"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["actual_model_inference"] is True
    assert body["model"] == "qwen3:4b"
    assert body["scenario_ids"]
    assert all(not Path(path).is_absolute() for path in body["artifacts"].values())

    restored = client.get(
        f"/jobs/{job_id}/design/ai/runs/{body['run_id']}"
    )
    assert restored.status_code == 200
    assert restored.json()["run_id"] == body["run_id"]
    assert restored.json()["artifacts"] == body["artifacts"]


def test_ai_endpoint_rejects_unknown_body_and_reports_missing_model(
    design_api, monkeypatch
):
    client, api, job_id = design_api
    summary = client.post(f"/jobs/{job_id}/design/analyze").json()
    gap_id = next(item["gap_id"] for item in summary["gaps"])

    unknown = client.post(
        f"/jobs/{job_id}/design/ai/scenarios",
        json={"selected_gap_ids": [gap_id], "model": "qwen3:4b", "path": "C:/secret"},
    )
    assert unknown.status_code == 400

    def unavailable(model):
        raise ValueError(f"模型 {model} 未安装。请先运行 ollama pull {model}")

    monkeypatch.setattr(api.local_model_runtime, "require_model", unavailable)
    response = client.post(
        f"/jobs/{job_id}/design/ai/scenarios",
        json={"selected_gap_ids": [gap_id], "model": "qwen3:4b"},
    )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "LOCAL_MODEL_UNAVAILABLE"


def test_ai_replan_accepts_only_refs_from_the_original_evidence(
    design_api, monkeypatch
):
    client, api, job_id = design_api
    summary = client.post(f"/jobs/{job_id}/design/analyze").json()
    gap_id = next(item["gap_id"] for item in summary["gaps"])
    monkeypatch.setattr(api, "AiPlanner", _ApiPlanner)
    monkeypatch.setattr(api.local_model_runtime, "require_model", lambda model: {
        "models": [{"id": model, "installed": True, "digest": "fixture-model-digest"}]
    })
    planned = client.post(
        f"/jobs/{job_id}/design/ai/scenarios",
        json={"selected_gap_ids": [gap_id], "model": "qwen3:4b"},
    ).json()
    refs = [item["object_ref"] for item in planned["evidence_packet"]["fact_objects"]]
    anchor = next(ref for ref in refs if ref.startswith("BOITE:"))

    invalid = client.post(
        f"/jobs/{job_id}/design/ai/runs/{planned['run_id']}/revise",
        json={
            "anchor_refs": ["BOITE:INVENTED"], "via_refs": [],
            "route_policy": "REUSE_FIRST", "actor": "TL", "reason": "fixture",
            "expected_revision": 0,
        },
    )
    assert invalid.status_code == 422

    revised = client.post(
        f"/jobs/{job_id}/design/ai/runs/{planned['run_id']}/revise",
        json={
            "anchor_refs": [anchor], "via_refs": [],
            "route_policy": "REUSE_FIRST", "actor": "TL", "reason": "fixture",
            "expected_revision": 0,
        },
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["user_adjustment"]["revision"] == 1


@pytest.mark.parametrize('online', [True, False])
def test_revision_preserves_transport_provenance_after_switching_connection(
    design_api, monkeypatch, online
):
    from cad2gis import managed_agent
    client, api, job_id = design_api
    monkeypatch.setattr(managed_agent, '_connections', {})
    seen = []

    class ConfiguredPlanner(_ApiPlanner):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.config = kwargs['config']
            seen.append((self.config['model'], 'model_client' in kwargs))

        def plan(self, packet):
            base = super().plan(packet)
            return AiPlanningRun.create(
                status=base.status, actual_model_inference=True,
                model=self.config['model'], model_digest=self.config['model_digest'],
                knowledge_index_digest=base.knowledge_index_digest, intents=base.intents,
                packet_id=packet.packet_id, prompt_version=getattr(self, 'prompt_version', base.prompt_version),
            )

    monkeypatch.setattr(api, 'AiPlanner', ConfiguredPlanner)
    monkeypatch.setattr(api.local_model_runtime, 'require_model', lambda model: {
        'models': [{'id': model, 'installed': True, 'digest': 'local-digest'}]
    })
    first = managed_agent.register_connection('https://a.example/v1', 'secret', 'model-a')
    headers = {'X-Agent-Connection': first['connection_ref']}
    summary = client.post(f'/jobs/{job_id}/design/analyze').json()
    planned_response = client.post(f'/jobs/{job_id}/design/ai/scenarios', headers=headers, json={
        'selected_gap_ids': [summary['gaps'][0]['gap_id']],
        'model': 'server' if online else 'local-model',
    })
    assert planned_response.status_code == 200, planned_response.text
    planned = planned_response.json()
    # Give the online service the same name as the prior local run to catch name-only routing.
    current = 'model-b' if online else 'local-model'
    second = client.post('/agent/connections', headers=headers, json={
        'base_url': 'https://b.example/v1', 'api_key': 'secret', 'model': current,
    }).json()
    anchor = next(item['object_ref'] for item in planned['evidence_packet']['fact_objects']
                  if item['object_ref'].startswith('BOITE:'))
    revised = client.post(f"/jobs/{job_id}/design/ai/runs/{planned['run_id']}/revise",
        headers={'X-Agent-Connection': second['connection_ref']}, json={
            'anchor_refs': [anchor], 'via_refs': [], 'route_policy': 'REUSE_FIRST',
            'actor': 'TL', 'reason': 'Switch connection and revise', 'expected_revision': 0,
        })
    assert revised.status_code == 200, revised.text
    assert seen[-1] == (current, online)
    assert revised.json()['model'] == current
    assert revised.json()['model_digest'].startswith('service:') is online
