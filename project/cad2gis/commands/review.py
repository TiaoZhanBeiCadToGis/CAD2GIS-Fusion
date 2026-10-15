"""One host entry point for reads, hypothetical impact and human review writes."""

from pydantic import ValidationError

from cad2gis.scene.service import SceneError

from .adapters.review import REVIEW_COMMANDS
from .impact import ImpactCommandProvider
from .real import RealCommandProvider, SnapshotError
from .v1_5 import CommandRequestV1_5, descriptors


class ReviewCommandProvider:
    def __init__(self, *, service, network_service=None, impact_service=None):
        self.service = service
        if (network_service is None) != (impact_service is None):
            raise ValueError("both preview services are required")
        if network_service is not None:
            native = service.read_snapshot().package.manifest
            for item in (network_service, impact_service):
                if (
                    item.project_uuid,
                    item.scene_uuid,
                    item.actor_id,
                    item.sample_kind,
                ) != (
                    native.project_uuid,
                    native.scene_uuid,
                    service.actor_id,
                    service.sample_kind,
                ):
                    raise ValueError("review and preview host bindings must match")
            previous = service.context_bindings

            def bindings():
                return {
                    **(previous() if previous else {}),
                    "network_policies": {
                        key: network_service.policy_binding(key)
                        for key in sorted(network_service.policies)
                    },
                    "impact_policies": {
                        key: impact_service.policy_binding(key)
                        for key in sorted(impact_service.policies)
                    },
                }

            service.context_bindings = bindings
            self._read = ImpactCommandProvider(
                self._load,
                service=network_service,
                impact_service=impact_service,
                allowed_channel=service.allowed_channel,
                actor_id=service.actor_id,
            )
        else:
            self._read = RealCommandProvider(
                self._load,
                allowed_channel=service.allowed_channel,
                actor_id=service.actor_id,
                contract_version="1.5",
            )

    def _load(self):
        try:
            return self.service.read_snapshot()
        except SceneError as exc:
            raise SnapshotError(exc.code, **exc.details) from exc

    def context(self):
        return self._read.context()

    def describe(self):
        rows = {row.command_id: row for row in self._read.describe()}
        rows.update(
            {
                row.command_id: row.model_copy(update={"implementation": "REAL"})
                for row in descriptors()
                if row.command_id in REVIEW_COMMANDS
            }
        )
        return list(rows.values())

    def request(self, request):
        return self._read.request(request)

    def preview(self, request, *, cancelled=None):
        try:
            req = CommandRequestV1_5.model_validate(
                request.to_record()
                if isinstance(request, CommandRequestV1_5)
                else request
            )
        except (ValidationError, ValueError, TypeError):
            return self.service.preview(request, cancelled=cancelled)
        if req.command_id in REVIEW_COMMANDS:
            return self.service.preview(req, cancelled=cancelled)
        if isinstance(self._read, ImpactCommandProvider):
            return self._read.preview(req, cancelled=cancelled)
        return self._read.preview(req)

    def execute(self, execution, *, cancelled=None):
        return self.service.execute(execution, cancelled=cancelled)

    def result(self, execution_id):
        return self.service.result(execution_id)

    def recover(self, execution_id):
        return self.service.recover(execution_id)
