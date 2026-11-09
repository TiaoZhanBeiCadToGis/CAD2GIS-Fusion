"""Exact source-bound optical previews, replayed before G3 publication."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5

from cad2gis.commands.models import ValidationSummary, WireModel
from cad2gis.commands.v1_13 import OpticalParameters, OpticalPreviewData
from cad2gis.design.echo.optical_models import OpticalResult, OpticalRules
from cad2gis.design.echo.optical_projection import build_optical_problem
from cad2gis.design.echo.optical_seed import seed_optical
from cad2gis.design.echo.optical_solver import solve_optical
from cad2gis.design.echo.working import working_layer
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import Text, fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError, check_cancelled

from .echo_artifacts import _preview_lock, open_echo
from .echo_attestations import record_attestation, verify_attestation
from .optical_protection import check_layer_locks, locked_constraints
from .survey import _sha


class OpticalRegistration(WireModel):
    policy_ref: Text
    carrier_policy_ref: Text
    rules: OpticalRules


def registration(host, ref):
    value = host.optical_policies.get(ref)
    if value is None:
        raise SceneError("INVALID_REQUEST", reason="OPTICAL_POLICY_NOT_REGISTERED")
    return OpticalRegistration.model_validate(value.to_record())


def artifact_root(host, ref):
    parent = host.scratch_root / "optical_previews"
    parent.mkdir(exist_ok=True)
    root = parent / str(UUID(str(ref)))
    if parent.is_symlink() or root.is_symlink() or not root.resolve().is_relative_to(parent.resolve()):
        raise SceneError("INVALID_REQUEST", reason="OPTICAL_PATH_UNSAFE")
    return root


def carrier(host, snapshot, params, selected):
    if params.use_current:
        from .optical_committed import current_carrier

        return current_carrier(host, snapshot, selected)
    job, projection, portfolio, _ = open_echo(host, params.carrier_artifact_ref, snapshot,
                                            expected_sha=params.carrier_manifest_sha256)
    if job["params"]["policy_ref"] != selected.carrier_policy_ref:
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_CARRIER_POLICY_CHANGED")
    matches = [s for s in portfolio.solutions if s.structure_digest == params.carrier_structure_digest]
    if len(matches) != 1:
        raise SceneError("NOT_FOUND", reason="OPTICAL_EXACT_CARRIER_REQUIRED")
    basis = {key: params.to_record()[key] for key in (
        "carrier_artifact_ref", "carrier_manifest_sha256", "carrier_structure_digest")}
    basis["carrier_actor_id"] = job["binding"]["actor_id"]
    return job, projection, matches[0], basis


def constrained_problem(snapshot, projection, baseline, policy, basis):
    constraints = {k: dict(v) for k, v in basis.get("local_regeneration", {}).get("constraints", {}).items()}
    for kind, values in locked_constraints(snapshot, projection, policy.rules).items():
        target = constraints.setdefault(kind, {})
        if any(k in target and target[k] != v for k, v in values.items()):
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_LOCAL_MANUAL_LOCK_CONFLICT")
        target.update(values)
    return build_optical_problem(projection, baseline, policy.rules, **constraints)


def open_optical(host, ref, snapshot, *, expected_sha=None):
    root = artifact_root(host, ref)
    pins = verify_artifacts(root)
    sha = _sha(relative_file(root, "conversion_bundle.json"))
    if expected_sha is not None and sha != expected_sha:
        raise SceneError("PREVIEW_MISMATCH")
    job = _read_json(relative_file(root, "job.json"))
    verify_attestation(host.scratch_root, artifact_ref=ref, project_uuid=host.bindings.project_uuid,
                       actor_id=host.actor_id, job_digest=fingerprint(job), manifest_digest=sha)
    if pins["metadata"] != {"artifact_kind": "OPTICAL_WORKING_PREVIEW", "job_digest": fingerprint(job)}:
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_ARTIFACT_KIND_CHANGED")
    if job["artifact_ref"] != str(ref) or job["actor_id"] != host.actor_id or job["project_uuid"] != str(host.bindings.project_uuid):
        raise SceneError("CONTEXT_MISMATCH")
    if datetime.fromisoformat(job["expires_at"]) <= datetime.now(timezone.utc):
        raise SceneError("PREVIEW_EXPIRED")
    if job["input_digest"] != fingerprint(snapshot):
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_INPUT_CHANGED")
    params = OpticalParameters.model_validate(job["params"])
    policy = registration(host, params.optical_policy_ref)
    if job["rules_digest"] != fingerprint(policy) or job["engine_digest"] != host._engine():
        raise SceneError("VERSION_CONFLICT", reason="OPTICAL_RULES_OR_PRODUCER_CHANGED")
    _, projection, baseline, basis = carrier(host, snapshot, params, policy)
    if basis != job["carrier_basis"]:
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_CARRIER_BASIS_CHANGED")
    problem = constrained_problem(snapshot, projection, baseline, policy, basis)
    if problem.to_record() != job["problem"]:
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_MODEL_CHANGED")
    result = OpticalResult.model_validate(job["result"])
    if result.solution is None:
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_SOLUTION_REQUIRED")
    layer = working_layer(projection, baseline, problem, result.solution, host.bindings.project_uuid)
    check_layer_locks(snapshot, layer)
    if layer.to_record() != job["layer"]:
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_LAYER_CHANGED")
    return job, layer, sha


def preview_optical(host, req, *, cancelled=None, ttl_seconds=900):
    if req.actor_id != host.actor_id or req.channel != host.allowed_channel:
        raise SceneError("AGENT_FORBIDDEN")
    if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
        raise SceneError("INVALID_REQUEST", reason="OPTICAL_TTL_INVALID")
    check_cancelled(cancelled)
    snapshot = host.read_snapshot()
    host._guard(req, snapshot)
    params = OpticalParameters.model_validate(req.parameters)
    policy = registration(host, params.optical_policy_ref)
    ref = uuid5(host.bindings.project_uuid, "OPTICAL:" + host.actor_id + ":" + str(req.request_id))
    root = artifact_root(host, ref)
    with _preview_lock(root, cancelled):
        if root.exists():
            job, layer, sha = open_optical(host, ref, snapshot)
            if job["request_digest"] != fingerprint(req):
                raise SceneError("IDEMPOTENCY_CONFLICT")
        else:
            parent, projection, baseline, basis = carrier(host, snapshot, params, policy)
            problem = constrained_problem(snapshot, projection, baseline, policy, basis)
            seed = seed_optical(problem)
            check_cancelled(cancelled)
            result = solve_optical(problem, time_limit=params.time_limit_seconds, seeds=[seed] if seed else [])
            check_cancelled(cancelled)
            if result.solution is None:
                raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_NO_VERIFIED_CANDIDATE", model_status=result.status)
            layer = working_layer(projection, baseline, problem, result.solution, host.bindings.project_uuid)
            check_layer_locks(snapshot, layer)
            expires = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
            if not params.use_current:
                expires = min(expires, datetime.fromisoformat(parent["expires_at"]))
            job = {"artifact_ref": str(ref), "actor_id": host.actor_id, "project_uuid": str(host.bindings.project_uuid),
                "request_digest": fingerprint(req), "input_digest": fingerprint(snapshot),
                "rules_digest": fingerprint(policy), "engine_digest": host._engine(), "params": params.to_record(),
                "problem": problem.to_record(), "result": result.to_record(), "layer": layer.to_record(),
                "carrier_basis": basis, "carrier_projection": projection.to_record(),
                "carrier_baseline": baseline.to_record(), "expires_at": expires.isoformat()}
            with TemporaryDirectory(prefix=".fw-optical-", dir=root.parent) as temporary:
                staging = Path(temporary) / "job"
                staging.mkdir()
                (staging / "job.json").write_text(json.dumps(job, ensure_ascii=False, allow_nan=False), encoding="utf-8")
                freeze_artifacts(staging, {"artifact_kind": "OPTICAL_WORKING_PREVIEW", "job_digest": fingerprint(job)})
                check_cancelled(cancelled)
                staging.rename(root)
            sha = _sha(root / "conversion_bundle.json")
            record_attestation(host.scratch_root, artifact_ref=ref, project_uuid=host.bindings.project_uuid,
                               actor_id=host.actor_id, job_digest=fingerprint(job), manifest_digest=sha)
    check_cancelled(cancelled)
    host._guard(req, host.read_snapshot())
    # Policy objects are owner mutable: check again after solver/serialization.
    if fingerprint(registration(host, params.optical_policy_ref)) != job["rules_digest"] or host._engine() != job["engine_digest"]:
        raise SceneError("VERSION_CONFLICT", reason="OPTICAL_RULES_OR_PRODUCER_CHANGED")
    wire = host.preview_type(preview_id=ref, request_id=req.request_id, command_id=req.command_id,
        context=req.context, intent_sha256=fingerprint(req), diff_sha256=fingerprint([]), diff=[],
        artifact_binding_sha256=sha, expires_at=job["expires_at"], requires_approval=False,
        validation=ValidationSummary(status="UNVERIFIABLE"), provenance="REAL")
    missing = sorted({x for o in layer.objects for x in o.properties["pending_items"]})
    data = OpticalPreviewData(artifact_ref=ref, artifact_manifest_sha256=sha,
        optical_policy_ref=params.optical_policy_ref, input_digest=job["input_digest"], rules_digest=job["rules_digest"],
        result=job["result"], layer=layer, missing_items=missing,
        local_regeneration={k: v for k, v in job["carrier_basis"]["local_regeneration"].items() if k != "constraints"}
            if job["carrier_basis"].get("local_regeneration") else None)
    return host.result_type(request_id=req.request_id, command_id=req.command_id, status="PREVIEW", preview=wire,
                            data=data.to_record(), provenance="REAL", sample_kind=host.sample_kind, input_role="WORKING_DESIGN")
