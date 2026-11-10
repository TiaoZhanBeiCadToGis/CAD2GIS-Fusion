"""Post-freeze reference evaluation and actual geometry delivery only.

Manual/history paths are accepted here, never by research_independent_design.
The independent verifier must finish before this script opens either reference.
"""
import argparse
from collections import Counter, defaultdict
import math
from pathlib import Path
import sys
import time

WORK = Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:
    sys.path.insert(0, str(WORK))
from cad2gis.design.independent_runs import check_freeze, read, dump, sha, verify_generated_run


def compare_metrics(generated, manual, historical):
    """Equal units are necessary but insufficient for an engineering savings claim."""
    reasons = []
    if (generated['all_buildings'], generated['all_units']) != (manual['all_buildings'], manual['all_units']):
        reasons.append('REFERENCE_DEMAND_DENOMINATOR_MISMATCH')
    reasons += ['MANUAL_PM_NRO_ASSETS_AND_PON_ARCHITECTURE_NOT_MATCHED',
                'MANUAL_FLOOR_PORT_RESERVE_AND_PRODUCT_OUTLETS_NOT_VERIFIED',
                'HISTORICAL_BANK_OUTLET_ACCOUNTING_DIFFERS_FROM_INDIVIDUAL_PBO_LEAVES',
                'MANUAL_RECORDED_PITS_VERSUS_NEW_GEOMETRIC_PIT_PROXY',
                'INDOOR_LENGTH_LABOR_ROOT_ASSETS_PORTS_AND_PERMITS_UNPRICED']
    same_prices = historical.get('unit_prices_match', False)
    if not same_prices:
        reasons.append('HISTORICAL_UNIT_PRICES_NOT_MATCHED')
    return dict(price_currency='MAD_HT', matched_unit_prices=same_prices,
                matched_engineering_conditions=False, direct_savings_claim_allowed=False,
                reasons=reasons, new=generated, manual=manual, historical=historical)


def write_reference_frame(frame, gpkg, name):
    """Preserve source fid as data; GeoPackage owns its integer primary key."""
    rename = {}
    for key in frame.columns:
        if key.casefold() == 'fid':
            target = 'source_' + key
            if target in frame.columns:
                raise ValueError('REFERENCE_FID_RENAME_COLLISION')
            rename[key] = target
    frame.rename(columns=rename).to_file(gpkg, layer=name, driver='GPKG', index=False)


def cable_geometry(p, points, geoms, arc):
    from shapely.geometry import LineString, Point
    cs = {c['carrier_id']: c for c in p['carriers']}; current = arc['from_node']; coords = []
    for key in arc['carriers']:
        c = cs[key]; xy = list(geoms[key].coords)
        if current == c['from_node']:
            current = c['to_node']
        elif current == c['to_node']:
            xy.reverse(); current = c['from_node']
        else:
            raise ValueError('ACTUAL_GEOMETRY_PATH_DISCONNECTED')
        if coords and Point(coords[-1]).distance(Point(xy[0])) > 1e-6:
            raise ValueError('ACTUAL_GEOMETRY_GAP')
        coords.extend(xy if not coords else xy[1:])
    if not coords:
        return points[arc['from_node']]
    return LineString(coords)


def _manual_price(frames, prices):
    from shapely.ops import unary_union
    rates = {r['item']: r['rate_mad_ht'] for r in prices['source_catalog']}
    outdoor = frames['CABLE'][frames['CABLE']['MODE_POSE'] != 'COLONNE MONTANTE']
    underground = list(frames['CABLE'].loc[frames['CABLE']['MODE_POSE'] == 'SOUTERRAIN', 'geometry'])
    underground += list(frames['INFRASTRUCTURE'].loc[frames['INFRASTRUCTURE']['TYPE'] == 'SOUTERRAIN', 'geometry'])
    civil_m = unary_union(underground).length
    cable_cost = 0.; pending = []; cable_m = 0.
    for row in outdoor.itertuples():
        capacity = float(row.CAPACITE)
        specs = [s for s in prices['cable_specs'] if s['capacity'] >= capacity]
        if not specs or not math.isfinite(capacity) or capacity <= 0:
            pending.append('UNPRICED_CABLE:' + str(row.CODE)); continue
        s = min(specs, key=lambda s: s['capacity'])
        cable_cost += row.geometry.length*s['cost']; cable_m += row.geometry.length
    pbo_cost = bpe_cost = 0.
    for row in frames['BOITE'].itertuples():
        capacity = float(row.CAPACITE)
        if row.TYPE == 'PBO':
            candidates = [n for n in [8, 12, 24] if n >= capacity]
            if not candidates:
                pending.append('UNPRICED_PBO:' + str(row.CODE)); continue
            cap = min(candidates)
            item = 'PBO8_INDOOR' if cap == 8 and row.MODE_POSE == 'IMMEUBLE' else 'PBO8_OTHER' if cap == 8 else 'PBO'+str(cap)
            pbo_cost += rates[item]
        elif row.TYPE == 'BPE':
            candidates = [n for n in [36, 72, 144] if n >= capacity]
            if not candidates:
                pending.append('UNPRICED_BPE:' + str(row.CODE)); continue
            bpe_cost += rates['BPE'+str(min(candidates))]
        else:
            pending.append('UNPRICED_BOX:' + str(row.CODE))
    count = int((frames['PTECH']['TYPE'] == 'CHAMBRE').sum())
    budget = dict(civil_cost=civil_m*prices['civil_per_m'], cable_cost=cable_cost,
                  pbo_cost=pbo_cost, bpe_cost=bpe_cost, chamber_cost=count*prices['chamber_each'],
                  civil_m=civil_m, cable_m=cable_m, chamber_count=count)
    budget['total_cost'] = sum(budget[k] for k in ['civil_cost', 'cable_cost', 'pbo_cost', 'bpe_cost', 'chamber_cost'])
    return dict(budget=budget, pending=pending, subtotal_complete=not pending,
                pit_basis='SOURCE_RECORDED_PTECH_CHAMBRE_ONLY_NOT_NEW_PROXY',
                scope='VISIBLE_OUTDOOR_CABLE_AND_UNION_UNDERGROUND_CABLE_INFRA; INDOOR_LENGTH_ROOT_ASSETS_LABOR_EXCLUDED')


