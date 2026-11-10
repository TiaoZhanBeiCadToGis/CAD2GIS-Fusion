"""Portable schema assets for the separately negotiated scene READ contract."""

from .bindings import TopologyIdentityMap
from .schema import portable_schema
from .v1_2 import (
    READ_PAYLOADS,
    CommandDescriptorV1_2,
    CommandRequestV1_2,
    CommandResultV1_2,
    descriptors,
)


def schema_assets():
    models = {model.__name__: model for model in READ_PAYLOADS.values()}
    models.update(
        {
            model.__name__: model
            for model in (
                CommandDescriptorV1_2,
                CommandRequestV1_2,
                CommandResultV1_2,
                TopologyIdentityMap,
            )
        }
    )
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.2:{name}",
            }
        )
        assets[f"cad2gis/commands/schemas/v1_2/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_2/catalog.json"] = {
        "contract_version": "1.2",
        "scope": "READ_EXTENSION",
        "commands": [x.to_record() for x in descriptors()],
    }
    return assets
