from uuid import UUID

import pytest

from cad2gis.scene.models import (
    EngineeringObject,
    EvidenceRecord,
    Geometry,
    TopologyRelation,
)
from cad2gis.scene.service import SceneError
from cad2gis.topology.assembly import AssemblyRules, build_network_snapshot
from tests.topology.test_assembly import package, uid


def claim(value, object_id, field, normalized, key, *, confirmed=True):
    obj = next(x for x in value.objects if x.fw_uuid == uid(object_id))
    obj.properties[field] = normalized
    item = EvidenceRecord(
        fw_uuid=uid(key),
        object_uuid=obj.fw_uuid,
        source_uuid=uid(10),
        source_entity_id="source-row",
        field_name=field,
        normalized_value=normalized,
        grade="SOURCE_STRUCTURED",
        rule_id="SOURCE_FIELD",
        rule_version="1",
        confirmed=confirmed,
    )
    value.evidence.append(item)
    obj.evidence_uuids.append(item.fw_uuid)
    return item


def allocation(value, key=40, resource=2):
    relation = TopologyRelation(
        fw_uuid=uid(key),
        from_uuid=uid(4),
        to_uuid=uid(resource),
        relation_type="SERVICE_ALLOCATION",
        state="FACT",
        evidence_uuids=[uid(key + 1)],
    )
    value.topology.append(relation)
    value.evidence.append(
        EvidenceRecord(
            fw_uuid=uid(key + 1),
            object_uuid=relation.fw_uuid,
            source_uuid=uid(10),
            source_entity_id="allocation-row",
            field_name="allocation",
            grade="SOURCE_STRUCTURED",
            normalized_value={"from_uuid": str(uid(4)), "to_uuid": str(uid(resource))},
            rule_id="ALLOCATION",
            rule_version="1",
            confirmed=True,
        )
    )
    return relation


def input_package(capacity=4, demand=4):
    value = package()
    claim(value, 2, "capacity", capacity, 50)
    claim(value, 2, "capacity_unit", "PORT", 51)
    claim(value, 2, "allocation_complete", True, 52)
    claim(value, 4, "demand", demand, 53)
    claim(value, 4, "demand_unit", "PORT", 54)
    allocation(value)
    value.objects.append(
        EngineeringObject(
            fw_uuid=uid(5),
            object_type="ZPM",
            state="DERIVED",
            geometry=Geometry(
                type="Polygon",
                coordinates=[[[-1, -1], [2, -1], [2, 1], [-1, 1], [-1, -1]]],
            ),
        )
    )
    return value


def rules(**changes):
    from cad2gis.topology.issues import NetworkIssueRules

    value = {
        "version": "test/1",
        "provenance_ref": "synthetic:reviewed-policy",
        "confirmed": True,
        "root_uuids": [str(uid(1))],
        "capacity_rules": [
            {
                "rule_id": "PORT_CAPACITY",
                "resource_types": ["BOITE"],
                "consumer_types": ["IMB"],
                "capacity_field": "capacity",
                "capacity_unit_field": "capacity_unit",
                "demand_field": "demand",
                "demand_unit_field": "demand_unit",
                "allocation_complete_field": "allocation_complete",
                "unit": "PORT",
                "allocation_relation_types": ["SERVICE_ALLOCATION"],
                "resource_end": "to",
            }
        ],
        "zpm_enabled": True,
    }
    value.update(changes)
    return NetworkIssueRules.model_validate(value)


def analyze(value=None, policy=None, **kwargs):
    from cad2gis.topology.issues import analyze_network_issues

    network = build_network_snapshot(
        value or input_package(),
        AssemblyRules(
            version="test",
            connection_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
            root_uuids=[uid(1)],
        ),
    )
    return analyze_network_issues(network, policy or rules(), **kwargs)


def test_capacity_overload_requires_explicit_units_and_confirmed_allocations():
    value = input_package(capacity=3)
    before = value.to_record()
    result = analyze(value)
    row = result.capacity_checks[0]
    assert (row.status, row.capacity, row.allocated, row.known_demand) == (
        "FAIL",
        3,
        4,
        4,
    )
    issue = next(x for x in result.issues if x.rule_id == "CAPACITY_OVERLOAD")
    assert issue.blocks_publication and issue.evidence_uuids
    assert row.allocatable_quantity is None
    assert result.validation.status == "FAIL"
    assert value.to_record() == before


def test_exact_capacity_is_validated_without_inventing_free_fibres():
    result = analyze()
    row = result.capacity_checks[0]
    assert (row.status, row.allocated, row.consumer_count) == ("PASS", 4, 1)
    assert row.allocatable_quantity is None
    assert not any(x.rule_id == "CAPACITY_OVERLOAD" for x in result.issues)
    assert result.validation.status == "UNVERIFIABLE"


