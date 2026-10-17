"""L3 readiness uses actual capacity/service proofs, not a constant refusal."""

import pytest

from cad2gis.scene.models import EvidenceRecord, TopologyRelation, fingerprint
from cad2gis.topology.assembly import AssemblyRules
from cad2gis.topology.preview import NetworkPolicy
from tests.topology.test_issues import input_package, rules, uid
from tests.topology.test_planning_candidates import api, policy


@pytest.mark.parametrize(
    "capacity,confirmed,want",
    [(4, True, "PASS"), (3, True, "FAIL"), (4, False, "UNVERIFIABLE")],
)
def test_l3_capacity_service_gate_distinguishes_proven_valid_overload_and_unknown(
    capacity, confirmed, want
):
    value = input_package(capacity=capacity, demand=4)
    value.topology.append(
        TopologyRelation(
            fw_uuid=uid(42),
            from_uuid=uid(3),
            to_uuid=uid(2),
            relation_type="CABLE_ENDPOINT",
            state="FACT",
            evidence_uuids=[uid(43)],
        )
    )
    value.evidence.append(
        EvidenceRecord(
            fw_uuid=uid(43),
            object_uuid=uid(42),
            source_uuid=uid(10),
            source_entity_id="confirmed-join",
            field_name="connection",
            normalized_value={"from_uuid": str(uid(3)), "to_uuid": str(uid(2))},
            grade="SOURCE_STRUCTURED",
            confirmed=True,
            rule_id="SOURCE_JOIN",
            rule_version="test",
        )
    )
    next(x for x in value.evidence if x.fw_uuid == uid(53)).confirmed = confirmed
    network = NetworkPolicy(
        policy_ref="capacity",
        assembly_rules=AssemblyRules(
            version="test",
            connection_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
            root_uuids=[uid(1)],
        ),
        issue_rules=rules(zpm_enabled=False),
    )
    _, propose = api()
    before = fingerprint(value)
    result = propose(
        value,
        policy(value, l3_network_policy_ref="capacity"),
        {"levels": ["L3"]},
        network_policy=network,
    )
    assert result.l3_evidence_status == want
    assert (
        len(result.l3_capacity_checks) == 1
        and result.l3_capacity_checks[0].status == want
    )
    assert "L3_DESIGN_ORACLE_ADAPTER_REQUIRED" in result.missing_items
    if want == "PASS":
        assert "L3_CAPACITY_AND_SERVICE_EVIDENCE_REQUIRED" not in result.missing_items
    assert result.candidates == [] and fingerprint(value) == before


@pytest.mark.parametrize("root_case", ["disconnected", "policy_disagrees"])
def test_l3_capacity_pass_is_insufficient_without_reachability_to_the_same_root(
    root_case,
):
    value = input_package(capacity=4, demand=4)
    value.topology.append(
        TopologyRelation(
            fw_uuid=uid(42),
            from_uuid=uid(3),
            to_uuid=uid(2),
            relation_type="CABLE_ENDPOINT",
            state="FACT",
            evidence_uuids=[uid(43)],
        )
    )
    value.evidence.append(
        EvidenceRecord(
            fw_uuid=uid(43),
            object_uuid=uid(42),
            source_uuid=uid(10),
            source_entity_id="confirmed-join",
            field_name="connection",
            normalized_value={"from_uuid": str(uid(3)), "to_uuid": str(uid(2))},
            grade="SOURCE_STRUCTURED",
            confirmed=True,
            rule_id="SOURCE_JOIN",
            rule_version="test",
        )
    )
    if root_case == "disconnected":
        value.topology = [x for x in value.topology if x.fw_uuid != uid(20)]
        value.evidence = [x for x in value.evidence if x.fw_uuid != uid(30)]
    network = NetworkPolicy(
        policy_ref="capacity",
        assembly_rules=AssemblyRules(
            version="test",
            connection_types=["CABLE_ENDPOINT", "SERVICE_ALLOCATION"],
            root_uuids=[uid(2) if root_case == "policy_disagrees" else uid(1)],
        ),
        issue_rules=rules(zpm_enabled=False),
    )
    _, propose = api()
    result = propose(
        value,
        policy(value, l3_network_policy_ref="capacity"),
        {"levels": ["L3"]},
        network_policy=network,
    )
    assert result.l3_evidence_status != "PASS"
    assert result.missing_items != ["L3_DESIGN_ORACLE_ADAPTER_REQUIRED"]
