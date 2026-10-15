"""Unified, source-bound issue inventory over a verified network snapshot."""

from uuid import uuid5

from cad2gis.commands.models import ValidationSummary
from cad2gis.scene.models import IssueRecord, fingerprint
from cad2gis.scene.service import SceneError, check_cancelled

from .assembly import NetworkSnapshot, build_network_snapshot
from .capacity import capacity_checks
from .issue_models import CapacityRule, IssueInventory, NetworkIssueRules
from .zones import zpm_checks

__all__ = [
    "CapacityRule",
    "IssueInventory",
    "NetworkIssueRules",
    "analyze_network_issues",
]


def analyze_network_issues(network, rules, *, cancelled=None):
    check_cancelled(cancelled)
    network = NetworkSnapshot.model_validate(
        network.to_record() if isinstance(network, NetworkSnapshot) else network
    )
    rules = NetworkIssueRules.model_validate(
        rules.to_record() if isinstance(rules, NetworkIssueRules) else rules
    )
    canonical = build_network_snapshot(
        network.package, network.assembly_rules, cancelled=cancelled
    )
    if canonical != network:
        raise SceneError("INVALID_REQUEST", reason="NETWORK_DERIVATION_MISMATCH")
    rules_digest = fingerprint(rules.canonical_record())
    issues = {}
    for item in network.issues:
        record = item.model_copy(deep=True)
        if item.rule_id in rules.legacy_issue_map:
            record.rule_id = rules.legacy_issue_map[item.rule_id]
            record.source_rule_id = item.rule_id
        issues[record.fw_uuid] = record

    def issue(kind, targets, *, blocking=False, evidence=(), detail=None):
        targets = sorted(set(targets), key=str)
        key = uuid5(
            network.package.manifest.project_uuid,
            fingerprint(
                [
                    "network-issues/1.0",
                    str(network.package.manifest.scene_uuid),
                    rules_digest,
                    kind,
                    [str(x) for x in targets],
                    detail,
                ]
            ),
        )
        issues[key] = IssueRecord(
            fw_uuid=key,
            rule_id=kind,
            severity="BLOCKER" if blocking else "WARNING",
            object_uuids=targets,
            evidence_uuids=sorted(evidence, key=str),
            blocks_publication=blocking,
            message_key="topology." + kind.lower(),
            rule_version=rules.version,
            diagnostic_detail=detail,
        )

    capacities = capacity_checks(network, rules, issue, cancelled=cancelled)
    zones, zone_missing = (
        zpm_checks(network, rules, issue, cancelled=cancelled)
        if rules.zpm_enabled
        else ([], {"ZPM_RULE_NOT_CONFIGURED"})
    )
    missing = set(network.missing_items) | zone_missing
    if capacities and all(x.status != "UNVERIFIABLE" for x in capacities):
        missing.discard("CAPACITY_RULES_NOT_EVALUATED")
    if zones and not zone_missing and all(x.status != "UNVERIFIABLE" for x in zones):
        missing.discard("ZPM_SPATIAL_RULES_NOT_EVALUATED")
    ordered = sorted(issues.values(), key=lambda x: str(x.fw_uuid))
    blockers = sum(x.blocks_publication for x in ordered)
    body = {
        "network_fingerprint": network.topology_fingerprint,
        "rules_fingerprint": rules_digest,
        "issues": [x.to_record() for x in ordered],
        "capacity_checks": [x.to_record() for x in capacities],
        "zpm_checks": [
            x.to_record()
            for x in sorted(zones, key=lambda x: (str(x.object_uuid), x.kind))
        ],
        "missing_items": sorted(missing),
        "validation": ValidationSummary(
            status="FAIL" if blockers else "UNVERIFIABLE",
            blocking_count=blockers,
            issue_uuids=[x.fw_uuid for x in ordered],
        ).to_record(),
    }
    check_cancelled(cancelled)
    return IssueInventory(inventory_fingerprint=fingerprint(body), **body)