@pytest.mark.parametrize(
    "change",
    [
        "unknown",
        "bool",
        "unit",
        "proof",
        "candidate",
        "incomplete",
        "conflict",
        "policy",
    ],
)
def test_incomplete_or_conflicting_capacity_inputs_never_pass(change):
    value = input_package()
    policy = rules()
    box = next(x for x in value.objects if x.fw_uuid == uid(2))
    if change in {"unknown", "bool"}:
        box.properties["capacity"] = "NR" if change == "unknown" else True
    elif change == "unit":
        next(
            x for x in value.evidence if x.fw_uuid == uid(54)
        ).normalized_value = "FIBRE"
        next(x for x in value.objects if x.fw_uuid == uid(4)).properties[
            "demand_unit"
        ] = "FIBRE"
    elif change == "proof":
        next(x for x in value.evidence if x.fw_uuid == uid(51)).confirmed = False
    elif change == "candidate":
        value.topology[-1].state = "CANDIDATE"
    elif change == "incomplete":
        box.properties["allocation_complete"] = False
        next(x for x in value.evidence if x.fw_uuid == uid(52)).normalized_value = False
    elif change == "conflict":
        value.evidence.append(
            next(x for x in value.evidence if x.fw_uuid == uid(50)).model_copy(
                update={"fw_uuid": uid(59), "normalized_value": 999}
            )
        )
    else:
        policy.confirmed = False
    row = analyze(value, policy).capacity_checks[0]
    assert row.status == "UNVERIFIABLE"
    assert row.missing_items


def test_duplicate_proofs_for_one_consumer_do_not_double_count_aggregate_demand():
    value = input_package()
    allocation(value, key=42)
    row = analyze(value).capacity_checks[0]
    assert row.allocated == 4 and row.consumer_count == 1


def test_zpm_boundary_is_covered_without_creating_service_relations():
    value = input_package()
    next(x for x in value.objects if x.fw_uuid == uid(4)).geometry.coordinates = [2, 0]
    result = analyze(value)
    row = next(x for x in result.zpm_checks if x.object_uuid == uid(4))
    assert row.status == "PASS" and row.covering_zone_uuids == [uid(5)]
    assert not any(x.rule_id == "ZPM_UNCOVERED" for x in result.issues)
    assert len(value.topology) == 2


def test_uncovered_premise_and_zone_without_selected_root_are_diagnosed():
    value = input_package()
    next(x for x in value.objects if x.fw_uuid == uid(4)).geometry.coordinates = [3, 0]
    next(x for x in value.objects if x.fw_uuid == uid(1)).geometry.coordinates = [4, 0]
    result = analyze(value)
    assert {"ZPM_UNCOVERED", "ZPM_NO_ROOT"} <= {x.rule_id for x in result.issues}


def test_overlapping_zones_are_reported_even_without_premise_in_overlap():
    value = input_package()
    zone = next(x for x in value.objects if x.fw_uuid == uid(5))
    value.objects.append(zone.model_copy(update={"fw_uuid": uid(6)}, deep=True))
    result = analyze(value)
    assert any(
        x.rule_id == "ZPM_OVERLAP" and set(x.object_uuids) == {uid(5), uid(6)}
        for x in result.issues
    )
    row = next(x for x in result.zpm_checks if x.object_uuid == uid(4))
    assert row.status == "FAIL" and row.covering_zone_uuids == [uid(5), uid(6)]


@pytest.mark.parametrize(
    "change", ["crs", "crs_none", "crs_invalid", "geometry", "root", "dateline"]
)
def test_missing_spatial_inputs_do_not_invent_uncovered_or_no_root(change):
    value = input_package()
    policy = rules()
    if change in {"crs", "crs_none", "crs_invalid"}:
        value.manifest.crs_confirmed = False
        if change != "crs":
            value.manifest.project_crs = None if change == "crs_none" else "NOT_A_CRS"
    elif change == "geometry":
        next(x for x in value.objects if x.fw_uuid == uid(5)).geometry.coordinates = [
            [[0, 0], [2, 1], [0, 1], [2, 0], [0, 0]]
        ]
    elif change == "root":
        policy.root_uuids = []
    else:
        value.manifest.project_crs = "EPSG:4326"
        next(x for x in value.objects if x.fw_uuid == uid(5)).geometry.coordinates = [
            [[179, -1], [-179, -1], [-179, 1], [179, 1], [179, -1]]
        ]
    result = analyze(value, policy)
    assert "ZPM_SPATIAL_RULES_NOT_EVALUATED" in result.missing_items
    assert not any(x.rule_id in {"ZPM_UNCOVERED", "ZPM_NO_ROOT"} for x in result.issues)