def evaluate_frozen_run(frozen_run, manual_reference, comparison_policy):
    import geopandas as gpd
    from pyproj import Transformer
    from shapely.geometry import shape, mapping
    from shapely.ops import transform
    from scripts.research_indoor_constrained_civil import audit_manual_frames

    started = time.monotonic(); dest = Path(frozen_run); frozen = check_freeze(dest)
    # Rebuild and verify FIRST. No manual/history read occurs before this gate.
    verification = verify_generated_run(dest, read(dest/'input.json'))
    dump(dest/'independent-verification.json', verification)
    output = Path(comparison_policy['output']); output.mkdir(parents=True, exist_ok=False)
    catalog, result, value, prices = [read(dest/n) for n in ['catalog.json', 'result.json', 'input.json', 'prices.json']]
    crs = catalog['metric_crs']; source = Path(manual_reference)
    frames = {name: gpd.read_file(source/(name+'.shp')).to_crs(crs)
              for name in ['IMB', 'SITE', 'BOITE', 'CABLE', 'PTECH', 'INFRASTRUCTURE']}
    manual_pins = {str(f): sha(f) for name in frames for f in source.glob(name+'.*') if f.is_file()}
    audit = audit_manual_frames(frames); manual = _manual_price(frames, prices)
    manual.update(all_buildings=len(frames['IMB']), all_units=int(frames['IMB']['NB_LOC_TOT'].sum()),
                  building_service_paths=audit['building_service_path_buildings'],
                  pbo_count=int((frames['BOITE']['TYPE'] == 'PBO').sum()),
                  bpe_count=int((frames['BOITE']['TYPE'] == 'BPE').sum()),
                  source_site_types=frames['SITE'][['CODE', 'TYPE']].to_dict('records'))
    history = Path(comparison_policy['historical']); history_summary = read(history/'comparison.json')
    historical = dict(budget=history_summary['new_budget'], all_buildings=history_summary['all_buildings'],
                      all_units=history_summary['all_units'], pbo_count=history_summary['new_pbo'],
                      bpe_count=history_summary['new_bpe'], independent_cold_start=False)
    historical_prices = read(history/'frozen_price_catalog.json')
    historical['unit_prices_match'] = ({r['item']: r['rate_mad_ht'] for r in historical_prices} ==
                                      {r['item']: r['rate_mad_ht'] for r in prices['source_catalog']})
    generated = dict(budget=verification['budget'], all_buildings=len(value['premises']), all_units=value['total_units'],
                     pbo_count=verification['selected_pbo'], bpe_count=verification['selected_bpe'],
                     root_sites=len(value['known_sites']), coverage=verification['coverage_buildings'],
                     generation_timings=result['timings'], construction_grade=False)
    comparison = compare_metrics(generated, manual, historical)
    comparison.update(freeze_digest=frozen['freeze_digest'], independent_verification=verification,
                      reference_loaded_only_after_verification=True, pending=result['pending'],
                      source_manual_capacity_conflicts=audit['source_box_capacity_conflicts'])
    dump(output/'comparison.json', comparison); dump(output/'manual-building-audit.json', audit)
    gpkg = output/'actual_routes.gpkg'
    def write(rows, name):
        if len(rows):
            frame = rows if isinstance(rows, gpd.GeoDataFrame) else gpd.GeoDataFrame(rows, geometry='geometry', crs=crs)
            write_reference_frame(frame, gpkg, name)
    for name, frame in frames.items():
        if name == 'IMB':
            frame = frame.copy(); frame['audit_status'] = frame['CODE'].map(lambda k: audit['by_code'][k]['status'])
        write(frame, 'manual_'+name)
    # Historical references are copied for viewing only after the freeze gate.
    hgp = history/'actual_routes.gpkg'
    for layer in ['new_shared_civil', 'new_complete_cables', 'new_pbo', 'new_bpe', 'new_all_IMB']:
        frame = gpd.read_file(hgp, layer=layer).to_crs(crs)
        write(frame, 'historical_'+layer.removeprefix('new_'))
    histpins = {str(history/n): sha(history/n) for n in ['comparison.json', 'actual_routes.gpkg', 'frozen_price_catalog.json']}
    tf = Transformer.from_crs(value['crs'], crs, always_xy=True)
    geo = lambda g: transform(tf.transform, shape(g))
    write([dict(id=r['id'], code=r['code'], units=r['units'], status=result['outcomes'][r['id']]['status'],
                geometry=geo(r['geometry'])) for r in value['premises'] if r['geometry']], 'new_all_IMB')
    write([dict(id=r['id'], code=r['code'], authority=r['authority'], geometry=geo(r['geometry']))
           for r in value['known_sites']], 'new_root')
    for role in ['roads', 'buildings']:
        write([dict(id=r['id'], geometry=geo(r['geometry'])) for r in value['context'] if r['role'] == role], 'context_'+role)
    p = catalog['problem']; s = result['solution']; budget = verification['budget']
    points = {k: shape(v) for k, v in catalog['points'].items()}
    geoms = {k: shape(v) for k, v in catalog['geometries'].items()}
    write([dict(carrier_id=k, length_m=geoms[k].length, geometry=geoms[k]) for k in budget['selected_carriers']], 'new_shared_civil')
    arcs = {a['arc_id']: a for a in p['arcs']}
    write([dict(arc_id=k, source=arcs[k]['from_node'], target=arcs[k]['to_node'], specification=sp,
                load=budget['cable_loads'][k], length_m=arcs[k]['length_m'],
                geometry=cable_geometry(p, points, geoms, arcs[k])) for k, sp in s['cables'].items()], 'new_complete_cables')
    write([dict(id=k, specification=sp, geometry=points[k]) for k, sp in s['devices'].items()], 'new_bpe')
    allocations = defaultdict(dict); loads = Counter()
    for atom, f in s['assignments'].items():
        d = p['demands'][atom]; allocations[f][d['level']] = allocations[f].get(d['level'], 0)+d['units']; loads[f] += d['units']
    boxes = []
    for f, sp in s['pbos'].items():
        v = p['facilities'][f]; spec = next(x for x in v['specs'] if x['spec_id'] == sp)
        boxes.append(dict(facility=f, building=v['building'], capacity=spec['capacity'], reserve=spec['reserve'],
                          units=loads[f], floor_low=v['floor_low'], floor_high=v['floor_high'],
                          installation='UNMEASURED_LOGICAL_FLOOR_WINDOW', geometry=points[v['node']]))
    write(boxes, 'new_pbo')
    dump(output/'indoor-connections.json', dict(geometry_measured=False, length_priced=False,
         boxes=[{k: v for k, v in b.items() if k != 'geometry'} | dict(from_id='ENTRY', allocations=allocations[b['facility']]) for b in boxes]))
    if any(sha(Path(k)) != v for k, v in {**manual_pins, **histpins}.items()):
        raise ValueError('REFERENCE_CHANGED_DURING_EVALUATION')
    dump(output/'reference-pins.json', dict(manual=manual_pins, historical=histpins,
                                          opened_after_generation_freeze=frozen['freeze_digest']))
    if check_freeze(dest) != frozen:
        raise ValueError('GENERATION_CHANGED_DURING_EVALUATION')
    render(output)
    dump(output/'export-timing.json', dict(evaluation_verification_export_render_s=time.monotonic()-started))
    return comparison


