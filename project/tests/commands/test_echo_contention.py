"""Concurrent preview retries return typed failures and honor cancellation."""

import threading
import time
from types import SimpleNamespace
from uuid import uuid4, uuid5

import pytest

from cad2gis.commands.adapters import echo_artifacts
from cad2gis.commands.adapters.echo import EchoProjectService
from cad2gis.design.echo.projection import EchoResearchPolicy
from cad2gis.design.locking import interprocess_lock
from tests.commands.test_real_read_provider import snapshot
from tests.design.test_echo_projection import policy_record


@pytest.mark.parametrize("cancel_wait", [False, True])
def test_busy_preview_returns_protocol_failure_and_wait_can_be_cancelled(
    tmp_path, monkeypatch, cancel_wait
):
    view = snapshot()
    host = object.__new__(EchoProjectService)
    host.actor_id = "echo-lock-test"
    host.allowed_channel = "QGIS"
    host.scratch_root = tmp_path
    host.bindings = SimpleNamespace(project_uuid=view.package.manifest.project_uuid)
    host.read_snapshot = lambda: view
    host._guard = lambda *args: None
    host.echo_policies = {
        "test:echo": EchoResearchPolicy.model_validate(policy_record(uuid4()))
    }
    monkeypatch.setattr(echo_artifacts, "_protection", lambda *args: None)
    calls = []
    monkeypatch.setattr(echo_artifacts, "solve_echo", lambda *args, **kw: calls.append(1))
    req = host.request_type(
        request_id=uuid4(),
        command_id="design.propose_echo",
        actor_id=host.actor_id,
        channel=host.allowed_channel,
        context=view.context(),
        parameters={"policy_ref": "test:echo"},
    )
    artifact = uuid5(
        host.bindings.project_uuid, "ECHO:" + host.actor_id + ":" + str(req.request_id)
    )
    resource = tmp_path / "echo_previews" / str(artifact)
    cancel = threading.Event()
    results, errors = [], []

    def retry():
        try:
            results.append(host.preview(req, cancelled=cancel.is_set))
        except RuntimeError as exc:
            errors.append(exc)

    with interprocess_lock(resource):
        started = time.monotonic()
        worker = threading.Thread(target=retry)
        worker.start()
        if cancel_wait:
            time.sleep(0.15)
            cancel.set()
        worker.join(timeout=12)
        elapsed = time.monotonic() - started
    worker.join(timeout=1)
    assert not worker.is_alive()
    assert not errors, errors
    assert len(results) == 1
    assert results[0].status == ("CANCELLED" if cancel_wait else "FAILED")
    assert results[0].error.code == ("CANCELLED" if cancel_wait else "TIMEOUT")
    if cancel_wait:
        assert elapsed < 1.5
    assert not calls
    assert not resource.exists()
