"""Fresh EJA graph, bounded optical screening and complete fixed-indoor replay.

CLI: python eja_solver.py graph|screen|refine|replay request.json [COST|LENGTH]
Engine modules/configuration are read from request.engine_root (the project
directory, or its containing checkout). No previous route/plan is an input.
"""
from shared_entry_policy import apply_shared_entry_policy, validate_frozen_shared_entry_option, public_policy_allowed as shared_public_policy_allowed
from pathlib import Path
from copy import deepcopy
from datetime import datetime, timezone
from itertools import combinations
import hashlib
import importlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
import traceback

import networkx as nx
import numpy as np
from pyproj import CRS, Transformer
from shapely.geometry import Point, LineString, shape, mapping
from shapely.ops import unary_union, transform, nearest_points
from shapely.prepared import prep
from shapely.strtree import STRtree

FIXED_INPUTS = ('original-records', 'source-profile', 'buildings',
                'manual-building-audit', 'system-pbo-allocation', 'schema-bootstrap')
PRICES = {'SOUTERRAIN': 340., 'COLONNE MONTANTE': 50., 'IMMEUBLE': 50., 'FACADE': 50.}
NUMERIC_EPSILON_M = .001
BUSINESS_LAYERS = ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')


def public_policy_allowed(line, policy):
    from courtyard_entry_routing import line_allowed
    return shared_public_policy_allowed(line, policy) and line_allowed(line, policy.get('_courtyard_entry_contract'))


def metric_crs(request=None):
    value=(request or {}).get('metric_crs')
    if value is None:
        try:
            from cad2gis.design.design_metric_context import metric_crs as active_metric_crs
            value=active_metric_crs()
        except ImportError:value='EPSG:32629'
    crs=CRS.from_user_input(value)
    if not crs.is_projected or any(abs(a.unit_conversion_factor-1)>1e-9 for a in crs.axis_info[:2]):
        raise ValueError('DESIGN_METRIC_PROJECTED_METRES_REQUIRED')
    return crs.to_string()


def source_root(request,original):
    roots=[r for r in original['layers']['SITE']if props(r).get('TYPE')=='PM']
    code=request.get('root_code')
    chosen=[r for r in roots if props(r)['CODE']==code]if code else roots
    if len(chosen)!=1:raise ValueError('EXPLICIT_DISTRIBUTION_ROOT_REQUIRED')
    return chosen[0]
ENGINE_MODULES = ('reviewed_surface_routing', 'actual_entry_routing', 'roadside_consolidation',
    'demand_feedback', 'optical_partition', 'joint_distribution_tree', 'goal_network_adapter',
    'goal_finalize', 'building_address_derivation', 'fixed_indoor_survey', 'full_service_candidates',
    'partition_refinement', 'construction_support_choices')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def props(row):
    return row.get('properties', row)


def union_rows(rows):
    if isinstance(rows, dict):
        rows = rows.get('features', [])
    return unary_union([shape(row['geometry']) for row in rows])


def polygons(geom):
    if geom.is_empty:
        return []
    if geom.geom_type == 'Polygon':
        return [geom]
    return [p for g in getattr(geom, 'geoms', []) for p in polygons(g)]


def conservative_record(record, admission=None):
    """Unknown surfaces are geometrically excluded, never reopened by a buffer."""
    out = apply_shared_entry_policy(record,project_id='EJA02')
    layers = out['layers']
    for name, rows in list(layers.items()):
        if isinstance(rows, dict) and rows.get('type') == 'FeatureCollection':
            layers[name] = rows['features']
    if out.get('status') in {'FAIL', 'REJECTED', 'BLOCKED'}:
        raise ValueError('SURFACE_ADMISSION_REJECTED:' + str(out.get('blocking_reasons', [])))
    unknown_rows = list(layers.get('unconfirmed_ground', []))
    unknown_rows.extend(out.get('unknown_ground', []))
    unknown_rows.extend(layers.get('unknown_ground', []))
    if admission:
        unknown_rows.extend(admission.get('unknown_ground', []))
        unknown_rows.extend(admission.get('layers', {}).get('unconfirmed_ground', []))
    layers['unconfirmed_ground'] = unknown_rows
    unknown = union_rows(unknown_rows)
    candidates = union_rows(layers['routing_surface_candidates']).difference(unknown)
    if admission and admission.get('layers', {}).get('routing_surface_candidates'):
        candidates = candidates.intersection(union_rows(admission['layers']['routing_surface_candidates']))
    if candidates.is_empty or not candidates.is_valid:
        raise ValueError('EMPTY_OR_INVALID_CONFIRMED_GROUND')
    layers['routing_surface_candidates'] = [dict(geometry=mapping(candidates), properties={
        'CODE': 'CONSERVATIVE_GROUND', 'basis': 'MULTISOURCE_RESEARCH_UNKNOWN_SUBTRACTED'})]
    policy = out.setdefault('routing_policy', {})
    policy.update(building_boundary_tolerance_m=0, ground_boundary_tolerance_m=0,
                  construction_permission_confirmed=False, greenery_cost_penalty=0)
    out['solver_policy'] = dict(building_engineering_tolerance_m=0,
        ground_engineering_tolerance_m=0, numeric_epsilon_m=NUMERIC_EPSILON_M,
        road_boundary_band_m=1., unknown_ground_subtracted=True,
        roofs_are_ground_survey=False, permission_confirmed=False)
    return out


def front_stage_timings(request):
    """Optional frontend measurements cannot prevent an authorized fresh solve."""
    value = request.get('front_stage_timings', request.get('front_stage_timing',
        request.get('front_stage_timings_file', request.get('front_stage_timing_file'))))
    if value is None:
        return []
    try:
        if isinstance(value, str):
            path = Path(value)
            value = read(path if path.is_absolute() else Path(request.get('input_directory', '.')) / path)
        if isinstance(value, dict):
            if isinstance(value.get('timings'), list):
                value = value['timings']
            elif isinstance(value.get('stages'), list):
                value = value['stages']
            else:
                value = [value]
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            raise ValueError('TIMING_RECORDS_MUST_BE_OBJECTS')
        return [dict(deepcopy(item), timing_source='frontend') for item in value]
    except (OSError, ValueError, TypeError) as error:
        return [dict(stage='front_stage_timing_import', status='UNAVAILABLE',
                     timing_source='frontend', error=str(error), elapsed_seconds=None)]


def validate_export_contract(package):
    """Structural contract consumed directly by qgis_eight_layer_design._build."""
    schema, layers = package.get('schema', {}), package.get('layers', {})
    if set(schema) != set(BUSINESS_LAYERS) or set(layers) != set(BUSINESS_LAYERS):
        raise ValueError('EIGHT_LAYER_SCHEMA_OR_LAYER_NAMES')
    fields = sum(len(columns) for columns in schema.values())
    if fields != 141:
        raise ValueError('EIGHT_LAYER_BUSINESS_FIELDS:' + str(fields))
    for layer in BUSINESS_LAYERS:
        dbf_names = []
        for field, meta in schema[layer].items():
            if set(('dbf_name', 'type', 'width', 'precision', 'description')) - set(meta):
                raise ValueError('EIGHT_LAYER_FIELD_METADATA:' + layer + '.' + field)
            if meta['type'] not in {'Text', 'Integer', 'Double'}:
                raise ValueError('EIGHT_LAYER_FIELD_TYPE:' + layer + '.' + field)
            dbf_names.append(meta['dbf_name'])
        if len(set(dbf_names)) != len(dbf_names):
            raise ValueError('EIGHT_LAYER_DBF_NAME_COLLISION:' + layer)
        for row in layers[layer]:
            if set(row.get('properties', {})) != set(schema[layer]) or 'geometry' not in row:
                raise ValueError('EIGHT_LAYER_ROW_SCHEMA:' + layer)
    if not any(props(row).get('TYPE') == 'PM' for row in layers['SITE']):
        raise ValueError('EIGHT_LAYER_SOURCE_PM_REQUIRED')
    if package.get('publication_status') != 'PROVISIONAL':
        raise ValueError('EIGHT_LAYER_PROVISIONAL_REQUIRED')
    return dict(status='PASS', layers=8, business_fields=fields, site=len(layers['SITE']),
                publication_status='PROVISIONAL', fabricated_nro=False,
                qgis_entrypoint='scripts.qgis_eight_layer_design._build')


def private_ground_allowed(line, owner, policy):
    """Only owned building interior and exact previously authorized endpoint tails."""
    from manual_graph_constraints import manual_allowed
    contract = policy.get('_courtyard_entry_contract')
    if contract:
        from courtyard_entry_routing import line_allowed
        if not line_allowed(line, contract):
            return False
        for group in contract['groups']:
            if owner in group['members'] and not shape(group['region']).buffer(NUMERIC_EPSILON_M).covers(line):
                return False
    if policy.get('_manual_graph_constraints') and not manual_allowed(line,policy['_manual_graph_constraints']):
        return False
    unknown = policy.get('_unknown_ground')
    if unknown is not None and line.intersection(unknown).length > NUMERIC_EPSILON_M:
        return False
    target = Point(line.coords[-1])
    cache = policy.setdefault('_private_allowed_cache', {})
    cache_key = owner, tuple(target.coords[0])
    if cache_key in cache:
        return cache[cache_key].covers(line)
    allowed = policy['public_allowed'].union(policy['buildings'][owner])
    for exception in policy.get('fixed_entry_endpoint_exceptions', []):
        if exception.get('authorization') != 'USER_CONFIRMED' or exception.get('owner') != owner:
            continue
        if target.distance(shape(exception['target'])) > NUMERIC_EPSILON_M:
            continue
        foreign = policy['buildings'].get(exception.get('foreign_building'))
        if foreign is None or not foreign.contains(target):
            continue
        from shapely.ops import nearest_points
        contact = nearest_points(foreign.boundary, target)[0]
        depth = contact.distance(target)
        if depth <= exception.get('max_depth_m', -1):
            # A narrow numerical cover of this one terminal segment is not a
            # global corridor or permission to traverse the foreign building.
            allowed = allowed.union(LineString([contact, target]).buffer(NUMERIC_EPSILON_M))
    cache[cache_key] = prep(allowed.buffer(NUMERIC_EPSILON_M))
    return cache[cache_key].covers(line)


def visibility_subset(indices, geometries, origin, limit):
    """Finite angularly distributed proposals; every retained edge is checked."""
    values = []
    for index in indices:
        point = geometries[index]
        values.append((origin.distance(point), int(index), math.atan2(point.y-origin.y, point.x-origin.x)))
    values.sort()
    if len(values) <= limit:
        return [item[1] for item in values]
    sectors = {}
    for distance, index, angle in values:
        sector = int((angle + math.pi) / (2*math.pi) * 32) % 32
        sectors.setdefault(sector, []).append((distance, index))
    selected = set()
    for rows in sectors.values():
        selected.add(rows[0][1]); selected.add(rows[-1][1])
    for _, index, _ in values:
        if len(selected) >= limit:
            break
        selected.add(index)
    return sorted(selected)


def selection_key(row, mode):
    account = row['accounting']
    return ((account['length_objective_m'] if mode == 'LENGTH' else account['total_mad']), row['candidate'])


def catalogue_quote(quote):
    quote = dict(quote)
    quote.pop('total_mad_with_10percent', None)
    quote.update(total_mad=sum(quote['cost_components'].values()), contingency_fraction=0, vat_added=False)
    return quote


def budget(request, name, default):
    value = request.get('budgets', {}).get(name, default)
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError('INVALID_BUDGET:' + name)
    return float(value)


def engine(request):
    root = Path(request['engine_root']).resolve()
    if not (root / 'cad2gis').is_dir():
        root = root / 'project'
    if not (root / 'cad2gis/design/reviewed_surface_routing.py').is_file():
        raise ValueError('ENGINE_REVIEWED_SURFACE_MODULE_MISSING:' + str(root))
    # Avoid Python bytecode writes to the frozen engine checkout.
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root))
    try:
        from cad2gis.design.design_metric_context import set_metric_crs
        set_metric_crs(request.get('metric_crs','EPSG:32629'))
    except ImportError:
        if request.get('metric_crs') not in (None,'EPSG:32629',32629):
            raise ValueError('GENERIC_METRIC_CONTEXT_NOT_PACKAGED')
    if request.get('price_catalog'):
        from generic_engine_config import configure_catalogue
        configure_catalogue(request['price_catalog'])
        value=read(request['price_catalog'])if isinstance(request['price_catalog'],str)else request['price_catalog']
        PRICES.update(value['infrastructure'])
    return root


def module(name):
    return importlib.import_module('cad2gis.design.' + name)


