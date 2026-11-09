"""Versioned real change-set impact preview; no project write side effects."""

from datetime import datetime, timezone

from pydantic import ValidationError

from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError, check_cancelled

from .adapters.survey import _sha
from .models import Change, CommandError, ValidationSummary
from .network import NetworkCommandProvider
from .real import SnapshotError
from .v1_5 import CapacityChangeSummary, CommandPreviewV1_5, ImpactPreviewData


class ImpactCommandProvider(NetworkCommandProvider):
    def __init__(
        self,
        snapshot_loader,
        *,
        service,
        impact_service,
        allowed_channel,
        actor_id,
        contract_version="1.5",
    ):
        if (
            service.project_uuid,
            service.scene_uuid,
            service.actor_id,
            service.sample_kind,
        ) != (
            impact_service.project_uuid,
            impact_service.scene_uuid,
            impact_service.actor_id,
            impact_service.sample_kind,
        ):
            raise ValueError("network and impact host bindings must match")
        self._impact = impact_service
        if contract_version == '1.13':
            from .v1_13 import CommandPreviewV1_13

            self._impact_preview_type = CommandPreviewV1_13
        elif contract_version == '1.12':
            from .v1_12 import CommandPreviewV1_12

            self._impact_preview_type = CommandPreviewV1_12
        elif contract_version == '1.11':
            from .v1_11 import CommandPreviewV1_11

            self._impact_preview_type = CommandPreviewV1_11
        elif contract_version == '1.10':
            from .v1_10 import CommandPreviewV1_10

            self._impact_preview_type = CommandPreviewV1_10
        elif contract_version == "1.9":
            from .v1_9 import CommandPreviewV1_9

            self._impact_preview_type = CommandPreviewV1_9
        elif contract_version == "1.8":
            from .v1_8 import CommandPreviewV1_8

            self._impact_preview_type = CommandPreviewV1_8
        elif contract_version == "1.7":
            from .v1_7 import CommandPreviewV1_7

            self._impact_preview_type = CommandPreviewV1_7
        elif contract_version == "1.6":
            from .v1_6 import CommandPreviewV1_6

            self._impact_preview_type = CommandPreviewV1_6
        else:
            self._impact_preview_type = CommandPreviewV1_5
        self._impact_results = {}
        super().__init__(
            snapshot_loader,
            service=service,
            allowed_channel=allowed_channel,
            actor_id=actor_id,
            contract_version=contract_version,
        )

    def _load(self):
        snapshot = super()._load()
        try:
            self._impact._snapshot(snapshot)
            snapshot.source_binding["impact_policies"] = {
                key: self._impact.policy_binding(key)
                for key in sorted(self._impact.policies)
            }
        except SceneError as exc:
            raise SnapshotError(exc.code, **exc.details) from exc
        return snapshot

    def _supports(self, key, snapshot):
        return key == "design.preview_impact" or super()._supports(key, snapshot)

    def request(self, request):
        try:
            req = self._parse(request)
        except (ValidationError, ValueError, TypeError):
            return self._unavailable(request)
        if req.command_id == "design.preview_impact":
            return self._unavailable(req)
        return super().request(req)

    @staticmethod
    def _data(prepared, manifest_hash):
        report = prepared.report
        objects = sorted(
            set(
                report.added_object_uuids
                + report.removed_object_uuids
                + report.changed_object_uuids
            ),
            key=str,
        )
        relations = sorted(
            set(
                report.added_relation_uuids
                + report.removed_relation_uuids
                + report.changed_relation_uuids
            ),
            key=str,
        )
        lists = [
            objects,
            relations,
            report.before_downstream_premise_uuids,
            report.after_downstream_premise_uuids,
            report.spatial_premise_uuids,
            report.capacity_changes,
            report.candidate_invalidations,
            report.validation.issue_uuids,
        ]
        return ImpactPreviewData(
            artifact_ref=prepared.preview_id,
            artifact_manifest_sha256=manifest_hash,
            business_digest=prepared.business_digest,
            changeset_digest=prepared.changeset_digest,
            report_fingerprint=report.impact_fingerprint,
            before_fingerprint=report.before_fingerprint,
            assessed_after_fingerprint=report.assessed_after_fingerprint,
            changed_object_count=len(objects),
            changed_relation_count=len(relations),
            before_premise_count=len(lists[2]),
            after_premise_count=len(lists[3]),
            spatial_premise_count=len(lists[4]),
            capacity_change_count=len(lists[5]),
            candidate_invalidation_count=len(lists[6]),
            validation_issue_count=len(lists[7]),
            changed_object_uuids=objects[:100],
            changed_relation_uuids=relations[:100],
            before_premise_uuids=lists[2][:100],
            after_premise_uuids=lists[3][:100],
            spatial_premise_uuids=lists[4][:100],
            capacity_changes=[
                CapacityChangeSummary(
                    resource_uuid=x.resource_uuid,
                    rule_id=x.rule_id,
                    before_status=x.before.status if x.before else None,
                    after_status=x.after.status if x.after else None,
                    before_known_demand=x.before.known_demand if x.before else None,
                    after_known_demand=x.after.known_demand if x.after else None,
                )
                for x in report.capacity_changes[:100]
            ],
            candidate_invalidations=report.candidate_invalidations[:100],
            validation=ValidationSummary(
                status=report.validation.status,
                blocking_count=report.validation.blocking_count,
                issue_uuids=report.validation.issue_uuids[:100],
            ),
            missing_items=report.missing_items,
            report_truncated=report.truncated,
            has_more=any(len(x) > 100 for x in lists),
        )

    def preview(self, request, *, cancelled=None):
        req, prepared = None, None
        with self._lock:
            try:
                req = self._parse(request)
                self._authorize(req)
                if req.command_id != "design.preview_impact":
                    return super().preview(req, cancelled=cancelled)
                snapshot = self._load()
                params = self._guard(req, snapshot)
                if req.request_id in self._impact_results:
                    result = self._impact_results[req.request_id]
                    if result.preview.expires_at <= datetime.now(timezone.utc):
                        raise SnapshotError("PREVIEW_EXPIRED")
                    self._impact.open(
                        result.preview.preview_id,
                        snapshot,
                        cancelled=cancelled,
                        timeout_seconds=params["timeout_seconds"],
                    )
                    path = (
                        self._impact.scratch_root
                        / "previews"
                        / str(result.preview.preview_id)
                        / "conversion_bundle.json"
                    )
                    if _sha(path) != result.preview.artifact_binding_sha256:
                        raise SnapshotError("PREVIEW_MISMATCH")
                    check_cancelled(cancelled)
                    self._guard(req, self._load())
                    if result.preview.expires_at <= datetime.now(timezone.utc):
                        raise SnapshotError("PREVIEW_EXPIRED")
                    return result.model_copy(deep=True)
                prepared = self._impact.prepare(
                    snapshot,
                    params["policy_ref"],
                    params["changeset"],
                    cancelled=cancelled,
                    timeout_seconds=params["timeout_seconds"],
                )
                self._guard(req, self._load())
                manifest_hash = _sha(
                    self._impact.scratch_root
                    / "previews"
                    / str(prepared.preview_id)
                    / "conversion_bundle.json"
                )
                changes = sorted(
                    params["changeset"]["changes"],
                    key=lambda x: (x["target"]["fw_uuid"], x["field"], x["operation"]),
                )
                preview = self._impact_preview_type(
                    preview_id=prepared.preview_id,
                    request_id=req.request_id,
                    command_id=req.command_id,
                    context=req.context.model_copy(deep=True),
                    intent_sha256=fingerprint(req),
                    diff_sha256=fingerprint(changes),
                    diff=[Change.model_validate(x) for x in changes],
                    artifact_binding_sha256=manifest_hash,
                    expires_at=prepared.expires_at,
                    requires_approval=False,
                    validation=prepared.report.validation,
                    provenance="REAL",
                )
                result = self._result_type(
                    request_id=req.request_id,
                    command_id=req.command_id,
                    status="PREVIEW",
                    data=self._data(prepared, manifest_hash).to_record(),
                    preview=preview,
                    provenance="REAL",
                    sample_kind=snapshot.package.manifest.sample_kind,
                    input_role=getattr(
                        snapshot.package.manifest, "input_role", "NOT_RECORDED"
                    ),
                )
                self._impact_results[req.request_id] = result.model_copy(deep=True)
                return result
            except SceneError as exc:
                return self._failure(
                    req,
                    CommandError(
                        code=exc.code,
                        message_key="error." + exc.code.lower(),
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
                    prepared is not None
                    and req is not None
                    and req.request_id not in self._impact_results
                ):
                    self._impact.discard(prepared.preview_id)
