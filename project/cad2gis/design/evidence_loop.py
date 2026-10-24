"""Shared source explanation, review and reversible design-scenario proposals."""
from collections import Counter
from copy import deepcopy
import hashlib
import json

import geopandas as gpd
from pyproj import CRS, Transformer
from shapely.geometry import shape, mapping
from shapely.ops import transform

from .live_network import fingerprint
from ..source_replay import load_bundle, source_handles


def review_service_zones(snapshot):
    """Run the SAME TOP-004 evaluator on current work, using UUID identities."""
    from ..review.models import ReviewDataset
    from ..review.catalog import load_rule_catalog
    from ..review.engine import _top_004
    layers = {}
    for role in ('IMB', 'BOITE', 'SITE', 'ZPM'):
        rows = [dict(r['properties'], HANDLE=r['id'], geometry=shape(r['geometry']) if r.get('geometry') else None)
                for r in snapshot['objects'] if r['role'] == role]
        layers[role] = gpd.GeoDataFrame(rows or {'geometry': []}, geometry='geometry', crs=snapshot['crs'])
    fp = fingerprint(snapshot)
    dataset = ReviewDataset('', 'CURRENT_WORKING', 'eight_layer', fp, fp, '', {}, layers,
                            {k: len(v) for k,v in layers.items()}, {k: str(v.crs) for k,v in layers.items()})
    catalog = load_rule_catalog(); spec = next(r for r in catalog.rules if r.rule_id == 'TOP-004')
    result = _top_004(dataset, catalog, spec)
    return dict(rule_id='TOP-004', rule_version=catalog.rule_version, status=result.status.value,
                input_fingerprint=fp, evaluated_count=result.evaluated_count,
                applicable_count=result.applicable_count, missing_evidence=list(result.missing_evidence),
                findings=[r.to_record() for r in result.findings])


def augment_assurance(snapshot, assurance):
    """Keep the current design report and conversion-zone check in one gate."""
    review = review_service_zones(snapshot)
    by_id = {r['id']: r for r in snapshot['objects']}
    for finding in review['findings']:
        ids = [ref.split(':',1)[1] for ref in finding['feature_refs']]
        primary = ids[0] if ids else ''
        row = by_id.get(primary, {})
        assurance['findings'].append(dict(id=finding['finding_id'], rule_id='TOP-004',
            issue_code='OUTSIDE_SERVICE_ZONE' if finding['status']=='FAIL' else 'UNVERIFIABLE_SERVICE_ZONE',
            severity='BLOCKER' if finding['status']=='FAIL' else 'REVIEW',
            object_id=primary, related_object_ids=ids, role=row.get('role',''), code=row.get('code',''),
            detail=finding['summary'], recommendation=finding['remediation'], geometry=row.get('geometry'),
            evidence=finding['evidence'], actual=finding['actual']))
    assurance['checks'].append(dict(id='TOP-004', title='服务对象位于证据关联的服务区域',
        status='FAIL' if review['status']=='FAIL' else 'UNASSESSED' if review['status']=='UNVERIFIABLE' else 'PASS',
        severity='BLOCKER', scope='Current IMB/BOITE/SITE/ZPM',
        basis='Same TOP-004 evaluator as conversion review; missing evidence remains unverifiable.',
        findings=len(review['findings']), evaluated_count=review['evaluated_count'],
        missing_evidence=review['missing_evidence']))
    assurance['service_zone_review'] = review