def runtime_preflight(request):
    root = engine(request)
    for name in ENGINE_MODULES:
        try:
            imported = module(name)
        except ImportError as error:
            raise ValueError('PORTABLE_ENGINE_DEPENDENCY_MISSING:' + name + ':' + str(error)) from error
        if not Path(imported.__file__).resolve().is_relative_to(root):
            raise ValueError('ENGINE_MODULE_RESOLVED_OUTSIDE_RUNTIME:' + name)
    schema = module('eight_layer_output').load_schema()
    if sum(len(fields) for fields in schema.values()) != 141:
        raise ValueError('PORTABLE_ENGINE_141_FIELD_SCHEMA_REQUIRED')
    configs = ['layer_fields.json', 'morocco_template_schema.json', 'field_truncation_aliases.json',
               'qgis_value_domain_profiles.json', 'value_domains/l_cable_type.csv',
               'value_domains/l_boite_type_structure.csv', 'value_domains/l_type_log.csv',
               'value_domains/l_site_type.csv']
    for name in configs:
        if not (root / 'config' / name).is_file():
            raise ValueError('PORTABLE_ENGINE_CONFIG_MISSING:' + name)
    return dict(engine_layout='cad2gis_and_config_siblings',
        required_modules=['cad2gis/design/' + name + '.py' for name in ENGINE_MODULES],
        configuration={name: sha(root / 'config' / name) for name in configs},
        legacy_experiment_script_dependencies=[],
        legacy_absolute_repository_paths_required=False)


def serial(graph):
    return dict(nodes=dict(graph.nodes(data=True)), edges=[dict(from_node=a, to_node=b, **d)
        for a, b, d in graph.edges(data=True)], graph_constraints=deepcopy(graph.graph))


def load_graph(path):
    record = read(path)
    graph = nx.Graph()
    graph.graph.update(deepcopy(record.get('graph_constraints', {})))
    graph.add_nodes_from(record['nodes'].items())
    for edge in record['edges']:
        graph.add_edge(edge['from_node'], edge['to_node'], **{
            k: v for k, v in edge.items() if k not in {'from_node', 'to_node'}})
    return graph


def input_pins(request):
    inp = Path(request['input_directory'])
    paths = [inp / (name + '.json') for name in (*FIXED_INPUTS, 'design-surfaces')]
    paths.extend(inp/name for name in ['source-contract.json','indoor-planning-inputs.json','indoor-planning-audit.json']if (inp/name).is_file())
    admission = request.get('surface_admission_file', request.get('surface_admission'))
    if isinstance(admission, str):
        path = Path(admission)
        paths.append(path if path.is_absolute() else inp / path)
    elif (inp / 'surface-admission.json').is_file():
        paths.append(inp / 'surface-admission.json')
    return {str(p.resolve()): sha(p) for p in paths}


def prepare_graph_inputs(request):
    """Trusted graph-only copy hook after the UI has finished surface admission.

    Source contracts and prepared surfaces remain immutable. Subsequent graph
    invocations verify the receipt; screen/replay never invoke this function.
    """
    if not request.get('prepared_fixed_input_directory'):
        return dict(status='NOT_CONFIGURED', reused_frozen_inputs=False)
    started, started_utc = time.perf_counter(), utc()
    fixed = Path(request['prepared_fixed_input_directory']).resolve()
    if not request.get('surface_directory'):
        raise ValueError('SURFACE_DIRECTORY_REQUIRED_FOR_TRUSTED_GRAPH_HOOK')
    surface = Path(request['surface_directory']).resolve()
    dest = Path(request['input_directory']).resolve()
    for protected in (fixed, surface):
        if dest == protected or dest.is_relative_to(protected) or protected.is_relative_to(dest):
            raise ValueError('INPUT_DIRECTORY_OVERLAPS_PREPARED_SOURCE:' + str(protected))
    if not fixed.is_dir() or not surface.is_dir():
        raise ValueError('PREPARED_FIXED_OR_SURFACE_DIRECTORY_MISSING')
    sources = {name + '.json': fixed / (name + '.json') for name in FIXED_INPUTS}
    sources['design-surfaces.json'] = surface / 'design-surfaces.json'
    for name, source in sources.items():
        root = surface if name == 'design-surfaces.json' else fixed
        if not source.resolve().is_relative_to(root) or not source.is_file():
            raise ValueError('PREPARED_SOURCE_FILE_MISSING_OR_ESCAPES_DIRECTORY:' + name)
    source_hashes = {name: sha(path) for name, path in sources.items()}
    receipt_path = dest / 'input-preparation-receipt.json'
    if receipt_path.is_file():
        receipt = read(receipt_path)
        if receipt.get('source_files_sha256') != source_hashes:
            raise ValueError('PREPARED_SOURCE_CHANGED_NEW_INPUT_DIRECTORY_REQUIRED')
        for name, expected in receipt.get('input_files_sha256', {}).items():
            path = dest / name
            if not path.is_file() or sha(path) != expected:
                raise ValueError('FROZEN_INPUT_CHANGED:' + name)
        if set(receipt.get('input_files_sha256', {})) != set(sources):
            raise ValueError('FROZEN_INPUT_RECEIPT_INCOMPLETE')
        return dict(receipt, reused_frozen_inputs=True)
    if dest.exists() and any(dest.iterdir()):
        raise ValueError('TRUSTED_GRAPH_INPUT_DIRECTORY_NOT_EMPTY')
    buildings = read(sources['buildings.json'])
    record = read(sources['design-surfaces.json'])
    rows = record.get('layers', {}).get('buildings', [])
    rows = rows.get('features', []) if isinstance(rows, dict) else rows
    codes = [props(row).get('CODE') for row in rows]
    if (not isinstance(buildings, dict) or not codes or any(not isinstance(c, str) or not c for c in codes)
            or len(set(codes)) != len(codes) or set(codes) != set(buildings)):
        raise ValueError('SURFACE_FIXED_BUILDING_CODE_MISMATCH')
    for index, code in enumerate(codes):
        if not isinstance(buildings[code], dict):
            raise ValueError('FIXED_BUILDING_RECORD_REQUIRED:' + code)
        buildings[code]['owned_roof_indices'] = [index]
    # Validate every JSON before beginning the copy, including the fixed
    # original point/route inventory. No CODE, point, slot, or line is changed.
    for path in sources.values():
        read(path)
    dest.mkdir(parents=True, exist_ok=True)
    for name, source in sources.items():
        if name == 'buildings.json':
            dump(dest / name, buildings)
        else:
            shutil.copy2(source, dest / name)
    receipt = dict(status='PREPARED_FIXED_INPUTS', reused_frozen_inputs=False,
        prepared_fixed_input_directory=str(fixed), surface_directory=str(surface),
        source_files_sha256=source_hashes, input_files_sha256={name: sha(dest / name) for name in sources},
        surface_building_code_order=codes, rebound_buildings=len(codes),
        source_files_modified=False, source_points_or_routes_modified=False,
        changed_input_building_fields=['owned_roof_indices'],
        started_utc=started_utc, finished_utc=utc(), elapsed_seconds=time.perf_counter()-started,
        clock='time.perf_counter')
    dump(receipt_path, receipt)
    return receipt


def verify_pins(request):
    saved = read(Path(request['output_directory']) / 'graph/input-pins.json')
    actual = input_pins(request)
    if saved != actual:
        raise ValueError('INPUT_CHANGED_SINCE_FRESH_GRAPH')
    return actual


def admission_record(request):
    inp = Path(request['input_directory'])
    value = request.get('surface_admission', request.get('surface_admission_file'))
    if value is None:
        path = inp / 'surface-admission.json'
        value = read(path) if path.is_file() else {}
    elif isinstance(value, str):
        path = Path(value)
        value = read(path if path.is_absolute() else inp / path)
    if not isinstance(value, dict):
        raise ValueError('SURFACE_ADMISSION_OBJECT_REQUIRED')
    if value.get('status') in {'FAIL', 'REJECTED', 'BLOCKED'}:
        raise ValueError('SURFACE_ADMISSION_REJECTED:' + json.dumps(value, ensure_ascii=False))
    return value


def source_contract(request):
    inp = Path(request['input_directory'])
    original = read(inp / 'original-records.json')
    buildings = read(inp / 'buildings.json')
    from generic_source_contract import validate_input_contract
    original.setdefault('metric_crs',metric_crs(request))
    frozen=read(inp/'source-contract.json')if (inp/'source-contract.json').is_file()else None
    if request.get('require_source_contract') and frozen is None:raise ValueError('FROZEN_SOURCE_INVENTORY_REQUIRED')
    validate_input_contract(original,buildings,frozen,root_code=request.get('root_code'))
    return original, buildings


def validate_final_fixed_positions(package, original, indoor):
    metric=original.get('metric_crs',metric_crs())
    project = Transformer.from_crs(original['crs'], metric, always_xy=True).transform
    actual_project = Transformer.from_crs(package['crs'], metric, always_xy=True).transform
    if {props(r)['CODE']for r in package['layers']['SITE']}!={props(r)['CODE']for r in original['layers']['SITE']}:
        raise ValueError('SOURCE_SITE_IDENTITY_CHANGED_OR_FABRICATED')
    aliases = indoor.get('imb_code_aliases', {})
    for layer in ['SITE', 'IMB']:
        actual = {props(r)['CODE']: r for r in package['layers'][layer]}
        for row in original['layers'][layer]:
            code = props(row)['CODE']
            key = aliases.get(code, code) if layer == 'IMB' else code
            if key not in actual or transform(project, shape(row['geometry'])).distance(
                    transform(actual_project, shape(actual[key]['geometry']))) > .0001:
                raise ValueError('SOURCE_POSITION_CHANGED:' + layer + ':' + code)
            if layer == 'IMB' and props(actual[key])['NB_LOC_TOT'] != props(row)['NB_LOC_TOT']:
                raise ValueError('SOURCE_FINAL_DEMAND_CHANGED:' + code)
    # The resource adapter standardizes output codes. Prove a one-to-one
    # coordinate identity rather than treating a renamed PBO as a moved point.
    source = {props(r)['CODE']: transform(project, shape(r['geometry']))
              for r in original['layers']['BOITE'] if props(r).get('TYPE') == 'PBO'}
    actual = {props(r)['CODE']: transform(actual_project, shape(r['geometry']))
              for r in package['layers']['BOITE'] if props(r).get('TYPE') == 'PBO'}
    if len(source) != len(actual):
        raise ValueError('SOURCE_PBO_COUNT_CHANGED')
    identities = nx.Graph()
    source_nodes = [('source', code) for code in source]
    identities.add_nodes_from(source_nodes, bipartite=0)
    identities.add_nodes_from([('delivery', code) for code in actual], bipartite=1)
    for code, point in source.items():
        for alias, candidate in actual.items():
            if point.distance(candidate) <= .0001:
                identities.add_edge(('source', code), ('delivery', alias))
    match = nx.algorithms.bipartite.maximum_matching(identities, top_nodes=source_nodes)
    missing = [code for _, code in source_nodes if ('source', code) not in match]
    if missing:
        raise ValueError('SOURCE_PBO_POSITION_CHANGED:' + ','.join(missing))
    aliases = {code: match[('source', code)][1] for code in source}
    return dict(status='PASS', pbo_source_to_delivery=aliases,
        pbo_count=len(source), maximum_pbo_displacement_m=max(
            (source[code].distance(actual[alias]) for code, alias in aliases.items()), default=0),
        source_positions_changed=False, output_identifiers_standardized=True)


def preserve_service_scope(seed, tree):
    """Research image coverage is not the source PM/NRO administrative extent."""
    output = deepcopy(seed)
    zone = output.get('service_zone_design')
    if not zone or not zone.get('boundary_geometry') or not zone.get('source_refs'):
        raise ValueError('FROZEN_SOURCE_PM_SCOPE_REQUIRED')
    project = Transformer.from_crs(zone['boundary_crs'], metric_crs(), always_xy=True).transform
    boundary = transform(project, shape(zone['boundary_geometry']))
    lines = [shape(data['geometry']) for _, _, data in tree.edges(data=True)]
    outside = sum(line.difference(boundary.buffer(NUMERIC_EPSILON_M)).length for line in lines)
    if outside > NUMERIC_EPSILON_M:
        raise ValueError('NEW_TREE_OUTSIDE_FROZEN_PM_SCOPE:' + str(outside))
    parent = output.get('design_scope', {}).get('parent_znro')
    if parent:
        parent_project = Transformer.from_crs(output['crs'], metric_crs(), always_xy=True).transform
        region = transform(parent_project, shape(parent['geometry']))
        if not region.buffer(NUMERIC_EPSILON_M).covers(boundary):
            raise ValueError('FROZEN_PM_SCOPE_OUTSIDE_SOURCE_PARENT')
    return output, dict(status='PASS', source_pm_boundary_preserved=True,
        source_parent_changed=False, source_nro_site_invented=False,
        outside_source_pm_scope_m=outside, research_scope_used_for_routing_only=True,
        boundary_basis=zone['boundary_basis'], source_refs=zone['source_refs'])


