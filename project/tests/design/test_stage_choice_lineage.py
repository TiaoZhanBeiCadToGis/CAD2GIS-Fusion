"""Starting a fresh executable cache cannot erase persisted stage choices."""

from datetime import datetime, timezone

import pyogrio
import pytest

from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import write_engineering_workspace
from cad2gis.design.engineering_workspace_adapter import build_engineering_options
from cad2gis.design.native_regeneration import (
    persist_regeneration,
    prepare_reviewed_regeneration,
)
from cad2gis.design.staged_generation import generate_staged
from cad2gis.design.stages import AssistedDesignStage, StageDecision
from cad2gis.scene.models import fingerprint
from tests.design.test_engineering_workspace_review import POLICY_PATH
from tests.design.test_stage_decision_projection import (
    baseline as baseline,  # noqa: PLC0414
)
from tests.design.workspace_source_fixture import bind_public_source


def reviewed_parent(tmp_path, baseline, kind):
    original, _, _, _ = baseline
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    source = inputs / "source.gpkg"
    for name, frame in original.result.request.scenario.public_layers.items():
        pyogrio.write_dataframe(frame, source, layer=name, driver="GPKG")
    bound = bind_public_source(original.result, source)
    first = generate_staged(bound.request)
    run = next(x for x in first.result.native_result.common_stage_runs
               if x.stage is AssistedDesignStage.PBO_PLANNING)
    candidate = first.nodes["pbo"].candidate_objects[0].candidate_id
    decision = StageDecision(run.stage_run_id, candidate, kind, "surveyor",
                             "Original inspection decision", bound.request.generated_at)
    chosen = generate_staged(bound.request, previous=first, decisions=[decision])
    policy = load_candidate_scoring_policy(POLICY_PATH)
    parent = write_engineering_workspace(first.result, build_engineering_options(first.result, policy),
                                         source, tmp_path / "parent",
                                         output_crs=str(bound.request.scenario.public_layers["IMB"].crs),
                                         generated_at=bound.request.generated_at)
    outputs = tmp_path / "generated"
    outputs.mkdir()
    contexts = {fingerprint(decision.to_record()): {
        "missing_information": ["Duct inspection"], "responsible_role": "SITE_ENGINEER",
    }} if kind == "NEEDS_INFORMATION" else {}
    preview = prepare_reviewed_regeneration(
        chosen, parent.path, source, policy, output_root=outputs, output_name="reviewed",
        actor="surveyor", reason="Preserve original stage choice", stage_decision_contexts=contexts,
    )
    child = persist_regeneration(preview, approved_digest=preview.content_digest, approved_by="surveyor")
    return first, chosen, child, source, outputs, decision


@pytest.mark.parametrize("kind,status", [("REJECT", "REJECTED"), ("NEEDS_INFORMATION", "NEEDS_INFORMATION")])
def test_fresh_checkpoint_cannot_resurrect_persisted_stage_choice(tmp_path, baseline, kind, status):
    first, _, parent, source, outputs, decision = reviewed_parent(tmp_path, baseline, kind)
    fresh = generate_staged(first.result.request)
    preview = prepare_reviewed_regeneration(
        fresh, parent.path, source, load_candidate_scoring_policy(POLICY_PATH),
        output_root=outputs, output_name="fresh_cache_child", actor="surveyor",
        reason="Reopen with a fresh executable cache", stage_decision_contexts={},
    )
    child = persist_regeneration(preview, approved_digest=preview.content_digest, approved_by="surveyor")
    for option in child.options:
        candidate = next(x for x in option.scenario.candidate_objects if x.candidate_id == decision.candidate_id)
        assert candidate.design_status.value == status
        choice = option.scenario.metadata["staged_review_choices"][decision.candidate_id]
        assert choice["decision"] == decision.to_record()


def test_explicit_information_resolution_does_not_get_reblocked_by_parent(tmp_path, baseline):
    _, chosen, parent, source, outputs, decision = reviewed_parent(tmp_path, baseline, "NEEDS_INFORMATION")
    resolved = StageDecision(decision.stage_run_id, decision.candidate_id, "ACCEPT", "surveyor",
                             "Resolve the original planning request", datetime.now(timezone.utc))
    updated = generate_staged(chosen.result.request, previous=chosen, decisions=[resolved])
    preview = prepare_reviewed_regeneration(
        updated, parent.path, source, load_candidate_scoring_policy(POLICY_PATH),
        output_root=outputs, output_name="resolved_child", actor="surveyor",
        reason="Explicit resolution", stage_decision_contexts={},
    )
    child = persist_regeneration(preview, approved_digest=preview.content_digest, approved_by="surveyor")
    for option in child.options:
        candidate = next(x for x in option.scenario.candidate_objects if x.candidate_id == decision.candidate_id)
        assert candidate.design_status.value == "CANDIDATE"
        assert option.scenario.metadata["staged_review_choices"][decision.candidate_id]["decision"] == resolved.to_record()
