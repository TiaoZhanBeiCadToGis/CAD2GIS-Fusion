import json
import shutil
from uuid import uuid4

import pytest
from cad2gis.commands import IdentityBindings, RealCommandProvider
from cad2gis.commands.real import SnapshotError
from tests.commands.topology_fixture import PROJECT, hashes, native_case


def api():
    try:
        from cad2gis.commands.adapters.topology import read_topology_snapshot
        from cad2gis.commands.bindings import TopologyIdentityMap
        from cad2gis.commands.v1_1 import CommandRequestV1_1
    except ImportError:
        pytest.fail("G1B versioned native topology read adapter is not implemented")
    return read_topology_snapshot, TopologyIdentityMap, CommandRequestV1_1


def load(root, registry, *, confirmed=True):
    reader, identities, _ = api()
    return reader(
        root,
        IdentityBindings(PROJECT, "assigned-topology-v1"),
        identities.model_validate(registry),
        sample_kind="SYNTHETIC_TEST",
        input_role="EXISTING_NETWORK_REVIEW",
        ruleset_version="test-rules-v1",
        crs_confirmed=confirmed,
    )


def provider(root, registry, channel="SCRIPT", version="1.1"):
    return RealCommandProvider(
        lambda: load(root, registry),
        allowed_channel=channel,
        actor_id="designer",
        contract_version=version,
    )


def ask(p, command, parameters=None, *, context=None, channel="SCRIPT"):
    model = api()[2]
    return p.request(
        model(
            request_id=uuid4(),
            command_id=command,
            actor_id="designer",
            channel=channel,
            context=context or p.context(),
            parameters=parameters or {},
        )
    )


def ref(snapshot, kind, locator):
    return next(
        x.fw_uuid
        for x in snapshot.native_topology.entities
        if x.kind == kind and x.locator == locator
    )


def test_native_read_keeps_files_and_unknown_resource_state(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root)
    before = hashes(root)
    snapshot = load(root, registry)
    p = provider(root, registry)
    cable = ref(snapshot, "CABLE", "C-B")
    result = ask(p, "capacity.inspect", {"cable_uuid": str(cable)})
    assert result.status == "SUCCEEDED", result.error
    assert result.contract_version == "1.1" and result.provenance == "REAL"
    assert result.to_record()["sample_kind"] == "SYNTHETIC_TEST"
    assert result.to_record()["input_role"] == "EXISTING_NETWORK_REVIEW"
    assert result.data["ledger"]["capacity"] is None
    assert result.data["summary"]["available_confirmed_count"] is None
    assert result.data["summary"]["used_count"] is None
    assert result.data["ledger"]["design_eligible"] is False
    assert hashes(root) == before


def test_code_rename_package_move_and_reopen_preserve_opaque_identity(tmp_path):
    root = tmp_path / "first"
    _, registry = native_case(root)
    original = load(root, registry)
    renamed = tmp_path / "renamed"
    _, new_registry = native_case(renamed, first_code="RENAMED")
    other = load(renamed, new_registry)
    assert ref(original, "CABLE", "C-A") == ref(other, "CABLE", "RENAMED")
    assert ref(original, "FIBRE", "C-A:T01:F01") == ref(
        other, "FIBRE", "RENAMED:T01:F01"
    )
    moved = tmp_path / "moved"
    shutil.copytree(root, moved)
    assert original.context() == load(moved, registry).context()


def test_confirmed_fibre_trace_maps_native_order_and_evidence(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root)
    snapshot = load(root, registry)
    result = ask(
        provider(root, registry),
        "fibre.trace",
        {
            "fibre_uuid": str(ref(snapshot, "FIBRE", "C-A:T01:F01")),
            "direction": "DOWNSTREAM",
        },
    )
    assert result.status == "SUCCEEDED", result.error
    assert result.data["status"] == "PASS"
    assert [x["kind"] for x in result.data["members"]] == [
        "NODE",
        "FIBRE",
        "NODE",
        "FIBRE",
        "NODE",
    ]
    assert [x["fw_uuid"] for x in result.data["members"]] == [
        str(ref(snapshot, *x))
        for x in [
            ("NODE", "ROOT"),
            ("FIBRE", "C-A:T01:F01"),
            ("NODE", "BPE-MID"),
            ("FIBRE", "C-B:T01:F01"),
            ("NODE", "PBO-END"),
        ]
    ]
    assert str(ref(snapshot, "EVIDENCE", "E1")) in result.data["evidence_uuids"]
    assert result.data["inferred_connections"] == []