def test_inventory_fingerprints_bind_rules_and_ignore_record_order_and_cancel():
    value = input_package()
    first = analyze(value)
    value.objects.reverse()
    value.evidence.reverse()
    value.topology.reverse()
    assert analyze(value).inventory_fingerprint == first.inventory_fingerprint
    assert (
        analyze(value, rules(version="test/2")).inventory_fingerprint
        != first.inventory_fingerprint
    )
    with pytest.raises(SceneError) as exc:
        analyze(value, cancelled=lambda: True)
    assert exc.value.code == "CANCELLED"


def test_legacy_mapping_preserves_severity_and_original_rule():
    from cad2gis.scene.models import IssueRecord

    value = input_package()
    value.issues.append(
        IssueRecord(
            fw_uuid=UUID(int=70),
            rule_id="LEGACY_CAP",
            severity="ERROR",
            object_uuids=[uid(2)],
            blocks_publication=True,
            message_key="legacy.capacity",
            native_detail={"original": True},
        )
    )
    result = analyze(value, rules(legacy_issue_map={"LEGACY_CAP": "CAPACITY_OVERLOAD"}))
    issue = next(x for x in result.issues if x.fw_uuid == uid(70))
    assert issue.rule_id == "CAPACITY_OVERLOAD" and issue.source_rule_id == "LEGACY_CAP"
    assert issue.blocks_publication and issue.native_detail == {"original": True}


def test_forged_network_confirmation_summary_is_not_authoritative():
    from cad2gis.topology.issues import analyze_network_issues

    value = input_package()
    value.topology[-1].state = "CANDIDATE"
    network = build_network_snapshot(
        value,
        AssemblyRules(
            version="test",
            connection_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
            root_uuids=[uid(1)],
        ),
    )
    network.confirmed_relation_uuids.append(uid(40))
    with pytest.raises(SceneError) as exc:
        analyze_network_issues(network, rules())
    assert exc.value.details["reason"] == "NETWORK_DERIVATION_MISMATCH"


def test_spatial_budget_includes_zone_root_queries():
    value = input_package()
    roots = [uid(1)]
    for key in range(1000, 1015):
        value.objects.append(
            EngineeringObject(
                fw_uuid=uid(key),
                object_type="SITE",
                state="DERIVED",
                geometry=Geometry(type="Point", coordinates=[0, 0]),
            )
        )
        roots.append(uid(key))
    with pytest.raises(SceneError) as exc:
        analyze(value, rules(root_uuids=roots, max_spatial_pairs=5))
    assert exc.value.details["reason"] == "NETWORK_SPATIAL_LIMIT"


def test_partial_ledger_can_prove_overload_but_never_total_or_free_resources():
    value = input_package(capacity=3)
    box = next(x for x in value.objects if x.fw_uuid == uid(2))
    box.properties["allocation_complete"] = False
    next(x for x in value.evidence if x.fw_uuid == uid(52)).normalized_value = False
    row = analyze(value).capacity_checks[0]
    assert row.status == "FAIL" and row.known_demand == 4
    assert row.allocated is None and row.allocatable_quantity is None


def test_zero_allocations_need_a_confirmed_complete_ledger():
    value = input_package()
    value.topology = [x for x in value.topology if x.fw_uuid != uid(40)]
    value.evidence = [x for x in value.evidence if x.fw_uuid != uid(41)]
    next(x for x in value.evidence if x.fw_uuid == uid(52)).confirmed = False
    row = analyze(value).capacity_checks[0]
    assert row.status == "UNVERIFIABLE" and row.allocated is None


def test_invalid_extra_zone_keeps_negative_coverage_unverifiable():
    value = input_package()
    zone = next(x for x in value.objects if x.fw_uuid == uid(5))
    broken = zone.model_copy(update={"fw_uuid": uid(6)}, deep=True)
    broken.geometry.coordinates = [[[0, 0], [2, 1], [0, 1], [2, 0], [0, 0]]]
    value.objects.append(broken)
    next(x for x in value.objects if x.fw_uuid == uid(4)).geometry.coordinates = [9, 9]
    result = analyze(value)
    row = next(x for x in result.zpm_checks if x.object_uuid == uid(4))
    assert row.status == "UNVERIFIABLE"
    assert not any(x.rule_id == "ZPM_UNCOVERED" for x in result.issues)


def test_absent_zone_inventory_is_unknown_instead_of_proven_uncovered():
    value = input_package()
    value.objects = [x for x in value.objects if x.object_type != "ZPM"]
    result = analyze(value)
    assert (
        next(x for x in result.zpm_checks if x.object_uuid == uid(4)).status
        == "UNVERIFIABLE"
    )
    assert not any(x.rule_id == "ZPM_UNCOVERED" for x in result.issues)
