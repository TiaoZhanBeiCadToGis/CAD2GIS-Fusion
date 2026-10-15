from uuid import UUID

import pytest

from cad2gis.scene.models import (
    EngineeringObject,
    EngineeringPackage,
    EvidenceRecord,
    Geometry,
    SceneManifest,
    SourceIdentity,
    SourceRecord,
    TopologyRelation,
    VersionSet,
)
from cad2gis.scene.service import SceneError


def uid(value):
    return UUID(int=value)


def package(*, confirmed=True, grade="SOURCE_STRUCTURED"):
    source = SourceRecord(
        source_uuid=uid(10),
        identity=SourceIdentity(provider="test", dataset_id="test", native_id="source"),
        sha256="a" * 64,
        license="NOT_RECORDED",
        captured_at="NOT_RECORDED",
    )
    objects = [
        EngineeringObject(
            fw_uuid=uid(1),
            object_type="SITE",
            state="DERIVED",
            code="ROOT",
            geometry=Geometry(type="Point", coordinates=[0, 0]),
        ),
        EngineeringObject(
            fw_uuid=uid(2),
            object_type="BOITE",
            state="DERIVED",
            code="BOX",
            geometry=Geometry(type="Point", coordinates=[1, 0]),
        ),
        EngineeringObject(
            fw_uuid=uid(3),
            object_type="CABLE",
            state="DERIVED",
            code="CABLE",
            geometry=Geometry(type="LineString", coordinates=[[0, 0], [1, 0]]),
            properties={"native_properties": {"ORIGINE": "ROOT", "EXTREMITE": "BOX"}},
        ),
        EngineeringObject(
            fw_uuid=uid(4),
            object_type="IMB",
            state="DERIVED",
            code="IMB",
            geometry=Geometry(type="Point", coordinates=[1, 0]),
        ),
    ]
    relation = TopologyRelation(
        fw_uuid=uid(20),
        from_uuid=uid(3),
        to_uuid=uid(1),
        relation_type="CABLE_ENDPOINT",
        state="FACT",
        evidence_uuids=[uid(30)],
    )
    evidence = EvidenceRecord(
        fw_uuid=uid(30),
        object_uuid=uid(20),
        source_uuid=uid(10),
        source_entity_id="join-row",
        field_name="connection",
        normalized_value={"from_uuid": str(uid(3)), "to_uuid": str(uid(1))},
        grade=grade,
        rule_id="SOURCE_JOIN",
        rule_version="1",
        confirmed=confirmed,
    )
    endpoint_evidence = EvidenceRecord(
        fw_uuid=uid(31),
        object_uuid=uid(3),
        source_uuid=uid(10),
        source_entity_id="cable-handle",
        field_name="EXTREMITE",
        normalized_value="BOX",
        grade="SOURCE_STRUCTURED",
        rule_id="SOURCE_ENDPOINT",
        rule_version="1",
        confirmed=False,
    )
    return EngineeringPackage(
        manifest=SceneManifest(
            project_uuid=uid(100),
            scene_uuid=uid(101),
            versions=VersionSet(ruleset="test", producer="test", source_profile="test"),
            sample_kind="SYNTHETIC_TEST",
            project_crs="EPSG:3857",
            crs_confirmed=True,
            input_role="EXISTING_NETWORK_REVIEW",
            sources=[source],
        ),
        objects=objects,
        topology=[relation],
        evidence=[evidence, endpoint_evidence],
    )


def assemble(value, **changes):
    from cad2gis.topology.assembly import AssemblyRules, build_network_snapshot

    return build_network_snapshot(
        value,
        AssemblyRules(
            version="test",
            connection_types=["CABLE_ENDPOINT", "SERVICE_CONNECTION"],
            root_uuids=[uid(1)],
        ),
        **changes,
    )


def test_confirmed_fact_links_and_l0_proposals_are_separate_and_readonly():
    value = package()
    before = value.to_record()
    result = assemble(value)
    assert result.object_count == 4
    assert result.confirmed_relation_uuids == [uid(20)]
    assert result.unverified_relation_uuids == []
    assert sorted(map(len, result.components)) == [1, 1, 2]
    assert len(result.proposed_relations) == 1
    candidate = result.proposed_relations[0]
    assert (candidate.from_uuid, candidate.to_uuid) == (uid(3), uid(2))
    assert candidate.state == "CANDIDATE" and candidate.automation_level == "L0"
    assert result.validation.status == "UNVERIFIABLE"
    assert {"ORPHAN_NODE", "UNCONNECTED_PREMISE", "DANGLING_CABLE_ENDPOINT"} <= {
        x.rule_id for x in result.issues
    }
    assert value.to_record() == before


@pytest.mark.parametrize(
    "confirmed,grade", [(False, "SOURCE_STRUCTURED"), (True, "GEOMETRY")]
)
def test_unconfirmed_or_geometry_evidence_cannot_connect_facts(confirmed, grade):
    result = assemble(package(confirmed=confirmed, grade=grade))
    assert not result.confirmed_relation_uuids
    assert result.unverified_relation_uuids == [uid(20)]
    assert len(result.components) == 4