@pytest.mark.parametrize("splice_status", ["UNKNOWN", "CANDIDATE", "CONFLICT"])
def test_trace_never_crosses_unconfirmed_splice(tmp_path, splice_status):
    root = tmp_path / "native"
    _, registry = native_case(root, splice_status=splice_status)
    snapshot = load(root, registry)
    result = ask(
        provider(root, registry),
        "fibre.trace",
        {
            "fibre_uuid": str(ref(snapshot, "FIBRE", "C-A:T01:F01")),
            "direction": "DOWNSTREAM",
        },
    )
    assert result.status == "SUCCEEDED", result.error
    assert result.data["status"] == "UNVERIFIABLE"
    assert result.data["stop_reason"] == "NO_CONFIRMED_NEXT_HOP"
    assert str(ref(snapshot, "FIBRE", "C-B:T01:F01")) not in [
        x["fw_uuid"] for x in result.data["members"]
    ]


def test_terminal_code_alone_does_not_prove_optical_completion(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root, terminals=False)
    snapshot = load(root, registry)
    result = ask(
        provider(root, registry),
        "fibre.trace",
        {
            "fibre_uuid": str(ref(snapshot, "FIBRE", "C-A:T01:F01")),
            "direction": "DOWNSTREAM",
        },
    )
    assert result.data["native_route_status"] == "COMPLETE"
    assert result.data["status"] == "UNVERIFIABLE"
    assert result.data["stop_reason"] == "TERMINATION_UNCONFIRMED"


@pytest.mark.parametrize("direction", ["DOWNSTREAM", "BOTH"])
@pytest.mark.parametrize("terminated_exit", [True, False])
def test_reversed_splice_requires_actual_exit_termination(
    tmp_path, direction, terminated_exit
):
    from dataclasses import replace

    from cad2gis.fibre_topology.package import write_topology_package

    root = tmp_path / "native"
    dataset, registry = native_case(root)
    dataset = replace(
        dataset,
        cables=tuple(
            replace(x, origin="PBO-END", extremity="BPE-MID")
            if x.cable_code == "C-B"
            else x
            for x in dataset.cables
        ),
        endpoints=tuple(
            replace(x, end_role="EXTREMITY" if x.endpoint_id == "EB0" else "ORIGIN")
            if x.endpoint_id in {"EB0", "EB1"}
            else x
            for x in dataset.endpoints
        ),
        terminations=tuple(
            replace(
                x,
                endpoint_id="EB1" if terminated_exit else "EB0",
                node_code="PBO-END" if terminated_exit else "BPE-MID",
            )
            if x.termination_id == "T1"
            else x
            for x in dataset.terminations
        ),
    )
    root = tmp_path / "reversed"
    write_topology_package(dataset, root)
    snapshot = load(root, registry)
    result = ask(
        provider(root, registry),
        "fibre.trace",
        {
            "fibre_uuid": str(ref(snapshot, "FIBRE", "C-A:T01:F01")),
            "direction": direction,
        },
    )
    assert result.data["status"] == ("PASS" if terminated_exit else "UNVERIFIABLE")


def test_geometric_shared_segment_is_not_confirmed_carrier(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root)
    snapshot = load(root, registry)
    result = ask(
        provider(root, registry),
        "corridor.inspect",
        {"cable_uuid": str(ref(snapshot, "CABLE", "C-A"))},
    )
    assert result.status == "SUCCEEDED", result.error
    segment = result.data["segments"][0]
    assert segment["length_m"] == 1.0
    assert segment["carrier_confirmed"] is False
    assert segment["derivation"] == "GEOMETRY_OVERLAP"
    assert len(segment["members"]) == 2


def test_unknown_crs_never_labels_legacy_lengths_as_metres(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root, crs=None)
    snapshot = load(root, registry, confirmed=False)
    p = RealCommandProvider(
        lambda: load(root, registry, confirmed=False),
        allowed_channel="SCRIPT",
        actor_id="designer",
        contract_version="1.1",
    )
    result = ask(
        p, "corridor.inspect", {"cable_uuid": str(ref(snapshot, "CABLE", "C-A"))}
    )
    assert result.data["segments"][0]["length_m"] is None
    assert result.data["segments"][0]["legacy_length"] == 1.0
    with pytest.raises(SnapshotError) as exc:
        load(root, registry, confirmed=True)
    assert exc.value.error.code == "CRS_REQUIRED"


def test_matrix_details_evidence_and_filtered_quality_use_same_refs(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root)
    snapshot = load(root, registry)
    p = provider(root, registry)
    cable = str(ref(snapshot, "CABLE", "C-A"))
    matrix = ask(p, "fibre.inspect", {"cable_uuid": cable})
    assert matrix.data["capacity"] == 2
    assert matrix.data["tubes"][0]["fibres"][0]["fw_uuid"] == str(
        ref(snapshot, "FIBRE", "C-A:T01:F01")
    )
    detail = ask(
        p, "object.details", {"object_uuid": str(ref(snapshot, "SPLICE", "S1"))}
    )
    assert detail.data["evidence"][0]["fw_uuid"] == str(ref(snapshot, "EVIDENCE", "E1"))
    evidence = ask(
        p, "evidence.inspect", {"evidence_uuid": str(ref(snapshot, "EVIDENCE", "E1"))}
    )
    assert evidence.data["evidence"]["raw_value"] == "S1"
    quality = ask(p, "topology.issues", {"severity": "WARNING", "blocks_design": False})
    assert quality.page.total == 1
    assert quality.data["items"][0]["rule_id"] == "CAPACITY_UNKNOWN"


