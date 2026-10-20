"""A historical copy cannot silently become current after business facts change."""

import importlib.util
from types import SimpleNamespace

import pytest

from cad2gis.commands.adapters.generation_input import project_working_input
from cad2gis.design.staged_generation import effective_input_binding
from cad2gis.scene.service import SceneError
from tests.commands.test_effective_generation_input import fixture


@pytest.mark.parametrize("changed", [False, True])
def test_installation_matches_actual_current_public_fact_geometry(changed):
    snapshot, template, bindings = fixture()
    projected = project_working_input(snapshot, template, bindings=bindings)
    source = SimpleNamespace(
        checkpoint=SimpleNamespace(
            input_binding=effective_input_binding(projected.request)
        )
    )
    host = SimpleNamespace(
        generation_template=template,
        bindings=bindings,
        _generation_workspace=lambda: SimpleNamespace(options=[]),
    )
    if changed:
        next(
            x for x in snapshot.package.objects if x.object_type == "IMB"
        ).geometry.coordinates[0] += 10
    assert importlib.util.find_spec("cad2gis.commands.adapters.current_inputs"), (
        "installation input guard missing"
    )
    from cad2gis.commands.adapters.current_inputs import check_install_inputs

    if changed:
        with pytest.raises(SceneError) as exc:
            check_install_inputs(host, source, snapshot)
        assert exc.value.details["reason"] == "INSTALLATION_INPUT_CHANGED"
    else:
        check_install_inputs(host, source, snapshot)


@pytest.mark.parametrize("target_case", ["changed", "removed", "unprotected", "same"])
@pytest.mark.parametrize("unmaterialized", [False, True])
@pytest.mark.parametrize("wrapped", [False, True])
def test_native_only_protection_must_survive_current_copy_installation(
    target_case, unmaterialized, wrapped
):
    from datetime import datetime, timezone

    from cad2gis.commands.adapters.current_inputs import check_install_inputs
    from cad2gis.commands.adapters.current_projection import rebind_locks
    from cad2gis.commands.adapters.working_state import WorkingState
    from cad2gis.design.stages import StageDecision
    from cad2gis.scene.models import EngineeringObject, Geometry, fingerprint

    snapshot, template, bindings = fixture()
    native_value = {"candidate_id": "PBO-X", "geometry": [0, 0]}
    native = SimpleNamespace(candidate_id="PBO-X", to_record=lambda: native_value)
    lock = {
        "actor": "original-designer",
        "reason": "Keep exact location",
        "value_digest": fingerprint(native_value),
    }
    decision = StageDecision(
        "SR-" + "1" * 20,
        "PBO-X",
        "LOCK",
        lock["actor"],
        lock["reason"],
        datetime.now(timezone.utc),
    )
    lock.update(
        stage_run_id=decision.stage_run_id,
        decision_digest=fingerprint(decision.to_record()),
        decided_at=decision.decided_at.isoformat(),
    )
    scene = SimpleNamespace(
        candidate_objects=[native],
        candidate_relations=[],
        metadata={"staged_manual_locks": {} if unmaterialized else {"PBO-X": lock}},
        scenario_id="reuse",
    )
    active = SimpleNamespace(
        options=[SimpleNamespace(option_key="reuse", scenario=scene)]
    )
    row = EngineeringObject(
        fw_uuid=bindings.resolve("candidate", "PBO-X", scope="reuse"),
        object_type="BOITE",
        state="CANDIDATE",
        geometry=Geometry(type="Point", coordinates=[0, 0]),
        properties={"legacy_candidate_id": "PBO-X", "option_key": "reuse"},
    )
    snapshot.package.objects.append(row)

    def wrapper(proof, projected_row, rebound=False):
        manual = {
            "object_uuid": str(projected_row.fw_uuid),
            "actor_id": proof["actor"],
            "reason": "Separate working protection",
            "request_id": "original-working-request",
            "value_digest": fingerprint(projected_row),
        }
        if rebound:
            manual["rebound_from_uuid"] = str(row.fw_uuid)
        return {
            **proof,
            "native_origin_lock": dict(proof),
            "working_lock_source": {
                "project_uuid": str(bindings.project_uuid),
                "object_uuid": manual["object_uuid"],
                "lock": manual,
                "lock_digest": fingerprint(manual),
            },
        }

    if wrapped and not unmaterialized:
        scene.metadata["staged_manual_locks"]["PBO-X"] = wrapper(lock, row)
    if unmaterialized:
        snapshot.source_binding["working_state"] = WorkingState(
            stage_reviews={
                "decisions": [
                    {
                        "request_id": "original-stage-request",
                        "decision": decision.to_record(),
                        "proposal_digests": {"reuse": fingerprint(native_value)},
                    }
                ]
            }
        ).to_record()
    projected = project_working_input(
        snapshot, template, bindings=bindings, native_workspace=active
    )
    new_value = (
        {**native_value, "geometry": [10, 0]}
        if target_case == "changed"
        else native_value
    )
    target_native = SimpleNamespace(candidate_id="PBO-X", to_record=lambda: new_value)
    target_scene = SimpleNamespace(
        scenario_id="reuse",
        candidate_objects=[] if target_case == "removed" else [target_native],
        candidate_relations=[],
        metadata={
            "staged_manual_locks": {}
            if target_case == "unprotected"
            else {"PBO-X": lock}
        },
    )
    if wrapped and target_case != "unprotected":
        rebound_row = row.model_copy(deep=True)
        rebound_row.fw_uuid = bindings.resolve("candidate", "PBO-X", scope="new-reuse")
        target_scene.metadata["staged_manual_locks"]["PBO-X"] = wrapper(
            lock, rebound_row, True
        )
    source = SimpleNamespace(
        checkpoint=SimpleNamespace(
            input_binding=effective_input_binding(projected.request)
        ),
        reviewed=SimpleNamespace(scenarios=[target_scene]),
        workspace=SimpleNamespace(
            options=[SimpleNamespace(option_key="reuse", scenario=target_scene)]
        ),
    )
    host = SimpleNamespace(
        generation_template=template,
        bindings=bindings,
        _generation_workspace=lambda: active,
    )
    if target_case != "same":
        with pytest.raises(SceneError):
            check_install_inputs(host, source, snapshot)
        return
    effective = check_install_inputs(host, source, snapshot)
    assert effective.locks[str(row.fw_uuid)]["actor_id"] == "original-designer"
    after = snapshot.model_copy(deep=True)
    replacement = after.package.objects[-1]
    replacement.fw_uuid = bindings.resolve("candidate", "PBO-X", scope="new-reuse")
    state = WorkingState()
    rebind_locks(snapshot, after, state, effective_locks=effective.locks)
    assert (
        state.locks == {}
    )  # Native proof remains native, without inventing another lock owner.
    replacement.geometry.coordinates = [10, 0]
    with pytest.raises(SceneError):
        rebind_locks(snapshot, after, state, effective_locks=effective.locks)