def explain_service_zone(snapshot, object_id, bundle, source_sha256):
    index = load_bundle(bundle, source_sha256)
    review = review_service_zones(snapshot)
    by_id = {r['id']:r for r in snapshot['objects']}
    row = by_id.get(object_id)
    if not row or row['role'] != 'IMB':
        raise ValueError('Select an existing IMB UUID')
    findings = [f for f in review['findings'] if 'IMB:'+object_id in f['feature_refs']]
    result = dict(kind='SERVICE_ZONE_EXPLANATION', object_id=object_id,
        input_fingerprint=fingerprint(snapshot), source_sha256=source_sha256,
        dxf_sha256=index['dxf_sha256'], findings=findings, diagnosis='NO_CURRENT_TOP004_FINDING',
        engineering_approval=False, editable_suggestion=False, observations=[], options=[])
    if not findings:
        result['design_revisions'] = [dict(object_id=r['id'],role=r['role'],evidence=r['properties']['fw_revision_evidence'])
            for r in snapshot['objects'] if r['role'] in ('ZPM','ZNRO') and r['properties'].get('fw_revision_evidence')]
        if result['design_revisions']:
            result['observations'].append('Current design has no TOP-004 finding. Source conflict and calibration provenance remain in design_revisions; this is not engineering approval.')
        return result
    props = row['properties']; metric = CRS.from_user_input(snapshot['crs'])
    if not metric.is_projected or abs(metric.axis_info[0].unit_conversion_factor-1)>1e-12:
        raise ValueError('Explanation requires a projected metre snapshot')
    if not index.get('source_crs'):
        result.update(diagnosis='SOURCE_CRS_UNKNOWN', options=['补充原图坐标系依据']); return result
    projection = Transformer.from_crs(index['source_crs'],metric,always_xy=True)
    def source(handle):
        matches=[r for r in index['records'] if r['handle']==str(handle).upper() and r['layout']=='Model' and not r['insert_chain']]
        if len(matches)!=1 or not matches[0].get('geometry'):
            return None
        geometry=transform(projection.transform,shape(matches[0]['geometry']))
        return geometry if geometry.is_valid and not geometry.is_empty else None
    point = shape(row['geometry'])
    original = source(props.get('SOURCE_HANDLE') or props.get('HANDLE'))
    area = source(props.get('SERVICE_AREA_SOURCE_HANDLE'))
    area_records=[r for r in index['records'] if r['handle']==props.get('SERVICE_AREA_SOURCE_HANDLE') and r['layout']=='Model' and not r['insert_chain']]
    if len(area_records)==1:
        result['service_area_closure'] = dict(closed_flag=area_records[0].get('closed_flag'),
            first_last_coincident=area_records[0].get('first_last_coincident'),
            valid_polygon=bool(area is not None and area.geom_type in ('Polygon','MultiPolygon') and area.is_valid))
    zones = [by_id[ref.split(':',1)[1]] for f in findings for ref in f['feature_refs']
             if ref.startswith('ZPM:') and ref.split(':',1)[1] in by_id]
    if len(zones)!=1:
        result.update(diagnosis='SERVICE_RELATION_UNRESOLVED', options=['先核验唯一 FAT、SITE 和 ZPM 引用，禁止按最近距离改归属。']); return result
    zone = zones[0]; boundary_handle=zone['properties'].get('SOURCE_HANDLE')
    boundary=source(boundary_handle)
    zone_geometry=shape(zone['geometry'])
    result.update(zone_id=zone['id'], source_point_handle=props.get('SOURCE_HANDLE'),
        service_area_handle=props.get('SERVICE_AREA_SOURCE_HANDLE'), source_boundary_handle=boundary_handle,
        source_handles=sorted(set(source_handles(props)+source_handles(zone['properties']))),
        source_point_offset_m=point.distance(original) if original is not None else None,
        outside_current_zone_m=zone_geometry.distance(point),
        outside_source_boundary_m=boundary.distance(point) if boundary is not None else None,
        source_area_covers_point=area.covers(point) if area is not None else None,
        source_boundary_covers_point=boundary.covers(point) if boundary is not None else None,
        metric_method=metric.to_string()+' planar metres')
    if original is None or area is None or boundary is None:
        result['diagnosis']='SOURCE_EVIDENCE_INCOMPLETE'
    elif point.distance(original) > .01:
        result['diagnosis']='WORKING_GEOMETRY_DIFFERS_FROM_SOURCE'
    elif area.covers(original) and not boundary.covers(original):
        result['diagnosis']='SOURCE_SERVICE_AREA_OUTSIDE_CLUSTER'
        result['editable_suggestion']=True
    elif boundary.covers(original) and not zone_geometry.covers(original):
        result['diagnosis']='DERIVED_SERVICE_PARTITION_CONFLICT'
    else:
        result['diagnosis']='SOURCE_RELATION_CONFLICT'
    result['options']=[dict(id='KEEP_AND_SURVEY', action='保留原图及当前问题，补测用户入口、服务区边界及业务归属。', modifies=False),
        dict(id='BOUNDARY_SCENARIO', action='仅在原图 FAT 小区与大边界矛盾时，预览将该 FAT 小区纳入 ZPM/ZNRO 的独立设计场景；保留原图，需人工批准。',
             modifies=True, available=result['editable_suggestion'], engineering_confirmation_required=True)]
    return result


