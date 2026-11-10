"""Project-local source inventory and explicit service-binding completeness.

The frozen JSON contract belongs beside the privately copied original inputs.
It is an immutable baseline, not a contract to regenerate before each solve.
No count, project name, geographical region or nearest-neighbour relationship
is built into this module. All service ownership is supplied by the importer.
"""
from collections import Counter
import hashlib
import json
import math
from numbers import Real

from pyproj import CRS, Transformer
from pyproj.exceptions import CRSError
from shapely.geometry import shape, mapping
from shapely.errors import ShapelyError
from shapely.ops import transform


BUSINESS_LAYERS = ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE',
                   'INFRASTRUCTURE', 'ZPM', 'ZNRO')
SCHEMA = 'cad2gis.generic_source_contract.v1'
POSITION_TOLERANCE_M = .0001


def _fail(diagnostic, detail=''):
    raise ValueError(diagnostic + (':' + str(detail) if detail else ''))


def _hash(value):
    try:
        payload = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError) as error:
        _fail('INPUT_CONTRACT_NON_JSON_VALUE', str(error))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _positive_integer(value, diagnostic, detail):
    if isinstance(value, bool) or not isinstance(value, Real):
        _fail(diagnostic, detail)
    if not math.isfinite(value) or value <= 0 or int(value) != value:
        _fail(diagnostic, detail)
    return int(value)


def _properties(row):
    if not isinstance(row, dict):
        _fail('SOURCE_FEATURE_INVALID')
    result = row.get('properties', row)
    if not isinstance(result, dict):
        _fail('SOURCE_PROPERTIES_INVALID')
    return result


def _geometry(row, detail, point=False):
    try:
        geometry = shape(row['geometry'])
        if geometry.is_empty or not geometry.is_valid:
            raise ValueError('empty or invalid geometry')
        if not all(math.isfinite(value) for value in geometry.bounds):
            raise ValueError('nonfinite coordinates')
        if point and geometry.geom_type != 'Point':
            raise ValueError('fixed source geometry must be a Point')
        # GeoJSON serialization checks include Z coordinates and multipart data.
        _hash(mapping(geometry))
        return geometry
    except (KeyError, TypeError, ValueError, AttributeError, ShapelyError) as error:
        _fail('SOURCE_GEOMETRY_INVALID', detail + ':' + str(error))


def _source_inventory(original):
    if not isinstance(original, dict) or not isinstance(original.get('layers'), dict):
        _fail('SOURCE_LAYERS_REQUIRED')
    layers = original['layers']
    if any(name not in layers for name in BUSINESS_LAYERS):
        _fail('SOURCE_EIGHT_LAYERS_REQUIRED')
    records, geometries, types = {}, {}, {}
    for layer in BUSINESS_LAYERS:
        rows = layers[layer]
        if isinstance(rows, dict):
            rows = rows.get('features')
        if not isinstance(rows, list):
            _fail('SOURCE_LAYER_FEATURES_REQUIRED', layer)
        records[layer], geometries[layer], types[layer] = {}, {}, {}
        for row in rows:
            properties = _properties(row)
            code = properties.get('CODE')
            if not isinstance(code, str) or not code.strip():
                _fail('SOURCE_CODE_REQUIRED', layer)
            if code in records[layer]:
                _fail('SOURCE_CODE_DUPLICATE', layer + ':' + code)
            kind = properties.get('TYPE')
            fixed = layer in ('SITE', 'IMB') or (layer == 'BOITE' and kind == 'PBO')
            geometry = _geometry(row, layer + ':' + code, point=fixed)
            records[layer][code] = row
            geometries[layer][code] = _hash(mapping(geometry))
            if layer in ('SITE', 'BOITE'):
                types[layer][code] = kind
    pm_codes = sorted(code for code, row in records['SITE'].items()
                      if _properties(row).get('TYPE') == 'PM')
    nro_codes = sorted(code for code, row in records['SITE'].items()
                       if _properties(row).get('TYPE') == 'NRO')
    pbo_codes = sorted(code for code, row in records['BOITE'].items()
                       if _properties(row).get('TYPE') == 'PBO')
    if not pm_codes or not records['IMB'] or not pbo_codes:
        _fail('SOURCE_REQUIRED_OBJECTS_EMPTY', 'PM, IMB and serving PBO are required')
    demands = {code: _positive_integer(_properties(row).get('NB_LOC_TOT'),
                                      'SOURCE_IMB_DEMAND_INVALID', code)
               for code, row in records['IMB'].items()}
    counts = dict(site=len(records['SITE']), imb=len(demands), pbo=len(pbo_codes),
                  households=sum(demands.values()))
    snapshot = dict(source_counts=counts,
                    source_ids={layer: sorted(records[layer]) for layer in BUSINESS_LAYERS},
                    source_geometries_sha256=geometries, source_types=types,
                    imb_demands=demands, pm_codes=pm_codes, nro_codes=nro_codes)
    return records, snapshot


