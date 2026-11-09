"""Generation-only facts. No scene handles, final-design objects or opaque extras.

This is an explicit allowlist boundary, not a new shared-command wire version.
The source assembler must separately retain raw source pins for later auditing.
"""
from decimal import Decimal, InvalidOperation
import re
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictInt, StrictStr
from shapely.geometry import shape

from cad2gis.commands.models import WireModel
from cad2gis.scene.models import Digest, EngineeringPackage, Geometry, fingerprint

IMB_FIELDS = frozenset({'NB_LOC_TOT', 'NB_LOC_RES', 'NB_LOC_PRO', 'NB_ETAGE',
                        'TYPE_BATIM', 'RACCORDEME', 'COL_MONTAN', 'SOUS_SOL'})
CONTEXT_FIELDS = frozenset({'highway', 'access', 'foot', 'bridge', 'tunnel',
                            'layer', 'building', 'osm_node_ids', 'source_digest'})
ASSET_FIELDS = frozenset({'TYPE', 'TYPE_STRUC', 'CAPACITE', 'MODE_POSE'})


def _completion_fields(layer):
    # Completion retains formal existing identities and relations. The survey
    # allowlist remains deliberately narrower and must not inherit these fields.
    from .eight_layer_output import load_schema
    schema=load_schema()
    if layer not in schema:raise ValueError('INPUT_ASSET_ACTION_OR_TYPE')
    return frozenset(schema[layer])


def _completion_properties(obj):
    from .eight_layer_output import normalise_properties
    props=normalise_properties(obj.properties,layer=obj.object_type);code=props.get('CODE')
    if code is not None and obj.code is not None and code!=obj.code:raise ValueError('INPUT_EXISTING_ASSET_CODE_CONFLICT')
    props['CODE']=obj.code if obj.code is not None else code
    return _scalars(props,_completion_fields(obj.object_type))


class DesignModeInput(WireModel):
    version: Literal['1'] = '1'
    mode: Literal['FROM_SURVEY', 'NETWORK_COMPLETION']
    scope: Literal['FULL_SURVEY', 'DECLARED_AOI']
    crs: StrictStr
    source_premise_ids: list[StrictStr]
    excluded_premise_ids: list[StrictStr]
    premises: list[dict]
    known_sites: list[dict]
    confirmed_resources: list[dict]
    network_assets: list[dict]
    context: list[dict]
    total_units: StrictInt = Field(ge=0)
    aoi: dict | None = None
    pending: list[str] = Field(default_factory=list)
    input_digest: Digest


def _scalars(properties, fields):
    result = {}
    for key in sorted(fields & properties.keys()):
        value = properties[key]
        if key == 'osm_node_ids':
            if not isinstance(value, list) or any(type(x) not in (str, int) for x in value):
                raise ValueError('INPUT_OSM_NODE_IDENTITIES')
        elif type(value) not in (str, int, float, bool, type(None)):
            raise ValueError('INPUT_SCALAR_REQUIRED:' + key)
        result[key] = value
    fingerprint(result)  # rejects NaN/Infinity, including extra context fields
    return result


