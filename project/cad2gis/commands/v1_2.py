"""Opt-in scene/context READ extension; 1.0 and 1.1 remain frozen."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from cad2gis.scene.models import (
    AdminAreaRecord,
    ContextFeature,
    EvidenceRecord,
    IssueRecord,
    Revision,
    SceneManifest,
    SourceRecord,
)

from . import v1_1
from .models import WireModel
from .registry import NoParameters, PageParameters
from .schema import portable_schema


class CommandRequestV1_2(v1_1.CommandRequestV1_1):
    contract_version: Literal["1.2"] = "1.2"


class CommandResultV1_2(v1_1.CommandResultV1_1):
    contract_version: Literal["1.2"] = "1.2"


class CommandDescriptorV1_2(v1_1.CommandDescriptorV1_1):
    contract_version: Literal["1.2"] = "1.2"


class CommandExecutionV1_2(v1_1.CommandExecutionV1_1):
    contract_version: Literal["1.2"] = "1.2"
    request: CommandRequestV1_2


class ContextParameters(PageParameters):
    role: Literal["roads", "buildings", "admin"] | None = None
    stage: Literal["RAW", "NORMALIZED"] | None = None
    source_uuid: UUID | None = None


class ContextDetailsParameters(WireModel):
    feature_uuid: UUID


class SceneCounts(WireModel):
    context_raw: Revision
    context_normalized: Revision
    engineering_objects: Revision
    admin_candidates: Revision
    issues: Revision


class SceneData(WireModel):
    manifest: SceneManifest
    revision: Revision
    counts: SceneCounts


class ContextListData(WireModel):
    items: list[ContextFeature]


class ContextDetailsData(WireModel):
    feature: ContextFeature
    raw_feature: ContextFeature | None = None
    source: SourceRecord
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    issues: list[IssueRecord] = Field(default_factory=list)
    admin_areas: list[AdminAreaRecord] = Field(default_factory=list)


SCENE_PARAMETERS = {
    "scene.inspect": NoParameters,
    "context.inspect": ContextParameters,
    "context.details": ContextDetailsParameters,
}
PARAMETER_MODELS = {**v1_1.PARAMETER_MODELS, **SCENE_PARAMETERS}
READ_PAYLOADS = {
    **v1_1.READ_PAYLOADS,
    "scene.inspect": SceneData,
    "context.inspect": ContextListData,
    "context.details": ContextDetailsData,
}


def descriptors():
    rows = []
    for descriptor in v1_1.descriptors():
        record = descriptor.to_record()
        record["contract_version"] = "1.2"
        rows.append(CommandDescriptorV1_2.model_validate(record))
    for key, parameters in SCENE_PARAMETERS.items():
        rows.append(
            CommandDescriptorV1_2(
                command_id=key,
                label_key=f"command.{key}",
                risk="READ",
                agent_exposure="READ",
                capability="scene.read",
                parameters_schema=portable_schema(parameters.model_json_schema()),
                result_data_schema=portable_schema(
                    READ_PAYLOADS[key].model_json_schema()
                ),
            )
        )
    return rows
