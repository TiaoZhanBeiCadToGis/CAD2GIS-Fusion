from datetime import datetime, timezone

import pytest
from cad2gis.commands.models import ValidationSummary
from cad2gis.commands.v1_5 import CommandReceiptV1_5, CommandResultV1_5
from cad2gis.scene.service import SceneError
from tests.topology.test_assembly import uid
from tests.topology.test_impact import inputs


def state():
    before, _, _ = inputs()
    return {
        "project_uuid": str(uid(1)),
        "identity_namespace_digest": "9" * 64,
        "scene_uuid": str(uid(2)),
        "revision": 1,
        "source_fingerprint": "a" * 64,
        "journal_digest": "b" * 64,
        "legacy_base_event_count": 7,
        "legacy_option_revisions": {"a": 2, "b": 5},
        "migration_execution_id": str(uid(100)),
        "migration_receipt_id": str(uid(101)),
        "sample_kind": "SYNTHETIC_TEST",
        "versions": before.package.manifest.versions.to_record(),
    }


def result(execution=200, before=1, after=2, command="review.apply_decision"):
    receipt = CommandReceiptV1_5(
        receipt_id=uid(execution + 1),
        execution_id=uid(execution),
        request_id=uid(execution + 2),
        command_id=command,
        preview_id=uid(execution + 3),
        diff_sha256="d" * 64,
        versions=state()["versions"],
        scene_fingerprint="c" * 64,
        actor_id="designer",
        completed_at=datetime.now(timezone.utc),
        project_uuid=uid(1),
        scene_uuid=uid(2),
        revision_before=before,
        revision_after=after,
        status="SUCCEEDED",
        validation=ValidationSummary(status="UNVERIFIABLE"),
        provenance="REAL",
    )
    return CommandResultV1_5(
        request_id=receipt.request_id,
        command_id=command,
        status="SUCCEEDED",
        receipt=receipt,
        data={"scope": "LOGICAL_DRAFT"},
        provenance="REAL",
        sample_kind="SYNTHETIC_TEST",
        input_role="WORKING_DESIGN",
    )


def store(tmp_path):
    from cad2gis.commands.execution_store import ExecutionStore

    value = ExecutionStore(tmp_path / "review" / "commands.sqlite")
    migration = result(100, 0, 1, "project.migrate_review")
    value.initialize(state(), {"migration": "explicit"}, migration)
    return value


def test_reading_execution_store_never_creates_or_migrates_it(tmp_path):
    from cad2gis.commands.execution_store import ExecutionStore

    path = tmp_path / "absent" / "commands.sqlite"
    value = ExecutionStore(path)
    assert value.project() is None and value.get(uid(100)) is None
    assert not path.parent.exists()


def test_explicit_migration_retains_old_revision_mapping_and_receipt(tmp_path):
    value = store(tmp_path)
    assert value.project()["revision"] == 1
    assert value.project()["legacy_option_revisions"] == {"a": 2, "b": 5}
    assert value.get(uid(100))["result"]["receipt"]["revision_after"] == 1


def test_reserve_and_complete_are_persistent_and_exactly_idempotent(tmp_path):
    from cad2gis.commands.execution_store import ExecutionStore

    value = store(tmp_path)
    intent = {
        "request": {
            "actor_id": "designer",
            "request_id": str(uid(202)),
            "command_id": "review.apply_decision",
        }
    }
    plan = {
        "revision_before": 1,
        "journal_before": "b" * 64,
        "prepared_transaction": {"decision_id": "reserved-id"},
    }
    first = value.reserve(uid(200), intent, plan)
    assert value.reserve(uid(200), intent, plan) == first
    assert ExecutionStore(value.path).get(uid(200))["plan"] == plan
    receipt = result()
    value.complete(uid(200), receipt, "e" * 64)
    assert value.complete(uid(200), receipt, "e" * 64)["result"] == receipt.to_record()
    assert (
        value.project()["revision"] == 2
        and value.project()["journal_digest"] == "e" * 64
    )


def test_different_intent_or_concurrent_pending_execution_is_refused(tmp_path):
    value = store(tmp_path)
    plan = {"revision_before": 1, "journal_before": "b" * 64}
    value.reserve(uid(200), {"intent": 1}, plan)
    with pytest.raises(SceneError) as exc:
        value.reserve(uid(200), {"intent": 2}, plan)
    assert exc.value.code == "IDEMPOTENCY_CONFLICT"
    with pytest.raises(SceneError):
        value.reserve(uid(300), {"intent": 1}, plan)
    assert value.project()["revision"] == 1


def test_wrong_receipt_namespace_and_revision_cannot_complete(tmp_path):
    value = store(tmp_path)
    value.reserve(
        uid(200), {"intent": 1}, {"revision_before": 1, "journal_before": "b" * 64}
    )
    receipt = result()
    receipt.receipt.project_uuid = uid(999)
    with pytest.raises(SceneError):
        value.complete(uid(200), receipt, "e" * 64)
    assert (
        value.get(uid(200))["state"] == "PENDING" and value.project()["revision"] == 1
    )


def test_tampered_sqlite_record_is_rejected(tmp_path):
    import sqlite3

    value = store(tmp_path)
    with sqlite3.connect(value.path) as connection:
        connection.execute("UPDATE project SET data='{}'")
    with pytest.raises(SceneError):
        value.project()
