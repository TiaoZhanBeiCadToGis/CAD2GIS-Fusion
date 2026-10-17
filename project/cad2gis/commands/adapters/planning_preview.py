"""Sealed G2 preview artifacts without project or native-write authority."""

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid5

from cad2gis.commands.models import ValidationSummary
from cad2gis.design.locking import interprocess_lock
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError, check_cancelled
from cad2gis.topology.planning_candidates import propose_network

from .survey import _sha


def preview(host, request, *, cancelled=None, ttl_seconds=900):
    from cad2gis.commands.v1_11 import NetworkPlanningParameters

    req = host.request_type.model_validate(
        request.to_record() if hasattr(request, "to_record") else request
    )
    if req.actor_id != host.actor_id or req.channel != host.allowed_channel:
        raise SceneError("AGENT_FORBIDDEN")
    params = NetworkPlanningParameters.model_validate(req.parameters)
    policy = host.planning_policies.get(params.policy_ref)
    if policy is None:
        raise SceneError("INVALID_REQUEST", reason="UNKNOWN_PLANNING_POLICY")
    if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
        raise SceneError("INVALID_REQUEST", reason="PLANNING_RUNTIME_LIMIT")
    deadline = time.monotonic() + params.timeout_seconds

    def check():
        check_cancelled(cancelled)
        if time.monotonic() >= deadline:
            raise SceneError("TIMEOUT", reason="PLANNING_PREVIEW_TIMEOUT")

    check()
    snapshot = host.read_snapshot()
    host._guard(req, snapshot)
    if (
        not snapshot.package.manifest.crs_confirmed
        or not snapshot.package.manifest.project_crs
    ):
        raise SceneError("CRS_REQUIRED")
    network_policy = None
    if policy.l3_network_policy_ref and host.network_service is not None:
        host._host(host.network_service, snapshot)
        network_policy = host.network_service.policies.get(policy.l3_network_policy_ref)
    binding = {
        "request_digest": fingerprint(req),
        "input_digest": fingerprint(snapshot),
        "policy_digest": fingerprint(policy),
        "engine_digest": host._engine(),
    }
    key = uuid5(
        host.bindings.project_uuid, "G2:" + host.actor_id + ":" + str(req.request_id)
    )
    parent = host.scratch_root / "planning_previews"
    parent.mkdir(exist_ok=True)
    root = parent / str(key)
    if parent.is_symlink() or root.is_symlink():
        raise SceneError("INVALID_REQUEST", reason="PLANNING_PREVIEW_PATH_UNSAFE")
    with interprocess_lock(root):
        if root.exists():
            pins = verify_artifacts(root)
            job = _read_json(relative_file(root, "job.json"))
            if (
                pins["metadata"].get("job_digest") != fingerprint(job)
                or job["binding"] != binding
            ):
                raise SceneError("PREVIEW_MISMATCH")
            derived = propose_network(
                snapshot.package,
                policy,
                params.to_record(),
                cancelled=lambda: check() or False,
                network_policy=network_policy,
            )
            if derived.to_record() != job["data"]:
                raise SceneError(
                    "PREVIEW_MISMATCH", reason="PLANNING_DERIVATION_MISMATCH"
                )
        else:
            data = propose_network(
                snapshot.package,
                policy,
                params.to_record(),
                cancelled=lambda: check() or False,
                network_policy=network_policy,
            )
            check()
            job = {
                "binding": binding,
                "expires_at": (
                    datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
                ).isoformat(),
                "data": data.to_record(),
            }
            with TemporaryDirectory(prefix=".fw-g2-", dir=parent) as temporary:
                staging = Path(temporary) / "job"
                staging.mkdir()
                (staging / "job.json").write_text(
                    json.dumps(job, ensure_ascii=False, allow_nan=False),
                    encoding="utf-8",
                )
                freeze_artifacts(
                    staging,
                    {
                        "artifact_kind": "G2_NETWORK_PLANNING",
                        "job_digest": fingerprint(job),
                    },
                )
                check()
                staging.rename(root)
        if datetime.fromisoformat(job["expires_at"]) <= datetime.now(timezone.utc):
            raise SceneError("PREVIEW_EXPIRED")
        sha = _sha(root / "conversion_bundle.json")
    host._guard(req, host.read_snapshot())
    if (
        fingerprint(host.planning_policies[params.policy_ref])
        != binding["policy_digest"]
        or host._engine() != binding["engine_digest"]
    ):
        raise SceneError("VERSION_CONFLICT", reason="PLANNING_POLICY_CHANGED")
    check()
    if datetime.fromisoformat(job["expires_at"]) <= datetime.now(timezone.utc):
        raise SceneError("PREVIEW_EXPIRED")
    wire = host.preview_type(
        preview_id=key,
        request_id=req.request_id,
        command_id=req.command_id,
        context=req.context,
        intent_sha256=fingerprint(req),
        diff_sha256=fingerprint([]),
        diff=[],
        artifact_binding_sha256=sha,
        expires_at=job["expires_at"],
        requires_approval=False,
        validation=ValidationSummary(status="UNVERIFIABLE"),
        provenance="REAL",
    )
    return host.result_type(
        request_id=req.request_id,
        command_id=req.command_id,
        status="PREVIEW",
        preview=wire,
        data={**job["data"], "artifact_ref": str(key), "artifact_manifest_sha256": sha},
        provenance="REAL",
        sample_kind=host.sample_kind,
        input_role="WORKING_DESIGN",
    )
