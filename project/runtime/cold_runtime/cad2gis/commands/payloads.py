"""Command-specific data payloads; failures use CommandError instead."""
from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue, StrictBool, StrictStr

from cad2gis.scene.models import ContextFeature, EngineeringObject, IssueRecord, Revision, SceneManifest, SourceRecord, Text
from .models import ValidationSummary, WireModel


class CandidateMetrics(WireModel):
    new_length_m: float = Field(ge=0)
    reuse_length_m: float = Field(ge=0)


class CandidateSummary(WireModel):
    candidate_uuid: UUID
    objective: Text
    route_segment_uuids: list[UUID]
    object_uuids: list[UUID]
    evidence_uuids: list[UUID]
    metrics: CandidateMetrics
    constraint_status: Literal["PASS", "FAIL", "UNVERIFIABLE"]
    sample_kind: Literal["REAL", "SYNTHETIC_TEST"]


class ReadinessData(WireModel):
    ready: StrictBool
    project_uuid: UUID
    scene_uuid: UUID
    revision: Revision
    project_crs: Text | None
    publication_status: Literal["NOT_PUBLISHED"]
    frozen: StrictBool
    missing_items: list[Text]
    validation: ValidationSummary
    implementation: Literal["MOCK_ONLY", "REAL"]


class ObjectListData(WireModel):
    items: list[EngineeringObject]


class IssueListData(WireModel):
    items: list[IssueRecord]


class SourceAuditData(WireModel):
    sources: list[SourceRecord]
    audit_status: Literal["PASS", "FAIL", "UNVERIFIABLE"]


class CadAuditData(WireModel):
    audit_status: Literal["PASS", "FAIL", "UNVERIFIABLE"]
    losses: list[Text]
    physical_partition_confirmed: StrictBool


class MappingData(ObjectListData):
    mapping_status: Literal["PASS", "FAIL", "UNVERIFIABLE"]


class TraceData(WireModel):
    object_uuid: UUID
    level: Literal["OBJECT", "NETWORK", "FIBRE"]
    status: Literal["PASS", "FAIL", "UNVERIFIABLE"]
    stop_reason: Text | None
    visited_uuids: list[UUID]
    inferred_connections: list[UUID]


class CorridorData(WireModel):
    corridor_uuid: UUID
    temporary: StrictBool
    cable_uuids: list[UUID]
    cleanup_required: StrictBool


class CandidateListData(WireModel):
    candidates: list[CandidateSummary]
    algorithm_status: Literal["MOCK_ONLY", "REAL"]


class PreviewData(CandidateListData):
    parameters: dict[StrictStr, JsonValue]


class ScenePreviewData(PreviewData):
    scene_manifest: SceneManifest
    context: list[ContextFeature]
    import_status: Literal["MOCK_ONLY", "READY", "FAILED"]


class ValidationData(WireModel):
    validation: ValidationSummary
    issues: list[IssueRecord]


class ExecutionData(WireModel):
    simulated: StrictBool
    domain_write_performed: StrictBool


READ_PAYLOADS = {
    "scene.audit_sources": SourceAuditData, "project.check_readiness": ReadinessData,
    "selection.inspect": ObjectListData, "cad.audit": CadAuditData, "mapping.inspect": MappingData,
    "gap.list": IssueListData, "trace.run": TraceData, "corridor.expand_display": CorridorData,
    "design.check_readiness": ReadinessData, "design.compare_candidates": CandidateListData,
    "validation.run": ValidationData,
}

PREVIEW_PAYLOADS = {key: ScenePreviewData for key in (
    "scene.define_aoi", "scene.resolve_admin_area", "scene.fetch_roads",
    "scene.fetch_buildings", "scene.import_context_data", "scene.build_package",
)}