def test_wrong_kind_missing_registry_and_cross_scope_are_rejected(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root)
    snapshot = load(root, registry)
    p = provider(root, registry)
    wrong = ask(
        p, "capacity.inspect", {"cable_uuid": str(ref(snapshot, "NODE", "ROOT"))}
    )
    assert wrong.error.code == "INVALID_REQUEST"
    registry["entries"] = [x for x in registry["entries"] if x["kind"] != "FIBRE"]
    with pytest.raises(SnapshotError) as exc:
        load(root, registry)
    assert exc.value.error.details["reason"] == "IDENTITY_MAPPING_REQUIRED"
    registry["dataset_id"] = "other-dataset"
    with pytest.raises(SnapshotError):
        load(root, registry)


def test_package_corruption_and_valid_source_change_reject_old_context(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root)
    p = provider(root, registry)
    old = p.context()
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["future_metadata"] = "changed"
    manifest_path.write_text(json.dumps(manifest))
    assert ask(p, "selection.inspect", context=old).error.code == "VERSION_CONFLICT"
    (root / "fibre_topology.json").write_text("corrupt")
    result = ask(p, "selection.inspect", context=old)
    assert result.status == "FAILED" and result.error.code == "INVALID_REQUEST"


def test_qgis_agent_script_return_identical_native_results(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root)
    snapshot = load(root, registry)
    cable = str(ref(snapshot, "CABLE", "C-A"))
    outputs = [
        ask(
            provider(root, registry, channel),
            "fibre.inspect",
            {"cable_uuid": cable},
            channel=channel,
        ).data
        for channel in ("QGIS", "AGENT", "SCRIPT")
    ]
    assert outputs[0] == outputs[1] == outputs[2]


def test_source_payload_size_and_duplicate_manifest_keys_are_rejected(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root)
    path = root / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["files"]["fibre_topology.json"]["size"] += 1
    path.write_text(json.dumps(manifest))
    with pytest.raises(SnapshotError) as exc:
        load(root, registry)
    assert exc.value.error.code == "INVALID_REQUEST"
    manifest["files"]["fibre_topology.json"]["size"] -= 1
    path.write_text('{"dataset_id":"native-test-v1",' + json.dumps(manifest)[1:])
    with pytest.raises(SnapshotError):
        load(root, registry)


@pytest.mark.parametrize("severity", ["ERROR", "BLOCKER"])
def test_normalized_blocker_filter_matches_validation(tmp_path, severity):
    root = tmp_path / "native"
    _, registry = native_case(root, issue_severity=severity)
    snapshot = load(root, registry)
    assert snapshot.design_validation.status == "FAIL"
    result = ask(
        provider(root, registry),
        "topology.issues",
        {"severity": "BLOCKER", "blocks_design": True},
    )
    assert result.status == "SUCCEEDED", result.error
    assert result.page.total == 1
    assert result.data["items"][0]["blocks_publication"] is True


def test_explicit_identity_provisioning_is_persistable_and_never_edits_source(tmp_path):
    api()
    try:
        from cad2gis.commands.adapters.topology import prepare_topology_identity_map
    except ImportError:
        pytest.fail("explicit topology identity provisioning is not implemented")
    root = tmp_path / "native"
    native_case(root)
    before = hashes(root)
    bindings = IdentityBindings(PROJECT, "assigned-topology-v1")
    mapping = prepare_topology_identity_map(
        root, bindings, input_role="EXISTING_NETWORK_REVIEW"
    )
    assert len(mapping.entries) == 20
    assert all(x.native_id != x.locator for x in mapping.entries)
    first = load(root, mapping.to_record())
    saved = tmp_path / "identities.json"
    saved.write_text(mapping.model_dump_json())
    second = load(root, json.loads(saved.read_text()))
    assert first.context() == second.context()
    assert hashes(root) == before


def test_relation_detail_resolves_from_object_and_evidence_refs(tmp_path):
    root = tmp_path / "native"
    _, registry = native_case(root)
    snapshot = load(root, registry)
    p = provider(root, registry)
    details = ask(
        p, "object.details", {"object_uuid": str(ref(snapshot, "SPLICE", "S1"))}
    )
    relation = details.data["relations"][0]
    result = ask(p, "relation.inspect", {"relation_uuid": relation["fw_uuid"]})
    assert result.status == "SUCCEEDED", result.error
    assert result.data["relation"] == relation
    assert result.data["evidence"][0]["fw_uuid"] == str(ref(snapshot, "EVIDENCE", "E1"))
