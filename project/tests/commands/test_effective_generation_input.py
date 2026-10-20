"""Effective input must use canonical overlays, never discarded raw aliases."""

import importlib.util
from uuid import UUID, uuid4

import pytest

from cad2gis.commands.adapters.survey import geometry_record, json_value
from cad2gis.commands.adapters.working_state import WorkingState, overlay
from cad2gis.commands.bindings import IdentityBindings
from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import EngineeringObject, fingerprint
from cad2gis.scene.service import SceneError
from tests.design.test_staged_generation import request
from tests.topology.test_assembly import package


def api():
    assert importlib.util.find_spec("cad2gis.commands.adapters.generation_input"), (
        "effective working input missing"
    )
    from cad2gis.commands.adapters.generation_input import project_working_input

    return project_working_input


def fixture():
    template = request()
    bindings = IdentityBindings(UUID(int=1901), "effective-working-fixture")
    original = package()
    original.manifest.project_uuid = bindings.project_uuid
    original.manifest.project_crs = str(template.scenario.public_layers["IMB"].crs)
    original.manifest.crs_confirmed = True
    original.objects = []
    original.topology = []
    original.evidence = []
    original.issues = []
    for name, frame in template.scenario.public_layers.items():
        for index, (_, row) in enumerate(frame.iterrows()):
            properties = {
                k: json_value(v) for k, v in row.items() if k != frame.geometry.name
            }
            original.objects.append(
                EngineeringObject(
                    fw_uuid=bindings.resolve(name, f"fid:{index + 1}"),
                    object_type=name,
                    state="FACT",
                    code=properties.get("CODE"),
                    properties=properties,
                    source_identity=bindings.identity(name, f"fid:{index + 1}"),
                    geometry=geometry_record(row.geometry),
                )
            )
    snapshot = ReadSnapshot(package=original)
    return snapshot, template, bindings


def test_projection_uses_current_geometry_code_and_normalized_demand():
    snapshot, template, bindings = fixture()
    target = next(x for x in snapshot.package.objects if x.object_type == "IMB")
    target.code = "RENAMED-CANONICAL"
    target.geometry.coordinates[0] += 25
    new = EngineeringObject(
        fw_uuid=uuid4(),
        object_type="IMB",
        state="DERIVED",
        code="NEW-WORKING",
        geometry=target.geometry.model_copy(deep=True),
        properties={
            "normalized_fields": {"households": 12},
            "raw_fields": {"units": "12"},
        },
    )
    state = WorkingState(objects=[new], dirty_uuids=[str(new.fw_uuid)])
    snapshot = overlay(snapshot, state)
    projected = api()(snapshot, template, bindings=bindings)
    frame = projected.request.scenario.public_layers["IMB"]
    row = frame.loc[frame.CODE == "RENAMED-CANONICAL"].iloc[0]
    assert row.geometry.x == target.geometry.coordinates[0]
    assert int(frame.loc[frame.CODE == "NEW-WORKING", "NB_LOC_TOT"].iloc[0]) == 12
    assert len(frame) == len(template.scenario.public_layers["IMB"]) + 1
    assert projected.identity_map[str(target.fw_uuid)]["code"] == "RENAMED-CANONICAL"
    assert projected.request.scenario.hidden_layers == {}
    assert projected.request.scenario.correspondences == ()
    projected.verify()
    new.geometry.coordinates[0] += 1
    projected.verify()  # detached from the caller


def test_mapped_observation_remains_auditable_without_double_counting():
    snapshot, template, bindings = fixture()
    count = len(template.scenario.public_layers["IMB"])
    target = next(x for x in snapshot.package.objects if x.object_type == "IMB")
    snapshot.source_binding["working_state"] = WorkingState(
        imports={
            "mapped": {
                "identity_mappings": [
                    {
                        "source_uuid": str(uuid4()),
                        "target_uuid": str(target.fw_uuid),
                        "source_object": {"raw_fields": {"units": "12"}},
                    }
                ],
                "missing_items": ["MAPPED_OBSERVATION_REQUIRES_REVIEW"],
            }
        }
    ).to_record()
    projected = api()(snapshot, template, bindings=bindings)
    assert len(projected.request.scenario.public_layers["IMB"]) == count
    assert projected.snapshot.source_binding["working_state"]["imports"]["mapped"][
        "identity_mappings"
    ]
    assert projected.identity_mapping_count == 1


