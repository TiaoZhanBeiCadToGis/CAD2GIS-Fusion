"""Capacity accounting, NB_SPLICES reconciliation, and topology checks."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256

from .models import (
    ConnectionState,
    QualityIssue,
    RelationStatus,
    ServiceState,
    TopologyDataset,
)


@dataclass(frozen=True)
class CapacitySummary:
    cable_code: str
    capacity: int | None
    used_count: int | None
    available_confirmed_count: int | None
    reserved_count: int
    connected_count: int
    unknown_count: int | None
    design_eligible: bool
    issue_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class SpliceSummary:
    node_code: str
    source_value: int | None
    derived_value: int
    difference: int | None
    issue_codes: tuple[str, ...] = ()


def _issue_id(code: str, object_id: str) -> str:
    digest = sha256(f"{code}|{object_id}".encode("utf-8")).hexdigest()[:24]
    return f"quality:{digest}"


def summarize_cable_capacity(
    dataset: TopologyDataset, cable_code: str
) -> CapacitySummary:
    cable = next(
        (item for item in dataset.cables if item.cable_code == cable_code), None
    )
    if cable is None:
        raise KeyError(cable_code)
    fibres = tuple(item for item in dataset.fibres if item.cable_code == cable_code)
    explicit_available = tuple(item for item in fibres if item.is_available_for_design)
    unresolved = tuple(
        item
        for item in fibres
        if item.service_state is ServiceState.UNKNOWN
        or item.certainty in {RelationStatus.UNKNOWN, RelationStatus.CONFLICT}
    )
    inventory_count = len({item.global_no for item in fibres if item.global_no is not None})
    missing = (
        max(cable.capacity - inventory_count, 0) if cable.capacity is not None else 0
    )
    unknown_count = len(unresolved) + missing if cable.capacity is not None else None
    fully_classified = (
        cable.capacity is not None
        and inventory_count == cable.capacity
        and unknown_count == 0
    )
    available_confirmed_count = (
        len(explicit_available)
        if fully_classified or explicit_available
        else None
    )
    issue_codes = {
        issue.code
        for issue in dataset.issues
        if issue.object_id == cable_code
        or issue.object_id.startswith(f"{cable_code}:")
    }
    if cable.capacity is not None and cable.used is not None and cable.used > cable.capacity:
        issue_codes.add("CABLE_USAGE_EXCEEDS_CAPACITY")
    return CapacitySummary(
        cable_code=cable_code,
        capacity=cable.capacity,
        used_count=cable.used,
        available_confirmed_count=available_confirmed_count,
        reserved_count=sum(
            item.service_state is ServiceState.RESERVED for item in fibres
        ),
        connected_count=sum(
            item.connection_state
            not in {ConnectionState.UNCONNECTED, ConnectionState.UNKNOWN}
            for item in fibres
        ),
        unknown_count=unknown_count,
        design_eligible=bool(available_confirmed_count and not issue_codes),
        issue_codes=tuple(sorted(issue_codes)),
    )


def summarize_boite_splices(
    dataset: TopologyDataset, node_code: str
) -> SpliceSummary:
    attributes = dataset.node_attributes.get(node_code, {})
    raw_source = attributes.get("NB_SPLICES")
    source_value = int(raw_source) if raw_source is not None else None
    derived_value = sum(
        item.node_code == node_code and item.status is RelationStatus.CONFIRMED
        for item in dataset.splices
    )
    difference = derived_value - source_value if source_value is not None else None
    issue_codes = (
        ("NB_SPLICES_MISMATCH",) if difference not in {None, 0} else ()
    )
    return SpliceSummary(
        node_code=node_code,
        source_value=source_value,
        derived_value=derived_value,
        difference=difference,
        issue_codes=issue_codes,
    )


def validate_topology(dataset: TopologyDataset) -> tuple[QualityIssue, ...]:
    issues: dict[str, QualityIssue] = {item.issue_id: item for item in dataset.issues}
    fibres_by_id = {item.fibre_id: item for item in dataset.fibres}
    endpoints_by_id = {item.endpoint_id: item for item in dataset.endpoints}

    for cable in dataset.cables:
        if (
            cable.capacity is not None
            and cable.used is not None
            and cable.used > cable.capacity
        ):
            code = "CABLE_USAGE_EXCEEDS_CAPACITY"
            issue = QualityIssue(
                issue_id=_issue_id(code, cable.cable_code),
                code=code,
                severity="ERROR",
                object_kind="cable",
                object_id=cable.cable_code,
                message="Recorded used fibres exceed cable capacity.",
                context={"capacity": cable.capacity, "used": cable.used},
            )
            issues[issue.issue_id] = issue
        cable_fibres = tuple(
            item for item in dataset.fibres if item.cable_code == cable.cable_code
        )
        if cable.capacity is not None and len(cable_fibres) == cable.capacity:
            unknown = sum(
                item.service_state is ServiceState.UNKNOWN
                or item.certainty in {RelationStatus.UNKNOWN, RelationStatus.CONFLICT}
                for item in cable_fibres
            )
            if unknown:
                code = "FIBRE_STATE_COVERAGE_INCOMPLETE"
                issue = QualityIssue(
                    issue_id=_issue_id(code, cable.cable_code),
                    code=code,
                    severity="INFO",
                    object_kind="cable",
                    object_id=cable.cable_code,
                    message="Not every fibre has an explicit, non-conflicting service state.",
                    context={"unknown_count": unknown, "capacity": cable.capacity},
                )
                issues[issue.issue_id] = issue

    global_numbers: dict[tuple[str, int], list[str]] = defaultdict(list)
    capacities = {item.cable_code: item.capacity for item in dataset.cables}
    for fibre in dataset.fibres:
        capacity = capacities.get(fibre.cable_code)
        positional_global = (fibre.tube_no - 1) * 12 + fibre.fibre_no
        if capacity is not None and positional_global > capacity:
            code = "FIBRE_OUTSIDE_CAPACITY"
            issue = QualityIssue(
                issue_id=_issue_id(code, fibre.fibre_id),
                code=code,
                severity="ERROR",
                object_kind="fibre",
                object_id=fibre.fibre_id,
                message="Tube/fibre position exceeds cable capacity.",
            )
            issues[issue.issue_id] = issue
        if fibre.global_no is not None:
            global_numbers[(fibre.cable_code, fibre.global_no)].append(fibre.fibre_id)
            if capacity is not None and fibre.global_no > capacity:
                code = "FIBRE_OUTSIDE_CAPACITY"
                issue = QualityIssue(
                    issue_id=_issue_id(code, fibre.fibre_id),
                    code=code,
                    severity="ERROR",
                    object_kind="fibre",
                    object_id=fibre.fibre_id,
                    message="Fibre number exceeds cable capacity.",
                )
                issues[issue.issue_id] = issue
    for (cable_code, global_no), fibre_ids in global_numbers.items():
        if len(fibre_ids) > 1:
            code = "DUPLICATE_GLOBAL_FIBRE"
            object_id = f"{cable_code}:{global_no}"
            issue = QualityIssue(
                issue_id=_issue_id(code, object_id),
                code=code,
                severity="ERROR",
                object_kind="cable",
                object_id=object_id,
                message="Multiple fibres share one cable-global number.",
                context={"fibre_ids": tuple(sorted(fibre_ids))},
            )
            issues[issue.issue_id] = issue

    confirmed_by_endpoint: Counter[str] = Counter()
    cables_by_code = {item.cable_code: item for item in dataset.cables}
    for splice in dataset.splices:
        for endpoint_id in (splice.endpoint_a_id, splice.endpoint_b_id):
            if endpoint_id not in endpoints_by_id:
                code = "SPLICE_ENDPOINT_MISSING"
                issue = QualityIssue(
                    issue_id=_issue_id(code, f"{splice.splice_id}:{endpoint_id}"),
                    code=code,
                    severity="ERROR",
                    object_kind="splice",
                    object_id=splice.splice_id,
                    message="Splice references an endpoint not present in the dataset.",
                    context={"endpoint_id": endpoint_id},
                )
                issues[issue.issue_id] = issue
        if splice.status is RelationStatus.CONFIRMED:
            confirmed_by_endpoint[splice.endpoint_a_id] += 1
            confirmed_by_endpoint[splice.endpoint_b_id] += 1
            endpoint_a = endpoints_by_id.get(splice.endpoint_a_id)
            endpoint_b = endpoints_by_id.get(splice.endpoint_b_id)
            if endpoint_a and endpoint_b:
                fibre_a = fibres_by_id.get(endpoint_a.fibre_id)
                fibre_b = fibres_by_id.get(endpoint_b.fibre_id)
                pm_a = (
                    cables_by_code.get(fibre_a.cable_code).ref_pm
                    if fibre_a and cables_by_code.get(fibre_a.cable_code)
                    else None
                )
                pm_b = (
                    cables_by_code.get(fibre_b.cable_code).ref_pm
                    if fibre_b and cables_by_code.get(fibre_b.cable_code)
                    else None
                )
                if pm_a and pm_b and pm_a != pm_b:
                    code = "CROSS_PM_SPLICE"
                    issue = QualityIssue(
                        issue_id=_issue_id(code, splice.splice_id),
                        code=code,
                        severity="WARNING",
                        object_kind="splice",
                        object_id=splice.splice_id,
                        message="Confirmed splice connects cables assigned to different PMs.",
                        context={"pm_a": pm_a, "pm_b": pm_b},
                    )
                    issues[issue.issue_id] = issue
    for endpoint_id, count in confirmed_by_endpoint.items():
        if count > 1:
            code = "MULTIPLE_CONFIRMED_SPLICES"
            issue = QualityIssue(
                issue_id=_issue_id(code, endpoint_id),
                code=code,
                severity="ERROR",
                object_kind="endpoint",
                object_id=endpoint_id,
                message="One endpoint has multiple confirmed splice partners.",
                context={"count": count},
            )
            issues[issue.issue_id] = issue

    for termination in dataset.terminations:
        if termination.endpoint_id not in endpoints_by_id:
            code = "TERMINATION_ENDPOINT_MISSING"
            issue = QualityIssue(
                issue_id=_issue_id(code, termination.termination_id),
                code=code,
                severity="ERROR",
                object_kind="termination",
                object_id=termination.termination_id,
                message="Termination references an endpoint not present in the dataset.",
            )
            issues[issue.issue_id] = issue

    for endpoint in dataset.endpoints:
        if endpoint.fibre_id not in fibres_by_id:
            code = "ENDPOINT_FIBRE_MISSING"
            issue = QualityIssue(
                issue_id=_issue_id(code, endpoint.endpoint_id),
                code=code,
                severity="ERROR",
                object_kind="endpoint",
                object_id=endpoint.endpoint_id,
                message="Endpoint references a fibre not present in the dataset.",
            )
            issues[issue.issue_id] = issue

    parent: dict[str, str] = {}

    def find(item: str) -> str:
        parent.setdefault(item, item)
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> bool:
        root_left, root_right = find(left), find(right)
        if root_left == root_right:
            return False
        parent[root_right] = root_left
        return True

    for splice in sorted(dataset.splices, key=lambda item: item.splice_id):
        if splice.status is not RelationStatus.CONFIRMED:
            continue
        endpoint_a = endpoints_by_id.get(splice.endpoint_a_id)
        endpoint_b = endpoints_by_id.get(splice.endpoint_b_id)
        if endpoint_a and endpoint_b and not union(
            endpoint_a.fibre_id, endpoint_b.fibre_id
        ):
            code = "FIBRE_GRAPH_CYCLE"
            issue = QualityIssue(
                issue_id=_issue_id(code, splice.splice_id),
                code=code,
                severity="ERROR",
                object_kind="splice",
                object_id=splice.splice_id,
                message="Confirmed fibre relations create a cycle.",
            )
            issues[issue.issue_id] = issue

    for node_code in sorted(dataset.node_attributes):
        summary = summarize_boite_splices(dataset, node_code)
        if "NB_SPLICES_MISMATCH" in summary.issue_codes:
            code = "NB_SPLICES_MISMATCH"
            issue = QualityIssue(
                issue_id=_issue_id(code, node_code),
                code=code,
                severity="WARNING",
                object_kind="node",
                object_id=node_code,
                message="GIS NB_SPLICES differs from confirmed row-level splice count.",
                context={
                    "source_value": summary.source_value,
                    "derived_value": summary.derived_value,
                    "difference": summary.difference,
                },
            )
            issues[issue.issue_id] = issue

    return tuple(sorted(issues.values(), key=lambda item: item.issue_id))