def source_counts(original):
    """Return dynamic SITE/IMB/serving-PBO/demand totals after source checks."""
    return _source_inventory(original)[1]['source_counts']


def _metric_crs(value):
    try:
        crs = CRS.from_user_input(value)
        axes = crs.axis_info[:2]
        if not crs.is_projected or len(axes) != 2:
            raise ValueError('projection required')
        if any(axis.unit_name.lower() not in ('metre', 'meter', 'metres', 'meters')
               or abs(axis.unit_conversion_factor - 1.0) > 1e-12 for axis in axes):
            raise ValueError('projected horizontal axes must use metres')
        return crs
    except (TypeError, ValueError, CRSError) as error:
        _fail('METRIC_CRS_PROJECTED_METRES_REQUIRED', str(error))


def _source_crs(original):
    try:
        return CRS.from_user_input(original['crs'])
    except (KeyError, TypeError, ValueError, CRSError) as error:
        _fail('SOURCE_CRS_REQUIRED', str(error))


def _validate_models(original, buildings, records, snapshot, metric):
    if not isinstance(buildings, dict) or set(buildings) != set(records['IMB']):
        _fail('SOURCE_IMB_BUILDING_IDS')
    project = Transformer.from_crs(_source_crs(original), metric, always_xy=True).transform
    source_pbos = {code: row for code, row in records['BOITE'].items()
                   if _properties(row).get('TYPE') == 'PBO'}
    bound, bindings = [], {}
    for code, building in buildings.items():
        if not isinstance(building, dict):
            _fail('BUILDING_MODEL_INVALID', code)
        units = _positive_integer(building.get('units'), 'BUILDING_DEMAND_INVALID', code)
        if units != snapshot['imb_demands'][code]:
            _fail('SOURCE_IMB_DEMAND_CHANGED', code)
        if building.get('entry_node') != 'entry:' + code:
            _fail('BUILDING_ENTRY_NODE', code)
        ports = _positive_integer(building.get('ports'), 'BUILDING_PORTS_INVALID', code)
        slots = building.get('slots')
        if not isinstance(slots, list) or not slots:
            _fail('BUILDING_DEMAND_ALLOCATION', code)
        total_units, total_capacity, own_pbos = 0, 0, []
        for slot in slots:
            if not isinstance(slot, dict):
                _fail('BUILDING_SLOT_INVALID', code)
            allocated = _positive_integer(slot.get('units'), 'BUILDING_SLOT_DEMAND_INVALID', code)
            capacity = _positive_integer(slot.get('capacity'), 'BUILDING_SLOT_CAPACITY', code)
            if allocated > capacity:
                _fail('BUILDING_SLOT_CAPACITY', code)
            keys = slot.get('source_pbo_codes')
            if (not isinstance(keys, list) or len(keys) != 1 or
                    not isinstance(keys[0], str) or keys[0] not in source_pbos):
                _fail('SOURCE_PBO_ID', code)
            pbo = keys[0]
            own_pbos.append(pbo)
            slot_geometry = _geometry(slot, 'slot:' + pbo, point=True)
            source_geometry = transform(project, _geometry(source_pbos[pbo], pbo, point=True))
            if (not all(math.isfinite(value) for value in source_geometry.bounds) or
                    slot_geometry.distance(source_geometry) > POSITION_TOLERANCE_M):
                _fail('SOURCE_PBO_POSITION_CHANGED', pbo)
            total_units += allocated
            total_capacity += capacity
        if total_units != units or total_capacity != ports:
            _fail('BUILDING_DEMAND_ALLOCATION', code)
        listed = building.get('source_pbo_codes')
        if (not isinstance(listed, list) or any(not isinstance(key, str) for key in listed)
                or Counter(listed) != Counter(own_pbos)):
            _fail('BUILDING_PBO_BINDING_IDS', code)
        bound.extend(own_pbos)
        # Include indoor route provenance and every declared slot attribute.
        # List order is retained because solvers use stable slot indices.
        bindings[code] = _hash({key: building.get(key) for key in (
            'entry_node', 'units', 'ports', 'slots', 'source_pbo_codes', 'riser_geometries',
            'private_riser_edges', 'pm_code')})
    if len(bound) != len(source_pbos) or set(bound) != set(source_pbos):
        _fail('SOURCE_PBO_OWNERSHIP_COVERAGE')
    return bindings


