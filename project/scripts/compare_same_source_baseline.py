"""Read-only comparison of the published Mola Hutabohu baseline and FiberWeave.

Requires the original DWG hash to match both manifests. Archived outputs are
comparison evidence, not human ground truth or a rerun of the current Mola code.
Embedded GeoPackages are deserialized in memory; no archive member is extracted.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sqlite3
import statistics
import zipfile

from pyproj import Transformer
from shapely import from_wkb

LAYERS = ('SITE', 'BOITE', 'PTECH', 'IMB', 'CABLE', 'INFRASTRUCTURE', 'ZPM', 'ZNRO')


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def geometry(blob):
    if blob[:2] != b'GP':
        raise ValueError('Expected GeoPackage geometry')
    envelope = (blob[3] >> 1) & 7
    sizes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
    return from_wkb(blob[8 + sizes[envelope]:])


def rows(db, table):
    # Table names are a fixed program constant, never interpolated user input.
    return [dict(row) for row in db.execute(f'SELECT * FROM "{table}"')]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mola-root', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--delivery', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    source, delivery = args.source.resolve(), args.delivery.resolve()
    baseline = args.mola_root.resolve() / 'baselines/hutabohu'
    profile_path = baseline / 'config/source_profile.json'
    profile = json.loads(profile_path.read_text('utf-8'))
    manifest_path = delivery / 'conversion_manifest.json'
    manifest = json.loads(manifest_path.read_text('utf-8'))
    source_hash = sha(source)
    if not source_hash == profile['source_binding']['source_sha256'].lower() == manifest['source']['sha256'].lower():
        raise ValueError('Source identity mismatch: same-source comparison refused')
    gpkg = next((delivery / 'gpkg').glob('*.gpkg'))
    archive_path = baseline / 'delivery/view-with-source-SVG.qgz'
    protected = {p: sha(p) for p in (source, gpkg, manifest_path, archive_path, profile_path)}
    with zipfile.ZipFile(archive_path) as archive:
        members = [n for n in archive.namelist() if n.endswith('delivery.gpkg')]
        if len(members) != 1:
            raise ValueError('Expected exactly one embedded delivery GeoPackage')
        payload = archive.read(members[0])
    upstream = sqlite3.connect(':memory:')
    upstream.deserialize(payload)
    upstream.execute('PRAGMA query_only=ON')
    ours = sqlite3.connect(gpkg.as_uri() + '?mode=ro', uri=True)
    for db in (upstream, ours):
        db.row_factory = sqlite3.Row
    by_layer = {}
    transformer = Transformer.from_crs(manifest['crs']['target_epsg'], 3857, always_xy=True)
    for table in LAYERS:
        a, b = rows(ours, table), rows(upstream, table)
        a_keys = [str(row.get('SOURCE_HANDLE') or row['HANDLE']) for row in a]
        b_keys = [str(row['source_handle']) for row in b]
        intersection = set(a_keys) & set(b_keys)
        record = dict(fiberweave_count=len(a), mola_archived_count=len(b),
                      fiberweave_unique_handles=len(set(a_keys)), mola_unique_handles=len(set(b_keys)),
                      common_source_handles=len(intersection),
                      field_counts=dict(fiberweave=len(a[0]) if a else 0, mola=len(b[0]) if b else 0),
                      source_layers=dict(
                          fiberweave=dict(Counter(str(row.get('SOURCE_LAYER') or 'DERIVED_OR_UNSPECIFIED') for row in a)),
                          mola=dict(Counter(str(row.get('source_layer') or 'DERIVED_OR_UNSPECIFIED') for row in b))))
        if table in ('SITE', 'BOITE', 'PTECH') and len(set(a_keys)) == len(a) and len(set(b_keys)) == len(b):
            aa, bb = dict(zip(a_keys, a)), dict(zip(b_keys, b))
            offsets = []
            for key in sorted(intersection):
                pa, pb = geometry(aa[key]['geom']), geometry(bb[key]['geom'])
                if pa.geom_type == pb.geom_type == 'Point':
                    x, y = transformer.transform(pa.x, pa.y, errcheck=True)
                    offsets.append((pb.x - x, pb.y - y))
            if offsets:
                record['point_coordinate_difference_3857'] = dict(
                    pair_count=len(offsets), median_dx_m=statistics.median(x for x, _ in offsets),
                    median_dy_m=statistics.median(y for _, y in offsets),
                    max_distance_m=max((x*x+y*y)**.5 for x, y in offsets),
                    meaning='delivery-to-delivery difference, not absolute accuracy')
        if table == 'CABLE':
            handles = {h for row in a for h in json.loads(row.get('SOURCE_CABLE_HANDLES') or '[]')}
            record['fiberweave_cable_source_handles'] = len(handles)
            record['shared_cable_source_handles'] = len(handles & set(b_keys))
            record['fiberweave_assembly_rules'] = dict(Counter(row['ASSEMBLY_RULE_ID'] for row in a))
            record['mola_measurement_states'] = dict(Counter(row['measurement_state'] for row in b))
            record['count_interpretation'] = 'device-to-device business cables versus materialized CAD segments'
        if table == 'IMB':
            record['nonempty_bpe_code'] = dict(fiberweave=sum(bool(r['BPE_CODE']) for r in a),
                                             mola=sum(bool(r['BPE_CODE']) for r in b))
        by_layer[table] = record
    ours.close()
    upstream.close()
    if any(sha(path) != digest for path, digest in protected.items()):
        raise ValueError('Inputs changed during comparison')
    report = dict(schema_version=1, source_sha256=source_hash, inputs_unchanged=True,
                  source_profile_review=profile['review'],
                  upstream_archive_sha256=protected[archive_path],
                  upstream_embedded_gpkg_sha256=hashlib.sha256(payload).hexdigest(),
                  fiberweave_manifest_sha256=protected[manifest_path],
                  fiberweave_gpkg_sha256=protected[gpkg], by_layer=by_layer,
                  limitations=['Published historical baseline, not regenerated current upstream code.',
                               'No human ground truth: counts and coordinate differences are not accuracy scores.',
                               'Different service-zone semantics must be reconciled before judging omissions.',
                               'Software licensing does not establish ownership of embedded drawings or datasets.'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps(dict(source_sha256=source_hash, by_layer=by_layer), ensure_ascii=False))


if __name__ == '__main__':
    main()
