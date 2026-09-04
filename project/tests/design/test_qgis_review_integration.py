"""Real writer/service integration; all records are SYNTHETIC_TEST, never final."""
from importlib import import_module
import json

import pytest
from shapely.geometry import Point

from cad2gis.design.models import (
    CandidateObject, CandidateRelation, ConstraintResult, Scenario, ScoreBreakdown,
)
from cad2gis.design.writers import write_candidate_package


def fixture_package(path, *, relative=False, blocked=False, empty=False):
    def common(cid):
        return dict(scenario_id="s", candidate_id=cid, candidate_kind="DESIGN_CANDIDATE",
                    source_objects=["source-" + cid], generation_rule="SYNTHETIC_TEST",
                    design_reason="仅合成验证", input_version="test-input-v1",
                    rule_version="test-rule-v1", confidence=0.8,
                    constraint_results=[ConstraintResult(
                        "test-evidence", "FAIL" if blocked else "PASS", True,
                        candidate_ids=[cid], details={"evidence_ref": "synthetic-only"})])
    scenario = Scenario(
        scenario_id="s", mode="COMPLETION",
        spatial_status="RELATIVE_SPACE" if relative else "GEOREFERENCED",
        input_version="test-input-v1", rule_version="test-rule-v1",
        input_manifest_ref="SYNTHETIC_TEST/manifest", profile="SYNTHETIC_TEST",
        candidate_objects=[CandidateObject(
            **common(cid), feature_type="BOITE", original_geometry=Point(1, 2),
            proposed_geometry=Point(3, 4), attributes={"CAPACITE": None})
            for cid in ("box", "other", "choice")],
        candidate_relations=[CandidateRelation(
            **common("link"), relation_type="TEST_LINK",
            source_object_id="box", target_object_id="other")],
        metadata={"sample_kind": "SYNTHETIC_TEST"})
    write_candidate_package(
        [] if empty else [scenario], path, sample_kind="SYNTHETIC_TEST",
        output_crs=None if relative else "EPSG:4326",
        evidence={} if empty else {"s": {"box": [{"reference": "synthetic-only"}]}},
        scores={} if empty else {"s": ScoreBreakdown(components={"coverage": None}, eligible=False)},
        alternatives={} if empty else {"s": {"choice": ["box", "other"]}})
    return path


@pytest.fixture
def session(tmp_path):
    try:
        api = import_module("qgis_plugin.cad2gis_design.plugin")
    except ModuleNotFoundError as exc:
        if not exc.name.startswith("qgis_plugin"):
            raise
        pytest.fail("Task5 ReviewSession implementation missing")
    result = api.ReviewSession()
    assert result.load(fixture_package(tmp_path / "package"))
    return result


def prepare(session, action, **kwargs):
    return session.prepare(action, actor="synthetic-reviewer", reason="仅合成测试", **kwargs)


def test_load_payload_navigation_and_readonly_preview(session):
    payload = session.payload()
    assert payload["sample_kind"] == "SYNTHETIC_TEST"
    assert payload["publication_status"] == "NOT_PUBLISHED"
    assert payload["scenario"]["input_version"] == "test-input-v1"
    assert payload["output_crs"] == "EPSG:4326" and payload["map_allowed"]
    assert payload["evidence"] == [{"reference": "synthetic-only"}]
    assert payload["score"]["components"]["coverage"] is None
    before = session.snapshot()
    proposal = prepare(session, "ACCEPT")
    assert proposal.impact["after"]["candidate_objects"][0]["design_status"] == "APPROVED"
    assert session.snapshot() == before and not session.dirty
    assert session.navigate(1)["candidate_id"] == "other"
    assert session.navigate(-1)["candidate_id"] == "box"
    assert session.navigate(-1) is None
    session.select("s", "choice")
    assert [c["candidate_id"] for c in session.payload()["alternatives"]] == ["box", "other"]
    with pytest.raises(ValueError, match="AMBIGUOUS"):
        prepare(session, "ACCEPT")
    session.select("s", "other")
    assert session.payload()["candidate_id"] == "other"


