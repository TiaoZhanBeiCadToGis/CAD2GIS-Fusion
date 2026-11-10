"""Portable 1.11 research controls; importing assets never loads algorithms."""

from .schema import portable_schema
from .v1_11 import (
    EXECUTION_PAYLOADS,
    PARAMETER_MODELS,
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    CommandDescriptorV1_11,
    CommandExecutionV1_11,
    CommandPreviewV1_11,
    CommandReceiptV1_11,
    CommandRequestV1_11,
    CommandResultV1_11,
    IdentityLink,
    descriptors,
)


def schema_assets():
    models = {
        model.__name__: model
        for model in [
            *PARAMETER_MODELS.values(),
            *READ_PAYLOADS.values(),
            *PREVIEW_PAYLOADS.values(),
            *EXECUTION_PAYLOADS.values(),
            IdentityLink,
            CommandDescriptorV1_11,
            CommandExecutionV1_11,
            CommandPreviewV1_11,
            CommandReceiptV1_11,
            CommandRequestV1_11,
            CommandResultV1_11,
        ]
    }
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.11:{name}",
            }
        )
        assets[f"cad2gis/commands/schemas/v1_11/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_11/catalog.json"] = {
        "contract_version": "1.11",
        "scope": "CURRENT_DESIGN_AND_EVIDENCED_TOPOLOGY_PREVIEWS",
        "commands": [row.to_record() for row in descriptors()],
    }
    return assets
