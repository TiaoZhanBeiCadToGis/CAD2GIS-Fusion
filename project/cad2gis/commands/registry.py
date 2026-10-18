"""Frozen P0 catalog and per-command input schemas (no handlers/algorithms)."""
from __future__ import annotations

from typing import Literal, Protocol
from uuid import UUID

from pydantic import ConfigDict, Field, JsonValue, StrictBool, StrictStr, model_validator

from cad2gis.scene.models import Geometry, Text
from .models import (
    CommandDescriptor, CommandExecution, CommandRequest, CommandResult,
    SelectionContext, WireModel,
)
from .payloads import ExecutionData, PREVIEW_PAYLOADS, READ_PAYLOADS, PreviewData
from .schema import portable_schema


class NoParameters(WireModel):
    pass


class PageParameters(WireModel):
    offset: int = Field(default=0, ge=0, strict=True)
    limit: int = Field(default=50, ge=1, le=100, strict=True)


class DefineAOI(WireModel):
    aoi: Geometry
    crs: Text


class AdminParameters(WireModel):
    query: Text | None = None


class FetchParameters(WireModel):
    provider: Literal["OSM", "LOCAL"] = "OSM"


class ImportParameters(WireModel):
    role: Literal["roads", "buildings", "admin"]
    source_ref: Text


class BuildPackageParameters(WireModel):
    admin_area_uuid: UUID | None = None
    confirm_admin: StrictBool = False
    mapping_ref: Text | None = None
    source_uuids: list[UUID] = Field(default_factory=list)
    model_config = ConfigDict(json_schema_extra={"allOf": [{
        "if": {"required": ["confirm_admin"], "properties": {"confirm_admin": {"const": True}}},
        "then": {"required": ["admin_area_uuid"], "properties": {"admin_area_uuid": {"type": "string"}}},
    }]})

    @model_validator(mode="after")
    def confirmed_area(self):
        if self.confirm_admin and self.admin_area_uuid is None:
            raise ValueError("admin confirmation requires selected area")
        return self


class TraceParameters(WireModel):
    object_uuid: UUID
    level: Literal["OBJECT", "NETWORK", "FIBRE"] = "OBJECT"


class CorridorParameters(WireModel):
    corridor_uuid: UUID


class GapParameters(WireModel):
    gap_uuids: list[UUID] = Field(default_factory=list)


class CompareParameters(WireModel):
    candidate_uuids: list[UUID] = Field(min_length=2, max_length=100)


class CandidateParameters(WireModel):
    candidate_uuid: UUID


def _review_schema(schema):
    schema["allOf"] = [
        {"if": {"properties": {"action": {"const": "MODIFY"}}},
         "then": {"required": ["proposed_changes"], "properties": {"proposed_changes": {"minProperties": 1}}}},
        {"if": {"properties": {"action": {"const": "NEEDS_INFORMATION"}}},
         "then": {"required": ["missing_information", "responsible_role"], "properties": {
             "missing_information": {"minItems": 1}, "responsible_role": {"type": "string"}}}},
        {"if": {"properties": {"action": {"const": "UNDO"}}},
         "then": {"required": ["decision_id"], "properties": {"decision_id": {"type": "string"}}}},
    ]


class ReviewParameters(CandidateParameters):
    model_config = ConfigDict(json_schema_extra=_review_schema)
    action: Literal["ACCEPT", "MODIFY", "REJECT", "NEEDS_INFORMATION", "UNDO"]
    reason: Text
    proposed_changes: dict[StrictStr, JsonValue] = Field(default_factory=dict)
    missing_information: list[Text] = Field(default_factory=list)
    responsible_role: Text | None = None
    decision_id: Text | None = None

    @model_validator(mode="after")
    def action_fields(self):
        if self.action == "MODIFY" and not self.proposed_changes:
            raise ValueError("MODIFY requires proposed_changes")
        if self.action == "NEEDS_INFORMATION" and (not self.missing_information or self.responsible_role is None):
            raise ValueError("NEEDS_INFORMATION requires missing_information and responsible_role")
        if self.action == "UNDO" and self.decision_id is None:
            raise ValueError("UNDO requires decision_id")
        return self


