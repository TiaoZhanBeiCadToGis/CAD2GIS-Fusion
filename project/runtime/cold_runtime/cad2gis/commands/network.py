"""Shared network preview commands; engineering state remains read-only."""

from datetime import datetime, timezone

from pydantic import ValidationError

from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError, check_cancelled

from .adapters.survey import _sha
from .models import CommandError
from .real import RealCommandProvider, SnapshotError
from .v1_4 import (
    NETWORK_COMMANDS,
    CommandPreviewV1_4,
    L0CandidateSummary,
    NetworkIssueSummary,
    NetworkPreviewData,
)


class NetworkCommandProvider(RealCommandProvider):
    def __init__(
        self,
        snapshot_loader,
        *,
        service,
        allowed_channel,
        actor_id,
        contract_version="1.4",
    ):
        if service.actor_id != actor_id:
            raise ValueError("trusted network actor must match")
        self._network = service
        self._preview_results = {}
        if contract_version == '1.13':
            from .v1_13 import CommandPreviewV1_13

            self._preview_type = CommandPreviewV1_13
        elif contract_version == '1.12':
            from .v1_12 import CommandPreviewV1_12

            self._preview_type = CommandPreviewV1_12
        elif contract_version == '1.11':
            from .v1_11 import CommandPreviewV1_11

            self._preview_type = CommandPreviewV1_11
        elif contract_version == '1.10':
            from .v1_10 import CommandPreviewV1_10

            self._preview_type = CommandPreviewV1_10
        elif contract_version == "1.9":
            from .v1_9 import CommandPreviewV1_9

            self._preview_type = CommandPreviewV1_9
        elif contract_version == "1.8":
            from .v1_8 import CommandPreviewV1_8

            self._preview_type = CommandPreviewV1_8
        elif contract_version == "1.7":
            from .v1_7 import CommandPreviewV1_7

            self._preview_type = CommandPreviewV1_7
        elif contract_version == "1.6":
            from .v1_6 import CommandPreviewV1_6

            self._preview_type = CommandPreviewV1_6
        elif contract_version == "1.5":
            from .v1_5 import CommandPreviewV1_5

            self._preview_type = CommandPreviewV1_5
        else:
            self._preview_type = CommandPreviewV1_4
        super().__init__(
            snapshot_loader,
            allowed_channel=allowed_channel,
            actor_id=actor_id,
            contract_version=contract_version,
        )

    def _load(self):
        snapshot = super()._load()
        manifest = snapshot.package.manifest
        if (manifest.project_uuid, manifest.scene_uuid, manifest.sample_kind) != (
            self._network.project_uuid,
            self._network.scene_uuid,
            self._network.sample_kind,
        ):
            raise SnapshotError("CONTEXT_MISMATCH")
        try:
            snapshot.source_binding["network_policies"] = {
                name: self._network.policy_binding(name)
                for name in sorted(self._network.policies)
            }
        except SceneError as exc:
            raise SnapshotError(exc.code, **exc.details) from exc
        return snapshot

    def _supports(self, key, snapshot):
        return (
            key in NETWORK_COMMANDS
            or key == "trace.run"
            or super()._supports(key, snapshot)
        )

    def _read(self, req, snapshot, params):
        if req.command_id != "trace.run":
            return super()._read(req, snapshot, params)
        from cad2gis.topology.assembly import build_network_snapshot
        from cad2gis.topology.trace_models import TraceOptions
        from cad2gis.topology.tracing import trace_snapshot

        try:
            self._network.policy_binding(params["policy_ref"])
            policy = self._network.policies[params["policy_ref"]]
            network = build_network_snapshot(snapshot.package, policy.assembly_rules)
            report = trace_snapshot(
                snapshot,
                network,
                {key: params[key] for key in TraceOptions.model_fields},
            )
            return report.to_record(), None
        except SceneError as exc:
            raise SnapshotError(exc.code, **exc.details) from exc

    def _failure(self, req, error):
        result = super()._failure(req, error)
        if error.code == "CANCELLED":
            result.status = "CANCELLED"
        return result

    def request(self, request):
        try:
            req = self._parse(request)
        except (ValidationError, TypeError, ValueError):
            return self._unavailable(request)
        if req.command_id in NETWORK_COMMANDS:
            return self._unavailable(req)
        return super().request(req)

    def preview(self, request, *, cancelled=None):
        req, prepared = None, None
        with self._lock:
            try:
                req = self._parse(request)
                self._authorize(req)
                if req.command_id not in NETWORK_COMMANDS:
                    return self._unavailable(req)
                snapshot = self._load()
                params = self._guard(req, snapshot)
                if req.request_id in self._preview_results:
                    result = self._preview_results[req.request_id]
                    if result.preview.expires_at <= datetime.now(timezone.utc):
                        raise SnapshotError("PREVIEW_EXPIRED")
                    self._network.open(
                        result.preview.preview_id,
                        snapshot,
                        cancelled=cancelled,
                        timeout_seconds=params["timeout_seconds"],
                    )
                    manifest = (
                        self._network.scratch_root
                        / "previews"
                        / str(result.preview.preview_id)
                        / "conversion_bundle.json"
                    )
                    if _sha(manifest) != result.preview.artifact_binding_sha256:
                        raise SnapshotError("PREVIEW_MISMATCH")
                    check_cancelled(cancelled)
                    self._guard(req, self._load())
                    if result.preview.expires_at <= datetime.now(timezone.utc):
                        raise SnapshotError("PREVIEW_EXPIRED")
                    return result.model_copy(deep=True)
                prepared = self._network.prepare(
                    snapshot,
                    params["policy_ref"],
                    cancelled=cancelled,
                    timeout_seconds=params["timeout_seconds"],
                )
                self._guard(req, self._load())
                root = (
                    self._network.scratch_root / "previews" / str(prepared.preview_id)
                )
                manifest_hash = _sha(root / "conversion_bundle.json")
                metadata = self._network.policy_binding(params["policy_ref"])
                network, inventory = prepared.network, prepared.inventory
                issues = [
                    NetworkIssueSummary(
                        **{
                            name: getattr(row, name)
                            for name in NetworkIssueSummary.model_fields
                        }
                    )
                    for row in inventory.issues[:100]
                ]
                candidates = [
                    L0CandidateSummary(
                        candidate_uuid=row.fw_uuid,
                        from_uuid=row.from_uuid,
                        to_uuid=row.to_uuid,
                        relation_type=row.relation_type,
                        endpoint_field=row.endpoint_field,
                        evidence_uuids=row.evidence_uuids,
                        rule_version=row.rule_version,
                        source_fingerprint=row.source_fingerprint,
                    )
                    for row in network.proposed_relations[:100]
                ]
                data = NetworkPreviewData(
                    artifact_ref=prepared.preview_id,
                    artifact_manifest_sha256=manifest_hash,
                    business_digest=prepared.business_digest,
                    network_fingerprint=network.topology_fingerprint,
                    inventory_fingerprint=inventory.inventory_fingerprint,
                    policy_digest=metadata["policy_digest"],
                    object_count=network.object_count,
                    confirmed_relation_count=len(network.confirmed_relation_uuids),
                    optical_component_count=len(network.components),
                    carrier_component_count=len(network.carrier_components),
                    issue_count=len(inventory.issues),
                    l0_candidate_count=len(network.proposed_relations),
                    capacity_check_count=len(inventory.capacity_checks),
                    zpm_check_count=len(inventory.zpm_checks),
                    issues=issues,
                    l0_candidates=candidates,
                    capacity_checks=inventory.capacity_checks[:100],
                    zpm_checks=inventory.zpm_checks[:100],
                    has_more=any(
                        len(rows) > 100
                        for rows in (
                            inventory.issues,
                            network.proposed_relations,
                            inventory.capacity_checks,
                            inventory.zpm_checks,
                        )
                    ),
                    missing_items=sorted(
                        set(inventory.missing_items) | {"L1_L2_L3_NOT_IMPLEMENTED"}
                    ),
                )
                preview = self._preview_type(
                    preview_id=prepared.preview_id,
                    request_id=req.request_id,
                    command_id=req.command_id,
                    context=req.context.model_copy(deep=True),
                    intent_sha256=fingerprint(req),
                    diff_sha256=fingerprint([]),
                    artifact_binding_sha256=manifest_hash,
                    expires_at=prepared.expires_at,
                    requires_approval=False,
                    validation=inventory.validation,
                    provenance="REAL",
                )
                result = self._result_type(
                    request_id=req.request_id,
                    command_id=req.command_id,
                    status="PREVIEW",
                    data=data.to_record(),
                    preview=preview,
                    provenance="REAL",
                    sample_kind=self._network.sample_kind,
                    input_role=getattr(
                        snapshot.package.manifest, "input_role", "NOT_RECORDED"
                    ),
                )
                self._preview_results[req.request_id] = result.model_copy(deep=True)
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
                    and req.request_id not in self._preview_results
                ):
                    self._network.discard(prepared.preview_id)
