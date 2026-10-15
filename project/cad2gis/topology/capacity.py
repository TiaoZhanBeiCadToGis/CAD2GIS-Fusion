"""Aggregate demand checks with explicit units, proof and ledger completeness."""

from collections import defaultdict

from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import check_cancelled

from .assembly import ENGINEERING_STATES, REFERENCE_GRADES, STRUCTURED_GRADES
from .issue_models import CapacityCheck

ACTIVE_STATES = ENGINEERING_STATES


def field_claim(obj, field, evidence):
    values = {}
    for container in (
        obj.properties,
        *(
            obj.properties.get(x, {})
            for x in ("native_properties", "formal_properties", "normalized_fields")
        ),
    ):
        if isinstance(container, dict):
            for name, value in container.items():
                if name.casefold() == field.casefold() and value is not None:
                    values[fingerprint({"value": value})] = value
    relevant = [
        x
        for x in evidence
        if x.field_name.casefold() == field.casefold()
        and x.grade in REFERENCE_GRADES
        and x.normalized_value is not None
    ]
    if len(values) != 1:
        return None, relevant, "FIELD_MISSING_OR_CONFLICTING:" + field
    value = next(iter(values.values()))
    if any(
        type(x.normalized_value) is not type(value) or x.normalized_value != value
        for x in relevant
    ):
        return None, relevant, "FIELD_EVIDENCE_CONFLICT:" + field
    support = [x for x in relevant if x.confirmed and x.grade in STRUCTURED_GRADES]
    if not support:
        return None, relevant, "FIELD_NOT_CONFIRMED:" + field
    return value, relevant, None


def capacity_checks(network, rules, issue, *, cancelled=None):
    package = network.package
    objects = {x.fw_uuid: x for x in package.objects}
    evidence = defaultdict(list)
    for row in package.evidence:
        evidence[row.object_uuid].append(row)
    confirmed = set(network.confirmed_relation_uuids)
    checks = []
    for rule in sorted(rules.capacity_rules, key=lambda x: x.rule_id):
        relations = defaultdict(list)
        owners = defaultdict(set)
        for relation in package.topology:
            check_cancelled(cancelled)
            if relation.relation_type not in rule.allocation_relation_types:
                continue
            resource_id, consumer_id = (
                (relation.to_uuid, relation.from_uuid)
                if rule.resource_end == "to"
                else (relation.from_uuid, relation.to_uuid)
            )
            if (
                objects[resource_id].object_type not in rule.resource_types
                or objects[consumer_id].object_type not in rule.consumer_types
            ):
                continue
            relations[resource_id].append((consumer_id, relation))
            # Even competing unconfirmed source claims keep ownership unresolved.
            if relation.state in {"FACT", "CONFIRMED", "DERIVED"}:
                owners[consumer_id].add(resource_id)
        for resource in sorted(package.objects, key=lambda x: str(x.fw_uuid)):
            check_cancelled(cancelled)
            if resource.object_type not in rule.resource_types:
                continue
            missing, support, relation_ids = set(), {}, set()
            if not rules.confirmed:
                missing.add("RULE_NOT_CONFIRMED")
            if resource.state not in ACTIVE_STATES:
                missing.add("RESOURCE_NOT_ACTIVE")

            def claim(obj, field, support=support, missing=missing):
                value, rows, reason = field_claim(obj, field, evidence[obj.fw_uuid])
                support.update((x.fw_uuid, x) for x in rows)
                if reason:
                    missing.add(reason)
                return value

            capacity = claim(resource, rule.capacity_field)
            if type(capacity) is not int or capacity < 0:
                capacity = None
                missing.add("CAPACITY_UNKNOWN")
            unit = claim(resource, rule.capacity_unit_field)
            if unit != rule.unit:
                missing.add("CAPACITY_UNIT_MISMATCH")
                capacity = None
            complete = claim(resource, rule.allocation_complete_field)
            if complete is not True:
                missing.add("ALLOCATION_LEDGER_INCOMPLETE")
            known_demand, consumers = 0, set()
            for consumer_id, relation in relations[resource.fw_uuid]:
                relation_ids.add(relation.fw_uuid)
                support.update((x.fw_uuid, x) for x in evidence[relation.fw_uuid])
                if relation.fw_uuid not in confirmed:
                    missing.add("ALLOCATION_NOT_CONFIRMED")
                    continue
                if len(owners[consumer_id]) != 1:
                    missing.add("ALLOCATION_OWNER_CONFLICT")
                    continue
                if consumer_id in consumers:
                    continue
                consumers.add(consumer_id)
                consumer = objects[consumer_id]
                demand = claim(consumer, rule.demand_field)
                demand_unit = claim(consumer, rule.demand_unit_field)
                if consumer.state not in ACTIVE_STATES:
                    missing.add("CONSUMER_NOT_ACTIVE")
                    continue
                if demand_unit != rule.unit:
                    missing.add("DEMAND_UNIT_MISMATCH")
                    continue
                if type(demand) is not int or demand < 0:
                    missing.add("DEMAND_UNKNOWN")
                    continue
                known_demand += demand
            overload = (
                rules.confirmed
                and resource.state in ACTIVE_STATES
                and capacity is not None
                and known_demand > capacity
            )
            status = "FAIL" if overload else "UNVERIFIABLE" if missing else "PASS"
            if overload:
                issue(
                    "CAPACITY_OVERLOAD",
                    [resource.fw_uuid, *consumers],
                    blocking=True,
                    evidence=support,
                    detail={
                        "capacity_rule_id": rule.rule_id,
                        "unit": rule.unit,
                        "capacity": capacity,
                        "known_demand": known_demand,
                    },
                )
            elif missing:
                issue(
                    "INPUT_EVIDENCE_GAP",
                    [resource.fw_uuid],
                    evidence=support,
                    detail={
                        "capacity_rule_id": rule.rule_id,
                        "missing_items": sorted(missing),
                    },
                )
            checks.append(
                CapacityCheck(
                    rule_id=rule.rule_id,
                    resource_uuid=resource.fw_uuid,
                    unit=rule.unit,
                    status=status,
                    capacity=capacity,
                    allocated=known_demand if not missing else None,
                    known_demand=known_demand,
                    consumer_count=len(consumers),
                    evidence_uuids=sorted(support, key=str),
                    relation_uuids=sorted(relation_ids, key=str),
                    missing_items=sorted(missing),
                )
            )
    return checks
