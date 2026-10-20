"""Trusted owner registration, deliberately separate from command parameters.

Importing this module is portable. Opening a host loads the registered domain
services on the trusted host process, never on a remote Agent transport.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .bindings import IdentityBindings
from .client import ClientError, CommandClient


@dataclass(frozen=True)
class ProjectHostRegistration:
    workspace_path: Path
    bindings: IdentityBindings
    sample_kind: str
    scratch_root: Path
    export_root: Path
    generation_root: Path
    generation_template: object
    project_crs_confirmation: object = None
    echo_policies: tuple = ()
    planning_policies: tuple = ()
    adapter_factory: Callable | None = None

    def open(self, *, actor_id, channel, contract_version="1.12", recovery_only=False):
        if contract_version != "1.12":
            raise ClientError("VERSION_CONFLICT", supported=["1.12"])
        if (not isinstance(actor_id, str) or not actor_id.strip()
            or channel not in {"QGIS", "SCRIPT", "AGENT"}):
            raise ClientError("INVALID_REQUEST", reason="TRUSTED_CLIENT_IDENTITY_REQUIRED")
        if type(recovery_only) is not bool:
            raise ClientError("INVALID_REQUEST", reason="RECOVERY_MODE_REQUIRED")
        if recovery_only and channel == "AGENT":
            raise ClientError("AGENT_FORBIDDEN")
        # Adapters must be registered for this same actor/channel, rather than
        # sharing a QGIS-authorized network service with an Agent session.
        adapters = {} if self.adapter_factory is None else self.adapter_factory(
            actor_id=actor_id, channel=channel
        )
        if not isinstance(adapters, dict) or set(adapters) - {
            "conversion_service", "network_service", "impact_service"
        }:
            raise ClientError("INVALID_REQUEST", reason="REGISTERED_ADAPTERS_REQUIRED")
        from .adapters.echo import EchoProjectService
        from .review import ReviewCommandProvider

        service = EchoProjectService(
            self.workspace_path, self.bindings, actor_id=actor_id,
            allowed_channel=channel, sample_kind=self.sample_kind,
            scratch_root=self.scratch_root, export_root=self.export_root,
            generation_root=self.generation_root,
            generation_template=self.generation_template,
            project_crs_confirmation=self.project_crs_confirmation,
            echo_policies=self.echo_policies, planning_policies=self.planning_policies,
            **adapters,
        )
        # Capability discovery reads the managed snapshot, which deliberately
        # blocks while a transaction is pending. Recovery uses the same trusted
        # service's narrow receipt methods without any ordinary read/discovery.
        provider = service if recovery_only else ReviewCommandProvider(service=service)
        return CommandClient(provider, actor_id=actor_id, channel=channel,
                             contract_version=contract_version, recovery_only=recovery_only)