@pytest.mark.parametrize("changed", ["actor", "request_id", "digest", "removed"])
def test_native_working_origin_cannot_be_replaced_during_namespace_transfer(changed):
    from copy import deepcopy

    from cad2gis.commands.adapters.current_inputs import _require_native_protection
    from cad2gis.scene.models import fingerprint

    snapshot, _, bindings = fixture()
    row = snapshot.package.objects[0]
    native_value = {"candidate_id": "PBO-X", "geometry": [0, 0]}
    core = {
        "actor": "original-designer",
        "reason": "Native protection",
        "value_digest": fingerprint(native_value),
    }
    manual = {
        "object_uuid": str(row.fw_uuid),
        "actor_id": core["actor"],
        "reason": "Working protection",
        "request_id": "original-approval",
        "value_digest": fingerprint(row),
    }
    before = {
        **core,
        "native_origin_lock": dict(core),
        "working_lock_source": {
            "project_uuid": str(bindings.project_uuid),
            "object_uuid": manual["object_uuid"],
            "lock": manual,
            "lock_digest": fingerprint(manual),
        },
    }
    after = deepcopy(before)
    if changed == "removed":
        after.pop("working_lock_source")
    elif changed == "digest":
        after["working_lock_source"]["lock_digest"] = "0" * 64
    else:
        after["working_lock_source"]["lock"][
            "actor_id" if changed == "actor" else "request_id"
        ] = "different-origin"
        after["working_lock_source"]["lock_digest"] = fingerprint(
            after["working_lock_source"]["lock"]
        )
    scene = SimpleNamespace(
        candidate_objects=[
            SimpleNamespace(candidate_id="PBO-X", to_record=lambda: native_value)
        ],
        candidate_relations=[],
        metadata={"staged_manual_locks": {"PBO-X": after}},
    )
    with pytest.raises(SceneError):
        _require_native_protection(
            scene, "PBO-X", before, project_uuid=bindings.project_uuid
        )
