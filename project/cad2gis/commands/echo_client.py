"""Portable ECHO map/selection consumption; no Qt, geometry engine or solver."""

from dataclasses import dataclass
from uuid import UUID

from cad2gis.scene.models import fingerprint

from .client import PreparedCommand
from .echo_models import structure_digest
from .models import ObjectRef
from .v1_12 import EchoPreviewData, EchoTransferParameters


@dataclass(frozen=True)
class EchoPortfolioView:
    _data_json: str
    project_crs: str

    @classmethod
    def from_prepared(cls, prepared: PreparedCommand):
        request, result = prepared.request, prepared.result
        preview = result.preview
        if (request.command_id != "design.propose_echo" or result.status != "PREVIEW"
            or result.command_id != request.command_id or result.request_id != request.request_id
            or result.provenance != "REAL" or preview is None or preview.requires_approval
            or preview.diff or preview.context != request.context
            or preview.intent_sha256 != fingerprint(request)):
            raise ValueError("ECHO_CLIENT_PREVIEW_BINDING")
        if not request.context.project_crs:
            raise ValueError("ECHO_CLIENT_CRS_REQUIRED")
        data = EchoPreviewData.model_validate(result.data)
        if (data.artifact_ref != preview.preview_id
            or data.artifact_manifest_sha256 != preview.artifact_binding_sha256):
            raise ValueError("ECHO_CLIENT_ARTIFACT_BINDING")
        solutions, layers = data.portfolio.solutions, data.layers
        digests = [row.structure_digest for row in solutions]
        layer_digests = [row.structure_digest for row in layers]
        if (not solutions or len(set(digests)) != len(digests)
            or len(set(layer_digests)) != len(layer_digests)
            or set(digests) != set(layer_digests)):
            raise ValueError("ECHO_CLIENT_STRUCTURE_BINDING")
        for row in solutions:
            if row.structure_digest != structure_digest(row.devices, row.assignments, row.corridors):
                raise ValueError("ECHO_CLIENT_STRUCTURE_DIGEST")
            if row.verification.status != "PASS":
                raise ValueError("ECHO_CLIENT_UNVERIFIED_SOLUTION")
        for layer in layers:
            for obj in layer.objects:
                if (obj.state != "CANDIDATE"
                    or obj.properties.get("echo_artifact_ref") != str(data.artifact_ref)
                    or obj.properties.get("echo_structure_digest") != layer.structure_digest
                    or obj.properties.get("construction_grade") is not False):
                    raise ValueError("ECHO_CLIENT_MAP_BINDING")
            for relation in layer.topology:
                record = relation.to_record()
                if (relation.state != "CANDIDATE"
                    or record.get("echo_artifact_ref") != str(data.artifact_ref)
                    or record.get("echo_structure_digest") != layer.structure_digest
                    or record.get("construction_grade") is not False):
                    raise ValueError("ECHO_CLIENT_RELATION_BINDING")
        return cls(data.model_dump_json(), request.context.project_crs)

    def _data(self):
        return EchoPreviewData.model_validate_json(self._data_json)

    def overview(self):
        data = self._data()
        result = data.to_record()
        result.pop("layers")
        result.pop("portfolio")
        result.update(
            project_crs=self.project_crs, model_status=data.portfolio.status,
            requested_count=data.portfolio.requested_count,
            available_count=len(data.portfolio.solutions),
            search_scope=data.portfolio.search_scope,
            missing_items=sorted(set(data.missing_items) | set(data.portfolio.missing_items)),
        )
        return result

    def options(self):
        return [row.to_record() for row in self._data().portfolio.solutions]

    def layer(self, digest):
        matches = [row for row in self._data().layers if row.structure_digest == digest]
        if len(matches) != 1:
            raise ValueError("ECHO_CLIENT_STRUCTURE_SELECTION")
        return matches[0]

    def differences(self, left, right):
        solutions = {row.structure_digest: row for row in self._data().portfolio.solutions}
        if left not in solutions or right not in solutions:
            raise ValueError("ECHO_CLIENT_STRUCTURE_SELECTION")
        a, b = solutions[left], solutions[right]
        sites_added, sites_removed = sorted(b.devices.keys() - a.devices.keys()), sorted(a.devices.keys() - b.devices.keys())
        corridors_added = sorted(b.corridors.keys() - a.corridors.keys())
        corridors_removed = sorted(a.corridors.keys() - b.corridors.keys())
        return {
            "left": left, "right": right, "same_structure": left == right,
            "same_physical_layout": not (sites_added or sites_removed or corridors_added or corridors_removed),
            "sites_added": sites_added, "sites_removed": sites_removed,
            "corridors_added": corridors_added, "corridors_removed": corridors_removed,
            "assignments_changed": [
                {"demand_id": key, "before": a.assignments.get(key), "after": b.assignments.get(key)}
                for key in sorted(a.assignments.keys() | b.assignments.keys())
                if a.assignments.get(key) != b.assignments.get(key)
            ],
            "device_specs_changed": sorted(key for key in a.devices.keys() & b.devices.keys()
                                           if a.devices[key] != b.devices[key]),
            "corridor_specs_changed": sorted(key for key in a.corridors.keys() & b.corridors.keys()
                                             if a.corridors[key] != b.corridors[key]),
        }

    def selection(self, digest, object_uuids):
        layer = self.layer(digest)
        objects = {row.fw_uuid: row for row in layer.objects}
        requested = [UUID(str(value)) for value in object_uuids]
        if len(set(requested)) != len(requested) or not set(requested) <= objects.keys():
            raise ValueError("ECHO_CLIENT_SELECTION")
        return [ObjectRef(fw_uuid=key, object_type=objects[key].object_type) for key in requested]

    def transfer_parameters(self, digest, *, reason):
        self.layer(digest)
        data = self._data()
        return EchoTransferParameters(
            artifact_ref=data.artifact_ref,
            artifact_manifest_sha256=data.artifact_manifest_sha256,
            structure_digest=digest, reason=reason,
        ).to_record()
