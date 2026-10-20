"""Confirmed connectivity and unapplied L0 suggestions, without spatial guesses."""

from collections import defaultdict
from uuid import UUID, uuid5

from pydantic import Field, model_validator

from cad2gis.commands.models import ValidationSummary, WireModel
from cad2gis.scene.models import (
    EngineeringPackage,
    IssueRecord,
    Revision,
    Text,
    TopologyRelation,
    fingerprint,
)
from cad2gis.scene.service import SceneError, check_cancelled

OPTICAL_TYPES = {"SITE", "BOITE", "IMB", "CABLE"}
CARRIER_TYPES = {"PTECH", "INFRASTRUCTURE"}
STRUCTURED_GRADES = {"SOURCE_STRUCTURED", "SOURCE_STRICT", "HUMAN_CONFIRMED"}
REFERENCE_GRADES = STRUCTURED_GRADES | {"OWN_TEXT"}
ENGINEERING_STATES = {"FACT", "DERIVED", "APPROVED_DRAFT"}


class AssemblyRules(WireModel):
    version: Text
    connection_types: list[Text] = Field(min_length=1)
    carrier_connection_types: list[Text] = Field(
        default_factory=lambda: ["CARRIER_ENDPOINT"]
    )
    root_uuids: list[UUID] = Field(default_factory=list)
    endpoint_fields: list[Text] = Field(
        default_factory=lambda: ["ORIGINE", "EXTREMITE"]
    )

    @model_validator(mode="after")
    def unique_rules(self):
        for values in (
            self.connection_types,
            self.carrier_connection_types,
            self.root_uuids,
            self.endpoint_fields,
        ):
            if len(set(values)) != len(values):
                raise ValueError("duplicate assembly rule entry")
        if set(self.connection_types) & set(self.carrier_connection_types):
            raise ValueError("optical and carrier relation roles must differ")
        return self


class NetworkSnapshot(WireModel):
    package: EngineeringPackage
    assembly_rules: AssemblyRules
    input_fingerprint: Text
    rules_fingerprint: Text
    topology_fingerprint: Text
    confirmed_relation_uuids: list[UUID]
    unverified_relation_uuids: list[UUID]
    proposed_relations: list[TopologyRelation]
    components: list[list[UUID]]
    carrier_components: list[list[UUID]]
    issues: list[IssueRecord]
    missing_items: list[Text]
    validation: ValidationSummary
    object_count: Revision


def _canonical_package(package):
    value = package.to_record()
    for name in (
        "objects",
        "context",
        "planning",
        "topology",
        "carriers",
        "ports",
        "fibres",
        "splices",
        "evidence",
        "issues",
        "reviews",
    ):
        value[name].sort(key=lambda x: x["fw_uuid"])
    value["manifest"]["sources"].sort(key=lambda x: x["source_uuid"])
    value["manifest"]["admin_areas"].sort(key=lambda x: x["fw_uuid"])
    return value


def _components(graph):
    visited = set()
    result = []
    for start in sorted(graph, key=str):
        if start in visited:
            continue
        pending, reached = [start], {start}
        while pending:
            current = pending.pop()
            for neighbor in graph[current]:
                if neighbor not in reached:
                    reached.add(neighbor)
                    pending.append(neighbor)
        visited.update(reached)
        result.append(sorted(reached, key=str))
    return result


def _properties(obj, field):
    candidates = set()
    for container in [
        obj.properties,
        *(
            obj.properties.get(name, {})
            for name in ("native_properties", "formal_properties", "normalized_fields")
        ),
    ]:
        if not isinstance(container, dict):
            continue
        for key, value in container.items():
            if (
                key.upper() == field.upper()
                and isinstance(value, str)
                and value.strip()
            ):
                candidates.add(value.strip())
    return candidates


def _confirmed(relation, anchored_evidence):
    if relation.from_uuid == relation.to_uuid:
        return False
    expected = {"from_uuid": str(relation.from_uuid), "to_uuid": str(relation.to_uuid)}
    support = []
    for item in anchored_evidence:
        if item.grade not in REFERENCE_GRADES:
            continue
        if item.object_uuid != relation.fw_uuid:
            continue
        if isinstance(item.normalized_value, dict) and {"from_uuid", "to_uuid"} <= set(
            item.normalized_value
        ):
            if item.normalized_value != expected:
                return False
            if (
                item.confirmed
                and item.grade in STRUCTURED_GRADES
                and item.fw_uuid in relation.evidence_uuids
            ):
                support.append(item)
    return relation.state in {"FACT", "CONFIRMED"} and bool(support)


