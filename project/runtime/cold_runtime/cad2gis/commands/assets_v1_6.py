"""Static negotiated 1.6 contract assets, independent of runtime algorithms."""

from .schema import portable_schema
from .v1_6 import (
    EXECUTION_PAYLOADS,
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    CommandDescriptorV1_6,
    CommandExecutionV1_6,
    CommandPreviewV1_6,
    CommandReceiptV1_6,
    CommandRequestV1_6,
    CommandResultV1_6,
    descriptors,
)


def schema_assets():
    models = {
        model.__name__: model
        for model in [
            *READ_PAYLOADS.values(),
            *PREVIEW_PAYLOADS.values(),
            *EXECUTION_PAYLOADS.values(),
            CommandDescriptorV1_6,
            CommandExecutionV1_6,
            CommandPreviewV1_6,
            CommandReceiptV1_6,
            CommandRequestV1_6,
            CommandResultV1_6,
        ]
    }
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.6:{name}",
            }
        )
        assets[f"cad2gis/commands/schemas/v1_6/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_6/catalog.json"] = {
        "contract_version": "1.6",
        "scope": "WORKING_COPY_AND_NETWORK_RECOMPUTE",
        "commands": [row.to_record() for row in descriptors()],
    }
    return assets
