"""Write isolated, evidence-bound baseline/shared Homepass planning artifacts."""
import argparse
import json
import shutil
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import yaml
from shapely import wkb
from shapely.ops import unary_union

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.design.input_package import load_design_input
from cad2gis.design.shared_homepass import plan_shared_homepass
from scripts.prepare_homepass_demand import sha256, write_json


def _frame(rows, crs):
    values = []
    for row in rows:
        value = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
                 for k, v in row.items() if k not in {'geometry_wkb', 'review_required'}}
        value['geometry'] = wkb.loads(row['geometry_wkb'], hex=True)
        value['REVIEW_REQUIRED'] = 1
        value['CONSTRUCTION_GRADE'] = 0
        values.append(value)
    return gpd.GeoDataFrame(values, columns=list(values[0]) if values else ['geometry'],
                            geometry='geometry', crs=crs)


def run_shared_plan(input_manifest, design_profile, output_dir, *, rules=None, render=True):
    manifest = Path(input_manifest).resolve(strict=True)
    policy = Path(design_profile).resolve(strict=True)
    output = Path(output_dir).resolve()
    if output.exists():
        raise FileExistsError(output)
    if output.is_relative_to(manifest.parent):
        raise ValueError('SHARED_OUTPUT_MUST_BE_SEPARATE')
    manifest_pin, policy_pin = sha256(manifest), sha256(policy)
    package = load_design_input(manifest)
    # A complete frozen effective policy must round-trip exactly: deep-merging
    # defaults would restore source warning keys explicitly replaced by ACCESS_*.
    profile = yaml.safe_load(policy.read_text(encoding='utf-8'))
    if not isinstance(profile, dict):
        raise TypeError('SHARED_COMPLETE_EFFECTIVE_PROFILE_REQUIRED')
    pins = {str(f.path): f.sha256.lower() for f in package.manifest.files}
    pins.update({str(manifest): manifest_pin, str(policy): policy_pin})
    def check_sources():
        if not all(sha256(Path(path)) == digest for path, digest in pins.items()):
            raise RuntimeError('SHARED_SOURCE_CHANGED')
    check_sources()
    names = [f.path.name for f in package.manifest.files]
    if len(names) != len(set(names)):
        raise ValueError('SHARED_COPY_NAME_COLLISION')
    result = plan_shared_homepass(package, profile, rules=rules)
    check_sources()
    output.mkdir(parents=True)
    source_copy = output / 'baseline_input'
    source_copy.mkdir()
    copied = {}
    for f in package.manifest.files:
        target = source_copy / f.path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f.path, target)
        if sha256(target) != f.sha256.lower():
            raise RuntimeError('SHARED_SOURCE_COPY_CHANGED')
        copied[str(target.relative_to(output))] = sha256(target)
    shutil.copyfile(manifest, source_copy / 'original_design_input_manifest.json')
    replacements = {f.reference: f.path.name for f in package.manifest.files}
    def rebase(value):
        if isinstance(value, str):
            return replacements.get(value, value)
        if isinstance(value, list):
            return [rebase(v) for v in value]
        if isinstance(value, dict):
            return {k: rebase(v) for k, v in value.items()}
        return value
    write_json(source_copy / 'design_input_manifest.json', rebase(json.loads(manifest.read_text(encoding='utf-8'))))
    load_design_input(source_copy / 'design_input_manifest.json')
    shutil.copyfile(policy, output / 'effective_design_profile.yaml')
    crs = package.layers['IMB'].crs
    frames = {}
    for key, layer in [('baseline', 'BASELINE_DROP'), ('assignments', 'SHARED_DROP'),
                       ('devices', 'PROPOSED_BOX'), ('feeders', 'SHARED_FEEDER')]:
        frames[key] = _frame(result[key], crs)
        path = output / ('baseline_routes.gpkg' if key == 'baseline' else 'shared_candidates.gpkg')
        frames[key].to_file(path, layer=layer, driver='GPKG')
    measurable = result['working_crs'] is not None
    if measurable:
        base_geoms = list(frames['baseline'].to_crs(result['working_crs']).geometry)
        shared_geoms = [*frames['assignments'].to_crs(result['working_crs']).geometry,
                        *frames['feeders'].to_crs(result['working_crs']).geometry]
    result['metrics'].update({'baseline_unique_geometry_m': unary_union(base_geoms).length if measurable else None,
                              'shared_unique_geometry_m': unary_union(shared_geoms).length if measurable else None,
                              'device_research_score': sum(d['research_device_cost'] for d in result['devices']),
                              'final_span_count': len(result['assignments']),
                              'baseline_last_span_m': sum(a['segment_sources'][-1]['length_m'] for a in result['baseline']) if measurable else None,
                              'shared_last_span_m': sum(a['segment_sources'][-1]['length_m'] for a in result['assignments']) if measurable else None})
    result['metrics']['shared_service_unit_m'] = (sum(f['length_m'] * f['load'] for f in result['feeders']) +
                                                result['metrics']['shared_access_m']) if measurable else None
    write_json(output / 'shared_plan.json', result)
    write_json(output / 'comparison.json', {
        'metrics': result['metrics'], 'source_digest': result['source_digest'],
        'scope': result['scope'], 'construction_grade': False,
        'group_oracles': [{'parent': g['parent'], 'oracle_status': g['oracle_status'],
                           'optimality_scope': g.get('optimality_scope'), 'pending': g['pending']}
                          for g in result['groups']],
        'rules': result['rules'], 'pending_premises': result['pending_premises'],
    })
    before = {a['premise']: a for a in result['baseline']}
    register = [{'IMB': a['premise'], 'ORIGINAL_PARENT': a['original_parent'],
                 'SELECTED_DEVICE': a['site_id'], 'NEW_SHARED_BOX': int(a['site_id'] != a['original_parent']),
                 'BASELINE_M': before[a['premise']]['length_m'], 'SHARED_DROP_M': a['length_m'],
                 'REVIEW_REQUIRED': 1, 'PENDING': ','.join(a['pending'])} for a in result['assignments']]
    register.extend({'IMB': a['premise'], 'REVIEW_REQUIRED': 1, 'PENDING': ','.join(a['pending'])}
                    for a in result['pending_premises'])
    pd.DataFrame(register).to_csv(output / '逐点共享接入对照.csv', index=False, encoding='utf-8-sig')
    if render and result['baseline']:
        from scripts.render_shared_homepass import render_comparison
        render_comparison(output, package, result)
    check_sources()
    write_json(output / 'source_integrity.json', {'source_sha256': pins, 'copied_sha256': copied,
               'source_unchanged': True, 'current_dwg_reconverted': False})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input-manifest', required=True, type=Path)
    parser.add_argument('--design-profile', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    result = run_shared_plan(args.input_manifest, args.design_profile, args.output_dir)
    print(json.dumps(result['metrics'], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
