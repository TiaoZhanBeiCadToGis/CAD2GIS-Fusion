"""Auditable 2-D control-point calibration. A fit is not a surveyed truth claim."""
from copy import deepcopy
import csv
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from pyproj import CRS
from shapely.geometry import MultiPoint, Point, mapping, shape
from shapely.ops import transform

SCHEMA = 'fiberweave-control-points-1'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False).encode()).hexdigest()


def read_points(path):
    """CSV columns: id,source_x,source_y,target_x,target_y,role,evidence."""
    path = Path(path)
    if path.suffix.lower() == '.json':
        value = json.loads(path.read_text(encoding='utf-8-sig'))
        return value['points'] if isinstance(value, dict) else value
    if path.suffix.lower() != '.csv':
        raise ValueError('Control points must be JSON or UTF-8 CSV')
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def fit_control_points(points, *, source_crs, target_crs, tolerance_m,
                       method='similarity', source_sha256=None):
    """Fit controls only; never silently use check points or remove outliers.

    Similarity: X=a*x-b*y+tx, Y=b*x+a*y+ty. Affine has six parameters.
    Coordinates are centred for numerical stability. At least two independent
    checks and three non-collinear controls are required for validation.
    """
    if method not in {'similarity', 'affine'}:
        raise ValueError('method must be similarity or affine')
    crs = CRS.from_user_input(target_crs)
    if not crs.is_projected or any(abs(a.unit_conversion_factor - 1) > 1e-12 for a in crs.axis_info[:2]):
        raise ValueError('Target CRS must use projected metres')
    if not source_crs:
        raise ValueError('An explicit source CRS or LOCAL coordinate frame is required')
    if source_crs != 'LOCAL':
        CRS.from_user_input(source_crs)
    tolerance = float(tolerance_m)
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError('A positive project tolerance in metres is required')
    result = dict(schema_version=SCHEMA, method=method, source_crs=str(source_crs),
                  target_crs=crs.to_string(), tolerance_m=tolerance,
                  source_sha256=source_sha256, status='PENDING_CONTROL_POINTS',
                  engineering_approval=False, points=[], parameters=None, warnings=[])
    parsed, identities, sources, targets = [], set(), set(), set()
    for raw in points:
        row = {k: str(raw.get(k, '')).strip() for k in ('id', 'role', 'evidence')}
        if not row['id'] or row['id'] in identities or row['role'] not in {'control', 'check'} or not row['evidence']:
            raise ValueError('Each point needs a unique id, control/check role and evidence reference')
        values = [float(raw[k]) for k in ('source_x', 'source_y', 'target_x', 'target_y')]
        if not all(math.isfinite(v) for v in values):
            raise ValueError('Control-point coordinates must be finite')
        src, dst = tuple(values[:2]), tuple(values[2:])
        if src in sources or dst in targets:
            raise ValueError('Duplicate source/target coordinates are not independent control/check points')
        identities.add(row['id']); sources.add(src); targets.add(dst)
        row.update(zip(('source_x', 'source_y', 'target_x', 'target_y'), values))
        parsed.append(row)
    parsed.sort(key=lambda p: p['id'])
    result['points'] = parsed
    result['input_sha256'] = digest(parsed)
    controls = [p for p in parsed if p['role'] == 'control']
    checks = [p for p in parsed if p['role'] == 'check']
    result.update(control_count=len(controls), check_count=len(checks))
    if not controls:
        result['report_sha256'] = digest(result)
        return result
    minimum = 2 if method == 'similarity' else 3
    if len(controls) < minimum:
        raise ValueError(f'{method} requires at least {minimum} controls')
    src = np.array([[p['source_x'], p['source_y']] for p in controls])
    dst = np.array([[p['target_x'], p['target_y']] for p in controls])
    origin, target_origin = src.mean(axis=0), dst.mean(axis=0)
    x, y = (src - origin).T
    scale = float(np.linalg.norm(src - origin) / math.sqrt(len(src)))
    if scale <= 1e-12:
        raise ValueError('Degenerate control-point distribution')
    x, y = x / scale, y / scale
    if method == 'similarity':
        matrix = np.array([[u, -v, 1, 0] for u, v in zip(x, y)] +
                          [[v, u, 0, 1] for u, v in zip(x, y)])
        vector = np.r_[(dst - target_origin)[:, 0], (dst - target_origin)[:, 1]]
        solution, _, rank, _ = np.linalg.lstsq(matrix, vector, rcond=None)
        a, b, tx, ty = solution
        linear = np.array([[a, -b], [b, a]]) / scale
        shift = target_origin + [tx, ty]
    else:
        matrix = np.c_[x, y, np.ones(len(x))]
        solution, _, rank, _ = np.linalg.lstsq(matrix, dst - target_origin, rcond=None)
        linear, shift = solution[:2].T / scale, target_origin + solution[2]
    condition = float(np.linalg.cond(matrix))
    if rank < matrix.shape[1] or not math.isfinite(condition) or condition > 1e8 or abs(np.linalg.det(linear)) < 1e-15:
        raise ValueError('Degenerate/ill-conditioned calibration; redistribute control points')
    result['parameters'] = dict(source_origin=origin.tolist(), target_origin=shift.tolist(), matrix=linear.tolist())
    hull = MultiPoint(src).convex_hull
    result['control_hull'] = mapping(hull)
    result['condition_number'] = condition
    for p in parsed:
        prediction = (np.array([p['source_x'], p['source_y']]) - origin) @ linear.T + shift
        dx, dy = prediction - [p['target_x'], p['target_y']]
        p.update(residual_x_m=float(dx), residual_y_m=float(dy), residual_m=float(math.hypot(dx, dy)),
                 inside_control_hull=hull.covers(Point(p['source_x'], p['source_y'])))
    for role in ('control', 'check'):
        errors = [p['residual_m'] for p in parsed if p['role'] == role]
        result[role + '_statistics'] = dict(count=len(errors), rmse_m=float(np.sqrt(np.mean(np.square(errors)))) if errors else None,
                                           max_m=max(errors) if errors else None)
    if len(controls) < 3 or hull.geom_type != 'Polygon' or hull.area <= 1e-12:
        result['warnings'].append('INSUFFICIENT_SPATIAL_DISTRIBUTION')
    if len(checks) < 2:
        result['warnings'].append('AT_LEAST_TWO_INDEPENDENT_CHECK_POINTS_REQUIRED')
    if any(p['role'] == 'check' and not p['inside_control_hull'] for p in parsed):
        result['warnings'].append('CHECK_POINTS_OUTSIDE_CONTROL_HULL')
    failed = any(p['residual_m'] > tolerance for p in parsed)
    result['status'] = 'FAILED_TOLERANCE' if failed else 'REVIEW_REQUIRED' if result['warnings'] else 'VALIDATED_AT_CHECK_POINTS'
    result['limitations'] = ['Check-point residuals do not establish accuracy outside their distribution.',
                            'No outlier was removed and no basemap alignment was treated as survey evidence.']
    result['report_sha256'] = digest(result)
    return result


