"""Four-level read-only tracing over source-bound identities and confirmed links."""

from collections import defaultdict, deque

from cad2gis.commands.real import ReadSnapshot, SnapshotError
from cad2gis.commands.v1_1 import FibreTraceData
from cad2gis.scene.models import fingerprint
from cad2gis.scene.service import SceneError, check_cancelled

from .assembly import (
    ENGINEERING_STATES,
    REFERENCE_GRADES,
    STRUCTURED_GRADES,
    NetworkSnapshot,
    _canonical_package,
    build_network_snapshot,
)
from .evidence_trace import trace_evidence
from .trace_models import TraceOptions, TraceReport, TraceStop


def flow_direction(relation, evidence):
    declared = getattr(relation, "flow_direction", None)
    if declared not in {"FROM_TO", "TO_FROM"}:
        return None
    claims = [
        x
        for x in evidence
        if x.object_uuid == relation.fw_uuid
        and x.field_name == "flow_direction"
        and x.grade in REFERENCE_GRADES
        and x.normalized_value is not None
    ]
    if any(x.normalized_value != declared for x in claims):
        return None
    support = [
        x
        for x in claims
        if x.fw_uuid in relation.evidence_uuids
        and x.confirmed
        and x.grade in STRUCTURED_GRADES
    ]
    if not support:
        return None
    return (
        (relation.from_uuid, relation.to_uuid)
        if declared == "FROM_TO"
        else (relation.to_uuid, relation.from_uuid)
    )


