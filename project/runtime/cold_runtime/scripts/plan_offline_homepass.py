"""Generate three source-bound planning scenarios, including proposed new works."""
import argparse
import json
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import geopandas as gpd
import pandas as pd
import yaml
from pyproj import Transformer
from shapely import wkb
from shapely.geometry import LineString
from shapely.ops import transform, unary_union

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.design.input_package import load_design_input
from cad2gis.design.offline_homepass import plan_offline_homepass
from cad2gis.design.proposed_corridors import ProposedCorridors
from cad2gis.design.shared_homepass import SharedAccessRules, plan_shared_homepass
from scripts.plan_shared_homepass import _frame
from scripts.prepare_homepass_demand import sha256, write_json


def _verify_manifest(root, name, *, dictionary=False):
    path = root / name
    if not path.exists():
        return
    record = json.loads(path.read_text(encoding='utf-8'))['files']
    entries = record.items() if dictionary else ((x['path'], x) for x in record)
    for relative, info in entries:
        file = (root / relative).resolve()
        if not file.is_relative_to(root.resolve()) or not file.is_file() or sha256(file) != info['sha256'].lower():
            raise ValueError('OFFLINE_PREVIOUS_CHANGED' if not dictionary else 'OFFLINE_CONTEXT_CHANGED')


def load_public_corridors(folder, crs):
    folder = Path(folder).resolve(strict=True)
    if (folder.parent / 'materials_manifest.json').exists():
        _verify_manifest(folder.parent, 'materials_manifest.json', dictionary=True)
    gpkg, raw_file = folder/'context.gpkg', folder/'raw_osm/map_api/map.osm'
    pins = {str(p): sha256(p) for p in (gpkg, raw_file)}
    raw = raw_file.read_bytes()
    if len(raw) > 32 * 1024 * 1024 or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():
        raise ValueError('OFFLINE_OSM_INPUT_LIMIT_OR_UNSAFE_XML')
    root = ET.fromstring(raw)
    if root.tag != 'osm' or root.get('version') != '0.6':
        raise ValueError('OFFLINE_OSM_FORMAT')
    nodes, ways = {}, {}
    for e in root:
        if e.tag == 'node':
            key = e.attrib['id']
            if key in nodes:
                raise ValueError('OFFLINE_OSM_DUPLICATE_NODE')
            nodes[key] = (float(e.attrib['lon']), float(e.attrib['lat']))
        elif e.tag == 'way':
            key = 'way/' + e.attrib['id']
            if key in ways:
                raise ValueError('OFFLINE_OSM_DUPLICATE_WAY')
            ways[key] = e
    roads = gpd.read_file(gpkg, layer='road_centerlines')
    buildings = gpd.read_file(gpkg, layer='building_footprints')
    if roads.crs is None or buildings.crs is None or roads['osm_id'].duplicated().any():
        raise ValueError('OFFLINE_CONTEXT_CRS_OR_IDENTITY')
    roads = roads.to_crs(4326)
    project = Transformer.from_crs(4326, crs, always_xy=True)
    lines = []
    for _, row in roads.iterrows():
        key = row['osm_id']
        if key not in ways:
            raise ValueError('OFFLINE_OSM_SOURCE_WAY_MISSING')
        way = ways[key]
        refs = [e.attrib['ref'] for e in way.findall('nd')]
        try:
            geometry = LineString([nodes[n] for n in refs])
        except (KeyError, ValueError) as exc:
            raise ValueError('OFFLINE_OSM_NODE_GEOMETRY_MISSING') from exc
        if not row.geometry.equals_exact(geometry, 1e-10):
            raise ValueError('OFFLINE_OSM_COMPLETE_GEOMETRY_MISMATCH')
        lines.append({'way_id': key.split('/')[1], 'node_ids': refs,
                      'geometry': transform(project.transform, geometry),
                      'tags': {e.attrib['k']: e.attrib['v'] for e in way.findall('tag')}})
    from cad2gis.scene.models import fingerprint
    result = ProposedCorridors(lines, list(buildings.to_crs(crs).geometry), crs=crs,
        source_digest=fingerprint({'files': {str(Path(p).relative_to(folder)).replace('\\', '/'): h
                                           for p, h in pins.items()},
                                   'working_crs': crs, 'topology_policy': 'SOURCE_OSM_NODE_ID_V1'}))
    if any(sha256(Path(p)) != pin for p, pin in pins.items()):
        raise ValueError('OFFLINE_CONTEXT_CHANGED')
    result.source_pins = pins
    return result