class FreezeParameters(WireModel):
    candidate_uuids: list[UUID] = Field(min_length=1, max_length=100)
    reason: Text


# ID, risk, Agent exposure, capability, CRS precondition, parameter model.
_CATALOG = (
    ("scene.define_aoi", "WRITE", "NONE", "scene.prepare", False, DefineAOI),
    ("scene.resolve_admin_area", "PREVIEW", "PREVIEW", "scene.prepare", True, AdminParameters),
    ("scene.fetch_roads", "WRITE", "NONE", "scene.context_import", True, FetchParameters),
    ("scene.fetch_buildings", "WRITE", "NONE", "scene.context_import", True, FetchParameters),
    ("scene.import_context_data", "WRITE", "NONE", "scene.context_import", False, ImportParameters),
    ("scene.audit_sources", "READ", "READ", "scene.audit", False, NoParameters),
    ("scene.build_package", "WRITE", "NONE", "scene.package", True, BuildPackageParameters),
    ("project.check_readiness", "READ", "READ", "project.read", False, NoParameters),
    ("selection.inspect", "READ", "READ", "objects.read", False, PageParameters),
    ("cad.audit", "READ", "READ", "cad.audit", False, NoParameters),
    ("mapping.inspect", "READ", "READ", "mapping.read", False, NoParameters),
    ("conversion.preview", "PREVIEW", "PREVIEW", "conversion.preview", True, NoParameters),
    ("topology.assemble_preview", "PREVIEW", "PREVIEW", "topology.preview", True, NoParameters),
    ("gap.list", "READ", "READ", "issues.read", False, PageParameters),
    ("gap.generate_candidates", "PREVIEW", "PREVIEW", "gap.preview", True, GapParameters),
    ("trace.run", "READ", "READ", "trace.read", False, TraceParameters),
    ("corridor.expand_display", "READ", "READ", "corridor.read", False, CorridorParameters),
    ("design.check_readiness", "READ", "READ", "design.read", False, NoParameters),
    ("design.generate_portfolio", "PREVIEW", "PREVIEW", "design.preview", True, GapParameters),
    ("design.compare_candidates", "READ", "READ", "design.read", False, CompareParameters),
    ("design.preview_impact", "PREVIEW", "PREVIEW", "design.preview", True, CandidateParameters),
    ("review.preview_decision", "PREVIEW", "PREVIEW", "review.preview", False, ReviewParameters),
    ("review.apply_decision", "WRITE", "NONE", "review.write", False, ReviewParameters),
    ("validation.run", "READ", "READ", "validation.read", False, NoParameters),
    ("draft.freeze", "WRITE", "NONE", "draft.freeze", False, FreezeParameters),
)
COMMAND_IDS = tuple(row[0] for row in _CATALOG)
PARAMETER_MODELS = {row[0]: row[5] for row in _CATALOG}


def descriptors() -> list[CommandDescriptor]:
    return [CommandDescriptor(command_id=key, label_key=f"command.{key}", risk=risk,
                              agent_exposure=exposure, capability=capability,
                              requires_crs=crs, parameters_schema=portable_schema(model.model_json_schema()),
                              result_data_schema=portable_schema(READ_PAYLOADS.get(key, PREVIEW_PAYLOADS.get(key, PreviewData)).model_json_schema()),
                              execution_data_schema=portable_schema(ExecutionData.model_json_schema()) if risk == "WRITE" else None)
            for key, risk, exposure, capability, crs, model in _CATALOG]


class CommandProvider(Protocol):
    """Adapters supply trusted channel/actor identity; JSON claims are not auth."""
    def describe(self) -> list[CommandDescriptor]: ...
    def context(self) -> SelectionContext: ...
    def request(self, request: CommandRequest | dict) -> CommandResult: ...
    def preview(self, request: CommandRequest | dict) -> CommandResult: ...
    def execute(self, execution: CommandExecution | dict) -> CommandResult: ...
    def result(self, execution_id: UUID) -> CommandResult | None: ...
