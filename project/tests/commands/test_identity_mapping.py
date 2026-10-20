"""Identity reference mapping preserves native facts and all import observations."""

import importlib.util
from copy import deepcopy

import pytest

from cad2gis.commands.adapters.working_state import WorkingState, overlay
from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import (
    EngineeringObject,
    EvidenceRecord,
    IssueRecord,
    SourceIdentity,
    SourceRecord,
    TopologyRelation,
    fingerprint,
)
from cad2gis.scene.service import SceneError
from tests.topology.test_assembly import package, uid


def example():
    original = ReadSnapshot(package=package())
    original.package.objects[-1].properties = {
        "households": 7,
        "raw_fields": {"demand": "7"},
    }
    incoming = original.package.model_copy(deep=True)
    incoming.manifest.sources = [
        SourceRecord(
            source_uuid=uid(1000),
            identity=SourceIdentity(
                provider="CSV", dataset_id="import", native_id="source"
            ),
            sha256="b" * 64,
            license="NOT_RECORDED",
            captured_at="NOT_RECORDED",
        )
    ]
    imported = EngineeringObject(
        fw_uuid=uid(1010),
        object_type="IMB",
        code="IMB",
        state="DERIVED",
        geometry={"type": "Point", "coordinates": [99, 0]},
        properties={
            "households": 99,
            "raw_fields": {"demand": "NR", "unchanged_uuid_text": str(uid(1010))},
        },
        evidence_uuids=[uid(1031)],
    )
    incoming.objects = [
        imported,
        EngineeringObject(
            fw_uuid=uid(1011),
            object_type="CABLE",
            code="NEW",
            state="DERIVED",
            derived_from_uuid=uid(1010),
        ),
    ]
    incoming.topology = [
        TopologyRelation(
            fw_uuid=uid(1020),
            from_uuid=uid(1011),
            to_uuid=uid(1010),
            relation_type="SERVICE_CONNECTION",
            state="FACT",
            evidence_uuids=[uid(1030)],
        )
    ]
    incoming.evidence = [
        EvidenceRecord(
            fw_uuid=uid(1030),
            object_uuid=uid(1020),
            source_uuid=uid(1000),
            source_entity_id="join",
            field_name="connection",
            raw_value={"from_uuid": str(uid(1011)), "to_uuid": str(uid(1010))},
            normalized_value={"from_uuid": str(uid(1011)), "to_uuid": str(uid(1010))},
            grade="SOURCE_STRUCTURED",
            confirmed=False,
            rule_id="SOURCE_JOIN",
            rule_version="1",
        ),
        EvidenceRecord(
            fw_uuid=uid(1031),
            object_uuid=uid(1010),
            source_uuid=uid(1000),
            source_entity_id="row",
            field_name="households",
            raw_value="NR",
            normalized_value=None,
            grade="UNKNOWN",
            rule_id="UNKNOWN",
            rule_version="1",
        ),
    ]
    incoming.issues = [
        IssueRecord(
            fw_uuid=uid(1040),
            rule_id="UNKNOWN_DEMAND",
            severity="WARNING",
            object_uuids=[uid(1010)],
            evidence_uuids=[uid(1031)],
            blocks_publication=True,
            message_key="unknown",
        )
    ]
    incoming.evidence[0].confirmed = True
    mapping = {
        "source_uuid": str(uid(1010)),
        "target_uuid": str(uid(4)),
        "target_digest": fingerprint(original.package.objects[-1]),
    }
    return original, incoming, mapping


def mapper():
    assert (
        importlib.util.find_spec("cad2gis.commands.adapters.identity_mapping")
        is not None
    ), "explicit identity mapping missing"
    from cad2gis.commands.adapters.identity_mapping import map_conversion

    return map_conversion


