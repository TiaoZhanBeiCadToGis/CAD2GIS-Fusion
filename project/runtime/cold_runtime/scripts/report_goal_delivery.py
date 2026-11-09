"""Build a source-complete report from finalized G60 deliveries, without solving.

Run only after both final/ and source-preserving/ contain COST and LENGTH
design-records.json plus verification.json. This script reads those packages;
it writes only the five comparison artifacts and local detail PNG at --root.
"""
from collections import Counter
from datetime import datetime, timezone
import argparse
import csv
import hashlib
import html
import json
from pathlib import Path
import sys
from urllib.parse import quote
from xml.etree import ElementTree as ET

WORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORK))

from PIL import Image
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
from pyproj import CRS, Transformer
from shapely.geometry import Point, shape
from shapely.ops import transform, unary_union

from cad2gis.design.construction_alignment import bend_count
from cad2gis.design.design_field_convergence import _missing, validate_field_convergence
from cad2gis.design.eight_layer_output import load_schema
from cad2gis.design.full_service_candidates import CABLE_PRICES, PM_SPECS, PBO_PRICES, verify_and_quote


MODES = ('MANUAL', 'PRIMARY_COST', 'PRIMARY_LENGTH', 'SOURCE_COST', 'SOURCE_LENGTH')
LABELS = dict(MANUAL='人工完整原图', PRIMARY_COST='55点条件方案·费用目标',
    PRIMARY_LENGTH='55点条件方案·长度目标', SOURCE_COST='100原服务点·费用目标',
    SOURCE_LENGTH='100原服务点·长度目标')
GROUPS = dict(PRIMARY_COST=('final', 'COST'), PRIMARY_LENGTH=('final', 'LENGTH'),
    SOURCE_COST=('source-preserving', 'COST'), SOURCE_LENGTH=('source-preserving', 'LENGTH'))
