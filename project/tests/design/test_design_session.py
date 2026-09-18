from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import threading
from dataclasses import replace

import pytest

from cad2gis.design.drop_routing import generate_drop_scenario
from cad2gis.design.gap_analysis import analyze_engineering_gaps
from cad2gis.design.gaps import GapKind
from cad2gis.design.qgis_adapter import QgisReviewRequest
from cad2gis.design.review import ReviewError
from cad2gis.design.session import PersistentReviewSession
from cad2gis.design.writers import write_candidate_package

from .test_network_graph import routing_profile, supported_package


def _candidate_package(tmp_path, *, input_version="input-v1"):
    facts = supported_package()
    if input_version != facts.manifest.conversion_run_id:
        facts = replace(
            facts,
            manifest=replace(facts.manifest, conversion_run_id=input_version),
        )
    profile = routing_profile()
    inventory = analyze_engineering_gaps(facts, profile)
    gap = next(
        item for item in inventory.gaps if item.kind is GapKind.UNCONNECTED_PREMISE
    )
    scenario = generate_drop_scenario(facts, inventory, [gap.gap_id], profile)
    directory = tmp_path / f"candidates-{input_version}"
    write_candidate_package(
        [scenario], directory, sample_kind="SYNTHETIC_TEST", output_crs="EPSG:32631"
    )
    return directory, scenario


def _request(scenario, action="ACCEPT", **overrides):
    candidate = scenario.candidate_objects[0]
    values = {
        "scenario_id": scenario.scenario_id,
        "candidate_id": candidate.candidate_id,
        "action": action,
        "actor": "TL",
        "reason": "Reviewed candidate evidence and hard constraints.",
        "expected_input_version": scenario.input_version,
        "expected_rule_version": scenario.rule_version,
    }
    values.update(overrides)
    return QgisReviewRequest(**values)


def test_persistent_session_reloads_append_only_review_journal(tmp_path):
    candidate_path, scenario = _candidate_package(tmp_path)
    journal = tmp_path / "review-journal.json"
    session = PersistentReviewSession.open(candidate_path, journal)

    preview = session.preview(_request(scenario))
    assert preview["revision"] == 0
    assert not journal.exists()
    transaction = session.apply(_request(scenario), expected_revision=0)
    reopened = PersistentReviewSession.open(candidate_path, journal)
    summary = reopened.summary()

    assert transaction["revision_after"] == 1
    assert summary["approved"] == 1
    assert summary["journal_transaction_count"] == 1
    assert summary["revisions"] == {scenario.scenario_id: 1}
    payload = json.loads(journal.read_text(encoding="utf-8"))
    assert payload["transactions"][0]["decision_id"] == transaction["decision_id"]


def test_reopened_session_can_undo_using_original_persisted_decision_id(tmp_path):
    candidate_path, scenario = _candidate_package(tmp_path)
    journal = tmp_path / "review-journal.json"
    session = PersistentReviewSession.open(candidate_path, journal)
    accepted = session.apply(_request(scenario), expected_revision=0)
    reopened = PersistentReviewSession.open(candidate_path, journal)
    undo = _request(
        scenario,
        "UNDO",
        decision_id=accepted["decision_id"],
        reason="Undo the last active decision after a second review.",
    )

    reverted = reopened.apply(undo, expected_revision=1)
    final = PersistentReviewSession.open(candidate_path, journal).summary()

    assert reverted["undo_of"] == accepted["decision_id"]
    assert final["candidate"] == 1
    assert final["approved"] == 0
    assert final["journal_transaction_count"] == 2


def test_session_rejects_journal_reuse_for_another_candidate_package(tmp_path):
    first_path, first_scenario = _candidate_package(tmp_path, input_version="input-v1")
    journal = tmp_path / "review-journal.json"
    PersistentReviewSession.open(first_path, journal).apply(
        _request(first_scenario), expected_revision=0
    )
    second_path, _second_scenario = _candidate_package(
        tmp_path, input_version="input-v2"
    )

    with pytest.raises(ReviewError, match="version|package"):
        PersistentReviewSession.open(second_path, journal)