def _units(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    if not number.is_finite() or number < 0 or number != number.to_integral_value():
        return None
    return int(number)


def _geometry(geometry):
    if geometry is None:
        return None
    # Rebuild only GeoJSON fields: ExchangeModel permits opaque extras.
    result = {'type': geometry.type, 'coordinates': geometry.coordinates}
    value = shape(result)
    if value.is_empty or not value.is_valid:
        raise ValueError('INPUT_GEOMETRY_INVALID')
    return result


def _check_geometry(geo, *, kinds=None):
    if not isinstance(geo, dict) or set(geo) != {'type', 'coordinates'}:
        raise ValueError('INPUT_GEOMETRY_ALLOWLIST')
    geometry = Geometry.model_validate(geo)
    value = shape(geometry.to_record())
    if value.is_empty or not value.is_valid or (kinds and geometry.type not in kinds):
        raise ValueError('INPUT_GEOMETRY_INVALID_OR_UNSUPPORTED')
    return value


def _check_scope(scope, aoi):
    if scope not in {'FULL_SURVEY', 'DECLARED_AOI'} or (aoi is None) != (scope == 'FULL_SURVEY'):
        raise ValueError('INPUT_SCOPE')
    return _check_geometry(aoi, kinds={'Polygon', 'MultiPolygon'}) if aoi is not None else None


def prepare_design_input(package, *, mode, scope='FULL_SURVEY', aoi=None, asset_actions=None):
    """Strip final answers; retain every source IMB, including unresolved records.

    Authority records are explicit caller declarations, never inferred from FACT.
    RESEARCH_ASSUMED_KNOWN_SITE is intentionally not an engineering confirmation.
    """
    p = EngineeringPackage.model_validate(package.to_record())
    if mode not in {'FROM_SURVEY', 'NETWORK_COMPLETION'}:
        raise ValueError('INPUT_MODE')
    _check_scope(scope, aoi)
    if not p.manifest.crs_confirmed:
        raise ValueError('INPUT_CRS_UNCONFIRMED')
    ids = [str(x.fw_uuid) for x in p.objects]
    if len(set(ids)) != len(ids):
        raise ValueError('INPUT_DUPLICATE_UUID')
    authority = getattr(p, 'design_input_authority', {})
    premises, sites, resources, assets, excluded = [], [], [], [], []
    all_premises = [str(x.fw_uuid) for x in p.objects if x.object_type == 'IMB']
    pending = []
    for obj in p.objects:
        key = str(obj.fw_uuid)
        if obj.object_type == 'IMB':
            geometry = _geometry(obj.geometry)
            # An unlocated source record cannot silently disappear outside AOI.
            if aoi is not None and geometry and not shape(aoi).covers(shape(geometry)):
                excluded.append(key)
                continue
            if mode=='NETWORK_COMPLETION':
                from .eight_layer_output import normalise_properties
                props=_scalars(normalise_properties(obj.properties),_completion_fields('IMB'))
            else:props = _scalars(obj.properties, IMB_FIELDS)
            units = _units(props.get('NB_LOC_TOT'))
            status = ('DEMAND_UNCONFIRMED' if units is None else 'ZERO_DEMAND' if not units else
                      'LOCATION_UNCONFIRMED' if geometry is None else 'READY')
            row = dict(id=key, code=obj.code, geometry=geometry, properties=props, units=units, status=status)
            if obj.state != 'FACT':
                row.update(source_state=obj.state, status='SOURCE_STATE_UNCONFIRMED')
            premises.append(row)
            continue
        if mode == 'NETWORK_COMPLETION' and obj.object_type in {'SITE', 'BOITE', 'PTECH', 'CABLE', 'INFRASTRUCTURE'}:
            action = (asset_actions or {}).get(key)
            if action not in {'KEEP', 'MODIFY', 'LOCK'}:
                raise ValueError('INPUT_ASSET_ACTION_REQUIRED:' + key)
            assets.append(dict(id=key, object_type=obj.object_type, action=action,
                               geometry=_geometry(obj.geometry), properties=_completion_properties(obj)))
        claim = authority.get(key)
        if claim is None:
            continue
        basis = claim.get('basis')
        digest = claim.get('source_digest', '')
        if (basis not in {'SOURCE_OBSERVATION', 'RESEARCH_ASSUMED_KNOWN_SITE'} or
                len(digest) != 64 or any(x not in '0123456789abcdef' for x in digest)):
            raise ValueError('INPUT_ASSET_AUTHORITY:' + key)
        if obj.object_type == 'SITE' and claim.get('role') == 'KNOWN_SITE':
            sites.append(dict(id=key, code=obj.code, geometry=_geometry(obj.geometry),
                              authority=basis, source_digest=digest))
            if basis == 'RESEARCH_ASSUMED_KNOWN_SITE':
                pending.append('ROOT_POSITION_SUPPLIED_RESEARCH_ASSUMPTION_NOT_FIELD_VERIFIED')
        elif (obj.object_type in {'PTECH', 'INFRASTRUCTURE'} and
              claim.get('role') == 'CONFIRMED_RESOURCE' and basis == 'SOURCE_OBSERVATION'):
            resources.append(dict(id=key, object_type=obj.object_type, geometry=_geometry(obj.geometry),
                                  properties=_scalars(obj.properties, ASSET_FIELDS),
                                  authority=basis, source_digest=digest))
        else:
            raise ValueError('INPUT_RESOURCE_AUTHORITY_ROLE:' + key)
    context = []
    if not sites:
        pending.append('EXISTING_NETWORK_ROOT_SELECTION_REQUIRED' if mode=='NETWORK_COMPLETION' else 'KNOWN_ROOT_REQUIRED_NO_FINAL_TEMPLATE_PM_PROMOTION')
    for row in p.context:
        if row.role not in {'roads', 'buildings'}:
            continue
        if row.crs != p.manifest.project_crs:
            raise ValueError('INPUT_CONTEXT_CRS')
        context.append(dict(id=str(row.fw_uuid), role=row.role, geometry=_geometry(row.geometry),
                            properties=_scalars(row.properties, CONTEXT_FIELDS)))
    record = dict(version='1', mode=mode, scope=scope, crs=p.manifest.project_crs,
                  source_premise_ids=all_premises, excluded_premise_ids=excluded,
                  premises=premises, known_sites=sites, confirmed_resources=resources,
                  network_assets=assets, context=context, aoi=aoi,
                  total_units=sum(x['units'] or 0 for x in premises), pending=sorted(set(pending)))
    return DesignModeInput(**record, input_digest=fingerprint(record))


def validate_design_input(value):
    version = value.get('version') if isinstance(value, dict) else getattr(value, 'version', None)
    if version == '2':
        from .surface_inputs import validate_surface_input
        return validate_surface_input(value)
    value = DesignModeInput.model_validate(value)
    record = value.to_record(); digest = record.pop('input_digest')
    if fingerprint(record) != digest:
        raise ValueError('INPUT_DIGEST_MISMATCH')
    aoi = _check_scope(value.scope, value.aoi)
    for key in [*value.source_premise_ids, *value.excluded_premise_ids]:
        try:
            UUID(key)
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValueError('INPUT_SOURCE_ID') from exc
    allowed = {'premises': {'id', 'code', 'geometry', 'properties', 'units', 'status'},
               'known_sites': {'id', 'code', 'geometry', 'authority', 'source_digest'},
               'context': {'id', 'role', 'geometry', 'properties'},
               'confirmed_resources': {'id', 'object_type', 'geometry', 'properties', 'authority', 'source_digest'},
               'network_assets': {'id', 'object_type', 'action', 'geometry', 'properties'}}
    for table, fields in allowed.items():
        for row in record[table]:
            actual_fields = set(row)-({'source_state'} if table == 'premises' else set())
            if actual_fields != fields:
                raise ValueError('INPUT_ALLOWLIST:' + table)
            if not isinstance(row['id'], str):
                raise ValueError('INPUT_ROW_ID')
            try:
                UUID(row['id'])
            except ValueError as exc:
                raise ValueError('INPUT_ROW_ID') from exc
            if 'code' in row and row['code'] is not None and not isinstance(row['code'], str):
                raise ValueError('INPUT_ROW_CODE_SCALAR')
            if 'source_digest' in row and (not isinstance(row['source_digest'], str) or
                    re.fullmatch('[a-f0-9]{64}', row['source_digest']) is None):
                raise ValueError('INPUT_SOURCE_DIGEST')
            props = row.get('properties', {})
            keys = (_completion_fields(row['object_type']) if table=='network_assets' else
                    (_completion_fields('IMB') if value.mode=='NETWORK_COMPLETION' else IMB_FIELDS) if table == 'premises' else CONTEXT_FIELDS if table == 'context' else ASSET_FIELDS)
            if not isinstance(props, dict) or set(props) - keys:
                raise ValueError('INPUT_ALLOWLIST_PROPERTIES:' + table)
            _scalars(props, keys)
            geo = row.get('geometry')
            if geo is not None:
                geometry = _check_geometry(geo)
                if table == 'premises' and aoi is not None and not aoi.covers(geometry):
                    raise ValueError('INPUT_AOI_PREMISE_OUTSIDE_SCOPE')
            if table == 'premises':
                if row['units'] is not None and (type(row['units']) is not int or row['units'] < 0):
                    raise ValueError('INPUT_UNITS_INTEGER')
                units = _units(props.get('NB_LOC_TOT'))
                status = ('DEMAND_UNCONFIRMED' if units is None else 'ZERO_DEMAND' if not units else
                          'LOCATION_UNCONFIRMED' if geo is None else 'READY')
                if not isinstance(row.get('source_state', 'FACT'), str):
                    raise ValueError('INPUT_SOURCE_STATE')
                if row.get('source_state', 'FACT') != 'FACT':
                    status = 'SOURCE_STATE_UNCONFIRMED'
                if row['units'] != units or row['status'] != status:
                    raise ValueError('INPUT_DEMAND_STATUS')
            if table == 'known_sites' and row['authority'] not in {'SOURCE_OBSERVATION', 'RESEARCH_ASSUMED_KNOWN_SITE'}:
                raise ValueError('INPUT_SITE_AUTHORITY')
            if table == 'confirmed_resources' and (row['authority'] != 'SOURCE_OBSERVATION' or
                    row['object_type'] not in {'PTECH', 'INFRASTRUCTURE'}):
                raise ValueError('INPUT_RESOURCE_AUTHORITY')
            if table == 'network_assets' and (row['action'] not in {'KEEP', 'MODIFY', 'LOCK'} or
                    row['object_type'] not in {'SITE', 'BOITE', 'PTECH', 'CABLE', 'INFRASTRUCTURE'}):
                raise ValueError('INPUT_ASSET_ACTION_OR_TYPE')
            if table == 'context' and row['role'] not in {'roads', 'buildings'}:
                raise ValueError('INPUT_CONTEXT_ROLE')
    if value.mode == 'FROM_SURVEY' and value.network_assets:
        raise ValueError('INPUT_SURVEY_CANNOT_CONSUME_DESIGNED_NETWORK')
    ids = [x['id'] for x in value.premises]
    if (len(set(ids)) != len(ids) or len(set(value.source_premise_ids)) != len(value.source_premise_ids) or
            len(set(value.excluded_premise_ids)) != len(value.excluded_premise_ids) or
            set(ids) & set(value.excluded_premise_ids) or
            set(ids) | set(value.excluded_premise_ids) != set(value.source_premise_ids) or
            (value.scope == 'FULL_SURVEY' and value.excluded_premise_ids) or
            value.total_units != sum(x['units'] or 0 for x in value.premises)):
        raise ValueError('INPUT_FULL_DEMAND_BINDING')
    return value
