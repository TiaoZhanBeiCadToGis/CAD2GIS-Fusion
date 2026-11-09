"""Static negotiated 1.7 contract assets, independent of runtime algorithms."""

from .archive_models import (
    ExportedWorkingSnapshot,
    FrozenWorkingSnapshot,
    IdentityMapping,
)
from .schema import portable_schema
from .v1_7 import (
    EXECUTION_PAYLOADS,
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    CommandDescriptorV1_7,
    CommandExecutionV1_7,
    CommandPreviewV1_7,
    CommandReceiptV1_7,
    CommandRequestV1_7,
    CommandResultV1_7,
    descriptors,
)


def schema_assets():
    models = {
        model.__name__: model
        for model in [
            FrozenWorkingSnapshot,
            ExportedWorkingSnapshot,
            IdentityMapping,
            *READ_PAYLOADS.values(),
            *PREVIEW_PAYLOADS.values(),
            *EXECUTION_PAYLOADS.values(),
            CommandDescriptorV1_7,
            CommandExecutionV1_7,
            CommandPreviewV1_7,
            CommandReceiptV1_7,
            CommandRequestV1_7,
            CommandResultV1_7,
        ]
    }
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.7:{name}",
            }
        )
        assets[f"cad2gis/commands/schemas/v1_7/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_7/catalog.json"] = {
        "contract_version": "1.7",
        "scope": "IDENTITY_REFERENCES_AND_COMPLETE_WORKING_ARCHIVES",
        "commands": [row.to_record() for row in descriptors()],
    }
    return assets
