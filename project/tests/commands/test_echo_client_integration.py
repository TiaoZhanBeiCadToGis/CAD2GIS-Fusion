"""Actual G3 consumption through separately bound human and Agent clients."""

import pytest

from cad2gis.commands.client import ClientError
from cad2gis.commands.echo_client import EchoPortfolioView
from cad2gis.scene.models import fingerprint
from tests.commands.test_echo_project import service
from tests.commands.test_registered_host import registration
from tests.design.test_engineering_workspace_review import (
    eja02_design as eja02_design,  # noqa: PLC0414
)


def approved(client, command, params=None):
    preview = client.prepare(command, params)
    assert preview.result.status == "PREVIEW", preview.result.to_record()
    execution = client.approve(preview, approved_by=client.actor_id, reason="exact human approval")
    return execution, preview


def test_pending_client_reopens_in_explicit_recovery_only_mode(tmp_path, eja02_design):
    host = service(tmp_path, eja02_design)
    registered = registration(host)
    client = registered.open(actor_id=host.actor_id, channel="QGIS")
    migrate, _ = approved(client, "project.migrate_review")
    assert client.execute(migrate).status == "SUCCEEDED"
    fact = next(row for row in client._provider.service.read_snapshot().package.objects if row.state == "FACT")
    execution, _ = approved(client, "review.set_manual_lock", {
        "object_uuids": [str(fact.fw_uuid)], "locked": True, "reason": "exact lock"})

    def fail(stage):
        if stage == "before_receipt":
            raise OSError("Injected client lock interruption")

    client._provider.service.failure_hook = fail
    failed = client.execute(execution)
    assert failed.error.code == "TRANSACTION_FAILED"
    assert host.store.get(execution.execution_id)["state"] == "PENDING"
    with pytest.raises(ValueError, match="TRANSACTION_FAILED"):
        registered.open(actor_id=host.actor_id, channel="QGIS")
    recovery = registered.open(actor_id=host.actor_id, channel="QGIS", recovery_only=True)
    assert recovery.commands() == []
    assert recovery.result(execution.execution_id).error.code == "TRANSACTION_FAILED"
    with pytest.raises(ClientError, match="CAPABILITY_UNAVAILABLE"):
        recovery.prepare("selection.inspect")
    result = recovery.recover(execution.execution_id)
    assert result.status == "SUCCEEDED"
    assert recovery.result(execution.execution_id) == result
    reopened = registered.open(actor_id=host.actor_id, channel="QGIS")
    assert reopened.execute(execution) == result
    assert reopened.refresh().revision == result.receipt.revision_after
    with pytest.raises(ClientError, match="AGENT_FORBIDDEN"):
        registered.open(actor_id=host.actor_id, channel="AGENT", recovery_only=True)


def test_agent_preview_human_transfer_selection_stale_context_and_exact_recovery(
    tmp_path, eja02_design, monkeypatch
):
    host = service(tmp_path, eja02_design)
    registered = registration(host)
    # Same registered human principal, different trusted caller channel. An
    # Agent cannot invent an actor or use the QGIS-bound client over its IPC.
    qgis = registered.open(actor_id=host.actor_id, channel="QGIS")
    agent = registered.open(actor_id=host.actor_id, channel="AGENT")
    migrate, _ = approved(qgis, "project.migrate_review")
    assert qgis.execute(migrate).status == "SUCCEEDED"
    original = qgis._provider.service.read_snapshot()
    facts = {str(row.fw_uuid): fingerprint(row) for row in original.package.objects if row.state == "FACT"}
    source_bytes = qgis._provider.service._native().workspace.source_gpkg.read_bytes()
    before = qgis.refresh()
    proposed = agent.prepare("design.propose_echo", {"policy_ref": "test:echo", "count": 3,
                                                   "time_limit_seconds": 30.0})
    assert proposed.result.status == "PREVIEW", proposed.result.to_record()
    view = EchoPortfolioView.from_prepared(proposed)
    assert len(view.options()) == 3 and qgis.refresh() == before
    selected = view.options()[1]["structure_digest"]
    execution, transfer = approved(qgis, "design.transfer_echo", view.transfer_parameters(
        selected, reason="select exact Agent-suggested research option"))
    assert transfer.result.preview.diff
    with pytest.raises(ClientError, match="AGENT_FORBIDDEN"):
        agent.execute(execution)

    def forbidden(*args, **kwargs):
        raise AssertionError("Recovery must not generate new candidates")

    monkeypatch.setattr("cad2gis.commands.adapters.echo_artifacts.solve_echo", forbidden)

    def fail(stage):
        if stage == "before_receipt":
            raise OSError("Injected client ECHO transfer interruption")

    qgis._provider.service.failure_hook = fail
    failed = qgis.execute(execution)
    assert failed.error.code == "TRANSACTION_FAILED"
    assert host.store.get(execution.execution_id)["state"] == "PENDING"
    recovery = registered.open(actor_id=host.actor_id, channel="QGIS", recovery_only=True)
    recovered = recovery.recover(execution.execution_id)
    assert recovered.status == "SUCCEEDED"
    reopened = registered.open(actor_id=host.actor_id, channel="QGIS")
    assert reopened.execute(execution) == recovered
    assert reopened.result(str(execution.execution_id)) == recovered
    assert reopened.refresh().scene_fingerprint == recovered.receipt.scene_fingerprint
    layer = view.layer(selected)
    refs = view.selection(selected, [row.fw_uuid for row in layer.objects])
    selected_read = reopened.prepare("selection.inspect", {"limit": 100}, selection=refs)
    assert selected_read.result.status == "SUCCEEDED", selected_read.result.to_record()
    assert selected_read.request.context.selection == refs
    assert {row["fw_uuid"] for row in selected_read.result.data["items"]} == {str(ref.fw_uuid) for ref in refs}
    current = reopened._provider.service.read_snapshot()
    assert {str(row.fw_uuid): fingerprint(row) for row in current.package.objects if row.state == "FACT"} == facts
    assert reopened._provider.service._native().workspace.source_gpkg.read_bytes() == source_bytes
    assert not host.store.records(pending=True)
    # The old exact intent is an idempotent replay; a different command with
    # its obsolete context remains stale and cannot borrow its approval.
    stale = execution.request.model_copy(deep=True)
    stale.request_id = __import__("uuid").uuid4()
    stale_result = reopened._provider.preview(stale)
    assert stale_result.status == "FAILED" and stale_result.error.code == "REVISION_CONFLICT"
    assert recovered.data["publication_status"] == "NOT_PUBLISHED"
    assert recovered.data["construction_grade"] is False
