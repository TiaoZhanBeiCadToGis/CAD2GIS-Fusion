import hashlib

import pytest

from cad2gis.design.engineering_workspace_review import EngineeringReviewSession
from cad2gis.design.review import ReviewError
from tests.design.test_engineering_workspace_review import _workspace
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414 -- export pytest fixture
)


def files(path):
    return {
        str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in path.rglob("*")
        if p.is_file()
    }


def test_readonly_review_open_and_preview_have_no_side_effects(tmp_path, eja02_design):
    path = _workspace(tmp_path, eja02_design)
    original = files(path)
    session = EngineeringReviewSession.open(path, writable=False)
    option = session.options()[0]
    candidate = session.scenario(option).candidate_objects[0].candidate_id
    preview = session.preview_decision(
        option, candidate, "ACCEPT", actor="designer", reason="logical review"
    )
    prepared = session.prepare_transaction(preview)
    assert prepared["request"] == preview.request
    assert files(path) == original
    with pytest.raises(ReviewError):
        session.apply_decision(preview)


def test_prepared_transaction_preserves_audit_id_for_durable_recovery(
    tmp_path, eja02_design
):
    path = _workspace(tmp_path, eja02_design)
    readonly = EngineeringReviewSession.open(path, writable=False)
    option = readonly.options()[0]
    candidate = readonly.scenario(option).candidate_objects[0].candidate_id
    old = readonly.preview_decision(
        option, candidate, "ACCEPT", actor="designer", reason="logical review"
    )
    prepared = readonly.prepare_transaction(old)
    writer = EngineeringReviewSession.open(path)
    current = writer.preview_decision(
        option, candidate, "ACCEPT", actor="designer", reason="logical review"
    )
    result = writer.apply_decision(current, prepared_transaction=prepared)
    assert result == prepared
    reopened = EngineeringReviewSession.open(path, writable=False)
    assert reopened.summary()["journal_event_count"] == 1


def test_modify_patch_is_transmitted_instead_of_becoming_accept(tmp_path, eja02_design):
    path = _workspace(tmp_path, eja02_design)
    session = EngineeringReviewSession.open(path)
    option = session.options()[0]
    candidate = session.scenario(option).candidate_objects[0].candidate_id
    preview = session.preview_decision(
        option,
        candidate,
        "MODIFY",
        actor="designer",
        reason="manual correction",
        proposed_changes={"attributes": {"design_note": "checked"}},
    )
    result = session.apply_decision(preview)
    assert result["request"]["proposed_changes"] == {
        "attributes": {"design_note": "checked"}
    }
    assert result["requires_revalidation"]
    assert (
        session.scenario(option).candidate_objects[0].attributes["design_note"]
        == "checked"
    )


def test_prepared_transaction_cannot_substitute_another_intent(tmp_path, eja02_design):
    path = _workspace(tmp_path, eja02_design)
    session = EngineeringReviewSession.open(path)
    option = session.options()[0]
    candidates = session.scenario(option).candidate_objects
    first = session.preview_decision(
        option, candidates[0].candidate_id, "ACCEPT", actor="designer", reason="review"
    )
    other = session.preview_decision(
        option, candidates[1].candidate_id, "ACCEPT", actor="designer", reason="review"
    )
    prepared = session.prepare_transaction(other)
    with pytest.raises(ReviewError):
        session.apply_decision(first, prepared_transaction=prepared)
    assert session.summary()["journal_event_count"] == 0


def test_draft_plan_is_readonly_and_matches_actual_immutable_version(
    tmp_path, eja02_design
):
    from cad2gis.design.engineering_workspace_versioning import (
        create_engineering_draft,
        prepare_engineering_draft,
    )

    path = _workspace(tmp_path, eja02_design)
    writer = EngineeringReviewSession.open(path)
    option = writer.options()[0]
    candidate = writer.scenario(option).candidate_objects[0].candidate_id
    writer.apply_decision(
        writer.preview_decision(
            option, candidate, "ACCEPT", actor="designer", reason="logical approval"
        )
    )
    readonly = EngineeringReviewSession.open(path, writable=False)
    readonly.select_option(option)
    original = files(path)
    plan = prepare_engineering_draft(readonly, [candidate], actor="designer")
    assert files(path) == original
    assert plan["version_id"].startswith("DRAFT-")
    writer = EngineeringReviewSession.open(path)
    writer.select_option(option)
    draft = create_engineering_draft(writer, [candidate], actor="designer")
    assert draft.version_id == plan["version_id"]
    assert draft.manifest["content_digest"] == plan["content_digest"]