def context(request):
    engine(request)
    out = Path(request['output_directory'])
    original, buildings = source_contract(request)
    record = read(out / 'graph/design-surfaces.json')
    validate_frozen_shared_entry_option(request,record,project_id=request.get('project_id','EJA02'))
    record=apply_shared_entry_policy(record,project_id=request.get('project_id','EJA02'))
    reviewed = module('reviewed_surface_routing')
    from manual_graph_constraints import install_manual_hooks
    install_manual_hooks(reviewed,record)
    policy = reviewed.admit_surfaces(record, tolerance_m=0)
    policy['_unknown_ground'] = union_rows(record['layers'].get('unconfirmed_ground', []))
    policy['fixed_entry_points'] = {code: [shape(slot['geometry']) for slot in b['slots']]
                                    for code, b in buildings.items()}
    for code, building in buildings.items():
        building['owned_roof_indices'] = [list(policy['buildings']).index(code)]
    road = reviewed.road_policy(policy['roads'], verge_m=1.)
    fresh = load_graph(out / 'graph/public-graph.json')
    policy['_fixed_pm_lead'] = unary_union([shape(d['geometry']) for _, _, d in fresh.edges('root', data=True)])
    portal_file=out/'graph/project-portals.json'
    if portal_file.is_file()and read(portal_file).get('gates'):
        from generic_portal_routing import restore_project_portals
        policy=restore_project_portals(policy,record,read(portal_file)['gates'],
            groups=request.get('generic_portal_groups',request.get('generic_group_entry_groups',[])))
    return out, original, buildings, record, policy, road


def check_line(line, road):
    return module('reviewed_surface_routing').road_route_allowed(line, road)


def private_line(public_point, target, owner, policy, road):
    line = module('reviewed_surface_routing').entry_line(public_point, target, owner, policy)
    if line is None or not private_ground_allowed(line, owner, policy) or not check_line(line, road):
        return None
    return line


def private_polyline_options(public_points, target, owner, policy, road, *, seconds=5., max_options=8):
    """Bounded new private bends entirely inside existing admitted/owned ground.

    This never creates a public corridor, moves a source point, fills unknown
    ground, or generalizes an authorized point-specific foreign-roof exception.
    """
    started = time.perf_counter()
    own = policy['buildings'][owner]
    unknown = policy.get('_unknown_ground', unary_union([]))
    free = policy['public_allowed']
    if own.distance(free) > 2*NUMERIC_EPSILON_M or not own.buffer(NUMERIC_EPSILON_M).covers(target):
        return []
    if any(x.get('owner') == owner for x in policy.get('fixed_entry_endpoint_exceptions', [])):
        return []
    foreign = unary_union([g for code, g in policy['buildings'].items() if code != owner] + policy['other_buildings'])
    private = own.intersection(policy['scope']).difference(unknown).difference(foreign)
    private = unary_union([g for g in polygons(private) if g.buffer(NUMERIC_EPSILON_M).covers(target)])
    if private.is_empty or private.distance(free) > 2*NUMERIC_EPSILON_M:
        return []
    permitted = prep(free.union(private).intersection(policy['scope']).difference(foreign).difference(unknown).buffer(NUMERIC_EPSILON_M))
    points, indices = [target], {tuple(target.coords[0]): 0}
    terminals = {}
    def add(point):
        key = round(point.x, 7), round(point.y, 7)
        if key not in indices:
            indices[key] = len(points); points.append(Point(key))
        return indices[key]
    for polygon in polygons(private.simplify(.05)):
        for ring in [polygon.exterior, *polygon.interiors]:
            for xy in ring.coords:
                point = Point(xy)
                if permitted.covers(point):
                    add(point)
    def contacts(geom):
        if geom.geom_type == 'Point':
            add(geom)
        elif geom.geom_type in {'LineString', 'LinearRing'}:
            for xy in geom.coords:
                add(Point(xy))
            for distance in range(0, int(geom.length)+1):
                add(geom.interpolate(distance))
        else:
            for part in getattr(geom, 'geoms', []):
                contacts(part)
    contacts(private.boundary.intersection(free))
    host_pool = {name for _, name, _ in sorted((p.distance(target), name, p) for name, p in public_points.items())[:32]}
    public_prepared = prep(free)
    for point in list(points):
        if public_points and public_prepared.covers(point):
            host_pool.add(min(public_points, key=lambda name: public_points[name].distance(point)))
    for distance, name, point in sorted((public_points[name].distance(target), name, public_points[name]) for name in host_pool):
        if distance <= 65 and permitted.covers(point):
            terminals[add(point)] = name
    # An unusually fragmented ownership envelope is diagnosed rather than
    # granted an unbounded private route search or a simplified free surface.
    if len(points) > 256 or not terminals:
        return []
    graph = nx.Graph(); graph.add_nodes_from(range(len(points)))
    for i, point in enumerate(points):
        if time.perf_counter()-started > seconds:
            return []
        for j in range(i+1, len(points)):
            line = LineString([point, points[j]])
            if line.length <= .001 or line.length > 65 or not permitted.covers(line):
                continue
            if line.intersection(unknown).length > .001 or line.intersection(foreign).length > .001 or not check_line(line, road):
                continue
            graph.add_edge(i, j, weight=line.length)
    distances, paths = nx.single_source_dijkstra(graph, 0, weight='weight')
    rows = []
    for distance, n in sorted((distances[n], n) for n in terminals if n in distances):
        if distance > 65:
            continue
        line = LineString([points[k] for k in paths[n][::-1]])
        if not private_ground_allowed(line, owner, policy) or not check_line(line, road):
            continue
        rows.append(dict(node=terminals[n], geometry=mapping(line), length_m=line.length,
            owned_roof_indices=[list(policy['buildings']).index(owner)],
            entry_geometry_basis='FRESH_BOUNDED_OWNED_PRIVATE_VISIBILITY', requires_review=True,
            unknown_ground_opened=False, foreign_building_crossed=False, permission_confirmed=False))
        if len(rows) >= max_options:
            break
    return rows


def graph_job(request, payload):
    graph_started = time.perf_counter()
    def progress(phase, **values):
        print(json.dumps(dict(phase=phase, elapsed_seconds=time.perf_counter()-graph_started,
            utc=utc(), **values)), flush=True)
    progress('ENGINE_PREFLIGHT')
    runtime = runtime_preflight(request)
    out = Path(request['output_directory']) / 'graph'
    if (out / 'public-graph.json').exists():
        raise ValueError('FRESH_GRAPH_ALREADY_EXISTS:' + str(out))
    input_preparation = prepare_graph_inputs(request)
    if input_preparation['status'] != 'NOT_CONFIGURED':
        dump(out / 'input-preparation-audit.json', input_preparation)
        progress('FIXED_INPUTS_PREPARED', rebound_buildings=input_preparation['rebound_buildings'],
                 reused_frozen_inputs=input_preparation['reused_frozen_inputs'])
    original, buildings = source_contract(request)
    admission = admission_record(request)
    frozen_record=read(Path(request['input_directory']) / 'design-surfaces.json')
    validate_frozen_shared_entry_option(request,frozen_record,project_id=request.get('project_id','EJA02'))
    record = conservative_record(frozen_record, admission)
    progress('SURFACES_NORMALIZED')
    reviewed = module('reviewed_surface_routing')
    from manual_graph_constraints import install_manual_hooks,inject_manual_vertices,attach_manual_candidates
    install_manual_hooks(reviewed,record)
    policy = reviewed.admit_surfaces(record, tolerance_m=0)
    policy['_unknown_ground'] = union_rows(record['layers'].get('unconfirmed_ground', []))
    if CRS.from_user_input(policy['crs']) != CRS.from_user_input(metric_crs(request)):
        raise ValueError('SURFACE_PROJECT_METRIC_CRS_MISMATCH')
    if set(buildings) != set(policy['buildings']):
        raise ValueError('SURFACE_BUILDING_CODES:' + str(sorted(set(buildings) ^ set(policy['buildings']))))
    if record['layers'].get('IMB_source'):
        source_imbs = {props(r)['CODE']: r for r in original['layers']['IMB']}
        project = Transformer.from_crs(original['crs'], metric_crs(request), always_xy=True).transform
        seen = set()
        for row in record['layers']['IMB_source']:
            code = props(row)['CODE']
            if code in seen or code not in source_imbs or shape(row['geometry']).distance(
                    transform(project, shape(source_imbs[code]['geometry']))) > .0001:
                raise ValueError('SURFACE_SOURCE_IMB_POSITION:' + code)
            seen.add(code)
        if seen != set(buildings):
            raise ValueError('SURFACE_SOURCE_IMB_COVERAGE')
    if policy['roads'].is_empty and not request.get('no_roads_confirmed',False):
        raise ValueError('ROAD_SURFACE_REQUIRED')
    policy['fixed_entry_points'] = {c: [shape(s['geometry']) for s in b['slots']] for c, b in buildings.items()}
    free = policy['public_allowed']
    # Prepared predicates accelerate the exact admitted polygon. They do not
    # buffer/simplify it or alter engineering tolerances.
    prepared_free = prep(free)
    road = reviewed.road_policy(policy['roads'], verge_m=1.)
    points, keys = {}, {}

    def node(point):
        if road['core'].contains(point):
            return None
        xy = (round(point.x, 4), round(point.y, 4))
        if xy not in keys:
            key = 'surface:' + str(len(keys) + 1)
            keys[xy] = key
            points[key] = Point(xy)
        return keys[xy]

    bearings = np.zeros(90)
    for geom in policy['buildings'].values():
        for polygon in polygons(geom):
            for a, b in zip(polygon.exterior.coords, list(polygon.exterior.coords)[1:]):
                length = math.dist(a, b)
                if length > 4:
                    angle = math.atan2(b[1] - a[1], b[0] - a[0]) % (math.pi / 2)
                    bearings[round(math.degrees(angle)) % 90] += length
    theta = math.radians(int(bearings.argmax()))
    cosine, sine = math.cos(theta), math.sin(theta)
    origin = free.centroid
    ring_sampling = request.get('ring_sampling_simplify_m', .5)
    neighbour_limit = request.get('visibility_neighbour_limit', 128)
    station_spacing = request.get('crossing_station_spacing_m', 2.)
    if type(ring_sampling) not in (int, float) or not 0 <= ring_sampling <= 1:
        raise ValueError('RING_SAMPLING_SIMPLIFY')
    if type(neighbour_limit) is not int or not 64 <= neighbour_limit <= 512:
        raise ValueError('VISIBILITY_NEIGHBOUR_LIMIT')
    if type(station_spacing) not in (int, float) or not 0 <= station_spacing <= 4:
        raise ValueError('CROSSING_STATION_SPACING')
    for geom in [*policy['buildings'].values(), *policy['other_buildings'], free]:
        # Offset nodes are candidates; every point and segment still requires
        # coverage by the zero-engineering-tolerance admitted public surface.
        shell = (geom.buffer(.3, join_style=2).simplify(min(.25, ring_sampling))
                 if geom is not free else geom.simplify(ring_sampling))
        for polygon in polygons(shell):
            for ring in [polygon.exterior, *polygon.interiors]:
                for xy in ring.coords:
                    point = Point(xy)
                    if prepared_free.covers(point):
                        node(point)
    xmin, ymin, xmax, ymax = free.bounds
    radius = max(origin.distance(Point(x, y)) for x in (xmin, xmax) for y in (ymin, ymax)) + 5
    spacing = request.get('grid_spacing_m', 4.)
    if type(spacing) not in (int, float) or not 1 <= spacing <= 10:
        raise ValueError('GRID_SPACING')
    for x in np.arange(-radius, radius + spacing, spacing):
        for y in np.arange(-radius, radius + spacing, spacing):
            point = Point(origin.x + x * cosine - y * sine, origin.y + x * sine + y * cosine)
            if prepared_free.covers(point):
                node(point)
    for building in buildings.values():
        target = shape(building['slots'][0]['geometry'])
        contact = nearest_points(free, target)[0]
        if prepared_free.covers(contact):
            node(contact)
    manual_ledger=inject_manual_vertices(points,policy,road,check_line)
    crossings = []
    crossing_stations = set()
    progress('EXACT_SURFACE_NODES', nodes=len(points))
    for point in (list(points.values())if not road['core'].is_empty else []):
        if road['core'].distance(point) > 5:
            continue
        boundary = road['segments'][road['index'].nearest(point)]
        a, b = boundary.coords
        dx, dy = b[0] - a[0], b[1] - a[1]
        norm = math.hypot(dx, dy)
        dx, dy = -dy / norm, dx / norm
        cast = LineString([(point.x - dx * 45, point.y - dy * 45),
                           (point.x + dx * 45, point.y + dy * 45)]).intersection(road['core'])
        parts = [g for g in getattr(cast, 'geoms', [cast]) if g.geom_type == 'LineString' and not g.is_empty and g.distance(point) < 8]
        if not parts:
            continue
        part = min(parts, key=lambda g: g.distance(point))
        a, b = list(part.coords)[0], list(part.coords)[-1]
        vx, vy = b[0] - a[0], b[1] - a[1]
        norm = math.hypot(vx, vy)
        if norm < .1:
            continue
        a = Point(a[0] - vx / norm * .5, a[1] - vy / norm * .5)
        b = Point(b[0] + vx / norm * .5, b[1] + vy / norm * .5)
        line = LineString([a, b])
        if prepared_free.covers(line) and public_policy_allowed(line,policy) and check_line(line, road):
            midpoint = line.interpolate(.5, normalized=True)
            angle = math.atan2(b.y-a.y, b.x-a.x) % math.pi
            station = ((round(midpoint.x/station_spacing), round(midpoint.y/station_spacing), round(angle/math.pi*8))
                       if station_spacing else (midpoint.x, midpoint.y, angle))
            if station in crossing_stations:
                continue
            crossing_stations.add(station)
            u, v = node(a), node(b)
            if u and v:
                crossings.append((u, v))
    graph = nx.Graph()
    names = list(points)
    geoms = list(points.values())
    if not geoms:
        raise ValueError('NO_ADMITTED_PUBLIC_NODES')
    index = STRtree(geoms)
    for key, point in points.items():
        graph.add_node(key, geometry=mapping(point), support_cost_mad=6000.)
    for i, a in enumerate(names):
        if i % 500 == 0:
            progress('EXACT_VISIBILITY', processed=i, total=len(names), edges=graph.number_of_edges())
        nearby = [int(j) for j in index.query(geoms[i], predicate='dwithin', distance=45) if j > i]
        for j in visibility_subset(nearby, geoms, geoms[i], neighbour_limit):
            line = LineString([geoms[i], geoms[j]])
            if line.length > .05 and prepared_free.covers(line) and public_policy_allowed(line,policy) and check_line(line, road):
                graph.add_edge(a, names[j], geometry=mapping(line), length_m=line.length,
                               source_id='FRESH_MULTISOURCE_VISIBILITY')
    for a, b in crossings:
        line = LineString([points[a], points[b]])
        if prepared_free.covers(line) and public_policy_allowed(line,policy) and check_line(line, road):
            graph.add_edge(a, b, geometry=mapping(line), length_m=line.length,
                           source_id='FRESH_NORMAL_ROAD_CROSSING')
    manual_ledger.update(attach_manual_candidates(graph,points,policy,road,check_line))
    dump(out / 'manual-graph-constraint-ledger.json',manual_ledger)
    project = Transformer.from_crs(original['crs'], metric_crs(request), always_xy=True).transform
    root = transform(project, shape(source_root(request,original)['geometry']))
    # The fixed source PM may be inside its own interpreted building. Only
    # that source-owned lead is admitted, with unknown ground still excluded.
    owned = [g for g in policy['buildings'].values() if g.covers(root)]
    root_allowed = free.union(unary_union(owned))
    unknown = union_rows(record['layers'].get('unconfirmed_ground', []))
    root_allowed = root_allowed.difference(unknown)
    from public_route_simplification import attach_legal_pm_access
    root_access=attach_legal_pm_access(graph,root,points,
        ground_validator=prep(root_allowed).covers,
        road_validator=lambda line:public_policy_allowed(line,policy) and check_line(line,road))
    points['root']=root
    portal_result=dict(gates=[],entry_options={},pending=[])
    if record['layers'].get('shared_boundary_corridors'):
        from generic_portal_routing import attach_project_portals
        portal_result=attach_project_portals(graph,points,policy,road,record,buildings,
            request.get('generic_portal_groups',request.get('generic_group_entry_groups',[])),
            entry_line=reviewed.entry_line,road_route_allowed=reviewed.road_route_allowed)
    dump(out/'project-portals.json',portal_result)
    graph = graph.subgraph(nx.node_connected_component(graph, 'root')).copy()
    progress('ROOT_COMPONENT', nodes=len(graph), edges=graph.number_of_edges())
    # Keep this fresh attempt reviewable when one immutable entry blocks the
    # full project. It is deliberately not named public-graph.json and cannot
    # be consumed by screen/replay before complete entry admission passes.
    dump(out / 'fresh-public-graph-checkpoint.json', serial(graph))
    dump(out / 'fresh-graph-checkpoint-proof.json', dict(status='CANDIDATE_GRAPH_ENTRIES_UNVERIFIED',
        source_input_pins=input_pins(request), old_selected_routes_used=False,
        nodes=len(graph), edges=graph.number_of_edges(), official_acceptance=False))
    options, blocked, entry_audit = {}, [], []
    for code, b in sorted(buildings.items()):
        target = shape(b['slots'][0]['geometry'])
        rows = []
        for distance, n in sorted((p.distance(target), n) for n, p in points.items() if n in graph and not str(n).startswith('portal:')):
            if distance > 65:
                break
            line = private_line(points[n], target, code, policy, road)
            if line is not None:
                rows.append(dict(node=n, geometry=mapping(line), length_m=line.length,
                    owned_roof_indices=[list(policy['buildings']).index(code)]))
            if len(rows) >= 32:
                break
        direct_count = len(rows)
        if not rows:
            rows = private_polyline_options({n: point for n, point in points.items() if n in graph and not str(n).startswith('portal:')},
                target, code, policy, road, seconds=budget(request, 'private_entry_seconds', 5.))
        rows.extend(row for row in portal_result['entry_options'].get(code,[])if row['node']in graph)
        entry_audit.append(dict(building=code, direct_options=direct_count,
            fresh_private_polyline_options=len(rows) if not direct_count else 0,
            old_route_used=False, unknown_ground_opened=False))
        options[code] = rows
        if not rows:
            blocked.append(dict(building=code, source_pbo=b['slots'][0]['source_pbo_codes'],
                target=mapping(target), reason='NO_ADMITTED_OWNED_ENTRY_WITH_ROAD_AND_UNKNOWN_CHECKS',
                nearest_public=[dict(node=n, distance_m=d) for d, n in sorted((p.distance(target), n) for n, p in points.items() if n in graph)[:6]]))
    dump(out / 'entry-blockers.json', blocked)
    dump(out / 'entry-option-audit.json', entry_audit)
    if blocked:
        raise ValueError('BUILDING_ENTRY_BLOCKED:' + ','.join(r['building'] for r in blocked))
    roofs = list(policy['buildings'].values())
    raw = dict(metric_crs=metric_crs(request), points={n: d['geometry'] for n, d in graph.nodes(data=True)},
        access_evidence={'__surface__': dict(metric_crs=metric_crs(request), area=mapping(policy['public_allowed']),
            roofs=[mapping(g) for g in roofs], hard_roofs=[mapping(policy['deep_buildings'])],
            pavement=mapping(road['core']), road_interpretation_surface=mapping(road['core']))},
        image_surface_contract=dict(source=str(Path(request['input_directory']) / 'design-surfaces.json'),
            tolerance_m=0, road_boundary_band_m=1, manual_outdoor_geometry_seed=False,
            permissions_confirmed=False))
    dump(out / 'design-surfaces.json', record)
    dump(out / 'public-graph.json', serial(graph))
    dump(out / 'entry-options.json', options)
    dump(out / 'raw-road-catalog.json', raw)
    dump(out / 'input-pins.json', input_pins(request))
    proof = dict(status='PASS', graph_origin='FRESH_DESIGN_SURFACES', old_selected_routes_used=False,
        nodes=len(graph), edges=graph.number_of_edges(), buildings=len(buildings), households=sum(b['units']for b in buildings.values()), pbo=sum(len(b['slots'])for b in buildings.values()),
        admission=admission, policy=record['solver_policy'], engine_runtime=runtime, official_acceptance=False)
    proof['candidate_sampling'] = dict(grid_spacing_m=spacing, ring_sampling_simplify_m=ring_sampling,
        visibility_neighbour_limit=neighbour_limit, crossing_station_spacing_m=station_spacing,
        exact_surface_geometry_unchanged=True, every_edge_exactly_validated=True,
        finite_candidate_graph=True, global_optimum_claimed=False)
    proof['pm_access_candidates']=root_access
    proof['project_portals']=dict(admitted=sum(bool(g.get('graph_usable'))for g in portal_result['gates']),
        pending=portal_result['pending'],audit_file='project-portals.json',audit_sha256=sha(out/'project-portals.json'))
    dump(out / 'graph-proof.json', proof)
    return proof


