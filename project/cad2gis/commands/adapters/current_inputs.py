"""Install only a generation evaluated against the current canonical facts."""

from dataclasses import replace

from cad2gis.design.staged_generation import effective_input_binding
from cad2gis.design.stages import StageDecision
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError

from .generation_input import bindings_for, project_working_input
from .working_state import state_of


def check_install_inputs(host, source, snapshot):
    active = host._generation_workspace()
    projected = project_working_input(
        snapshot,
        host.generation_template,
        bindings=bindings_for(host),
        native_workspace=active,
    )
    if effective_input_binding(projected.request) != source.checkpoint.input_binding:
        raise SceneError("VERSION_CONFLICT", reason="INSTALLATION_INPUT_CHANGED")
    _native_protections(active, source, snapshot.package.manifest.project_uuid)
    locks = _stage_protections(projected, source, snapshot)
    result = replace(projected, locks=locks)
    return replace(result, content_digest=fingerprint(result.basis()))


def _targets(source):
    scenes = {scene.scenario_id: scene for scene in source.reviewed.scenarios}
    return {
        option.option_key: scenes[option.scenario.scenario_id]
        for option in source.workspace.options
    }


def _stage_protections(projected, source, snapshot):
    state = state_of(snapshot)
    undone = set(state.stage_reviews.get("undone_release_requests", []))
    latest = {}
    for record in state.stage_reviews.get("decisions", []):
        if record["request_id"] not in undone:
            decision = StageDecision.from_record(record["decision"])
            latest[decision.candidate_id] = (decision, record)
    locks = dict(projected.locks)
    records = {
        str(row.fw_uuid): row
        for row in (*snapshot.package.objects, *snapshot.package.topology)
    }
    for candidate, (decision, record) in latest.items():
        if decision.decision.value != "LOCK":
            continue
        targets = _targets(source)
        proposals = record.get("proposal_digests", {})
        if not proposals:
            raise SceneError(
                "VERSION_CONFLICT", reason="INSTALL_STAGE_LOCK_PROOF_REQUIRED"
            )
        for option, digest in proposals.items():
            proof = {
                "actor": decision.actor,
                "reason": decision.reason,
                "stage_run_id": decision.stage_run_id,
                "decided_at": decision.decided_at.isoformat(),
                "value_digest": digest,
                "decision_digest": fingerprint(decision.to_record()),
            }
            _require_native_protection(
                targets.get(option),
                candidate,
                proof,
                project_uuid=snapshot.package.manifest.project_uuid,
            )
            matches = [
                key
                for key, value in projected.identity_map.items()
                if value.get("native_option") == option
                and value.get("native_candidate_id") == candidate
            ]
            if len(matches) != 1:
                raise SceneError(
                    "VERSION_CONFLICT", reason="INSTALL_STAGE_LOCK_REFERENCE_REQUIRED"
                )
            key = matches[0]
            locks.setdefault(
                key,
                {
                    "object_uuid": key,
                    "actor_id": decision.actor,
                    "reason": decision.reason,
                    "value_digest": fingerprint(records[key]),
                },
            )
    return locks


def _native_protections(active, source, project_uuid):
    required = {
        (option.option_key, candidate): lock
        for option in active.options
        for candidate, lock in option.scenario.metadata.get(
            "staged_manual_locks", {}
        ).items()
    }
    if not required:
        return
    targets = _targets(source)
    for (option, candidate), lock in required.items():
        _require_native_protection(
            targets.get(option), candidate, lock, project_uuid=project_uuid
        )


def _protection_basis(lock, project_uuid):
    if not isinstance(lock, dict):
        return None
    core = {
        key: value
        for key, value in lock.items()
        if key not in {"working_lock_source", "native_origin_lock"}
    }
    native = lock.get("native_origin_lock")
    if native is not None and (not isinstance(native, dict) or native != core):
        return None
    source = lock.get("working_lock_source")
    if source is None:
        return core, None
    if not isinstance(source, dict) or set(source) != {
        "project_uuid",
        "object_uuid",
        "lock",
        "lock_digest",
    }:
        return None
    manual = source.get("lock")
    if (
        not isinstance(manual, dict)
        or source["project_uuid"] != str(project_uuid)
        or source["object_uuid"] != manual.get("object_uuid")
        or source["lock_digest"] != fingerprint(manual)
        or manual.get("actor_id") != core.get("actor")
    ):
        return None
    # UUID/value hashes change with the canonical namespace. The outer guard
    # independently compares the actual candidate business values before rebind.
    origin = {
        key: value
        for key, value in manual.items()
        if key not in {"object_uuid", "value_digest", "rebound_from_uuid"}
    }
    return core, origin


def _require_native_protection(scene, candidate, lock, *, project_uuid):
    target = (
        next(
            (
                row
                for row in (*scene.candidate_objects, *scene.candidate_relations)
                if row.candidate_id == candidate
            ),
            None,
        )
        if scene
        else None
    )
    before = _protection_basis(lock, project_uuid)
    after = (
        _protection_basis(
            scene.metadata.get("staged_manual_locks", {}).get(candidate), project_uuid
        )
        if scene
        else None
    )
    if (
        target is None
        or before is None
        or after is None
        or before[0] != after[0]
        or (before[1] is not None and before[1] != after[1])
        or fingerprint(target.to_record()) != lock.get("value_digest")
    ):
        raise SceneError(
            "VERSION_CONFLICT", reason="INSTALL_NATIVE_LOCK_TRANSFER_REQUIRED"
        )