def run_offline_plan(manifest, profile, previous_package, context_folder, output_dir, *, render=True, rules=None):
    manifest, profile = Path(manifest).resolve(strict=True), Path(profile).resolve(strict=True)
    previous, context = Path(previous_package).resolve(strict=True), Path(context_folder).resolve(strict=True)
    output = Path(output_dir).resolve()
    if output.exists():
        raise FileExistsError(output)
    if any(output.is_relative_to(p) for p in (manifest.parent, profile.parent, previous, context)):
        raise ValueError('OFFLINE_OUTPUT_MUST_BE_SEPARATE')
    _verify_manifest(previous, 'file_manifest.json')
    package = load_design_input(manifest)
    pins = {str(f.path): f.sha256.lower() for f in package.manifest.files}
    for path in [manifest, profile, *previous.rglob('*'), *context.rglob('*')]:
        if path.is_file():
            if path.is_symlink():
                raise ValueError('OFFLINE_SOURCE_SYMLINK_NOT_SUPPORTED')
            pins[str(path)] = sha256(path)
    def check():
        if not all(Path(p).is_file() and sha256(Path(p)) == h for p, h in pins.items()):
            raise ValueError('OFFLINE_SOURCE_CHANGED')
    check()
    policy = yaml.safe_load(profile.read_text(encoding='utf-8'))
    old = json.loads((previous/'shared_plan.json').read_text(encoding='utf-8'))
    previous_rules = dict(old['rules'])
    previous_rules['device_specs'] = tuple(tuple(spec) for spec in previous_rules['device_specs'])
    fresh = plan_shared_homepass(package, policy, rules=SharedAccessRules(**previous_rules))
    if fresh['source_digest'] != old['source_digest']:
        raise ValueError('OFFLINE_PREVIOUS_INPUT_BINDING_MISMATCH')
    # Use the exact frozen previous decisions, after independently binding the input.
    crs = fresh['working_crs'] or gpd.read_file(context/'context.gpkg', layer='road_centerlines').estimate_utm_crs().to_string()
    corridors = load_public_corridors(context, crs)
    result = plan_offline_homepass(package, policy, corridors, rules=rules, shared_result=old)
    check()
    output.mkdir(parents=True)
    shutil.copytree(previous, output/'previous_plan')
    shutil.copytree(context, output/'public_context')
    shutil.copyfile(profile, output/'effective_design_profile.yaml')
    native = package.layers['IMB'].crs
    expanded = result['expanded']
    for key, layer in [('assignments', 'EXPANDED_DROP'), ('feeders', 'EXPANDED_FEEDER'),
                       ('devices', 'EXPANDED_BOX'), ('new_supports', 'NEW_PTECH'), ('new_branches', 'NEW_INFRA')]:
        _frame(expanded[key], native).to_file(output/'expanded_candidates.gpkg', layer=layer, driver='GPKG')
    for kind in ('baseline', 'online', 'expanded'):
        scenario = result[kind]
        scenario['metrics']['unique_new_carrier_m'] = None if result['working_crs'] is None else unary_union([
            wkb.loads(b['geometry_wkb'], hex=True) for b in scenario['new_branches']]).length if native == crs else (
                _frame(scenario['new_branches'], native).to_crs(crs).geometry.union_all().length if scenario['new_branches'] else 0.0)
    write_json(output/'offline_plan.json', result)
    write_json(output/'comparison.json', {'scenarios': {k: result[k]['metrics'] for k in ('baseline', 'online', 'expanded')},
        'source_digest': result['source_digest'], 'rules': result['rules'], 'device_specs': result['device_specs'], 'scope': result['scope'],
        'construction_grade': False, 'pending_premises': result['pending_premises'],
        'context': result['context'], 'same_original_backbone_excluded': True,
        'score_note': 'All three remeasured with same research weights; previous online decisions optimized older weights.'})
    lookup = {k: {a['premise']: a for a in result[k]['assignments']} for k in ('baseline', 'online', 'expanded')}
    rows = []
    for premise in sorted(set().union(*(set(v) for v in lookup.values()))):
        row = {'IMB': premise, 'REVIEW_REQUIRED': 1}
        for k, assignments in lookup.items():
            a = assignments.get(premise)
            row[k.upper()+'_DEVICE'] = a['site_id'] if a else None
            row[k.upper()+'_DROP_M'] = a['length_m'] if a else None
        row['PENDING'] = ','.join(lookup['expanded'][premise]['pending'])
        rows.append(row)
    rows.extend({'IMB': p['premise'], 'REVIEW_REQUIRED': 1, 'PENDING': ','.join(p['pending'])}
                for p in result['pending_premises'])
    pd.DataFrame(rows).to_csv(output/'逐点三方案接入对照.csv', index=False, encoding='utf-8-sig')
    if render and result['baseline']['assignments']:
        from scripts.render_offline_homepass import render_three_scenarios
        render_three_scenarios(output, package, result, context/'context.gpkg')
    check()
    write_json(output/'source_integrity.json', {'source_sha256': pins, 'source_unchanged': True,
        'current_dwg_reconverted': False, 'previous_source_digest': old['source_digest'],
        'public_context_digest': corridors.source_digest})
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('input-manifest', 'design-profile', 'previous-package', 'context-folder', 'output-dir'):
        parser.add_argument('--'+name, required=True, type=Path)
    parser.add_argument('--no-render', action='store_true')
    args = parser.parse_args()
    result = run_offline_plan(args.input_manifest, args.design_profile, args.previous_package,
                             args.context_folder, args.output_dir, render=not args.no_render)
    print(json.dumps({k: result[k]['metrics'] for k in ('baseline', 'online', 'expanded')}, ensure_ascii=False, indent=2))
