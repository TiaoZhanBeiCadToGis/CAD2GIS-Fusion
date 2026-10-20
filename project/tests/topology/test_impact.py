import pytest

from cad2gis.scene.service import SceneError
from tests.topology.test_assembly import uid
from tests.topology.test_issues import rules
from tests.topology.test_tracing import case


def inputs():
    from cad2gis.topology.preview import NetworkPolicy

    before, network = case(directions=True)
    after = before.model_copy(deep=True)
    after.package.manifest.input_role = "WORKING_DESIGN"
    after.package.manifest.package_scope = "IMPACT_WORKING_COPY"
    after.package.manifest.frozen = False
    policy = NetworkPolicy(
        policy_ref="reviewed-network",
        assembly_rules=network.assembly_rules,
        issue_rules=rules(),
    )
    return before, after, policy


def impact(before, after, policy, **kwargs):
    from cad2gis.topology.impact import preview_network_impact

    return preview_network_impact(before, after, policy, **kwargs)


def test_unchanged_scenario_has_no_physical_delta_or_expired_candidates():
    before, after, policy = inputs()
    baseline = (before.to_record(), after.to_record())
    result = impact(before, after, policy)
    assert not result.changed_object_uuids and not result.changed_relation_uuids
    assert not result.capacity_changes and not result.candidate_invalidations
    assert (
        result.after_scope == "PROPOSED_SCENARIO"
        and result.validation.status == "UNVERIFIABLE"
    )
    assert (before.to_record(), after.to_record()) == baseline


def test_capacity_edit_invalidates_old_field_proof_without_granting_approval():
    before, after, policy = inputs()
    next(x for x in after.package.objects if x.fw_uuid == uid(2)).properties[
        "capacity"
    ] = 8
    result = impact(before, after, policy)
    assert result.changed_object_uuids == [uid(2)]
    row = next(x for x in result.capacity_changes if x.resource_uuid == uid(2))
    assert row.before.status == "PASS" and row.before.capacity == 4
    assert row.after.status == "UNVERIFIABLE" and row.after.capacity is None
    assert uid(50) in result.stale_evidence_uuids
    assert result.before_downstream_premise_uuids == [uid(4)]
    assert result.demand_impacts[0].before_known_demand == 4
    assert result.demand_impacts[0].delta is None
    assert result.candidate_invalidations and all(
        x.status == "STALE" for x in result.candidate_invalidations
    )


def test_removed_allocation_invalidates_completeness_and_keeps_affected_user():
    before, after, policy = inputs()
    after.package.topology = [x for x in after.package.topology if x.fw_uuid != uid(40)]
    after.package.evidence = [
        x for x in after.package.evidence if x.object_uuid != uid(40)
    ]
    result = impact(before, after, policy)
    assert result.removed_relation_uuids == [uid(40)]
    row = next(x for x in result.capacity_changes if x.resource_uuid == uid(2))
    assert row.after.allocated is None
    assert "ALLOCATION_LEDGER_INCOMPLETE" in row.after.missing_items
    assert uid(52) in result.stale_evidence_uuids
    assert result.before_downstream_premise_uuids == [uid(4)]


def test_code_rename_preserves_capacity_proof_and_permanent_identity():
    before, after, policy = inputs()
    next(x for x in after.package.objects if x.fw_uuid == uid(2)).code = "RENAMED"
    result = impact(before, after, policy)
    assert result.changed_object_uuids == [uid(2)]
    assert not result.capacity_changes
    assert uid(50) not in result.stale_evidence_uuids


def test_zone_edit_reports_spatially_affected_premises_separately_from_outage():
    before, after, policy = inputs()
    next(
        x for x in after.package.objects if x.fw_uuid == uid(5)
    ).geometry.coordinates = [[[9, 9], [10, 9], [10, 10], [9, 10], [9, 9]]]
    result = impact(before, after, policy)
    assert result.spatial_premise_uuids == [uid(4)]
    assert result.before_downstream_premise_uuids == []
    assert "SRLG_IMPACT_NOT_EVALUATED" in result.missing_items


