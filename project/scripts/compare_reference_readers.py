"""Reproducible local reader comparison and reference-data inventory.

No network, installs, imported training labels or edits to reference checkouts.
Run from FiberWeave's Python environment with --reference-root pointing to the
two separately cloned repositories. Each same-named package runs in isolation.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[2]
EXPECTED = {'runker54-cad2gis': 'da053a98fbd96e10639cd5def2ad87e39eda03af',
            'mola-maker-cad2gis': 'ddefc56531aed6516efad51cb950532d23502bba'}


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    reference = args.reference_root.resolve(strict=True)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    import ezdxf
    source = output / 'shared-synthetic.dxf'
    doc = ezdxf.new('R2010')
    doc.header['$INSUNITS'] = 6
    model = doc.modelspace()
    line = model.add_line((35594894, 3400000), (35594904, 3400000), dxfattribs={'layer': 'CABLE'})
    model.add_text('48FO source label', dxfattribs={'insert': (35594899, 3400002), 'layer': 'LABEL'})
    block = doc.blocks.new('BOX')
    block.add_circle((0, 0), 1)
    insert = model.add_blockref('BOX', (35594904, 3400000), dxfattribs={'layer': 'FAT'})
    insert.add_attrib('CODE', 'FAT-A')
    doc.layouts.new('Legend').add_text('LEGEND ONLY')
    doc.saveas(source)
    report = dict(scope='reader contracts and reference availability; NOT semantic accuracy, surveyed accuracy or production benchmark',
        fixture=dict(provenance='GENERATED_SYNTHETIC_QA', path=str(source), sha256=sha(source),
                     known_line_handle=line.dxf.handle, expected_line_length=10, unit='declared metre', ground_truth=False),
        repositories={}, readers={}, data=[])
    for name, expected in EXPECTED.items():
        checkout = reference / name
        actual = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=checkout, text=True).strip()
        if actual != expected:
            raise ValueError(f'{name}: expected {expected}, got {actual}; review provenance before updating this benchmark')
        report['repositories'][name] = dict(commit=actual,
            license='MIT' if name.startswith('runker') else 'Apache-2.0 original code; third-party exceptions',
            data_license='NOT_ESTABLISHED; local reference only; no redistribution or human-GT promotion')
        for path in sorted(checkout.rglob('*')):
            if '.git' in path.parts or not path.is_file() or path.suffix.lower() not in {'.dwg', '.dxf', '.qgz'}:
                continue
            entry = dict(repository=name, path=path.relative_to(checkout).as_posix(), bytes=path.stat().st_size,
                         sha256=sha(path), role='reference_fixture', human_ground_truth=False)
            if path.suffix.lower() == '.qgz':
                entry['embedded_geopackages'] = []
                with zipfile.ZipFile(path) as archive:
                    for member in archive.infolist():
                        if member.filename.lower().endswith('.gpkg') and member.file_size <= 200 * 1024**2:
                            database = archive.read(member)
                            with sqlite3.connect(':memory:') as conn:
                                conn.deserialize(database)
                                tables = conn.execute('SELECT table_name FROM gpkg_contents').fetchall()
                                counts = {table: conn.execute('SELECT COUNT(*) FROM "' + table.replace('"', '""') + '"').fetchone()[0]
                                          for (table,) in tables}
                            entry['embedded_geopackages'].append(dict(member=member.filename,
                                sha256=hashlib.sha256(database).hexdigest(), layer_counts=counts))
            report['data'].append(entry)
    common = "import json,sys; from pathlib import Path; from collections import Counter; source=Path(sys.argv[1]); target=Path(sys.argv[2]); known=sys.argv[3]\n"
    adapters = {
        'runker54': (reference / 'runker54-cad2gis', 'engine', common + """
import ezdxf, numpy as np
from cad2gis.extract import extract_entities
doc=ezdxf.readfile(source)
rows,unsupported=extract_entities(doc.modelspace(),{r.dxf.name:r.dxf.color for r in doc.layers})
line=next(r for r in rows if r.get('handle')==known)
coords=line['coords']; length=float(np.linalg.norm(np.diff(coords,axis=0),axis=1).sum())
result=dict(count=len(rows),counting_basis='exploded modelspace records',types=dict(Counter(r['etype'] for r in rows)),line_length=length,unsupported=dict(unsupported),texts=[r['text'] for r in rows if r.get('text')])
target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
"""),
        'mola-maker': (reference / 'mola-maker-cad2gis', 'src', common + """
import math
from cad2gis.reader.dxf import extract_dxf_records
rows=extract_dxf_records(source)
line=next(r for r in rows if r['handle']==known)
length=sum(math.dist(a,b) for a,b in zip(line['points'],line['points'][1:]))
result=dict(count=len(rows),counting_basis='immutable source inventory including layouts and block definitions',types=dict(Counter(r['dwg_type_name'] for r in rows)),line_length=length,diagnostics=rows.diagnostics,texts=[r['text'] for r in rows if r.get('text')])
target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf8')
"""),
        'fiberweave': (ROOT, 'project', common + """
from cad2gis.input_parser import parse_cad
from cad2gis.intake import inspect_drawing
stats={}; geometry,annotations=parse_cad(str(source),stats=stats)
line=next(r for r in geometry if r.handle==known)
inspection=inspect_drawing(source,cache_root=target.parent/'intake-cache')
result=dict(count=len(geometry)+len(annotations),counting_basis='parsed modelspace primitives and separate annotations',types=dict(Counter(r.entity_type for r in geometry+annotations)),line_length=line.geometry.length,texts=[r.text_content for r in annotations],source_audit=inspection['source_audit'],source_epsg=inspection['source_epsg'],coordinate_candidates=inspection['detection'])
target.write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf8')
""")}
    for name, (cwd, import_dir, code) in adapters.items():
        target = output / (name + '.json')
        env = {**os.environ, 'PYTHONPATH': str(cwd / import_dir), 'PYTHONUTF8': '1'}
        proc = subprocess.run([sys.executable, '-c', code, str(source), str(target), line.dxf.handle],
                              cwd=cwd, env=env, text=True, encoding='utf8', capture_output=True, timeout=120)
        (output / (name + '.log')).write_text(proc.stdout + proc.stderr, encoding='utf8')
        report['readers'][name] = dict(exit_code=proc.returncode, result_file=target.name)
        if proc.returncode == 0:
            result = json.loads(target.read_text('utf8'))
            report['readers'][name].update(result)
            report['readers'][name]['known_line_check'] = abs(result['line_length'] - 10) < 1e-8
    report['source_unchanged'] = sha(source) == report['fixture']['sha256']
    report['ok'] = report['source_unchanged'] and all(r.get('known_line_check') for r in report['readers'].values())
    (output / 'comparison.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(dict(ok=report['ok'], report=str(output / 'comparison.json'),
                         data_files=len(report['data']), readers={k: v['exit_code'] for k, v in report['readers'].items()})))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
