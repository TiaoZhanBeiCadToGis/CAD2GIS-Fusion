"""Native batch review is validated in memory and published by one journal swap."""

import importlib.util
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from cad2gis.design.engineering_workspace_review import EngineeringReviewSession
from cad2gis.design.review import ReviewError
from cad2gis.scene.models import fingerprint
from tests.design.test_engineering_workspace_review import _workspace
from tests.design.test_engineering_workspace_review import eja02_design as _eja02_design

eja02_design = _eja02_design


def api():
    assert importlib.util.find_spec("cad2gis.design.engineering_batch_review"), (
        "atomic native batch review missing"
    )
    from cad2gis.design import engineering_batch_review

    return engineering_batch_review


def session_and_intents(tmp_path, eja02_design):
    session = EngineeringReviewSession.open(_workspace(tmp_path, eja02_design))
    option = session.options()[0]
    ids = [c.candidate_id for c in session.scenario(option).candidate_objects]
    intents = [{"candidate_id": x, "action": "ACCEPT"} for x in ids]
    return session, option, intents


def prepare(engine, session, option, intents, **kwargs):
    return engine.preview_batch(
        session,
        option,
        intents,
        batch_id=uuid4(),
        actor="designer",
        reason="Review selected candidates together",
        **kwargs,
    )


def apply(engine, session, preview, **kwargs):
    return engine.apply_batch(
        session,
        preview,
        approved_digest=preview.content_digest,
        approved_by="designer",
        **kwargs,
    )


def test_batch_reopens_native_journal_and_retry_never_duplicates_decisions(
    tmp_path, eja02_design
):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    before = session._journal_path.read_bytes()
    preview = prepare(engine, session, option, intents)
    assert session._journal_path.read_bytes() == before
    result = apply(engine, session, preview)
    assert len(result) == 3
    assert session.summary()["journal_event_count"] == 3
    reopened = EngineeringReviewSession.open(session.workspace.path)
    assert all(
        c.design_status.value == "APPROVED"
        for c in reopened.scenario(option).candidate_objects
    )
    assert apply(engine, reopened, preview) == result
    assert reopened.summary()["journal_event_count"] == 3


def test_batch_validation_failure_on_last_item_publishes_nothing(
    tmp_path, eja02_design
):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    before = session._journal_path.read_bytes()
    intents[-1]["candidate_id"] = "DOES-NOT-EXIST"
    with pytest.raises(ReviewError):
        prepare(engine, session, option, intents)
    assert session._journal_path.read_bytes() == before
    assert session.summary()["journal_event_count"] == 0


@pytest.mark.parametrize("stage", ["before_journal", "after_journal", "before_cache"])
def test_batch_failure_windows_recover_without_partial_publication(
    tmp_path, eja02_design, stage
):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    preview = prepare(engine, session, option, intents)

    def failure_hook(at):
        if at == stage:
            raise RuntimeError("injected batch failure")

    with pytest.raises(RuntimeError):
        apply(engine, session, preview, failure_hook=failure_hook)
    reopened = EngineeringReviewSession.open(session.workspace.path)
    assert reopened.summary()["journal_event_count"] == (
        0 if stage == "before_journal" else 3
    )
    assert len(apply(engine, reopened, preview)) == 3
    assert reopened.summary()["journal_event_count"] == 3


def test_batch_changed_intent_with_same_identity_is_a_conflict(tmp_path, eja02_design):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    preview = prepare(engine, session, option, intents)
    intents[0]["action"] = "REJECT"
    changed = engine.preview_batch(
        session,
        option,
        intents[:1],
        batch_id=preview.batch_id,
        actor="designer",
        reason="different intent",
    )
    apply(engine, session, preview)
    with pytest.raises(ReviewError):
        apply(engine, session, changed)
    assert session.summary()["journal_event_count"] == 3


