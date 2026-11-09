"""Seal the already solved G60 research delivery; never run a solver or pytest."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import shutil

WORK = Path(__file__).resolve().parents[1]
REPO = WORK.parents[2]
BASE = REPO / 'project/data/output/local_confidential/plugin_demo_analysis'
ROOT = BASE / 'g60_goal_20261102'


def read(p):
    return json.loads(p.read_text(encoding='utf-8'))


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def dump(p, d):
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding='utf-8')


def main():
    report = read(ROOT / '指标对比.json')
    review = read(ROOT / 'independent-review-01/final-replay.json')
    tests = read(ROOT / 'final-focused-tests.json')
    assert review['status'] == 'PASS' and tests['exit_code'] == 0
    assert tests['per_test_timeout_seconds'] == 25 and tests['run_timeout_seconds'] == 120
    assert report['g58_old_imb_polyline_interior_contacts']['count'] == 48
    source_pins = read(BASE / 'g48_manual_site_field_convergence_20261031/final-records-04/source-field-profile.json')['source_pins']
    pins = dict(source_pins)
    pins.update(report['input_sha256'])
    old_manifest = read(BASE / 'g58_full_service_20261102/final-delivery-manifest.json')
    old_output_pins = {k: v for k, v in old_manifest['pins'].items()
                       if Path(k).is_relative_to(BASE / 'g58_full_service_20261102')}
    pins.update(old_output_pins)
    for path, expected in pins.items():
        assert sha(Path(path)) == expected, 'INPUT_OR_OLD_OUTPUT_CHANGED:' + path
    scenarios = {}
    for key, (family, mode) in {
        'PRIMARY_COST': ('final', 'COST'), 'PRIMARY_LENGTH': ('final', 'LENGTH'),
        'SOURCE_COST': ('source-preserving', 'COST'), 'SOURCE_LENGTH': ('source-preserving', 'LENGTH'),
    }.items():
        folder = ROOT / family / mode
        p = read(folder / 'design-records.json')
        v = read(folder / 'verification.json')
        n = read(folder / 'QGIS/native-verification.json')
        assert v['status'] == n['status'] == 'PASS'
        assert v['households'] == 1018 and v['buildings'] == 51
        assert len(n['business_layers']) == 8 and n['moved_folder_reopen']
        assert n['project_crs'] == p['crs'] == p['project_crs'] == 'EPSG:4326'
        assert sum(len(d['gpkg']['fields']) for d in n['checks'].values()) == 141
        assert report['metrics'][key]['imb_polyline_interior_contacts']['count'] == 0
        entry = next(r for r in review['packages'] if r['package'] == family + '/' + mode)
        assert sha(folder / 'design-records.json') == entry['sha256']
        assert not entry['errors'] and not entry['warnings']
        qgz = list((folder / 'QGIS').glob('*.qgz'))
        assert len(qgz) == 1
        scenarios[key] = dict(package=str(folder), qgis_project=str(qgz[0]),
            verification=v, native=n, independent_check_count=len(entry['checks']),
            conditional_whole_building_riser_assumption=(family == 'final'))
    snapshot = ROOT / 'code-snapshot'
    if snapshot.exists():
        raise FileExistsError('Preserve existing code snapshot; choose a new version')
    tracked = list((WORK / 'cad2gis/design').glob('*.py'))
    tracked += list((WORK / 'scripts').glob('*goal*.py'))
    tracked += [WORK / 'scripts/qgis_eight_layer_design.py', WORK / 'scripts/investigate_plan_service.py']
    tracked += [WORK / node.split('::')[0] for node in tests['nodes']]
    tracked += [WORK / 'tests/test_report_goal_delivery.py']
    for src in sorted(set(tracked)):
        dst = snapshot / src.relative_to(WORK)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    completion = dict(status='COMPLETED_RESEARCH_COMPARISON_WITH_DISCLOSED_FIELD_GAPS',
        scope='Plan six-issue goal; not a claim of completing other templates or country projects',
        completed_utc=datetime.now(timezone.utc).isoformat(),
        completed_issues=[
            '48 old forced IMB interior anchors removed; fixed source IMB and SITE preserved',
            'Compatible source properties migrated with field-level provenance and capacity-aware product selection',
            'Private terminal, shared distribution and own-building riser/drop roles separated',
            'Full 51-building/1018-household demand, PM allocation, PBO capacity and optional BPE topology jointly searched',
            'COST monetary objective and strictly price-free LENGTH objective independently generated and selected',
            'Routes regularized, supports based on facilities rather than every bend, CH-only 8m review/5m priority completed',
        ],
        source_file_pins_checked=len(source_pins), retained_g58_output_pins_checked=len(old_output_pins),
        source_and_old_output_pin_checks='PASS', all_old_artifacts_preserved=True,
        manual_baseline='All 141 PTECH, 118 BOITE, 120 CABLE and 193 INF retained in baseline',
        scenarios=scenarios, focused_tests=tests, full_test_suite_run=False,
        independent_review='independent-review-01/final-review.md',
        outputs=['goal-comparison.html', '指标对比.csv', '指标对比.json', '线路对比.png',
                 '保留原服务点线路对比.png', '0028入楼锚点修复对比.png'],
        limitations=[
            '55-PBO models require confirmation of whole-building service via the proposed riser configuration; 100-source-position alternatives are delivered',
            'Required NULL counts 481/563/645/727 and NA/NR placeholders 8/12/8/12 remain disclosed; not official full acceptance',
            'Research prices applied equally to original manual and candidates; 24-port PBO price is an explicit 2x12-port approximation',
            'Only available 2D geometry is measured; unknown vertical height is not fabricated',
            'New wall mounting, building entry, inferred roof ownership, excavation permission and exact chamber/housing products need engineering confirmation',
            'Finite bounded candidate search and local pair review; no global optimum claimed',
        ], official_acceptance=False, global_optimum_claimed=False)
    dump(ROOT / 'goal-completion-evidence.json', completion)
    files = {}
    for path in sorted(ROOT.rglob('*')):
        if path.is_file() and path.name != 'final-delivery-manifest.json' and '__pycache__' not in path.parts:
            files[str(path.relative_to(ROOT))] = dict(bytes=path.stat().st_size, sha256=sha(path))
    dump(ROOT / 'final-delivery-manifest.json', dict(status='SEALED', created_utc=datetime.now(timezone.utc).isoformat(),
        files=files, source_and_retained_old_output_pins=pins, no_full_suite=True,
        official_acceptance=False, global_optimum_claimed=False))
    print(json.dumps(dict(status='SEALED', files=len(files), original_files_checked=len(source_pins),
        old_output_files_checked=len(old_output_pins), scenarios=4), ensure_ascii=True))


if __name__ == '__main__':
    main()
