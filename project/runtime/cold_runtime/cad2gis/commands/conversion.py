"""Shared real conversion previews layered over the read-only provider."""

from datetime import datetime, timezone

from pydantic import ValidationError

from cad2gis.scene.models import fingerprint

from .models import CommandError
from .real import RealCommandProvider, SnapshotError
from .v1_3 import CommandPreviewV1_3, ConversionPreviewData


class ConversionCommandProvider(RealCommandProvider):
    def __init__(
        self,
        snapshot_loader,
        *,
        service,
        allowed_channel,
        actor_id,
        contract_version="1.3",
    ):
        if service.actor_id != actor_id:
            raise ValueError("trusted conversion actor must match")
        self._conversion = service
        if contract_version == '1.13':
            from .v1_13 import CommandPreviewV1_13

            self._conversion_preview_type = CommandPreviewV1_13
        elif contract_version == '1.12':
            from .v1_12 import CommandPreviewV1_12

            self._conversion_preview_type = CommandPreviewV1_12
        elif contract_version == '1.11':
            from .v1_11 import CommandPreviewV1_11

            self._conversion_preview_type = CommandPreviewV1_11
        elif contract_version == '1.10':
            from .v1_10 import CommandPreviewV1_10

            self._conversion_preview_type = CommandPreviewV1_10
        elif contract_version == "1.9":
            from .v1_9 import CommandPreviewV1_9

            self._conversion_preview_type = CommandPreviewV1_9
        elif contract_version == "1.8":
            from .v1_8 import CommandPreviewV1_8

            self._conversion_preview_type = CommandPreviewV1_8
        elif contract_version == "1.7":
            from .v1_7 import CommandPreviewV1_7

            self._conversion_preview_type = CommandPreviewV1_7
        elif contract_version == "1.6":
            from .v1_6 import CommandPreviewV1_6

            self._conversion_preview_type = CommandPreviewV1_6
        else:
            self._conversion_preview_type = CommandPreviewV1_3
        self._preview_results = {}
        super().__init__(
            snapshot_loader,
            allowed_channel=allowed_channel,
            actor_id=actor_id,
            contract_version=contract_version,
        )

    def _failure(self, req, error):
        result = super()._failure(req, error)
        if error.code == "CANCELLED":
            result.status = "CANCELLED"
        return result

    def _load(self):
        from cad2gis.scene.service import SceneError

        snapshot = super()._load()
        manifest = snapshot.package.manifest
        if (manifest.project_uuid, manifest.scene_uuid, manifest.sample_kind) != (
            self._conversion.project_uuid,
            self._conversion.scene_uuid,
            self._conversion.sample_kind,
        ):
            raise SnapshotError("CONTEXT_MISMATCH")
        try:
            snapshot.source_binding["conversion_inputs"] = {
                name: self._conversion.input_binding(name)
                for name in sorted(self._conversion.resources)
            }
        except SceneError as exc:
            raise SnapshotError(exc.code, **exc.details) from exc
        return snapshot

    def _supports(self, key, snapshot):
        return key == "conversion.preview" or super()._supports(key, snapshot)

    def request(self, request):
        try:
            req = self._parse(request)
        except (ValidationError, TypeError, ValueError):
            return self._unavailable(request)
        if req.command_id == "conversion.preview":
            return self._unavailable(req)
        return super().request(req)

    def preview(self, request, *, cancelled=None):
        from cad2gis.commands.adapters.survey import _sha
        from cad2gis.scene.conversion_artifacts import MANIFEST
        from cad2gis.scene.service import SceneError

        req = None
        converted = None
        with self._lock:
            try:
                req = self._parse(request)
                self._authorize(req)
                if req.command_id != "conversion.preview":
                    return self._unavailable(req)
                snapshot = self._load()
                params = self._guard(req, snapshot)
                if not snapshot.package.manifest.crs_confirmed:
                    raise SnapshotError("CRS_REQUIRED")
                if req.request_id in self._preview_results:
                    result = self._preview_results[req.request_id]
                    if result.preview.expires_at <= datetime.now(timezone.utc):
                        raise SnapshotError("PREVIEW_EXPIRED")
                    self._conversion.open(result.preview.preview_id)
                    current_hash = _sha(
                        self._conversion.scratch_root
                        / "previews"
                        / str(result.preview.preview_id)
                        / MANIFEST
                    )
                    if current_hash != result.preview.artifact_binding_sha256:
                        raise SnapshotError("PREVIEW_MISMATCH")
                    return result.model_copy(deep=True)
                resource = self._conversion.resources.get(params["source_ref"])
                if resource is None:
                    raise SnapshotError(
                        "INVALID_REQUEST", reason="UNKNOWN_SOURCE_REFERENCE"
                    )
                if not resource.crs_confirmed or resource.source_epsg is None:
                    raise SnapshotError("CRS_REQUIRED")
                from pyproj import CRS

                target = CRS(snapshot.package.manifest.project_crs).to_epsg()
                if target is None:
                    raise SnapshotError("CRS_REQUIRED")
                converted = self._conversion.prepare(
                    params["source_ref"],
                    source_epsg=resource.source_epsg,
                    target_epsg=target,
                    crs_confirmed=True,
                    timeout_seconds=params["timeout_seconds"],
                    cancelled=cancelled,
                )
                try:
                    self._guard(req, self._load())
                except SnapshotError:
                    self._conversion.discard(converted.preview_id)
                    raise
                manifest_hash = _sha(
                    self._conversion.scratch_root
                    / "previews"
                    / str(converted.preview_id)
                    / MANIFEST
                )
                data = ConversionPreviewData(
                    artifact_ref=converted.preview_id,
                    artifact_manifest_sha256=manifest_hash,
                    business_digest=converted.business_digest,
                    layer_counts=converted.layer_counts,
                    source_sha256=converted.snapshot.source_binding["source_sha256"],
                    config_digest=converted.snapshot.source_binding["config_digest"],
                    audit=converted.snapshot.cad_audit,
                    missing_items=converted.snapshot.package.manifest.missing_items,
                )
                preview = self._conversion_preview_type(
                    preview_id=converted.preview_id,
                    request_id=req.request_id,
                    command_id=req.command_id,
                    context=req.context.model_copy(deep=True),
                    intent_sha256=fingerprint(req),
                    diff_sha256=fingerprint([]),
                    artifact_binding_sha256=manifest_hash,
                    expires_at=converted.expires_at,
                    requires_approval=False,
                    validation=converted.snapshot.project_validation,
                    provenance="REAL",
                )
                result = self._result_type(
                    request_id=req.request_id,
                    command_id=req.command_id,
                    status="PREVIEW",
                    data=data.to_record(),
                    preview=preview,
                    provenance="REAL",
                    sample_kind=self._conversion.sample_kind,
                    input_role=resource.input_role,
                )
                self._preview_results[req.request_id] = result.model_copy(deep=True)
                return result
            except SceneError as exc:
                return self._failure(
                    req,
                    CommandError(
                        code=exc.code,
                        message_key=f"error.{exc.code.lower()}",
                        details=exc.details,
                    ),
                )
            except SnapshotError as exc:
                return self._failure(req, exc.error)
            except (ValidationError, ValueError, TypeError, OSError):
                return self._failure(
                    req,
                    CommandError(
                        code="INVALID_REQUEST", message_key="error.invalid_request"
                    ),
                )
            finally:
                if (
                    converted is not None
                    and req is not None
                    and req.request_id not in self._preview_results
                ):
                    self._conversion.discard(converted.preview_id)
