"""Source-bound affine review; fitting never silently relocates GIS assets."""
import csv
import math
from pathlib import Path
import numpy as np
from pyproj import CRS
from .delivery_workflow import save, write_workflow


def review_controls(rows, source_sha256, target_epsg, tolerance_m):
    if not math.isfinite(tolerance_m) or tolerance_m <= 0:
        raise ValueError('A positive engineering tolerance in metres is required')
    crs=CRS.from_user_input(target_epsg)
    if not crs.is_projected or not crs.axis_info:
        raise ValueError('Use a projected target CRS for metre residuals')
    unit=crs.axis_info[0].unit_conversion_factor
    controls=[];checks=[];seen_ids=set();seen_source=set();seen_target=set()
    for row in rows:
        if row['source_sha256'].strip().lower()!=source_sha256.lower():raise ValueError('Control belongs to another source')
        if not row['id'].strip() or row['id'] in seen_ids:raise ValueError('Point IDs must be unique')
        if row['role'] not in ('control','check'):raise ValueError('Point role must be control or check')
        values=[float(row[key]) for key in ('source_x','source_y','target_x','target_y')]
        if not all(map(math.isfinite,values)):raise ValueError('Point coordinates must be finite')
        a,b=tuple(values[:2]),tuple(values[2:])
        if a in seen_source or b in seen_target:raise ValueError('Control/check points must be independent, not reused coordinates')
        seen_ids.add(row['id']);seen_source.add(a);seen_target.add(b)
        (controls if row['role']=='control' else checks).append((row['id'],values))
    if len(controls)<3 or len(checks)<2:raise ValueError('Need at least 3 controls and 2 independent checks')
    source=np.array([v[:2] for _,v in controls]);target=np.array([v[2:] for _,v in controls])
    origin=source.mean(axis=0);design=np.column_stack((source-origin,np.ones(len(source))))
    if np.linalg.matrix_rank(design)!=3:raise ValueError('Control points are collinear')
    coefficients=np.linalg.lstsq(design,target,rcond=None)[0]
    if abs(np.linalg.det(coefficients[:2]))<1e-15:raise ValueError('Degenerate affine transformation')
    residuals=[]
    for role,points in [('control',controls),('check',checks)]:
        for identifier,values in points:
            prediction=np.r_[np.array(values[:2])-origin,1] @ coefficients
            delta=(prediction-np.array(values[2:]))*unit
            residuals.append(dict(id=identifier,role=role,dx_m=float(delta[0]),dy_m=float(delta[1]),error_m=float(np.linalg.norm(delta))))
    check_errors=[r['error_m'] for r in residuals if r['role']=='check']
    fit_errors=[r['error_m'] for r in residuals if r['role']=='control']
    return dict(schema_version='fiberweave-control-points-1',source_sha256=source_sha256.lower(),
                status='CHECKS_WITHIN_TOLERANCE_REVIEW_REQUIRED' if max(check_errors)<=tolerance_m else 'CHECKS_FAILED',
                target_crs=crs.to_string(),tolerance_m=tolerance_m,model='affine',source_origin=origin.tolist(),
                coefficients=coefficients.tolist(),control_rmse_m=float(np.sqrt(np.mean(np.square(fit_errors)))),
                check_rmse_m=float(np.sqrt(np.mean(np.square(check_errors)))),max_check_error_m=max(check_errors),
                residuals=residuals,engineering_approval=False,applied_to_delivery=False,
                note='Point provenance and spatial coverage require human review. This report does not transform delivered features.')


def review_delivery(directory, csv_path, target_epsg, tolerance_m):
    import json
    from .source_replay import load_bundle
    root=Path(directory);manifest=json.loads((root/'conversion_manifest.json').read_text(encoding='utf8'))
    source_hash=manifest['source']['sha256'].lower()
    load_bundle(root/'audit/source_evidence',source_hash)
    with Path(csv_path).open(encoding='utf-8-sig',newline='') as stream:rows=list(csv.DictReader(stream))
    report=review_controls(rows,source_hash,target_epsg,tolerance_m)
    from .source_replay import file_hash
    report['control_file_sha256']=file_hash(csv_path)
    save(root/'audit/source_evidence/calibration.json',report)
    manifest['workflow']=write_workflow(root,manifest)
    save(root/'conversion_manifest.json',manifest)
    return report