def trace_snapshot(snapshot, network, options, *, cancelled=None):
    check_cancelled(cancelled)
    options = TraceOptions.model_validate(
        options.to_record() if isinstance(options, TraceOptions) else options
    )
    snapshot = ReadSnapshot.model_validate(
        snapshot.to_record() if isinstance(snapshot, ReadSnapshot) else snapshot
    )
    network = NetworkSnapshot.model_validate(
        network.to_record() if isinstance(network, NetworkSnapshot) else network
    )
    if _canonical_package(snapshot.package) != _canonical_package(network.package):
        raise SceneError("CONTEXT_MISMATCH")
    if (
        build_network_snapshot(
            network.package, network.assembly_rules, cancelled=cancelled
        )
        != network
    ):
        raise SceneError("INVALID_REQUEST", reason="NETWORK_DERIVATION_MISMATCH")
    package = snapshot.package
    objects = {x.fw_uuid: x for x in package.objects}
    relations = {x.fw_uuid: x for x in package.topology}
    evidence = {x.fw_uuid: x for x in package.evidence}
    start, limit = options.start_uuid, options.max_nodes
    seen_objects, seen_relations, seen_evidence, members, targets = (
        set(),
        set(),
        set(),
        set(),
        set(),
    )
    missing, stops = set(), {}
    truncated, details, fibre, path = False, None, None, []
    native_digest = None

    def stop(at, relation, reason):
        nonlocal truncated
        key = (str(at), str(relation), reason)
        if key not in stops and len(stops) >= limit:
            truncated = True
            return
        stops[key] = TraceStop(at_uuid=at, relation_uuid=relation, reason=reason)

    coverage = {
        "OBJECT": "OBJECT_RECORD",
        "NETWORK": "CONFIRMED_SUBGRAPH_ONLY",
        "FIBRE": "NATIVE_FIBRE_QUERY",
        "EVIDENCE": "SOURCE_EVIDENCE_RECORDS",
    }[options.level]
    if options.level == "EVIDENCE":
        known_ids = (
            set(objects)
            | set(relations)
            | set(evidence)
            | {
                row.fw_uuid
                for rows in (
                    package.carriers,
                    package.ports,
                    package.fibres,
                    package.splices,
                    package.issues,
                )
                for row in rows
            }
        )
        if start not in known_ids:
            raise SceneError("NOT_FOUND")
        anchors, seen_evidence, members, limited = trace_evidence(
            package, start, limit, stop, cancelled=cancelled
        )
        truncated |= limited
        seen_objects = anchors & objects.keys()
        seen_relations = anchors & relations.keys()
        if not seen_evidence:
            missing.add("SOURCE_EVIDENCE_MISSING")
    elif start not in objects:
        raise SceneError("NOT_FOUND")
    elif options.level == "OBJECT":
        details = objects[start]
        seen_objects.add(start)
        members.add((details.object_type, start))
        seen_evidence.update(details.evidence_uuids[:limit])
        if len(details.evidence_uuids) > limit:
            truncated = True
    elif options.level == "FIBRE":
        if snapshot.native_topology is None:
            missing.add("NATIVE_FIBRE_CONTEXT_REQUIRED")
            stop(start, None, "NATIVE_FIBRE_CONTEXT_REQUIRED")
        else:
            from cad2gis.commands.adapters.topology import run_topology_query

            native_digest = fingerprint(snapshot.native_topology)
            try:
                result, _ = run_topology_query(
                    snapshot,
                    "fibre.trace",
                    {"fibre_uuid": str(start), "direction": options.direction},
                )
            except SnapshotError as exc:
                raise SceneError(exc.error.code, **exc.error.details) from exc
            fibre = FibreTraceData.model_validate(result)
            raw_members = fibre.members
            if len(raw_members) > limit:
                truncated = True
                fibre.members = raw_members[:limit]
                fibre.status = "UNVERIFIABLE"
            members.update((row.kind, row.fw_uuid) for row in fibre.members)
            seen_objects.update(key for _, key in members if key in objects)
            seen_evidence.update(fibre.evidence_uuids[:limit])
            if len(fibre.evidence_uuids) > limit:
                truncated = True
            if fibre.status != "PASS":
                stop(start, None, fibre.stop_reason or "NATIVE_FIBRE_TRACE_PARTIAL")
    else:
        seen_objects.add(start)
        if objects[start].state not in ENGINEERING_STATES:
            stop(start, None, "OBJECT_NOT_ACTIVE")
        else:
            adjacency, boundaries = defaultdict(list), defaultdict(list)
            gaps_by_node = defaultdict(set)
            connection_gaps = {
                "INPUT_EVIDENCE_GAP",
                "DANGLING_CABLE_ENDPOINT",
                "UNRESOLVED_SERVICE_RELATION",
                "ENDPOINT_EVIDENCE_CONFLICT",
                "UNCONNECTED_PREMISE",
                "ORPHAN_NODE",
            }
            for item in network.issues:
                if item.rule_id in connection_gaps:
                    for key in item.object_uuids:
                        gaps_by_node[key].add(item.rule_id)
            by_relation = defaultdict(list)
            for item in package.evidence:
                by_relation[item.object_uuid].append(item)
            for key in network.confirmed_relation_uuids:
                row = relations[key]
                adjacency[row.from_uuid].append(row)
                adjacency[row.to_uuid].append(row)
            for key in network.unverified_relation_uuids:
                row = relations[key]
                boundaries[row.from_uuid].append((key, "CONNECTION_NOT_CONFIRMED"))
                boundaries[row.to_uuid].append((key, "CONNECTION_NOT_CONFIRMED"))
            for row in network.proposed_relations:
                boundaries[row.from_uuid].append(
                    (row.fw_uuid, "CANDIDATE_CONNECTION_NOT_TRAVERSED")
                )
                boundaries[row.to_uuid].append(
                    (row.fw_uuid, "CANDIDATE_CONNECTION_NOT_TRAVERSED")
                )
            roots = set(network.assembly_rules.root_uuids)
            pending, parents = deque([start]), {start: None}
            if options.direction == "TO_ROOT" and not roots:
                missing.add("ROOT_NOT_ASSIGNED")
                pending.clear()
            while pending:
                check_cancelled(cancelled)
                current = pending.popleft()
                if options.direction == "TO_ROOT" and current in roots:
                    targets.add(current)
                    node = current
                    while node is not None:
                        path.append(node)
                        node = parents[node]
                    path.reverse()
                    break
                if (
                    options.direction == "TO_PREMISE"
                    and objects[current].object_type == "IMB"
                ):
                    targets.add(current)
                    continue
                for kind in sorted(gaps_by_node[current]):
                    stop(current, None, "NETWORK_GAP:" + kind)
                    missing.add("NETWORK_CONNECTION_EVIDENCE_INCOMPLETE")
                    if options.direction == "TO_BREAK":
                        targets.add(current)
                for key, reason in sorted(
                    boundaries[current], key=lambda x: (str(x[0]), x[1])
                ):
                    stop(current, key, reason)
                    if options.direction == "TO_BREAK":
                        targets.add(current)
                for relation in sorted(
                    adjacency[current], key=lambda x: str(x.fw_uuid)
                ):
                    check_cancelled(cancelled)
                    other = (
                        relation.to_uuid
                        if current == relation.from_uuid
                        else relation.from_uuid
                    )
                    if options.direction not in {"BOTH", "TO_BREAK"}:
                        flow = flow_direction(relation, by_relation[relation.fw_uuid])
                        if flow is None:
                            stop(current, relation.fw_uuid, "DIRECTION_NOT_CONFIRMED")
                            continue
                        travel = (
                            (flow[1], flow[0])
                            if options.direction in {"UPSTREAM", "TO_ROOT"}
                            else flow
                        )
                        if travel != (current, other):
                            continue
                    if other not in seen_objects:
                        if len(seen_objects) >= limit:
                            truncated = True
                            stop(current, relation.fw_uuid, "TRACE_NODE_LIMIT")
                            continue
                        seen_objects.add(other)
                        parents[other] = current
                        pending.append(other)
                    seen_relations.add(relation.fw_uuid)
                    seen_evidence.update(relation.evidence_uuids)
            if (
                options.direction in {"TO_ROOT", "TO_PREMISE", "TO_BREAK"}
                and not targets
            ):
                missing.add("TRACE_TARGET_NOT_REACHED")
        members.update((objects[key].object_type, key) for key in seen_objects)
        members.update(("TOPOLOGY_RELATION", key) for key in seen_relations)
        if len(seen_evidence) > limit:
            seen_evidence = set(sorted(seen_evidence, key=str)[:limit])
            truncated = True
    if truncated:
        missing.add("TRACE_LIMIT_REACHED")
    status = (
        fibre.status
        if fibre is not None
        else "UNVERIFIABLE"
        if stops or missing
        else "PASS"
    )
    if truncated:
        status = "UNVERIFIABLE"
    body = {
        "source_fingerprint": fingerprint(_canonical_package(package)),
        "network_fingerprint": network.topology_fingerprint,
        "native_context_fingerprint": native_digest,
        "algorithm_version": "network-trace/1.0",
        "start_uuid": str(start),
        "level": options.level,
        "direction": options.direction,
        "status": status,
        "coverage": coverage,
        "object_uuids": [str(x) for x in sorted(seen_objects, key=str)],
        "relation_uuids": [str(x) for x in sorted(seen_relations, key=str)],
        "evidence_uuids": [str(x) for x in sorted(seen_evidence, key=str)],
        "members": [
            {"kind": kind, "fw_uuid": str(key)}
            for kind, key in sorted(members, key=lambda x: (x[0], str(x[1])))
        ],
        "target_uuids": [str(x) for x in sorted(targets, key=str)],
        "path_to_target": [str(x) for x in path],
        "object_details": details.to_record() if details is not None else None,
        "evidence_records": [
            evidence[x].to_record() for x in sorted(seen_evidence, key=str)
        ],
        "fibre_trace": fibre.to_record() if fibre is not None else None,
        "stops": [stops[key].to_record() for key in sorted(stops)],
        "truncated": truncated,
        "missing_items": sorted(missing),
    }
    check_cancelled(cancelled)
    return TraceReport(trace_fingerprint=fingerprint(body), **body)