def audit_tree(tree, buildings, policy, road):
    if '_project_portal_gates'in policy:
        from generic_portal_routing import selected_portal_policy
        policy.update(selected_portal_policy(policy,policy['_project_portal_gates'],tree=tree))
    if tree.graph.get('generic_group_entry_limits'):
        from generic_group_constraints import audit as audit_group_limits
        group_audit=audit_group_limits([d['geometry']for _,_,d in tree.edges(data=True)],tree.graph['generic_group_entry_limits'])
        if group_audit['status']!='PASS':raise ValueError('PROJECT_GROUP_ENTRY_LIMIT:'+json.dumps(group_audit))
    contract = tree.graph.get('courtyard_entry_contract')
    policy['_courtyard_entry_contract'] = contract
    if contract:
        from courtyard_entry_routing import audit_entries
        audit = audit_entries([d['geometry'] for _, _, d in tree.edges(data=True)], contract)
        if audit['status'] != 'PASS':
            raise ValueError('COURTYARD_SINGLE_ENTRY_VIOLATION:' + json.dumps(audit))
    failures = []
    for a, b, data in tree.edges(data=True):
        line = shape(data['geometry'])
        pa, pb = shape(tree.nodes[a]['geometry']), shape(tree.nodes[b]['geometry'])
        start, end = Point(line.coords[0]), Point(line.coords[-1])
        endpoint_gap = min(max(pa.distance(start), pb.distance(end)), max(pa.distance(end), pb.distance(start)))
        if endpoint_gap > NUMERIC_EPSILON_M:
            raise ValueError('TREE_EDGE_ENDPOINT:' + str((a, b, endpoint_gap)))
        owner = data.get('private_building')
        if owner:
            target = shape(buildings[owner]['slots'][0]['geometry'])
            if Point(line.coords[0]).distance(target) < Point(line.coords[-1]).distance(target):
                line = LineString(list(line.coords)[::-1])
            valid = private_ground_allowed(line, owner, policy) and check_line(line, road)
        elif a == 'root' or b == 'root':
            # The exact PM lead is checked while generating the fresh graph;
            # it must never be regularized or replaced by another chord.
            valid = policy['_fixed_pm_lead'].buffer(NUMERIC_EPSILON_M).covers(line) and public_policy_allowed(line,policy) and check_line(line, road)
        else:
            valid = policy['public_allowed'].union(policy['_fixed_pm_lead']).buffer(NUMERIC_EPSILON_M).covers(line) and public_policy_allowed(line,policy) and check_line(line, road)
        if not valid:
            failures.append(dict(from_node=a, to_node=b, private_building=owner, geometry=mapping(line)))
    if failures:
        raise ValueError('TREE_SURFACE_CONSTRAINT:' + json.dumps(failures[:5], ensure_ascii=False))


def rebuild_public_backbone(public, selected):
    """Optimize admitted public edges after fixing exactly one owned private leaf."""
    leaves = [(a, b, deepcopy(d)) for a, b, d in selected.edges(data=True) if d.get('private_building')]
    terminals = {'root'}
    for a, b, _ in leaves:
        terminals.update(n for n in [a, b] if n in public)
    component = nx.node_connected_component(public, 'root')
    if not terminals <= component:
        raise ValueError('SHARED_BACKBONE_TERMINAL_DISCONNECTED')
    rebuilt = nx.algorithms.approximation.steiner_tree(public.subgraph(component), terminals,
        weight='length_m', method='mehlhorn').copy()
    for a, b, d in leaves:
        for n in [a, b]:
            if n not in rebuilt:
                rebuilt.add_node(n, **deepcopy(selected.nodes[n]))
        rebuilt.add_edge(a, b, **d)
    if not nx.is_tree(rebuilt) or any(rebuilt.degree(n) != 1 for n in rebuilt if str(n).startswith('entry:')):
        raise ValueError('REBUILT_BACKBONE_PRIVATE_TRANSIT')
    return rebuilt


def build_physical_tree(public, options, mode, guide):
    if mode == 'LENGTH' and guide.startswith('COST'):
        raise ValueError('PRICE_GUIDE_FORBIDDEN_IN_LENGTH_MODE')
    if guide in {'MST_NEAR', 'MST_ROOT'}:
        return module('roadside_consolidation').build_side_steiner(public, 'root', options,
            host_strategy='NEAREST' if guide == 'MST_NEAR' else 'ROOT')
    if guide == 'MST_SHARED':
        selected = module('actual_entry_routing').build_shared_tree(public, 'root', options, guide='LENGTH_SHARE')
        return rebuild_public_backbone(public, selected)
    return module('actual_entry_routing').build_shared_tree(public, 'root', options,
        guide=guide, branch_activation_cost=mode == 'COST')


