"""Read-only what-if impact; proposed edits cannot grant evidence authority."""

from collections import defaultdict

from cad2gis.commands.models import ValidationSummary
from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError, check_cancelled

from .assembly import ENGINEERING_STATES, _canonical_package, build_network_snapshot
from .capacity import field_claim
from .impact_models import (
    CandidateInvalidation,
    CapacityImpact,
    DemandImpact,
    ImpactReport,
)
from .issues import analyze_network_issues
from .preview import NetworkPolicy
from .tracing import trace_snapshot


def _table(rows):
    return {x.fw_uuid: x for x in rows}


def _changes(before, after):
    return (
        set(after) - set(before),
        set(before) - set(after),
        {key for key in before.keys() & after.keys() if before[key] != after[key]},
    )


def _fields(before, after):
    result = set()
    if isinstance(before, dict) and isinstance(after, dict):
        for key in before.keys() | after.keys():
            if before.get(key) != after.get(key):
                result.add(key.casefold())
                result.update(_fields(before.get(key), after.get(key)))
    return result


def _admit(before, after):
    first, second = before.package.manifest, after.package.manifest
    if (
        first.project_uuid,
        first.scene_uuid,
        first.sample_kind,
        first.project_crs,
        first.crs_confirmed,
    ) != (
        second.project_uuid,
        second.scene_uuid,
        second.sample_kind,
        second.project_crs,
        second.crs_confirmed,
    ):
        raise SceneError("CONTEXT_MISMATCH")
    if (
        after.package.revision != before.package.revision
        or second.versions != first.versions
    ):
        raise SceneError("VERSION_CONFLICT", reason="IMPACT_BASE_VERSION_CHANGED")
    if (
        getattr(second, "input_role", None) != "WORKING_DESIGN"
        or getattr(second, "package_scope", None) != "IMPACT_WORKING_COPY"
        or second.frozen
    ):
        raise SceneError("INVALID_REQUEST", reason="IMPACT_WORKING_COPY_REQUIRED")
    if (
        sorted(first.sources, key=lambda x: str(x.source_uuid))
        != sorted(second.sources, key=lambda x: str(x.source_uuid))
        or before.source_binding != after.source_binding
    ):
        raise SceneError("VERSION_CONFLICT", reason="IMPACT_SOURCE_CHANGED")
    if (
        before.package.reviews != after.package.reviews
        or before.package.receipt_uuids != after.package.receipt_uuids
        or sorted(before.package.issues, key=lambda x: str(x.fw_uuid))
        != sorted(after.package.issues, key=lambda x: str(x.fw_uuid))
    ):
        raise SceneError(
            "INVALID_REQUEST", reason="IMPACT_CANNOT_EDIT_REVIEW_OR_VALIDATION"
        )
    old, new = _table(before.package.objects), _table(after.package.objects)
    if any(
        old[key].source_identity != new[key].source_identity
        for key in old.keys() & new.keys()
    ):
        raise SceneError("INVALID_REQUEST", reason="IMPACT_IDENTITY_CHANGED")
    protected = {
        "raw_fields",
        "native_properties",
        "native_record",
        "source_handle",
        "source_row_key",
        "source_cells",
        "source_geometry",
    }
    if any(
        old[key].properties.get(field) != new[key].properties.get(field)
        for key in old.keys() & new.keys()
        for field in protected
    ):
        raise SceneError("INVALID_REQUEST", reason="IMPACT_RAW_SOURCE_CHANGED")


