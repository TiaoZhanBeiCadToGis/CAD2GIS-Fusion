"""Read limits and immutable decision history at the staged native boundary."""

import os
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import EngineeringWorkspaceError
from cad2gis.design.stages import AssistedDesignStage, StageContractError, StageDecision
from tests.design.test_native_regeneration import (
    POLICY_PATH,
    setup_bridge,
)
from tests.design.test_native_regeneration import (
    api as bridge_api,
)
from tests.design.test_native_regeneration import (
    eja02_design as _fixture,
)
from tests.design.test_staged_generation import NOW, api, request

eja02_design = _fixture


def test_lineage_size_limit_is_enforced_on_bytes_despite_stale_stat(
    tmp_path, eja02_design, monkeypatch
):
    bridge = bridge_api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    preview = bridge.prepare_regeneration(
        checkpoint,
        parent,
        source,
        load_candidate_scoring_policy(POLICY_PATH),
        output_root=exports,
        output_name="regenerated",
        actor="designer",
        reason="bounded lineage loader",
    )
    child = bridge.persist_regeneration(
        preview, approved_digest=preview.content_digest, approved_by="designer"
    )
    path = child.path / "regeneration_lineage.json"
    stat = Path.stat

    def stale_stat(current, *args, **kwargs):
        actual = stat(current, *args, **kwargs)
        if current == path:
            values = list(actual)
            values[6] = 0
            return os.stat_result(values)
        return actual

    monkeypatch.setattr(Path, "stat", stale_stat)
    monkeypatch.setattr(bridge, "MAX_LINEAGE_BYTES", 64)
    with pytest.raises(EngineeringWorkspaceError):
        bridge.load_regeneration(child.path, expected_digest=preview.content_digest)


def test_duplicate_semantic_decision_preserves_original_audit_time():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is AssistedDesignStage.PBO_PLANNING
    )
    lock = StageDecision(
        run.stage_run_id,
        run.candidate_ids[0],
        "LOCK",
        "designer",
        "preserve location",
        NOW,
    )
    locked = engine.generate_staged(request(), previous=initial, decisions=[lock])
    retimed = replace(lock, decided_at=NOW + timedelta(days=1))
    repeated = engine.generate_staged(request(), previous=locked, decisions=[retimed])
    assert repeated.decisions[0].decided_at == NOW


def test_owner_can_relock_with_same_reason_after_unlock():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is AssistedDesignStage.PBO_PLANNING
    )
    lock = StageDecision(
        run.stage_run_id, run.candidate_ids[0], "LOCK", "designer", "verified", NOW
    )
    locked = engine.generate_staged(request(), previous=initial, decisions=[lock])
    unlock = replace(
        lock,
        decision="ACCEPT",
        reason="temporary unlock",
        decided_at=NOW + timedelta(seconds=1),
    )
    unlocked = engine.generate_staged(request(), previous=locked, decisions=[unlock])
    relock = replace(lock, decided_at=NOW + timedelta(seconds=2))
    relocked = engine.generate_staged(request(), previous=unlocked, decisions=[relock])
    assert [x.decision.value for x in relocked.decisions] == ["LOCK", "ACCEPT", "LOCK"]
    assert lock.candidate_id in relocked.recompute_plan.preserved_locked_candidate_ids
    replayed = engine.generate_staged(
        request(), previous=relocked, decisions=[lock, unlock, relock]
    )
    assert replayed.decisions == relocked.decisions
    changed = request()
    changed.scenario.public_layers["IMB"]["CODE"] = [
        "NEW-" + str(i) for i in range(len(changed.scenario.public_layers["IMB"]))
    ]
    with pytest.raises(StageContractError, match="LOCK_CONFLICT"):
        engine.generate_staged(changed, previous=relocked)


def test_returning_to_old_input_can_receive_a_new_lock_with_the_same_reason():
    engine = api()
    initial = engine.generate_staged(request())
    run = next(
        x
        for x in initial.result.native_result.common_stage_runs
        if x.stage is AssistedDesignStage.PBO_PLANNING
    )
    lock = StageDecision(
        run.stage_run_id, run.candidate_ids[0], "LOCK", "designer", "verified", NOW
    )
    locked = engine.generate_staged(request(), previous=initial, decisions=[lock])
    unlock = replace(
        lock,
        decision="ACCEPT",
        reason="temporary unlock",
        decided_at=NOW + timedelta(seconds=1),
    )
    unlocked = engine.generate_staged(request(), previous=locked, decisions=[unlock])
    changed = request()
    changed.scenario.public_layers["IMB"]["CODE"] = [
        "NEW-" + str(i) for i in range(len(changed.scenario.public_layers["IMB"]))
    ]
    newer = engine.generate_staged(changed, previous=unlocked)
    returned = engine.generate_staged(request(), previous=newer)
    assert lock in returned.superseded_decisions
    relock = replace(lock, decided_at=NOW + timedelta(seconds=2))
    relocked = engine.generate_staged(request(), previous=returned, decisions=[relock])
    assert relock in relocked.decisions
    assert lock.candidate_id in relocked.recompute_plan.preserved_locked_candidate_ids


