"""Schema assets for negotiated conversion preview contract1.3."""

from .schema import portable_schema
from .v1_3 import (
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    CommandDescriptorV1_3,
    CommandPreviewV1_3,
    CommandRequestV1_3,
    CommandResultV1_3,
    descriptors,
)


def schema_assets():
    models = {
        model.__name__: model
        for model in [
            *READ_PAYLOADS.values(),
            *PREVIEW_PAYLOADS.values(),
            CommandDescriptorV1_3,
            CommandPreviewV1_3,
            CommandRequestV1_3,
            CommandResultV1_3,
        ]
    }
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.3:{name}",
            }
        )
        assets[f"cad2gis/commands/schemas/v1_3/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_3/catalog.json"] = {
        "contract_version": "1.3",
        "scope": "READ_AND_CONVERSION_PREVIEW",
        "commands": [x.to_record() for x in descriptors()],
    }
    return assets
