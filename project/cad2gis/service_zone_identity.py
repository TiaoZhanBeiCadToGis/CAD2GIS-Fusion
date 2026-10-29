"""A FAT range is not evidence of an operator PM/NRO identity."""
def is_service_range(feature):
    return (feature.fixed_props or {}).get('ZONE_GENERATION_RULE') == 'SOURCE_SERVICE_ZONE_DELIVERY_V1'
