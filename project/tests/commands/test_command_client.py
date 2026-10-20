"""Portable client authority and exact-preview boundaries, without a solver."""

import importlib
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from cad2gis.commands.models import CommandError
from cad2gis.commands.v1_12 import CommandResultV1_12, descriptors
from cad2gis.scene.models import fingerprint
from tests.commands.test_real_read_provider import snapshot


def client_module():
    assert importlib.util.find_spec("cad2gis.commands.client"), "exact command client missing"
    return importlib.import_module("cad2gis.commands.client")


class Port:
    """Transport double only; actual G3 state is exercised in integration tests."""

    def __init__(self):
        self.calls = []
        self.ctx = snapshot().context()
        self.rows = [row.model_copy(update={"implementation": "REAL"}) for row in descriptors()]
        self.fail = False

    def context(self):
        return self.ctx.model_copy(deep=True)

    def describe(self):
        return self.rows

    def request(self, request):
        self.calls.append(("read", request.to_record()))
        return CommandResultV1_12(request_id=request.request_id, command_id=request.command_id,
                                  status="SUCCEEDED", provenance="REAL",
                                  sample_kind="SYNTHETIC_TEST", input_role="TEST_ASSUMPTION")

    def preview(self, request, *, cancelled=None):
        self.calls.append(("preview", request.to_record()))
        if self.fail:
            return CommandResultV1_12(request_id=request.request_id, command_id=request.command_id,
                status="FAILED", provenance="REAL", error=CommandError(
                    code="CAPABILITY_UNAVAILABLE", message_key="error.CAPABILITY_UNAVAILABLE",
                    details={"reason": "ECHO_MANUAL_PROTECTION_ADAPTER_REQUIRED"}))
        data = json.loads((Path(__file__).parents[2] / "cad2gis/commands/fixtures/v1_12/echo_goldens.json").read_text(encoding="utf-8"))
        result = data["examples"][1]["result"]
        result.update(request_id=str(request.request_id), command_id=request.command_id)
        result["preview"].update(request_id=str(request.request_id), command_id=request.command_id,
            context=request.context.to_record(), intent_sha256=fingerprint(request),
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat())
        return CommandResultV1_12.model_validate(result)

    def execute(self, execution, *, cancelled=None):
        self.calls.append(("execute", execution.to_record()))
        return self.request(execution.request)

    def result(self, execution_id):
        self.calls.append(("result", execution_id))

    def recover(self, execution_id):
        self.calls.append(("recover", execution_id))


def make_client(port=None, channel="QGIS", **kwargs):
    module = client_module()
    return module.CommandClient(port or Port(), actor_id="designer", channel=channel, **kwargs)


def test_explicit_negotiation_rejects_old_mixed_and_duplicate_catalogs():
    module = client_module()
    with pytest.raises(module.ClientError, match="VERSION_CONFLICT"):
        make_client(contract_version="1.11")
    port = Port()
    port.rows[0] = port.rows[0].model_copy(update={"contract_version": "1.11"})
    with pytest.raises(module.ClientError, match="VERSION_CONFLICT"):
        make_client(port)
    port = Port()
    port.rows.append(port.rows[0])
    with pytest.raises(module.ClientError, match="INVALID_REQUEST"):
        make_client(port)


def test_agent_only_exposes_real_reads_and_previews_and_never_writes_or_recovers():
    module = client_module()
    port = Port()
    client = make_client(port, "AGENT")
    ids = {row.command_id for row in client.commands()}
    assert "design.propose_echo" in ids and "design.transfer_echo" not in ids
    client.prepare("selection.inspect")
    assert port.calls[-1][0] == "read"
    for action in (lambda: client.prepare("design.transfer_echo", {}),
                   lambda: client.recover(uuid4()), lambda: client.result(uuid4())):
        with pytest.raises(module.ClientError, match="AGENT_FORBIDDEN"):
            action()
    assert all(row[0] != "execute" for row in port.calls)


def test_prepare_detaches_intent_and_requires_explicit_exact_human_approval():
    module = client_module()
    port = Port()
    client = make_client(port)
    params = {"reason": "review exact candidate"}
    prepared = client.prepare("design.transfer_echo", params)
    params["reason"] = "mutated"
    prepared.request.parameters["reason"] = "also mutated"
    prepared.result.preview.diff.clear()
    assert prepared.request.parameters["reason"] == "review exact candidate"
    assert prepared.result.preview.diff
    assert not any(row[0] == "execute" for row in port.calls)
    with pytest.raises(module.ClientError, match="APPROVAL_REQUIRED"):
        client.approve(prepared, approved_by="someone-else", reason="approve")
    other = make_client(port)
    with pytest.raises(module.ClientError, match="PREVIEW_MISMATCH"):
        other.approve(prepared, approved_by="designer", reason="approve")
    execution = client.approve(prepared, approved_by="designer", reason="exact human click")
    assert execution.request == prepared.request
    assert execution.preview_id == prepared.result.preview.preview_id
    assert execution.diff_sha256 == prepared.result.preview.diff_sha256
    assert execution.artifact_binding_sha256 == prepared.result.preview.artifact_binding_sha256
    assert not any(row[0] == "execute" for row in port.calls)


