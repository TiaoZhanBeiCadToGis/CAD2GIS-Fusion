"""Validate fixed source assets before any proposed public route exists."""
from shapely.geometry import shape
from .eight_layer_output import load_schema


def validate_generic_seed(seed,original):
    from generic_source_contract import validate_input_contract
    if seed.get('input_contract_kind')!='FIXED_ASSETS_WITHOUT_EXISTING_NETWORK':
        raise ValueError('GENERIC_SEED_KIND')
    validate_input_contract(original,seed['_input_buildings'],seed['_input_source_contract'])
    schema=load_schema()
    if seed['schema']!=schema or set(seed['layers'])!=set(schema):raise ValueError('GENERIC_SEED_SCHEMA')
    for layer,rows in seed['layers'].items():
        for row in rows:
            if list(row['properties'])!=list(schema[layer]) or not shape(row['geometry']).is_valid:
                raise ValueError('GENERIC_SEED_SOURCE_FIELDS_OR_GEOMETRY')
    for layer in ['SITE','IMB']:
        actual={r['properties']['CODE']:r for r in seed['layers'][layer]}
        source={r['properties']['CODE']:r for r in original['layers'][layer]}
        if set(actual)!=set(source):raise ValueError('GENERIC_SEED_FIXED_IDENTITY')
        for code in source:
            if actual[code]['geometry']!=source[code]['geometry']:raise ValueError('GENERIC_SEED_FIXED_POINT')
    return dict(status='PASS',kind='VALIDATED_FIXED_SOURCE_ASSETS_NO_FABRICATED_PUBLIC_ROUTE')
