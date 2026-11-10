"""Opt-in conversion preview contract; independent of product release versions."""

from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field, StrictInt, model_validator

from cad2gis.scene.models import EIGHT_LAYERS, Digest, Revision, Text

from . import v1_2
from .models import CommandPreview, WireModel
from .payloads import CadAuditData
from .schema import portable_schema
from .v1_1 import _read_result_schema


class CommandRequestV1_3(v1_2.CommandRequestV1_2):
    contract_version: Literal["1.3"] = "1.3"


class CommandPreviewV1_3(CommandPreview):
    contract_version: Literal["1.3"] = "1.3"
    artifact_binding_sha256: Digest


def _preview_result_schema(schema):
    _read_result_schema(schema)
    schema["allOf"].append(
        {
            "if": {"properties": {"status": {"const": "PREVIEW"}}},
            "then": {
                "required": ["sample_kind", "input_role"],
                "properties": {
                    "sample_kind": {"type": "string"},
                    "input_role": {"type": "string"},
                },
            },
        }
    )


class CommandResultV1_3(v1_2.CommandResultV1_2):
    model_config = ConfigDict(json_schema_extra=_preview_result_schema)
    contract_version: Literal["1.3"] = "1.3"
    preview: CommandPreviewV1_3 | None = None

    @model_validator(mode="after")
    def preview_classification(self):
        if self.status == "PREVIEW" and (
            self.sample_kind is None or self.input_role is None
        ):
            raise ValueError("real preview requires sample classification")
        return self


class CommandDescriptorV1_3(v1_2.CommandDescriptorV1_2):
    contract_version: Literal["1.3"] = "1.3"


class CommandExecutionV1_3(v1_2.CommandExecutionV1_2):
    contract_version: Literal["1.3"] = "1.3"
    request: CommandRequestV1_3


class ConversionParameters(WireModel):
    source_ref: Text
    timeout_seconds: StrictInt = Field(default=120, ge=1, le=1800)


class ConversionPreviewData(WireModel):
    artifact_ref: UUID
    artifact_manifest_sha256: Digest
    business_digest: Digest
    source_sha256: Digest
    config_digest: Digest
    layer_counts: dict[Text, Revision]
    audit: CadAuditData
    missing_items: list[Text]
    publication_status: Literal["NOT_PUBLISHED"] = "NOT_PUBLISHED"

    @model_validator(mode="after")
    def eight_layers(self):
        if set(self.layer_counts) != set(EIGHT_LAYERS):
            raise ValueError("eight layer count entries required")
        return self


PARAMETER_MODELS = {**v1_2.PARAMETER_MODELS, "conversion.preview": ConversionParameters}
READ_PAYLOADS = v1_2.READ_PAYLOADS
PREVIEW_PAYLOADS = {"conversion.preview": ConversionPreviewData}


def descriptors():
    rows = []
    for descriptor in v1_2.descriptors():
        record = descriptor.to_record()
        record["contract_version"] = "1.3"
        if descriptor.command_id == "conversion.preview":
            record.update(
                parameters_schema=portable_schema(
                    ConversionParameters.model_json_schema()
                ),
                result_data_schema=portable_schema(
                    ConversionPreviewData.model_json_schema()
                ),
            )
        rows.append(CommandDescriptorV1_3.model_validate(record))
    return rows