def _assessed_copy(
    before,
    after,
    policy,
    changed_objects,
    changed_relations,
    added_objects,
    added_relations,
):
    assessed = after.model_copy(deep=True)
    old_objects, new_objects = (
        _table(before.package.objects),
        _table(assessed.package.objects),
    )
    old_relations, new_relations = (
        _table(before.package.topology),
        _table(assessed.package.topology),
    )
    fields = {
        key: _fields(old_objects[key].to_record(), new_objects[key].to_record())
        for key in changed_objects
    }
    relation_fields = {
        key: _fields(old_relations[key].to_record(), new_relations[key].to_record())
        for key in changed_relations
        if key in old_relations and key in new_relations
    }
    complete_fields = defaultdict(set)
    old_evidence = _table(before.package.evidence)
    new_evidence = _table(after.package.evidence)
    evidence_changes = set().union(*_changes(old_evidence, new_evidence))
    changed_claim_fields = {
        (row.object_uuid, row.field_name.casefold())
        for key in evidence_changes
        for row in (old_evidence.get(key), new_evidence.get(key))
        if row is not None
    }
    material_endpoints = {
        key
        for key, changed in fields.items()
        if changed & {"state", "object_type", "source_identity", "derived_from_uuid"}
    }
    changed_connection_anchors = {
        row.object_uuid
        for key in evidence_changes
        for row in (old_evidence.get(key), new_evidence.get(key))
        if row is not None and row.field_name != "flow_direction"
    }
    changed_connection_anchors.update(
        row.fw_uuid
        for row in [*before.package.topology, *after.package.topology]
        if {row.from_uuid, row.to_uuid} & material_endpoints
    )
    for rule in policy.issue_rules.capacity_rules:
        for relation in [*before.package.topology, *after.package.topology]:
            if relation.relation_type not in rule.allocation_relation_types:
                continue
            resource, consumer = (
                (relation.to_uuid, relation.from_uuid)
                if rule.resource_end == "to"
                else (relation.from_uuid, relation.to_uuid)
            )
            demand_changed = (
                bool(
                    fields.get(consumer, set())
                    & {
                        rule.demand_field.casefold(),
                        rule.demand_unit_field.casefold(),
                        "state",
                    }
                )
                or consumer in added_objects
                or consumer not in new_objects
            )
            if (
                relation.fw_uuid in changed_relations | added_relations
                or relation.fw_uuid not in new_relations
                or relation.fw_uuid in changed_connection_anchors
                or demand_changed
            ):
                complete_fields[resource].add(rule.allocation_complete_field.casefold())
    stale = set(old_evidence) - {x.fw_uuid for x in assessed.package.evidence}
    for item in assessed.package.evidence:
        anchor, field = item.object_uuid, item.field_name.casefold()
        field_changes = fields.get(anchor, set())
        relation_changes = relation_fields.get(anchor, set())
        untrusted = (
            item.fw_uuid not in old_evidence
            or item != old_evidence[item.fw_uuid]
            or anchor in added_objects | added_relations
            or field in field_changes
            or (anchor, field) in changed_claim_fields
            or anchor in changed_connection_anchors
            or bool(
                field_changes
                & {"state", "object_type", "source_identity", "derived_from_uuid"}
            )
            or field in relation_changes
            or bool(
                relation_changes & {"from_uuid", "to_uuid", "relation_type", "state"}
            )
            or field in complete_fields[anchor]
        )
        if untrusted:
            stale.add(item.fw_uuid)
            item.confirmed = False
    for key in added_objects:
        new_objects[key].state = "CANDIDATE"
    for key in changed_objects:
        if (
            old_objects[key].state not in ENGINEERING_STATES
            and new_objects[key].state in ENGINEERING_STATES
        ):
            new_objects[key].state = old_objects[key].state
    for key in added_relations:
        new_relations[key].state = "CANDIDATE"
    assessed.native_topology = None
    assessed.package.manifest.missing_items = sorted(
        set(assessed.package.manifest.missing_items) | {"PROPOSED_EDITS_NOT_APPROVED"}
    )
    return assessed, stale


