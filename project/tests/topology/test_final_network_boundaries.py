import pytest

from cad2gis.topology.assembly import build_network_snapshot
from tests.topology.test_assembly import uid
from tests.topology.test_impact import impact, inputs
from tests.topology.test_issues import analyze, input_package
from tests.topology.test_tracing import case, trace


@pytest.mark.parametrize(
    "field,proof_id", [("capacity", 50), ("flow_direction", 201), ("allocation", 41)]
)
def test_removing_conflicting_claim_cannot_restore_confirmation(field, proof_id):
    before, after, policy = inputs()
    proof = next(x for x in before.package.evidence if x.fw_uuid == uid(proof_id))
    conflict_value = {
        "capacity": 999,
        "flow_direction": "FROM_TO",
        "allocation": {"from_uuid": str(uid(4)), "to_uuid": str(uid(1))},
    }[field]
    before.package.evidence.append(
        proof.model_copy(
            update={"fw_uuid": uid(999), "normalized_value": conflict_value}
        )
    )
    result = impact(before, after, policy)
    assert uid(proof_id) in result.stale_evidence_uuids
    if field == "capacity":
        assert result.capacity_changes[0].after.status == "UNVERIFIABLE"
    else:
        # The premise itself remains an affected seed; its presence cannot prove
        # traversal of the disputed edge. The result must retain partial scope.
        assert "DOWNSTREAM_IMPACT_PARTIAL" in result.missing_items
        if field == "allocation":
            assert result.capacity_changes[0].after.allocated is None


@pytest.mark.parametrize("state", ["CANDIDATE", "UNKNOWN"])
def test_existing_inactive_object_cannot_be_promoted_to_confirmed_graph(state):
    before, after, policy = inputs()
    next(x for x in before.package.objects if x.fw_uuid == uid(2)).state = state
    result = impact(before, after, policy)
    assert not result.before_downstream_premise_uuids
    assert not result.after_downstream_premise_uuids
    assert uid(41) in result.stale_evidence_uuids


@pytest.mark.parametrize("attached", [True, False])
def test_unconfirmed_source_endpoint_conflict_excludes_capacity_and_trace(attached):
    snapshot, network = case(directions=True)
    relation = next(x for x in snapshot.package.topology if x.fw_uuid == uid(40))
    proof = next(x for x in snapshot.package.evidence if x.fw_uuid == uid(41))
    conflict = proof.model_copy(
        update={
            "fw_uuid": uid(999),
            "confirmed": False,
            "normalized_value": {"from_uuid": str(uid(4)), "to_uuid": str(uid(1))},
        }
    )
    snapshot.package.evidence.append(conflict)
    if attached:
        relation.evidence_uuids.append(conflict.fw_uuid)
    network = build_network_snapshot(snapshot.package, network.assembly_rules)
    assert uid(40) not in network.confirmed_relation_uuids
    assert analyze(snapshot.package).capacity_checks[0].allocated is None
    assert (
        uid(4)
        not in trace(
            snapshot, network, start_uuid=uid(2), direction="DOWNSTREAM"
        ).object_uuids
    )


@pytest.mark.parametrize("crs", ["EPSG:5703", "EPSG:4978", "EPSG:4979"])
@pytest.mark.parametrize("outside", [True, False])
def test_unsupported_horizontal_crs_cannot_produce_spatial_conclusions(crs, outside):
    value = input_package()
    value.manifest.project_crs = crs
    if outside:
        next(x for x in value.objects if x.fw_uuid == uid(4)).geometry.coordinates = [
            10,
            10,
        ]
    result = analyze(value)
    assert all(x.status == "UNVERIFIABLE" for x in result.zpm_checks)
    assert all("CRS_UNSUPPORTED_FOR_2D" in x.missing_items for x in result.zpm_checks)
    assert not any(
        x.rule_id in {"ZPM_UNCOVERED", "ZPM_OVERLAP", "ZPM_NO_ROOT"}
        for x in result.issues
    )


def test_public_research_adapter_role_is_admitted_with_truth_guard():
    from cad2gis.scene.service import SceneError

    value = input_package()
    value.manifest.input_role = "PUBLIC_RESEARCH_INPUT"
    assert analyze(value).capacity_checks
    next(x for x in value.objects if x.fw_uuid == uid(4)).properties["BPE_CODE"] = (
        "hidden-answer"
    )
    with pytest.raises(SceneError) as exc:
        analyze(value)
    assert exc.value.details["reason"] == "PUBLIC_TRUTH_LEAKAGE"
