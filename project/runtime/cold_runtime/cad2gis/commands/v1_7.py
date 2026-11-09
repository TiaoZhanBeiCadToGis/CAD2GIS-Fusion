"""Opt-in explicit identity references and complete logical working archives."""

from typing import Literal
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from cad2gis.scene.models import Digest, Revision, Text

from . import v1_6
from .archive_models import IdentityMapping, validate_output_name
from .models import WireModel
from .schema import portable_schema
from .v1_5 import ReviewExecutionData, ReviewPreviewData


class CommandRequestV1_7(v1_6.CommandRequestV1_6):
    contract_version: Literal["1.7"] = "1.7"


class CommandPreviewV1_7(v1_6.CommandPreviewV1_6):
    contract_version: Literal["1.7"] = "1.7"


class CommandReceiptV1_7(v1_6.CommandReceiptV1_6):
    contract_version: Literal["1.7"] = "1.7"


class CommandResultV1_7(v1_6.CommandResultV1_6):
    contract_version: Literal["1.7"] = "1.7"
    preview: CommandPreviewV1_7 | None = None
    receipt: CommandReceiptV1_7 | None = None


class CommandDescriptorV1_7(v1_6.CommandDescriptorV1_6):
    contract_version: Literal["1.7"] = "1.7"


class CommandExecutionV1_7(v1_6.CommandExecutionV1_6):
    contract_version: Literal["1.7"] = "1.7"
    request: CommandRequestV1_7


class MappedConversionParameters(v1_6.ArtifactCommitParameters):
    identity_mappings: list[IdentityMapping] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def unique(self):
        if len({x.source_uuid for x in self.identity_mappings}) != len(
            self.identity_mappings
        ) or len({x.target_uuid for x in self.identity_mappings}) != len(
            self.identity_mappings
        ):
            raise ValueError("identity mapping must be one-to-one")
        return self


class FreezeSnapshotParameters(WireModel):
    reason: Text


class ExportSnapshotParameters(FreezeSnapshotParameters):
    snapshot_ref: UUID
    content_digest: Digest
    output_name: Text = Field(max_length=120)

    @field_validator("output_name")
    @classmethod
    def safe_name(cls, value):
        return validate_output_name(value)


class ArchivePreviewData(ReviewPreviewData):
    actual_command_id: Literal[
        "conversion.commit_mapped_working_copy",
        "working.freeze_snapshot",
        "working.export_snapshot",
    ]


class MappedExecutionData(v1_6.WorkingExecutionData):
    identity_mapping_count: Revision


class SnapshotExecutionData(ReviewExecutionData):
    snapshot_ref: UUID
    content_digest: Digest
    input_revision: Revision
    object_count: Revision
    topology_count: Revision
    locked_object_count: Revision
    identity_mapping_count: Revision
    execution_receipt_count: Revision
    snapshot_validation_status: Literal["PASS", "FAIL", "UNVERIFIABLE"]
    recompute_status: Literal[
        "REQUIRED", "PASS", "FAIL", "UNVERIFIABLE", "NOT_REQUESTED"
    ]
    missing_items: list[Text]


class ExportExecutionData(SnapshotExecutionData):
    output_name: Text
    file_sha256: Digest


ARCHIVE_PARAMETERS = {
    "conversion.commit_mapped_working_copy": MappedConversionParameters,
    "working.freeze_snapshot": FreezeSnapshotParameters,
    "working.export_snapshot": ExportSnapshotParameters,
}
PARAMETER_MODELS = {**v1_6.PARAMETER_MODELS, **ARCHIVE_PARAMETERS}
READ_PAYLOADS = {**v1_6.READ_PAYLOADS}
PREVIEW_PAYLOADS = {
    **v1_6.PREVIEW_PAYLOADS,
    **dict.fromkeys(ARCHIVE_PARAMETERS, ArchivePreviewData),
}
EXECUTION_PAYLOADS = {
    **v1_6.EXECUTION_PAYLOADS,
    "conversion.commit_mapped_working_copy": MappedExecutionData,
    "working.freeze_snapshot": SnapshotExecutionData,
    "working.export_snapshot": ExportExecutionData,
}


def descriptors():
    rows = [
        CommandDescriptorV1_7.model_validate(
            x.to_record() | {"contract_version": "1.7"}
        )
        for x in v1_6.descriptors()
    ]
    for key, model in ARCHIVE_PARAMETERS.items():
        rows.append(
            CommandDescriptorV1_7(
                command_id=key,
                label_key="command." + key,
                risk="WRITE",
                agent_exposure="NONE",
                capability="review.working_archive",
                requires_crs=key == "conversion.commit_mapped_working_copy",
                parameters_schema=portable_schema(model.model_json_schema()),
                result_data_schema=portable_schema(
                    ArchivePreviewData.model_json_schema()
                ),
                execution_data_schema=portable_schema(
                    EXECUTION_PAYLOADS[key].model_json_schema()
                ),
            )
        )
    return rows