def tree_job(request, payload):
    verify_pins(request)
    out, original, buildings, record, policy, road = context(request)
    public = load_graph(out / 'graph/public-graph.json')
    options = read(out / 'graph/entry-options.json')
    guide, mode = payload['guide'], payload['mode']

    def construct(base_public,base_options):
        public=base_public;options=deepcopy(base_options)
        local=dict(policy,_entry_cache={},_private_allowed_cache={});courtyard=None
        if guide.startswith('COURTYARD_'):
            if request.get('courtyard_entry_search', {}).get('enabled', True) is False:
                raise ValueError('COURTYARD_ENTRY_SEARCH_DISABLED')
            from courtyard_entry_routing import DEFAULT_GROUPS,group_regions,single_entry_graph,guide_spec
            strategy,physical_guide,pair_required=guide_spec(guide)
            groups=request.get('courtyard_entry_search',{}).get('groups',DEFAULT_GROUPS)
            public,options,courtyard=single_entry_graph(public,options,group_regions(record['layers']['buildings'],groups),strategy=strategy)
            if pair_required:
                from courtyard_entry_routing import pair_entry_graph
                public,options,courtyard=pair_entry_graph(public,options,courtyard)
            local['_courtyard_entry_contract']=courtyard
        else:physical_guide=guide
        from public_route_simplification import select_pm_exit_seed
        public,root_seed=select_pm_exit_seed(public,options,
            demand_weights={c:b['ports']for c,b in buildings.items()}if mode=='COST'and guide!='MST_NEAR'else None)
        tree=build_physical_tree(public,options,mode,physical_guide)
        if '_project_portal_gates'in local:
            from generic_portal_routing import selected_portal_policy
            local.update(selected_portal_policy(local,local['_project_portal_gates'],tree=tree))
        if courtyard:tree.graph['courtyard_entry_contract']=courtyard
        tree,straightening=straighten_current_public_tree(tree,local,road)
        tree,planar=module('actual_entry_routing').planarize_public_tree(tree,'root',{b['entry_node']for b in buildings.values()})
        if request.get('generic_group_entry_contracts'):
            tree.graph['generic_group_entry_limits']=deepcopy(request['generic_group_entry_contracts'])
        elif request.get('generic_group_entry_groups'):
            from generic_group_constraints import contract as group_contract
            tree.graph['generic_group_entry_limits']=group_contract(record['layers']['buildings'],request['generic_group_entry_groups'])
        if courtyard:tree.graph['courtyard_entry_contract']=courtyard
        for a,b,d in tree.edges('root',data=True):
            if public.has_edge(a,b)and shape(d['geometry']).equals(shape(public[a][b]['geometry'])):d['source_id']='FIXED_SOURCE_PM_ACCESS'
        audit_tree(tree,buildings,local,road)
        prices=price_tree(request,tree,original)if mode=='COST'else dict(status='PRICE_FREE')
        crossing=module('roadside_consolidation').audit_road_traversals([shape(d['geometry'])for _,_,d in tree.edges(data=True)],road)
        limit=request.get('full_crossing_limit')
        if limit is not None and crossing['full_crossings']>limit:raise ValueError('FULL_CROSSING_LIMIT:'+str(crossing['full_crossings']))
        result=dict(guide=guide,mode=mode,planarization=planar,support_prices=prices,straightening=straightening,
            root_exit_seed=root_seed,crossings=crossing,physical_unique_m=unary_union([shape(d['geometry'])for _,_,d in tree.edges(data=True)]).length)
        if courtyard:result['courtyard_entry_contract']=courtyard
        return tree,result

    fallback=None
    try:tree,result=construct(public,options)
    except ValueError as error:
        if not str(error).startswith('PROJECT_PORTAL_ENTRY_QUOTA_EXCEEDED'):raise
        from generic_portal_routing import portal_subsets,restrict_portal_graph
        gates=policy.get('_project_portal_gates',[])
        portfolio=portal_subsets(gates,maximum=min(2,request.get('maximum_shared_boundary_entries_per_group',2)),maximum_portfolios=32)
        trials=[];accepted=[];durations=[]
        deadline=payload.get('_worker_deadline_epoch',time.time()+budget(request,'tree_seconds',90.))
        for subset in portfolio['portfolios']:
            # Stop before the next estimated trial exceeds the budget. An
            # unexpectedly slow trial still faces the parent's hard deadline.
            if time.time()+max(3.,max(durations,default=0.)*1.25)>deadline:
                portfolio['audit']['time_budget_exhausted']=True;break
            started=time.perf_counter();row=dict(portfolio=subset)
            try:
                restricted=restrict_portal_graph(public,options,gates,subset['allowed_external_ids'])
                if not restricted['feasible']:raise ValueError('PORTAL_SUBSET_ENTRY_UNREACHABLE:'+str(restricted['reasons']))
                component=restricted['graph'].subgraph(restricted['audit']['root_component_nodes']).copy()
                candidate,details=construct(component,restricted['options'])
                proxy=details['physical_unique_m']
                if mode=='COST':
                    proxy=proxy*PRICES['SOUTERRAIN']+sum(candidate.nodes[n].get('support_cost_mad',6000.)for n in candidate if candidate.degree(n)!=2)
                row.update(status='PASS',physical_screen_proxy=proxy)
                accepted.append((proxy,subset['id'],candidate,details))
            except Exception as rejected:row.update(status='REJECTED',error=str(rejected))
            durations.append(time.perf_counter()-started);row['elapsed_seconds']=durations[-1];trials.append(row)
        if not accepted:raise ValueError('NO_FEASIBLE_PORTAL_SUBSET:'+str(trials))
        _,selected,tree,result=min(accepted,key=lambda r:r[:2])
        fallback=dict(initial_rejection=str(error),selected=selected,portfolio_audit=portfolio['audit'],trials=trials,
            selection_basis='PHYSICAL_COST_PROXY_SCREEN_ONLY'if mode=='COST'else 'PHYSICAL_LENGTH_PROXY_SCREEN_ONLY',
            full_optical_replay_still_required=True,global_optimum_claimed=False)
        tree.graph['generic_portal_subset_search']=fallback
    folder=out/'screens'/mode;path=folder/(guide+'-physical-tree.json');dump(path,serial(tree));result['tree']=str(path)
    if fallback:result['portal_portfolio_search']=fallback
    dump(folder/(guide+'-tree-audit.json'),result)
    return result


def screen_objective(row, physical_unique_m):
    """Cross-tree proxy: optical DP omits each tree's fixed civil contribution."""
    row = dict(row, physical_unique_m=float(physical_unique_m))
    if row['mode'] == 'LENGTH':
        multiplier, basis = 1., 'OPTICAL_CABLE_M_PLUS_PHYSICAL_UNIQUE_M'
    elif row['mode'] == 'COST':
        multiplier, basis = PRICES['SOUTERRAIN'], 'OPTICAL_COST_PLUS_PHYSICAL_UNIQUE_M_TIMES_CIVIL_PRICE'
    else:
        raise ValueError('SCREEN_MODE')
    row.update(screen_objective_proxy=row['screen_score'] + multiplier * physical_unique_m,
               screen_proxy_basis=basis)
    return row


def shared_plan_screen_score(plan, tree, mode):
    """Common proxy for contiguous seeds and exchanged archives; supports shared once."""
    links = [link for group in plan['groups'] for link in group['topology']['links']]
    if mode == 'LENGTH':
        return math.fsum(link['length_m'] for link in links)
    if mode != 'COST':
        raise ValueError('SCREEN_MODE')
    targets = {n for group in plan['groups'] for n in group['targets']}
    devices = [capacity for group in plan['groups'] for capacity in group['topology']['devices'].values()]
    supports = {n for n in tree if n not in targets and (n == 'root' or tree.degree(n) != 2)}
    supports.update(n for group in plan['groups'] for n in group['topology']['devices'])
    support_cost = 0.
    for n in supports:
        price = tree.nodes[n].get('support_cost_mad', 6000.)
        if type(price) not in (int, float) or not math.isfinite(price) or price < 0:
            raise ValueError('SCREEN_SUPPORT_PRICE')
        support_cost += price
    anchors = supports | targets
    visited, pulling = set(), 0
    for anchor in sorted(anchors):
        for neighbor in sorted(tree[anchor]):
            a, b = anchor, neighbor
            if frozenset((a, b)) in visited:
                continue
            length = 0.
            while True:
                visited.add(frozenset((a, b))); length += tree[a][b]['length_m']
                if b in anchors:
                    break
                a, b = b, next(n for n in tree[b] if n != a)
            pulling += max(0, math.ceil((length - 1e-7) / 100.) - 1)
    prices = module('joint_distribution_tree').FO_PRICES
    return (math.fsum(link['length_m'] * prices[link['capacity']] for link in links)
        + 650. * sum(capacity / 144 for capacity in devices) + support_cost + 6000. * pulling)


def ranked_screen_ledger(ledger):
    trees, lengths, rows = {}, {}, []
    for row in ledger:
        path = row['tree']
        if path not in lengths:
            tree = load_graph(path); trees[path] = tree
            lengths[path] = unary_union([shape(d['geometry']) for _, _, d in tree.edges(data=True)]).length
        row = dict(row)
        row['screen_score'] = shared_plan_screen_score(read(row['plan']), trees[path], row['mode'])
        row['screen_cost_proxy_basis'] = 'SHARED_SUPPORTS_AND_PULLING_ONCE_PLUS_OPTICAL'
        rows.append(screen_objective(row, lengths[path]))
    return sorted(rows, key=lambda r: (r['screen_objective_proxy'], r['candidate']))


def diverse_partition_orders(orders, limit):
    """Reverse traversal offers the same contiguous cuts, so spend slots elsewhere."""
    if type(limit) is not int or limit < 1:
        raise ValueError('PARTITION_ORDER_LIMIT')
    selected, seen = [], set()
    for index, order in enumerate(orders):
        key = min(tuple(order), tuple(reversed(order)))
        if key in seen:
            continue
        seen.add(key); selected.append((index, order))
        if len(selected) == limit:
            break
    return selected


def support_price_catalog(points, seed, original, profile, raw):
    """Batch generated point probes through the *actual* complete-replay classifier.

    This detached zero-demand probe has no cables/boxes or source support IDs.
    It measures location context only; pulling/access points still cost6000 in
    full replay. No proposed probe is emitted into a delivered business layer.
    """
    schema = module('eight_layer_output').load_schema()
    probe = dict(crs=seed['crs'], schema=schema, layers={k: [] for k in schema},
        field_evidence=[], relationships=dict(model_codes=[], premise_pbo=[], cable_infrastructure=[]),
        association_expectations=dict(cable_paths={}, premise_pbo=[]),
        absence_reasons={k: 'SCREENING_POINT_PROBE_ONLY' for k in schema},
        source_totals=dict(premises=len(seed['layers']['IMB']), units=0))
    for layer in ['SITE', 'IMB']:
        probe['layers'][layer] = deepcopy(seed['layers'][layer])
    for row in probe['layers']['IMB']:
        row['properties'].update(NB_LOC_TOT=0, BPE_CODE=None)
    back = Transformer.from_crs(metric_crs(), seed['crs'], always_xy=True).transform
    names = {}
    for index, (name, point) in enumerate(points.items()):
        code = 'SCREEN-PT-' + str(index)
        names[code] = name
        values = dict.fromkeys(schema['PTECH'])
        values.update(CODE=code, TYPE='CHAMBRE', NATURE='L2T', COMMENT='GENERATED_SCREEN_POINT')
        probe['layers']['PTECH'].append(dict(properties=values, geometry=mapping(transform(back, point))))
    for layer, rows in probe['layers'].items():
        probe['relationships']['model_codes'].extend(dict(layer=layer, code=props(row)['CODE'],
            model_id='SCREEN:' + props(row)['CODE']) for row in rows)
    # Full source profile would reintroduce actual demand into this zero-demand
    # probe. Classification itself uses source_original for ownership/identity.
    probe_profile = dict(value_domain_profile=profile.get('value_domain_profile', 'morocco'),
        construction_support_policy=dict(new_bpe_closed_housing_assumed=True))
    probe = module('design_field_convergence').enrich_design_fields(probe, probe_profile)
    classified, audit = module('construction_support_choices').propose_building_supports(
        probe, raw, probe_profile, near_m=profile.get('support_image_tolerance_m', 1.),
        source_original=original)
    prices = module('construction_support_choices').PRICES
    result = {names[props(row)['CODE']]: prices[props(row)['TYPE']] for row in classified['layers']['PTECH']}
    return result, dict(classifier='construction_support_choices.propose_building_supports',
        counts=audit['counts_after'], near_m=audit['near_m'], location_context_only=True,
        pulling_access_chambers_priced_separately=True)


def price_tree(request, tree, original):
    if not request.get('classify_support_prices', True):
        return dict(status='UNIFORM_LEGACY_PROXY')
    inp = Path(request['input_directory']); out = Path(request['output_directory'])
    prices, audit = support_price_catalog({n: shape(d['geometry']) for n, d in tree.nodes(data=True)},
        read(inp/'schema-bootstrap.json'), original,
        dict(read(inp/'source-profile.json'), support_image_tolerance_m=1.),
        read(out/'graph/raw-road-catalog.json'))
    for n, price in prices.items():
        tree.nodes[n]['support_cost_mad'] = price
    return audit


def straighten_current_public_tree(tree, policy, road):
    from public_route_simplification import straighten_public_chains
    allowed=prep(policy['public_allowed'])
    return straighten_public_chains(tree,public_validator=lambda line:allowed.covers(line) and public_policy_allowed(line,policy) and check_line(line,road))


def public_proposal_allowed(line,policy,road):
    """New geometry cannot spend the final coordinate-replay numeric guard."""
    from generic_portal_routing import core_line_allowed
    selected=set(policy.get('_selected_project_portal_ids',[]))
    gates=[g for g in policy.get('_project_portal_gates',[])if g['id']in selected]
    base=policy.get('_portal_base_public',policy['public_allowed'])
    return (core_line_allowed(line,base,gates,ordinary_numeric_epsilon_m=0.)and
        public_policy_allowed(line,policy)and check_line(line,road))


