"""Static negotiated 1.8 contract assets, independent of runtime algorithms."""

from .archive_models import (
    ExportedWorkingSnapshot,
    FrozenWorkingSnapshot,
    IdentityMapping,
)
from .schema import portable_schema
from .v1_8 import (
    EXECUTION_PAYLOADS,
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    BatchReviewItem,
    BatchReviewParameters,
    CommandDescriptorV1_8,
    CommandExecutionV1_8,
    CommandPreviewV1_8,
    CommandReceiptV1_8,
    CommandRequestV1_8,
    CommandResultV1_8,
    RegenerateWorkingParameters,
    descriptors,
)


def schema_assets():
    models = {
        model.__name__: model
        for model in [
            FrozenWorkingSnapshot,
            ExportedWorkingSnapshot,
            IdentityMapping,
            RegenerateWorkingParameters,
            BatchReviewItem,
            BatchReviewParameters,
            *READ_PAYLOADS.values(),
            *PREVIEW_PAYLOADS.values(),
            *EXECUTION_PAYLOADS.values(),
            CommandDescriptorV1_8,
            CommandExecutionV1_8,
            CommandPreviewV1_8,
            CommandReceiptV1_8,
            CommandRequestV1_8,
            CommandResultV1_8,
            RegenerateWorkingParameters,
            BatchReviewItem,
            BatchReviewParameters,
        ]
    }
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.8:{name}",
            }
        )
        assets[f"cad2gis/commands/schemas/v1_8/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_8/catalog.json"] = {
        "contract_version": "1.8",
        "scope": "EFFECTIVE_GENERATION_AND_COORDINATED_BATCH_RECOVERY",
        "commands": [row.to_record() for row in descriptors()],
    }
    return assets
