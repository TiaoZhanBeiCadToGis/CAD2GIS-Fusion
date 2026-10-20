"""Schema assets for negotiated network preview contract1.4."""

from .schema import portable_schema
from .v1_4 import (
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    CommandDescriptorV1_4,
    CommandPreviewV1_4,
    CommandRequestV1_4,
    CommandResultV1_4,
    descriptors,
)


def schema_assets():
    models = {
        model.__name__: model
        for model in [
            *READ_PAYLOADS.values(),
            *PREVIEW_PAYLOADS.values(),
            CommandDescriptorV1_4,
            CommandPreviewV1_4,
            CommandRequestV1_4,
            CommandResultV1_4,
        ]
    }
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.4:{name}",
            }
        )
        assets[f"cad2gis/commands/schemas/v1_4/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_4/catalog.json"] = {
        "contract_version": "1.4",
        "scope": "READ_AND_NETWORK_PREVIEW",
        "commands": [x.to_record() for x in descriptors()],
    }
    return assets
