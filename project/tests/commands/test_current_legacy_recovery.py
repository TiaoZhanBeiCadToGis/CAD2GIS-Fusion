"""Upgraded hosts reject stale pending work in the original wire version."""

import pytest

from tests.commands.test_current_design import service
from tests.commands.test_incremental_review import approve as approve9
from tests.commands.test_incremental_review import execute as execute9
from tests.commands.test_incremental_review import service as service9
from tests.commands.test_planning_project import approve as approve10
from tests.commands.test_planning_project import execute as execute10
from tests.commands.test_planning_project import service as service10
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


@pytest.mark.parametrize("version", ["1.9", "1.10"])
def test_old_pending_context_failure_preserves_original_receipt_contract(
    tmp_path, eja02_design, version
):
    make, execute, approve = (
        (service9, execute9, approve9)
        if version == "1.9"
        else (service10, execute10, approve10)
    )
    old = make(tmp_path, eja02_design)
    execute(old, "project.migrate_review", {})
    target = old.read_snapshot().package.objects[0].fw_uuid
    intent, _ = approve(
        old,
        "review.set_manual_lock",
        {"object_uuids": [str(target)], "locked": True, "reason": "Old exact approval"},
    )

    def fail(point):
        if point == "after_reserve":
            raise OSError("Interrupted before native or working publication")

    old.failure_hook = fail
    assert old.execute(intent).status == "FAILED"
    assert old.store.get(intent.execution_id)["state"] == "PENDING"
    upgraded = service(tmp_path, eja02_design, old=old)
    result = upgraded.recover(intent.execution_id)
    assert result.status == "FAILED" and result.error.code == "VERSION_CONFLICT"
    assert (
        result.contract_version == version
        and result.receipt.contract_version == version
    )
    assert result.receipt.revision_after == result.receipt.revision_before
    assert upgraded.store.get(intent.execution_id)["state"] == "COMPLETED"
