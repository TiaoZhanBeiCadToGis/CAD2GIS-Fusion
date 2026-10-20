"""Incomplete preparation and publication drift must never earn success receipts."""

from tests.commands.test_staged_project import (
    approve,
    batch_params,
    execute,
    request,
    service,
)
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def test_failed_generation_preparation_does_not_publish_incomplete_job(
    tmp_path, eja02_design, monkeypatch
):
    from cad2gis.commands.adapters import staged_artifacts

    value = service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    req = request(
        value,
        "design.regenerate_working_copy",
        {"output_name": "safe_retry", "reason": "prepare exact input"},
    )
    original = staged_artifacts.reconstruct

    def fail(*args, **kwargs):
        raise OSError("simulated preparation failure")

    monkeypatch.setattr(staged_artifacts, "reconstruct", fail)
    assert value.preview(req).status == "FAILED"
    assert not (value.scratch_root / "generation_jobs" / str(req.request_id)).exists()
    monkeypatch.setattr(staged_artifacts, "reconstruct", original)
    assert value.preview(req).status == "PREVIEW"


def test_generation_drift_at_receipt_boundary_remains_pending(tmp_path, eja02_design):
    value = service(tmp_path, eja02_design)
    execute(value, "project.migrate_review", {})
    intent, _ = approve(
        value,
        "design.regenerate_working_copy",
        {"output_name": "sealed", "reason": "bind approval"},
    )
    reached = []

    def alter(stage):
        if stage == "before_receipt":
            reached.append(stage)
            path = value.generation_root / "sealed" / "working_input_binding.json"
            path.write_text("{}", encoding="utf-8")

    value.failure_hook = alter
    result = value.execute(intent)
    assert reached == ["before_receipt"]
    assert result.status == "FAILED"
    assert result.data["execution_state"] == "PENDING_RECOVERY"
    assert value.store.get(intent.execution_id)["state"] == "PENDING"


def test_batch_journal_drift_at_receipt_boundary_remains_pending(
    tmp_path, eja02_design
):
    value = service(tmp_path, eja02_design, ready=True)
    execute(value, "project.migrate_review", {})
    intent, _ = approve(value, "review.apply_batch", batch_params(value))
    reached = []

    def alter(stage):
        if stage == "before_receipt":
            reached.append(stage)
            (value.workspace_path / "review/review_journal.jsonl").write_bytes(b"")

    value.failure_hook = alter
    result = value.execute(intent)
    assert reached == ["before_receipt"]
    assert result.status == "FAILED"
    assert result.data["execution_state"] == "PENDING_RECOVERY"
    assert value.store.get(intent.execution_id)["state"] == "PENDING"


def test_upgrade_recovers_pending_17_without_changing_result_version(
    tmp_path, eja02_design
):
    from tests.commands.test_working_archive import approve as approve17
    from tests.commands.test_working_archive import archive_service
    from tests.commands.test_working_archive import execute as execute17

    old = archive_service(tmp_path, eja02_design)
    execute17(old, "project.migrate_review", {})
    intent, _ = approve17(
        old, "working.freeze_snapshot", {"reason": "retain exact old command"}
    )

    def fail(stage):
        if stage == "after_reserve":
            raise OSError("restart while old host pending")

    old.failure_hook = fail
    assert old.execute(intent).data["execution_state"] == "PENDING_RECOVERY"
    new = service(tmp_path, eja02_design, old=old)
    recovered = new.recover(intent.execution_id)
    assert recovered.status == "FAILED", recovered.to_record()
    assert recovered.contract_version == "1.7"
    assert recovered.receipt.contract_version == "1.7"
    assert new.recover(intent.execution_id) == recovered
    assert new.read_snapshot().package.revision == 1
