import pytest

from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import EvidenceRecord
from cad2gis.scene.service import SceneError
from cad2gis.topology.assembly import AssemblyRules, build_network_snapshot
from tests.topology.test_assembly import uid
from tests.topology.test_issues import input_package


def case(*, directions=False):
    value = input_package()
    if directions:
        for index, relation in enumerate(value.topology):
            relation.flow_direction = "TO_FROM"
            key = uid(200 + index)
            relation.evidence_uuids.append(key)
            value.evidence.append(
                EvidenceRecord(
                    fw_uuid=key,
                    object_uuid=relation.fw_uuid,
                    source_uuid=uid(10),
                    source_entity_id="direction-row",
                    field_name="flow_direction",
                    normalized_value="TO_FROM",
                    grade="SOURCE_STRUCTURED",
                    rule_id="SOURCE_DIRECTION",
                    rule_version="1",
                    confirmed=True,
                )
            )
    snapshot = ReadSnapshot(package=value)
    network = build_network_snapshot(
        value,
        AssemblyRules(
            version="test",
            connection_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
            root_uuids=[uid(1)],
        ),
    )
    return snapshot, network


def trace(snapshot=None, network=None, **options):
    from cad2gis.topology.tracing import trace_snapshot

    if snapshot is None:
        snapshot, network = case()
    params = {"start_uuid": uid(3), "level": "NETWORK", "direction": "BOTH"}
    params.update(options)
    return trace_snapshot(snapshot, network, params)


def test_both_direction_uses_confirmed_subgraph_and_stops_at_l0_boundary():
    snapshot, network = case()
    original = snapshot.to_record()
    result = trace(snapshot, network)
    assert result.object_uuids == [uid(1), uid(3)]
    assert result.relation_uuids == [uid(20)]
    assert uid(2) not in result.object_uuids
    assert result.status == "UNVERIFIABLE"
    assert any(x.reason == "CANDIDATE_CONNECTION_NOT_TRAVERSED" for x in result.stops)
    assert snapshot.to_record() == original


def test_direction_is_not_inferred_from_root_or_geometry():
    result = trace(direction="UPSTREAM")
    assert result.object_uuids == [uid(3)]
    assert any(x.reason == "DIRECTION_NOT_CONFIRMED" for x in result.stops)


def test_confirmed_direction_reaches_explicit_root_without_crossing_candidates():
    snapshot, network = case(directions=True)
    result = trace(snapshot, network, direction="TO_ROOT")
    assert result.target_uuids == [uid(1)]
    assert result.path_to_target == [uid(3), uid(1)]
    assert uid(2) not in result.object_uuids
    downstream = trace(snapshot, network, start_uuid=uid(1), direction="DOWNSTREAM")
    assert downstream.object_uuids == [uid(1), uid(3)]


def test_conflicting_direction_evidence_stops_traversal():
    snapshot, network = case(directions=True)
    relation = snapshot.package.topology[0]
    item = next(x for x in snapshot.package.evidence if x.fw_uuid == uid(200))
    snapshot.package.evidence.append(
        item.model_copy(update={"fw_uuid": uid(220), "normalized_value": "FROM_TO"})
    )
    relation.evidence_uuids.append(uid(220))
    network = build_network_snapshot(snapshot.package, network.assembly_rules)
    result = trace(snapshot, network, direction="UPSTREAM")
    assert result.object_uuids == [uid(3)]
    assert any(x.reason == "DIRECTION_NOT_CONFIRMED" for x in result.stops)


def test_object_and_evidence_levels_reuse_the_same_identifiers():
    snapshot, network = case()
    obj = trace(snapshot, network, start_uuid=uid(2), level="OBJECT")
    assert obj.object_details.fw_uuid == uid(2)
    evidence = trace(snapshot, network, start_uuid=uid(2), level="EVIDENCE")
    assert {uid(50), uid(51), uid(52)} <= set(evidence.evidence_uuids)
    assert all(x.source_uuid == uid(10) for x in evidence.evidence_records)
    assert all(x.source_entity_id == "source-row" for x in evidence.evidence_records)


