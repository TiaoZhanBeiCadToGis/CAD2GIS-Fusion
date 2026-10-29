from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import yaml
import pytest

from cad2gis.ai_design.guardrails import validate_design_intent
from cad2gis.ai_design.models import AiPlanningRun
from cad2gis.design.workspace import DesignWorkspace
from tests.design.test_network_graph import routing_profile, supported_package


def test_ai_run_history_preserves_completion_order(tmp_path):
    workspace = _job(tmp_path)
    for run_id in ("AIR-FFFFFFFFFFFFFFFFFFFF", "AIR-11111111111111111111"):
        run = SimpleNamespace(run_id=run_id, to_record=lambda value=run_id: {"run_id": value})
        workspace._record_ai_run(run, approvable=False)
    recorded = json.loads(workspace.ai_runs_index_path.read_text(encoding="utf-8"))
    assert recorded["runs"][-1]["run_id"] == "AIR-11111111111111111111"


def _job(tmp_path, *, suspect_cable: bool = False) -> DesignWorkspace:
    package = supported_package()
    if suspect_cable:
        package.layers["CABLE"].loc[0, "TOPOLOGY_STATUS"] = "PARTIAL"
    root = tmp_path / ("suspect-job" if suspect_cable else "premise-job")
    gpkg = root / "facts.gpkg"
    root.mkdir()
    for index, (layer, frame) in enumerate(package.layers.items()):
        frame.to_file(gpkg, layer=layer, driver="GPKG", mode="w" if index == 0 else "a")
    (root / "audit_report.json").write_text(
        json.dumps({"converter_version": "test"}), encoding="utf-8"
    )
    manifest = {
        "contract_version": "1.0",
        "conversion_run_id": "input-v1",
        "source": {"name": "synthetic.dwg", "sha256": "B" * 64},
        "converter": {
            "engine": "test", "version": "test", "rule_version": "conversion-v1",
            "semantic_profile": "",
        },
        "crs": {"source_epsg": 32631, "target_epsg": 32631},
        "layer_counts": {name: len(frame) for name, frame in package.layers.items()},
        "layer_absence_reasons": {},
        "artifacts": {"geopackage": "facts.gpkg", "audit_report": "audit_report.json"},
        "quality_gate": {"passed": True, "error_count": 0},
        "unresolved": {"review_feature_count": 0, "review_queue_count": 0},
        "publication_status": "STAGING",
    }
    (root / "conversion_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    profile_path = tmp_path / ("suspect-profile.yaml" if suspect_cable else "premise-profile.yaml")
    profile = routing_profile()
    profile["source_scope"] = {
        "reviewed_drawing_sha256": "B" * 64,
        "review_status": "REVIEWED_FOR_DESIGN",
        "reviewed_decisions": ["SYNTHETIC_SUPPORTED_ROUTE"],
    }
    profile_path.write_text(yaml.safe_dump(profile, sort_keys=False), encoding="utf-8")
    workspace = DesignWorkspace.open(root, profile_path=profile_path)
    workspace.analyze()
    return workspace


class _FixturePlanner:
    def __init__(self, task_kind: str, standard_chunks) -> None:
        self.task_kind = task_kind
        self.standard_chunks = standard_chunks
        self.packet = None

    def _intent(self, packet):
        if self.task_kind == "PREMISE_CONNECTION":
            target = next(ref for ref in packet.fact_refs if ref.startswith("IMB:"))
            anchor = next(ref for ref in packet.fact_refs if ref.startswith("BOITE:"))
            action = "CONNECT_TO_ANCHOR"
        else:
            target = next(ref for ref in packet.fact_refs if ref.startswith("CABLE:"))
            anchor = target
            action = "REVIEW_ROUTE"
        return validate_design_intent({
            "task_kind": self.task_kind,
            "target_refs": [target],
            "anchor_refs": [anchor],
            "via_refs": [],
            "route_policy": "REUSE_FIRST",
            "proposed_actions": [{"action": action, "source_ref": target}],
            "assumptions": [],
            "blocking_inputs": [],
            "standard_refs": [packet.standard_chunk_ids[0]],
            "evidence_refs": list(dict.fromkeys((packet.selected_gap_ids[0], target, anchor))),
            "rationale": "Fixture plan bounded to packet references.",
            "expected_benefits": ["Creates a reviewable deterministic candidate."],
            "risks": ["Hard constraints remain authoritative."],
            "alternative_rank": 1,
        }, packet)

    def plan(self, packet):
        self.packet = packet
        return AiPlanningRun.create(
            status="PLANNED", actual_model_inference=True, model="qwen3:4b",
            model_digest="fixture-model-digest",
            knowledge_index_digest="fixture-index-digest",
            intents=(self._intent(packet),), packet_id=packet.packet_id,
            prompt_version="fixture-v1",
        )

    def revise(self, run, feedback):
        return AiPlanningRun.create(
            status="PLANNED", actual_model_inference=True, model=run.model,
            model_digest=run.model_digest,
            knowledge_index_digest=run.knowledge_index_digest,
            intents=(self._intent(self.packet),),
            constraint_rounds=(*run.constraint_rounds, feedback),
            revision_count=run.revision_count + 1,
            packet_id=run.packet_id, prompt_version=run.prompt_version,
            response_digests=run.response_digests,
            guardrail_errors=run.guardrail_errors,
        )


def _source_hash(workspace: DesignWorkspace) -> str:
    return hashlib.sha256(workspace.fact_gpkg.read_bytes()).hexdigest()


def test_ai_premise_intent_selects_evidenced_anchor_and_deterministic_geometry(
    tmp_path, standard_chunks
) -> None:
    workspace = _job(tmp_path)
    before = _source_hash(workspace)
    gap = next(item for item in workspace.summary()["gaps"] if item["kind"] == "UNCONNECTED_PREMISE")

    run = workspace.generate_ai_scenarios(
        [gap["gap_id"]], _FixturePlanner("PREMISE_CONNECTION", standard_chunks)
    )
    scenario = workspace.load_scenario(run.scenario_ids[0])
    candidate = scenario.candidate_objects[0]

    assert {"IMB:I-1", "BOITE:B-1"} <= set(candidate.source_objects)
    assert candidate.attributes["AI_INTENT_ID"]
    assert candidate.attributes["AI_RUN_ID"] == run.run_id
    assert candidate.attributes["ACTUAL_MODEL_INFERENCE"] is True
    assert candidate.code is None
    assert candidate.proposed_geometry is not None
    assert _source_hash(workspace) == before


def test_ai_shortest_policy_reaches_the_actual_route_solver(tmp_path, standard_chunks):
    from dataclasses import replace
    from cad2gis.ai_design.models import RoutePolicy
    workspace = _job(tmp_path)
    gap = next(item for item in workspace.summary()["gaps"] if item["kind"] == "UNCONNECTED_PREMISE")

    class ShortestPlanner(_FixturePlanner):
        def _intent(self, packet):
            return replace(super()._intent(packet), route_policy=RoutePolicy.SHORTEST_VALID)

    run = workspace.generate_ai_scenarios([gap["gap_id"]], ShortestPlanner("PREMISE_CONNECTION", standard_chunks))
    candidate = workspace.load_scenario(run.scenario_ids[0]).candidate_objects[0]
    assert candidate.extensions["route_length_m"] == pytest.approx(104 ** .5)
    assert candidate.attributes["ROUTE_POLICY"] == "SHORTEST_VALID"


def test_ai_optimization_hard_failure_is_persisted_but_not_approvable(
    tmp_path, standard_chunks
) -> None:
    workspace = _job(tmp_path, suspect_cable=True)
    gap = next(item for item in workspace.summary()["gaps"] if item["kind"] == "SUSPECT_CABLE")

    run = workspace.generate_ai_scenarios(
        [gap["gap_id"]], _FixturePlanner("ROUTE_OPTIMIZATION", standard_chunks)
    )

    assert run.status == "BLOCKED"
    assert run.constraint_rounds[-1]["hard_failures"]
    assert run.scenario_ids == ()
    summary = next(item for item in workspace.summary()["ai_runs"] if item["run_id"] == run.run_id)
    assert summary["approvable"] is False
