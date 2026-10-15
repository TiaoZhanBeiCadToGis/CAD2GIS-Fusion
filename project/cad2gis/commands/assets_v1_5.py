"""Static negotiated 1.5 contract assets, independent of runtime algorithms."""

from .schema import portable_schema
from .v1_5 import (
    EXECUTION_PAYLOADS,
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    CommandDescriptorV1_5,
    CommandExecutionV1_5,
    CommandPreviewV1_5,
    CommandReceiptV1_5,
    CommandRequestV1_5,
    CommandResultV1_5,
    descriptors,
)


def schema_assets():
    models = {
        model.__name__: model
        for model in [
            *READ_PAYLOADS.values(),
            *PREVIEW_PAYLOADS.values(),
            *EXECUTION_PAYLOADS.values(),
            CommandDescriptorV1_5,
            CommandExecutionV1_5,
            CommandPreviewV1_5,
            CommandReceiptV1_5,
            CommandRequestV1_5,
            CommandResultV1_5,
        ]
    }
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.5:{name}",
            }
        )
        assets[f"cad2gis/commands/schemas/v1_5/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_5/catalog.json"] = {
        "contract_version": "1.5",
        "scope": "READ_IMPACT_AND_LOGICAL_REVIEW",
        "commands": [row.to_record() for row in descriptors()],
    }
    return assets