def build_network_snapshot(package, rules, *, cancelled=None):
    check_cancelled(cancelled)
    rules = AssemblyRules.model_validate(
        rules.to_record() if isinstance(rules, AssemblyRules) else rules
    )
    package = EngineeringPackage.model_validate(
        package.to_record() if isinstance(package, EngineeringPackage) else package
    )
    if len(package.objects) + len(package.evidence) + len(package.topology) > 100000:
        raise SceneError("INVALID_REQUEST", reason="NETWORK_ASSEMBLY_LIMIT")
    role = getattr(package.manifest, "input_role", "NOT_RECORDED")
    if role not in {
        "PUBLIC_INPUT",
        "PUBLIC_SURVEY",
        "PUBLIC_RESEARCH_INPUT",
        "EXISTING_NETWORK_REVIEW",
        "WORKING_DESIGN",
    }:
        raise SceneError("INVALID_REQUEST", reason="NETWORK_INPUT_ROLE_REQUIRED")
    if role in {"PUBLIC_INPUT", "PUBLIC_SURVEY", "PUBLIC_RESEARCH_INPUT"}:
        from cad2gis.commands.adapters.survey import reject_hidden_assignment
        from cad2gis.commands.real import SnapshotError

        try:
            for obj in package.objects:
                if obj.object_type == "IMB":
                    for container in [
                        obj.properties,
                        *(
                            obj.properties.get(name, {})
                            for name in (
                                "native_properties",
                                "formal_properties",
                                "normalized_fields",
                            )
                        ),
                    ]:
                        if isinstance(container, dict):
                            reject_hidden_assignment("IMB", container)
        except SnapshotError as exc:
            raise SceneError("INVALID_REQUEST", reason="PUBLIC_TRUTH_LEAKAGE") from exc
    objects = {x.fw_uuid: x for x in package.objects}
    roots = set(rules.root_uuids)
    if any(
        key not in objects or objects[key].object_type not in {"SITE", "BOITE"}
        for key in roots
    ):
        raise SceneError("INVALID_REQUEST", reason="NETWORK_ROOT_INVALID")
    rule_record = rules.to_record()
    for name in (
        "connection_types",
        "carrier_connection_types",
        "root_uuids",
        "endpoint_fields",
    ):
        rule_record[name].sort()
    rules_digest = fingerprint(rule_record)
    input_digest = fingerprint(_canonical_package(package))
    namespace = package.manifest.project_uuid

    def identity(kind, values):
        return uuid5(
            namespace,
            fingerprint(
                [
                    "network-assembly/1.0",
                    str(package.manifest.scene_uuid),
                    rules_digest,
                    kind,
                    values,
                ]
            ),
        )

    issues = {x.fw_uuid: x for x in package.issues}

    def issue(kind, targets=(), *, field=None, reason=None, support=()):
        targets = sorted(set(targets), key=str)
        key = identity("ISSUE", [kind, [str(x) for x in targets], field, reason])
        issues[key] = IssueRecord(
            fw_uuid=key,
            rule_id=kind,
            severity="WARNING",
            object_uuids=targets,
            blocks_publication=False,
            message_key="topology." + kind.lower(),
            field=field,
            reason=reason,
            evidence_uuids=sorted((x.fw_uuid for x in support), key=str),
            claims=[
                {"evidence_uuid": str(x.fw_uuid), "value": x.normalized_value}
                for x in sorted(support, key=lambda x: str(x.fw_uuid))
            ],
        )

    optical = {
        key: set()
        for key, obj in objects.items()
        if obj.object_type in OPTICAL_TYPES and obj.state in ENGINEERING_STATES
    }
    carrier = {
        key: set()
        for key, obj in objects.items()
        if obj.object_type in CARRIER_TYPES and obj.state in ENGINEERING_STATES
    }
    evidence_by_object = defaultdict(list)
    for item in package.evidence:
        evidence_by_object[item.object_uuid].append(item)
    confirmed, unverified, confirmed_pairs = [], [], set()
    carrier_cables = {x.cable_uuid for x in package.carriers}
    for relation in package.topology:
        check_cancelled(cancelled)
        graph = (
            optical
            if relation.relation_type in rules.connection_types
            else carrier
            if relation.relation_type in rules.carrier_connection_types
            else {}
        )
        if (
            relation.from_uuid in graph
            and relation.to_uuid in graph
            and _confirmed(relation, evidence_by_object[relation.fw_uuid])
        ):
            graph[relation.from_uuid].add(relation.to_uuid)
            graph[relation.to_uuid].add(relation.from_uuid)
            confirmed.append(relation.fw_uuid)
            confirmed_pairs.add(frozenset((relation.from_uuid, relation.to_uuid)))
        else:
            unverified.append(relation.fw_uuid)
            issue(
                "INPUT_EVIDENCE_GAP",
                (relation.from_uuid, relation.to_uuid),
                reason="RELATION_NOT_CONFIRMED",
            )
    devices_by_code = defaultdict(list)
    for obj in package.objects:
        if (
            obj.object_type in {"SITE", "BOITE"}
            and obj.code
            and obj.state in ENGINEERING_STATES
        ):
            devices_by_code[obj.code].append(obj)
    proposed = []
    for obj in sorted(package.objects, key=lambda x: str(x.fw_uuid)):
        check_cancelled(cancelled)
        if obj.fw_uuid in optical and not optical[obj.fw_uuid]:
            issue("ORPHAN_NODE", (obj.fw_uuid,))
        if (
            obj.object_type == "IMB"
            and obj.fw_uuid in optical
            and not optical[obj.fw_uuid]
        ):
            issue("UNCONNECTED_PREMISE", (obj.fw_uuid,))
        if obj.object_type != "CABLE" or obj.fw_uuid not in optical:
            continue
        if obj.fw_uuid not in carrier_cables:
            issue("MISSING_CARRIER_ROUTE", (obj.fw_uuid,))
        for field in rules.endpoint_fields:
            values = _properties(obj, field)
            targets = devices_by_code[next(iter(values))] if len(values) == 1 else []
            if (
                len(targets) == 1
                and frozenset((obj.fw_uuid, targets[0].fw_uuid)) in confirmed_pairs
            ):
                continue
            issue("DANGLING_CABLE_ENDPOINT", (obj.fw_uuid,), field=field)
            if len(targets) != 1:
                issue(
                    "UNRESOLVED_SERVICE_RELATION",
                    (obj.fw_uuid,),
                    field=field,
                    reason="REFERENCE_NOT_UNIQUE",
                )
                continue
            value = next(iter(values))
            applicable = [
                x
                for x in evidence_by_object[obj.fw_uuid]
                if x.field_name.upper() == field.upper() and x.grade in REFERENCE_GRADES
            ]
            if any(
                x.normalized_value is not None and x.normalized_value != value
                for x in applicable
            ):
                issue(
                    "ENDPOINT_EVIDENCE_CONFLICT",
                    (obj.fw_uuid,),
                    field=field,
                    reason="ENDPOINT_CLAIMS_DISAGREE",
                    support=applicable,
                )
                continue
            support = [x for x in applicable if x.normalized_value == value]
            if not support:
                issue(
                    "INPUT_EVIDENCE_GAP",
                    (obj.fw_uuid,),
                    field=field,
                    reason="ENDPOINT_SOURCE_EVIDENCE_MISSING",
                )
                continue
            target = targets[0].fw_uuid
            proposed.append(
                TopologyRelation(
                    fw_uuid=identity("L0", [str(obj.fw_uuid), field, str(target)]),
                    from_uuid=obj.fw_uuid,
                    to_uuid=target,
                    relation_type="CABLE_ENDPOINT",
                    state="CANDIDATE",
                    evidence_uuids=sorted((x.fw_uuid for x in support), key=str),
                    automation_level="L0",
                    endpoint_field=field,
                    source_fingerprint=input_digest,
                    rule_version=rules.version,
                    requires_human_review=True,
                )
            )
    components = _components(optical)
    if roots:
        for group in components:
            if not roots.intersection(group):
                issue("ISOLATED_COMPONENT", group)
    missing = set(package.manifest.missing_items) | {
        "CAPACITY_RULES_NOT_EVALUATED",
        "ZPM_SPATIAL_RULES_NOT_EVALUATED",
        "FIBRE_CONNECTIONS_NOT_REEVALUATED",
        "IMPACT_NOT_EVALUATED",
        "CARRIER_ASSIGNMENTS_NOT_VALIDATED",
    }
    if not roots:
        missing.add("ROOT_NOT_ASSIGNED")
    if any(objects[key].state not in ENGINEERING_STATES for key in roots):
        missing.add("ROOT_NOT_ACTIVE")
    if not package.manifest.crs_confirmed:
        missing.add("CRS_NOT_CONFIRMED")
    ordered_issues = sorted(issues.values(), key=lambda x: str(x.fw_uuid))
    blockers = sum(x.blocks_publication for x in ordered_issues)
    body = {
        "object_count": len(package.objects),
        "input_fingerprint": input_digest,
        "rules_fingerprint": rules_digest,
        "confirmed_relation_uuids": sorted(confirmed, key=str),
        "unverified_relation_uuids": sorted(unverified, key=str),
        "proposed_relations": sorted(proposed, key=lambda x: str(x.fw_uuid)),
        "components": components,
        "carrier_components": _components(carrier),
        "issues": ordered_issues,
        "missing_items": sorted(missing),
        "validation": ValidationSummary(
            status="FAIL" if blockers else "UNVERIFIABLE",
            blocking_count=blockers,
            issue_uuids=[x.fw_uuid for x in ordered_issues],
        ),
    }
    record = {
        key: [
            x.to_record()
            if hasattr(x, "to_record")
            else str(x)
            if isinstance(x, UUID)
            else [str(y) for y in x]
            if isinstance(x, list)
            else x
            for x in value
        ]
        if isinstance(value, list)
        else value.to_record()
        if hasattr(value, "to_record")
        else value
        for key, value in body.items()
    }
    check_cancelled(cancelled)
    return NetworkSnapshot(
        package=package,
        assembly_rules=AssemblyRules.model_validate(rule_record),
        topology_fingerprint=fingerprint(record),
        **body,
    )
