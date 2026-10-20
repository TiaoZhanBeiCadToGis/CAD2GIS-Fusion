import pytest
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError
from tests.topology.test_assembly import uid
from tests.topology.test_impact import inputs


def setup():
    from cad2gis.topology.changeset import ChangePolicy

    before, _, network_policy = inputs()
    policy = ChangePolicy(
        policy_ref="reviewed-network",
        editable_properties=["capacity", "demand"],
        relation_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
    )
    return before, network_policy, policy


def apply(before, policy, changes, **kwargs):
    from cad2gis.topology.changeset import apply_changeset

    return apply_changeset(
        before,
        {"version": "1.0", "base_fingerprint": fingerprint(before), "changes": changes},
        policy,
        **kwargs,
    )


def change(
    key=2,
    field="properties/capacity",
    before=4,
    after=8,
    operation="UPDATE",
    kind="BOITE",
):
    return {
        "operation": operation,
        "target": {"fw_uuid": str(uid(key)), "object_type": kind},
        "field": field,
        "before": before,
        "after": after,
    }


def test_capacity_edit_is_detached_and_cannot_confirm_proposed_capacity():
    from cad2gis.topology.impact import preview_network_impact

    before, network, policy = setup()
    original = before.to_record()
    after = apply(before, policy, [change()])
    assert before.to_record() == original
    assert after.package.manifest.input_role == "WORKING_DESIGN"
    assert after.package.manifest.package_scope == "IMPACT_WORKING_COPY"
    assert after.package.revision == before.package.revision
    result = preview_network_impact(before, after, network)
    assert result.capacity_changes[0].after.status == "UNVERIFIABLE"


@pytest.mark.parametrize(
    "field",
    [
        "state",
        "source_identity",
        "evidence_uuids",
        "properties/native_properties",
        "properties/raw_fields",
        "properties/source_handle",
        "properties/a/b",
        "properties/unregistered",
    ],
)
def test_changes_cannot_overwrite_identity_evidence_or_unregistered_fields(field):
    before, _, policy = setup()
    with pytest.raises(SceneError) as exc:
        apply(before, policy, [change(field=field)])
    assert exc.value.code == "INVALID_REQUEST"


@pytest.mark.parametrize(
    "variant", ["before", "type", "uuid", "base", "duplicate", "typed_bool"]
)
def test_changes_bind_exact_base_target_type_and_typed_old_value(variant):
    from cad2gis.topology.changeset import apply_changeset

    before, _, policy = setup()
    row = change()
    value = {
        "version": "1.0",
        "base_fingerprint": fingerprint(before),
        "changes": [row],
    }
    if variant == "before":
        row["before"] = 5
    elif variant == "type":
        row["target"]["object_type"] = "IMB"
    elif variant == "uuid":
        row["target"]["fw_uuid"] = str(uid(999))
    elif variant == "base":
        value["base_fingerprint"] = "a" * 64
    elif variant == "duplicate":
        value["changes"].append(row.copy())
    else:
        row.update(
            field="properties/demand",
            target={"fw_uuid": str(uid(4)), "object_type": "IMB"},
            before=True,
        )
    with pytest.raises((SceneError, ValueError)):
        apply_changeset(before, value, policy)


def test_batch_can_add_candidate_object_and_relation_in_either_order():
    before, _, policy = setup()
    rows = [
        change(
            500,
            "$record",
            None,
            {
                "code": "NEW",
                "geometry": {"type": "Point", "coordinates": [1, 1]},
                "properties": {},
            },
            "ADD",
            "BOITE",
        ),
        change(
            501,
            "$record",
            None,
            {
                "from_uuid": str(uid(500)),
                "to_uuid": str(uid(1)),
                "relation_type": "CABLE_ENDPOINT",
            },
            "ADD",
            "TOPOLOGY_RELATION",
        ),
    ]
    first = apply(before, policy, rows)
    second = apply(before, policy, list(reversed(rows)))
    assert fingerprint(first) == fingerprint(second)
    assert (
        next(x for x in first.package.objects if x.fw_uuid == uid(500)).state
        == "CANDIDATE"
    )
    assert (
        next(x for x in first.package.topology if x.fw_uuid == uid(501)).state
        == "CANDIDATE"
    )


def test_relation_removal_retires_its_proof_in_copy_and_invalidates_completeness():
    from cad2gis.topology.impact import preview_network_impact

    before, network, policy = setup()
    relation = next(x for x in before.package.topology if x.fw_uuid == uid(40))
    after = apply(
        before,
        policy,
        [
            change(
                40, "$record", relation.to_record(), None, "REMOVE", "TOPOLOGY_RELATION"
            )
        ],
    )
    result = preview_network_impact(before, after, network)
    assert result.removed_relation_uuids == [uid(40)]
    assert result.capacity_changes[0].after.allocated is None
    assert uid(41) in result.stale_evidence_uuids


def test_referenced_object_removal_is_atomic_and_does_not_rewrite_source_issues():
    before, _, policy = setup()
    original = before.to_record()
    obj = next(x for x in before.package.objects if x.fw_uuid == uid(2))
    with pytest.raises(SceneError):
        apply(before, policy, [change(2, "$record", obj.to_record(), None, "REMOVE")])
    assert before.to_record() == original


def test_property_add_and_remove_and_cancellation():
    before, _, policy = setup()
    policy.editable_properties.append("design_note")
    after = apply(
        before,
        policy,
        [
            change(
                field="properties/design_note",
                before=None,
                after="review",
                operation="ADD",
            )
        ],
    )
    final = apply(
        after,
        policy,
        [
            change(
                field="properties/design_note",
                before="review",
                after=None,
                operation="REMOVE",
            )
        ],
    )
    assert (
        "design_note"
        not in next(x for x in final.package.objects if x.fw_uuid == uid(2)).properties
    )
    with pytest.raises(SceneError) as exc:
        apply(before, policy, [change()], cancelled=lambda: True)
    assert exc.value.code == "CANCELLED"
