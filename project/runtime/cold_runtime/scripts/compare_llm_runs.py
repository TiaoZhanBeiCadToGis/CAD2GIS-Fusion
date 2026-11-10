"""Run the same drawing with/without a model; changes are not accuracy gains."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cad2gis.application import ConversionRequest, convert


def snapshot(path):
    import geopandas as gpd
    result = {}
    for layer in gpd.list_layers(path)['name']:
        frame = gpd.read_file(path, layer=layer)
        records = {}
        # One CAD carrier can legitimately become several noded GIS segments.
        handles = frame['HANDLE'].astype(str).value_counts() if 'HANDLE' in frame else {}
        for index, row in frame.iterrows():
            key = str(row.get('HANDLE', index))
            if handles.get(key, 0) > 1:
                code = row.get('CODE')
                suffix = str(code) if isinstance(code, str) and code.strip() else f'row:{index}'
                key = json.dumps([key, suffix], ensure_ascii=False)
            if key in records:
                raise ValueError(f'Duplicate comparison identity: {layer}/{key}')
            records[key] = {'geometry': row.geometry.wkb_hex,
                           'fields': {k: str(v) for k, v in row.items() if k != 'geometry'}}
        result[layer] = {'crs': str(frame.crs), 'records': records}
    return result


def compare_snapshots(left, right):
    result = {}
    for layer in sorted(set(left) | set(right)):
        a, b = left.get(layer, {}), right.get(layer, {})
        ar, br = a.get('records', {}), b.get('records', {})
        shared = set(ar) & set(br)
        result[layer] = {'rules_count': len(ar), 'model_count': len(br),
            'added': sorted(set(br)-set(ar)), 'removed': sorted(set(ar)-set(br)),
            'geometry_changed': sorted(k for k in shared if ar[k]['geometry'] != br[k]['geometry']),
            'fields_changed': {k: sorted(f for f in set(ar[k]['fields']) | set(br[k]['fields'])
                if ar[k]['fields'].get(f) != br[k]['fields'].get(f))
                for k in sorted(shared) if ar[k]['fields'] != br[k]['fields']},
            'crs_equal': a.get('crs') == b.get('crs')}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--provider', choices=['ollama', 'api'], default='ollama')
    parser.add_argument('--model', required=True)
    parser.add_argument('--source-epsg', type=int)
    parser.add_argument('--keep-legend', action='store_true')
    args = parser.parse_args()
    source = args.input.resolve()
    if args.output.exists() and any(args.output.iterdir()):
        parser.error('Choose an empty output directory to preserve previous evidence.')
    args.output.mkdir(parents=True, exist_ok=True)
    report = {'input_file': source.name, 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
              'accuracy_gain': None, 'human_time_saved_seconds': None,
              'note': 'Differences require human labels; timing includes conversion/export. Split HANDLEs align by CODE or row ordinal, so identity changes appear as additions/removals.',
              'runs': {}}
    snapshots = {}
    for mode in ('rules', 'model'):
        started = time.perf_counter()
        result = convert(ConversionRequest(input_path=str(source), output_dir=str(args.output / mode),
            output_format='gpkg', enable_llm=mode == 'model', llm_provider=args.provider,
            llm_model=args.model, source_epsg=args.source_epsg, keep_legend=args.keep_legend))
        report['runs'][mode] = {'wall_seconds': round(time.perf_counter()-started, 3),
            'formal_features': result.summary['total_gis_features'],
            'engine': result.summary['stats'].get('engine'),
            'llm': result.summary['stats'].get('llm_context', {})}
        snapshots[mode] = snapshot(next((args.output / mode / 'gpkg').glob('*.gpkg')))
        print(f'{mode}: {report["runs"][mode]["wall_seconds"]} seconds', flush=True)
    report['changes'] = compare_snapshots(snapshots['rules'], snapshots['model'])
    report['model_extra_wall_seconds'] = round(report['runs']['model']['wall_seconds']-report['runs']['rules']['wall_seconds'], 3)
    (args.output / 'comparison.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('comparison.json written; no accuracy claim without human labels.')


if __name__ == '__main__':
    main()
