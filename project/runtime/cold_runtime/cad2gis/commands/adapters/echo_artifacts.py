"""Input/producer/policy-bound ECHO previews and independently checked replay."""

import json
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid5

from cad2gis.commands.models import ValidationSummary
from cad2gis.commands.v1_12 import EchoParameters
from cad2gis.design.echo.layers import solution_layers
from cad2gis.design.echo.models import EchoPortfolio
from cad2gis.design.echo.oracle import verify_echo
from cad2gis.design.echo.projection import (
    EchoResearchPolicy,
    project_echo,
)
from cad2gis.design.echo.solver import solve_echo
from cad2gis.design.locking import InterprocessLockError, interprocess_lock
from cad2gis.scene.conversion_artifacts import (
    freeze_artifacts,
    relative_file,
    verify_artifacts,
)
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError, check_cancelled

from .echo_attestations import record_attestation, verify_attestation
from .survey import _sha
from .working_state import state_of


def _protection(host, snapshot, *, supported_locks=()):
    state = state_of(snapshot)
    if (
        set(state.locks) - set(supported_locks)
        or state.stage_reviews.get("decisions")
        or state.stage_reviews.get("pbo_locations")
    ):
        raise SceneError(
            "CAPABILITY_UNAVAILABLE", reason="ECHO_PROTECTED_DESIGN_ADAPTER_REQUIRED"
        )
    stacks = {}
    for event in host._native()._events:
        stack = stacks.setdefault(event["option_key"], [])
        if event["transaction"]["action"] == "UNDO":
            if stack:
                stack.pop()
        else:
            stack.append(event)
    if any(
        event["transaction"]["action"] == "MODIFY"
        for stack in stacks.values()
        for event in stack
    ):
        raise SceneError(
            "CAPABILITY_UNAVAILABLE", reason="ECHO_PROTECTED_DESIGN_ADAPTER_REQUIRED"
        )
    for option in host._generation_workspace().options:
        scenario = option.scenario
        if scenario.metadata.get("staged_manual_locks") or any(
            x.design_status.value in {"APPROVED", "REJECTED", "NEEDS_INFORMATION"}
            for x in [*scenario.candidate_objects, *scenario.candidate_relations]
        ):
            raise SceneError(
                "CAPABILITY_UNAVAILABLE",
                reason="ECHO_PROTECTED_DESIGN_ADAPTER_REQUIRED",
            )


def _policy(host, ref):
    row = host.echo_policies.get(ref)
    if row is None:
        raise SceneError("INVALID_REQUEST", reason="UNKNOWN_ECHO_POLICY")
    return EchoResearchPolicy.model_validate(row.to_record())


def _policy_digest(host, policy):
    network = host.echo_networks.get(policy.policy_ref)
    return (fingerprint(policy) if network is None else
            fingerprint({"policy": policy.to_record(), "network": network.to_record()}))


def _projection(host, snapshot, policy):
    return project_echo(snapshot.package, policy, network=host.echo_networks.get(policy.policy_ref))


def _root(host, artifact_ref):
    parent = host.scratch_root / "echo_previews"
    parent.mkdir(exist_ok=True)
    root = parent / str(UUID(str(artifact_ref)))
    if (
        parent.is_symlink()
        or root.is_symlink()
        or not root.resolve().is_relative_to(parent.resolve())
    ):
        raise SceneError("INVALID_REQUEST", reason="ECHO_PATH_UNSAFE")
    return root


def open_echo(host, artifact_ref, snapshot, *, expected_sha=None, cancelled=None):
    root = _root(host, artifact_ref)
    pins = verify_artifacts(root)
    sha = _sha(relative_file(root, "conversion_bundle.json"))
    if expected_sha is not None and sha != expected_sha:
        raise SceneError("PREVIEW_MISMATCH")
    job = _read_json(relative_file(root, "job.json"))
    verify_attestation(
        host.scratch_root,
        artifact_ref=artifact_ref,
        project_uuid=host.bindings.project_uuid,
        actor_id=host.actor_id,
        job_digest=fingerprint(job),
        manifest_digest=sha,
    )
    if pins["metadata"].get("artifact_kind") != "ECHO_RESEARCH_PREVIEW" or pins[
        "metadata"
    ].get("job_digest") != fingerprint(job):
        raise SceneError("PREVIEW_MISMATCH")
    binding = job["binding"]
    if (
        binding["project_uuid"] != str(host.bindings.project_uuid)
        or binding["actor_id"] != host.actor_id
        or job["artifact_ref"] != str(artifact_ref)
    ):
        raise SceneError("CONTEXT_MISMATCH")
    if datetime.fromisoformat(job["expires_at"]) <= datetime.now(timezone.utc):
        raise SceneError("PREVIEW_EXPIRED")
    policy = _policy(host, job["params"]["policy_ref"])
    if binding["engine_digest"] != host._engine() or binding[
        "policy_digest"
    ] != _policy_digest(host, policy):
        raise SceneError("VERSION_CONFLICT", reason="ECHO_POLICY_OR_PRODUCER_CHANGED")
    if binding["input_digest"] != fingerprint(snapshot):
        raise SceneError("PREVIEW_MISMATCH", reason="ECHO_INPUT_CHANGED")
    _protection(host, snapshot)
    projection = _projection(host, snapshot, policy)
    if projection.to_record() != job["projection"]:
        raise SceneError("PREVIEW_MISMATCH", reason="ECHO_PROJECTION_CHANGED")
    portfolio = EchoPortfolio.model_validate(job["portfolio"])
    if (
        portfolio.problem_digest != fingerprint(projection.problem)
        or not portfolio.solutions
    ):
        raise SceneError("PREVIEW_MISMATCH", reason="ECHO_MODEL_BINDING_CHANGED")
    structures = [x.structure_digest for x in portfolio.solutions]
    if len(set(structures)) != len(structures) or any(
        verify_echo(projection.problem, row, controls=projection.flow_controls).status != "PASS"
        for row in portfolio.solutions
    ):
        raise SceneError("PREVIEW_MISMATCH", reason="ECHO_ORACLE_REJECTED")
    layers = [
        solution_layers(projection, row, artifact_ref, host.bindings.project_uuid)
        for row in portfolio.solutions
    ]
    if layers != job["layers"]:
        raise SceneError("PREVIEW_MISMATCH", reason="ECHO_LAYER_DERIVATION_CHANGED")
    check_cancelled(cancelled)
    return job, projection, portfolio, sha


