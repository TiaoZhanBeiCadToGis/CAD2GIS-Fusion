"""Read-only, opt-in real-coordinate comparison of shared last-span civil works."""
import argparse
import csv
import json
import shutil
import sys
from pathlib import Path

import geopandas as gpd
import networkx as nx
from pyproj import Transformer
from shapely import wkb
from shapely.geometry import LineString, Point
from shapely.ops import transform, unary_union

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from cad2gis.design.shared_civil import (
    build_candidate_graph,
    measure_paths,
    shortest_baseline,
    solve_one_hub_family,
    solve_shared_civil,
)
from cad2gis.design.shared_civil_costs import average_quotes
from scripts.prepare_homepass_demand import sha256, write_json


def _extract(plan, native_crs, parent, support):
    project = Transformer.from_crs(native_crs, plan['working_crs'], always_xy=True)
    rows = [a for a in plan['expanded']['assignments'] if a['site_id'] == parent
            and a['original_parent'] == parent and a['segment_sources']
            and a['segment_sources'][-1]['segment_kind'] == 'PROPOSED_PREMISE_SPAN'
            and a['segment_sources'][-1]['from_support'] == support]
    if not rows or len({r['premise'] for r in rows}) != len(rows):
        raise ValueError('CIVIL_MISSING_OR_DUPLICATE_SOURCE_PREMISES')
    terminals, lines, prefixes, roots = {}, {}, {}, []
    for row in rows:
        line = transform(project.transform, wkb.loads(row['geometry_wkb'], hex=True))
        if line.geom_type != 'LineString' or len(line.coords) < 2:
            raise ValueError('CIVIL_SOURCE_LAST_SPAN_GEOMETRY')
        a, b = list(line.coords)[-2:]
        terminal = row['premise']; last = LineString([a, b]); roots.append(Point(a))
        if abs(last.length-row['segment_sources'][-1]['length_m']) > .02:
            raise ValueError('CIVIL_SOURCE_LAST_SPAN_LENGTH_MISMATCH')
        terminals[terminal] = Point(b); lines[terminal] = last
        prefixes[terminal] = list(line.coords)[:-1]
    if any(p.distance(roots[0]) > 1e-6 for p in roots):
        raise ValueError('CIVIL_MULTIPLE_ROOT_COORDINATES')
    return roots[0], terminals, lines, prefixes


def _original(root, terminals, lines, buildings, prices):
    g = nx.Graph(crs='EPSG:32651'); g.add_node('root', xy=tuple(root.coords[0]))
    paths = {}
    for t, p in terminals.items():
        g.add_node(t, xy=tuple(p.coords[0])); g.add_edge('root', t, length_m=lines[t].length)
        paths[t] = ['root', t]
    r = measure_paths(g, 'root', list(terminals), paths, **prices)
    r['status'] = 'ORIGINAL_C_STRAIGHT_LAST_SPANS'
    r['civil_m'] = unary_union(list(lines.values())).length
    r['total_cost'] = r['civil_m']*prices['civil_per_m'] + r['cable_m']*prices['cable_per_m']
    r['nonterminal_building_intersection_premises'] = sorted(t for t, line in lines.items() if
        any(b.intersection(line).length > 1e-7 and not b.covers(terminals[t])
            and not b.covers(root) for b in buildings))
    r['nonterminal_building_intersections'] = len(r['nonterminal_building_intersection_premises'])
    if r['nonterminal_building_intersections']:
        r['pending'].append('ORIGINAL_STRAIGHT_LINES_INTERSECT_NONTERMINAL_OSM_BUILDINGS')
    return r