def test_stale_batch_is_rejected_after_competing_single_review(tmp_path, eja02_design):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    preview = prepare(engine, session, option, intents)
    other = EngineeringReviewSession.open(session.workspace.path)
    other.apply_decision(
        other.preview_decision(
            option,
            intents[0]["candidate_id"],
            "REJECT",
            actor="other",
            reason="competing decision",
        )
    )
    with pytest.raises(ReviewError):
        apply(engine, session, preview)
    assert (
        EngineeringReviewSession.open(session.workspace.path).summary()[
            "journal_event_count"
        ]
        == 1
    )


def test_expired_or_unapproved_batch_does_not_write(tmp_path, eja02_design):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    preview = prepare(
        engine,
        session,
        option,
        intents,
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    with pytest.raises(ReviewError):
        apply(engine, session, preview)
    current = prepare(engine, session, option, intents)
    with pytest.raises(ReviewError):
        engine.apply_batch(
            session, current, approved_digest="0" * 64, approved_by="designer"
        )
    assert session.summary()["journal_event_count"] == 0


def test_duplicate_candidate_intents_are_rejected_before_publication(
    tmp_path, eja02_design
):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    with pytest.raises(ReviewError):
        prepare(engine, session, option, [intents[0], intents[0]])
    assert session.summary()["journal_event_count"] == 0


def test_same_batch_concurrent_retry_publishes_one_complete_batch(
    tmp_path, eja02_design
):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    preview = prepare(engine, session, option, intents)
    other = EngineeringReviewSession.open(session.workspace.path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(apply, engine, owner, preview) for owner in (session, other)
        ]
        results = [future.result(timeout=30) for future in futures]
    assert results[0] == results[1]
    assert (
        EngineeringReviewSession.open(session.workspace.path).summary()[
            "journal_event_count"
        ]
        == 3
    )


def test_forged_transaction_with_recomputed_digest_cannot_bypass_domain_replay(
    tmp_path, eja02_design
):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    preview = prepare(engine, session, option, intents)
    preview.transactions[-1]["after"]["candidate_objects"][0]["design_reason"] = (
        "FORGED"
    )
    forged = replace(preview, content_digest=fingerprint(preview.basis()))
    with pytest.raises(ReviewError):
        apply(engine, session, forged)
    assert session.summary()["journal_event_count"] == 0


def test_actual_research_candidate_hard_gates_still_block_batch_accept(
    tmp_path, eja02_design
):
    engine = api()
    session = EngineeringReviewSession.open(
        _workspace(tmp_path, eja02_design, review_ready=False)
    )
    option = session.options()[0]
    candidate = session.scenario(option).candidate_objects[0].candidate_id
    with pytest.raises(ReviewError):
        prepare(
            engine, session, option, [{"candidate_id": candidate, "action": "ACCEPT"}]
        )
    assert session.summary()["journal_event_count"] == 0


def test_batch_does_not_bypass_a_registered_unified_command_transaction(
    tmp_path, eja02_design
):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    from tests.commands.test_working_project import execute, service

    managed = service(tmp_path, eja02_design, path=session.workspace.path)
    result, _, _ = execute(managed, "project.migrate_review", {})
    assert result.status == "SUCCEEDED", result.to_record()
    assert (session.workspace.path / "review/command_execution.sqlite").is_file()
    with pytest.raises(ReviewError, match="command"):
        prepare(engine, session, option, intents)
    assert session.summary()["journal_event_count"] == 0


def test_same_batch_id_cannot_be_reused_for_only_a_published_prefix(
    tmp_path, eja02_design
):
    engine = api()
    session, option, intents = session_and_intents(tmp_path, eja02_design)
    preview = prepare(engine, session, option, intents)
    apply(engine, session, preview)
    truncated = replace(preview, transactions=preview.transactions[:1])
    truncated = replace(truncated, content_digest=fingerprint(truncated.basis()))
    with pytest.raises(ReviewError):
        apply(engine, session, truncated)
    assert session.summary()["journal_event_count"] == 3
