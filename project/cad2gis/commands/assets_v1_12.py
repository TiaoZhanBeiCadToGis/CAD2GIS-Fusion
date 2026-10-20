"""Portable ECHO schemas; imports neither spatial libraries nor the solver."""

from . import v1_12
from .echo_models import EchoProblem, EchoSolution
from .schema import portable_schema


def schema_assets():
    models = {
        model.__name__: model
        for model in [
            *v1_12.PARAMETER_MODELS.values(),
            *v1_12.READ_PAYLOADS.values(),
            *v1_12.PREVIEW_PAYLOADS.values(),
            *v1_12.EXECUTION_PAYLOADS.values(),
            EchoProblem,
            EchoSolution,
            v1_12.EchoLayer,
            v1_12.CommandDescriptorV1_12,
            v1_12.CommandExecutionV1_12,
            v1_12.CommandPreviewV1_12,
            v1_12.CommandReceiptV1_12,
            v1_12.CommandRequestV1_12,
            v1_12.CommandResultV1_12,
        ]
    }
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update(
            {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$id": f"urn:fiberweave:g1:1.12:{name}",
            }
        )
        assets[f"cad2gis/commands/schemas/v1_12/{name}.schema.json"] = schema
    assets["cad2gis/commands/schemas/v1_12/catalog.json"] = {
        "contract_version": "1.12",
        "scope": "ECHO_RESEARCH_PORTFOLIO_AND_CANDIDATE_TRANSFER",
        "commands": [row.to_record() for row in v1_12.descriptors()],
    }
    return assets