def test_mapping_preserves_native_demand_geometry_raw_and_retargets_typed_references():
    original, incoming, mapping = example()
    before_original, before_import = original.to_record(), incoming.to_record()
    delta, audit = mapper()(original, incoming, [mapping], locked_uuids=set())
    state = WorkingState(
        objects=delta.objects,
        topology=delta.topology,
        evidence=delta.evidence,
        issues=delta.issues,
        sources=delta.manifest.sources,
        imports={"artifact": {"identity_mappings": audit}},
    )
    result = overlay(original, state)
    assert (
        original.to_record() == before_original
        and incoming.to_record() == before_import
    )
    assert [x.to_record() for x in result.package.objects[:4]] == before_original[
        "package"
    ]["objects"]
    assert sum(x.object_type == "IMB" for x in result.package.objects) == 1
    assert (
        next(x for x in result.package.objects if x.fw_uuid == uid(4)).properties[
            "households"
        ]
        == 7
    )
    assert delta.topology[0].to_uuid == uid(4)
    assert delta.topology[0].state == "CANDIDATE"
    assert delta.topology[0].requires_human_review
    assert delta.objects[0].derived_from_uuid == uid(4)
    assert delta.evidence[0].normalized_value["to_uuid"] == str(uid(4))
    assert delta.evidence[0].raw_value["to_uuid"] == str(uid(1010))
    assert not delta.evidence[0].confirmed
    assert delta.evidence[1].object_uuid == uid(4)
    assert delta.issues[0].object_uuids == [uid(4)]
    assert audit[0]["source_object"] == before_import["objects"][0]
    assert audit[0]["mode"] == "REFERENCE_ONLY"
    assert any(
        x.rule_id == "IDENTITY_MAPPED_OBSERVATIONS_REQUIRE_REVIEW"
        and x.blocks_publication
        for x in delta.issues
    )


@pytest.mark.parametrize(
    "case",
    [
        "unknown_source",
        "unknown_target",
        "stale_target",
        "type",
        "code",
        "duplicate_source",
        "duplicate_target",
        "existing_uuid_conflict",
        "locked",
    ],
)
def test_invalid_identity_mapping_cannot_silently_merge_or_bypass_locks(case):
    original, incoming, mapping = example()
    mappings = [deepcopy(mapping)]
    locked = set()
    if case == "unknown_source":
        mappings[0]["source_uuid"] = str(uid(999))
    elif case == "unknown_target":
        mappings[0]["target_uuid"] = str(uid(999))
    elif case == "stale_target":
        mappings[0]["target_digest"] = "f" * 64
    elif case == "type":
        incoming.objects[0].object_type = "BOITE"
    elif case == "code":
        incoming.objects[0].code = "OTHER"
    elif case == "duplicate_source":
        mappings.append(deepcopy(mapping))
    elif case == "duplicate_target":
        extra = incoming.objects[0].model_copy(deep=True)
        extra.fw_uuid = uid(1012)
        incoming.objects.append(extra)
        mappings.append({**mapping, "source_uuid": str(uid(1012))})
    elif case == "existing_uuid_conflict":
        native = original.package.objects[-1].model_copy(deep=True)
        native.fw_uuid = uid(5)
        original.package.objects.append(native)
        incoming.objects[0].fw_uuid = uid(4)
        incoming.objects[1].derived_from_uuid = uid(4)
        incoming.topology[0].to_uuid = uid(4)
        incoming.evidence[0].normalized_value["to_uuid"] = str(uid(4))
        incoming.evidence[1].object_uuid = uid(4)
        incoming.issues[0].object_uuids = [uid(4)]
        mappings = [
            {
                "source_uuid": str(uid(4)),
                "target_uuid": str(uid(5)),
                "target_digest": fingerprint(native),
            }
        ]
    else:
        locked.add(str(uid(4)))
    before = original.to_record(), incoming.to_record()
    with pytest.raises(SceneError):
        mapper()(original, incoming, mappings, locked_uuids=locked)
    assert (original.to_record(), incoming.to_record()) == before