def verify_report(report):
    payload = {k: v for k, v in report.items() if k != 'report_sha256'}
    if digest(payload) != report.get('report_sha256'):
        raise ValueError('Calibration report was modified; refit from the point table')


def calibrate_geometries(geometries, report):
    """All-or-nothing preview. Only bounded, independently checked fits apply."""
    verify_report(report)
    if report['status'] != 'VALIDATED_AT_CHECK_POINTS':
        raise ValueError('Calibration is not independently validated')
    hull = shape(report['control_hull'])
    params = report['parameters']; a = np.array(params['matrix'])
    origin, target = np.array(params['source_origin']), np.array(params['target_origin'])
    def convert(x, y, z=None):
        xx, yy = np.asarray(x) - origin[0], np.asarray(y) - origin[1]
        X, Y = a[0, 0]*xx+a[0, 1]*yy+target[0], a[1, 0]*xx+a[1, 1]*yy+target[1]
        if not np.all(np.isfinite(X)) or not np.all(np.isfinite(Y)):
            raise ValueError('Nonfinite calibrated coordinates')
        return (X, Y) if z is None else (X, Y, z)
    output = []
    for raw in geometries:
        geom = shape(raw) if isinstance(raw, dict) else raw
        if geom.is_empty or not geom.is_valid or not hull.covers(geom):
            raise ValueError('Invalid geometry or extrapolation outside control hull; add controls')
        output.append(transform(convert, geom))
    return output