def refine_physical_tree(tree, public, targets, buildings, policy, road, mode, support_cost, request):
    """All proposed moves retain strict admission and the exact immutable PM lead."""
    root_point = shape(tree.nodes['root']['geometry'])
    root_edges = [shape(d['geometry']) for _, _, d in tree.edges('root', data=True)]
    allowed = prep(policy['public_allowed'].union(policy['_fixed_pm_lead']).buffer(NUMERIC_EPSILON_M))
    def public_valid(line):
        if min(root_point.distance(Point(xy)) for xy in [line.coords[0], line.coords[-1]]) < NUMERIC_EPSILON_M:
            return any(line.equals(g) for g in root_edges) and check_line(line, road)
        return public_proposal_allowed(line,policy,road)
    def private_valid(owner, line):
        target = shape(buildings[owner]['slots'][0]['geometry'])
        if Point(line.coords[0]).distance(target) < Point(line.coords[-1]).distance(target):
            line = LineString(list(line.coords)[::-1])
        return private_ground_allowed(line, owner, policy) and check_line(line, road)
    candidate = tree.copy(); audit = {}
    courtyard = deepcopy(tree.graph.get('courtyard_entry_contract'))
    if request.get('refine_feedback', True):
        stale = {n for n in candidate if n in public and shape(candidate.nodes[n]['geometry']).distance(
            shape(public.nodes[n]['geometry'])) > NUMERIC_EPSILON_M}
        proposals = public.copy()
        proposals.remove_edges_from([(a, b) for a, b in public.edges() if a in stale or b in stale])
        revised, feedback = module('demand_feedback').demand_feedback_tree(candidate, proposals, 'root', targets,
            civil_weight=PRICES['SOUTERRAIN'] if mode == 'COST' else 1.,
            distance_weight=request.get('feedback_distance_weight', 1. if mode == 'COST' else .01),
            seconds=budget(request, 'feedback_seconds', 3.), max_evaluations=1600)
        if courtyard:
            revised.graph['courtyard_entry_contract'] = courtyard
        feedback['stale_node_proposals_excluded'] = sorted(stale)
        audit_tree(revised, buildings, policy, road)
        candidate = revised; audit['feedback'] = feedback
    if request.get('refine_junctions', True):
        locked = {n for n in request.get('junction_locked_nodes', []) if n in candidate}
        if courtyard:
            locked.update(n for group in courtyard['groups'] for n in group['gate_edge'] if n in candidate)
        locked_points = [shape(candidate.nodes[n]['geometry']) for n in locked]
        # Restrict only the proposal pool; admitted graph edges and geometry
        # remain unchanged. No locked node has a proposal within its8m radius.
        pool = [shape(d['geometry']) for n, d in public.nodes(data=True) if n != 'root'
            and all(shape(d['geometry']).distance(point) > 8. + NUMERIC_EPSILON_M for point in locked_points)]
        revised, junction = module('roadside_consolidation').refine_junctions(candidate, root='root',
            node_candidates=pool,
            public_validator=public_valid, private_validator=private_valid, support_cost=support_cost,
            mode=mode, radius_m=8., max_passes=1, seconds=budget(request, 'junction_seconds', 5.))
        junction['locked_existing_nodes'] = sorted(locked)
        aliases = {move['node']: move['merged_into'] for move in junction['moves'] if move['merged_into']}
        maximum = 0.
        for move in junction['moves']:
            name = move['node']; seen = set()
            while name in aliases and name not in seen:
                seen.add(name); name = aliases[name]
            if name in revised:
                maximum = max(maximum, shape(move['from_point']).distance(shape(revised.nodes[name]['geometry'])))
        junction['maximum_cumulative_displacement_m'] = maximum
        if maximum > 8. + NUMERIC_EPSILON_M:
            revised = candidate.copy()
            junction['status'] = 'REJECTED_CUMULATIVE_DISPLACEMENT'
        revised, planar = module('actual_entry_routing').planarize_public_tree(revised, 'root', set(targets))
        if courtyard:
            revised.graph['courtyard_entry_contract'] = courtyard
        audit_tree(revised, buildings, policy, road)
        candidate = revised; audit.update(junction=junction, planarization=planar)
    candidate, straightening=straighten_current_public_tree(candidate,policy,road)
    candidate, planar=module('actual_entry_routing').planarize_public_tree(candidate,'root',set(targets))
    if courtyard:
        candidate.graph['courtyard_entry_contract'] = courtyard
    audit_tree(candidate,buildings,policy,road)
    audit.update(straightening=straightening,straightening_planarization=planar)
    return candidate, audit


def partition_job(request, payload):
    verify_pins(request)
    out, _, buildings, _, policy, road = context(request)
    tree = load_graph(payload['tree'])
    audit_tree(tree, buildings, policy, road)
    targets = {b['entry_node']: dict(units=b['units'], ports=b['ports']) for b in buildings.values()}
    orders = module('demand_feedback').partition_orders(tree, 'root', targets)
    i = payload.get('order', 0)
    selected_orders = (diverse_partition_orders(orders, int(request.get('partition_orders', 2)))
        if request.get('diverse_orders', True) else list(enumerate(orders[:int(request.get('partition_orders', 2))])))
    if i >= len(selected_orders):
        return []
    source_order, order = selected_orders[i]
    plans = module('optical_partition').partition_optical_tree(tree, 'root', targets,
        mode=payload['mode'], group_counts=tuple(request.get('group_counts', [4, 5, 6])),
        group_seconds=budget(request, 'group_seconds', .012), order=order)
    rows = []
    for plan in plans:
        name = payload['guide'] + '-order' + str(source_order) + '-groups' + str(plan['group_count'])
        path = out / 'screens' / payload['mode'] / (name + '-plan.json')
        dump(path, plan)
        row = dict(candidate=name, mode=payload['mode'], guide=payload['guide'],
            order=source_order, tree=payload['tree'], plan=str(path),
            screen_score=shared_plan_screen_score(plan, tree, payload['mode']),
            screen_cost_proxy_basis='SHARED_SUPPORTS_AND_PULLING_ONCE_PLUS_OPTICAL')
        rows.append(screen_objective(row, unary_union([shape(d['geometry'])
            for _, _, d in tree.edges(data=True)]).length))
    return rows


def screen_partition_signature(row):
    """Deduplicate reverse-order/renaming repeats before spending full replay time."""
    tree = read(row['tree']); plan = read(row['plan'])
    lines = sorted(json.dumps(e['geometry'], sort_keys=True) for e in tree['edges'])
    groups = sorted(tuple(sorted(g['targets'])) for g in plan['groups'])
    context_prices = (sorted((json.dumps(d['geometry'], sort_keys=True), d.get('support_cost_mad', 6000.))
        for d in tree['nodes'].values()) if row['mode'] == 'COST' else [])
    return hashlib.sha256(json.dumps([lines, groups, context_prices], sort_keys=True).encode()).hexdigest()


def unique_screen_rows(rows):
    seen, answer = set(), []
    for row in rows:
        key = screen_partition_signature(row)
        if key not in seen:
            seen.add(key); answer.append(row)
    return answer


def replay_family_shortlist(rows, count):
    """Keep explicit single-entry experiments despite a cheaper approximate seed."""
    retained = list(rows[:count])
    names = {r['candidate'] for r in retained}
    for guide in ('COURTYARD_NEAR', 'COURTYARD_SINGLE_SHARED', 'COURTYARD_SHARED', 'COURTYARD_PAIRED_NEAR'):
        best = next((r for r in rows if r['guide'] == guide), None)
        if best is not None and best['candidate'] not in names:
            retained.append(best)
            names.add(best['candidate'])
    return retained


def merge_rebalance_candidates(tree, root, targets, initial_groups, *, seconds=1., limit=2):
    """Price-free group-count neighborhood; bitsets cheaply screen exact tree metres.

    Merge two feeders and move at most five whole buildings into a third
    feeder when necessary to keep every root load<=288ports. Returned proposals
    still require optical feasibility and complete resource replay.
    """
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError('INVALID_MERGE_BUDGET')
    started = time.perf_counter(); groups = [set(g['targets'] if isinstance(g, dict) else g) for g in initial_groups]
    loads = [sum(targets[n]['ports'] for n in group) for group in groups]
    edges = {tuple(sorted((a, b))): i for i, (a, b) in enumerate(tree.edges())}
    weights = [d['length_m'] for _, _, d in tree.edges(data=True)]; masks = {}
    for n in targets:
        path = nx.shortest_path(tree, root, n); mask = 0
        for a, b in zip(path, path[1:]):
            mask |= 1 << edges[tuple(sorted((a, b)))]
        masks[n] = mask
    lengths = {}
    def metres(names):
        mask = 0
        for n in names:
            mask |= masks[n]
        if mask not in lengths:
            bits, total = mask, 0.
            while bits:
                bit = bits & -bits; total += weights[bit.bit_length() - 1]; bits -= bit
            lengths[mask] = total
        return lengths[mask]
    baseline = sum(metres(group) for group in groups)
    archive, seen = {}, set(); trace = dict(proposals=0, deadline_reached=False, price_reads=False,
        incumbent_cable_proxy_m=baseline)
    def keep(proposed, move):
        signature = tuple(sorted(tuple(sorted(group)) for group in proposed))
        if signature in seen:
            return
        seen.add(signature); trace['proposals'] += 1
        score = sum(metres(group) for group in proposed)
        if score < baseline - NUMERIC_EPSILON_M:
            archive[signature] = dict(groups=[list(group) for group in signature], cable_proxy_m=score, move=move)
            if len(archive) > limit:
                worst = max(archive, key=lambda key: (round(archive[key]['cable_proxy_m'], 6), key))
                del archive[worst]
    def finish():
        return dict(status='PASS', archive=sorted(archive.values(),
            key=lambda row: (round(row['cable_proxy_m'], 6), row['groups'])),
            trace=dict(trace, elapsed_seconds=time.perf_counter() - started))
    for i, j in combinations(range(len(groups)), 2):
        merged = groups[i] | groups[j]; excess = loads[i] + loads[j] - 288
        other = [group for index, group in enumerate(groups) if index not in [i, j]]
        if excess <= 0:
            keep([merged, *other], dict(merged=[i, j], receiver=None, moved=[]))
        for k in range(len(groups)):
            if k in [i, j] or excess > 288 - loads[k]:
                continue
            slack = 288 - loads[k]
            for count in range(1, min(5, len(merged)) + 1):
                for names in combinations(sorted(merged), count):
                    if time.perf_counter() - started >= seconds:
                        trace['deadline_reached'] = True; return finish()
                    ports = sum(targets[n]['ports'] for n in names)
                    if ports < excess or ports > slack or len(names) == len(merged):
                        continue
                    moved = set(names)
                    proposed = [merged - moved, groups[k] | moved,
                        *[group for index, group in enumerate(groups) if index not in [i, j, k]]]
                    keep(proposed, dict(merged=[i, j], receiver=k, moved=list(names)))
    return finish()


