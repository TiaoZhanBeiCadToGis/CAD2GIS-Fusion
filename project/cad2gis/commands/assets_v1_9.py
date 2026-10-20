"""Portable negotiated incremental contracts, without runtime algorithms."""

from .archive_models import (
    ExportedWorkingSnapshot,
    FrozenWorkingSnapshot,
    IdentityMapping,
)
from .schema import portable_schema
from .v1_8 import BatchReviewItem, BatchReviewParameters, RegenerateWorkingParameters
from .v1_9 import (
    EXECUTION_PAYLOADS,
    GENERATION_READ_COMMANDS,
    INCREMENTAL_PARAMETERS,
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    CommandDescriptorV1_9,
    CommandExecutionV1_9,
    CommandPreviewV1_9,
    CommandReceiptV1_9,
    CommandRequestV1_9,
    CommandResultV1_9,
    GenerationCandidateData,
    GenerationStageReference,
    StageDecisionRecord,
    descriptors,
)


def schema_assets():
    models = {model.__name__: model for model in [
        FrozenWorkingSnapshot, ExportedWorkingSnapshot, IdentityMapping,
        BatchReviewItem, BatchReviewParameters, RegenerateWorkingParameters,
        GenerationCandidateData, GenerationStageReference, StageDecisionRecord,
        *INCREMENTAL_PARAMETERS.values(), *GENERATION_READ_COMMANDS.values(),
        *READ_PAYLOADS.values(), *PREVIEW_PAYLOADS.values(),
        *EXECUTION_PAYLOADS.values(), CommandDescriptorV1_9, CommandExecutionV1_9,
        CommandPreviewV1_9, CommandReceiptV1_9, CommandRequestV1_9, CommandResultV1_9,
    ]}
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update({"$schema": "https://json-schema.org/draft/2020-12/schema",
                       "$id": f"urn:fiberweave:g1:1.9:{name}"})
        assets[f"cad2gis/commands/schemas/v1_9/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_9/catalog.json"] = {
        "contract_version": "1.9", "scope": "STAGE_CHOICES_PERSISTED_RELEASES_AND_INCREMENTAL_COPIES",
        "commands": [row.to_record() for row in descriptors()],
    }
    return assets