def test_ambiguous_code_never_chooses_first_or_nearest():
    value = package()
    value.objects.append(
        EngineeringObject(
            fw_uuid=uid(5),
            object_type="BOITE",
            state="DERIVED",
            code="BOX",
            geometry=Geometry(type="Point", coordinates=[100, 100]),
        )
    )
    result = assemble(value)
    assert not result.proposed_relations
    assert any(x.rule_id == "UNRESOLVED_SERVICE_RELATION" for x in result.issues)


def test_crossing_or_contact_without_relations_never_connects():
    value = package()
    value.topology = []
    value.evidence = [x for x in value.evidence if x.object_uuid != uid(20)]
    result = assemble(value)
    assert not result.confirmed_relation_uuids
    assert len(result.components) == 4


def test_deterministic_order_cancel_and_hidden_truth_boundary():
    value = package()
    first = assemble(value)
    value.objects.reverse()
    value.evidence.reverse()
    second = assemble(value)
    assert first.topology_fingerprint == second.topology_fingerprint
    with pytest.raises(SceneError) as exc:
        assemble(value, cancelled=lambda: True)
    assert exc.value.code == "CANCELLED"
    value.manifest.input_role = "HIDDEN_TRUTH"
    with pytest.raises(SceneError):
        assemble(value)


def test_carrier_graph_is_separate_from_optical_graph():
    value = package()
    value.objects.extend(
        [
            EngineeringObject(
                fw_uuid=uid(6), object_type="INFRASTRUCTURE", state="DERIVED"
            ),
            EngineeringObject(fw_uuid=uid(7), object_type="PTECH", state="DERIVED"),
        ]
    )
    value.topology.append(
        TopologyRelation(
            fw_uuid=uid(21),
            from_uuid=uid(6),
            to_uuid=uid(7),
            relation_type="CARRIER_ENDPOINT",
            state="FACT",
            evidence_uuids=[uid(32)],
        )
    )
    value.evidence.append(
        EvidenceRecord(
            fw_uuid=uid(32),
            object_uuid=uid(21),
            source_uuid=uid(10),
            source_entity_id="carrier-row",
            field_name="connection",
            normalized_value={"from_uuid": str(uid(6)), "to_uuid": str(uid(7))},
            grade="SOURCE_STRUCTURED",
            confirmed=True,
            rule_id="SOURCE_JOIN",
            rule_version="1",
        )
    )
    result = assemble(value)
    assert result.carrier_components == [[uid(6), uid(7)]]
    assert not any(uid(6) in group or uid(7) in group for group in result.components)


def test_conflicting_confirmed_connection_evidence_stops_link():
    value = package()
    value.topology[0].evidence_uuids.append(uid(33))
    value.evidence.append(
        value.evidence[0].model_copy(
            update={
                "fw_uuid": uid(33),
                "normalized_value": {"from_uuid": str(uid(3)), "to_uuid": str(uid(2))},
            }
        )
    )
    result = assemble(value)
    assert not result.confirmed_relation_uuids
    assert result.unverified_relation_uuids == [uid(20)]


def test_object_self_reference_is_not_a_network_connection():
    value = package()
    value.topology[0].to_uuid = uid(3)
    value.evidence[0].normalized_value = {
        "from_uuid": str(uid(3)),
        "to_uuid": str(uid(3)),
    }
    result = assemble(value)
    assert not result.confirmed_relation_uuids
    assert result.unverified_relation_uuids == [uid(20)]


def test_conflicting_endpoint_evidence_withholds_l0_and_preserves_claims():
    value = package()
    value.evidence.append(
        value.evidence[-1].model_copy(
            update={
                "fw_uuid": uid(99),
                "normalized_value": "ROOT",
                "grade": "HUMAN_CONFIRMED",
                "confirmed": True,
            }
        )
    )
    result = assemble(value)
    assert not result.proposed_relations
    conflict = next(
        x for x in result.issues if x.rule_id == "ENDPOINT_EVIDENCE_CONFLICT"
    )
    assert set(conflict.evidence_uuids) == {uid(31), uid(99)}
    assert {x["value"] for x in conflict.claims} == {"ROOT", "BOX"}
    assert result.package.evidence == value.evidence


def test_many_isolated_records_complete_within_small_scene_budget():
    import time

    value = package()
    value.objects = [
        EngineeringObject(fw_uuid=uid(key), object_type="SITE", state="DERIVED")
        for key in [1, *range(1000, 4000)]
    ]
    value.topology = []
    value.evidence = []
    started = time.monotonic()
    result = assemble(value)
    elapsed = time.monotonic() - started
    assert len(result.components) == 3001
    assert elapsed < 4.0


def test_candidate_endpoint_does_not_enter_confirmed_engineering_graph():
    value = package()
    value.objects[0].state = "CANDIDATE"
    result = assemble(value)
    assert not result.confirmed_relation_uuids
    assert all(uid(1) not in group for group in result.components)
