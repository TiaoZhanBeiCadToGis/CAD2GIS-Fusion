"""Deterministic assembly of source facts into an evidence-linked topology."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from hashlib import sha256

from .models import (
    Cable,
    CableTube,
    ClaimEvidence,
    ConnectionState,
    CorridorMember,
    Fibre,
    FibreEndpoint,
    NodeEvent,
    QualityIssue,
    RelationStatus,
    Route,
    RouteMember,
    RouteStatus,
    ServiceState,
    Splice,
    Termination,
    TopologyDataset,
    make_fibre_id,
)
from .sources import RawCableRecord, SourceBundle


def _stable_id(prefix: str, *parts: object) -> str:
    payload = "|".join(str(part) for part in parts)
    return f"{prefix}:{sha256(payload.encode('utf-8')).hexdigest()[:24]}"


def _endpoint_id(fibre_id: str, role: str) -> str:
    return f"{fibre_id}:{role}"


def _same_code(left: str | None, right: str | None) -> bool:
    return bool(left and right and left.strip().casefold() == right.strip().casefold())


def _role_at_node(cable: Cable, node_code: str) -> str | None:
    if _same_code(cable.origin, node_code):
        return "A"
    if _same_code(cable.extremity, node_code):
        return "B"
    return None


def _site_endpoint(cable: Cable) -> tuple[str | None, str]:
    for node, role in ((cable.origin, "A"), (cable.extremity, "B")):
        upper = (node or "").upper()
        if upper and not upper.startswith(("BPE-", "PBO-")):
            return node, role
    return cable.origin or cable.extremity, "A" if cable.origin else "B"


def _route_connection(state: str) -> ConnectionState:
    return {
        "PASSAGE": ConnectionState.PASSAGE,
        "EPISSURE": ConnectionState.SPLICED,
        "STOCKEE": ConnectionState.STORED,
        "STOCKÉE": ConnectionState.STORED,
    }.get(state.upper(), ConnectionState.UNKNOWN)


def _route_service(state: str, terminal_state: str | None) -> ServiceState:
    if (terminal_state or "").upper() == "ABONNE":
        return ServiceState.IN_SERVICE
    if state.upper() in {"STOCKEE", "STOCKÉE"}:
        return ServiceState.RESERVED
    return ServiceState.UNKNOWN


def _all_referenced_cables(bundle: SourceBundle) -> set[str]:
    result = {item.cable_code for item in bundle.cables}
    for splice in bundle.splices:
        result.update((splice.cable_a, splice.cable_b))
    result.update(item.cable_code for item in bundle.terminations)
    result.update(item.cable_code for item in bundle.fibre_states)
    for route in bundle.routes:
        result.update(segment.cable_code for segment in route.segments)
    return result


def _make_cables(bundle: SourceBundle) -> dict[str, Cable]:
    raw_by_code: dict[str, RawCableRecord] = {item.cable_code: item for item in bundle.cables}
    result: dict[str, Cable] = {}
    for code in sorted(_all_referenced_cables(bundle)):
        raw = raw_by_code.get(code)
        result[code] = Cable(
            cable_code=code,
            origin=raw.origin if raw else None,
            extremity=raw.extremity if raw else None,
            capacity=raw.capacity if raw else None,
            used=raw.used if raw else None,
            available=raw.available if raw else None,
            ref_pm=raw.ref_pm if raw else None,
            cable_type=raw.cable_type if raw else None,
            infrastructure_code=raw.infrastructure_code if raw else None,
            geometry_wkb_hex=raw.geometry_wkb_hex if raw else None,
            source_feature_id=raw.source_feature_id if raw else None,
            geometry_crs=raw.geometry_crs if raw else None,
        )
    return result


def _fibre_keys(bundle: SourceBundle, cables: dict[str, Cable]) -> set[tuple[str, int, int]]:
    keys: set[tuple[str, int, int]] = set()
    for cable in cables.values():
        for global_no in range(1, (cable.capacity or 0) + 1):
            keys.add((cable.cable_code, (global_no - 1) // 12 + 1, (global_no - 1) % 12 + 1))
    for splice in bundle.splices:
        keys.add((splice.cable_a, splice.tube_a, splice.fibre_a))
        keys.add((splice.cable_b, splice.tube_b, splice.fibre_b))
    for termination in bundle.terminations:
        keys.add((termination.cable_code, termination.tube_no, termination.fibre_no))
    for state in bundle.fibre_states:
        keys.add((state.cable_code, state.tube_no, state.fibre_no))
    for route in bundle.routes:
        for segment in route.segments:
            if segment.tube_no and segment.fibre_no:
                keys.add((segment.cable_code, segment.tube_no, segment.fibre_no))
    return keys


def _global_no(tube_no: int, fibre_no: int, capacity: int | None) -> int | None:
    value = (tube_no - 1) * 12 + fibre_no
    return value if capacity is None or value <= capacity else None


def assemble_topology(
    bundle: SourceBundle,
    *,
    project_code: str,
    schema_version: str = "1.1",
) -> TopologyDataset:
    """Assemble facts without allowing input order to resolve contradictions."""

    cables = _make_cables(bundle)
    evidence_by_id = {item.evidence_id: item for item in bundle.evidence}
    claim_links: set[ClaimEvidence] = set()
    issues: list[QualityIssue] = []

    for raw in bundle.cables:
        for field_name, evidence in raw.evidence.items():
            evidence_by_id[evidence.evidence_id] = evidence
            claim_links.add(
                ClaimEvidence("cable", raw.cable_code, field_name, evidence.evidence_id)
            )
    node_attributes: dict[str, dict[str, object]] = {}
    for raw in bundle.nodes:
        node_attributes[raw.node_code] = {
            "TYPE": raw.node_type,
            "REF_PM": raw.ref_pm,
            "NB_SPLICES": raw.nb_splices,
            "SOURCE_FEATURE_ID": raw.source_feature_id,
        }
        for field_name, evidence in raw.evidence.items():
            evidence_by_id[evidence.evidence_id] = evidence
            claim_links.add(
                ClaimEvidence("node", raw.node_code, field_name, evidence.evidence_id)
            )

    route_service: dict[str, list[tuple[ServiceState, str]]] = defaultdict(list)
    route_connection: dict[str, list[tuple[ConnectionState, str]]] = defaultdict(list)
    for route in bundle.routes:
        evidence_by_id[route.evidence.evidence_id] = route.evidence
        for segment in route.segments:
            if not segment.tube_no or not segment.fibre_no:
                continue
            fibre_id = make_fibre_id(segment.cable_code, segment.tube_no, segment.fibre_no)
            evidence_by_id[segment.evidence.evidence_id] = segment.evidence
            claim_links.add(
                ClaimEvidence("fibre", fibre_id, "route_state", segment.evidence.evidence_id)
            )
            service = _route_service(segment.state, route.terminal_state)
            if service is not ServiceState.UNKNOWN:
                route_service[fibre_id].append((service, segment.evidence.evidence_id))
            connection = _route_connection(segment.state)
            if connection is not ConnectionState.UNKNOWN:
                route_connection[fibre_id].append((connection, segment.evidence.evidence_id))

    for raw in bundle.fibre_states:
        fibre_id = make_fibre_id(raw.cable_code, raw.tube_no, raw.fibre_no)
        evidence_by_id[raw.evidence.evidence_id] = raw.evidence
        claim_links.add(
            ClaimEvidence("fibre", fibre_id, "service_state", raw.evidence.evidence_id)
        )
        if raw.state == "ABONNE":
            route_service[fibre_id].append(
                (ServiceState.IN_SERVICE, raw.evidence.evidence_id)
            )
        elif raw.state in {"STOCKEE", "STOCKÉE"}:
            route_service[fibre_id].append(
                (ServiceState.RESERVED, raw.evidence.evidence_id)
            )

    exact_connection: dict[str, set[ConnectionState]] = defaultdict(set)
    for raw in bundle.splices:
        exact_connection[make_fibre_id(raw.cable_a, raw.tube_a, raw.fibre_a)].add(
            ConnectionState.SPLICED
        )
        exact_connection[make_fibre_id(raw.cable_b, raw.tube_b, raw.fibre_b)].add(
            ConnectionState.SPLICED
        )
    for raw in bundle.terminations:
        exact_connection[make_fibre_id(raw.cable_code, raw.tube_no, raw.fibre_no)].add(
            ConnectionState.TERMINATED
        )
    for raw in bundle.fibre_states:
        exact_connection[make_fibre_id(raw.cable_code, raw.tube_no, raw.fibre_no)].add(
            ConnectionState.TERMINATED
            if raw.state == "ABONNE"
            else ConnectionState.STORED
        )

    fibres: list[Fibre] = []
    endpoints: list[FibreEndpoint] = []
    for cable_code, tube_no, fibre_no in sorted(_fibre_keys(bundle, cables)):
        fibre_id = make_fibre_id(cable_code, tube_no, fibre_no)
        observations = route_service.get(fibre_id, [])
        service_values = {value for value, _ in observations}
        if len(service_values) > 1:
            service_state = ServiceState.UNKNOWN
            certainty = RelationStatus.CONFLICT
            conflict_evidence = tuple(sorted({item for _, item in observations}))
            issues.append(
                QualityIssue(
                    issue_id=_stable_id("issue", "CONFLICTING_FIBRE_STATE", fibre_id),
                    code="CONFLICTING_FIBRE_STATE",
                    severity="ERROR",
                    object_kind="fibre",
                    object_id=fibre_id,
                    message="Source evidence assigns incompatible service states to this fibre.",
                    evidence_ids=conflict_evidence,
                    context={"states": sorted(item.value for item in service_values)},
                )
            )
        elif service_values:
            service_state = next(iter(service_values))
            certainty = RelationStatus.CONFIRMED
        else:
            service_state = ServiceState.UNKNOWN
            certainty = RelationStatus.UNKNOWN

        exact_values = exact_connection.get(fibre_id, set())
        if ConnectionState.SPLICED in exact_values:
            connection_state = ConnectionState.SPLICED
            if certainty is RelationStatus.UNKNOWN:
                certainty = RelationStatus.CONFIRMED
        elif ConnectionState.TERMINATED in exact_values:
            connection_state = ConnectionState.TERMINATED
            if certainty is RelationStatus.UNKNOWN:
                certainty = RelationStatus.CONFIRMED
        elif ConnectionState.STORED in exact_values:
            connection_state = ConnectionState.STORED
            if certainty is RelationStatus.UNKNOWN:
                certainty = RelationStatus.CONFIRMED
        else:
            route_values = {value for value, _ in route_connection.get(fibre_id, [])}
            connection_state = (
                next(iter(route_values)) if len(route_values) == 1 else ConnectionState.UNKNOWN
            )
            if route_values and certainty is RelationStatus.UNKNOWN:
                certainty = (
                    RelationStatus.CONFIRMED
                    if len(route_values) == 1
                    else RelationStatus.CONFLICT
                )

        cable = cables[cable_code]
        fibres.append(
            Fibre(
                fibre_id=fibre_id,
                cable_code=cable_code,
                tube_no=tube_no,
                fibre_no=fibre_no,
                global_no=_global_no(tube_no, fibre_no, cable.capacity),
                service_state=service_state,
                connection_state=connection_state,
                certainty=certainty,
            )
        )
        endpoints.extend(
            (
                FibreEndpoint(
                    endpoint_id=_endpoint_id(fibre_id, "A"),
                    fibre_id=fibre_id,
                    end_role="ORIGIN",
                    node_code=cable.origin,
                    status=(
                        RelationStatus.CONFIRMED if cable.origin else RelationStatus.UNKNOWN
                    ),
                ),
                FibreEndpoint(
                    endpoint_id=_endpoint_id(fibre_id, "B"),
                    fibre_id=fibre_id,
                    end_role="EXTREMITY",
                    node_code=cable.extremity,
                    status=(
                        RelationStatus.CONFIRMED if cable.extremity else RelationStatus.UNKNOWN
                    ),
                ),
            )
        )

    splices_by_key: dict[tuple[str, str, str], list] = defaultdict(list)
    for raw in bundle.splices:
        left_fibre = make_fibre_id(raw.cable_a, raw.tube_a, raw.fibre_a)
        right_fibre = make_fibre_id(raw.cable_b, raw.tube_b, raw.fibre_b)
        left_role = _role_at_node(cables[raw.cable_a], raw.node_code)
        right_role = _role_at_node(cables[raw.cable_b], raw.node_code)
        left_endpoint = _endpoint_id(left_fibre, left_role or "A")
        right_endpoint = _endpoint_id(right_fibre, right_role or "A")
        pair = tuple(sorted((left_endpoint, right_endpoint)))
        splices_by_key[(raw.node_code, pair[0], pair[1])].append(
            (raw, left_role is not None and right_role is not None)
        )

    splices: list[Splice] = []
    endpoint_partners: dict[str, set[str]] = defaultdict(set)
    for (node_code, endpoint_a, endpoint_b), raw_items in sorted(splices_by_key.items()):
        splice_id = _stable_id("splice", node_code, endpoint_a, endpoint_b)
        confirmed = all(item[1] for item in raw_items)
        splice = Splice(
            splice_id=splice_id,
            node_code=node_code,
            endpoint_a_id=endpoint_a,
            endpoint_b_id=endpoint_b,
            splice_kind=raw_items[0][0].relation_type,
            status=RelationStatus.CONFIRMED if confirmed else RelationStatus.UNKNOWN,
        )
        splices.append(splice)
        endpoint_partners[endpoint_a].add(endpoint_b)
        endpoint_partners[endpoint_b].add(endpoint_a)
        for raw, _ in raw_items:
            evidence_by_id[raw.evidence.evidence_id] = raw.evidence
            claim_links.add(
                ClaimEvidence("splice", splice_id, "relation", raw.evidence.evidence_id)
            )

    conflicted_endpoints = {
        endpoint for endpoint, partners in endpoint_partners.items() if len(partners) > 1
    }
    if conflicted_endpoints:
        splices = [
            Splice(
                splice_id=item.splice_id,
                node_code=item.node_code,
                endpoint_a_id=item.endpoint_a_id,
                endpoint_b_id=item.endpoint_b_id,
                splice_kind=item.splice_kind,
                status=(
                    RelationStatus.CONFLICT
                    if item.endpoint_a_id in conflicted_endpoints
                    or item.endpoint_b_id in conflicted_endpoints
                    else item.status
                ),
            )
            for item in splices
        ]

    terminations: list[Termination] = []
    for raw in sorted(
        bundle.terminations,
        key=lambda item: (item.cable_code, item.tray_code, item.tray_position),
    ):
        fibre_id = make_fibre_id(raw.cable_code, raw.tube_no, raw.fibre_no)
        cable = cables[raw.cable_code]
        inferred_node, inferred_role = _site_endpoint(cable)
        node_code = raw.node_code or inferred_node
        role = _role_at_node(cable, node_code) if node_code else inferred_role
        role = role or inferred_role
        termination_id = _stable_id(
            "termination", raw.cable_code, raw.tray_code, raw.tray_position
        )
        terminations.append(
            Termination(
                termination_id=termination_id,
                endpoint_id=_endpoint_id(fibre_id, role),
                node_code=node_code or "UNKNOWN",
                tray_code=raw.tray_code,
                tray_position=raw.tray_position,
                terminal_kind="TRAY",
                status=RelationStatus.CONFIRMED,
            )
        )
        evidence_by_id[raw.evidence.evidence_id] = raw.evidence
        claim_links.add(
            ClaimEvidence("termination", termination_id, "position", raw.evidence.evidence_id)
        )
        claim_links.add(
            ClaimEvidence("fibre", fibre_id, "termination", raw.evidence.evidence_id)
        )

    for raw in sorted(
        (item for item in bundle.fibre_states if item.state == "ABONNE"),
        key=lambda item: (item.cable_code, item.tube_no, item.fibre_no, item.node_code),
    ):
        fibre_id = make_fibre_id(raw.cable_code, raw.tube_no, raw.fibre_no)
        cable = cables[raw.cable_code]
        role = _role_at_node(cable, raw.node_code)
        termination_id = _stable_id(
            "termination", raw.node_code, raw.cable_code, raw.tube_no, raw.fibre_no
        )
        terminations.append(
            Termination(
                termination_id=termination_id,
                endpoint_id=_endpoint_id(fibre_id, role or "B"),
                node_code=raw.node_code,
                terminal_kind="ABONNE",
                status=(
                    RelationStatus.CONFIRMED if role else RelationStatus.UNKNOWN
                ),
            )
        )
        claim_links.add(
            ClaimEvidence("termination", termination_id, "state", raw.evidence.evidence_id)
        )

    routes: list[Route] = []
    route_members: list[RouteMember] = []
    node_events_by_id: dict[str, NodeEvent] = {}
    for raw in sorted(bundle.routes, key=lambda item: item.route_id):
        member_ids: list[str] = []
        sequence = 0
        for segment in raw.segments:
            sequence += 1
            if segment.tube_no and segment.fibre_no:
                member_id = make_fibre_id(
                    segment.cable_code, segment.tube_no, segment.fibre_no
                )
                member_kind = "FIBRE"
            else:
                member_id = segment.cable_code
                member_kind = "CABLE"
            member_ids.append(member_id)
            route_members.append(
                RouteMember(raw.route_id, sequence, member_kind, member_id, segment.cable_code)
            )
            if segment.node_code:
                event_id = _stable_id(
                    "event", raw.route_id, sequence, segment.node_code, segment.state
                )
                node_events_by_id[event_id] = NodeEvent(
                    event_id=event_id,
                    node_code=segment.node_code,
                    cable_code=segment.cable_code,
                    event_kind=segment.state,
                    status=RelationStatus.CONFIRMED,
                )
        routes.append(
            Route(
                route_id=raw.route_id,
                status=(
                    RouteStatus.COMPLETE
                    if raw.destination and (raw.terminal_state or "").upper() == "ABONNE"
                    else RouteStatus.PARTIAL
                ),
                start_code=raw.pm_code,
                end_code=raw.destination,
                member_ids=tuple(member_ids),
                stop_reason=None if raw.destination else "DESTINATION_UNKNOWN",
            )
        )
        claim_links.add(
            ClaimEvidence("route", raw.route_id, "ordered_members", raw.evidence.evidence_id)
        )

    tubes: list[CableTube] = []
    for cable in cables.values():
        if cable.capacity is None:
            continue
        tube_count = (cable.capacity + 11) // 12
        for tube_no in range(1, tube_count + 1):
            fibres_in_tube = min(12, cable.capacity - ((tube_no - 1) * 12))
            tubes.append(
                CableTube(
                    cable_code=cable.cable_code,
                    tube_no=tube_no,
                    fibre_count=fibres_in_tube,
                    module_size=12,
                    status=RelationStatus.CONFIRMED,
                )
            )

    corridor_members = tuple(
        sorted(
            (
                CorridorMember(
                    corridor_id=cable.infrastructure_code,
                    cable_code=cable.cable_code,
                    infrastructure_code=cable.infrastructure_code,
                    overlap_key=cable.infrastructure_code,
                )
                for cable in cables.values()
                if cable.infrastructure_code
            ),
            key=lambda item: (item.corridor_id, item.cable_code),
        )
    )
    dataset_id = _stable_id("dataset", project_code, schema_version, bundle.source_digest)
    dataset = TopologyDataset(
        dataset_id=dataset_id,
        schema_version=schema_version,
        project_code=project_code,
        source_digest=bundle.source_digest,
        cables=tuple(sorted(cables.values(), key=lambda item: item.cable_code)),
        tubes=tuple(sorted(tubes, key=lambda item: (item.cable_code, item.tube_no))),
        fibres=tuple(sorted(fibres, key=lambda item: item.fibre_id)),
        endpoints=tuple(sorted(endpoints, key=lambda item: item.endpoint_id)),
        splices=tuple(sorted(splices, key=lambda item: item.splice_id)),
        terminations=tuple(
            sorted(terminations, key=lambda item: item.termination_id)
        ),
        node_events=tuple(sorted(node_events_by_id.values(), key=lambda item: item.event_id)),
        routes=tuple(sorted(routes, key=lambda item: item.route_id)),
        route_members=tuple(
            sorted(route_members, key=lambda item: (item.route_id, item.sequence))
        ),
        corridor_members=corridor_members,
        evidence=tuple(sorted(evidence_by_id.values(), key=lambda item: item.evidence_id)),
        claim_evidence=tuple(
            sorted(
                claim_links,
                key=lambda item: (
                    item.claim_kind,
                    item.claim_id,
                    item.field_name,
                    item.evidence_id,
                ),
            )
        ),
        issues=tuple(sorted(issues, key=lambda item: item.issue_id)),
        node_attributes=node_attributes,
    )
    from .graph import build_corridor_segments

    corridor_segments, corridor_segment_members = build_corridor_segments(dataset)
    return replace(
        dataset,
        corridor_segments=corridor_segments,
        corridor_segment_members=corridor_segment_members,
    )