@pytest.mark.parametrize(
    "change_candidate", ["unchanged", "changed", "missing", "owner_unlock"]
)
def test_persisted_lock_survives_fresh_checkpoint_or_blocks_changed_candidate(
    tmp_path, eja02_design, change_candidate, monkeypatch
):
    bridge = bridge_api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    run = next(
        x
        for x in checkpoint.result.native_result.common_stage_runs
        if x.stage is AssistedDesignStage.PBO_PLANNING
    )
    candidate_id = checkpoint.nodes["pbo"].candidate_objects[0].candidate_id
    lock = StageDecision(
        run.stage_run_id,
        candidate_id,
        "LOCK",
        "designer",
        "verified",
        checkpoint.result.request.generated_at,
    )
    locked = api().generate_staged(
        checkpoint.result.request, previous=checkpoint, decisions=[lock]
    )
    policy = load_candidate_scoring_policy(POLICY_PATH)
    preview = bridge.prepare_regeneration(
        locked,
        parent,
        source,
        policy,
        output_root=exports,
        output_name="locked",
        actor="designer",
        reason="persist original lock",
    )
    child = bridge.persist_regeneration(
        preview, approved_digest=preview.content_digest, approved_by="designer"
    )
    fresh_request = checkpoint.result.request
    fresh = api().generate_staged(fresh_request)
    if change_candidate == "owner_unlock":
        unlock = replace(
            lock,
            decision="ACCEPT",
            reason="explicit in-memory unlock",
            decided_at=lock.decided_at + timedelta(seconds=1),
        )
        fresh = api().generate_staged(
            fresh_request, previous=locked, decisions=[unlock]
        )
    elif change_candidate != "unchanged":
        build = bridge.build_engineering_options

        def changed_options(*args, **kwargs):
            options = build(*args, **kwargs)
            for option in options:
                if change_candidate == "changed":
                    next(
                        x
                        for x in option.scenario.candidate_objects
                        if x.candidate_id == candidate_id
                    ).design_reason = "changed proposal"
                else:
                    option.scenario.candidate_objects[:] = [
                        x
                        for x in option.scenario.candidate_objects
                        if x.candidate_id != candidate_id
                    ]
            return options

        monkeypatch.setattr(bridge, "build_engineering_options", changed_options)

    def prepare():
        return bridge.prepare_regeneration(
            fresh,
            child.path,
            source,
            policy,
            output_root=exports,
            output_name="next",
            actor="other-designer",
            reason="restart generation from persisted parent",
        )

    if change_candidate == "owner_unlock":
        with pytest.raises(
            EngineeringWorkspaceError, match="PERSISTED_LOCK_UNLOCK_ADAPTER_REQUIRED"
        ):
            prepare()
        assert not (exports / "next").exists()
    elif change_candidate != "unchanged":
        with pytest.raises(EngineeringWorkspaceError, match="PERSISTED_LOCK_CONFLICT"):
            prepare()
        assert not (exports / "next").exists()
    else:
        from uuid import uuid4

        from cad2gis.design.engineering_batch_review import preview_batch
        from cad2gis.design.engineering_workspace_review import EngineeringReviewSession
        from cad2gis.design.review import ReviewError

        next_preview = prepare()
        next_child = bridge.persist_regeneration(
            next_preview,
            approved_digest=next_preview.content_digest,
            approved_by="other-designer",
        )
        session = EngineeringReviewSession.open(next_child.path)
        for option in session.options():
            assert (
                session.scenario(option).metadata["staged_manual_locks"][candidate_id][
                    "actor"
                ]
                == "designer"
            )
            with pytest.raises(ReviewError, match="LOCK"):
                session.preview_decision(
                    option,
                    candidate_id,
                    "REJECT",
                    actor="designer",
                    reason="cannot lose inherited lock",
                )
            with pytest.raises(ReviewError, match="LOCK"):
                preview_batch(
                    session,
                    option,
                    [{"candidate_id": candidate_id, "action": "REJECT"}],
                    batch_id=uuid4(),
                    actor="designer",
                    reason="batch cannot lose inherited lock",
                )
