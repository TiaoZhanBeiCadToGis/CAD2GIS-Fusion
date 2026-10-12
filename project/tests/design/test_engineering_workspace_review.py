from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from cad2gis.design.engineering_scoring import load_candidate_scoring_policy
from cad2gis.design.engineering_workspace import write_engineering_workspace
from cad2gis.design.engineering_workspace_adapter import (
    EngineeringOptionArtifacts,
    build_engineering_options,
)
from cad2gis.design.models import ConstraintResult, ConstraintStatus, Scenario
from cad2gis.design.review import ReviewError
from cad2gis.design.unified_pipeline import (
    UnifiedDesignRequest,
    run_unified_assisted_design,
)
from tests.design.test_candidate_evidence import (
    CONFIG,
    NOW,
    eja02_reuse_scenario,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = PROJECT_ROOT / "config" / "design" / "eja02_candidate_scoring_v1.yaml"


def _review_api():
    try:
        from cad2gis.design.engineering_workspace_review import (
            EngineeringReviewPreview,
            EngineeringReviewSession,
        )
    except ModuleNotFoundError:
        pytest.fail("Task 3 engineering review session is not implemented")
    return EngineeringReviewPreview, EngineeringReviewSession


@pytest.fixture(scope="module")
def eja02_design():
    result = run_unified_assisted_design(
        UnifiedDesignRequest("EJA02-MRJ02", eja02_reuse_scenario(), CONFIG, NOW)
    )
    options = build_engineering_options(
        result, load_candidate_scoring_policy(POLICY_PATH)
    )
    return result, options


def _source(path: Path) -> Path:
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE marker (value TEXT)")
        connection.execute("INSERT INTO marker VALUES ('SOURCE')")
    return path


def _review_ready_options(
    options: tuple[EngineeringOptionArtifacts, ...], *, candidate_count: int = 3
) -> tuple[EngineeringOptionArtifacts, ...]:
    shared_ids = set.intersection(
        *(
            {candidate.candidate_id for candidate in item.scenario.candidate_objects}
            for item in options
        )
    )
    selected_ids = set(sorted(shared_ids)[:candidate_count])
    assert len(selected_ids) == candidate_count
    prepared: list[EngineeringOptionArtifacts] = []
    for artifacts in options:
        scenario = Scenario.from_record(artifacts.scenario.to_record())
        scenario.candidate_objects = [
            candidate
            for candidate in scenario.candidate_objects
            if candidate.candidate_id in selected_ids
        ]
        scenario.candidate_relations = []
        for index, candidate in enumerate(scenario.candidate_objects):
            candidate.source_objects = [f"SYNTHETIC-REVIEW-SOURCE:{index}"]
            candidate.constraint_results = [
                ConstraintResult(
                    rule_id="SYNTHETIC-REVIEW-GATE",
                    status=ConstraintStatus.PASS,
                    hard_constraint=True,
                    message="Synthetic review lifecycle fixture.",
                )
            ]
        prepared.append(replace(artifacts, scenario=scenario))
    return tuple(prepared)


def _workspace(
    tmp_path: Path,
    eja02_design,
    *,
    review_ready: bool = True,
) -> Path:
    result, options = eja02_design
    if review_ready:
        options = _review_ready_options(options)
    package = write_engineering_workspace(
        result,
        options,
        _source(tmp_path / "source.gpkg"),
        tmp_path / "workspace",
        output_crs="EPSG:4326",
        generated_at=datetime(2026, 10, 12, 9, 0, tzinfo=timezone.utc),
    )
    return package.path


def _candidate_ids(session, option_key: str) -> list[str]:
    scenario = session.scenario(option_key)
    return [candidate.candidate_id for candidate in scenario.candidate_objects]


def test_review_lifecycle_preview_apply_needs_information_reject_and_undo(
    tmp_path: Path, eja02_design
) -> None:
    preview_type, session_type = _review_api()
    workspace = _workspace(tmp_path, eja02_design)
    journal = workspace / "review" / "review_journal.jsonl"
    session = session_type.open(workspace)
    option_key = session.options()[0]
    session.select_option(option_key)
    first, second, third = _candidate_ids(session, option_key)
    before = journal.read_bytes()

    preview = session.preview_decision(
        option_key,
        first,
        "ACCEPT",
        actor="designer-a",
        reason="Evidence checked for the review fixture.",
    )
    assert isinstance(preview, preview_type)
    assert journal.read_bytes() == before
    accepted = session.apply_decision(preview)
    assert accepted["revision_after"] == 1

    rejected = session.apply_decision(
        session.preview_decision(
            option_key,
            second,
            "REJECT",
            actor="designer-a",
            reason="Rejected in the review fixture.",
        )
    )
    assert rejected["revision_after"] == 2
    needs_information = session.apply_decision(
        session.preview_decision(
            option_key,
            third,
            "NEEDS_INFORMATION",
            actor="designer-a",
            reason="A permit fact is still missing.",
            missing_information=("PERMIT_INPUT",),
            responsible_role="SURVEY_TEAM",
        )
    )
    assert session.summary()["workspace_state"] == "REVIEWED"
    assert session.summary()["journal_event_count"] == 3

    undone = session.undo_decision(
        option_key,
        third,
        needs_information["decision_id"],
        actor="designer-a",
        reason="Reopen after new evidence arrived.",
    )
    assert undone["undo_of"] == needs_information["decision_id"]
    assert session.summary()["workspace_state"] == "IN_REVIEW"
    assert session.summary()["journal_event_count"] == 4
    assert len(journal.read_text(encoding="utf-8").splitlines()) == 4
    state_path = session.save_review_state()
    state = json.loads(state_path.read_text(encoding="utf-8"))
    assert state["workspace_state"] == "IN_REVIEW"
    assert state["selected_option_key"] == option_key


def test_review_rejects_blank_audit_fields_and_hard_unverifiable_accept(
    tmp_path: Path, eja02_design
) -> None:
    _, session_type = _review_api()
    workspace = _workspace(tmp_path, eja02_design, review_ready=False)
    session = session_type.open(workspace)
    option_key = session.options()[0]
    candidate_id = _candidate_ids(session, option_key)[0]

    with pytest.raises((ReviewError, ValueError)):
        session.preview_decision(
            option_key,
            candidate_id,
            "REJECT",
            actor="",
            reason="Reason",
        )
    with pytest.raises(ReviewError, match="Blocking hard constraint"):
        session.preview_decision(
            option_key,
            candidate_id,
            "ACCEPT",
            actor="designer-a",
            reason="Attempted accept with unresolved route evidence.",
        )


def test_review_preview_is_session_revision_and_workspace_bound(
    tmp_path: Path, eja02_design
) -> None:
    _, session_type = _review_api()
    workspace = _workspace(tmp_path, eja02_design)
    session = session_type.open(workspace)
    option_key = session.options()[0]
    first, second, _ = _candidate_ids(session, option_key)
    stale = session.preview_decision(
        option_key,
        first,
        "REJECT",
        actor="designer-a",
        reason="First preview becomes stale.",
    )
    session.apply_decision(
        session.preview_decision(
            option_key,
            second,
            "REJECT",
            actor="designer-a",
            reason="Commit another candidate first.",
        )
    )
    with pytest.raises(ReviewError) as exc:
        session.apply_decision(stale)
    assert exc.value.code == "REVIEW_REVISION_CONFLICT"

    reopened = session_type.open(workspace)
    with pytest.raises(ReviewError) as exc:
        reopened.apply_decision(stale)
    assert exc.value.code == "REVIEW_PREVIEW_SESSION_MISMATCH"


def test_concurrent_session_journal_change_and_workspace_change_are_detected(
    tmp_path: Path, eja02_design
) -> None:
    _, session_type = _review_api()
    workspace = _workspace(tmp_path, eja02_design)
    first_session = session_type.open(workspace)
    second_session = session_type.open(workspace)
    option_key = first_session.options()[0]
    first, second, _ = _candidate_ids(first_session, option_key)

    first_session.apply_decision(
        first_session.preview_decision(
            option_key,
            first,
            "REJECT",
            actor="designer-a",
            reason="First session wins the revision.",
        )
    )
    with pytest.raises(ReviewError) as exc:
        second_session.apply_decision(
            second_session.preview_decision(
                option_key,
                second,
                "REJECT",
                actor="designer-b",
                reason="Second session has stale journal evidence.",
            )
        )
    assert exc.value.code == "REVIEW_JOURNAL_CONFLICT"

    current = session_type.open(workspace)
    immutable = next((workspace / "candidates" / "options").rglob("scorecard.json"))
    immutable.write_text(immutable.read_text(encoding="utf-8") + " ", encoding="utf-8")
    candidate_id = _candidate_ids(current, current.options()[0])[1]
    preview = current.preview_decision(
        current.options()[0],
        candidate_id,
        "REJECT",
        actor="designer-a",
        reason="Workspace mutation must block the commit.",
    )
    with pytest.raises(ReviewError) as exc:
        current.apply_decision(preview)
    assert exc.value.code == "REVIEW_WORKSPACE_CONFLICT"


def test_same_candidate_id_is_isolated_by_option_scope(
    tmp_path: Path, eja02_design
) -> None:
    _, session_type = _review_api()
    workspace = _workspace(tmp_path, eja02_design)
    session = session_type.open(workspace)
    first_option, second_option = session.options()[:2]
    shared = sorted(
        set(_candidate_ids(session, first_option))
        & set(_candidate_ids(session, second_option))
    )[0]

    session.apply_decision(
        session.preview_decision(
            first_option,
            shared,
            "REJECT",
            actor="designer-a",
            reason="Reject only this option-scoped candidate.",
        )
    )

    first_status = next(
        item.design_status.value
        for item in session.scenario(first_option).candidate_objects
        if item.candidate_id == shared
    )
    second_status = next(
        item.design_status.value
        for item in session.scenario(second_option).candidate_objects
        if item.candidate_id == shared
    )
    assert first_status == "REJECTED"
    assert second_status == "CANDIDATE"


def test_open_replays_journal_and_repairs_stale_state_caches(
    tmp_path: Path, eja02_design
) -> None:
    _, session_type = _review_api()
    workspace = _workspace(tmp_path, eja02_design)
    session = session_type.open(workspace)
    option_key = session.options()[0]
    candidate_id = _candidate_ids(session, option_key)[0]
    session.apply_decision(
        session.preview_decision(
            option_key,
            candidate_id,
            "REJECT",
            actor="designer-a",
            reason="Create an authoritative journal event.",
        )
    )

    state_path = workspace / "review" / "review_state.json"
    state_path.write_text(
        json.dumps(
            {
                "workspace_state": "GENERATED",
                "selected_option_key": None,
                "revision": 0,
            }
        ),
        encoding="utf-8",
    )
    manifest_path = workspace / "workspace_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["workspace_state"] = "GENERATED"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    reopened = session_type.open(workspace)

    assert reopened.summary()["workspace_state"] == "IN_REVIEW"
    assert reopened.summary()["journal_event_count"] == 1
    repaired_state = json.loads(state_path.read_text(encoding="utf-8"))
    repaired_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert repaired_state["workspace_state"] == "IN_REVIEW"
    assert repaired_manifest["workspace_state"] == "IN_REVIEW"
    assert "REVIEW_STATE_CACHE_REPAIRED" in reopened.summary()["warnings"]