def test_failed_preview_keeps_typed_reason_and_cannot_be_approved():
    module = client_module()
    port = Port()
    port.fail = True
    client = make_client(port)
    prepared = client.prepare("design.transfer_echo")
    assert prepared.result.error.details["reason"] == "ECHO_MANUAL_PROTECTION_ADAPTER_REQUIRED"
    with pytest.raises(module.ClientError, match="APPROVAL_REQUIRED"):
        client.approve(prepared, approved_by="designer", reason="approve")
    assert not any(row[0] == "execute" for row in port.calls)


def test_reply_correlation_and_real_provenance_are_checked():
    module = client_module()
    for change in ("actor", "intent", "provenance", "context"):
        port = Port()
        original = port.preview

        def broken(request, *, cancelled=None, original=original, change=change):
            result = original(request, cancelled=cancelled).to_record()
            if change == "actor":
                result["request_id"] = result["preview"]["request_id"] = str(uuid4())
            elif change == "intent":
                result["preview"]["intent_sha256"] = "0" * 64
            elif change == "provenance":
                result["provenance"] = result["preview"]["provenance"] = "MOCK"
            else:
                result["preview"]["context"]["revision"] += 1
            return result

        port.preview = broken
        with pytest.raises(module.ClientError, match="PREVIEW_MISMATCH"):
            make_client(port).prepare("design.transfer_echo")


def test_recovery_and_execution_never_renegotiate_or_approve_implicitly():
    module = client_module()
    port = Port()
    client = make_client(port)
    prepared = client.prepare("design.transfer_echo")
    execution = client.approve(prepared, approved_by="designer", reason="approve")
    bad = execution.model_copy(deep=True)
    bad.request.channel = "AGENT"
    with pytest.raises(module.ClientError, match="CONTEXT_MISMATCH"):
        client.execute(bad)
    marker = uuid4()
    client.recover(marker)
    assert port.calls[-1] == ("recover", marker)
    client.result(marker)
    assert port.calls[-1] == ("result", marker)


def test_nonreal_commands_are_not_advertised_or_executed():
    module = client_module()
    port = Port()
    port.rows = [row.model_copy(update={"implementation": "MOCK_ONLY"}) for row in port.rows]
    client = make_client(port)
    assert client.commands() == []
    with pytest.raises(module.ClientError, match="CAPABILITY_UNAVAILABLE"):
        client.prepare("design.propose_echo")
    assert port.calls == []


@pytest.mark.parametrize("mismatch", ["no_receipt", "execution_id", "preview_id", "diff_sha256", "actor_id"])
def test_write_reply_requires_its_exact_execution_receipt(mismatch):
    module = client_module()
    port = Port()
    client = make_client(port)
    prepared = client.prepare("design.transfer_echo")
    execution = client.approve(prepared, approved_by="designer", reason="approve exact write")

    def reply(intent, *, cancelled=None):
        data = json.loads((Path(__file__).parents[2] / "cad2gis/commands/fixtures/v1_12/echo_goldens.json").read_text(encoding="utf-8"))
        result = data["examples"][2]["result"]
        result.update(request_id=str(intent.request.request_id), command_id=intent.request.command_id)
        result["receipt"].update(request_id=str(intent.request.request_id), command_id=intent.request.command_id,
            execution_id=str(intent.execution_id), preview_id=str(intent.preview_id), diff_sha256=intent.diff_sha256,
            actor_id=intent.request.actor_id, project_uuid=str(intent.request.context.project_uuid),
            scene_uuid=str(intent.request.context.scene_uuid))
        if mismatch == "no_receipt":
            result["receipt"] = None
        else:
            result["receipt"][mismatch] = ("0" * 64 if mismatch == "diff_sha256" else
                                           "another-designer" if mismatch == "actor_id" else str(uuid4()))
        return result

    port.execute = reply
    with pytest.raises(module.ClientError, match="PREVIEW_MISMATCH"):
        client.execute(execution)


def test_host_client_and_echo_consumer_import_without_domain_or_desktop_runtime():
    code = "import json,sys; import cad2gis.commands.client,cad2gis.commands.host,cad2gis.commands.echo_client; print(json.dumps([n for n in sys.modules if n.startswith(('cad2gis.design','geopandas','scipy','shapely','qgis'))]))"
    result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).parents[2],
                            capture_output=True, text=True, check=True, timeout=30)
    assert json.loads(result.stdout) == []


def test_context_refresh_updates_real_capabilities_and_rejects_protocol_drift():
    module = client_module()
    port = Port()
    port.rows = [row.model_copy(update={"implementation": "MOCK_ONLY"}) for row in port.rows]
    client = make_client(port)
    assert client.commands() == []
    port.rows = [row.model_copy(update={"implementation": "REAL"}) for row in port.rows]
    assert client.refresh() == port.ctx
    assert "design.propose_echo" in {row.command_id for row in client.commands()}
    port.rows = [row.model_copy(update={"contract_version": "1.11"}) for row in port.rows]
    with pytest.raises(module.ClientError, match="VERSION_CONFLICT"):
        client.refresh()


@pytest.mark.parametrize("alteration", ["empty", "changed"])
def test_preview_displayed_diff_must_match_approved_digest(alteration):
    module = client_module()
    port = Port()
    original = port.preview

    def altered(request, *, cancelled=None):
        result = original(request, cancelled=cancelled).to_record()
        if alteration == "empty":
            result["preview"]["diff"] = []
        else:
            result["preview"]["diff"][0]["after"] = "altered displayed change"
        return result

    port.preview = altered
    with pytest.raises(module.ClientError, match="PREVIEW_MISMATCH"):
        make_client(port).prepare("design.transfer_echo")
