"""Shared read-only query facade for QGIS, HTTP, web, and design inputs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .graph import (
    PhysicalEdge,
    TraceResult,
    build_fibre_graph,
    build_physical_graph,
    find_corridor_members,
    trace_fibre,
)
from .models import (
    CorridorSegmentMember,
    EvidenceRef,
    QualityIssue,
    _to_record,
)
from .package import TopologyPackage
from .quality import (
    CapacityLedger,
    CapacitySummary,
    SpliceSummary,
    summarize_boite_splices,
    summarize_cable_capacity,
    summarize_capacity_ledger,
)


class _RecordMixin:
    def to_record(self) -> dict[str, Any]:
        return _to_record(self)


@dataclass(frozen=True)
class NodeView(_RecordMixin):
    code: str


@dataclass(frozen=True)
class TopologyOverview(_RecordMixin):
    project_code: str
    dataset_id: str
    publication_status: str
    selected_pm: str | None
    pm_nodes: tuple[NodeView, ...]
    nodes: tuple[NodeView, ...]
    edges: tuple[PhysicalEdge, ...]
    issue_count: int


@dataclass(frozen=True)
class SearchHit(_RecordMixin):
    object_kind: str
    object_code: str
    label: str


@dataclass(frozen=True)
class ObjectDetails(_RecordMixin):
    object_kind: str
    object_code: str
    attributes: Mapping[str, Any]
    capacity: CapacitySummary | None
    capacity_ledger: CapacityLedger | None
    splice_summary: SpliceSummary | None
    evidence: tuple[EvidenceRef, ...]
    issues: tuple[QualityIssue, ...]


@dataclass(frozen=True)
class FibreCell(_RecordMixin):
    fibre_id: str
    global_no: int | None
    fibre_no: int
    service_state: str
    connection_state: str
    certainty: str
    available_for_design: bool


@dataclass(frozen=True)
class FibreTubeView(_RecordMixin):
    tube_no: int
    fibres: tuple[FibreCell, ...]


@dataclass(frozen=True)
class FibreMatrix(_RecordMixin):
    cable_code: str
    capacity: int | None
    tubes: tuple[FibreTubeView, ...]


@dataclass(frozen=True)
class CorridorView(_RecordMixin):
    cable_code: str
    corridor_id: str | None
    members: tuple[Any, ...]


@dataclass(frozen=True)
class CorridorSegmentView(_RecordMixin):
    segment_id: str
    geometry_wkb_hex: str
    length_m: float
    derivation: str
    status: str
    selected_member: CorridorSegmentMember
    members: tuple[CorridorSegmentMember, ...]


@dataclass(frozen=True)
class FibreAvailability(_RecordMixin):
    fibre_id: str
    tube_no: int
    fibre_no: int
    global_no: int | None
    service_state: str
    certainty: str


@dataclass(frozen=True)
class DesignAvailability(_RecordMixin):
    cable_code: str
    fibres: tuple[FibreAvailability, ...]
    excluded_reasons: tuple[str, ...]
    design_eligible: bool


class FibreTopologyQuery:
    def __init__(self, package: TopologyPackage):
        self.package = package
        self.dataset = package.dataset
        self._physical_graph = build_physical_graph(self.dataset)
        self._fibre_graph = build_fibre_graph(self.dataset)
        self._quality_issues = package.quality_issues or self.dataset.issues

    def overview(self, *, pm_code: str | None = None) -> TopologyOverview:
        edges = tuple(
            edge
            for edge in self._physical_graph.edges
            if pm_code is None or edge.ref_pm == pm_code
        )
        node_codes = sorted(
            {
                code
                for edge in edges
                for code in (edge.origin, edge.extremity)
                if code
            }
        )
        pm_codes = sorted(
            code
            for code in node_codes
            if code.upper().startswith("JAD-MAR-")
        )
        return TopologyOverview(
            project_code=self.dataset.project_code,
            dataset_id=self.dataset.dataset_id,
            publication_status=self.dataset.publication_status,
            selected_pm=pm_code,
            pm_nodes=tuple(NodeView(code) for code in pm_codes),
            nodes=tuple(NodeView(code) for code in node_codes),
            edges=edges,
            issue_count=len(self._quality_issues),
        )

    def search(self, text: str, *, limit: int = 50) -> tuple[SearchHit, ...]:
        needle = text.strip().casefold()
        if not needle or limit <= 0:
            return ()
        candidates: list[SearchHit] = []
        candidates.extend(
            SearchHit("CABLE", cable.cable_code, cable.cable_code)
            for cable in self.dataset.cables
        )
        node_codes = {
            code
            for cable in self.dataset.cables
            for code in (cable.origin, cable.extremity)
            if code
        } | set(self.dataset.node_attributes)
        candidates.extend(SearchHit("NODE", code, code) for code in node_codes)
        matches = [
            item for item in candidates if needle in item.object_code.casefold()
        ]
        kind_priority = {"CABLE": 0, "NODE": 1, "FIBRE": 2}

        def score(item: SearchHit) -> tuple[int, int, str]:
            code = item.object_code.casefold()
            match_class = 0 if code == needle else 1 if code.endswith(needle) else 2
            return match_class, kind_priority.get(item.object_kind, 9), item.object_code

        return tuple(sorted(matches, key=score)[:limit])

    def _issues_for(self, object_code: str) -> tuple[QualityIssue, ...]:
        return tuple(
            item
            for item in self._quality_issues
            if item.object_id == object_code
            or item.object_id.startswith(f"{object_code}:")
        )

    def object_details(self, object_code: str) -> ObjectDetails:
        cable = next(
            (item for item in self.dataset.cables if item.cable_code == object_code),
            None,
        )
        if cable is not None:
            return ObjectDetails(
                object_kind="CABLE",
                object_code=object_code,
                attributes=_to_record(cable),
                capacity=summarize_cable_capacity(self.dataset, object_code),
                capacity_ledger=summarize_capacity_ledger(self.dataset, object_code),
                splice_summary=None,
                evidence=self.dataset.evidence_for("cable", object_code),
                issues=self._issues_for(object_code),
            )
        node_codes = {
            code
            for item in self.dataset.cables
            for code in (item.origin, item.extremity)
            if code
        } | set(self.dataset.node_attributes)
        if object_code in node_codes:
            return ObjectDetails(
                object_kind="NODE",
                object_code=object_code,
                attributes=self.dataset.node_attributes.get(object_code, {}),
                capacity=None,
                capacity_ledger=None,
                splice_summary=summarize_boite_splices(self.dataset, object_code),
                evidence=self.dataset.evidence_for("node", object_code),
                issues=self._issues_for(object_code),
            )
        if object_code in self._fibre_graph.fibres_by_id:
            fibre = self._fibre_graph.fibres_by_id[object_code]
            return ObjectDetails(
                object_kind="FIBRE",
                object_code=object_code,
                attributes=_to_record(fibre),
                capacity=None,
                capacity_ledger=None,
                splice_summary=None,
                evidence=self.dataset.evidence_for("fibre", object_code),
                issues=self._issues_for(object_code),
            )
        raise KeyError(object_code)

    def fibre_matrix(self, cable_code: str) -> FibreMatrix:
        cable = next(
            (item for item in self.dataset.cables if item.cable_code == cable_code),
            None,
        )
        if cable is None:
            raise KeyError(cable_code)
        fibres_by_tube: dict[int, list[FibreCell]] = {}
        for fibre in self.dataset.fibres:
            if fibre.cable_code != cable_code:
                continue
            fibres_by_tube.setdefault(fibre.tube_no, []).append(
                FibreCell(
                    fibre_id=fibre.fibre_id,
                    global_no=fibre.global_no,
                    fibre_no=fibre.fibre_no,
                    service_state=fibre.service_state.value,
                    connection_state=fibre.connection_state.value,
                    certainty=fibre.certainty.value,
                    available_for_design=fibre.is_available_for_design,
                )
            )
        return FibreMatrix(
            cable_code=cable_code,
            capacity=cable.capacity,
            tubes=tuple(
                FibreTubeView(
                    tube_no=tube_no,
                    fibres=tuple(sorted(items, key=lambda item: item.fibre_no)),
                )
                for tube_no, items in sorted(fibres_by_tube.items())
            ),
        )

    def trace(self, fibre_id: str, *, direction: str = "BOTH") -> TraceResult:
        return trace_fibre(self._fibre_graph, fibre_id, direction=direction.upper())

    def corridor(self, cable_code: str) -> CorridorView:
        membership = next(
            (
                item
                for item in self.dataset.corridor_members
                if item.cable_code == cable_code
            ),
            None,
        )
        if membership is None:
            return CorridorView(cable_code, None, ())
        return CorridorView(
            cable_code,
            membership.corridor_id,
            find_corridor_members(self.dataset, membership.corridor_id),
        )

    def capacity_ledger(self, cable_code: str) -> CapacityLedger:
        return summarize_capacity_ledger(self.dataset, cable_code)

    def corridor_segments(self, cable_code: str) -> tuple[CorridorSegmentView, ...]:
        if not any(item.cable_code == cable_code for item in self.dataset.cables):
            raise KeyError(cable_code)
        segments_by_id = {
            item.segment_id: item for item in self.dataset.corridor_segments
        }
        members_by_segment: dict[str, list[CorridorSegmentMember]] = {}
        selected_members = []
        for member in self.dataset.corridor_segment_members:
            members_by_segment.setdefault(member.segment_id, []).append(member)
            if member.cable_code == cable_code:
                selected_members.append(member)
        views = []
        for selected in selected_members:
            segment = segments_by_id.get(selected.segment_id)
            if segment is None:
                continue
            views.append(
                CorridorSegmentView(
                    segment_id=segment.segment_id,
                    geometry_wkb_hex=segment.geometry_wkb_hex,
                    length_m=segment.length_m,
                    derivation=segment.derivation,
                    status=segment.status.value,
                    selected_member=selected,
                    members=tuple(
                        sorted(
                            members_by_segment.get(segment.segment_id, ()),
                            key=lambda item: item.cable_code,
                        )
                    ),
                )
            )
        return tuple(
            sorted(
                views,
                key=lambda item: (
                    min(
                        item.selected_member.start_measure,
                        item.selected_member.end_measure,
                    ),
                    item.segment_id,
                ),
            )
        )

    def quality(
        self,
        *,
        severity: str | None = None,
        code: str | None = None,
        object_kind: str | None = None,
        pm_code: str | None = None,
        blocks_design: bool | None = None,
    ) -> tuple[QualityIssue, ...]:
        blocking_codes = {
            "CABLE_USAGE_EXCEEDS_CAPACITY",
            "CONNECTION_LEDGER_UNBALANCED",
            "FIBRE_OUTSIDE_CAPACITY",
            "FIBRE_STATE_COVERAGE_INCOMPLETE",
            "MULTIPLE_CONFIRMED_SPLICES",
            "SERVICE_LEDGER_UNBALANCED",
        }
        cables_by_code = {item.cable_code: item for item in self.dataset.cables}

        def issue_pm(issue: QualityIssue) -> str | None:
            cable = next(
                (
                    item
                    for key, item in cables_by_code.items()
                    if issue.object_id == key or issue.object_id.startswith(f"{key}:")
                ),
                None,
            )
            if cable is not None:
                return cable.ref_pm
            value = self.dataset.node_attributes.get(issue.object_id, {}).get("REF_PM")
            return str(value) if value else None

        result = []
        for issue in self._quality_issues:
            if severity and issue.severity.casefold() != severity.casefold():
                continue
            if code and issue.code.casefold() != code.casefold():
                continue
            if object_kind and issue.object_kind.casefold() != object_kind.casefold():
                continue
            if pm_code and issue_pm(issue) != pm_code:
                continue
            is_blocking = issue.severity.upper() == "ERROR" or issue.code in blocking_codes
            if blocks_design is not None and is_blocking is not blocks_design:
                continue
            result.append(issue)
        return tuple(sorted(result, key=lambda item: item.issue_id))

    def design_availability(self, cable_code: str) -> DesignAvailability:
        if not any(item.cable_code == cable_code for item in self.dataset.cables):
            raise KeyError(cable_code)
        fibres = tuple(
            item for item in self.dataset.fibres if item.cable_code == cable_code
        )
        eligible = tuple(
            FibreAvailability(
                fibre_id=item.fibre_id,
                tube_no=item.tube_no,
                fibre_no=item.fibre_no,
                global_no=item.global_no,
                service_state=item.service_state.value,
                certainty=item.certainty.value,
            )
            for item in fibres
            if item.is_available_for_design
        )
        excluded: set[str] = set()
        for item in fibres:
            if item.is_available_for_design:
                continue
            if item.service_state.value != "AVAILABLE_CONFIRMED":
                excluded.add(item.service_state.value)
            if item.certainty.value != "CONFIRMED":
                excluded.add(item.certainty.value)
        return DesignAvailability(
            cable_code=cable_code,
            fibres=tuple(sorted(eligible, key=lambda item: item.fibre_id)),
            excluded_reasons=tuple(sorted(excluded)),
            design_eligible=bool(eligible),
        )