@pytest.mark.parametrize(("action", "kwargs", "status"), [
    ("ACCEPT", {}, "APPROVED"), ("REJECT", {}, "REJECTED"),
    ("NEEDS_INFORMATION", {"missing_information": ["缺少证据"], "responsible_role": "GIS审核"}, "NEEDS_INFORMATION"),
    ("MODIFY", {"changes_json": '{"attributes":{"note":"test"}}'}, "REVIEWED"),
])
def test_actions_delegate_and_undo_restores_whole_scenario(session, action, kwargs, status):
    before = session.snapshot()["scenarios"]
    proposal = prepare(session, action, **kwargs)
    event = session.apply(proposal)
    assert session.payload()["candidate"]["design_status"] == status and session.dirty
    assert event["actor"] == "synthetic-reviewer"
    if action in {"MODIFY", "REJECT"}:
        assert set(event["invalidated_candidate_ids"]) == {"box", "other", "link"}
    if action == "MODIFY":
        with pytest.raises(ValueError, match="revalidation"):
            prepare(session, "ACCEPT")
    undo = session.apply(prepare(session, "UNDO"))
    assert undo["undo_of"] == event["decision_id"]
    assert session.snapshot()["scenarios"] == before
    assert len(session.snapshot()["history"]["s"]) == 2


def test_undo_uses_last_active_transaction_and_current_revision(session):
    first = session.apply(prepare(session, "NEEDS_INFORMATION", missing_information=["test"], responsible_role="test"))
    session.select("s", "other")
    second = session.apply(prepare(session, "NEEDS_INFORMATION", missing_information=["test"], responsible_role="test"))
    session.select("s", "box")
    with pytest.raises(ValueError, match="last active"):
        prepare(session, "UNDO")
    session.select("s", "other")
    assert session.apply(prepare(session, "UNDO"))["undo_of"] == second["decision_id"]
    session.select("s", "box")
    pending = prepare(session, "UNDO")
    assert pending.revision == 3
    assert session.apply(pending)["undo_of"] == first["decision_id"]
    with pytest.raises(ValueError):
        session.apply(pending)


@pytest.mark.parametrize("changes", [
    '{"design_status":"APPROVED"}', '{"attributes":{"CODE":"forged"}}',
    '{"original_geometry_wkb":null}', '{"attributes":{"v":NaN}}',
    '{"attributes":{},"attributes":{"v":2}}', '[]', '{}',
])
def test_modify_json_rejects_forbidden_or_ambiguous_data_without_changes(session, changes):
    before = session.snapshot()
    with pytest.raises(ValueError):
        prepare(session, "MODIFY", changes_json=changes)
    assert session.snapshot() == before


def test_identity_and_stale_versions_are_not_bypassed(session):
    with pytest.raises(ValueError):
        session.prepare("ACCEPT", actor="", reason="")
    pending = prepare(session, "ACCEPT")
    pending.request.expected_input_version = "wrong-version"
    with pytest.raises(ValueError, match="version"):
        session.apply(pending)
    assert not session.dirty


def test_hard_constraints_and_relative_space(session, tmp_path):
    session.load(fixture_package(tmp_path / "blocked", relative=True, blocked=True))
    payload = session.payload()
    assert not payload["map_allowed"] and payload["output_crs"] is None
    assert payload["current_geometry"] and payload["proposed_geometry"]
    with pytest.raises(ValueError, match="hard constraint"):
        prepare(session, "ACCEPT")


def test_bad_reload_and_cancel_keep_unsaved_session_and_selection(session, tmp_path):
    session.apply(prepare(session, "ACCEPT"))
    before = session.snapshot()
    with pytest.raises((ValueError, OSError)):
        session.load(tmp_path / "missing", confirm_discard=lambda: True)
    assert session.snapshot() == before
    assert not session.load(tmp_path / "package")
    assert not session.load(tmp_path / "package", confirm_discard=lambda: False)
    assert not session.close(confirm_discard=lambda: False)
    assert session.snapshot() == before and session.payload()["candidate_id"] == "box"
    assert session.close(confirm_discard=lambda: True)
    assert not session.loaded


def test_saved_audit_is_complete_exclusive_and_tracks_new_unsaved_events(session, tmp_path):
    session.apply(prepare(session, "ACCEPT"))
    path = tmp_path / "audit.json"
    session.save_audit(path)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == session.snapshot()
    assert saved["publication_status"] == "NOT_PUBLISHED"
    assert saved["sample_kind"] == "SYNTHETIC_TEST"
    assert saved["versions"][0]["rule_version"] == "test-rule-v1"
    assert saved["history"]["s"][0]["after"] == saved["scenarios"][0]
    assert not session.dirty
    session.apply(prepare(session, "UNDO"))
    with pytest.raises(FileExistsError):
        session.save_audit(path)
    assert session.dirty and json.loads(path.read_text(encoding="utf-8")) == saved
    with pytest.raises(OSError):
        session.save_audit(tmp_path / "missing" / "audit.json")
    assert session.dirty