@contextmanager
def _preview_lock(root, cancelled):
    """Bound concurrent retries while observing cancellation during acquisition."""
    deadline = time.monotonic() + 10.0
    with ExitStack() as stack:
        while True:
            check_cancelled(cancelled)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise SceneError("TIMEOUT", reason="ECHO_PREVIEW_BUSY")
            try:
                stack.enter_context(
                    interprocess_lock(root, timeout_seconds=min(0.1, remaining))
                )
            except InterprocessLockError:
                continue
            break
        check_cancelled(cancelled)
        yield


def preview_echo(host, req, *, cancelled=None, ttl_seconds=900):
    if req.actor_id != host.actor_id or req.channel != host.allowed_channel:
        raise SceneError("AGENT_FORBIDDEN")
    if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
        raise SceneError("INVALID_REQUEST", reason="ECHO_PREVIEW_TTL_INVALID")
    params = EchoParameters.model_validate(req.parameters)
    check_cancelled(cancelled)
    snapshot = host.read_snapshot()
    host._guard(req, snapshot)
    _protection(host, snapshot)
    policy = _policy(host, params.policy_ref)
    artifact_ref = uuid5(
        host.bindings.project_uuid, "ECHO:" + host.actor_id + ":" + str(req.request_id)
    )
    root = _root(host, artifact_ref)
    with _preview_lock(root, cancelled):
        if root.exists():
            job, projection, portfolio, sha = open_echo(
                host, artifact_ref, snapshot, cancelled=cancelled
            )
            if job["request_digest"] != fingerprint(req):
                raise SceneError("IDEMPOTENCY_CONFLICT")
        else:
            projection = _projection(host, snapshot, policy)
            portfolio = solve_echo(
                projection.problem,
                controls=projection.flow_controls,
                count=params.count,
                time_limit=params.time_limit_seconds,
                cancelled=cancelled,
            )
            if not portfolio.solutions:
                raise SceneError(
                    "CAPABILITY_UNAVAILABLE",
                    reason="ECHO_NO_VERIFIED_CANDIDATE",
                    model_status=portfolio.status,
                    missing_items=portfolio.missing_items,
                )
            job = {
                "artifact_ref": str(artifact_ref),
                "request_digest": fingerprint(req),
                "params": params.to_record(),
                "expires_at": (
                    datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
                ).isoformat(),
                "binding": {
                    "project_uuid": str(host.bindings.project_uuid),
                    "actor_id": host.actor_id,
                    "input_digest": fingerprint(snapshot),
                    "policy_digest": _policy_digest(host, policy),
                    "engine_digest": host._engine(),
                },
                "projection": projection.to_record(),
                "portfolio": portfolio.to_record(),
                "layers": [
                    solution_layers(
                        projection, row, artifact_ref, host.bindings.project_uuid
                    )
                    for row in portfolio.solutions
                ],
            }
            with TemporaryDirectory(prefix=".fw-echo-", dir=root.parent) as temporary:
                staging = Path(temporary) / "job"
                staging.mkdir()
                (staging / "job.json").write_text(
                    json.dumps(job, ensure_ascii=False, allow_nan=False),
                    encoding="utf-8",
                )
                freeze_artifacts(
                    staging,
                    {
                        "artifact_kind": "ECHO_RESEARCH_PREVIEW",
                        "job_digest": fingerprint(job),
                    },
                )
                check_cancelled(cancelled)
                staging.rename(root)
            sha = _sha(root / "conversion_bundle.json")
            record_attestation(
                host.scratch_root,
                artifact_ref=artifact_ref,
                project_uuid=host.bindings.project_uuid,
                actor_id=host.actor_id,
                job_digest=fingerprint(job),
                manifest_digest=sha,
            )
    check_cancelled(cancelled)
    host._guard(req, host.read_snapshot())
    if (
        _policy_digest(host, _policy(host, params.policy_ref)) != job["binding"]["policy_digest"]
        or host._engine() != job["binding"]["engine_digest"]
    ):
        raise SceneError("VERSION_CONFLICT", reason="ECHO_POLICY_OR_PRODUCER_CHANGED")
    wire = host.preview_type(
        preview_id=artifact_ref,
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
        data={
            "artifact_ref": str(artifact_ref),
            "artifact_manifest_sha256": sha,
            "policy_ref": policy.policy_ref,
            "policy_digest": job["binding"]["policy_digest"],
            "input_digest": job["binding"]["input_digest"],
            "portfolio": portfolio.to_record(),
            "layers": job["layers"],
            "demand_count": len(projection.problem.demands),
            "service_units": sum(x.units for x in projection.problem.demands),
            "service_unit": projection.problem.service_unit,
            "zero_demand_count": len(projection.zero_demand_ids),
            "missing_items": portfolio.missing_items,
            "publication_status": "NOT_PUBLISHED",
            "construction_grade": False,
        },
        provenance="REAL",
        sample_kind=host.sample_kind,
        input_role="WORKING_DESIGN",
    )