def preview_network_impact(
    before, after, policy, *, cancelled=None, max_seeds=16, max_trace_nodes=1000
):
    check_cancelled(cancelled)
    if (
        type(max_seeds) is not int
        or not 1 <= max_seeds <= 100
        or type(max_trace_nodes) is not int
        or not 1 <= max_trace_nodes <= 100000
    ):
        raise SceneError("INVALID_REQUEST", reason="IMPACT_LIMIT_INVALID")
    before = ReadSnapshot.model_validate(
        before.to_record() if isinstance(before, ReadSnapshot) else before
    )
    after = ReadSnapshot.model_validate(
        after.to_record() if isinstance(after, ReadSnapshot) else after
    )
    policy = NetworkPolicy.model_validate(
        policy.to_record() if isinstance(policy, NetworkPolicy) else policy
    )
    _admit(before, after)
    old_objects, new_objects = (
        _table(before.package.objects),
        _table(after.package.objects),
    )
    old_relations, new_relations = (
        _table(before.package.topology),
        _table(after.package.topology),
    )
    added_objects, removed_objects, changed_objects = _changes(old_objects, new_objects)
    added_relations, removed_relations, changed_relations = _changes(
        old_relations, new_relations
    )
    assessed, stale = _assessed_copy(
        before,
        after,
        policy,
        changed_objects,
        changed_relations | removed_relations,
        added_objects,
        added_relations,
    )
    before_network = build_network_snapshot(
        before.package, policy.assembly_rules, cancelled=cancelled
    )
    before_inventory = analyze_network_issues(
        before_network, policy.issue_rules, cancelled=cancelled
    )
    missing = {
        "FIBRE_PORT_PATH_IMPACT_NOT_EVALUATED",
        "BOQ_BOM_IMPACT_NOT_EVALUATED",
        "SRLG_IMPACT_NOT_EVALUATED",
        "G3_TRANSACTION_NOT_EXECUTED",
    }
    after_policy = policy.model_copy(deep=True)
    for record in (after_policy.assembly_rules, after_policy.issue_rules):
        if set(record.root_uuids) - new_objects.keys():
            missing.add("ROOT_REMOVED_IN_SCENARIO")
        record.root_uuids = [key for key in record.root_uuids if key in new_objects]
    after_network = build_network_snapshot(
        assessed.package, after_policy.assembly_rules, cancelled=cancelled
    )
    after_inventory = analyze_network_issues(
        after_network, after_policy.issue_rules, cancelled=cancelled
    )
    seeds = added_objects | removed_objects | changed_objects
    old_evidence, new_evidence = (
        _table(before.package.evidence),
        _table(after.package.evidence),
    )
    evidence_changes = set().union(*_changes(old_evidence, new_evidence))
    changed_anchors = {
        row.object_uuid
        for key in evidence_changes
        for row in (old_evidence.get(key), new_evidence.get(key))
        if row is not None
    }
    seeds.update(
        key for key in changed_anchors if key in old_objects or key in new_objects
    )
    for relation in [*before.package.topology, *after.package.topology]:
        if (
            relation.fw_uuid in changed_anchors
            or set(relation.evidence_uuids) & evidence_changes
        ):
            seeds.update((relation.from_uuid, relation.to_uuid))
    for key in added_relations | removed_relations | changed_relations:
        for row in (old_relations.get(key), new_relations.get(key)):
            if row is not None:
                seeds.update((row.from_uuid, row.to_uuid))
    truncated = len(seeds) > max_seeds
    selected_seeds = sorted(seeds, key=str)[:max_seeds]

    def downstream(snapshot, network):
        nonlocal truncated
        objects = _table(snapshot.package.objects)
        users = set()
        for key in selected_seeds:
            check_cancelled(cancelled)
            if key not in objects or objects[key].state not in ENGINEERING_STATES:
                continue
            result = trace_snapshot(
                snapshot,
                network,
                {
                    "start_uuid": key,
                    "level": "NETWORK",
                    "direction": "DOWNSTREAM",
                    "max_nodes": max_trace_nodes,
                },
                cancelled=cancelled,
            )
            truncated |= result.truncated
            users.update(
                key
                for key in result.object_uuids
                if objects[key].object_type in policy.issue_rules.premise_types
            )
            if result.status != "PASS":
                missing.add("DOWNSTREAM_IMPACT_PARTIAL")
        return users

    before_users, after_users = (
        downstream(before, before_network),
        downstream(assessed, after_network),
    )
    demands = []
    for rule in sorted(policy.issue_rules.capacity_rules, key=lambda x: x.rule_id):
        gaps = set()

        def known(snapshot, users, rule=rule, gaps=gaps):
            if not policy.issue_rules.confirmed:
                gaps.add("RULE_NOT_CONFIRMED")
                return 0
            objects = _table(snapshot.package.objects)
            evidence = defaultdict(list)
            for item in snapshot.package.evidence:
                evidence[item.object_uuid].append(item)
            total = 0
            for key in sorted(users, key=str):
                check_cancelled(cancelled)
                if objects[key].object_type not in rule.consumer_types:
                    continue
                quantity, _, reason = field_claim(
                    objects[key], rule.demand_field, evidence[key]
                )
                unit, _, unit_reason = field_claim(
                    objects[key], rule.demand_unit_field, evidence[key]
                )
                if (
                    reason
                    or unit_reason
                    or type(quantity) is not int
                    or quantity < 0
                    or unit != rule.unit
                ):
                    gaps.add("DEMAND_NOT_CONFIRMED")
                else:
                    total += quantity
            return total

        first, last = known(before, before_users), known(assessed, after_users)
        if truncated or "DOWNSTREAM_IMPACT_PARTIAL" in missing:
            gaps.add("DOWNSTREAM_IMPACT_PARTIAL")
        demands.append(
            DemandImpact(
                rule_id=rule.rule_id,
                unit=rule.unit,
                before_known_demand=first,
                after_known_demand=last,
                missing_items=sorted(gaps),
            )
        )
    old_capacity = {
        (x.rule_id, x.resource_uuid): x for x in before_inventory.capacity_checks
    }
    new_capacity = {
        (x.rule_id, x.resource_uuid): x for x in after_inventory.capacity_checks
    }
    capacities = [
        CapacityImpact(
            rule_id=key[0],
            resource_uuid=key[1],
            before=old_capacity.get(key),
            after=new_capacity.get(key),
        )
        for key in sorted(
            old_capacity.keys() | new_capacity.keys(), key=lambda x: (x[0], str(x[1]))
        )
        if old_capacity.get(key) != new_capacity.get(key)
    ]
    old_zones = {
        x.object_uuid: x
        for x in before_inventory.zpm_checks
        if x.kind == "PREMISE_COVERAGE"
    }
    new_zones = {
        x.object_uuid: x
        for x in after_inventory.zpm_checks
        if x.kind == "PREMISE_COVERAGE"
    }
    spatial = {
        key
        for key in old_zones.keys() | new_zones.keys()
        if old_zones.get(key) != new_zones.get(key)
    }
    # The required what-if role/scope labels are not physical design edits.
    semantic_after = _canonical_package(after.package)
    for name in ("input_role", "package_scope", "frozen"):
        if name in before.package.manifest.to_record():
            semantic_after["manifest"][name] = before.package.manifest.to_record()[name]
        else:
            semantic_after["manifest"].pop(name, None)
    changed_input = fingerprint(_canonical_package(before.package)) != fingerprint(
        semantic_after
    )
    invalidations = (
        [
            CandidateInvalidation(
                candidate_uuid=x.fw_uuid, status="STALE", reason="INPUT_CHANGED"
            )
            for x in before_network.proposed_relations
        ]
        if changed_input
        else []
    )
    existing = {
        x.candidate_uuid for x in (before.rich_candidates or before.candidates or [])
    } | {x.fw_uuid for x in before.package.planning}
    if changed_input:
        invalidations.extend(
            CandidateInvalidation(
                candidate_uuid=key,
                status="UNVERIFIABLE",
                reason="CANDIDATE_BINDING_NOT_RECORDED",
            )
            for key in sorted(existing, key=str)
        )
    unassessed = [
        name
        for name in ("context", "planning", "carriers", "ports", "fibres", "splices")
        if sorted(getattr(before.package, name), key=lambda x: str(x.fw_uuid))
        != sorted(getattr(after.package, name), key=lambda x: str(x.fw_uuid))
    ]
    if unassessed:
        missing.add("TYPED_RESOURCE_IMPACT_NOT_EVALUATED")
    if truncated:
        missing.add("IMPACT_LIMIT_REACHED")
    blockers = sorted(
        {
            x.fw_uuid
            for x in [*before_inventory.issues, *after_inventory.issues]
            if x.blocks_publication
        },
        key=str,
    )
    body = {
        "before_fingerprint": fingerprint(_canonical_package(before.package)),
        "after_input_fingerprint": fingerprint(_canonical_package(after.package)),
        "assessed_after_fingerprint": fingerprint(_canonical_package(assessed.package)),
        "policy_fingerprint": fingerprint(policy.canonical_record()),
        "after_scope": "PROPOSED_SCENARIO",
        "added_object_uuids": [str(x) for x in sorted(added_objects, key=str)],
        "removed_object_uuids": [str(x) for x in sorted(removed_objects, key=str)],
        "changed_object_uuids": [str(x) for x in sorted(changed_objects, key=str)],
        "added_relation_uuids": [str(x) for x in sorted(added_relations, key=str)],
        "removed_relation_uuids": [str(x) for x in sorted(removed_relations, key=str)],
        "changed_relation_uuids": [str(x) for x in sorted(changed_relations, key=str)],
        "stale_evidence_uuids": [str(x) for x in sorted(stale, key=str)],
        "before_downstream_premise_uuids": [
            str(x) for x in sorted(before_users, key=str)
        ],
        "after_downstream_premise_uuids": [
            str(x) for x in sorted(after_users, key=str)
        ],
        "spatial_premise_uuids": [str(x) for x in sorted(spatial, key=str)],
        "capacity_changes": [x.to_record() for x in capacities],
        "demand_impacts": [x.to_record() for x in demands],
        "candidate_invalidations": [
            x.to_record()
            for x in sorted(invalidations, key=lambda x: str(x.candidate_uuid))
        ],
        "unassessed_tables": unassessed,
        "truncated": truncated,
        "missing_items": sorted(missing),
        "validation": ValidationSummary(
            status="FAIL" if blockers else "UNVERIFIABLE",
            blocking_count=len(blockers),
            issue_uuids=blockers,
        ).to_record(),
    }
    check_cancelled(cancelled)
    return ImpactReport(impact_fingerprint=fingerprint(body), **body)