def refine_job(request, payload):
    """One bounded physical/feeder neighborhood. Original screen seeds stay intact."""
    verify_pins(request)
    out, original, buildings, _, policy, road = context(request)
    selected = payload['selected']; mode = selected['mode']
    tree = load_graph(selected['tree']); initial = read(selected['plan'])
    audit_tree(tree, buildings, policy, road)
    public = load_graph(out/'graph/public-graph.json')
    if tree.graph.get('courtyard_entry_contract'):
        from courtyard_entry_routing import restrict_to_contract
        public, _ = restrict_to_contract(public, read(out/'graph/entry-options.json'),
                                         tree.graph['courtyard_entry_contract'])
    targets = {b['entry_node']: dict(units=b['units'], ports=b['ports']) for b in buildings.values()}
    price_audit = dict(status='PRICE_FREE'); prices = {}
    if mode == 'COST' and request.get('classify_support_prices', True):
        # Classify the finite relocation pool once, before optional search.
        points = ({n: shape(d['geometry']) for n, d in public.nodes(data=True)}
            if request.get('refine_junctions', True) else {})
        points.update({'seed:' + n: shape(d['geometry']) for n, d in tree.nodes(data=True)})
        prices_by_id, price_audit = support_price_catalog(points,
            read(Path(request['input_directory'])/'schema-bootstrap.json'), original,
            dict(read(Path(request['input_directory'])/'source-profile.json'), support_image_tolerance_m=1.),
            read(out/'graph/raw-road-catalog.json'))
        prices = {tuple(round(v, 4) for v in point.coords[0]): prices_by_id[n] for n, point in points.items()}
    def price(point):
        if mode == 'LENGTH':
            raise AssertionError('LENGTH_SUPPORT_PRICE_READ')
        return prices.get(tuple(round(v, 4) for v in point.coords[0]), 6000.)
    revised, audit = refine_physical_tree(tree, public, targets, buildings, policy, road, mode, price, request)
    crossing = module('roadside_consolidation').audit_road_traversals(
        [shape(d['geometry']) for _, _, d in revised.edges(data=True)], road)
    if request.get('full_crossing_limit') is not None and crossing['full_crossings'] > request['full_crossing_limit']:
        raise ValueError('REFINEMENT_FULL_CROSSING_LIMIT')
    if mode == 'COST':
        if request.get('classify_support_prices', True):
            # Planarization can create points absent from both the relocation
            # pool and seed; classify those too before optical optimization.
            price_audit['revised_tree'] = price_tree(request, revised, original)
        else:
            for _, d in revised.nodes(data=True):
                d['support_cost_mad'] = 6000.
    else:
        for _, d in revised.nodes(data=True):
            d.pop('support_cost_mad', None)
    label = payload.get('label', selected['candidate'] + '-refined')
    folder = out/'refinements'/mode/label
    if folder.exists():
        raise ValueError('REFINEMENT_LABEL_ALREADY_EXISTS:' + label)
    tree_path = folder/'physical-tree.json'; dump(tree_path, serial(revised))
    result = module('partition_refinement').refine_feeder_partition(revised, 'root', targets,
        initial['groups'], mode=mode, seconds=budget(request, 'exchange_seconds', 3.),
        group_seconds=budget(request, 'group_seconds', .012),
        max_evaluations=int(request.get('exchange_evaluations', 64)) if request.get('refine_exchange', True) else 1,
        max_passes=int(request.get('exchange_passes', 3)),
        proposals_per_pass=int(request.get('exchange_proposals_per_pass', 24)),
        archive_size=int(request.get('refinement_archive_size', 2)))
    if result['status'] != 'PASS':
        raise ValueError('REFINEMENT_NO_FEASIBLE_PARTITION')
    plans = [dict(groups=initial['groups'], group_count=len(initial['groups'])), *result['archive']]
    # Re-evaluate original groups on the revised graph, never reuse stale
    # tree_nodes/topology if a junction was merged or renamed.
    baseline = module('partition_refinement').refine_feeder_partition(revised, 'root', targets,
        initial['groups'], mode=mode, seconds=budget(request, 'exchange_seconds', 3.),
        group_seconds=budget(request, 'group_seconds', .012), max_evaluations=1, max_passes=1, archive_size=1)
    plans[0] = baseline
    if mode == 'LENGTH' and request.get('refine_merge_rebalance', True):
        merge = merge_rebalance_candidates(revised, 'root', targets, result['groups'],
            seconds=budget(request, 'merge_seconds', 1.))
        audit['merge_rebalance'] = merge['trace']
        for proposal in merge['archive']:
            alternative = module('partition_refinement').refine_feeder_partition(revised, 'root', targets,
                proposal['groups'], mode='LENGTH', seconds=budget(request, 'exchange_seconds', 3.),
                group_seconds=budget(request, 'group_seconds', .012), max_evaluations=1, max_passes=1, archive_size=1)
            if alternative['status'] == 'PASS':
                plans.append(alternative)
    ledger, seen = [], set()
    physical = unary_union([shape(d['geometry']) for _, _, d in revised.edges(data=True)]).length
    for plan in plans:
        signature = tuple(sorted(tuple(sorted(g['targets'])) for g in plan['groups']))
        if signature in seen:
            continue
        seen.add(signature)
        index = len(ledger); candidate = label + '-archive' + str(index)
        path = folder/('archive' + str(index) + '-plan.json')
        dump(path, {k: v for k, v in plan.items() if k not in {'archive', 'trace'}})
        ledger.append(screen_objective(dict(candidate=candidate, mode=mode, guide=selected['guide'],
            tree=str(tree_path), plan=str(path), screen_score=shared_plan_screen_score(plan, revised, mode),
            screen_cost_proxy_basis='SHARED_SUPPORTS_AND_PULLING_ONCE_PLUS_OPTICAL',
            refinement_parent=selected['candidate'], screening_only=True), physical))
    audit.update(prices=price_audit, exchange=result['trace'], crossings=crossing,
        original_seed_preserved=True, fixed_root_and_terminals_preserved=True,
        old_selected_routes_used=False, geometry_basis='CURRENT_ADMITTED_GRAPH_ONLY')
    dump(folder/'audit.json', audit); dump(folder/'ledger.json', ledger)
    return dict(status='PASS', rows=ledger, audit=str(folder/'audit.json'))


def replay_job(request, payload):
    pins = verify_pins(request)
    out, original, buildings, record, policy, road = context(request)
    inp = Path(request['input_directory'])
    selected = payload['selected']
    mode = selected['mode']
    tree = load_graph(selected['tree'])
    audit_tree(tree, buildings, policy, road)
    plan = read(selected['plan'])
    targets = {b['entry_node']: dict(units=b['units'], ports=b['ports']) for b in buildings.values()}
    merged, devices, links = nx.Graph(), {}, []
    for j, group in enumerate(plan['groups']):
        local = tree.subgraph(group['tree_nodes']).copy()
        top = module('joint_distribution_tree').optimize_distribution_tree(local, 'root',
            {n: targets[n] for n in group['targets']}, mode=mode,
            seconds=budget(request, 'optical_seconds', 1.), price_supports=mode == 'COST', root_outlet_limit=1)
        if top['status'] != 'PASS':
            raise ValueError('LOCAL_OPTICAL_REJECTED:' + str(j))
        rename = {n: n if n == 'root' or n.startswith('entry:') else 'feeder' + str(j + 1) + ':' + n for n in local}
        merged = nx.compose(merged, nx.relabel_nodes(local, rename, copy=True))
        devices.update({rename[n]: cap for n, cap in top['devices'].items()})
        links.extend(dict(**{k: v for k, v in link.items() if k not in {'from_node', 'to_node', 'path_nodes'}},
            from_node=rename[link['from_node']], to_node=rename[link['to_node']],
            path_nodes=[rename[n] for n in link['path_nodes']]) for link in top['links'])
    seed = read(inp / 'schema-bootstrap.json')
    # All new geometry was generated in the admitted research surface. Preserve
    # the independent source-derived PM boundary and unchanged parent ZNRO.
    seed, service_scope = preserve_service_scope(seed, tree)
    profile = read(inp / 'source-profile.json')
    profile.update(pm_distribution_outlet_limit=6, support_image_tolerance_m=1.)
    district = dict(pm_code=props(source_root(request,original))['CODE'], root='root',
        points={n: merged.nodes[n]['geometry'] for n in merged},
        edges=[dict(from_node=a, to_node=b, **d) for a, b, d in merged.edges(data=True)],
        topology=dict(status='PASS', devices=devices, links=links), buildings=buildings, straightening=[])
    network = dict(metric_crs=metric_crs(request), mode=mode, candidate_id=selected['candidate'], districts=[district])
    dest = out / 'replays' / mode / selected['candidate']
    dump(dest / 'network.json', network)
    package, adapter = module('goal_network_adapter').adapt_goal_network(seed, original, profile, network)
    package.setdefault('cost_policy', {})['infrastructure_unit_prices_mad'] = PRICES
    if request.get('price_catalog'):
        from generic_engine_config import configure_catalogue
        package['cost_policy'].update(configure_catalogue(request['price_catalog'])['cost_policy'])
    package, _, final = module('goal_finalize').finalize_goal_candidate(package, original, profile,
        read(out / 'graph/raw-road-catalog.json'))
    if final['status'] != 'PASS':
        raise ValueError('FINAL_ZONE_OR_GEOMETRY:' + json.dumps(final, ensure_ascii=False))
    package, addresses = module('building_address_derivation').derive_building_addresses(package, profile)
    well_review=None
    if seed.get('input_contract_kind')=='FIXED_ASSETS_WITHOUT_EXISTING_NETWORK':
        from generic_candidate_constraints import review_candidate_wells
        private_lines=[shape(d['geometry'])for _,_,d in tree.edges(data=True)if d.get('private_building')]
        package,well_review=review_candidate_wells(package,mode,read(out/'graph/raw-road-catalog.json'),profile,
            record=record,public_allowed=policy['public_allowed'].union(policy['_fixed_pm_lead']),
            road_validator=lambda line:check_line(line,road),private_lines=private_lines,
            frozen_pm_leads={props(source_root(request,original))['CODE']:[shape(d['geometry'])for _,_,d in tree.edges('root',data=True)]},
            group_contracts=tree.graph.get('generic_group_entry_limits',[]),
            seconds=budget(request,'well_review_seconds',30.),maxpairs=int(request.get('well_review_maxpairs',30)))
        dump(dest/'well-review.json',well_review)
    package['goal_delivery'] = dict(scope='PM_TO_IMB_FIXED_INDOOR',
        surface_input='FRESH_MULTISOURCE_CONSERVATIVE_RESEARCH', boundary_tolerance_m=0,
        ground_tolerance_m=0, road_boundary_band_m=1, entry_pose='SOUTERRAIN',
        permissions_confirmed=False, ground_survey_confirmed=False)
    package['goal_candidate'] = dict(mode_generated=mode, manual_exterior_route_seed=False,
        old_selected_routes_used=False, source_pbo_locations_preserved=True,
        allocation_generated_from_imb_demand=True, screen=selected, global_optimum_claimed=False)
    indoor_source=read(inp/'indoor-planning-inputs.json')if (inp/'indoor-planning-inputs.json').is_file()else original
    package, indoor = module('fixed_indoor_survey').configure_fixed_indoor(package, indoor_source, profile,
        resource_policy=dict(fibres_per_unit=1, reserve_fraction=0, max_parallel_cables=1,
            use_downstream_ports=seed.get('input_contract_kind')=='FIXED_ASSETS_WITHOUT_EXISTING_NETWORK'), mode=mode)
    if (inp/'indoor-planning-audit.json').is_file():
        planning_audit=read(inp/'indoor-planning-audit.json')
        indoor['input_planning']=planning_audit
        package['goal_delivery']['indoor_source_and_proposal_counts']=dict(
            source_fixed=planning_audit['source_fixed_segment_count'],proposed=planning_audit['proposed_segment_count'],actual_height_inferred=False)
    fixed_identity = validate_final_fixed_positions(package, original, indoor)
    from manual_graph_constraints import require_manual_package
    manual_audit=require_manual_package(package,record,selected_edges=list(tree.edges(data=True)))
    dump(dest/'manual-graph-constraint-audit.json',manual_audit)
    package['publication_status'] = 'PROVISIONAL'
    export_contract = validate_export_contract(package)
    quote = catalogue_quote(module('full_service_candidates').verify_and_quote(package))
    expected=(len(original['layers']['IMB']),sum(props(r).get('TYPE')=='PBO'for r in original['layers']['BOITE']),sum(props(r)['NB_LOC_TOT']for r in original['layers']['IMB']))
    if (quote['buildings'],quote['pbo_count'],quote['households'])!=expected or len(package['layers']['SITE'])!=len(original['layers']['SITE']):
        raise ValueError('FINAL_SOURCE_INVENTORY_OR_DEMAND_CHANGED')
    # Re-check generated exterior after noding/support/resource replay, which
    # is allowed to split lines but must never open a previously unknown area.
    project = Transformer.from_crs(package['crs'], metric_crs(request), always_xy=True).transform
    permitted = policy['public_allowed'].union(policy['_fixed_pm_lead'])
    permitted = permitted.union(unary_union([shape(d['geometry']) for _, _, d in tree.edges(data=True)
        if d.get('private_building') or d.get('source_id') == 'FIXED_SOURCE_PM_ACCESS']))
    failures = []
    exterior = []
    for row in package['layers']['INFRASTRUCTURE']:
        if row['properties']['TYPE'] != 'SOUTERRAIN':
            continue
        line = transform(project, shape(row['geometry']))
        exterior.append(line)
        if not permitted.buffer(NUMERIC_EPSILON_M).covers(line) or not check_line(line, road):
            failures.append(row['properties']['CODE'])
    if failures:
        raise ValueError('REPLAY_OUTSIDE_ADMITTED_GEOMETRY:' + ','.join(failures))
    if tree.graph.get('generic_group_entry_limits'):
        from generic_group_constraints import audit as audit_group_limits
        group_limits=audit_group_limits(exterior,tree.graph['generic_group_entry_limits'])
        if group_limits['status']!='PASS':raise ValueError('REPLAY_PROJECT_GROUP_ENTRY_LIMIT:'+json.dumps(group_limits))
        dump(dest/'group-entry-limit-audit.json',group_limits)
    courtyard = tree.graph.get('courtyard_entry_contract')
    if courtyard:
        from courtyard_entry_routing import audit_entries
        courtyard_audit = audit_entries(exterior, courtyard)
        if courtyard_audit['status'] != 'PASS':
            raise ValueError('REPLAY_COURTYARD_SINGLE_ENTRY:' + json.dumps(courtyard_audit))
        dump(dest/'courtyard-entry-audit.json', courtyard_audit)
        package['goal_delivery']['courtyard_single_entry'] = courtyard_audit
    cross = module('roadside_consolidation').audit_road_traversals(exterior, road)
    if request.get('full_crossing_limit') is not None and cross['full_crossings'] > request['full_crossing_limit']:
        raise ValueError('REPLAY_FULL_CROSSING_LIMIT')
    accounting = dict(cost_components_mad=quote['cost_components'], total_mad=sum(quote['cost_components'].values()),
        contingency_fraction=0, vat_added=False, unknown_vertical_length_included=False,
        cable_field_m=sum(r['properties']['LONGUEUR'] for r in package['layers']['CABLE']),
        infra_field_m=sum(r['properties']['LONGUEUR'] for r in package['layers']['INFRASTRUCTURE']),
        civil_unique_m=quote['civil_unique_m'], length_objective_m=quote['length_objective_m'],
        length_objective_basis='SUM_EACH_CABLE_GEOMETRY_PLUS_UNION_ALL_INFRA_GEOMETRY')
    accounting['joint_field_m'] = accounting['cable_field_m'] + accounting['infra_field_m']
    proof = dict(status='PASS', source_input_pins=pins, surface_policy=record['solver_policy'],
        mode=mode, candidate=selected['candidate'], old_selected_routes_used=False,
        fixed_source_geometry_preserved=True, unknown_ground_subtracted=True,
        price_free_selection=mode == 'LENGTH', permissions_confirmed=False,
        official_acceptance=False, global_optimum_claimed=False, crossings=cross,
        fixed_indoor_resource_policy=dict(fibres_per_unit=1, reserve_fraction=0, max_parallel_cables=1,
            use_downstream_ports=seed.get('input_contract_kind')=='FIXED_ASSETS_WITHOUT_EXISTING_NETWORK'))
    proof['stage_timings_file'] = str(out / 'stage-timings.json')
    proof['qgis_export_contract'] = export_contract
    proof['fixed_source_identity'] = fixed_identity
    proof['service_scope'] = service_scope
    proof['manual_graph_constraints'] = manual_audit
    if well_review is not None:
        proof['well_review']=dict(review_complete=well_review['review_complete'],pending_pair_count=well_review['pending_pair_count'],
            initial_pair_count=well_review['initial_pair_count'],accepted_count=well_review['accepted_count'],
            review_file='well-review.json',review_sha256=sha(dest/'well-review.json'))
    if courtyard:
        proof['courtyard_entry_contract'] = courtyard
        proof['courtyard_entry_audit'] = courtyard_audit
    proof['controlled_graph_reuse'] = bool(request.get('controlled_graph_reuse', False))
    if request.get('controlled_graph_reuse'):
        proof['graph_reuse_source'] = request.get('graph_reuse_source')
        proof['fresh_from_zero_claimed'] = False
    for name, value in [('design-records', package), ('verification', quote), ('accounting', accounting),
                        ('solver-proof', proof), ('adapter-audit', adapter), ('finalization-audit', final),
                        ('indoor-audit', indoor), ('address-audit', addresses)]:
        dump(dest / (name + '.json'), value)
    return dict(status='PASS', candidate=selected['candidate'], mode=mode, directory=str(dest), accounting=accounting)