@pytest.mark.parametrize("stale", [False, True])
def test_lock_binds_current_canonical_value(stale):
    snapshot, template, bindings = fixture()
    target = next(x for x in snapshot.package.objects if x.object_type == "IMB")
    key = str(target.fw_uuid)
    lock = {
        "object_uuid": key,
        "actor_id": "designer",
        "reason": "verified",
        "request_id": str(uuid4()),
        "value_digest": fingerprint(target),
    }
    snapshot.source_binding["working_state"] = WorkingState(
        locks={key: lock}
    ).to_record()
    if stale:
        target.geometry.coordinates[0] += 1
        with pytest.raises(SceneError, match="VERSION_CONFLICT"):
            api()(snapshot, template, bindings=bindings)
    else:
        projected = api()(snapshot, template, bindings=bindings)
        assert projected.locks[key] == lock


def test_nested_hidden_assignment_is_rejected_before_generation():
    snapshot, template, bindings = fixture()
    target = next(x for x in snapshot.package.objects if x.object_type == "IMB")
    target.properties["raw_fields"] = {"BPE_CODE": "SECRET-ANSWER"}
    with pytest.raises(SceneError):
        api()(snapshot, template, bindings=bindings)


def test_missing_public_geometry_returns_explicit_input_error():
    snapshot, template, bindings = fixture()
    target = next(x for x in snapshot.package.objects if x.object_type == "IMB")
    target.geometry = None
    with pytest.raises(SceneError, match="INVALID_REQUEST"):
        api()(snapshot, template, bindings=bindings)


def test_projection_seal_covers_embedded_request_and_mapping():
    snapshot, template, bindings = fixture()
    projected = api()(snapshot, template, bindings=bindings)
    projected.request.scenario.public_layers["IMB"].loc[0, "CODE"] = "TAMPERED"
    with pytest.raises(SceneError, match="PREVIEW_MISMATCH"):
        projected.verify()


def test_unmapped_locked_record_cannot_disappear_from_generation():
    snapshot, template, bindings = fixture()
    target = EngineeringObject(
        fw_uuid=uuid4(),
        object_type="AUXILIARY",
        state="DERIVED",
        properties={"label": "manual record"},
    )
    snapshot.package.objects.append(target)
    key = str(target.fw_uuid)
    snapshot.source_binding["working_state"] = WorkingState(
        locks={
            key: {
                "object_uuid": key,
                "actor_id": "designer",
                "reason": "preserve manual choice",
                "request_id": str(uuid4()),
                "value_digest": fingerprint(target),
            }
        }
    ).to_record()
    with pytest.raises(SceneError):
        api()(snapshot, template, bindings=bindings)


def test_committed_working_topology_requires_explicit_adapter():
    from cad2gis.scene.models import TopologyRelation

    snapshot, template, bindings = fixture()
    first, second = snapshot.package.objects[:2]
    relation = TopologyRelation(
        fw_uuid=uuid4(),
        from_uuid=first.fw_uuid,
        to_uuid=second.fw_uuid,
        relation_type="MANUAL_CONNECTION",
        state="DERIVED",
    )
    snapshot = overlay(snapshot, WorkingState(topology=[relation]))
    with pytest.raises(SceneError, match="CAPABILITY_UNAVAILABLE"):
        api()(snapshot, template, bindings=bindings)


def test_working_design_layer_is_not_silently_ignored():
    snapshot, template, bindings = fixture()
    snapshot.package.objects.append(
        EngineeringObject(
            fw_uuid=uuid4(),
            object_type="BOITE",
            state="DERIVED",
            code="MANUAL-BOX",
            geometry=snapshot.package.objects[0].geometry,
        )
    )
    with pytest.raises(SceneError, match="CAPABILITY_UNAVAILABLE"):
        api()(snapshot, template, bindings=bindings)
