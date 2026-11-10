"""Detached working overlays; the execution store is their only publication point."""

from pydantic import Field, JsonValue

from cad2gis.commands.models import ValidationSummary, WireModel
from cad2gis.commands.payloads import CadAuditData
from cad2gis.commands.real import ReadSnapshot
from cad2gis.scene.models import (
    Digest,
    EngineeringObject,
    EvidenceRecord,
    IssueRecord,
    SourceRecord,
    Text,
    TopologyRelation,
)
from cad2gis.scene.service import SceneError


class ProjectCrsConfirmation(WireModel):
    project_crs: Text
    confirmed_by: Text
    provenance_ref: Text
    evidence_digest: Digest


class WorkingState(WireModel):
    objects: list[EngineeringObject] = Field(default_factory=list)
    topology: list[TopologyRelation] = Field(default_factory=list)
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    issues: list[IssueRecord] = Field(default_factory=list)
    sources: list[SourceRecord] = Field(default_factory=list)
    imports: dict[str, JsonValue] = Field(default_factory=dict)
    locks: dict[str, JsonValue] = Field(default_factory=dict)
    dirty_uuids: list[str] = Field(default_factory=list)
    recomputation: dict[str, JsonValue] | None = None
    stage_reviews: dict[str, JsonValue] = Field(default_factory=dict)
    scene_context: dict[str, JsonValue] | None = None

    def to_record(self):
        value = super().to_record()
        if not self.stage_reviews:
            value.pop("stage_reviews")
        if self.scene_context is None:
            value.pop("scene_context")
        return value


def state_of(snapshot):
    return WorkingState.model_validate(snapshot.source_binding.get("working_state", {}))


def overlay(source, state):
    result = source.model_copy(deep=True)
    if state.scene_context is not None:
        from .scene_state import overlay_scene

        result = overlay_scene(result, state.scene_context)
    existing_ids = {
        result.package.manifest.project_uuid,
        result.package.manifest.scene_uuid,
        *result.package.receipt_uuids,
        *(x.source_uuid for x in result.package.manifest.sources),
        *(x.fw_uuid for x in result.package.manifest.admin_areas),
    }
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
        existing_ids.update(x.fw_uuid for x in getattr(result.package, name))
    incoming_ids = [
        x.fw_uuid
        for name in ("objects", "topology", "evidence", "issues")
        for x in getattr(state, name)
    ]
    incoming_ids.extend(x.source_uuid for x in state.sources)
    if len(set(incoming_ids)) != len(incoming_ids) or existing_ids & set(incoming_ids):
        raise SceneError("VERSION_CONFLICT", reason="WORKING_UUID_COLLISION")
    for name in ("objects", "topology", "evidence", "issues"):
        existing = {str(x.fw_uuid) for x in getattr(result.package, name)}
        rows = getattr(state, name)
        if any(str(x.fw_uuid) in existing for x in rows):
            raise SceneError("VERSION_CONFLICT", reason="WORKING_UUID_COLLISION")
        getattr(result.package, name).extend(x.model_copy(deep=True) for x in rows)
    source_ids = {x.source_uuid for x in result.package.manifest.sources}
    if any(x.source_uuid in source_ids for x in state.sources):
        raise SceneError("VERSION_CONFLICT", reason="WORKING_SOURCE_UUID_COLLISION")
    result.package.manifest.sources.extend(
        x.model_copy(deep=True) for x in state.sources
    )
    result.source_binding["working_state"] = state.to_record()
    imported_missing = set()
    for record in state.imports.values():
        if isinstance(record, dict) and isinstance(record.get("missing_items"), list):
            imported_missing.update(
                x for x in record["missing_items"] if isinstance(x, str)
            )
    result.package.manifest.missing_items = sorted(
        set(result.package.manifest.missing_items) | imported_missing
    )
    audits = [
        CadAuditData.model_validate(record["cad_audit"])
        for record in state.imports.values()
        if isinstance(record, dict) and record.get("cad_audit") is not None
    ]
    if result.cad_audit is not None:
        audits.append(result.cad_audit)
    if audits:
        result.cad_audit = CadAuditData(
            audit_status="FAIL"
            if any(x.audit_status == "FAIL" for x in audits)
            else "UNVERIFIABLE",
            losses=sorted({loss for audit in audits for loss in audit.losses}),
            physical_partition_confirmed=False,
        )
    result.project_missing_items = sorted(
        set(result.project_missing_items) | imported_missing
    )
    result.design_missing_items = sorted(
        set(result.design_missing_items) | imported_missing
    )
    blockers = sum(x.blocks_publication for x in result.package.issues)
    for name in ("project_validation", "design_validation"):
        prior = getattr(result, name)
        count = max(blockers, prior.blocking_count)
        setattr(
            result,
            name,
            ValidationSummary(
                status="FAIL" if count or prior.status == "FAIL" else "UNVERIFIABLE",
                blocking_count=count,
                issue_uuids=sorted(
                    {*prior.issue_uuids, *(x.fw_uuid for x in result.package.issues)},
                    key=str,
                ),
            ),
        )
    if state.dirty_uuids:
        result.package.manifest.missing_items = sorted(
            set(result.package.manifest.missing_items)
            | {"WORKING_DESIGN_RECOMPUTE_REQUIRED"}
        )
    return ReadSnapshot.model_validate(result.to_record())
