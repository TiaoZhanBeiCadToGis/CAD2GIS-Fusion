"""Explicit1.12 client boundary shared by trusted UI and Agent transports.

This module imports portable contracts only. It does not confer write authority:
the provider still verifies exact approval, current context and durable intent.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from cad2gis.scene.models import fingerprint

from .models import SelectionContext
from .v1_12 import (
    CommandDescriptorV1_12,
    CommandExecutionV1_12,
    CommandRequestV1_12,
    CommandResultV1_12,
)


class ClientError(ValueError):
    def __init__(self, code, **details):
        super().__init__(code)
        self.code, self.details = code, details


def _record(value):
    return value.to_record() if hasattr(value, "to_record") else value


@dataclass(frozen=True)
class PreparedCommand:
    """Detached wire snapshots; callers receive copies rather than shared models."""

    _client_id: str
    _request_json: str
    _result_json: str

    @property
    def request(self):
        return CommandRequestV1_12.model_validate_json(self._request_json)

    @property
    def result(self):
        return CommandResultV1_12.model_validate_json(self._result_json)


class CommandClient:
    def __init__(self, provider, *, actor_id, channel, contract_version="1.12"):
        if contract_version != "1.12":
            raise ClientError("VERSION_CONFLICT", supported=["1.12"])
        if not isinstance(actor_id, str) or not actor_id.strip() or channel not in {
            "QGIS", "SCRIPT", "AGENT"
        }:
            raise ClientError("INVALID_REQUEST", reason="TRUSTED_CLIENT_IDENTITY_REQUIRED")
        rows = [_record(row) for row in provider.describe()]
        if any(row.get("contract_version") != contract_version for row in rows):
            raise ClientError("VERSION_CONFLICT", reason="HOST_CONTRACT_MISMATCH")
        catalog = [CommandDescriptorV1_12.model_validate(row) for row in rows]
        if len({row.command_id for row in catalog}) != len(catalog):
            raise ClientError("INVALID_REQUEST", reason="DUPLICATE_COMMAND_DESCRIPTOR")
        self._provider = provider
        self._actor_id, self._channel = actor_id, channel
        self._client_id = str(uuid4())
        self._catalog = {row.command_id: row for row in catalog if row.implementation == "REAL"}

    @property
    def actor_id(self):
        return self._actor_id

    @property
    def channel(self):
        return self._channel

    @staticmethod
    def _agent_visible(row):
        return (row.risk, row.agent_exposure) in {("READ", "READ"), ("PREVIEW", "PREVIEW")}

    def commands(self):
        return [row.model_copy(deep=True) for row in self._catalog.values()
                if self.channel != "AGENT" or self._agent_visible(row)]

    def _command(self, command_id):
        row = self._catalog.get(command_id)
        if row is None:
            raise ClientError("CAPABILITY_UNAVAILABLE", command_id=command_id)
        if self.channel == "AGENT" and not self._agent_visible(row):
            raise ClientError("AGENT_FORBIDDEN", command_id=command_id)
        return row

    def refresh(self):
        return SelectionContext.model_validate(_record(self._provider.context()))

    def _reply(self, value, request=None):
        result = CommandResultV1_12.model_validate(_record(value))
        if result.provenance != "REAL" or (request is not None and (
            result.request_id != request.request_id or result.command_id != request.command_id
        )):
            raise ClientError("PREVIEW_MISMATCH", reason="REPLY_CORRELATION")
        preview = result.preview
        if preview is not None and request is not None and (
            preview.intent_sha256 != fingerprint(request) or preview.context != request.context
        ):
            raise ClientError("PREVIEW_MISMATCH", reason="PREVIEW_INTENT_CORRELATION")
        return result

    def prepare(self, command_id, parameters=None, *, selection=(), cancelled=None):
        row = self._command(command_id)
        context = self.refresh()
        context.selection = list(selection)
        request = CommandRequestV1_12(
            request_id=uuid4(), command_id=command_id, actor_id=self.actor_id,
            channel=self.channel, context=context, parameters=parameters or {},
        )
        result = (self._provider.request(request) if row.risk == "READ" else
                  self._provider.preview(request, cancelled=cancelled))
        result = self._reply(result, request)
        return PreparedCommand(self._client_id, request.model_dump_json(), result.model_dump_json())

    def approve(self, prepared, *, approved_by, reason, execution_id=None):
        self._human_only()
        if not isinstance(prepared, PreparedCommand) or prepared._client_id != self._client_id:
            raise ClientError("PREVIEW_MISMATCH", reason="DIFFERENT_CLIENT_SESSION")
        request, result = prepared.request, prepared.result
        row = self._command(request.command_id)
        preview = result.preview
        self._reply(result, request)
        if (request.actor_id, request.channel) != (self.actor_id, self.channel):
            raise ClientError("CONTEXT_MISMATCH")
        if (row.risk != "WRITE" or preview is None or not preview.requires_approval
            or approved_by != self.actor_id or not isinstance(reason, str) or not reason.strip()):
            raise ClientError("APPROVAL_REQUIRED")
        if preview.expires_at <= datetime.now(timezone.utc):
            raise ClientError("PREVIEW_EXPIRED")
        return CommandExecutionV1_12(
            execution_id=execution_id or uuid4(), request=request,
            preview_id=preview.preview_id, diff_sha256=preview.diff_sha256,
            artifact_binding_sha256=preview.artifact_binding_sha256,
            approved_by=approved_by, approval_reason=reason,
        )

    def _human_only(self):
        if self.channel == "AGENT":
            raise ClientError("AGENT_FORBIDDEN")

    def execute(self, execution, *, cancelled=None):
        self._human_only()
        execution = CommandExecutionV1_12.model_validate(_record(execution))
        request = execution.request
        if (request.actor_id, request.channel) != (self.actor_id, self.channel):
            raise ClientError("CONTEXT_MISMATCH")
        if self._command(request.command_id).risk != "WRITE":
            raise ClientError("APPROVAL_REQUIRED")
        return self._reply(self._provider.execute(execution, cancelled=cancelled), request)

    def result(self, execution_id):
        self._human_only()
        result = self._provider.result(execution_id)
        return None if result is None else self._reply(result)

    def recover(self, execution_id):
        self._human_only()
        result = self._provider.recover(execution_id)
        return None if result is None else self._reply(result)
