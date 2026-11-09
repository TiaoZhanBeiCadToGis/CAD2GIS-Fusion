"""Persist human labels and reuse only an unchanged frozen spatial review."""
from hashlib import sha256
import json
import os
from pathlib import Path

from .review_workbench import evaluate_labels


def _fingerprint(manifest):
    # Model latency and suggestions do not change the evidence being reviewed.
    value = {key: manifest.get(key) for key in ("source_sha256", "samples", "sampling", "scope")}
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, path)


def _state(manifest, labels):
    evaluation = evaluate_labels(manifest, labels)
    valid = [r for r in labels['labels'] if r['verdict'] != 'unknown']
    result = {"schema_version": "spatial-signoff-v1", "fingerprint": _fingerprint(manifest),
              "labels": labels, "evaluation": evaluation,
              "reviewed": len(valid), "total": len(manifest['samples']),
              "open_errors": sum(r['verdict'] == 'incorrect' for r in valid),
              "duplicate_spatial_review_exempt": bool(manifest['samples']) and len(valid) == len(manifest['samples'])
                  and all(r['verdict'] == 'correct' for r in valid),
              "scope": "same_source_and_frozen_spatial_samples_only",
              "note": "相同源图与冻结样本复用人工结论；未判定、有误项和变更对象需复核。工程设计与安全规则仍须执行。"}
    return result


def save_spatial_review(job, labels, cache_root=None):
    job = Path(job)
    manifest = json.loads((job / 'audit/review_manifest.json').read_text(encoding='utf-8'))
    result = _state(manifest, labels)
    _atomic(job / 'audit/spatial_review_state.json', result)
    if cache_root is not None:
        _atomic(Path(cache_root) / (result['fingerprint'] + '.json'), result)
    return result


def load_spatial_review(job, cache_root=None):
    job = Path(job)
    manifest = json.loads((job / 'audit/review_manifest.json').read_text(encoding='utf-8'))
    fingerprint = _fingerprint(manifest)
    candidates = [job / 'audit/spatial_review_state.json']
    if cache_root is not None:
        candidates.append(Path(cache_root) / (fingerprint + '.json'))
    for path in candidates:
        if not path.is_file():
            continue
        record = json.loads(path.read_text(encoding='utf-8'))
        if record.get('fingerprint') == fingerprint:
            labels = {**record['labels'], 'manifest_sha256': manifest['manifest_sha256']}
            # Never let stale/corrupt persisted summaries authorize exemption.
            result = _state(manifest, labels)
            return {**result, 'reused': path != candidates[0]}
    return {'labels': None, 'reviewed': 0, 'total': len(manifest['samples']),
            'duplicate_spatial_review_exempt': False, 'reused': False}
