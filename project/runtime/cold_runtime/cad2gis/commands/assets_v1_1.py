"""Generate independent 1.1 READ schema snapshots without GIS dependencies."""

from .bindings import TopologyIdentityMap
from .schema import portable_schema
from .v1_1 import (
    READ_PAYLOADS,
    CommandDescriptorV1_1,
    CommandRequestV1_1,
    CommandResultV1_1,
    descriptors,
)


def schema_assets():
    models = {model.__name__: model for model in READ_PAYLOADS.values()}
    models.update(
        {
            model.__name__: model
            for model in (
                CommandDescriptorV1_1,
                CommandRequestV1_1,
                CommandResultV1_1,
                TopologyIdentityMap,
            )
        }
    )
    result = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.1:{name}",
            }
        )
        result[f"cad2gis/commands/schemas/v1_1/{name}.schema.json"] = schema
    result["cad2gis/commands/schemas/v1_1/catalog.json"] = {
        "contract_version": "1.1",
        "scope": "READ_EXTENSION",
        "commands": [x.to_record() for x in descriptors()],
    }
    return result
