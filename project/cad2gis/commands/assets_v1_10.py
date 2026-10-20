"""Portable 1.10 research controls; importing assets never loads algorithms."""

from .schema import portable_schema
from .v1_10 import (
    EXECUTION_PAYLOADS,
    PARAMETER_MODELS,
    PREVIEW_PAYLOADS,
    READ_PAYLOADS,
    CommandDescriptorV1_10,
    CommandExecutionV1_10,
    CommandPreviewV1_10,
    CommandReceiptV1_10,
    CommandRequestV1_10,
    CommandResultV1_10,
    PlanningCandidateData,
    descriptors,
)


def schema_assets():
    models = {model.__name__: model for model in [
        *PARAMETER_MODELS.values(), *READ_PAYLOADS.values(), *PREVIEW_PAYLOADS.values(),
        *EXECUTION_PAYLOADS.values(), PlanningCandidateData, CommandDescriptorV1_10,
        CommandExecutionV1_10, CommandPreviewV1_10, CommandReceiptV1_10,
        CommandRequestV1_10, CommandResultV1_10,
    ]}
    assets = {}
    for name, model in sorted(models.items()):
        schema = portable_schema(model.model_json_schema(by_alias=True))
        schema.update({'$schema': 'https://json-schema.org/draft/2020-12/schema',
                       '$id': f'urn:fiberweave:g1:1.10:{name}'})
        assets[f'cad2gis/commands/schemas/v1_10/{name}.schema.json'] = schema
    assets['cad2gis/commands/schemas/v1_10/catalog.json'] = {
        'contract_version': '1.10', 'scope': 'RESEARCH_LOCATIONS_AND_COORDINATED_PROTECTIONS',
        'commands': [row.to_record() for row in descriptors()],
    }
    return assets