def test_reload_rejects_old_pending_request_even_when_revision_matches(session, tmp_path):
    old = prepare(session, "ACCEPT")
    assert session.load(tmp_path / "package")
    with pytest.raises(ValueError, match="session"):
        session.apply(old)
    assert not session.dirty
    assert session.load(fixture_package(tmp_path / "empty", empty=True))
    assert session.payload() is None and session.scenarios() == []


def test_session_loads_versioned_package(tmp_path):
    path = fixture_package(tmp_path / "package")
    try:
        api = import_module("qgis_plugin.cad2gis_design.plugin")
    except ModuleNotFoundError as exc:
        if not exc.name.startswith("qgis_plugin"):
            raise
        pytest.fail("Task5 ReviewSession implementation missing")
    session = api.ReviewSession()
    assert session.load(path)
    assert session.payload()["candidate_id"] == "box"
    session.apply(prepare(session, "ACCEPT"))
    assert session.payload()["candidate"]["design_status"] == "APPROVED"


def test_audit_snapshot_cannot_mutate_package_evidence_or_versions(session):
    before = json.loads(json.dumps(session.snapshot()))
    detached = session.snapshot()
    detached["evidence"]["s"]["box"].clear()
    detached["versions"][0]["input_version"] = "forged"
    detached["alternatives"]["s"]["choice"].clear()
    detached["source_package_manifest"]["files"].clear()
    assert session.snapshot() == before


def test_geometry_and_relation_modify_are_explicit_and_reversible(session):
    before = session.snapshot()["scenarios"]
    changes = json.dumps({"proposed_geometry_wkb": Point(8, 9).wkb_hex})
    session.apply(prepare(session, "MODIFY", changes_json=changes))
    assert session.payload()["candidate"]["proposed_geometry_wkb"] == Point(8, 9).wkb_hex
    assert session.payload()["candidate"]["original_geometry_wkb"] == Point(1, 2).wkb_hex
    session.apply(prepare(session, "UNDO"))
    assert session.snapshot()["scenarios"] == before
    session.select("s", "link")
    session.apply(prepare(session, "MODIFY", changes_json='{"target_object_id":"choice"}'))
    assert session.payload()["candidate"]["target_object_id"] == "choice"
    session.apply(prepare(session, "UNDO"))
    assert session.snapshot()["scenarios"] == before


def test_reloading_confirmed_discards_only_after_confirmation(session, tmp_path):
    session.apply(prepare(session, "ACCEPT"))
    assert session.load(tmp_path / "package", confirm_discard=lambda: True)
    assert session.payload()["candidate"]["design_status"] == "CANDIDATE"
    assert session.snapshot()["history"] == {"s": []} and not session.dirty


def test_multi_scenario_selection_does_not_mix_same_candidate_ids(session, tmp_path):
    from cad2gis.design.models import Scenario
    first = Scenario.from_record(session.snapshot()["scenarios"][0])
    second = Scenario.from_record(first.to_record())
    second.scenario_id = "s2"
    for candidate in [*second.candidate_objects, *second.candidate_relations]:
        candidate.scenario_id = "s2"
    write_candidate_package([first, second], tmp_path / "multi", sample_kind="SYNTHETIC_TEST", output_crs="EPSG:4326")
    session.load(tmp_path / "multi")
    session.select("s2", "box")
    session.apply(prepare(session, "ACCEPT"))
    session.select("s", "box")
    assert session.payload()["candidate"]["design_status"] == "CANDIDATE"
    assert session.snapshot()["revisions"] == {"s": 0, "s2": 1}


def test_save_requires_json_and_keeps_history_dirty(session, tmp_path):
    session.apply(prepare(session, "ACCEPT"))
    with pytest.raises(ValueError, match="json"):
        session.save_audit(tmp_path / "audit.txt")
    assert not (tmp_path / "audit.txt").exists() and session.dirty


def test_cancelled_plugin_unload_signals_host_failure_without_removing_resources():
    from types import SimpleNamespace
    api = import_module("qgis_plugin.cad2gis_design.plugin")
    removed = []
    dock = SimpleNamespace(close=lambda: False)
    plugin = api.DesignReviewPlugin(SimpleNamespace(removeDockWidget=removed.append))
    plugin.dock = dock
    plugin.action = object()
    action = plugin.action
    with pytest.raises(RuntimeError, match="未保存"):
        plugin.unload()
    assert plugin.dock is dock and plugin.action is action and not removed