def render(output):
    import geopandas as gpd
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from shapely.ops import unary_union
    plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei', 'DejaVu Sans']
    output = Path(output); gp = output/'actual_routes.gpkg'; c = read(output/'comparison.json')
    layers = {name: gpd.read_file(gp, layer=name) for name in ['context_roads', 'context_buildings', 'manual_CABLE',
        'manual_SITE', 'manual_BOITE', 'manual_IMB', 'historical_shared_civil', 'historical_complete_cables',
        'historical_pbo', 'historical_bpe', 'new_all_IMB', 'new_root', 'new_shared_civil', 'new_complete_cables', 'new_pbo', 'new_bpe']}
    full = unary_union(list(layers['manual_CABLE'].geometry)+list(layers['new_shared_civil'].geometry)).bounds
    residential = unary_union(list(layers['new_all_IMB'].geometry)).bounds
    for detail, bounds in [(False, full), (True, residential)]:
        x0, y0, x1, y1 = bounds; dx = max(10., (x1-x0)*.08); dy = max(10., (y1-y0)*.08)
        fig, axes = plt.subplots(1, 3, figsize=(19, 9))
        for ax, label, title in zip(axes, ['manual', 'historical', 'new'],
                                  ['人工完整图：独立对照', '历史智能：旧候选优化结果', '新智能：从全量场勘冷启动']):
            layers['context_buildings'].plot(ax=ax, color='#edf0f3', edgecolor='#d5dce2', linewidth=.35)
            layers['context_roads'].plot(ax=ax, color='#d9dfe5', linewidth=.45)
            if label == 'manual':
                layers['manual_CABLE'].plot(ax=ax, color='#148f85', linewidth=1.25)
                b = layers['manual_BOITE']; b[b.TYPE == 'BPE'].plot(ax=ax, marker='^', color='#e69b24', markersize=20)
                b[b.TYPE == 'PBO'].plot(ax=ax, color='#2364a4', markersize=9)
                layers['manual_SITE'].plot(ax=ax, color='#bb2351', marker='*', markersize=75)
            else:
                layers[label+'_shared_civil'].plot(ax=ax, color='#168d83', linewidth=2.)
                layers[label+'_complete_cables'].plot(ax=ax, color='#397dcc', linewidth=.55, alpha=.75)
                layers[label+'_pbo'].plot(ax=ax, color='#2364a4', markersize=9)
                layers[label+'_bpe'].plot(ax=ax, color='#e69b24', marker='^', markersize=20)
                layers['new_root'].plot(ax=ax, color='#bb2351', marker='*', markersize=75)
            imb = layers['new_all_IMB']
            imb.plot(ax=ax, facecolor='none', edgecolor='#08756b', marker='s', markersize=36, linewidth=1., zorder=10)
            if detail:
                for row in imb.itertuples():
                    ax.annotate(str(row.code).split('-')[-1], (row.geometry.x, row.geometry.y),
                                xytext=(3, 4), textcoords='offset points', fontsize=5.5, color='#435c63')
            data = c[label]; cost = data['budget']['total_cost']/10000
            ax.set_title(f'{title}\n室外研究小计 {cost:.2f} 万 MAD HT\n{data["pbo_count"]} PBO / {data["bpe_count"]} BPE · 全量51栋/1018需求', fontsize=10)
            ax.set_xlim(x0-dx, x1+dx); ax.set_ylim(y0-dy, y1+dy); ax.set_aspect('equal'); ax.axis('off')
            sx, sy = x0-dx*.45, y0-dy*.5
            ax.plot([sx, sx+100], [sy, sy], color='#486170', lw=2); ax.text(sx+50, sy+dy*.18, '100 m', ha='center', fontsize=8)
        legend = [Line2D([], [], marker='s', mfc='none', mec='#08756b', ls='none', label='全量 IMB 需求点'),
                  Line2D([], [], marker='o', color='#2364a4', ls='none', label='PBO：同楼层盒在地图上重合'),
                  Line2D([], [], marker='^', color='#e69b24', ls='none', label='光学 BPE'),
                  Line2D([], [], color='#168d83', label='实际候选共享承载'),
                  Line2D([], [], color='#397dcc', label='室外光缆路径'),
                  Line2D([], [], color='#d9dfe5', label='公开道路背景：不是光缆')]
        fig.legend(handles=legend, loc='lower center', ncol=3, bbox_to_anchor=(.5, .07), frameon=False, fontsize=9)
        fig.suptitle('PLAN · 人工 / 历史智能 / 独立场勘新设计 · '+('住宅区实际连线放大' if detail else '实际连线全图'), fontsize=16)
        fig.text(.5, .018, '生成只用全量IMB事实、假定已知NRO及公开道路建筑；人工设备、归属和走线仅在冻结后对照。\n三方工程条件未统一：不能直接据此宣称降本。楼内坐标/长度、安装许可、PON逐纤端口与根资产报价仍待确认。', ha='center', fontsize=9, color='#596972')
        fig.subplots_adjust(left=.015, right=.985, top=.82, bottom=.19, wspace=.035)
        fig.savefig(output/('PLAN_三方实际连线_'+('住宅区放大' if detail else '全图')+'.png'), dpi=190, facecolor='white')
        plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('--manual-shape', type=Path, required=True)
    parser.add_argument('--historical', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    c = evaluate_frozen_run(args.run, args.manual_shape, dict(historical=args.historical, output=args.output))
    print({label: c[label]['budget']['total_cost'] for label in ['manual', 'historical', 'new']})
