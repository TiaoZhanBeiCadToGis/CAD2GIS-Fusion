"""Generic review undo must not partly restore a coordinated lock release."""

import pytest

from cad2gis.commands.review import ReviewCommandProvider
from cad2gis.scene.models import fingerprint
from tests.commands.test_incremental_review import (
    execute,
    locked_service,
    request,
    service,
)
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


@pytest.mark.parametrize("batch", [False, True])
def test_generic_undo_of_dual_persisted_release_refuses_before_preview_or_reservation(
    tmp_path, eja02_design, batch,
):
    value, key, option, candidate, original_lock = locked_service(tmp_path, eja02_design)
    execute(value, "review.set_manual_lock", {
        "object_uuids": [key], "locked": True, "reason": "Independent working protection",
    })
    working_lock = value.read_snapshot().source_binding["working_state"]["locks"][key]
    execute(value, "review.unlock_persisted", {
        "candidate_uuid": key, "lock_digest": fingerprint(original_lock),
        "working_lock_digest": fingerprint(working_lock), "reason": "Exact owner release",
    })
    value = service(tmp_path, eja02_design, old=value)
    before = value.read_snapshot().to_record()
    event_count = len(value._native()._events)
    params = {"intents": [{"candidate_uuid": key, "action": "UNDO"}], "reason": "Undo release"} if batch else {
        "candidate_uuid": key, "action": "UNDO", "reason": "Undo release",
        "decision_id": value._native()._events[-1]["transaction"]["decision_id"],
    }
    command = "review.apply_batch" if batch else "review.apply_decision"
    preview = ReviewCommandProvider(service=value).preview(request(value, command, params))
    assert preview.status == "FAILED", preview.to_record()
    if not batch:
        assert preview.error.details["reason"] == "PERSISTED_LOCK_UNDO_ADAPTER_REQUIRED"
    assert value.read_snapshot().to_record() == before
    assert len(value._native()._events) == event_count
    assert value.store.records(pending=True) == []
    assert candidate not in value._native().scenario(option).metadata["staged_manual_locks"]
    assert key not in value.read_snapshot().source_binding["working_state"]["locks"]
