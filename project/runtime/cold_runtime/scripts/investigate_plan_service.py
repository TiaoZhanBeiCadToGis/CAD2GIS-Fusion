"""Read-only source/workbook investigation; outputs a new evidence bundle."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

WORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORK))
import geopandas as gpd
from openpyxl import load_workbook
from shapely.geometry import mapping
from cad2gis.design.full_service_plan import audit_building_groups, capacity_check


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')


def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def investigate(repo, output, workbook):
    output.mkdir(parents=True, exist_ok=False)
    profile_path = repo/'project/data/output/local_confidential/plugin_demo_analysis/g48_manual_site_field_convergence_20261031/final-records-04/source-field-profile.json'
    profile = json.loads(profile_path.read_text(encoding='utf8'))
    pins = dict(profile['source_pins'])
    assert all(sha(p) == s for p, s in pins.items()), 'ORIGINAL_SOURCE_CHANGED'
    folder = Path(next(p for p in pins if p.replace('\\', '/').endswith('/IMB.shp'))).parent
    source = {}; crs = None
    def clean(value):
        if value is None or isinstance(value, float) and math.isnan(value): return None
        if hasattr(value, 'item'): return value.item()
        return value
    for layer in ['SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO']:
        frame = gpd.read_file(folder/(layer+'.shp')); crs = frame.crs.to_string()
        source[layer] = [dict({k: clean(v) for k, v in r.items() if k not in ['geometry', 'fid']},
            geometry=mapping(r.geometry)) for _, r in frame.iterrows()]
    audit = audit_building_groups(source['IMB'], source['BOITE'], source['CABLE'])
    nodes = {r['CODE']: dict(kind=r['TYPE']) for r in source['SITE']}
    nodes.update({r['CODE']: dict(kind=r['TYPE'], capacity=int(r['CAPACITE']), units=int(r['NB_LOGEMEN'] or 0),
        reserved_fibres=int(r['NB_FIBRE_U'] or 0), pm=r['REF_PM']) for r in source['BOITE']})
    edges = [dict(code=r['CODE'], origin=r['ORIGINE'], end=r['EXTREMITE'], capacity=int(r['CAPACITE'])) for r in source['CABLE']]
    audit['original_capacity_replay'] = capacity_check(nodes, edges)
    boxes = {r['CODE']: r for r in source['BOITE']}; cables = {r['CODE']: r for r in source['CABLE']}
    audit['source_reference_issues'] = []
    for code, row in boxes.items():
        upstream = row['CABLE_AMON']
        if upstream not in cables or code not in [cables[upstream]['ORIGINE'], cables[upstream]['EXTREMITE']]:
            audit['source_reference_issues'].append(dict(boite=code, field='CABLE_AMONT', value=upstream,
                actual_endpoint_cables=[r['CODE'] for r in source['CABLE'] if code in [r['ORIGINE'], r['EXTREMITE']]]))
    wb = load_workbook(workbook, read_only=True, data_only=True)
    workbook_rows = {}
    for sheet in wb:
        workbook_rows[sheet.title] = [dict(row=number, cells={cell.coordinate: cell.value for cell in row if cell.value is not None})
            for number, row in enumerate(sheet.iter_rows(), 1) if any(cell.value is not None for cell in row)]
    pins[str(workbook)] = sha(workbook); pins[str(profile_path)] = sha(profile_path)
    dump(output/'original-records.json', dict(crs=crs, layers=source))
    dump(output/'manual-building-audit.json', audit)
    dump(output/'workbook-cells.json', workbook_rows)
    dump(output/'source-pins.json', pins)
    with (output/'逐栋IMB-PBO-光缆关联.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.writer(handle); writer.writerow(['IMB', '需求户数', '原始BPE_CODE', '引用方向', '所属全部PBO', 'PBO户数合计', 'PBO容量合计', '楼内光缆', '外部入缆'])
        for r in audit['buildings']:
            writer.writerow([r['imb_code'], r['demand'], r['anchor_pbo'], r['anchor_direction'], ';'.join(r['pbo_codes']),
                r['allocated_units'], r['pbo_ports'], ';'.join(r['riser_cables']), ';'.join(r['exterior_incoming_cables'])])
    assert all(sha(p) == s for p, s in pins.items()), 'INPUT_CHANGED_DURING_AUDIT'
    print(json.dumps(dict(status=audit['status'], buildings=len(audit['buildings']), households=audit['total_units'],
        anchor_roles=audit['anchor_roles'], capacity_7_1=audit['capacity_7_1_violations'],
        original_pm=audit['original_capacity_replay']['pm'], source_reference_issue_count=len(audit['source_reference_issues'])), ensure_ascii=True), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('--repo', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True); p.add_argument('--workbook', type=Path, required=True)
    a = p.parse_args(); investigate(a.repo, a.output, a.workbook)
