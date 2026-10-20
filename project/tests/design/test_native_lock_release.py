"""Persisted releases survive generation; managed native writes stay guarded."""

from datetime import datetime, timezone

import pytest

from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace_review import EngineeringReviewSession
from cad2gis.design.native_regeneration import (
    persist_regeneration,
    prepare_regeneration,
    prepare_reviewed_regeneration,
)
from cad2gis.design.review import ReviewError
from cad2gis.design.staged_generation import generate_staged
from cad2gis.design.stages import AssistedDesignStage, StageDecision
from cad2gis.scene.models import fingerprint
from tests.design.test_engineering_workspace_review import (
    POLICY_PATH,
)
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)
from tests.design.test_native_regeneration import setup_bridge


def bridge(tmp_path, eja02_design):
    parent, source, checkpoint, outputs = setup_bridge(tmp_path, eja02_design)
    run = next(x for x in checkpoint.result.native_result.common_stage_runs
               if x.stage is AssistedDesignStage.PBO_PLANNING)
    candidate = checkpoint.nodes["pbo"].candidate_objects[0].candidate_id
    decision = StageDecision(
        run.stage_run_id, candidate, "LOCK", "original-owner", "Confirmed source lock",
        checkpoint.result.request.generated_at,
    )
    locked = generate_staged(checkpoint.result.request, previous=checkpoint, decisions=[decision])
    preview = prepare_regeneration(
        locked, parent, source, load_candidate_scoring_policy(POLICY_PATH),
        output_root=outputs, output_name="locked", actor="original-owner", reason="retain lock",
    )
    child = persist_regeneration(preview, approved_digest=preview.content_digest,
                                 approved_by="original-owner")
    return child, source, checkpoint, outputs, run, candidate


def release_all(child, candidate):
    session = EngineeringReviewSession.open(child.path)
    for key in session.options():
        lock = session.scenario(key).metadata["staged_manual_locks"][candidate]
        preview = session.preview_decision(
            key, candidate, "UNLOCK", actor="original-owner", reason="Explicit release",
            lock_digest=fingerprint(lock),
        )
        session.apply_decision(preview)
    return EngineeringReviewSession.open(child.path)


def test_released_parent_lock_is_not_reintroduced_into_derived_base(tmp_path, eja02_design):
    child, source, checkpoint, outputs, _, candidate = bridge(tmp_path, eja02_design)
    released = release_all(child, candidate)
    assert len(released._events) == 3
    preview = prepare_reviewed_regeneration(
        checkpoint, child.path, source, load_candidate_scoring_policy(POLICY_PATH),
        output_root=outputs, output_name="released_child", actor="original-owner",
        reason="Keep release across generation", stage_decision_contexts={},
    )
    result = persist_regeneration(preview, approved_digest=preview.content_digest,
                                  approved_by="original-owner")
    for option in result.options:
        assert candidate not in option.scenario.metadata.get("staged_manual_locks", {})
        releases = option.scenario.metadata["staged_lock_releases"]
        assert len(releases) == 1
        assert releases[0]["actor"] == "original-owner"
    assert not EngineeringReviewSession.open(result.path)._events


def test_old_release_cannot_remove_a_new_explicit_lock(tmp_path, eja02_design):
    child, source, checkpoint, outputs, run, candidate = bridge(tmp_path, eja02_design)
    release_all(child, candidate)
    new = StageDecision(
        run.stage_run_id, candidate, "LOCK", "original-owner", "Reverified after release",
        datetime.now(timezone.utc),
    )
    relocked = generate_staged(checkpoint.result.request, previous=checkpoint, decisions=[new])
    preview = prepare_reviewed_regeneration(
        relocked, child.path, source, load_candidate_scoring_policy(POLICY_PATH),
        output_root=outputs, output_name="relocked_child", actor="original-owner",
        reason="Preserve a new lock origin", stage_decision_contexts={},
    )
    result = persist_regeneration(preview, approved_digest=preview.content_digest,
                                  approved_by="original-owner")
    reopened = EngineeringReviewSession.open(result.path)
    for key in reopened.options():
        lock = reopened.scenario(key).metadata["staged_manual_locks"][candidate]
        assert lock["reason"] == "Reverified after release"
        assert lock["decision_digest"] == fingerprint(new.to_record())
        assert len(reopened.scenario(key).metadata["staged_lock_releases"]) == 1


@pytest.mark.parametrize("phase", ["preview", "apply"])
def test_managed_workspace_cannot_release_through_standalone_session(
    tmp_path, eja02_design, phase,
):
    child, _, _, _, _, candidate = bridge(tmp_path, eja02_design)
    session = EngineeringReviewSession.open(child.path)
    key = session.options()[0]
    lock = session.scenario(key).metadata["staged_manual_locks"][candidate]
    journal_before = session._journal_path.read_bytes()
    params = {"actor": "original-owner", "reason": "Do not bypass G3", "lock_digest": fingerprint(lock)}
    if phase == "apply":
        preview = session.preview_decision(key, candidate, "UNLOCK", **params)
    (child.path / "review/command_execution.sqlite").touch()
    with pytest.raises(ReviewError) as error:
        if phase == "preview":
            session.preview_decision(key, candidate, "UNLOCK", **params)
        else:
            session.apply_decision(preview)
    assert error.value.code == "REVIEW_UNLOCK_COMMAND_ADAPTER_REQUIRED"
    assert session._journal_path.read_bytes() == journal_before
