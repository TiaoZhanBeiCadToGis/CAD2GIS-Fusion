import hashlib
import json

from cad2gis.review_workbench import _json
from cad2gis.spatial_review_state import save_spatial_review, load_spatial_review


def manifest_at(job, *, x=0, model='a'):
    manifest = {'source_sha256': 'a' * 64, 'samples': [
        {'id': 'output:BOITE:1:0', 'stratum': 'BOITE', 'geometry': {'type': 'Point', 'coordinates': [x, 0]}}],
        'sampling': 'fixed', 'scope': 'spatial', 'model_assistance': model}
    manifest['manifest_sha256'] = hashlib.sha256(_json(manifest).encode()).hexdigest()
    (job / 'audit').mkdir(parents=True, exist_ok=True)
    (job / 'audit/review_manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    return manifest


def test_exact_spatial_review_reused_despite_model_change_and_invalidated_by_geometry(tmp_path):
    first, second, cache = tmp_path/'first', tmp_path/'second', tmp_path/'cache'
    m = manifest_at(first)
    labels = {'manifest_sha256': m['manifest_sha256'], 'reviewer': 'TEST_FIXTURE',
              'labels': [{'id': 'output:BOITE:1:0', 'verdict': 'correct', 'evidence': 'synthetic test point'}]}
    assert save_spatial_review(first, labels, cache)['duplicate_spatial_review_exempt']
    manifest_at(second, model='different inference')
    restored = load_spatial_review(second, cache)
    assert restored['reused'] and restored['duplicate_spatial_review_exempt']
    assert not (second/'audit/spatial_review_state.json').exists()  # GET remains read-only
    manifest_at(second, x=1)
    assert not load_spatial_review(second, cache)['duplicate_spatial_review_exempt']


def test_incorrect_and_unknown_verdicts_never_exempt_page(tmp_path):
    m = manifest_at(tmp_path)
    for verdict in ('incorrect', 'unknown'):
        labels = {'manifest_sha256': m['manifest_sha256'], 'reviewer': 'TEST_FIXTURE',
                  'labels': [{'id': 'output:BOITE:1:0', 'verdict': verdict, 'evidence': 'synthetic error'}]}
        assert not save_spatial_review(tmp_path, labels)['duplicate_spatial_review_exempt']