def test_new_confirmed_claims_in_a_scenario_do_not_become_facts():
    before, after, policy = inputs()
    from tests.topology.test_issues import allocation

    row = allocation(after.package, key=300)
    row.flow_direction = "TO_FROM"
    result = impact(before, after, policy)
    assert result.added_relation_uuids == [uid(300)]
    assert uid(301) in result.stale_evidence_uuids
    assert result.after_scope == "PROPOSED_SCENARIO"


@pytest.mark.parametrize(
    "change", ["namespace", "revision", "source", "scope", "receipt"]
)
def test_impact_admission_rejects_cross_context_or_forged_commit(change):
    before, after, policy = inputs()
    if change == "namespace":
        after.package.manifest.scene_uuid = uid(999)
    elif change == "revision":
        after.package.revision += 1
    elif change == "source":
        after.package.manifest.sources[0].sha256 = "0" * 64
    elif change == "scope":
        after.package.manifest.input_role = "EXISTING_NETWORK_REVIEW"
    else:
        after.package.receipt_uuids.append(uid(999))
    with pytest.raises(SceneError):
        impact(before, after, policy)


def test_impact_fingerprint_order_and_cancel_are_stable():
    before, after, policy = inputs()
    next(x for x in after.package.objects if x.fw_uuid == uid(2)).code = "RENAMED"
    first = impact(before, after, policy)
    before.package.objects.reverse()
    after.package.objects.reverse()
    before.package.evidence.reverse()
    after.package.evidence.reverse()
    assert impact(before, after, policy).impact_fingerprint == first.impact_fingerprint
    with pytest.raises(SceneError) as exc:
        impact(before, after, policy, cancelled=lambda: True)
    assert exc.value.code == "CANCELLED"


def test_evidence_only_change_still_finds_affected_downstream_users():
    before, after, policy = inputs()
    next(x for x in after.package.evidence if x.fw_uuid == uid(41)).confirmed = False
    result = impact(before, after, policy)
    assert result.before_downstream_premise_uuids == [uid(4)]
    assert uid(41) in result.stale_evidence_uuids


def test_raw_source_attributes_cannot_be_edited_as_a_working_design():
    before, after, policy = inputs()
    for snapshot in (before, after):
        next(x for x in snapshot.package.objects if x.fw_uuid == uid(2)).properties[
            "source_handle"
        ] = "ORIGINAL"
    next(x for x in after.package.objects if x.fw_uuid == uid(2)).properties[
        "source_handle"
    ] = "INVENTED"
    with pytest.raises(SceneError) as exc:
        impact(before, after, policy)
    assert exc.value.details["reason"] == "IMPACT_RAW_SOURCE_CHANGED"


def test_unconfirmed_policy_cannot_certify_affected_demand_mapping():
    before, after, policy = inputs()
    policy.issue_rules.confirmed = False
    next(x for x in after.package.objects if x.fw_uuid == uid(2)).code = "RENAMED"
    result = impact(before, after, policy)
    assert result.demand_impacts[0].before_known_demand == 0
    assert "RULE_NOT_CONFIRMED" in result.demand_impacts[0].missing_items


def test_removed_root_is_reported_as_a_hypothesis_not_an_invalid_lookup():
    before, after, policy = inputs()
    after.package.objects = [x for x in after.package.objects if x.fw_uuid != uid(1)]
    after.package.topology = [x for x in after.package.topology if x.fw_uuid != uid(20)]
    after.package.evidence = [
        x for x in after.package.evidence if x.object_uuid != uid(20)
    ]
    result = impact(before, after, policy)
    assert result.removed_object_uuids == [uid(1)]
    assert "ROOT_REMOVED_IN_SCENARIO" in result.missing_items
