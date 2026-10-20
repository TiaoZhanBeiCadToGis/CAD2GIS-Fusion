"""Staged output must reopen through the real immutable native workspace reader."""

import hashlib
import importlib.util
import shutil
from dataclasses import replace
from uuid import uuid4

import pytest

from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import EngineeringWorkspaceError
from cad2gis.design.engineering_workspace_review import (
    EngineeringReviewSession,
    read_engineering_review_snapshot,
)
from cad2gis.design.review import ReviewError
from cad2gis.design.staged_generation import generate_staged
from tests.design.test_engineering_workspace_review import (
    POLICY_PATH,
    _workspace,
)
from tests.design.test_engineering_workspace_review import (
    eja02_design as _eja02_design,
)
from tests.design.workspace_source_fixture import bind_public_source

eja02_design = _eja02_design


def api():
    assert importlib.util.find_spec("cad2gis.design.native_regeneration"), (
        "native regeneration bridge missing"
    )
    from cad2gis.design import native_regeneration

    return native_regeneration


def hashes(root):
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def setup_bridge(tmp_path, eja02_design):
    parent_root = tmp_path / "parent"
    parent_root.mkdir()
    parent = _workspace(parent_root, eja02_design, review_ready=False)
    result, _ = eja02_design
    source = parent / "facts/source_facts.gpkg"
    bound = bind_public_source(result, source)
    checkpoint = generate_staged(bound.request)
    exports = tmp_path / "generated"
    exports.mkdir()
    return parent, source, checkpoint, exports


