from __future__ import annotations

from cad2gis.ai_design.service import AiDesignService
from cad2gis.design.qgis_adapter import QgisReviewRequest
from cad2gis.review.workspace import ReviewWorkspace
import pytest

from tests.ai_design.test_executor_workspace import _FixturePlanner, _job


def _plan(workspace, standard_chunks):
    planner = _FixturePlanner("PREMISE_CONNECTION", standard_chunks)
    return AiDesignService.open(workspace).plan(
        [
            item["gap_id"]
            for item in workspace.summary()["gaps"]
            if item["kind"] == "UNCONNECTED_PREMISE"
        ],
        planner,
    )


def test_ai_run_publishes_complete_audit_bundle_atomically(tmp_path, standard_chunks) -> None:
    workspace = _job(tmp_path)
    run = _plan(workspace, standard_chunks)
    root = workspace.design_dir / "ai" / "runs" / run.run_id

    assert {path.name for path in root.iterdir()} == {
        "evidence_packet.json",
        "retrieved_standards.json",
        "model_responses.json",
        "design_intents.json",
        "constraint_feedback.json",
        "ai_run_manifest.json",
    }
    assert not list(root.parent.glob("*.tmp"))
    assert AiDesignService.open(workspace).summary(run.run_id)["run_id"] == run.run_id
    from dataclasses import replace
    from types import SimpleNamespace
    with pytest.raises(ValueError, match="AI_RUN_ID_CONFLICT"):
        AiDesignService.open(workspace)._publish(
            replace(run, status="BLOCKED"), SimpleNamespace(packet_id=run.packet_id)
        )

    service = AiDesignService.open(workspace)
    entry = service.record_user_adjustment(
        run.run_id,
        {"anchor_ref": "BOITE:B-1", "reason": "Fixture operator confirmation."},
        actor="TL",
        expected_revision=0,
    )
    assert entry["revision"] == 1
    with pytest.raises(ValueError, match="REVISION_CONFLICT"):
        service.record_user_adjustment(
            run.run_id, {"anchor_ref": "BOITE:B-1"}, actor="TL", expected_revision=0
        )


def test_version_manifest_pins_ai_and_can_be_reviewed(tmp_path, standard_chunks) -> None:
    workspace = _job(tmp_path)
    run = _plan(workspace, standard_chunks)
    scenario = workspace.load_scenario(run.scenario_ids[0])
    candidate = scenario.candidate_objects[0]
    session = workspace.open_review_session(scenario.scenario_id)
    session.apply(
        QgisReviewRequest(
            scenario_id=scenario.scenario_id,
            candidate_id=candidate.candidate_id,
            action="ACCEPT",
            actor="TL",
            reason="Fixture AI evidence and hard constraints reviewed.",
            expected_input_version=scenario.input_version,
            expected_rule_version=scenario.rule_version,
        ),
        expected_revision=0,
    )

    version = workspace.create_version([candidate.candidate_id], actor="TL")

    assert version.manifest["ai_run_ids"] == [run.run_id]
    assert version.manifest["model_digests"] == ["fixture-model-digest"]
    assert version.manifest["knowledge_index_digests"] == ["fixture-index-digest"]
    review = ReviewWorkspace.open(workspace.root).analyze(
        "DESIGN_VERSION", version_id=version.version_id
    )
    assert review.target_version == version.version_id
