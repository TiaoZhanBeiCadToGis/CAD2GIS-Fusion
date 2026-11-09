"""Evidence-preserving domain records for physical and fibre topology."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from enum import Enum
from math import isfinite
from typing import Any


class ServiceState(str, Enum):
    IN_SERVICE = "IN_SERVICE"
    RESERVED = "RESERVED"
    AVAILABLE_CONFIRMED = "AVAILABLE_CONFIRMED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNKNOWN = "UNKNOWN"


class ConnectionState(str, Enum):
    UNCONNECTED = "UNCONNECTED"
    PASSAGE = "PASSAGE"
    SPLICED = "SPLICED"
    TERMINATED = "TERMINATED"
    STORED = "STORED"
    UNKNOWN = "UNKNOWN"


class RelationStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    CANDIDATE = "CANDIDATE"
    CONFLICT = "CONFLICT"
    UNKNOWN = "UNKNOWN"


class RouteStatus(str, Enum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    AMBIGUOUS = "AMBIGUOUS"
    CONFLICT = "CONFLICT"


def _required_text(value: str, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{name} is required")
    return text


def _positive(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def make_fibre_id(cable_code: str, tube_no: int, fibre_no: int) -> str:
    code = _required_text(cable_code, "cable_code")
    tube = _positive(tube_no, "tube_no")
    fibre = _positive(fibre_no, "fibre_no")
    return f"{code}:T{tube:02d}:F{fibre:02d}"


@dataclass(frozen=True)
class EvidenceRef:
    evidence_id: str
    source_kind: str
    source_file: str
    sheet_name: str | None = None
    cell_range: str | None = None
    field_name: str | None = None
    raw_value: Any = None
    normalized_value: Any = None
    file_sha256: str | None = None
    confidence: float | None = None
    review_status: str = "UNREVIEWED"


@dataclass(frozen=True)
class ClaimEvidence:
    claim_kind: str
    claim_id: str
    field_name: str
    evidence_id: str


@dataclass(frozen=True)
class Cable:
    cable_code: str
    origin: str | None
    extremity: str | None
    capacity: int | None
    used: int | None = None
    available: int | None = None
    ref_pm: str | None = None
    cable_type: str | None = None
    infrastructure_code: str | None = None
    geometry_wkb_hex: str | None = None
    source_feature_id: str | None = None
    geometry_crs: str | None = None


@dataclass(frozen=True)
class CableTube:
    cable_code: str
    tube_no: int
    fibre_count: int
    module_size: int
    colour_code: str | None = None
    status: RelationStatus = RelationStatus.UNKNOWN


@dataclass(frozen=True)
class Fibre:
    fibre_id: str
    cable_code: str
    tube_no: int
    fibre_no: int
    global_no: int | None
    service_state: ServiceState
    connection_state: ConnectionState
    certainty: RelationStatus = RelationStatus.UNKNOWN

    def __post_init__(self) -> None:
        code = _required_text(self.cable_code, "cable_code")
        tube = _positive(self.tube_no, "tube_no")
        fibre = _positive(self.fibre_no, "fibre_no")
        expected = make_fibre_id(code, tube, fibre)
        if self.fibre_id != expected:
            raise ValueError(f"fibre_id must equal {expected}")
        if self.global_no is not None:
            _positive(self.global_no, "global_no")

    @property
    def is_available_for_design(self) -> bool:
        return (
            self.service_state is ServiceState.AVAILABLE_CONFIRMED
            and self.certainty is RelationStatus.CONFIRMED
        )


@dataclass(frozen=True)
class FibreEndpoint:
    endpoint_id: str
    fibre_id: str
    end_role: str
    node_code: str | None
    status: RelationStatus = RelationStatus.UNKNOWN


@dataclass(frozen=True)
class Splice:
    splice_id: str
    node_code: str
    endpoint_a_id: str
    endpoint_b_id: str
    splice_kind: str = "UNKNOWN"
    status: RelationStatus = RelationStatus.UNKNOWN


@dataclass(frozen=True)
class Termination:
    termination_id: str
    endpoint_id: str
    node_code: str
    rack_code: str | None = None
    tray_code: str | None = None
    tray_position: int | None = None
    port_code: str | None = None
    terminal_kind: str = "UNKNOWN"
    status: RelationStatus = RelationStatus.UNKNOWN


@dataclass(frozen=True)
class NodeEvent:
    event_id: str
    node_code: str
    cable_code: str
    event_kind: str
    status: RelationStatus = RelationStatus.UNKNOWN


@dataclass(frozen=True)
class RouteMember:
    route_id: str
    sequence: int
    member_kind: str
    member_id: str
    object_code: str


@dataclass(frozen=True)
class Route:
    route_id: str
    status: RouteStatus
    start_code: str | None
    end_code: str | None
    member_ids: tuple[str, ...] = ()
    stop_reason: str | None = None


@dataclass(frozen=True)
class CorridorMember:
    corridor_id: str
    cable_code: str
    infrastructure_code: str | None = None
    overlap_key: str | None = None


@dataclass(frozen=True)
class CorridorSegment:
    segment_id: str
    geometry_wkb_hex: str
    length_m: float
    derivation: str
    status: RelationStatus = RelationStatus.CONFIRMED


@dataclass(frozen=True)
class CorridorSegmentMember:
    segment_id: str
    cable_code: str
    start_measure: float
    end_measure: float
    direction: str
    source_feature_id: str | None = None


@dataclass(frozen=True)
class QualityIssue:
    issue_id: str
    code: str
    severity: str
    object_kind: str
    object_id: str
    message: str
    evidence_ids: tuple[str, ...] = ()
    context: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TopologyDataset:
    dataset_id: str
    schema_version: str
    project_code: str
    source_digest: str
    publication_status: str = "NOT_PUBLISHED"
    cables: tuple[Cable, ...] = ()
    tubes: tuple[CableTube, ...] = ()
    fibres: tuple[Fibre, ...] = ()
    endpoints: tuple[FibreEndpoint, ...] = ()
    splices: tuple[Splice, ...] = ()
    terminations: tuple[Termination, ...] = ()
    node_events: tuple[NodeEvent, ...] = ()
    routes: tuple[Route, ...] = ()
    route_members: tuple[RouteMember, ...] = ()
    corridor_members: tuple[CorridorMember, ...] = ()
    corridor_segments: tuple[CorridorSegment, ...] = ()
    corridor_segment_members: tuple[CorridorSegmentMember, ...] = ()
    evidence: tuple[EvidenceRef, ...] = ()
    claim_evidence: tuple[ClaimEvidence, ...] = ()
    issues: tuple[QualityIssue, ...] = ()
    node_attributes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        typed_collections = (
            ("CableTube", self.tubes, CableTube),
            ("Fibre", self.fibres, Fibre),
            ("FibreEndpoint", self.endpoints, FibreEndpoint),
            ("Splice", self.splices, Splice),
            ("Termination", self.terminations, Termination),
        )
        for label, values, expected_type in typed_collections:
            if any(not isinstance(item, expected_type) for item in values):
                raise TypeError(f"{label} records require an explicit topology adapter")

    def fibre(self, fibre_id: str) -> Fibre:
        for item in self.fibres:
            if item.fibre_id == fibre_id:
                return item
        raise KeyError(fibre_id)

    def issues_for(self, object_id: str) -> tuple[QualityIssue, ...]:
        return tuple(item for item in self.issues if item.object_id == object_id)

    def evidence_for(self, claim_kind: str, claim_id: str) -> tuple[EvidenceRef, ...]:
        evidence_ids = {
            link.evidence_id
            for link in self.claim_evidence
            if link.claim_kind == claim_kind and link.claim_id == claim_id
        }
        return tuple(item for item in self.evidence if item.evidence_id in evidence_ids)

    def splice_by_endpoints(self, endpoint_a_id: str, endpoint_b_id: str) -> Splice:
        requested = {endpoint_a_id, endpoint_b_id}
        for item in self.splices:
            if {item.endpoint_a_id, item.endpoint_b_id} == requested:
                return item
        raise KeyError((endpoint_a_id, endpoint_b_id))

    def to_record(self) -> dict[str, Any]:
        return _to_record(self)


def _to_record(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {item.name: _to_record(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        return {
            str(key): _to_record(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (tuple, list, set)):
        return [_to_record(item) for item in value]
    if isinstance(value, float) and not isfinite(value):
        return None
    if hasattr(value, "item") and callable(value.item):
        try:
            return _to_record(value.item())
        except (TypeError, ValueError):
            pass
    return value
