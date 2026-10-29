"""Source-bound coordinate references refine a declared grid, never a guessed CRS."""
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re

from pyproj import CRS, Transformer
from shapely.affinity import affine_transform


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _identity(value):
    return re.sub(r'\s+', '', str(value or '')).upper()


def load_bound_references(input_path, source_sha256):
    """Only an adjacent manifest may introduce companion drawings; verify bytes."""
    source = Path(input_path).resolve()
    path = source.parent / 'coordinate_reference_index.json'
    report = dict(anchors=[], references=[], rejected=[], index_path=str(path))
    if not path.is_file():
        return report
    try:
        data = json.loads(path.read_text(encoding='utf8'))
        if data.get('schema') != 'fiberweave-coordinate-reference-index-1':
            raise ValueError('UNKNOWN_REFERENCE_INDEX_SCHEMA')
        targets = [r for r in data['drawings'] if r['source_sha256'] == source_sha256]
        if len(targets) != 1 or digest(source) != source_sha256:
            raise ValueError('TARGET_SOURCE_BINDING_MISMATCH')
        target = targets[0]
        for row in data['drawings']:
            if row['project_group'] != target['project_group'] or not row.get('anchors'):
                continue
            # Both original bytes and the actual extraction document are bound.
            for key, hashkey in [('source_path', 'source_sha256'), ('dxf_path', 'dxf_sha256')]:
                candidate = (source.parent / row[key]).resolve()
                if not candidate.is_relative_to(source.parent) or digest(candidate) != row[hashkey]:
                    raise ValueError('COMPANION_SOURCE_BINDING_MISMATCH')
            report['references'].append({k: row[k] for k in ('source_path', 'source_sha256', 'dxf_path', 'dxf_sha256')})
            for anchor in row['anchors']:
                if anchor.get('source_sha256') != row['source_sha256']:
                    raise ValueError('ANCHOR_SOURCE_BINDING_MISMATCH')
                report['anchors'].append(anchor)
        report['index_sha256'] = digest(path)
    except (ValueError, KeyError, OSError, TypeError) as exc:
        report.update(anchors=[], references=[], rejected=[str(exc)])
    return report


def refine_declared_grid(features, matrix, source_epsg, anchors, *,
                         max_shift_m=250.0, max_residual_m=10.0, min_span_m=100.0):
    """Translation only; unmatched IDs are excluded explicitly, never matched nearby.

    Source degree annotations without a declared datum are provisionally interpreted
    as WGS84 for comparison, and cannot establish absolute accuracy or approval.
    """
    report = dict(status='INSUFFICIENT_SOURCE_REFERENCES', applied=False, matches=[],
                  rejected=[], nominal_matrix=list(matrix), matrix=list(matrix),
                  authority='SOURCE_GEOGRAPHIC_REFERENCE', absolute_accuracy_verified=False,
                  engineering_approval=False, independent_check_count=0,
                  reference_crs_assumption='EPSG:4326_UNVERIFIED_WHEN_UNDECLARED')
    if not source_epsg:
        report['status'] = 'DECLARED_PROJECTED_CRS_REQUIRED'
        return report
    crs = CRS.from_user_input(source_epsg)
    if not crs.is_projected:
        report['status'] = 'DECLARED_PROJECTED_CRS_REQUIRED'
        return report
    unit = crs.axis_info[0].unit_conversion_factor
    transform = Transformer.from_crs(4326, crs, always_xy=True)
    lookup = defaultdict(list)
    for item in features:
        if str(item.standard_code) != '4104011' or item.geometry is None or item.geometry.geom_type != 'Point':
            continue
        props = item.fixed_props or {}
        for key in {_identity(props.get(k)) for k in ('CODE', 'ORIGINAL_ID', 'SOURCE_POLE_LABEL')} - {''}:
            lookup[key].append(item)
    seen = {}
    for anchor in anchors:
        key = _identity(anchor['identifier'])
        coordinates = (anchor['longitude'], anchor['latitude'])
        if key in seen:
            if seen[key] != coordinates:
                report['status'] = 'CONFLICTING_SOURCE_REFERENCES'
                return report
            continue
        seen[key] = coordinates
        matches, rule = lookup.get(key, []), 'EXACT_SOURCE_IDENTIFIER'
        if not matches and key.startswith('EXT.'):
            matches, rule = lookup.get(key[4:], []), 'SOURCE_EXT_STATUS_PREFIX_ALIAS'
        matches = list({id(x): x for x in matches}.values())
        if len(matches) != 1:
            report['rejected'].append(dict(identifier=anchor['identifier'], reason='NO_UNIQUE_PHYSICAL_ASSET', candidates=len(matches)))
            continue
        item = matches[0]
        point = affine_transform(item.geometry, matrix)
        tx, ty = transform.transform(*coordinates)
        if not all(math.isfinite(v) for v in (tx, ty, point.x, point.y)):
            report['status'] = 'INVALID_REFERENCE_COORDINATES'
            return report
        report['matches'].append(dict(identifier=anchor['identifier'], asset_handle=item.handle,
            asset_code=item.fixed_props.get('CODE'), match_rule=rule,
            native_asset_point=[item.geometry.x, item.geometry.y], nominal_point=[point.x, point.y],
            reference_point=[tx, ty], longitude=coordinates[0], latitude=coordinates[1],
            delta=[tx-point.x, ty-point.y], source_sha256=anchor.get('source_sha256'),
            occurrences=anchor.get('occurrences', [])))
    rows = report['matches']
    if len(rows) < 2:
        return report
    if len({r['asset_handle'] for r in rows}) != len(rows):
        report['status'] = 'DUPLICATE_PHYSICAL_ASSET_REFERENCE'
        return report
    span = max(math.dist(a['nominal_point'], b['nominal_point']) * unit for a in rows for b in rows)
    dx, dy = (sum(r['delta'][i] for r in rows)/len(rows) for i in (0, 1))
    residuals = [math.hypot(r['delta'][0]-dx, r['delta'][1]-dy)*unit for r in rows]
    report.update(reference_span_m=span, translation_projected=[dx, dy], shift_m=math.hypot(dx,dy)*unit,
                  fit_rmse_m=math.sqrt(sum(r*r for r in residuals)/len(rows)), fit_max_residual_m=max(residuals))
    for row, residual in zip(rows, residuals):
        row['fit_residual_m'] = residual
    if span < min_span_m or report['shift_m'] > max_shift_m or max(residuals) > max_residual_m:
        report['status'] = 'SOURCE_REFERENCE_CONSISTENCY_FAILED'
        return report
    report['matrix'] = [*matrix[:4], matrix[4]+dx, matrix[5]+dy]
    report.update(applied=True, status='SOURCE_DERIVED_REVIEW_REQUIRED')
    return report