def freeze_input_contract(original, buildings, metric_crs):
    """Validate source/model completeness and return a JSON-safe frozen baseline."""
    metric = _metric_crs(metric_crs)
    records, snapshot = _source_inventory(original)
    snapshot.update(schema=SCHEMA, metric_crs=metric.to_string(),
                    source_crs=_source_crs(original).to_string())
    snapshot['model_bindings_sha256'] = _validate_models(
        original, buildings, records, snapshot, metric)
    return snapshot


def validate_input_contract(original, buildings, contract=None, root_code=None):
    """Check current inputs against a freeze, or derive legacy completeness.

    Generic callers must supply their previously frozen contract. Legacy callers
    may omit it; this validates the complete current source but cannot detect
    changes made to both the source and building model before this call.
    A selected root must be an actual source PM; multiple PMs remain visible.
    """
    if not isinstance(original, dict) or not isinstance(original.get('layers'), dict):
        _fail('SOURCE_LAYERS_REQUIRED')
    if contract is not None and (not isinstance(contract, dict) or contract.get('schema') != SCHEMA):
        _fail('FROZEN_CONTRACT_INVALID')
    metric_value = (contract.get('metric_crs') if contract is not None else
                    original.get('metric_crs', original.get('crs')))
    metric = _metric_crs(metric_value)
    records, snapshot = _source_inventory(original)
    if contract is not None:
        if _source_crs(original).to_string() != contract.get('source_crs'):
            _fail('FROZEN_SOURCE_CRS_CHANGED')
        checks = (
            ('source_ids', 'FROZEN_SOURCE_IDS_CHANGED'),
            ('source_geometries_sha256', 'FROZEN_SOURCE_GEOMETRY_CHANGED'),
            ('imb_demands', 'FROZEN_SOURCE_DEMAND_CHANGED'),
            ('source_types', 'FROZEN_SOURCE_TYPES_CHANGED'),
            ('source_counts', 'FROZEN_SOURCE_COUNTS_CHANGED'),
            ('pm_codes', 'FROZEN_SOURCE_TYPES_CHANGED'),
            ('nro_codes', 'FROZEN_SOURCE_TYPES_CHANGED'),
        )
        for key, diagnostic in checks:
            if key not in contract:
                _fail('FROZEN_CONTRACT_INVALID', key)
            if snapshot[key] != contract[key]:
                _fail(diagnostic)
    if root_code is not None and root_code not in snapshot['pm_codes']:
        _fail('SOURCE_ROOT_PM_REQUIRED', root_code)
    bindings = _validate_models(original, buildings, records, snapshot, metric)
    if contract is not None and bindings != contract.get('model_bindings_sha256'):
        _fail('FROZEN_MODEL_BINDINGS_CHANGED')
    return dict(status='PASS', counts=snapshot['source_counts'],
                pm_codes=snapshot['pm_codes'], nro_codes=snapshot['nro_codes'],
                root_code=root_code, metric_crs=metric.to_string(),
                frozen_contract_verified=contract is not None,
                maximum_source_position_tolerance_m=POSITION_TOLERANCE_M)