def test_bridge_requires_exact_approval_and_reopens_all_native_options(
    tmp_path, eja02_design
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    before = hashes(parent)
    preview = bridge.prepare_regeneration(
        checkpoint,
        parent,
        source,
        load_candidate_scoring_policy(POLICY_PATH),
        output_root=exports,
        output_name="regenerated",
        actor="designer",
        reason="Recompute downstream candidates",
    )
    assert hashes(parent) == before and not list(exports.iterdir())
    with pytest.raises(EngineeringWorkspaceError):
        bridge.persist_regeneration(
            preview, approved_digest="0" * 64, approved_by="designer"
        )
    child = bridge.persist_regeneration(
        preview, approved_digest=preview.content_digest, approved_by="designer"
    )
    reopened, lineage = bridge.load_regeneration(
        child.path, expected_digest=preview.content_digest
    )
    assert reopened.business_digest == child.business_digest
    assert len(reopened.options) == 3
    assert (
        lineage["parent"]["journal_digest"]
        == read_engineering_review_snapshot(parent).journal_digest
    )
    assert lineage["checkpoint"]["executed_stages"]
    assert lineage["construction_grade"] is False
    assert hashes(parent) == before
    again = bridge.persist_regeneration(
        preview, approved_digest=preview.content_digest, approved_by="designer"
    )
    assert again.business_digest == child.business_digest


def test_parent_review_change_invalidates_prepared_regeneration_without_output(
    tmp_path, eja02_design
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    preview = bridge.prepare_regeneration(
        checkpoint,
        parent,
        source,
        load_candidate_scoring_policy(POLICY_PATH),
        output_root=exports,
        output_name="regenerated",
        actor="designer",
        reason="recompute",
    )
    session = EngineeringReviewSession.open(parent)
    option = session.options()[0]
    candidate = session.scenario(option).candidate_objects[0].candidate_id
    session.apply_decision(
        session.preview_decision(
            option,
            candidate,
            "REJECT",
            actor="other-designer",
            reason="new manual decision",
        )
    )
    with pytest.raises(EngineeringWorkspaceError, match="REGENERATION_PARENT_CHANGED"):
        bridge.persist_regeneration(
            preview, approved_digest=preview.content_digest, approved_by="designer"
        )
    assert not list(exports.iterdir())


def test_regeneration_preserves_prior_human_decisions_in_bound_lineage(
    tmp_path, eja02_design
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    session = EngineeringReviewSession.open(parent)
    option = session.options()[0]
    candidate = session.scenario(option).candidate_objects[0].candidate_id
    decision = session.apply_decision(
        session.preview_decision(
            option,
            candidate,
            "REJECT",
            actor="surveyor",
            reason="Blocked road crossing",
        )
    )
    preview = bridge.prepare_regeneration(
        checkpoint,
        parent,
        source,
        load_candidate_scoring_policy(POLICY_PATH),
        output_root=exports,
        output_name="regenerated",
        actor="designer",
        reason="retain old manual feedback",
    )
    child = bridge.persist_regeneration(
        preview, approved_digest=preview.content_digest, approved_by="designer"
    )
    _, lineage = bridge.load_regeneration(
        child.path, expected_digest=preview.content_digest
    )
    assert lineage["parent_review_events"][0]["transaction"] == decision
    assert (
        EngineeringReviewSession.open(parent)
        .scenario(option)
        .candidate_objects[0]
        .design_status.value
        == "REJECTED"
    )
    child_session = EngineeringReviewSession.open(child.path)
    assert child_session.summary()["journal_event_count"] == 1
    assert (
        child_session.scenario(option).candidate_objects[0].design_status.value
        == "REJECTED"
    )


@pytest.mark.parametrize("name", ["../parent", "CON", "a/b", ".hidden"])
def test_bridge_rejects_unsafe_output_names_before_writing(
    tmp_path, eja02_design, name
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    with pytest.raises(EngineeringWorkspaceError):
        bridge.prepare_regeneration(
            checkpoint,
            parent,
            source,
            load_candidate_scoring_policy(POLICY_PATH),
            output_root=exports,
            output_name=name,
            actor="designer",
            reason="recompute",
        )
    assert not list(exports.iterdir())


def test_bridge_tampered_lineage_or_collision_is_never_overwritten(
    tmp_path, eja02_design
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    preview = bridge.prepare_regeneration(
        checkpoint,
        parent,
        source,
        load_candidate_scoring_policy(POLICY_PATH),
        output_root=exports,
        output_name="regenerated",
        actor="designer",
        reason="recompute",
    )
    destination = exports / "regenerated"
    destination.mkdir()
    marker = destination / "external.txt"
    marker.write_text(str(uuid4()), encoding="utf-8")
    before = hashes(destination)
    with pytest.raises(EngineeringWorkspaceError):
        bridge.persist_regeneration(
            preview, approved_digest=preview.content_digest, approved_by="designer"
        )
    assert hashes(destination) == before


def test_native_bridge_cannot_ignore_a_registered_working_overlay(
    tmp_path, eja02_design
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    from tests.commands.test_working_project import execute, service

    managed = service(tmp_path, eja02_design, path=parent)
    result, _, _ = execute(managed, "project.migrate_review", {})
    assert result.status == "SUCCEEDED", result.to_record()
    with pytest.raises(
        EngineeringWorkspaceError, match="REGENERATION_COMMAND_ADAPTER_REQUIRED"
    ):
        bridge.prepare_regeneration(
            checkpoint,
            parent,
            source,
            load_candidate_scoring_policy(POLICY_PATH),
            output_root=exports,
            output_name="regenerated",
            actor="designer",
            reason="must retain unified working state",
        )
    assert not list(exports.iterdir())


@pytest.mark.parametrize("stage", ["before_publish", "after_publish"])
def test_native_publication_failure_retries_without_overwrite(
    tmp_path, eja02_design, stage
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    preview = bridge.prepare_regeneration(
        checkpoint,
        parent,
        source,
        load_candidate_scoring_policy(POLICY_PATH),
        output_root=exports,
        output_name="regenerated",
        actor="designer",
        reason="recover publication",
    )
    before = hashes(parent)

    def hook(at):
        if at == stage:
            raise RuntimeError("injected publication failure")

    with pytest.raises(RuntimeError):
        bridge.persist_regeneration(
            preview,
            approved_digest=preview.content_digest,
            approved_by="designer",
            failure_hook=hook,
        )
    assert (exports / "regenerated").exists() is (stage == "after_publish")
    child = bridge.persist_regeneration(
        preview, approved_digest=preview.content_digest, approved_by="designer"
    )
    assert len(child.options) == 3
    assert hashes(parent) == before


def test_stage_lock_is_preserved_by_native_single_and_batch_review(
    tmp_path, eja02_design
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    from cad2gis.design.engineering_batch_review import preview_batch
    from cad2gis.design.stages import AssistedDesignStage, StageDecision

    run = next(
        x
        for x in checkpoint.result.native_result.common_stage_runs
        if x.stage is AssistedDesignStage.PBO_PLANNING
    )
    candidate_id = checkpoint.nodes["pbo"].candidate_objects[0].candidate_id
    decision = StageDecision(
        run.stage_run_id,
        candidate_id,
        "LOCK",
        "designer",
        "verified placement",
        checkpoint.result.request.generated_at,
    )
    locked = generate_staged(
        checkpoint.result.request, previous=checkpoint, decisions=[decision]
    )
    preview = bridge.prepare_regeneration(
        locked,
        parent,
        source,
        load_candidate_scoring_policy(POLICY_PATH),
        output_root=exports,
        output_name="locked",
        actor="designer",
        reason="preserve manual lock",
    )
    child = bridge.persist_regeneration(
        preview, approved_digest=preview.content_digest, approved_by="designer"
    )
    session = EngineeringReviewSession.open(child.path)
    for option in session.options():
        assert candidate_id in {
            x.candidate_id for x in session.scenario(option).candidate_objects
        }
        with pytest.raises(ReviewError, match="LOCK"):
            session.preview_decision(
                option,
                candidate_id,
                "REJECT",
                actor="designer",
                reason="must not override lock",
            )
        with pytest.raises(ReviewError, match="LOCK"):
            preview_batch(
                session,
                option,
                [{"candidate_id": candidate_id, "action": "REJECT"}],
                batch_id=uuid4(),
                actor="designer",
                reason="must not override lock",
            )


def test_unprojected_stage_rejection_is_explicitly_blocked_at_native_bridge(
    tmp_path, eja02_design
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    from cad2gis.design.stages import AssistedDesignStage, StageDecision

    run = next(
        x
        for x in checkpoint.result.native_result.common_stage_runs
        if x.stage is AssistedDesignStage.PBO_PLANNING
    )
    candidate_id = checkpoint.nodes["pbo"].candidate_objects[0].candidate_id
    decision = StageDecision(
        run.stage_run_id,
        candidate_id,
        "REJECT",
        "designer",
        "unusable placement",
        checkpoint.result.request.generated_at,
    )
    rejected = generate_staged(
        checkpoint.result.request, previous=checkpoint, decisions=[decision]
    )
    with pytest.raises(
        EngineeringWorkspaceError, match="REGENERATION_STAGE_DECISION_ADAPTER_REQUIRED"
    ):
        bridge.prepare_regeneration(
            rejected,
            parent,
            source,
            load_candidate_scoring_policy(POLICY_PATH),
            output_root=exports,
            output_name="rejected",
            actor="designer",
            reason="must not resurrect rejected proposal",
        )
    assert not list(exports.iterdir())


def test_parent_immutable_payload_change_is_detected_even_with_same_business_id(
    tmp_path, eja02_design
):
    bridge = api()
    parent, source, checkpoint, exports = setup_bridge(tmp_path, eja02_design)
    preview = bridge.prepare_regeneration(
        checkpoint,
        parent,
        source,
        load_candidate_scoring_policy(POLICY_PATH),
        output_root=exports,
        output_name="regenerated",
        actor="designer",
        reason="pin exact parent payloads",
    )
    from cad2gis.design.engineering_workspace import (
        load_engineering_workspace,
        write_engineering_workspace,
    )
    from cad2gis.design.models import Scenario

    result, options = eja02_design
    bound = bind_public_source(result, source)
    changed = tuple(
        replace(x, scenario=Scenario.from_record(x.scenario.to_record()))
        for x in options
    )
    changed[0].scenario.candidate_objects[
        0
    ].design_reason = "Changed parent proposal outside review journal"
    alternative = write_engineering_workspace(
        bound,
        changed,
        source,
        tmp_path / "replacement",
        output_crs="EPSG:4326",
        generated_at=bound.request.generated_at,
    )
    assert (
        alternative.business_digest
        == load_engineering_workspace(parent).business_digest
    )
    shutil.copytree(alternative.path, parent, dirs_exist_ok=True)
    with pytest.raises(EngineeringWorkspaceError, match="REGENERATION_PARENT_CHANGED"):
        bridge.persist_regeneration(
            preview, approved_digest=preview.content_digest, approved_by="designer"
        )
    assert not list(exports.iterdir())
