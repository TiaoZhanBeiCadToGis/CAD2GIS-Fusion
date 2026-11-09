"""Rehydrate installed provenance without reviving an expired preview grant."""

from cad2gis.commands.execution_store import stored_result
from cad2gis.design.echo.models import EchoPortfolio, EchoSolution
from cad2gis.design.echo.optical_models import OpticalProblem, OpticalSolution
from cad2gis.design.echo.optical_projection import build_optical_problem
from cad2gis.design.echo.optical_regeneration import local_constraints, rebase_carrier
from cad2gis.design.echo.oracle import verify_echo
from cad2gis.design.echo.projection import EchoProjection
from cad2gis.scene.conversion_artifacts import relative_file, verify_artifacts
from cad2gis.scene.models import fingerprint
from cad2gis.scene.package import _read_json
from cad2gis.scene.service import SceneError

from .echo_artifacts import _policy, _projection, _protection, _root
from .echo_attestations import verify_attestation
from .optical_protection import locked_constraints
from .survey import _sha
from .working_state import state_of


def current_records(snapshot):
    state = state_of(snapshot)
    selected = state.stage_reviews.get("installed_optical")
    if selected is None:
        raise SceneError("NOT_FOUND", reason="OPTICAL_CURRENT_INSTALLATION_REQUIRED")
    records = {str(r.fw_uuid): r for r in [*snapshot.package.objects, *snapshot.package.topology]}
    if any(k not in records or fingerprint(records[k]) != value for k, value in selected["record_digests"].items()):
        raise SceneError("CAPABILITY_UNAVAILABLE", reason="OPTICAL_MANUAL_EDIT_ADAPTER_REQUIRED")
    return selected


def _attested_job(host, root, sha, actor, kind):
    pins = verify_artifacts(root)
    actual = _sha(relative_file(root, "conversion_bundle.json"))
    job = _read_json(relative_file(root, "job.json"))
    if actual != sha or pins["metadata"] != {"artifact_kind": kind, "job_digest": fingerprint(job)}:
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_COMMITTED_ARTIFACT_CHANGED")
    verify_attestation(host.scratch_root, artifact_ref=job["artifact_ref"], project_uuid=host.bindings.project_uuid,
                       actor_id=actor, job_digest=fingerprint(job), manifest_digest=actual)
    return job


def current_carrier(host, snapshot, registration):
    from .optical_artifacts import artifact_root

    selected = current_records(snapshot)
    records = [r for r in host.store.records() if r["state"] == "COMPLETED"
               and r["intent"]["request"]["request_id"] == selected["installation_request_id"]
               and r["intent"]["request"]["command_id"] == "design.install_optical"
               and stored_result(r["result"]).status == "SUCCEEDED"]
    if len(records) != 1:
        raise SceneError("NOT_FOUND", reason="OPTICAL_COMPLETED_INSTALLATION_REQUIRED")
    committed = records[0]
    expected = committed["plan"]["native_semantic"]["optical_installation"]
    if any(selected[k] != expected[k] for k in ("artifact_ref", "artifact_manifest_sha256", "solution_digest")):
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_INSTALLATION_POINTER_CHANGED")
    actor = committed["intent"]["request"]["actor_id"]
    job = _attested_job(host, artifact_root(host, selected["artifact_ref"]),
                       selected["artifact_manifest_sha256"], actor, "OPTICAL_WORKING_PREVIEW")
    if job["actor_id"] != actor or job["project_uuid"] != str(host.bindings.project_uuid):
        raise SceneError("CONTEXT_MISMATCH")
    basis = job["carrier_basis"]
    parent = _attested_job(host, _root(host, basis["carrier_artifact_ref"]),
                          basis["carrier_manifest_sha256"], basis["carrier_actor_id"], "ECHO_RESEARCH_PREVIEW")
    if parent["binding"]["project_uuid"] != str(host.bindings.project_uuid):
        raise SceneError("CONTEXT_MISMATCH")
    if parent["params"]["policy_ref"] != registration.carrier_policy_ref:
        raise SceneError("VERSION_CONFLICT", reason="OPTICAL_CURRENT_CARRIER_POLICY_CHANGED")
    projection = _projection(host, snapshot, _policy(host, registration.carrier_policy_ref))
    portfolio = EchoPortfolio.model_validate(parent["portfolio"])
    matches = [s for s in portfolio.solutions if s.structure_digest == basis["carrier_structure_digest"]]
    prior = EchoProjection.model_validate(job.get("carrier_projection", parent["projection"]))
    baseline = EchoSolution.model_validate(job["carrier_baseline"]) if "carrier_baseline" in job else matches[0] if len(matches) == 1 else None
    if len(matches) != 1 or baseline is None or verify_echo(prior.problem, baseline, controls=prior.flow_controls).status != "PASS":
        raise SceneError("PREVIEW_MISMATCH", reason="OPTICAL_CURRENT_CARRIER_VERIFICATION_FAILED")
    basis = {k: basis[k] for k in ("carrier_artifact_ref", "carrier_manifest_sha256",
                                   "carrier_structure_digest", "carrier_actor_id")}
    if projection.to_record() != prior.to_record():
        try:
            baseline, changed = rebase_carrier(prior, projection, baseline)
            current = build_optical_problem(projection, baseline, registration.rules)
            fixed = local_constraints(OpticalProblem.model_validate(job["problem"]),
                OpticalSolution.model_validate(job["result"]["solution"]), current, changed)
        except ValueError as exc:
            raise SceneError("VERSION_CONFLICT", reason="OPTICAL_CURRENT_CARRIER_INPUT_CHANGED", detail=str(exc)) from exc
        basis["local_regeneration"] = {"previous_source_digest": fingerprint(prior),
            "current_source_digest": fingerprint(projection), "changed_terminal_ids": sorted(changed),
            "constraints": fixed, "scope": "DEMAND_ONLY_FIXED_CARRIER"}
    locked_constraints(snapshot, projection, registration.rules)
    _protection(host, snapshot, supported_locks=state_of(snapshot).locks)
    return parent, projection, baseline, basis