POINT_PRICES = {'CHAMBRE': 6000., 'IMMEUBLE': 150., 'ANCRAGE FACADE': 100.}
METRIC_CRS, MAP_CRS = 'EPSG:32629', 'EPSG:3857'
IMB_CONTACT_TOLERANCE_M = .001


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def dump(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def canonical_manual(original):
    """Normalize DBF spellings for comparison, keeping all source rows/geometry."""
    schema = load_schema()
    layers, alias_conflicts = {}, []
    for layer, rows in original['layers'].items():
        layers[layer] = []
        for row in rows:
            raw = row.get('properties', row)
            props = {}
            for field, spec in schema[layer].items():
                names = list(dict.fromkeys((field, spec.get('dbf_name', field))))
                observed = [(name, raw[name]) for name in names if name in raw and not _missing(raw[name])]
                if len({str(value) for _, value in observed}) > 1:
                    alias_conflicts.append(dict(layer=layer, code=raw.get('CODE'), field=field,
                        values=dict(observed), reason='CONFLICTING_SOURCE_ALIASES'))
                # Preserve raw NA/NR for a separate placeholder count. They
                # are unknowns, but are not JSON nulls in the native checker.
                props[field] = observed[0][1] if observed else next((raw[name] for name in names if name in raw), None)
            layers[layer].append(dict(geometry=row['geometry'], properties=props))
    return dict(crs=original['crs'], layers=layers), alias_conflicts


def projected_rows(package, crs):
    project = Transformer.from_crs(package['crs'], crs, always_xy=True).transform
    return {layer: [(r['properties'], None if r['geometry'] is None else transform(project, shape(r['geometry'])))
                    for r in rows] for layer, rows in package['layers'].items()}


def manual_quote(package, metric):
    point_counts = Counter(p['TYPE'] for p, _ in metric['PTECH'])
    if set(point_counts) - set(POINT_PRICES):
        raise ValueError('REPORT_UNPRICED_MANUAL_POINT_TYPE:' + str(point_counts))
    pm_ports = Counter()
    for p, _ in metric['BOITE']:
        if p['TYPE'] == 'PBO':
            pm_ports[p['REF_PM']] += int(p['CAPACITE'])
    pm_selection = []
    for code, ports in sorted(pm_ports.items()):
        cabinet = next(((c, price) for c, price in PM_SPECS if c >= ports), None)
        if cabinet is None:
            raise ValueError('REPORT_MANUAL_PM_CATALOG_CAPACITY')
        pm_selection.append(dict(code=code, pbo_ports=ports, capacity=cabinet[0], price=cabinet[1]))
    cables = [(p, g) for p, g in metric['CABLE'] if g is not None]
    infra = [g for _, g in metric['INFRASTRUCTURE'] if g is not None]
    components = dict(civil=340. * unary_union(infra).length,
        ptech=sum(POINT_PRICES[k] * count for k, count in point_counts.items()),
        cable=sum(g.length * CABLE_PRICES[int(p['CAPACITE'])] for p, g in cables),
        boxes=sum(PBO_PRICES[int(p['CAPACITE'])] if p['TYPE'] == 'PBO'
            else 650. * max(144, int(p['CAPACITE'])) / 144. for p, _ in metric['BOITE']),
        pm=sum(r['price'] for r in pm_selection))
    return dict(cable_m=sum(g.length for _, g in cables), civil_unique_m=unary_union(infra).length,
        total_mad_with_10percent=1.1 * sum(components.values()), cost_components=components,
        pm_selection=pm_selection, official_acceptance=False)


def endpoint_contacts(package, metric=None):
    """Count fixed IMB points touching exterior cable endpoints, not ownership."""
    metric = metric or projected_rows(package, METRIC_CRS)
    endpoints = [Point(g.coords[j]) for p, g in metric['CABLE'] if g is not None
                 and p.get('MODE_POSE') != 'COLONNE MONTANTE' for j in (0, -1)]
    hits = []
    for p, point in metric['IMB']:
        distance = min((point.distance(end) for end in endpoints), default=None)
        if distance is not None and distance <= IMB_CONTACT_TOLERANCE_M:
            hits.append(dict(imb_code=p['CODE'], endpoint_distance_m=distance))
    return dict(count=len(hits), buildings=hits, tolerance_m=IMB_CONTACT_TOLERANCE_M,
        scope='GEOMETRIC_ENDPOINT_CONTACT_ONLY_NOT_BUILDING_OWNERSHIP')


def polyline_contacts(package, metric=None):
    """Replay G59: any cable interior within 1mm, excluding that line's ends.

    Interior vertices are reported separately from points on segment interiors.
    All CABLE modes are included, as in the original G59 investigation.
    """
    metric = metric or projected_rows(package, METRIC_CRS)
    hits, vertex_count = [], 0
    for props, point in metric['IMB']:
        interior, vertices, segment_interiors = [], [], []
        for cable, line in metric['CABLE']:
            if line is None or line.distance(point) > IMB_CONTACT_TOLERANCE_M:
                continue
            if min(point.distance(Point(line.coords[j])) for j in (0, -1)) <= IMB_CONTACT_TOLERANCE_M:
                continue
            interior.append(cable['CODE'])
            if any(point.distance(Point(xy)) <= IMB_CONTACT_TOLERANCE_M for xy in list(line.coords)[1:-1]):
                vertices.append(cable['CODE'])
            else:
                segment_interiors.append(cable['CODE'])
        if interior:
            hits.append(dict(imb_code=props['CODE'], interior_cable_codes=sorted(interior),
                interior_vertex_cable_codes=sorted(vertices), segment_interior_cable_codes=sorted(segment_interiors)))
            vertex_count += bool(vertices)
    return dict(count=len(hits), vertex_count=vertex_count, buildings=hits,
        tolerance_m=IMB_CONTACT_TOLERANCE_M, cable_scope='ALL_CABLE_MODES_AS_IN_G59',
        scope='GEOMETRIC_POLYLINE_INTERIOR_CONTACT_NOT_ENDPOINT_OR_BUILDING_OWNERSHIP')


def provenance_summary(package, manual=False):
    schema = load_schema()
    missing = Counter()
    null_missing, placeholders = Counter(), Counter()
    unknown_height = Counter()
    total_values = 0
    for layer, rows in package['layers'].items():
        for row in rows:
            props = row['properties']
            for field, spec in schema[layer].items():
                if spec['required'] and _missing(props.get(field)):
                    missing[layer + '.' + field] += 1
                    if props.get(field) is None:
                        null_missing[layer + '.' + field] += 1
                    else:
                        placeholders[layer + '.' + field] += 1
                if not _missing(props.get(field)):
                    total_values += 1
            if layer == 'PTECH':
                value = props.get('HAUTEUR_APPUI')
                if _missing(value) or value == 0:
                    unknown_height['PTECH_HEIGHT_MISSING_OR_ZERO_SOURCE_SENTINEL'] += 1
    if manual:
        levels = {'SOURCE_DRAWING_ATTRIBUTE_WITHOUT_MIGRATED_LEDGER': total_values}
        rules = {}
        review = {'SOURCE_BASELINE_NOT_VERIFIED_NEW_DELIVERY': total_values}
    else:
        levels = dict(sorted(Counter(e.get('basis', 'UNSPECIFIED') for e in package['field_evidence']).items()))
        rules = dict(sorted(Counter(e.get('rule_id', 'UNSPECIFIED') for e in package['field_evidence']).items()))
        review = dict(sorted(Counter(e.get('review_status', 'UNSPECIFIED') for e in package['field_evidence']).items()))
    return dict(missing_required_count=sum(missing.values()), missing_required_by_field=dict(sorted(missing.items())),
        schema_null_missing_count=sum(null_missing.values()), schema_null_missing_by_field=dict(sorted(null_missing.items())),
        placeholder_required_count=sum(placeholders.values()), placeholder_required_by_field=dict(sorted(placeholders.items())),
        evidence_basis_counts=levels, evidence_rule_counts=rules, review_status_counts=review,
        height_unknowns=dict(unknown_height), unknown_vertical_construction_height=True,
        all_attributes_officially_accepted=False)


def metrics(package, *, manual=False):
    metric = projected_rows(package, METRIC_CRS)
    quoted = manual_quote(package, metric) if manual else verify_and_quote(package)
    if not manual:
        validate_field_convergence(package)
    cables = [(p, g) for p, g in metric['CABLE'] if g is not None]
    lines = [g for _, g in cables]
    infra = [g for _, g in metric['INFRASTRUCTURE'] if g is not None]
    cable_union = unary_union(lines)
    infra_union = unary_union(infra)
    cable_sum = sum(g.length for g in lines)
    infra_sum = sum(g.length for g in infra)
    shared = []
    for i, line in enumerate(lines):
        for other in lines[i + 1:]:
            if not line.intersects(other):
                continue
            hit = line.intersection(other)
            if hit.length > 1e-6:
                shared.append(hit)
    boxes = Counter(p['TYPE'] for p, _ in metric['BOITE'])
    point_counts = Counter(p['TYPE'] for p, _ in metric['PTECH'])
    provenance = provenance_summary(package, manual=manual)
    declared = Counter()
    if manual:
        valid_infra = {p['CODE'] for p, _ in metric['INFRASTRUCTURE']}
        for p, _ in metric['CABLE']:
            if p.get('CODE_INFRA') in valid_infra:
                declared[p['CODE_INFRA']] += 1
    else:
        declared.update(r['infrastructure_code'] for r in package['relationships']['cable_infrastructure'])
    result = dict(quoted)
    result.update(buildings=len(metric['IMB']), households=sum(int(p['NB_LOC_TOT']) for p, _ in metric['IMB']),
        pbo_count=boxes['PBO'], bpe_count=boxes['BPE'], pbo_ports=sum(int(p['CAPACITE']) for p, _ in metric['BOITE'] if p['TYPE'] == 'PBO'),
        pbo_capacity_counts=dict(sorted(Counter(int(p['CAPACITE']) for p, _ in metric['BOITE'] if p['TYPE'] == 'PBO').items())),
        layer_counts={k: len(v) for k, v in metric.items()}, ptech_types=dict(point_counts),
        cable_m=cable_sum, civil_unique_m=infra_union.length, length_objective_m=cable_sum + infra_union.length,
        exterior_cable_m=sum(g.length for p, g in cables if p.get('MODE_POSE') != 'COLONNE MONTANTE'),
        riser_plan_cable_m=sum(g.length for p, g in cables if p.get('MODE_POSE') == 'COLONNE MONTANTE'),
        infrastructure_summed_m=infra_sum, infrastructure_geometric_overlap_m=max(0., infra_sum - infra_union.length),
        infrastructure_geometric_overlap_percent=100. * max(0., infra_sum - infra_union.length) / infra_sum if infra_sum else 0.,
        cable_unique_m=cable_union.length, cable_geometric_overlap_m=max(0., cable_sum - cable_union.length),
        cable_geometric_overlap_percent=100. * max(0., cable_sum - cable_union.length) / cable_sum if cable_sum else 0.,
        shared_collinear_cable_corridor_m=unary_union(shared).length if shared else 0.,
        declared_shared_carrier_count=sum(count > 1 for count in declared.values()),
        declared_shared_carrier_scope='SOURCE_SCALAR_CODE_INFRA_ONLY' if manual else 'EXPLICIT_MULTI_CARRIER_RELATION_LEDGER',
        bends_15deg=sum(bend_count(g, angle_deg=15., min_leg_m=.2) for g in lines),
        fiber_core_m=sum(g.length * int(p['CAPACITE']) for p, g in cables),
        cable_count_by_capacity=dict(sorted(Counter(int(p['CAPACITE']) for p, _ in cables).items())),
        imb_endpoint_contacts=endpoint_contacts(package, metric), imb_polyline_interior_contacts=polyline_contacts(package, metric),
        mandatory_missing_count=provenance['schema_null_missing_count'],
        strict_missing_required_count=provenance['missing_required_count'],
        placeholder_required_count=provenance['placeholder_required_count'],
        attribute_quality=provenance, official_acceptance=False, metric_crs=METRIC_CRS,
        vertical_lengths_are_2d_plan_only=True)
    if not manual and quoted['mandatory_missing_count'] != result['mandatory_missing_count']:
        raise ValueError('REPORT_NATIVE_REQUIRED_COUNT_REPLAY_MISMATCH')
    return result


def _font():
    for filename in ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/msyh.ttf'):
        if Path(filename).exists():
            font_manager.fontManager.addfont(filename)
            plt.rcParams['font.family'] = font_manager.FontProperties(fname=filename).get_name()
            break
    else:
        plt.rcParams['font.family'] = ['Microsoft YaHei', 'DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False


def imagery_inputs(directory):
    vrt_path = directory / 'source_imagery.vrt'
    document = ET.parse(vrt_path).getroot()
    if CRS.from_user_input(document.findtext('SRS')) != CRS.from_user_input(MAP_CRS):
        raise ValueError('REPORT_IMAGERY_MUST_BE_EPSG3857')
    gt = [float(v) for v in document.findtext('GeoTransform').split(',')]
    if abs(gt[2]) > 1e-12 or abs(gt[4]) > 1e-12:
        raise ValueError('REPORT_ROTATED_VRT_REQUIRES_AFFINE_RENDERING')
    width, height = int(document.attrib['rasterXSize']), int(document.attrib['rasterYSize'])
    image_path = directory / 'source_imagery.jpg'
    image = Image.open(image_path).convert('RGB')
    if image.size != (width, height):
        raise ValueError('REPORT_IMAGERY_PIXEL_SIZE_MISMATCH')
    return image, (gt[0], gt[0] + width * gt[1], gt[3] + height * gt[5], gt[3]), dict(
        crs=MAP_CRS, geotransform=gt, size=[width, height], vrt=str(vrt_path), image=str(image_path),
        vrt_sha256=sha(vrt_path), image_sha256=sha(image_path))


def _view(geometries, pad_ratio=.07):
    x0, y0, x1, y1 = unary_union([g for g in geometries if g is not None]).bounds
    pad = max(x1 - x0, y1 - y0, 10.) * pad_ratio
    return x0 - pad, x1 + pad, y0 - pad, y1 + pad


def _draw(ax, features, image, extent, colors, view, *, labels=True):
    ax.imshow(image, extent=extent, origin='upper', alpha=.88, zorder=0)
    for p, geometry in features['INFRASTRUCTURE']:
        if geometry is not None:
            ax.plot(*geometry.xy, color='#253b4d', lw=2.9, alpha=.65, zorder=1)
    for p, geometry in features['CABLE']:
        if geometry is None:
            continue
        color = '#f05dd0' if p.get('TYPE_CABLE') == 'TRANSPORT' else colors.get(p.get('REF_PM'), '#e5b843')
        ax.plot(*geometry.xy, color=color, lw=1.1 if p.get('MODE_POSE') != 'COLONNE MONTANTE' else 1.8, zorder=2)
    for p, geometry in features['PTECH']:
        ax.scatter(geometry.x, geometry.y, s=8 if p['TYPE'] == 'CHAMBRE' else 4,
            marker='D' if p['TYPE'] == 'CHAMBRE' else 'o', facecolors='none', edgecolors='#f5f2ec', lw=.4, zorder=3)
    for p, geometry in features['IMB']:
        ax.scatter(geometry.x, geometry.y, s=7, c='#142431', marker='s', edgecolors='white', linewidths=.3, zorder=4)
    for p, geometry in features['BOITE']:
        ax.scatter(geometry.x, geometry.y, s=10 if p['TYPE'] == 'PBO' else 16,
            marker='o' if p['TYPE'] == 'PBO' else '^', c=colors.get(p.get('REF_PM'), '#faf9f5'),
            edgecolors='white', linewidths=.35, zorder=5)
    for p, geometry in features['SITE']:
        ax.scatter(geometry.x, geometry.y, s=38, marker='s', c='#f05dd0', edgecolors='white', linewidths=.7, zorder=6)
        if labels:
            label = p['TYPE'] + (' ' + p['CODE'].rsplit('-', 1)[-1] if p['TYPE'] != 'NRO' else '')
            ax.annotate(label, geometry.coords[0], xytext=(4, 5), textcoords='offset points', fontsize=8,
                color='white', bbox=dict(facecolor='#213b4e', alpha=.8, pad=1.3, edgecolor='none'), zorder=7)
    ax.set_xlim(view[0], view[1]); ax.set_ylim(view[2], view[3])
    ax.set_aspect('equal'); ax.axis('off')


def render_three_panel(path, keys, stats, features, image, extent, colors, title):
    fig, axes = plt.subplots(1, 3, figsize=(21, 7.8), dpi=180)
    view = _view([g for key in keys for _, g in features[key]['CABLE']])
    for ax, key in zip(axes, keys):
        _draw(ax, features[key], image, extent, colors, view)
        s = stats[key]
        ax.set_title(f'{LABELS[key]}\nPBO {s["pbo_count"]} · 光缆 {s["cable_m"]:,.1f} m · '
            f'费用 {s["total_mad_with_10percent"] / 10000:.2f} 万MAD', fontsize=11, pad=9)
    fig.suptitle(title + '｜固定3处SITE、51栋IMB、1018户', fontsize=15, y=.985)
    fig.text(.5, .035, '真实坐标叠图 EPSG:3857；米数采用UTM 29N。粉：传输；青/黄：PM配线；圆：PBO；三角：BPE；空心菱形：井类点。', ha='center', fontsize=9)
    fig.text(.5, .012, '竖向线仅计二维图面长度；井型、入口施工条件与楼内竖向服务范围仍待现场核查。', ha='center', fontsize=9)
    fig.subplots_adjust(left=.01, right=.99, top=.90, bottom=.085, wspace=.025)
    fig.savefig(path, facecolor='white'); plt.close(fig)


def render_anchor_pair(path, old, new, image, extent, colors):
    key = next((p['CODE'] for p, _ in new['IMB'] if p['CODE'].endswith('BAT-0028')), None)
    if key is None:
        raise ValueError('REPORT_BAT0028_SOURCE_IMB_REQUIRED')
    point = next(g for p, g in new['IMB'] if p['CODE'] == key)
    focus = [point]
    for features in (old, new):
        focus.extend(g for p, g in features['BOITE'] if g.distance(point) <= 35.)
    view = _view(focus, .3)
    # Keep a useful, identical local scale even if all relevant points coincide.
    cx, cy = (view[0] + view[1]) / 2., (view[2] + view[3]) / 2.
    half = max(14., (view[1] - view[0]) / 2., (view[3] - view[2]) / 2.)
    view = cx - half, cx + half, cy - half, cy + half
    fig, axes = plt.subplots(1, 2, figsize=(13, 6.5), dpi=180)
    for ax, features, title in zip(axes, (old, new), ('G58旧路线：IMB锚点问题留作证据', '当前55点费用方案：按实际服务入口接入')):
        _draw(ax, features, image, extent, colors, view, labels=False)
        ax.scatter(point.x, point.y, s=80, marker='x', c='#e23b39', linewidths=2., zorder=10)
        ax.annotate('固定IMB登记点 0028', point.coords[0], xytext=(7, 10), textcoords='offset points', fontsize=9,
            bbox=dict(facecolor='white', alpha=.9, edgecolor='none', pad=2), zorder=11)
        ax.set_title(title, fontsize=11)
    fig.suptitle('BAT-0028 入楼锚点修复对比（相同坐标与尺度）', fontsize=14)
    fig.text(.5, .025, '红叉是固定IMB登记点，保留其原坐标；PBO/线路按各自文件实际位置绘制。二维接触减少不等于已确认入楼许可。', ha='center', fontsize=9)
    fig.subplots_adjust(left=.015, right=.985, top=.88, bottom=.09, wspace=.04)
    fig.savefig(path, facecolor='white'); plt.close(fig)


def workbook_evidence(cells):
    evidence = []
    for sheet, rows in cells.items():
        if not isinstance(rows, list):
            continue
        for row in rows:
            values = row.get('cells', {})
            if any(str(value) in {'6.4', '6.5', '7.1', '7.2'} for value in values.values()):
                evidence.append(dict(sheet=sheet, row=row.get('row'), cells=values))
    return evidence


def qgis_link(root, group, mode):
    directory = root / group / mode / 'QGIS'
    projects = sorted(directory.glob('*.qgz')) + sorted(directory.glob('*.qgs'))
    if projects:
        path = projects[0]
        return dict(path=path.relative_to(root).as_posix(), project_exists=True)
    return dict(path=(Path(group) / mode / 'QGIS').as_posix() + '/', project_exists=False,
        directory_exists=directory.is_dir())


def report_rows(stats):
    fields = [('服务楼栋数', 'buildings'), ('服务户数', 'households'), ('PBO数量', 'pbo_count'),
        ('BPE数量', 'bpe_count'), ('PBO端口总容量', 'pbo_ports'), ('光缆累计二维图面长度 m', 'cable_m'),
        ('其中外部光缆 m', 'exterior_cable_m'), ('其中楼内竖向图面光缆 m', 'riser_plan_cable_m'),
        ('INF累计图面长度 m', 'infrastructure_summed_m'), ('INF几何去重长度 m', 'civil_unique_m'),
        ('无价格长度目标：CABLE累计+INF去重 m', 'length_objective_m'), ('≥15°折角数（短边阈值0.2m）', 'bends_15deg'),
        ('光缆重复投影长度 m', 'cable_geometric_overlap_m'), ('光缆重复投影比例 %', 'cable_geometric_overlap_percent'),
        ('至少两条光缆共线区段的去重长度 m', 'shared_collinear_cable_corridor_m'),
        ('INF重复投影长度 m', 'infrastructure_geometric_overlap_m'), ('INF重复投影比例 %', 'infrastructure_geometric_overlap_percent'),
        ('有多条光缆声明关联的INF数量', 'declared_shared_carrier_count'), ('纤芯米：长度×容量', 'fiber_core_m'),
        ('必填字段NULL项数（候选为正式核验口径）', 'mandatory_missing_count'),
        ('必填字段非NULL占位符项数（NA/NR等）', 'placeholder_required_count'),
        ('严格未知总项数：NULL＋NA/NR等', 'strict_missing_required_count'),
        ('概算含10%预留 MAD', 'total_mad_with_10percent')]
    rows = [[label, *[stats[m][field] for m in MODES]] for label, field in fields]
    rows.append(['外部光缆端点接触固定IMB登记点的楼栋数', *[stats[m]['imb_endpoint_contacts']['count'] for m in MODES]])
    rows.append(['固定IMB登记点位于CABLE折线内部的楼栋数（G59口径）', *[stats[m]['imb_polyline_interior_contacts']['count'] for m in MODES]])
    rows.append(['其中与CABLE内部顶点重合的楼栋数', *[stats[m]['imb_polyline_interior_contacts']['vertex_count'] for m in MODES]])
    for layer in load_schema():
        rows.append([layer + '图层对象数', *[stats[m]['layer_counts'][layer] for m in MODES]])
    for kind in POINT_PRICES:
        rows.append(['PTECH ' + kind, *[stats[m]['ptech_types'].get(kind, 0) for m in MODES]])
    for component in ('civil', 'ptech', 'cable', 'boxes', 'pm'):
        rows.append(['费用分项 ' + component + ' MAD', *[stats[m]['cost_components'][component] for m in MODES]])
    return rows


def fmt(value):
    if isinstance(value, float):
        return f'{value:,.2f}'
    return str(value)


def table(headers, rows):
    return '<table><thead><tr>' + ''.join('<th>' + html.escape(str(v)) + '</th>' for v in headers) + '</tr></thead><tbody>' + ''.join(
        '<tr>' + ''.join('<td>' + html.escape(fmt(v)) + '</td>' for v in row) + '</tr>' for row in rows) + '</tbody></table>'


def write_html(root, stats, rows, report):
    source = stats['MANUAL']
    cost = stats['PRIMARY_COST']
    length = stats['PRIMARY_LENGTH']
    improvements = dict(cost_percent=100. * (1. - cost['total_mad_with_10percent'] / source['total_mad_with_10percent']),
        length_percent=100. * (1. - length['length_objective_m'] / source['length_objective_m']))
    header = ['指标', *[LABELS[m] for m in MODES]]
    missing_fields = sorted({field for m in MODES for field in stats[m]['attribute_quality']['missing_required_by_field']})
    missing_rows = [[field, *[stats[m]['attribute_quality']['missing_required_by_field'].get(field, 0) for m in MODES]] for field in missing_fields]
    basis_keys = sorted({field for m in MODES for field in stats[m]['attribute_quality']['evidence_basis_counts']})
    basis_rows = [[field, *[stats[m]['attribute_quality']['evidence_basis_counts'].get(field, 0) for m in MODES]] for field in basis_keys]
    workbook_rows = [[r['sheet'], r['row'], '；'.join(f'{k}: {v}' for k, v in r['cells'].items())] for r in report['workbook_rule_evidence']]
    anomaly_rows = [[r.get(k) for k in ('code', 'capacity', 'allocated_units', 'issue')] for r in report['manual_capacity_anomalies']]
    single_rows = [[r[k] for k in ('imb_code', 'source_pbo_code', 'demand', 'capacity', 'storeys', 'vertical_column')]
        for r in report['source_single_pbo_buildings']]
    links = []
    for key, entry in report['qgis_links'].items():
        label = LABELS[key] + (' QGIS工程' if entry['project_exists'] else ' QGIS目录（工程未检出）')
        links.append('<a href="' + html.escape(quote(entry['path'], safe='/')) + '">' + html.escape(label) + '</a>')
    old_count = report['g58_old_imb_polyline_interior_contacts']['count']
    old_endpoints = report['g58_old_imb_endpoint_contacts']['count']
    current_contacts = '；'.join(LABELS[m] + ' ' + str(stats[m]['imb_polyline_interior_contacts']['count']) for m in MODES if m != 'MANUAL')
    pm_text = '；'.join(f'{r["code"]}：{r["pbo_ports"]}端口→{r["capacity"]}柜，{r["price"]:,.0f}MAD' for r in source['pm_selection'])
    text = f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Plan：费用与长度目标方案及完整人工基线</title>
<style>body{{font:15px/1.7 "Microsoft YaHei",sans-serif;color:#183047;max-width:1700px;margin:34px auto;padding:0 26px;background:#fbfcfd}}h1{{font-size:28px}}h2{{margin-top:36px}}p{{max-width:1450px}}.notice{{background:#fff2d9;border-left:5px solid #c78720;padding:16px 20px}}.facts{{display:flex;gap:16px;flex-wrap:wrap}}.fact{{background:#eaf3f7;padding:14px 20px;flex:1;min-width:220px}}img{{display:block;width:100%;height:auto;margin:20px 0;border:1px solid #d3dfe5}}table{{border-collapse:collapse;width:100%;font-size:13px;background:white}}th,td{{border:1px solid #d5dfe7;padding:7px 9px;text-align:right;vertical-align:top}}th{{background:#e9f1f6;position:sticky;top:0}}td:first-child,th:first-child{{text-align:left}}.scroll{{overflow:auto;max-height:760px}}a{{color:#086a91}}code{{font-family:Consolas,monospace}}.muted{{color:#526779}}</style></head><body>
<h1>Plan：费用目标、无价格长度目标与完整人工基线</h1>
<p>固定输入为原图3处SITE、51栋IMB、1018户。人工基线统计全部{source['layer_counts']['PTECH']}个PTECH、{source['layer_counts']['BOITE']}个BOITE、{source['layer_counts']['CABLE']}条CABLE、{source['layer_counts']['INFRASTRUCTURE']}条INFRASTRUCTURE；八层标准共141字段。此前筛选后的局部对象数不替代完整原图基线。</p>
<div class="notice"><strong>55点主方案属于有条件的服务重组。</strong> 原IMB的四层及COL_MONTANTE来源字段支持研究楼内竖向服务，但“入口PBO可服务整栋、楼内通行和竖向敷线可实施”仍是未现场确认的条件。55点方案不能据此宣称已具备全部安装许可或现场可行性。另提供保留100个原服务位置的保守替代方案，避免把两种服务位置假设混成一项降本结论。</div>
<p>源图51栋的NB_ETAGE均为4、COL_MONTANTE均为OUI。原图已有以下单24容量PBO服务四层楼栋的模式实例；这些实例支持模型情景的合理性，不能替其他楼栋确认入楼条件。</p>{table(['源IMB','源PBO','服务户数','容量','源层数','源COL_MONTANTE'], single_rows)}
<div class="facts"><div class="fact">条件费用目标<br><strong>{cost['total_mad_with_10percent']:,.2f} MAD</strong><br>统一估价较人工低{improvements['cost_percent']:.2f}%</div><div class="fact">条件无价格长度目标<br><strong>{length['length_objective_m']:,.2f} m</strong><br>CABLE累计＋INF几何去重；较人工低{improvements['length_percent']:.2f}%</div><div class="fact">正式核验NULL缺项<br><strong>{cost['mandatory_missing_count']} / {length['mandatory_missing_count']}项</strong><br>另有非NULL占位符 {cost['placeholder_required_count']} / {length['placeholder_required_count']}项；不等于官方全项验收通过</div></div>
<h2>55点条件方案：原图与两项目标</h2><img src="线路对比.png" alt="完整人工原图、55点费用方案与55点长度方案的实际坐标线路对比">
<h2>100原服务位置替代方案</h2><img src="保留原服务点线路对比.png" alt="完整人工原图与保留100个原服务点的费用、长度方案">
<p>替代方案保留原服务位置进行费用与长度比较；PBO-JAD-MAR-0054原容量12、服务14户的问题单独列为人工基线异常，新设计按需求采用24容量或显式等效服务配置。源图问题不会通过改写人工基线予以隐藏。</p>
<h2>统一、完整指标</h2><div class="scroll">{table(header, rows)}</div>
<p>缺项采用两种明确区分的口径：正式verification.json的mandatory_missing_count仅计JSON NULL；严格未知总项数另将NA、NR等非NULL占位符计入。55点费用／长度方案分别为{cost['mandatory_missing_count']}＋{cost['placeholder_required_count']}＝{cost['strict_missing_required_count']}、{length['mandatory_missing_count']}＋{length['placeholder_required_count']}＝{length['strict_missing_required_count']}。报告保留正式核验数，并单列占位符，不用严格统计覆盖原核验结果。人工基线按同一字段schema读取原始NULL与占位符，仅作来源质量比较。</p>
<p>无价格长度目标严格为ΣCABLE图面长度＋INF几何并集长度；费用不进入该目标。纤芯米是Σ长度×容量。≥15°折角按相邻有效边长至少0.2m统计。光缆重复比例、共线区段和INF重复比例均为精确二维几何指标，并非自动证明可共管；声明共管数量来自原图标量CODE_INFRA或新方案显式多段关系，其证据范围不同。</p>
<h2>统一概算口径</h2><p>土建340 MAD／INF去重图面米；CHAMBRE 6000、IMMEUBLE 150、ANCRAGE FACADE 100 MAD／处。PBO12为290、PBO24为580 MAD（24容量采用两倍12容量的研究估价）。BPE在144容量以内按650 MAD，较大规格按容量比例估计。PM按下游PBO端口总容量选256／512／1024柜，单价35000／50000／80000 MAD。人工PM计价：{html.escape(pm_text)}，合计{source['cost_components']['pm']:,.0f} MAD。光缆按相同容量单价表计费，所有方案最后加10%预留；预留不代表独立核实了安装、熔接测试及许可费用。</p>
<p>光缆容量单价 MAD/m：{html.escape('；'.join(f'{cap}FO={price:g}' for cap, price in sorted(CABLE_PRICES.items())))}。真实楼层高度和完整竖向施工长度未知，报告只计图纸已有／设计的二维线长，未假设楼层高度补价。结果是有限候选及既定场景下的研究比较，未宣称全局最优。</p>
<h2>0028入楼锚点与固定登记点</h2><img src="0028入楼锚点修复对比.png" alt="G58旧路线与当前55点费用方案在BAT-0028附近的同尺度对比">
<p>按G59原调查定义、以{IMB_CONTACT_TOLERANCE_M:g}m容差检查完整CABLE折线，G58旧费用路线有{old_count}栋固定IMB登记点落在光缆<strong>内部</strong>（其中内部顶点重合{report['g58_old_imb_polyline_interior_contacts']['vertex_count']}栋）；当前结果：{html.escape(current_contacts)}。这与“外部光缆端点接触”是不同指标：旧方案外部端点接触为{old_endpoints}栋，不能用该数替代旧内部锚点问题。端点统计仍单列在指标表。登记点保持源图坐标；二维接触既不重新分配归属，也不代表入口许可已确认。</p>
<h2>源图异常与字段证据</h2>{table(['源PBO','原容量','原服务户数','问题'], anomaly_rows)}
<p>有效地址从源IMB的道路名、可用门牌号及补充信息结合显式premise_pbo关系推导；源NUMERO_VOIE=0时只保留道路名，不填“0号”，道路名已含Avenue时不再重复TYPE_VOIE。此类地址标记RULE_INFERRED，源图产品／属性迁移与设计推导逐字段分列。CODE_VOIE出现在工作簿规则页，与实际源IMB字段定义的一致性需复核；本表按当前交付schema列缺失，不据此认定源图漏采，也不增造道路编码或用NA制造完成状态。</p>
<details><summary>各方案严格未知字段统计（NULL＋NA/NR等，非正式核验NULL口径）</summary><div class="scroll">{table(header, missing_rows)}</div></details>
<details><summary>逐字段证据等级数量（完整证据仍保留在各design-records.json）</summary><div class="scroll">{table(['证据basis', *[LABELS[m] for m in MODES]], basis_rows)}</div></details>
<details><summary>源工作簿6.4／6.5／7.1／7.2原始单元格证据</summary>{table(['工作表','行','单元格内容'], workbook_rows)}</details>
<div class="notice">交付仍为研究草案：工程几何、关系和容量核验的通过范围以各verification.json为准；不能将局部PASS写成八层全部官方规则通过。井型、混合敷设层级交叉、实际安装条件、楼内许可、道路开挖和未知属性继续按源证据及复核清单处理。100点方案保留服务位置也不自动等于现场许可已确认。</div>
<h2>可检查文件</h2><p>{' · '.join(links)}</p><p><a href="{quote('指标对比.csv')}">完整指标CSV</a> · <a href="{quote('指标对比.json')}">指标、证据、输入哈希JSON</a></p>
<p class="muted">地图使用原VRT仿射定位及原始影像像素，展示坐标EPSG:3857；量算EPSG:32629。报告生成时间：{html.escape(report['generated_utc'])}。源文件及四套正式输入均只读。</p></body></html>'''
    (root / 'goal-comparison.html').write_text(text, encoding='utf-8')


def main(root, *, source_root=None, imagery=None, old_root=None):
    """Build reports only when all four finalized inputs and imagery exist."""
    root = Path(root).resolve()
    source_root = Path(source_root).resolve() if source_root else root.parent / 'g58_full_service_20261102'
    old_root = Path(old_root).resolve() if old_root else source_root
    imagery = Path(imagery).resolve() if imagery else root.parent / 'g29_plan_corridor_revision_20261026' / 'PLAN-A-reviewed'
    input_paths = [source_root / 'source-audit/original-records.json', source_root / 'source-audit/workbook-cells.json',
        old_root / 'final/COST/design-records.json', source_root / 'source-audit/manual-building-audit.json']
    for group, mode in GROUPS.values():
        input_paths += [root / group / mode / 'design-records.json', root / group / mode / 'verification.json']
    missing = [str(p) for p in input_paths + [imagery / 'source_imagery.vrt', imagery / 'source_imagery.jpg'] if not p.is_file()]
    if missing:
        raise FileNotFoundError('Final report inputs are not ready; no report was written:\n' + '\n'.join(missing))
    original = read(input_paths[0])
    manual, alias_conflicts = canonical_manual(original)
    packages = {'MANUAL': manual}
    verification = {}
    for key, (group, mode) in GROUPS.items():
        packages[key] = read(root / group / mode / 'design-records.json')
        verification[key] = read(root / group / mode / 'verification.json')
    stats = {key: metrics(package, manual=key == 'MANUAL') for key, package in packages.items()}
    gap_reconciliation = {}
    for key, saved in verification.items():
        formal = saved['mandatory_missing_count']
        if formal != stats[key]['mandatory_missing_count']:
            raise ValueError('REPORT_SAVED_VERIFICATION_REQUIRED_COUNT_MISMATCH:' + key)
        gap_reconciliation[key] = dict(formal_verification_null_count=formal,
            recomputed_null_count=stats[key]['mandatory_missing_count'],
            non_null_placeholder_count=stats[key]['placeholder_required_count'],
            strict_unknown_count=stats[key]['strict_missing_required_count'],
            formal_value_preserved=True,
            placeholder_by_field=stats[key]['attribute_quality']['placeholder_required_by_field'])
    if (stats['MANUAL']['households'], stats['MANUAL']['buildings'], stats['MANUAL']['layer_counts']['SITE']) != (1018, 51, 3):
        raise ValueError('REPORT_FIXED_SOURCE_SCOPE_CHANGED')
    source_sites = {r['properties']['CODE']: r for r in manual['layers']['SITE']}
    source_imb = {r['properties']['CODE']: r for r in manual['layers']['IMB']}
    source_buildings = read(source_root / 'source-audit/manual-building-audit.json')
    single_pbo_buildings = []
    for building in source_buildings['buildings']:
        if building['pbo_count'] != 1:
            continue
        imb = source_imb[building['imb_code']]['properties']
        single_pbo_buildings.append(dict(imb_code=building['imb_code'], source_pbo_code=building['pbo_codes'][0],
            demand=building['demand'], capacity=building['pbo_ports'], storeys=imb['NB_ETAGE'], vertical_column=imb['COL_MONTANTE']))
    if any(r['properties']['NB_ETAGE'] != 4 or r['properties']['COL_MONTANTE'] != 'OUI' for r in source_imb.values()):
        raise ValueError('REPORT_FOUR_STOREY_SOURCE_PATTERN_CHANGED')
    for key, package in packages.items():
        if key == 'MANUAL':
            continue
        expected = 55 if key.startswith('PRIMARY') else 100
        if stats[key]['pbo_count'] != expected or stats[key]['households'] != 1018 or stats[key]['buildings'] != 51:
            raise ValueError('REPORT_CANDIDATE_LABEL_OR_DEMAND_MISMATCH:' + key)
        if set(source_sites) != {r['properties']['CODE'] for r in package['layers']['SITE']} or any(
                shape(r['geometry']).distance(shape(source_sites[r['properties']['CODE']]['geometry'])) > 1e-9 for r in package['layers']['SITE']):
            raise ValueError('REPORT_FIXED_SOURCE_SITE_CHANGED:' + key)
        if set(source_imb) != {r['properties']['CODE'] for r in package['layers']['IMB']} or any(
                shape(r['geometry']).distance(shape(source_imb[r['properties']['CODE']]['geometry'])) > 1e-9 for r in package['layers']['IMB']):
            raise ValueError('REPORT_FIXED_SOURCE_IMB_CHANGED:' + key)
    old = read(old_root / 'final/COST/design-records.json')
    old_contacts = endpoint_contacts(old)
    old_polyline_contacts = polyline_contacts(old)
    g59_path = root.parent / 'g59_imb_terminal_review_20261102' / '四模板与当前方案调查.json'
    g59_reference = None
    if g59_path.is_file():
        g59 = read(g59_path)
        prior_count = g59['current_candidates']['COST']['cable_interior_imbs']
        if prior_count != old_polyline_contacts['count']:
            raise ValueError('REPORT_G59_INTERIOR_REPLAY_MISMATCH')
        g59_reference = dict(path=str(g59_path), sha256=sha(g59_path), cost_interior_imb_count=prior_count,
            replay_matches=True)
    anomalies = []
    for r in manual['layers']['BOITE']:
        p = r['properties']
        if p['TYPE'] == 'PBO' and int(p.get('NB_LOGEMENT') or 0) > int(p['CAPACITE']):
            candidate_fix = {}
            for key, package in packages.items():
                if key == 'MANUAL':
                    continue
                index = {r['properties']['CODE']: r['properties'] for r in package['layers']['BOITE']}
                candidate_fix[key] = [dict(pbo_code=rel['pbo_code'], capacity=index[rel['pbo_code']]['CAPACITE'],
                    allocated_units=rel['allocated_units']) for rel in package['relationships']['premise_pbo']
                    if rel.get('source_pbo_code') == p['CODE'] or p['CODE'] in rel.get('source_pbo_codes', ())]
            anomalies.append(dict(code=p['CODE'], capacity=p['CAPACITE'], allocated_units=p['NB_LOGEMENT'],
                issue='SOURCE_WORKBOOK_7_1_CAPACITY_SHORTFALL', candidate_mapped_fixes=candidate_fix))
    report = dict(version='1', generated_utc=datetime.now(timezone.utc).isoformat(),
        labels=LABELS, mode_order=list(MODES), metrics=stats, formal_verifications=verification,
        source_alias_conflicts=alias_conflicts, manual_capacity_anomalies=anomalies,
        source_single_pbo_buildings=single_pbo_buildings,
        workbook_rule_evidence=workbook_evidence(read(source_root / 'source-audit/workbook-cells.json')),
        g58_old_imb_endpoint_contacts=old_contacts, g58_old_imb_polyline_interior_contacts=old_polyline_contacts,
        g59_interior_contact_reference=g59_reference, required_gap_reconciliation=gap_reconciliation,
        fixed_source_scope=dict(sites=3, buildings=51, households=1018),
        conditional_55_point_access_not_confirmed=True, source_100_point_alternative_included=True,
        official_full_acceptance_claimed=False, global_optimum_claimed=False,
        pricing=dict(civil_per_unique_plan_m=340., technical_points=POINT_PRICES, pbo=PBO_PRICES,
            bpe_144_or_smaller=650., larger_bpe_scaled_per_144=True, pm_specs=PM_SPECS,
            cable_per_plan_m=CABLE_PRICES, contingency=0.1, vertical_height_unknown=True),
        qgis_links={key: qgis_link(root, *GROUPS[key]) for key in GROUPS},
        input_sha256={str(path): sha(path) for path in input_paths})
    image, extent, imagery_meta = imagery_inputs(imagery)
    report['imagery'] = imagery_meta
    features = {key: projected_rows(package, MAP_CRS) for key, package in packages.items()}
    pms = sorted(r['properties']['CODE'] for r in manual['layers']['SITE'] if r['properties']['TYPE'] == 'PM')
    colors = {pm: ['#25dce5', '#ffce50', '#6fe3a3'][i % 3] for i, pm in enumerate(pms)}
    _font()
    render_three_panel(root / '线路对比.png', ('MANUAL', 'PRIMARY_COST', 'PRIMARY_LENGTH'), stats, features,
        image, extent, colors, '完整人工基线与55点条件服务方案')
    render_three_panel(root / '保留原服务点线路对比.png', ('MANUAL', 'SOURCE_COST', 'SOURCE_LENGTH'), stats, features,
        image, extent, colors, '完整人工基线与100原服务位置替代方案')
    render_anchor_pair(root / '0028入楼锚点修复对比.png', projected_rows(old, MAP_CRS), features['PRIMARY_COST'], image, extent, colors)
    rows = report_rows(stats)
    with (root / '指标对比.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['指标', *[LABELS[m] for m in MODES]])
        writer.writerows(rows)
    dump(root / '指标对比.json', report)
    write_html(root, stats, rows, report)
    result = dict(status='REPORT_GENERATED', root=str(root), outputs=['goal-comparison.html', '指标对比.csv', '指标对比.json',
        '线路对比.png', '保留原服务点线路对比.png', '0028入楼锚点修复对比.png'],
        costs={key: stats[key]['total_mad_with_10percent'] for key in MODES},
        old_imb_contacts=old_polyline_contacts['count'],
        new_imb_contacts={key: stats[key]['imb_polyline_interior_contacts']['count'] for key in GROUPS},
        old_exterior_endpoint_contacts=old_contacts['count'], required_gap_reconciliation=gap_reconciliation)
    print(json.dumps(result, ensure_ascii=True), flush=True)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path, help='G60_goal_20261102 delivery root')
    parser.add_argument('--source-root', type=Path, help='G58 source audit root; defaults to sibling G58')
    parser.add_argument('--old-root', type=Path, help='G58 old-route evidence root; defaults to source root')
    parser.add_argument('--imagery', type=Path, help='G29 PLAN-A-reviewed VRT/JPEG folder')
    args = parser.parse_args()
    main(args.root, source_root=args.source_root, imagery=args.imagery, old_root=args.old_root)