def test_missing_fibre_context_remains_unknown_instead_of_device_trace():
    result = trace(level="FIBRE")
    assert result.status == "UNVERIFIABLE" and result.fibre_trace is None
    assert "NATIVE_FIBRE_CONTEXT_REQUIRED" in result.missing_items


def test_trace_limits_order_stability_and_snapshot_mismatch():
    snapshot, network = case()
    partial = trace(snapshot, network, max_nodes=1)
    assert partial.truncated and len(partial.object_uuids) == 1
    first = trace(snapshot, network)
    snapshot.package.objects.reverse()
    snapshot.package.evidence.reverse()
    again = build_network_snapshot(snapshot.package, network.assembly_rules)
    assert trace(snapshot, again).trace_fingerprint == first.trace_fingerprint
    snapshot.package.revision += 1
    with pytest.raises(SceneError) as exc:
        trace(snapshot, network)
    assert exc.value.code == "CONTEXT_MISMATCH"


@pytest.mark.parametrize("terminals", [True, False])
def test_native_fibre_trace_delegates_to_existing_verified_adapter(tmp_path, terminals):
    from cad2gis.commands.adapters.topology import run_topology_query
    from tests.commands.test_topology_read_adapter import load
    from tests.commands.topology_fixture import native_case

    root = tmp_path / "native"
    _, registry = native_case(root, terminals=terminals)
    snapshot = load(root, registry)
    network = build_network_snapshot(
        snapshot.package,
        AssemblyRules(version="test", connection_types=["SPLICE_CONNECTS"]),
    )
    fibre = next(
        x.fw_uuid for x in snapshot.native_topology.entities if x.kind == "FIBRE"
    )
    result = trace(snapshot, network, start_uuid=fibre, level="FIBRE")
    expected, _ = run_topology_query(
        snapshot, "fibre.trace", {"fibre_uuid": str(fibre), "direction": "BOTH"}
    )
    assert result.fibre_trace.to_record() == expected
    assert result.status == expected["status"]
    assert result.fibre_trace.inferred_connections == []
    if not terminals:
        assert result.status == "UNVERIFIABLE"
        assert result.fibre_trace.stop_reason == "TERMINATION_UNCONFIRMED"


def test_trace_cancellation_is_cooperative():
    from cad2gis.topology.tracing import trace_snapshot

    snapshot, network = case()
    with pytest.raises(SceneError) as exc:
        trace_snapshot(
            snapshot,
            network,
            {"start_uuid": uid(3), "level": "NETWORK"},
            cancelled=lambda: True,
        )
    assert exc.value.code == "CANCELLED"


def test_evidence_level_retains_competing_claims_and_reports_conflict():
    snapshot, network = case()
    item = next(x for x in snapshot.package.evidence if x.fw_uuid == uid(50))
    snapshot.package.evidence.append(
        item.model_copy(update={"fw_uuid": uid(250), "normalized_value": 999})
    )
    network = build_network_snapshot(snapshot.package, network.assembly_rules)
    result = trace(snapshot, network, start_uuid=uid(2), level="EVIDENCE")
    assert {uid(50), uid(250)} <= set(result.evidence_uuids)
    assert result.status == "UNVERIFIABLE"
    assert any(x.reason == "EVIDENCE_CLAIMS_CONFLICT" for x in result.stops)


def test_unknown_endpoint_claim_without_l0_still_stops_as_partial():
    snapshot, network = case()
    next(x for x in snapshot.package.evidence if x.fw_uuid == uid(31)).grade = "UNKNOWN"
    network = build_network_snapshot(snapshot.package, network.assembly_rules)
    assert not network.proposed_relations
    result = trace(snapshot, network)
    assert result.status == "UNVERIFIABLE"
    assert "NETWORK_CONNECTION_EVIDENCE_INCOMPLETE" in result.missing_items
