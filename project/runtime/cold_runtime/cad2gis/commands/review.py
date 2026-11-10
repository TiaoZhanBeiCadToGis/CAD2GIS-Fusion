"""One host entry point for reads, hypothetical impact and human review writes."""

from pydantic import ValidationError

from cad2gis.scene.service import SceneError

from .conversion import ConversionCommandProvider
from .impact import ImpactCommandProvider
from .network import NetworkCommandProvider
from .real import RealCommandProvider, SnapshotError
from .v1_5 import descriptors


class ReviewCommandProvider:
    def __init__(
        self,
        *,
        service,
        network_service=None,
        impact_service=None,
        conversion_service=None,
    ):
        self.service = service
        self._version = service.request_type.model_fields["contract_version"].default
        self._request_type = service.request_type
        if self._version in {"1.6", "1.7", "1.8", "1.9", "1.10", "1.11", "1.12", "1.13"}:
            if self._version == '1.13':
                from .v1_13 import descriptors as working_descriptors
            elif self._version == '1.12':
                from .v1_12 import descriptors as working_descriptors
            elif self._version == '1.11':
                from .v1_11 import descriptors as working_descriptors
            elif self._version == '1.10':
                from .v1_10 import descriptors as working_descriptors
            elif self._version == "1.9":
                from .v1_9 import descriptors as working_descriptors
            elif self._version == "1.8":
                from .v1_8 import descriptors as working_descriptors
            elif self._version == "1.7":
                from .v1_7 import descriptors as working_descriptors
            else:
                from .v1_6 import descriptors as working_descriptors

            self._descriptors = working_descriptors
            adapters = {
                "impact_service": impact_service,
                "network_service": network_service,
                "conversion_service": conversion_service,
            }
            # Resolve every registration before reading the unified context.
            # Never advertise an adapter different from the one executing writes.
            for name, explicit in adapters.items():
                registered = getattr(service, name, None)
                if (
                    explicit is not None
                    and registered is not None
                    and explicit is not registered
                ):
                    raise ValueError(f"conflicting {name} adapter registration")
                adapters[name] = explicit if explicit is not None else registered
            for name, adapter in adapters.items():
                setattr(service, name, adapter)
            impact_service = adapters["impact_service"]
            network_service = adapters["network_service"]
            conversion_service = adapters["conversion_service"]
        else:
            self._descriptors = descriptors
        if self._version not in {"1.6", "1.7", "1.8", "1.9", "1.10", "1.11", "1.12", "1.13"} and (network_service is None) != (
            impact_service is None
        ):
            raise ValueError("both preview services are required")
        if network_service is not None:
            native = service.read_snapshot().package.manifest
            for item in (network_service, impact_service):
                if item is None:
                    continue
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
                    **(
                        {
                            "impact_policies": {
                                key: impact_service.policy_binding(key)
                                for key in sorted(impact_service.policies)
                            }
                        }
                        if impact_service is not None
                        else {}
                    ),
                }

            service.context_bindings = bindings
            if impact_service is not None:
                self._read = ImpactCommandProvider(
                    self._load,
                    service=network_service,
                    impact_service=impact_service,
                    allowed_channel=service.allowed_channel,
                    actor_id=service.actor_id,
                    contract_version=self._version,
                )
            else:
                self._read = NetworkCommandProvider(
                    self._load,
                    service=network_service,
                    allowed_channel=service.allowed_channel,
                    actor_id=service.actor_id,
                    contract_version=self._version,
                )
        else:
            self._read = RealCommandProvider(
                self._load,
                allowed_channel=service.allowed_channel,
                actor_id=service.actor_id,
                contract_version=self._version,
            )

        self._conversion = None
        if conversion_service is not None:
            if self._version not in {"1.6", "1.7", "1.8", "1.9", "1.10", "1.11", "1.12", "1.13"}:
                raise ValueError("conversion commits require negotiated 1.6 host")
            service._host(conversion_service, service.read_snapshot())
            self._conversion = ConversionCommandProvider(
                self._load,
                service=conversion_service,
                allowed_channel=service.allowed_channel,
                actor_id=service.actor_id,
                contract_version=self._version,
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
                for row in self._descriptors()
                if row.command_id in self.service.review_commands
                or row.command_id in getattr(self.service, 'preview_commands', ())
                or row.command_id in getattr(self.service, "read_commands", ())
            }
        )
        if self._conversion is not None:
            rows.update(
                {
                    row.command_id: row
                    for row in self._conversion.describe()
                    if row.command_id == "conversion.preview"
                }
            )
        return list(rows.values())

    def request(self, request):
        if hasattr(self.service, "read_generation"):
            record = request.to_record() if hasattr(request, "to_record") else request
            if isinstance(record, dict) and record.get("command_id") in self.service.read_commands:
                return self.service.read_generation(record)
        return self._read.request(request)

    def preview(self, request, *, cancelled=None):
        try:
            req = self._request_type.model_validate(
                request.to_record()
                if isinstance(request, self._request_type)
                else request
            )
        except (ValidationError, ValueError, TypeError):
            return self.service.preview(request, cancelled=cancelled)
        if req.command_id == "conversion.preview" and self._conversion is not None:
            return self._conversion.preview(req, cancelled=cancelled)
        if req.command_id in getattr(self.service, 'preview_commands', ()):
            return self.service.preview(req, cancelled=cancelled)
        if req.command_id in self.service.review_commands:
            return self.service.preview(req, cancelled=cancelled)
        if isinstance(self._read, NetworkCommandProvider):
            return self._read.preview(req, cancelled=cancelled)
        return self._read.preview(req)

    def execute(self, execution, *, cancelled=None):
        return self.service.execute(execution, cancelled=cancelled)

    def result(self, execution_id):
        return self.service.result(execution_id)

    def recover(self, execution_id):
        return self.service.recover(execution_id)