def run_research(source_dir, catalogue_path, output_dir, *, parent='BOITE:DMPH-1.010.C03',
                 support='PTECH:MR.DMPH.P038', time_limit=30, render=True):
    source = Path(source_dir).resolve(strict=True)
    catalogue_path = Path(catalogue_path).resolve(strict=True)
    output = Path(output_dir).resolve()
    if output.exists():
        raise FileExistsError(output)
    if output.is_relative_to(source) or output.is_relative_to(catalogue_path.parent):
        raise ValueError('CIVIL_OUTPUT_MUST_BE_SEPARATE')
    sources = [p for p in source.rglob('*') if p.is_file()]
    if any(p.is_symlink() for p in sources):
        raise ValueError('CIVIL_SOURCE_SYMLINK_UNSUPPORTED')
    pins = {str(p): sha256(p) for p in [*sources, catalogue_path]}
    from scripts.plan_offline_homepass import _verify_manifest
    _verify_manifest(source, 'file_manifest.json')
    plan = json.loads((source/'offline_plan.json').read_text(encoding='utf-8'))
    manifest = json.loads((source/'previous_plan/baseline_input/design_input_manifest.json').read_text(encoding='utf-8'))
    crs = plan['working_crs']
    root, terminals, original, prefixes = _extract(plan, manifest['output_crs'], parent, support)
    context = source/'public_context/context.gpkg'
    buildings = gpd.read_file(context, layer='building_footprints').to_crs(crs)
    roads = gpd.read_file(context, layer='road_centerlines').to_crs(crs)
    catalogue = json.loads(catalogue_path.read_text(encoding='utf-8'))
    averages = {key: average_quotes(rows) for key, rows in catalogue['groups'].items()}
    if catalogue.get('currency') != 'IDR' or any(value['currency'] != 'IDR' or
            value['unit'] != ('each' if key == 'chamber' else 'm') for key, value in averages.items()):
        raise ValueError('CIVIL_QUOTE_CURRENCY_OR_UNIT')
    prices = {'civil_per_m': averages['soil_trench']['mean']+averages['pipe_material']['mean'],
                  'cable_per_m': averages['cable_material']['mean']+averages['cable_pull']['mean'],
                  'chamber_each': averages['chamber']['mean']}
    graph = build_candidate_graph(root, terminals, list(buildings.geometry), crs=crs)
    baseline = shortest_baseline(graph, 'root', list(terminals), **prices)
    civil_only = solve_shared_civil(graph, 'root', list(terminals), civil_per_m=1,
                                   cable_per_m=0, chamber_each=0, time_limit=time_limit)
    civil_only['optimization_cost_length_only'] = civil_only['total_cost']
    civil_only['total_cost'] = (civil_only['civil_m']*prices['civil_per_m']
        +civil_only['cable_m']*prices['cable_per_m']+len(civil_only['chambers'])*prices['chamber_each'])
    mesh_joint = solve_shared_civil(graph, 'root', list(terminals), **prices, time_limit=time_limit)
    one_hub = solve_one_hub_family(root, terminals, [Point(d['xy']) for n, d in graph.nodes(data=True)
                                  if n != 'root' and n not in terminals], list(buildings.geometry), crs=crs, **prices)
    joint = min([r for r in [mesh_joint, one_hub] if r is not None], key=lambda r: r['total_cost']).copy()
    joint['comparison_scope'] = 'BEST_AUDITED_LAYOUT_OF_MESH_INCUMBENT_AND_EXHAUSTIVE_ONE_HUB_FAMILY'
    joint['global_optimum_claimed'] = False
    result = {'scope': 'LOCAL_DIRECT_LAST_SPANS_ONLY', 'parent': parent, 'support': support,
              'terminal_count': len(terminals), 'working_crs': crs, 'prices': prices,
              'averages': averages, 'price_pending': catalogue['pending'],
              'original_c': _original(root, terminals, original, list(buildings.geometry), prices),
              'shortest': baseline, 'civil_only': civil_only, 'joint': joint,
              'mesh_joint': mesh_joint, 'one_hub': one_hub,
              'graph_nodes': len(graph), 'graph_edges': graph.number_of_edges(),
              'construction_grade': False,
              'scope_exclusions': ['OTHER_674_PREMISES_IF_DEFAULT_EIGHT', 'UPSTREAM_PREFIX_COST_COMMON',
                  'EXISTING_OPTICAL_ASSIGNMENTS_UNCHANGED', 'NO_NEW_OPTICAL_SPLITTERS']}
    # Reprice actual candidates, never present sensitivity as a new solved optimum.
    result['sensitivity_fixed_layouts'] = []
    for chamber in [0, prices['chamber_each'], prices['chamber_each']*1.5]:
        for civil in [prices['civil_per_m'], 75000+averages['pipe_material']['mean']]:
            result['sensitivity_fixed_layouts'].append({'civil_per_m': civil, 'chamber_each': chamber,
                'costs': {key: value['civil_m']*civil+value['cable_m']*prices['cable_per_m']
                          +len(value['chambers'])*chamber for key, value in result.items()
                          if key in {'original_c', 'shortest', 'civil_only', 'joint'}}})
    if any(sha256(Path(p)) != h for p, h in pins.items()):
        raise ValueError('CIVIL_SOURCE_CHANGED')
    output.mkdir(parents=True)
    shutil.copyfile(catalogue_path, output/'price_catalogue.json')
    write_json(output/'comparison.json', result)
    for key in ['original_c', 'shortest', 'civil_only', 'joint']:
        r = result[key]
        edges = [{'FROM_ID': e['a'], 'TO_ID': e['b'], 'LENGTH_M': e['length_m'],
                  'CABLE_COUNT': e['load'], 'REVIEW_REQUIRED': 1, 'CONSTRUCTION_GRADE': 0,
                  'geometry': LineString(e['coordinates'])} for e in r['edges']]
        cables = []
        for t, path in r['paths'].items():
            coords = (list(original[t].coords) if key == 'original_c'
                      else [r['node_coordinates'][n] for n in path])
            full = prefixes[t] + coords[1:]
            cables.append({'PREMISE': t, 'SERVICE_BOITE': parent, 'LAST_SPAN_M': LineString(coords).length,
                           'PREFIX_PRESERVED': 1, 'REVIEW_REQUIRED': 1, 'CONSTRUCTION_GRADE': 0,
                           'geometry': LineString(full)})
        for label, rows in [('CIVIL', edges), ('CABLE', cables)]:
            gpd.GeoDataFrame(rows, crs=crs).to_file(output/'shared_civil.gpkg', layer=key.upper()+'_'+label)
        chambers = [{'JUNCTION': n, 'FUNCTION': 'CIVIL_PULLING_BRANCH_NOT_OPTICAL_SPLICE',
                     'geometry': Point(r['node_coordinates'][n])} for n in r['chambers']]
        if chambers:
            gpd.GeoDataFrame(chambers, crs=crs).to_file(output/'shared_civil.gpkg', layer=key.upper()+'_CHAMBER')
    with (output/'quantity_cost_comparison.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['scenario', 'civil_m', 'cable_m', 'chambers', 'total_cost_IDR', 'status'])
        writer.writeheader()
        for key in ['original_c', 'shortest', 'civil_only', 'joint']:
            r = result[key]
            writer.writerow({'scenario': key, 'civil_m': r['civil_m'], 'cable_m': r['cable_m'],
                                 'chambers': len(r['chambers']), 'total_cost_IDR': r['total_cost'], 'status': r['status']})
    if render:
        from scripts.render_shared_civil import render_comparison
        render_comparison(output, result, graph, root, terminals, buildings, roads)
    unchanged = all(sha256(Path(p)) == h for p, h in pins.items())
    write_json(output/'source_audit.json', {'unchanged': unchanged, 'sha256_before_and_after': pins})
    if not unchanged:
        raise ValueError('CIVIL_SOURCE_CHANGED')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', required=True)
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--catalogue', default=str(PROJECT_ROOT/'config/research/indonesia_civil_quotes_20261023.json'))
    parser.add_argument('--parent', default='BOITE:DMPH-1.010.C03')
    parser.add_argument('--support', default='PTECH:MR.DMPH.P038')
    parser.add_argument('--time-limit', type=float, default=30)
    args = parser.parse_args()
    r = run_research(args.source_dir, args.catalogue, args.output_dir,
                     parent=args.parent, support=args.support, time_limit=args.time_limit)
    print(json.dumps({k: {f: r[k][f] for f in ['civil_m', 'cable_m', 'total_cost', 'status']}
                      for k in ['original_c', 'shortest', 'civil_only', 'joint']}, indent=2))