JOBS = {'graph': graph_job, 'tree': tree_job, 'partition': partition_job, 'refine': refine_job, 'replay': replay_job}


def stop_process_tree(child):
    # Windows venv python.exe is a launcher with a child interpreter. A hard
    # deadline must stop that whole created subtree, never any application name.
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        import signal
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if child.poll() is None:
        child.kill()
    child.wait()


def bounded_job(request, name, payload, seconds, identifier):
    """One disposable process per expensive call, with a Windows-safe hard cap."""
    out = Path(request['output_directory'])
    job = out / '.jobs' / identifier
    attempt = 1
    original_identifier = identifier
    while job.with_suffix('.request.json').exists():
        attempt += 1
        identifier = original_identifier + '-attempt' + str(attempt)
        job = out / '.jobs' / identifier
    dump(job.with_suffix('.request.json'), dict(request=request, payload=dict(payload,_worker_deadline_epoch=time.time()+seconds-2.)))
    started, started_utc = time.perf_counter(), utc()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8')
    status = 'FAIL'
    try:
        with job.with_suffix('.log').open('w', encoding='utf8') as log:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '_worker', name,
                str(job.with_suffix('.request.json')), str(job.with_suffix('.result.json'))],
                stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=os.name != 'nt')
            try:
                process.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                stop_process_tree(process)
                status = 'TIMEOUT'
                raise TimeoutError('COMPUTE_BUDGET_EXCEEDED:' + identifier + ':' + str(seconds))
        result = read(job.with_suffix('.result.json'))
        if process.returncode or result['status'] != 'PASS':
            raise ValueError(result.get('error', 'WORKER_FAILED:' + identifier))
        status = 'PASS'
        return result['result']
    finally:
        path = out / 'stage-timings.json'
        try:
            timings = read(path) if path.exists() else front_stage_timings(request)
            if isinstance(timings, dict):
                timings = timings.get('timings', timings.get('stages', [timings]))
            if not isinstance(timings, list):
                raise ValueError('STAGE_TIMINGS_LIST_REQUIRED')
        except (OSError, ValueError, TypeError) as error:
            timings = [dict(stage='stage_timing_recovery', status='UNAVAILABLE', error=str(error))]
        timings.append(dict(stage=name, identifier=identifier, status=status, started_utc=started_utc,
            finished_utc=utc(), elapsed_seconds=time.perf_counter() - started, budget_seconds=seconds,
            clock='time.perf_counter', includes_worker_startup=True))
        dump(path, timings)


def run(request, phase, mode=None):
    out = Path(request['output_directory'])
    # No writable output may be nested inside the engine checkout.
    root = Path(request['engine_root']).resolve()
    if out.resolve() == root or root in out.resolve().parents:
        raise ValueError('OUTPUT_MUST_NOT_WRITE_ENGINE_CHECKOUT')
    out.mkdir(parents=True, exist_ok=True)
    if phase == 'graph':
        return bounded_job(request, 'graph', {}, budget(request, 'graph_seconds', 240), 'fresh-graph')
    if mode not in {'COST', 'LENGTH'}:
        raise ValueError('MODE_REQUIRED:COST_OR_LENGTH')
    engine(request)
    verify_pins(request)
    if phase == 'screen':
        ledger_path = out/'screens'/mode/'ledger.json'
        append = bool(request.get('screen_append', False))
        ledger = read(ledger_path) if append and ledger_path.exists() else []
        rejected, new_plans = [], 0
        guides = request.get('guides', {}).get(mode, ['SPT', 'LENGTH_SHARE', 'MST_NEAR'] + (['COST_SHARE'] if mode == 'COST' else []))
        for guide in guides:
            try:
                tree = bounded_job(request, 'tree', dict(guide=guide, mode=mode),
                    max(120., budget(request, 'tree_seconds', 45)) if guide.startswith('COURTYARD_')
                    else budget(request, 'tree_seconds', 45), mode + '-' + guide + '-tree')
                for i in range(int(request.get('partition_orders', 2))):
                    rows = bounded_job(request, 'partition', dict(**{k: tree[k] for k in ['tree', 'guide', 'mode']}, order=i),
                        budget(request, 'partition_seconds', 90), mode + '-' + guide + '-order' + str(i))
                    fresh_names = {row['candidate'] for row in rows}
                    ledger = [row for row in ledger if row['candidate'] not in fresh_names]
                    ledger.extend(rows); new_plans += len(rows)
                    dump(ledger_path, sorted(ledger,
                        key=lambda r: (r['screen_objective_proxy'], r['candidate'])))
            except Exception as error:
                rejected.append(dict(guide=guide, error=str(error)))
                dump(out / 'screens' / mode / 'rejections.json', rejected)
        if not new_plans:
            raise ValueError(('NO_NEW_FEASIBLE_SCREEN_PLANS:' if append else 'NO_FEASIBLE_SCREEN_PLANS:') + str(rejected))
        return dict(status='PASS', mode=mode, plans=len(ledger), added_plans=new_plans,
            screen_append=append, rejections=rejected)
    if phase == 'refine':
        path = out/'screens'/mode/'ledger.json'
        ledger = read(path)
        seeds = unique_screen_rows(ranked_screen_ledger([r for r in ledger if not r.get('refinement_parent')
            and (not request.get('refinement_guide') or r['guide'] == request['refinement_guide'])]))
        start = int(request.get('refinement_start', 0)); limit = int(request.get('refinement_limit', 1))
        if start < 0 or limit != 1:
            raise ValueError('REFINEMENT_RANGE')
        results = []
        for index, selected in enumerate(seeds[start:start + limit], start=start):
            label = str(request.get('refinement_label', 'refine')) + '-' + str(index) + '-' + selected['candidate']
            result = bounded_job(request, 'refine', dict(selected=selected, label=label),
                min(240., budget(request, 'refine_seconds', 180.)), mode + '-' + label)
            ledger.extend(result['rows']); results.append(result)
            dump(path, ranked_screen_ledger(ledger))
        return dict(status='PASS', processed=len(results), next_start=start + len(results),
            results=results, original_seeds_preserved=True)
    if phase != 'replay':
        raise ValueError('PHASE_REQUIRED:graph_screen_refine_replay')
    ledger_path = out / 'screens' / mode / 'ledger.json'
    ledger = read(ledger_path)
    if any('screen_objective_proxy' not in r for r in ledger):
        dump(ledger_path.with_name('ledger-before-civil-proxy.json'), ledger)
    ledger = ranked_screen_ledger(ledger)
    dump(ledger_path, ledger)
    # Full replay each retained screen plan; the inexpensive score never
    # becomes a claimed monetary saving or the final length objective.
    count = int(request.get('replay_limit', 8))
    if count < 1:
        raise ValueError('REPLAY_LIMIT')
    retained = replay_family_shortlist(unique_screen_rows(ledger), count)
    old_replays = out / 'replays' / mode / 'ledger.json'
    results = read(old_replays) if old_replays.exists() else []
    if results:
        dump(old_replays.with_name('ledger-history-' + str(time.time_ns()) + '.json'), results)
    for selected in retained:
        if not request.get('force_replay', False) and any(r.get('status') == 'PASS'
                and r['candidate'] == selected['candidate'] for r in results):
            continue
        try:
            row = bounded_job(request, 'replay', dict(selected=selected),
                budget(request, 'replay_seconds', 120), mode + '-' + selected['candidate'] + '-replay')
        except Exception as error:
            row = dict(status='REJECTED', candidate=selected['candidate'], mode=mode, error=str(error))
        results = [r for r in results if r['candidate'] != row['candidate']]
        results.append(row)
        dump(out / 'replays' / mode / 'ledger.json', results)
    accepted = [r for r in results if r['status'] == 'PASS']
    if not accepted:
        raise ValueError('NO_ACCEPTED_COMPLETE_REPLAY:' + str(results))
    winner = min(accepted, key=lambda r: selection_key(r, mode))
    source = Path(winner['directory'])
    for name in ['design-records', 'verification', 'accounting', 'solver-proof', 'adapter-audit', 'finalization-audit', 'indoor-audit', 'address-audit']:
        value = read(source / (name + '.json'))
        dump(out / 'delivery' / mode / (name + '.json'), catalogue_quote(value) if name == 'verification' else value)
    if (source/'manual-graph-constraint-audit.json').exists():
        dump(out/'delivery'/mode/'manual-graph-constraint-audit.json',read(source/'manual-graph-constraint-audit.json'))
    if (source/'courtyard-entry-audit.json').exists():
        dump(out/'delivery'/mode/'courtyard-entry-audit.json',read(source/'courtyard-entry-audit.json'))
    if (source/'well-review.json').exists():
        dump(out/'delivery'/mode/'well-review.json',read(source/'well-review.json'))
    dump(out / 'delivery' / mode / 'selection.json', dict(winner=winner, replayed=len(results),
        feasible=len(accepted), total_screen_plans=len(ledger), global_optimum_claimed=False))
    return winner


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf8')
    if len(sys.argv) > 1 and sys.argv[1] == '_worker':
        name, inp, result = sys.argv[2:5]
        try:
            data = read(inp)
            value = JOBS[name](data['request'], data['payload'])
            dump(result, dict(status='PASS', result=value))
        except Exception as error:
            traceback.print_exc()
            dump(result, dict(status='FAIL', error=str(error)))
            raise SystemExit(1)
        return
    if len(sys.argv) not in {3, 4}:
        raise SystemExit('Usage: python eja_solver.py graph|screen|refine|replay request.json [COST|LENGTH]')
    phase, request_file = sys.argv[1:3]
    request = read(request_file)
    # Relocated plugin requests can keep relative runtime/data paths. Resolve
    # them against the request artifact, not the launching terminal's cwd.
    request_base = Path(request_file).resolve().parent
    for key in ['engine_root', 'input_directory', 'output_directory', 'prepared_fixed_input_directory', 'surface_directory']:
        if key not in request:
            continue
        value = Path(request[key])
        if not value.is_absolute():
            request[key] = str((request_base / value).resolve())
    try:
        result = run(request, phase, sys.argv[3] if len(sys.argv) == 4 else None)
        if phase == 'graph':
            # Full admission lineage can be many MB. Keep it in graph-proof
            # rather than flooding QProcess logs/UI with one enormous line.
            result = {k: result[k] for k in ('status', 'nodes', 'edges', 'buildings', 'households', 'pbo',
                'old_selected_routes_used', 'policy', 'candidate_sampling') if k in result}
            result['graph_proof_file'] = str(Path(request['output_directory'])/'graph/graph-proof.json')
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        if 'OUTPUT_MUST_NOT_WRITE_ENGINE_CHECKOUT' not in str(error):
            dump(Path(request['output_directory']) / (phase + '-failure.json'),
                dict(status='FAIL', phase=phase, error=str(error), utc=utc(), traceback=traceback.format_exc()))
        raise


if __name__ == '__main__':
    main()
