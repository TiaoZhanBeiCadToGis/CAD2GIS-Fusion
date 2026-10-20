"""Identity migration preserves human protections without protecting new values."""

from types import SimpleNamespace

import pytest

from cad2gis.commands.adapters.current_projection import rebind_locks
from cad2gis.commands.adapters.stage_unlock import _unmaterialized_sources
from cad2gis.commands.adapters.working_state import WorkingState
from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import (
    EngineeringObject,
    Geometry,
    TopologyRelation,
    fingerprint,
)
from cad2gis.scene.service import SceneError
from tests.topology.test_assembly import package, uid


def scenes():
    first = package()
    first.topology = []
    first.evidence = []
    first.objects = [
        EngineeringObject(
            fw_uuid=uid(21),
            object_type="BOITE",
            state="CANDIDATE",
            properties={"legacy_candidate_id": "PBO-X", "option_key": "reuse"},
            geometry=Geometry(type="Point", coordinates=[0, 0]),
        ),
        EngineeringObject(
            fw_uuid=uid(22),
            object_type="BOITE",
            state="CANDIDATE",
            properties={"legacy_candidate_id": "PBO-Y", "option_key": "reuse"},
            geometry=Geometry(type="Point", coordinates=[1, 0]),
        ),
    ]
    first.topology = [
        TopologyRelation(
            fw_uuid=uid(23),
            from_uuid=uid(21),
            to_uuid=uid(22),
            relation_type="SERVICE",
            state="CANDIDATE",
            legacy_candidate_id="REL-X",
            option_key="reuse",
        )
    ]
    second = first.model_copy(deep=True)
    second.objects[0].fw_uuid = uid(31)
    second.objects[1].fw_uuid = uid(32)
    second.topology[0].fw_uuid = uid(33)
    second.topology[0].from_uuid = uid(31)
    second.topology[0].to_uuid = uid(32)
    return ReadSnapshot(package=first), ReadSnapshot(package=second)


def test_locked_relation_rebinds_only_namespace_and_preserves_original_actor():
    before, after = scenes()
    state = WorkingState(
        locks={
            str(uid(23)): {
                "object_uuid": str(uid(23)),
                "actor_id": "original-designer",
                "reason": "Freeze exact connectivity",
                "value_digest": fingerprint(before.package.topology[0]),
            }
        }
    )
    links = rebind_locks(before, after, state)
    assert len(links) == 3
    assert str(uid(23)) not in state.locks
    assert state.locks[str(uid(33))]["actor_id"] == "original-designer"
    assert state.locks[str(uid(33))]["value_digest"] == fingerprint(
        after.package.topology[0]
    )
    assert state.locks[str(uid(33))]["rebound_from_uuid"] == str(uid(23))


@pytest.mark.parametrize("change", ["geometry", "removed", "before_digest", "endpoint"])
def test_changed_locked_business_value_refuses_installation(change):
    before, after = scenes()
    selected = (
        before.package.topology[0]
        if change == "endpoint"
        else before.package.objects[0]
    )
    state = WorkingState(
        locks={
            str(selected.fw_uuid): {
                "object_uuid": str(selected.fw_uuid),
                "actor_id": "designer",
                "value_digest": fingerprint(selected),
            }
        }
    )
    if change == "geometry":
        after.package.objects[0].geometry.coordinates = [2, 0]
    elif change == "removed":
        after.package.objects = []
        after.package.topology = []
    elif change == "before_digest":
        state.locks[str(selected.fw_uuid)]["value_digest"] = "b" * 64
    else:
        after.package.topology[0].to_uuid = uid(31)
    with pytest.raises(SceneError):
        rebind_locks(before, after, state)


def test_ambiguous_native_candidate_identity_refuses_rebinding():
    before, after = scenes()
    row = after.package.objects[0].model_copy(deep=True)
    row.fw_uuid = uid(99)
    after.package.objects.append(row)
    with pytest.raises(SceneError):
        rebind_locks(before, after, WorkingState())


def test_stage_release_cannot_bypass_rebound_whole_option_protection():
    from cad2gis.commands.adapters.stage_working import require_unlocked_options
    from cad2gis.commands.bindings import IdentityBindings

    _, after = scenes()
    option = EngineeringObject(
        fw_uuid=uid(40),
        object_type="DESIGN_OPTION",
        state="CANDIDATE",
        properties={"option_key": "reuse"},
    )
    after.package.objects.append(option)
    state = WorkingState(
        locks={
            str(uid(40)): {
                "object_uuid": str(uid(40)),
                "actor_id": "designer",
                "value_digest": fingerprint(option),
            }
        }
    )
    after.source_binding["working_state"] = state.to_record()
    host = SimpleNamespace(
        bindings=IdentityBindings(after.package.manifest.project_uuid, "root")
    )
    with pytest.raises(SceneError) as exc:
        require_unlocked_options(host, after, ["reuse"])
    assert exc.value.details["reason"] == "MANUAL_OPTION_LOCK_CONFLICT"


@pytest.mark.parametrize("version", ["1.10", "1.11", "2.0"])
def test_legacy_stage_unlock_refuses_materialized_or_unknown_generation(version):
    origin = {
        "decision": {
            "candidate_id": "PBO-X",
            "actor": "original-designer",
            "decision": "LOCK",
        }
    }
    record = {
        "state": "COMPLETED",
        "result": {"status": "SUCCEEDED"},
        "intent": {"request": {"command_id": "design.regenerate_affected"}},
        "execution_id": "selected",
        "plan": {"native_semantic": {"regeneration": {"generator_contract": version}}},
    }
    source = SimpleNamespace(
        record=record,
        reviewed=SimpleNamespace(
            scenarios=[
                SimpleNamespace(
                    metadata={
                        "staged_manual_locks": {
                            "PBO-X": {
                                "decision_digest": fingerprint(origin["decision"])
                            }
                        }
                    }
                )
            ]
        ),
    )
    host = SimpleNamespace(store=SimpleNamespace(records=lambda: [record]))
    with pytest.raises(SceneError):
        _unmaterialized_sources(host, source, origin, "PBO-X")