def boundary_proposal(snapshot, object_id, bundle, source_sha256):
    explanation=explain_service_zone(snapshot,object_id,bundle,source_sha256)
    if explanation['diagnosis']!='SOURCE_SERVICE_AREA_OUTSIDE_CLUSTER':
        raise ValueError('Boundary proposal requires a proven source service-area/cluster conflict')
    index=load_bundle(bundle,source_sha256); by_id={r['id']:r for r in snapshot['objects']}
    area_record=next(r for r in index['records'] if r['handle']==explanation['service_area_handle'] and r['layout']=='Model' and not r['insert_chain'])
    project=Transformer.from_crs(index['source_crs'],snapshot['crs'],always_xy=True)
    area=transform(project.transform,shape(area_record['geometry']))
    target=by_id[explanation['zone_id']]
    parents=[r for r in snapshot['objects'] if r['role']=='ZNRO' and
             r['properties'].get('SOURCE_HANDLE')==explanation['source_boundary_handle']]
    if len(parents)!=1:
        raise ValueError('No unique source-bound ZNRO parent; manual boundary design required')
    for zone in snapshot['objects']:
        if zone['role']=='ZPM' and zone['id']!=target['id'] and shape(zone['geometry']).intersection(area).area > .01:
            raise ValueError('FAT area overlaps another PM service tree; automatic candidate construction refused')
    changes, summaries={},{ }
    for row in (target,parents[0]):
        old=shape(row['geometry']); new=old.union(area)
        if not new.is_valid or new.geom_type not in ('Polygon','MultiPolygon'):
            raise ValueError('Boundary union is invalid')
        changes[row['id']]=mapping(new)
        summaries[row['id']]=dict(role=row['role'],code=row['code'],before_area_m2=old.area,
            after_area_m2=new.area,added_area_m2=new.area-old.area,before_geometry=row['geometry'],after_geometry=mapping(new))
    evidence=dict(status='DESIGN_HYPOTHESIS_REQUIRES_ENGINEERING_REVIEW',
        source_sha256=source_sha256,dxf_sha256=index['dxf_sha256'],
        source_handles=explanation['source_handles'],diagnosis=explanation['diagnosis'],
        reason='Extend the design boundary to the existing CAD FAT area; no surveyed boundary is asserted.')
    candidate=dict(id='BOUNDARY-'+hashlib.sha256(json.dumps([fingerprint(snapshot),object_id],sort_keys=True).encode()).hexdigest()[:20],
        updates={i:{'fw_status':'DRAFT','fw_revision_evidence':json.dumps(evidence,ensure_ascii=False)} for i in changes},
        geometry_updates=changes, additions=[], evidence=evidence, diff=summaries)
    return dict(kind='EVIDENCE_BOUNDARY_SCENARIO',rule_version='FW-EVIDENCE-LOOP-1',fingerprint=fingerprint(snapshot),
        candidates=[candidate],explanation=explanation,engineering_approval=False)