def test_tampered_persisted_transaction_is_rejected_on_replay(tmp_path):
    candidate_path, scenario = _candidate_package(tmp_path)
    journal = tmp_path / "review-journal.json"
    PersistentReviewSession.open(candidate_path, journal).apply(
        _request(scenario), expected_revision=0
    )
    payload = json.loads(journal.read_text(encoding="utf-8"))
    payload["transactions"][0]["after"]["input_version"] = "forged"
    journal.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ReviewError, match="transaction|version|replay"):
        PersistentReviewSession.open(candidate_path, journal)


def test_failed_journal_write_does_not_commit_in_memory_review(monkeypatch, tmp_path):
    candidate_path, scenario = _candidate_package(tmp_path)
    journal = tmp_path / "review-journal.json"
    session = PersistentReviewSession.open(candidate_path, journal)

    def fail_write(*_args, **_kwargs):
        raise OSError("simulated journal failure")

    monkeypatch.setattr("cad2gis.design.session._atomic_json", fail_write)
    with pytest.raises(OSError, match="simulated journal failure"):
        session.apply(_request(scenario), expected_revision=0)

    assert session.summary()["candidate"] == 1
    assert session.summary()["approved"] == 0
    assert not journal.exists()


def test_open_session_rejects_candidate_package_changed_before_commit(tmp_path):
    candidate_path, scenario = _candidate_package(tmp_path)
    journal = tmp_path / "review-journal.json"
    session = PersistentReviewSession.open(candidate_path, journal)
    with (candidate_path / "design_summary.json").open("ab") as stream:
        stream.write(b" ")

    with pytest.raises(ReviewError, match="candidate package|changed|hash"):
        session.apply(_request(scenario), expected_revision=0)

    assert not journal.exists()
    assert session.summary()["candidate"] == 1


def test_stale_open_session_cannot_overwrite_newer_journal(tmp_path):
    candidate_path, scenario = _candidate_package(tmp_path)
    journal = tmp_path / "review-journal.json"
    first = PersistentReviewSession.open(candidate_path, journal)
    stale = PersistentReviewSession.open(candidate_path, journal)
    first.apply(_request(scenario), expected_revision=0)

    with pytest.raises(ReviewError, match="journal changed|reload"):
        stale.apply(_request(scenario), expected_revision=0)

    reopened = PersistentReviewSession.open(candidate_path, journal)
    assert reopened.summary()["approved"] == 1
    assert reopened.summary()["journal_transaction_count"] == 1


def test_simultaneous_sessions_cannot_both_commit_over_same_revision(
    tmp_path, monkeypatch
):
    candidate_path, scenario = _candidate_package(tmp_path)
    journal = tmp_path / "review-journal.json"
    sessions = [
        PersistentReviewSession.open(candidate_path, journal),
        PersistentReviewSession.open(candidate_path, journal),
    ]
    barrier = threading.Barrier(2)
    import cad2gis.design.session as session_module

    real_atomic_json = session_module._atomic_json

    def synchronized_write(*args, **kwargs):
        try:
            barrier.wait(timeout=0.5)
        except threading.BrokenBarrierError:
            pass
        return real_atomic_json(*args, **kwargs)

    monkeypatch.setattr(session_module, "_atomic_json", synchronized_write)

    def commit(session):
        try:
            return session.apply(_request(scenario), expected_revision=0)
        except ReviewError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(commit, sessions))

    assert sum(isinstance(item, dict) for item in outcomes) == 1
    assert sum(isinstance(item, ReviewError) for item in outcomes) == 1
    reopened = PersistentReviewSession.open(candidate_path, journal)
    assert reopened.summary()["journal_transaction_count"] == 1
