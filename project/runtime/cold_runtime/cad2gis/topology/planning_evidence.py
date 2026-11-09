"""Data-dependent L3 capacity/service/root preflight, not a design optimizer."""

from cad2gis.scene.models import fingerprint
from cad2gis.topology.assembly import ENGINEERING_STATES, build_network_snapshot
from cad2gis.topology.issues import analyze_network_issues
from cad2gis.topology.preview import NetworkPolicy


def evaluate_l3(result, package, planning_policy, network_policy, *, cancelled=None):
    result.missing_items.append("L3_DESIGN_ORACLE_ADAPTER_REQUIRED")
    if (
        network_policy is None
        or planning_policy.l3_network_policy_ref != network_policy.policy_ref
    ):
        result.missing_items.extend(
            [
                "PROJECT_L3_NETWORK_POLICY_REQUIRED",
                "L3_CAPACITY_AND_SERVICE_EVIDENCE_REQUIRED",
            ]
        )
        return
    policy = NetworkPolicy.model_validate(network_policy.to_record())
    result.l3_policy_digest = fingerprint(policy.canonical_record())
    if not policy.issue_rules.confirmed or not policy.issue_rules.capacity_rules:
        result.missing_items.extend(
            [
                "PROJECT_L3_CAPACITY_RULES_REQUIRED",
                "L3_CAPACITY_AND_SERVICE_EVIDENCE_REQUIRED",
            ]
        )
        return
    network = build_network_snapshot(
        package, policy.assembly_rules, cancelled=cancelled
    )
    inventory = analyze_network_issues(network, policy.issue_rules, cancelled=cancelled)
    result.l3_capacity_checks = inventory.capacity_checks
    result.l3_issue_records = inventory.issues
    result.l3_network_fingerprint = network.topology_fingerprint
    known = {
        x.fw_uuid
        for x in package.objects
        if x.state in ENGINEERING_STATES and x.object_type in {"SITE", "BOITE"}
    }
    roots = policy.issue_rules.root_uuids
    root_ready = (
        bool(roots)
        and set(roots) <= known
        and set(roots) == set(policy.assembly_rules.root_uuids)
    )
    root_reachable = root_ready and all(
        set(component) & set(roots) for component in network.components
    )
    capacity_statuses = {row.status for row in inventory.capacity_checks}
    service_gaps = [
        row
        for row in inventory.issues
        if row.rule_id in {"UNCONNECTED_PREMISE", "UNRESOLVED_SERVICE_RELATION"}
    ]
    if "FAIL" in capacity_statuses or (root_ready and not root_reachable):
        result.l3_evidence_status = "FAIL"
        result.missing_items.append("L3_CAPACITY_OR_SERVICE_CONSTRAINT_FAILED")
    elif capacity_statuses == {"PASS"} and root_reachable and not service_gaps:
        result.l3_evidence_status = "PASS"
    else:
        result.l3_evidence_status = "UNVERIFIABLE"
        result.missing_items.append("L3_CAPACITY_AND_SERVICE_EVIDENCE_REQUIRED")
    if not root_ready:
        result.missing_items.append("L3_CONFIRMED_ROOT_REQUIRED")
    elif not root_reachable:
        result.missing_items.append("L3_SERVICE_ROOT_UNREACHABLE")
