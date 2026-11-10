"""Adapt an independently verified design into an honest eight-layer draft.

Business columns follow the corrected official field register. Unmeasured
indoor cables remain rows with NULL geometry/length, rather than fake lines.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re

from pyproj import Transformer
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import transform

LAYERS = ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')
GEOMETRIES = dict(zip(LAYERS, ['Point']*4+['LineString']*2+['Polygon']*2))
if __package__:
    from .. import __path__ as _package_paths
    CONFIG = Path(next(iter(_package_paths))).resolve().parent/'config'
else:
    # The import dialog also reads this register by standalone file spec.
    # In that case the file lives inside the selected runtime, not an overlay.
    CONFIG = Path(__file__).resolve().parents[2]/'config'


def load_schema():
    official = json.loads((CONFIG/'layer_fields.json').read_text(encoding='utf-8'))
    storage = json.loads((CONFIG/'morocco_template_schema.json').read_text(encoding='utf-8'))
    aliases = json.loads((CONFIG/'field_truncation_aliases.json').read_text(encoding='utf-8'))
    reverse = {}
    for short, full in aliases.items():
        if short != '_meta': reverse.setdefault(full, short)
    reverse.update(NB_CASSETTES_MAX='NB_CASSETT', COMPLEMENT_VOIE='COMPL_VOIE', RACCORDEMENT='RACCORDEME')
    result = {}
    for layer in LAYERS:
        fields = {}
        for f in official[layer]['fields']:
            name, kind = f['name'], f['type']
            _, fallback_width, precision = storage[layer][name]
            raw = f.get('length')
            width = raw if type(raw) is int and raw > 0 else fallback_width
            # The register supplies no numeric precision. Preserve coordinates
            # and measured lengths; do not interpret an ambiguous digit count
            # as permission to round or truncate them.
            if kind == 'Double': width = max(width, fallback_width)
            short = name if len(name) <= 10 else reverse.get(name)
            if not short or len(short) > 10: raise ValueError('DESIGN_DBF_ALIAS:'+name)
            fields[name] = dict(type=kind, width=width, precision=precision,
                dbf_name=short, required=f.get('rule_required', f.get('required')) == 'O',
                description=f.get('desc', name), metadata_source=f.get('_source', 'OFFICIAL_REGISTER'),
                storage_fallback=(type(raw) is not int or kind == 'Double'))
        if len({f['dbf_name'] for f in fields.values()}) != len(fields):
            raise ValueError('DESIGN_DBF_ALIAS_COLLISION:'+layer)
        result[layer] = fields
    return result


def normalise_properties(values,*,layer=None):
    aliases = json.loads((CONFIG/'field_truncation_aliases.json').read_text(encoding='utf-8'))
    result = {}
    for name, value in values.items():
        target = aliases.get(name, name)
        if target in result and result[target] != value:
            raise ValueError('DESIGN_ALIAS_CONFLICT:'+target)
        result[target] = value
    if layer=='ZPM' and 'REF_PM' in result:
        value=result.pop('REF_PM')
        if result.get('REF_SRO') is not None and value is not None and result['REF_SRO']!=value:raise ValueError('DESIGN_ALIAS_CONFLICT:ZPM.REF_SRO')
        if result.get('REF_SRO') is None:result['REF_SRO']=value
    return result


def _new_code(kind, namespace, key):
    return kind+'-'+namespace+'-'+hashlib.sha256(str(key).encode()).hexdigest()[:10].upper()


def _line_geometry(p, points, geoms, arc):
    if arc.get('kind') == 'INDOOR_PASS_THROUGH': return None
    current, coords = arc['from_node'], []
    cs = {c['carrier_id']: c for c in p['carriers']}
    for key in arc['carriers']:
        c, g = cs[key], geoms[key]
        xy = list(g.coords)
        if current == c['from_node']: current = c['to_node']
        elif current == c['to_node']: xy.reverse(); current = c['from_node']
        else: raise ValueError('DESIGN_PATH_DISCONNECTED')
        if coords and Point(coords[-1]).distance(Point(xy[0])) > 1e-6:
            raise ValueError('DESIGN_GEOMETRY_GAP')
        coords.extend(xy if not coords else xy[1:])
    if len(coords) < 2: raise ValueError('DESIGN_OUTDOOR_GEOMETRY_MISSING')
    return LineString(coords)


def adapt_design(value, catalog, result, *, namespace, outside_mode=None,field_profile=None):
    """No file/reference reads: caller must independently verify the frozen run."""
    if not re.fullmatch('[A-Z0-9]{1,5}', namespace): raise ValueError('DESIGN_NAMESPACE')
    if outside_mode not in (None, 'SOUTERRAIN', 'AERIEN', 'FACADE'):
        raise ValueError('DESIGN_OUTSIDE_MODE')
    facts = {r['id']: normalise_properties(r['properties']) for r in value['premises']}
    from .mode_inputs import validate_design_input
    from .echo.facility_optical import check_facility
    validate_design_input(value)
    if value['mode'] != 'FROM_SURVEY' or catalog['input_digest'] != value['input_digest'] or result['input_digest'] != value['input_digest']:
        raise ValueError('DESIGN_INPUT_BINDING')
    if value['confirmed_resources'] or value['network_assets']:
        raise ValueError('DESIGN_RESOURCE_ADAPTER_NOT_IMPLEMENTED')
    p, s = catalog['problem'], result['solution']
    check = check_facility(p, s)
    if check['status'] != 'PASS' or check != result['check']: raise ValueError('DESIGN_SOLUTION_INVALID')
    schema = load_schema()
    package = dict(version='1', publication_status='PROVISIONAL', crs='EPSG:4326',
        input_digest=value['input_digest'], catalog_digest=catalog['catalog_digest'], schema=schema,
        source_totals=dict(premises=len(value['premises']),units=value['total_units']),
        layers={k: [] for k in LAYERS}, field_evidence=[],
        relationships=dict(model_codes=[], premise_pbo=[], cable_infrastructure=[]),
        absence_reasons=dict(PTECH='PHYSICAL_SUPPORT_TYPES_UNCONFIRMED', ZPM='NOT_YET_DESIGNED', ZNRO='NOT_YET_DESIGNED'),
        pending=sorted(set(result['pending']+['SOURCE_GROUND_OUTLINES_AND_ROAD_WIDTHS_UNCONFIRMED',
            'PM_PON_PRODUCT_AND_DUCT_FILL_NOT_ENGINEERING_VERIFIED'])))
    to_geo = Transformer.from_crs(catalog['metric_crs'], package['crs'], always_xy=True)
    points = {k: shape(g) for k, g in catalog['points'].items()}
    geoms = {k: shape(g) for k, g in catalog['geometries'].items()}
    geo = lambda g: None if g is None else mapping(transform(to_geo.transform, g))
    codes, used_codes = {}, set()

    def identity(layer, key, kind, source=None):
        code = source or _new_code(kind, namespace, key)
        if code in used_codes: raise ValueError('DESIGN_CODE_COLLISION:'+code)
        if not isinstance(code, str) or not code.strip(): raise ValueError('DESIGN_CODE_EMPTY')
        used_codes.add(code); codes[key] = code
        package['relationships']['model_codes'].append(dict(layer=layer, model_id=key, code=code,
            identity_basis='SURVEY_SOURCE' if source else 'PROVISIONAL_GENERATED_DESIGN_ID'))
        return code

    def emit(layer, key, geometry, properties, bases=None):
        props = dict.fromkeys(schema[layer]); props.update(properties)
        if geometry is not None and 'X' in props:
            props['X'], props['Y'] = geometry['coordinates'][:2]
        row = dict(geometry=geometry, properties=props)
        package['layers'][layer].append(row)
        for field, v in props.items():
            basis = (bases or {}).get(field, 'GENERATED_DESIGN') if v is not None else 'MISSING'
            if field in ('X', 'Y') and v is not None: basis = 'DERIVED_WGS84_COORDINATE'
            package['field_evidence'].append(dict(layer=layer, code=props['CODE'], field=field,
                value=v, basis=basis, source_model_id=key,
                review_status='UNCONFIRMED_DESIGN' if basis not in ('SURVEY_FACT', 'MISSING') else basis))

    if len(value['known_sites']) != 1: raise ValueError('DESIGN_SINGLE_ROOT_REQUIRED')
    site = value['known_sites'][0]
    root_code = identity('SITE', p['root'], 'SIT', site['code'])
    root_expected=transform(Transformer.from_crs(value['crs'],catalog['metric_crs'],always_xy=True).transform,shape(site['geometry']))
    if root_expected.distance(points[p['root']])>1e-4:raise ValueError('DESIGN_SITE_GEOMETRY')
    emit('SITE', p['root'], geo(points[p['root']]), dict(CODE=root_code, COMMENT='DRAFT;ROOT_ROLE_UNCONFIRMED'), dict(CODE='SURVEY_FACT'))
    for f in sorted(s['pbos']): identity('BOITE', f, 'PBO')
    for n in sorted(s['devices']): identity('BOITE', n, 'BPE')
    arcs = {a['arc_id']: a for a in p['arcs']}
    for a in sorted(s['cables']): identity('CABLE', a, 'CBL')
    selected = check['budget']['selected_carriers']
    for k in selected: identity('INFRASTRUCTURE', k, 'INF')
    incoming = {arcs[k]['to_node']: k for k in s['cables']}
    allocated, by_building = defaultdict(Counter), defaultdict(set)
    for d, f in s['assignments'].items():
        row = p['demands'][d]; allocated[f][row['level']] += row['units']
        by_building[row['building']].add(f)
    for row in value['premises']:
        key = row['id']; identity('IMB', key, 'IMB', row['code'])
        props = {k: v for k, v in facts[key].items() if k in schema['IMB']}
        # This scalar field cannot encode several floor boxes faithfully.
        fs = sorted(by_building[key]); props.update(CODE=codes[key], NB_LOC_TOT=row['units'],
            BPE_CODE=codes[fs[0]] if len(fs) == 1 else None, COMMENT='DRAFT;MULTI_PBO_SEE_RELATIONS' if len(fs)>1 else 'SURVEY_FACT;DESIGN_PENDING')
        g = transform(Transformer.from_crs(value['crs'], package['crs'], always_xy=True).transform, shape(row['geometry']))
        emit('IMB', key, mapping(g), props, {f:'SURVEY_FACT' for f in facts[key]})
        for f in fs:
            spec = next(v for v in p['facilities'][f]['specs'] if v['spec_id']==s['pbos'][f])
            package['relationships']['premise_pbo'].append(dict(premise_code=codes[key], pbo_code=codes[f],
                allocated_units=sum(allocated[f].values()), allocations=dict(allocated[f]),
                floor_low=p['facilities'][f]['floor_low'], floor_high=p['facilities'][f]['floor_high'],
                shaft_id=p['facilities'][f]['shaft_id'], service_capacity=spec['capacity'], reserve=spec['reserve'],
                through_capacity=p['facilities'][f].get('through',{}).get('capacity'), mounting_confirmed=False))
    for f in sorted(s['pbos']):
        row = p['facilities'][f]; spec = next(v for v in row['specs'] if v['spec_id']==s['pbos'][f])
        emit('BOITE', f, geo(points[row['node']]), dict(CODE=codes[f], TYPE='PBO', CAPACITE=spec['capacity'],
            NB_LOGEMENT=sum(allocated[f].values()), CABLE_AMONT=codes[incoming[f]],
            COMMENT=f"DRAFT;FLOORS_{row['floor_low']}-{row['floor_high']};MOUNT_PENDING"), dict(CAPACITE='RESEARCH_PRODUCT'))
    for n in sorted(s['devices']):
        spec = next(v for v in p['branch_specs'] if v['spec_id']==s['devices'][n])
        emit('BOITE', n, geo(points[n]), dict(CODE=codes[n], TYPE='BPE', CAPACITE=spec['capacity'],
            CABLE_AMONT=codes[incoming[n]], COMMENT='DRAFT;PRODUCT_AND_SPLICES_UNCONFIRMED'), dict(CAPACITE='RESEARCH_PRODUCT'))
    cs = {c['carrier_id']: c for c in p['carriers']}
    def carrier_mode(key):
        if cs[key].get('surface_kind')=='UNCERTAIN_GROUND':return None
        if cs[key].get('construction_mode')=='FACADE':return 'FACADE'
        return 'IMMEUBLE' if cs[key].get('surface_kind')=='BUILDING_PASSAGE' else outside_mode
    for key in selected:
        c = cs[key]
        emit('INFRASTRUCTURE', key, geo(geoms[key]), dict(CODE=codes[key], NOM=codes[key],
            TYPE=carrier_mode(key), LONGUEUR=c['length_m'], COMMENT='DRAFT;GROUND_CLASSIFICATION_PENDING' if c.get('surface_kind')=='UNCERTAIN_GROUND' else 'DRAFT;CARRIER_TYPE_AND_COMPOSITION_PENDING'), dict(TYPE='PROPOSED_INSTALLATION_MODE', LONGUEUR='DERIVED_METRIC_LENGTH'))
    for key, sp in sorted(s['cables'].items()):
        a = arcs[key]; spec = next(v for v in p['cable_specs'] if v['spec_id']==sp)
        indoor = a.get('kind') == 'INDOOR_PASS_THROUGH'
        modes={carrier_mode(k) for k in a['carriers']}
        mode = next(iter(modes)) if len(modes)==1 else None
        if indoor:
            f, t = p['facilities'][a['from_node']], p['facilities'][a['to_node']]
            mode = 'COLONNE MONTANTE' if f['floor_low'] < t['floor_low'] and facts[f['building']].get('COL_MONTANTE')=='OUI' else 'IMMEUBLE'
        emit('CABLE', key, geo(_line_geometry(p, points, geoms, a)), dict(CODE=codes[key], NOM=codes[key],
            ORIGINE=codes[a['from_node']], EXTREMITE=codes[a['to_node']], CAPACITE=spec['capacity'],
            CODE_INFRA=codes[a['carriers'][0]] if len(a['carriers'])==1 else None, MODE_POSE=mode,
            LONGUEUR=None if indoor else a['length_m'], COMMENT='DRAFT;INDOOR_GEOMETRY_UNMEASURED' if indoor else 'DRAFT;CORE_PROXY;MULTI_INFRA_SEE_RELATIONS'),
            dict(CAPACITE='RESEARCH_CABLE_SPECIFICATION', MODE_POSE='PROPOSED_INSTALLATION_MODE', LONGUEUR='DERIVED_METRIC_LENGTH'))
        for order, k in enumerate(a['carriers']):
            package['relationships']['cable_infrastructure'].append(dict(cable_code=codes[key], infrastructure_code=codes[k],
                order=order, model_carrier_kind=cs[k].get('surface_kind'), proposed_mode=carrier_mode(k),
                model_core_demand=check['budget']['cable_loads'][key], capacity_basis='SERVICE_UNIT_CORE_PROXY_NOT_PON', installation_confirmed=False))
    package['association_expectations']=dict(cable_paths={codes[k]:[codes[c] for c in arcs[k]['carriers']] for k in sorted(s['cables'])},
        premise_pbo=deepcopy(package['relationships']['premise_pbo']))
    package['quality'] = validate_package(package)
    if field_profile is not None:
        from .design_field_convergence import enrich_design_fields
        package=enrich_design_fields(package,field_profile)
    return package


def validate_package(package):
    if set(package['layers']) != set(LAYERS) or set(package['schema']) != set(LAYERS): raise ValueError('DESIGN_EIGHT_LAYERS_REQUIRED')
    indexes = {}; missing = []; null_geometry = Counter()
    for layer in LAYERS:
        indexes[layer] = {}
        for row in package['layers'][layer]:
            props = row['properties']; schema = package['schema'][layer]
            if list(props) != list(schema): raise ValueError('DESIGN_CANONICAL_FIELDS:'+layer)
            code = props['CODE']
            if code is None or code in indexes[layer]: raise ValueError('DESIGN_CODE_IDENTITY:'+layer)
            indexes[layer][code] = row
            for name, f in schema.items():
                v = props[name]
                if v is None:
                    if f['required']: missing.append(dict(layer=layer, code=code, field=name))
                    continue
                if f['type']=='Text':
                    if type(v) is not str: raise ValueError('DESIGN_FIELD_TYPE:'+name)
                    if len(v.encode('utf-8'))>f['width']: raise ValueError('DESIGN_FIELD_WIDTH:'+layer+'.'+name)
                elif f['type']=='Integer':
                    if type(v) is not int: raise ValueError('DESIGN_FIELD_TYPE:'+name)
                elif type(v) not in (int,float) or not math.isfinite(v): raise ValueError('DESIGN_FIELD_TYPE:'+name)
            g = row['geometry']
            if g is None:
                null_geometry[layer] += 1
                if layer!='CABLE' or props['LONGUEUR'] is not None: raise ValueError('DESIGN_NULL_GEOMETRY_SCOPE')
            elif (shape(g).geom_type not in ('Polygon','MultiPolygon') if layer in ('ZPM','ZNRO')
                  else shape(g).geom_type != GEOMETRIES[layer]) or not shape(g).is_valid or shape(g).is_empty:
                raise ValueError('DESIGN_GEOMETRY_TYPE:'+layer)
    from .fixed_indoor_contract import validate_fixed_indoor_contract
    indoor=validate_fixed_indoor_contract(package)
    devices = {**indexes['SITE'], **indexes['BOITE'],
               **{c:indexes['IMB'][c] for c in indoor['terminal_imb_codes']}}
    for row in package['layers']['CABLE']:
        props = row['properties']
        if props['ORIGINE'] not in devices or props['EXTREMITE'] not in devices: raise ValueError('DESIGN_CABLE_REFERENCE')
        if props['CODE_INFRA'] is not None and props['CODE_INFRA'] not in indexes['INFRASTRUCTURE']: raise ValueError('DESIGN_INFRA_REFERENCE')
        if row['geometry'] is not None:
            xy = list(shape(row['geometry']).coords)
            for pt, code in [(xy[0],props['ORIGINE']), (xy[-1],props['EXTREMITE'])]:
                if Point(pt).distance(shape(devices[code]['geometry']))>1e-8: raise ValueError('DESIGN_ENDPOINT_GEOMETRY')
    for code, row in indexes['BOITE'].items():
        incoming = row['properties']['CABLE_AMONT']
        if incoming not in indexes['CABLE'] or indexes['CABLE'][incoming]['properties']['EXTREMITE']!=code: raise ValueError('DESIGN_UPSTREAM_REFERENCE')
    for row in package['relationships']['premise_pbo']:
        if row['premise_code'] not in indexes['IMB'] or row['pbo_code'] not in indexes['BOITE']: raise ValueError('DESIGN_PREMISE_REFERENCE')
    totals=Counter();local_totals=Counter();pairs=set()
    for row in package['relationships']['premise_pbo']:
        pair=row['premise_code'],row['pbo_code']
        if pair in pairs:raise ValueError('DESIGN_ALLOCATION_CONSERVATION_DUPLICATE')
        pairs.add(pair);totals[row['premise_code']]+=row['allocated_units'];local_totals[row['pbo_code']]+=row['allocated_units']
        if sum(row['allocations'].values())!=row['allocated_units']:raise ValueError('DESIGN_ALLOCATION_CONSERVATION')
    if any(totals[k]!=r['properties']['NB_LOC_TOT'] for k,r in indexes['IMB'].items()):raise ValueError('DESIGN_PREMISE_CONSERVATION')
    if any(local_totals[k]!=r['properties']['NB_LOGEMENT'] for k,r in indexes['BOITE'].items() if r['properties']['TYPE']=='PBO'):raise ValueError('DESIGN_PBO_CONSERVATION')
    if (len(indexes['IMB'])!=package['source_totals']['premises'] or sum(totals.values())!=package['source_totals']['units']):raise ValueError('DESIGN_FULL_DEMAND_CONSERVATION')
    for row in package['relationships']['cable_infrastructure']:
        if row['cable_code'] not in indexes['CABLE'] or row['infrastructure_code'] not in indexes['INFRASTRUCTURE']: raise ValueError('DESIGN_ROUTE_REFERENCE')
    expected=package.get('association_expectations',{})
    paths=expected.get('cable_paths',{})
    if set(paths)!=set(indexes['CABLE']):raise ValueError('DESIGN_ASSOCIATION_EXPECTATION_BINDING')
    routed=defaultdict(list)
    for row in package['relationships']['cable_infrastructure']:
        if type(row['order']) is not int:raise ValueError('DESIGN_ASSOCIATION_ORDER')
        routed[row['cable_code']].append((row['order'],row['infrastructure_code']))
    for code,keys in paths.items():
        if sorted(routed[code])!=list(enumerate(keys)):raise ValueError('DESIGN_ASSOCIATION_PATH_COVERAGE')
        scalar=indexes['CABLE'][code]['properties']['CODE_INFRA']
        if scalar!=(keys[0] if len(keys)==1 else None):raise ValueError('DESIGN_INFRA_SCALAR_REFERENCE')
    if package['relationships']['premise_pbo']!=expected.get('premise_pbo'):raise ValueError('DESIGN_PREMISE_ASSOCIATION_BINDING')
    boxes=defaultdict(set)
    for row in package['relationships']['premise_pbo']:boxes[row['premise_code']].add(row['pbo_code'])
    for code,row in indexes['IMB'].items():
        keys=boxes[code];single=next(iter(keys)) if len(keys)==1 else None
        actual=row['properties']['BPE_CODE']
        entry=package.get('full_service_contract',{}).get('entry_references',{}).get(code)
        # A scalar entry reference can anchor several explicitly allocated
        # PBOs. It must remain a member of that building's complete relation.
        if actual!=single and not (entry is not None and actual==entry and entry in keys):
            raise ValueError('DESIGN_IMB_SCALAR_REFERENCE')
    for layer in LAYERS:
        if not package['layers'][layer] and layer not in package['absence_reasons']: raise ValueError('DESIGN_EMPTY_LAYER_REASON')
    return dict(schema_and_references='PASS', publication_status='PROVISIONAL', official_acceptance=False,
        counts={k:len(package['layers'][k]) for k in LAYERS}, null_geometry=dict(null_geometry), missing_required=missing,
        missing_required_count=len(missing), absence_reasons=deepcopy(package['absence_reasons']),
        reason='PENDING_MANDATORY_ATTRIBUTES_GEOMETRIES_SUPPORTS_ZONES_AND_ENGINEERING_REVIEW')
