"""Keep roof-size evidence separate from observed ground positioning.

Building segmentation masks and old avoidance envelopes are not roof outlines.
This module makes review references only: it never edits prepared surfaces,
infers height, grows a face to fixed points, or applies a global scale/offset.
"""
from copy import deepcopy
import math
import re
from shapely.geometry import shape,mapping,Point
from shapely.affinity import rotate,translate


def _evidence_refs_valid(observation):
    refs=observation.get('source_refs',[])
    return bool(refs) and all(ref.get('path') and re.fullmatch(r'[a-fA-F0-9]{64}',ref.get('sha256','')) for ref in refs)


def dimension_metrics(geometry,axis_degrees=None):
    """Oriented spans are measurements only; the rectangle never replaces a face."""
    if geometry.geom_type!='Polygon' or geometry.is_empty or not geometry.is_valid:
        raise ValueError('ONE_VALID_ROOF_POLYGON_REQUIRED')
    if axis_degrees is None:
        rectangle=list(geometry.minimum_rotated_rectangle.exterior.coords)
        a,b=max(zip(rectangle,rectangle[1:]),key=lambda pair:math.dist(*pair))
        axis_degrees=math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))%180
    local=rotate(geometry,-axis_degrees,origin=geometry.centroid)
    xmin,ymin,xmax,ymax=local.bounds
    return dict(axis_degrees=axis_degrees,along_span_m=xmax-xmin,across_span_m=ymax-ymin,
        long_span_m=max(xmax-xmin,ymax-ymin),short_span_m=min(xmax-xmin,ymax-ymin),
        area_m2=geometry.area,perimeter_m=geometry.length,holes=len(geometry.interiors),vertices=len(geometry.exterior.coords))


def _rigid_ground_position(roof,observation):
    if not observation or observation.get('evidence_kind')!='VISIBLE_GROUND_CONTACT_BASELINE' or not _evidence_refs_valid(observation):
        return None,None,'VISIBLE_GROUND_POSITION_REQUIRED'
    if observation.get('anchor_evidence_kind')!='VISIBLE_CORRESPONDING_FACADE_CORNER' or not all(observation.get(k) for k in ('roof_edge_geometry','roof_anchor_geometry','ground_anchor_geometry')):
        return None,None,'CORRESPONDING_VISIBLE_GROUND_CORNER_REQUIRED'
    baseline=shape(observation['geometry']);edge=shape(observation['roof_edge_geometry'])
    ra=shape(observation['roof_anchor_geometry']);ga=shape(observation['ground_anchor_geometry'])
    if baseline.geom_type!='LineString' or edge.geom_type!='LineString' or len(baseline.coords)!=2 or len(edge.coords)!=2 or min(baseline.length,edge.length)<.1:
        return None,None,'ONE_STRAIGHT_CORRESPONDING_FACADE_REQUIRED'
    if ra.geom_type!='Point' or ga.geom_type!='Point' or ra.distance(edge)>.001 or ga.distance(baseline)>.001 or edge.difference(roof.boundary).length>.001:
        return None,None,'ROOF_GROUND_CORRESPONDENCE_NOT_ON_OBSERVED_EDGES'
    a,b=edge.coords;c,d=baseline.coords
    angle=math.degrees(math.atan2(d[1]-c[1],d[0]-c[0])-math.atan2(b[1]-a[1],b[0]-a[0]))
    rotated=rotate(roof,angle,origin=ra);dx,dy=ga.x-ra.x,ga.y-ra.y
    candidate=translate(rotated,dx,dy)
    placement=dict(method='OBSERVED_CORRESPONDING_GROUND_CORNER_RIGID_PLACEMENT',rotation_degrees=angle,
        translation_xy_m=[dx,dy],uniform_scale=1,height_inferred_m=None,offset_guessed=False,
        source_refs=deepcopy(observation['source_refs']),roof_area_preserved=abs(candidate.area-roof.area)<1e-6,
        holes_preserved=len(candidate.interiors)==len(roof.interiors))
    return candidate,placement,None


def _multiview_ground_position(roof,observations,*,residual_review_tolerance_m=.6):
    """Intersect observed facade-normal constraints; no provider has priority."""
    if not observations:return None,None,'VISIBLE_GROUND_POSITION_REQUIRED'
    if len(observations)==1:return _rigid_ground_position(roof,observations[0])
    rows=[];providers=set();refs=[]
    for obs in observations:
        if obs.get('evidence_kind')!='VISIBLE_GROUND_CONTACT_BASELINE' or not _evidence_refs_valid(obs) or not obs.get('roof_edge_geometry'):
            return None,None,'VISIBLE_GROUND_CONTACT_AND_MATCHED_ROOF_EDGE_REQUIRED'
        baseline=shape(obs['geometry']);edge=shape(obs['roof_edge_geometry'])
        if baseline.geom_type!='LineString' or edge.geom_type!='LineString' or len(baseline.coords)!=2 or len(edge.coords)!=2 or min(baseline.length,edge.length)<.1 or edge.difference(roof.boundary).length>.001:
            return None,None,'MATCHED_STRAIGHT_ROOF_GROUND_EDGE_REVIEW_REQUIRED'
        a,b=baseline.coords;r,s=edge.coords
        ux,uy=(b[0]-a[0])/baseline.length,(b[1]-a[1])/baseline.length
        vx,vy=(s[0]-r[0])/edge.length,(s[1]-r[1])/edge.length
        if abs(ux*vy-uy*vx)>math.sin(math.radians(3)):
            return None,None,'MATCHED_ROOF_GROUND_DIRECTION_REVIEW_REQUIRED'
        nx,ny=-uy,ux;rp=edge.interpolate(.5,normalized=True);gp=baseline.interpolate(.5,normalized=True)
        offset=nx*(gp.x-rp.x)+ny*(gp.y-rp.y);rows.append((nx,ny,offset,baseline,edge))
        refs.extend(deepcopy(obs['source_refs']));providers.update(ref.get('provider','UNSPECIFIED_IMAGE') for ref in obs['source_refs'])
    aa=sum(x*x for x,y,b,_,_ in rows);ab=sum(x*y for x,y,b,_,_ in rows);bb=sum(y*y for x,y,b,_,_ in rows)
    ax=sum(x*b for x,y,b,_,_ in rows);by=sum(y*b for x,y,b,_,_ in rows);det=aa*bb-ab*ab
    placement=dict(method='MULTIVIEW_VISIBLE_GROUND_BASELINE_NORMAL_INTERSECTION',providers=sorted(providers),source_refs=refs,
        uniform_scale=1,rotation_degrees=0,height_inferred_m=None,offset_guessed=False,whole_scene_transform=False,
        original_image_coordinates_preserved=True,observation_count=len(rows),residual_review_tolerance_m=residual_review_tolerance_m,
        tolerance_role='RESEARCH_POLICY_NOT_MEASURED_IMAGE_ACCURACY')
    if det<=1e-8*max(1,aa*bb):
        nx,ny,_,_,_=rows[0];distance=sum((nx*x+ny*y)*b for x,y,b,_,_ in rows)/len(rows)
        placement.update(constraint_rank=1,translation_xy_m=None,constrained_normal=[nx,ny],constrained_offset_m=distance,unconstrained_tangent=[-ny,nx])
        return None,placement,'PARALLEL_GROUND_BASELINES_LEAVE_ONE_POSITION_DOF'
    dx,dy=(ax*bb-by*ab)/det,(by*aa-ax*ab)/det
    residual=max(abs(x*dx+y*dy-b) for x,y,b,_,_ in rows)
    candidate=translate(roof,dx,dy)
    alignment=max(abs(nx*(p[0]+dx-baseline.coords[0][0])+ny*(p[1]+dy-baseline.coords[0][1])) for nx,ny,_,baseline,edge in rows for p in edge.coords)
    placement.update(constraint_rank=2,translation_xy_m=[dx,dy],maximum_normal_residual_m=residual,maximum_edge_alignment_residual_m=alignment,
        roof_area_preserved=abs(candidate.area-roof.area)<1e-6,holes_preserved=len(candidate.interiors)==len(roof.interiors))
    if max(residual,alignment)>residual_review_tolerance_m:return None,placement,'CONFLICTING_MULTIVIEW_GROUND_BASELINES'
    return candidate,placement,None


def review_building_reference(current_geometry,*,roof_observation=None,ground_observation=None,ground_observations=None,fixed_imb=None,dimension_review_tolerance_m=.6):
    result=dict(status='PENDING_ROOF_SIZE_EVIDENCE',current_geometry_unchanged=True,roof_metrics=None,
        current_metrics=None,size_action='NO_SIZE_CHANGE_WITHOUT_INDEPENDENT_ROOF_EVIDENCE',
        roof_reference_geometry=None,ground_candidate_geometry=None,placement=None,pending=[],
        global_scale_applied=False,fixed_points_used_to_fit_size_or_position=False)
    accepted_roles={'ROOF_OUTLINE_SIZE_REFERENCE','MEASURED_CAD_ROOF_OUTLINE','ROOF_OUTLINE_SIZE_REFERENCE_RESEARCH'}
    accepted_kinds={'VISIBLE_ROOF_PLANE_CONTOUR','CAD_ROOF_POLYLINE','MULTISOURCE_VISUAL_ROOF_CONTOUR_REVIEW'}
    if not roof_observation or roof_observation.get('geometry_role') not in accepted_roles or roof_observation.get('evidence_kind') not in accepted_kinds or not _evidence_refs_valid(roof_observation):
        result['pending'].append('INDEPENDENT_ROOF_SIZE_OBSERVATION_REQUIRED');return result
    roof=shape(roof_observation['geometry']);metrics=dimension_metrics(roof)
    research=roof_observation['geometry_role']=='ROOF_OUTLINE_SIZE_REFERENCE_RESEARCH'
    if research and (roof_observation['evidence_kind']!='MULTISOURCE_VISUAL_ROOF_CONTOUR_REVIEW' or len(roof_observation['source_refs'])<2):
        result['pending'].append('MULTISOURCE_ROOF_CONTOUR_CROSSCHECK_REQUIRED');return result
    result.update(roof_evidence_level='CROSSCHECKED_RESEARCH_NOT_GROUND_TRUTH' if research else 'EXPLICIT_ROOF_SIZE_OBSERVATION',
        independent_ground_truth=roof_observation.get('independent_ground_truth',False),measured_uncertainty_m=roof_observation.get('uncertainty_m'),
        dimension_review_tolerance_m=dimension_review_tolerance_m,dimension_review_tolerance_role='CALLER_RESEARCH_POLICY_NOT_MEASURED_IMAGE_ACCURACY')
    current=dimension_metrics(current_geometry,metrics['axis_degrees']);result.update(roof_metrics=metrics,current_metrics=current,roof_reference_geometry=mapping(roof))
    too_long=current['along_span_m']>metrics['along_span_m']+2*dimension_review_tolerance_m
    too_wide=current['across_span_m']>metrics['across_span_m']+2*dimension_review_tolerance_m
    area_excess=current['area_m2']>metrics['area_m2']+dimension_review_tolerance_m*metrics['perimeter_m']
    size_matches=abs(current['along_span_m']-metrics['along_span_m'])<=2*dimension_review_tolerance_m and abs(current['across_span_m']-metrics['across_span_m'])<=2*dimension_review_tolerance_m and abs(current['area_m2']-metrics['area_m2'])<=dimension_review_tolerance_m*metrics['perimeter_m'] and current['holes']==metrics['holes']
    result['size_action']='REVIEW_REPLACE_SIZE_FROM_ROOF' if too_long or too_wide or area_excess else 'KEEP_CURRENT_SIZE' if size_matches else 'REVIEW_SHAPE_OR_DIMENSIONS_INDIVIDUALLY'
    # Convex area is a diagnostic only; it never replaces the roof polygon.
    roof_recess=roof.convex_hull.area-roof.area;current_recess=current_geometry.convex_hull.area-current_geometry.area
    result['shape_action']='REVIEW_RESTORE_ROOF_RECESS_FROM_REFERENCE' if roof_recess-current_recess>max(2*dimension_review_tolerance_m**2,.01*roof.area) else 'COMPARE_ROOF_CORNERS_WITH_REFERENCE'
    if current['holes']!=metrics['holes']:result['shape_action']='REVIEW_ROOF_COURTYARD_HOLES'
    if ground_observation is not None and ground_observations is not None:raise ValueError('ONE_GROUND_OBSERVATION_INPUT_FORM_REQUIRED')
    candidate,placement,reason=_multiview_ground_position(roof,ground_observations,residual_review_tolerance_m=dimension_review_tolerance_m) if ground_observations is not None else _rigid_ground_position(roof,ground_observation)
    result['placement']=placement
    if reason:result['pending'].append(reason)
    else:
        result.update(ground_candidate_geometry=mapping(candidate),placement=placement)
        if fixed_imb is not None and not candidate.covers(fixed_imb):result['pending'].append('FIXED_IMB_OUTSIDE_ROOF_SIZED_GROUND_PROPOSAL')
    result['status']='REFERENCE_PENDING_POSITION_OR_FIXED_FACT_REVIEW' if result['pending'] else 'RESEARCH_REFERENCE_REQUIRES_FRESH_SURFACE_ADMISSION'
    return result


def build_reference_inventory(surface,*,roof_observations=None,ground_observations=None,historical_roof_hypotheses=None,fixed_assets=(),source_refs=()):
    roof_observations=roof_observations or {};ground_observations=ground_observations or {};historical_roof_hypotheses=historical_roof_hypotheses or {}
    rows=[];references=[];ground_candidates=[];history_features=[]
    for feature in surface['layers']['buildings']:
        props=feature['properties'];owner=props['CODE'];current=shape(feature['geometry'])
        if current.geom_type=='MultiPolygon':current=max(current.geoms,key=lambda p:p.area)
        fixed=props.get('fixed_owner_reference',{}).get('analysis_geometry');imb=shape(fixed) if fixed else None
        ground=ground_observations.get(owner)
        ground_args={'ground_observations':ground} if isinstance(ground,list) else {'ground_observation':ground}
        row=review_building_reference(current,roof_observation=roof_observations.get(owner),fixed_imb=imb,**ground_args)
        row['owner']=owner;row['current_geometry']=deepcopy(feature['geometry'])
        hypothesis=historical_roof_hypotheses.get(owner,{})
        history=hypothesis.get('geometry',props.get('latest_roof_reference_geometry'))
        row['historical_visual_reference_geometry']=deepcopy(history);row['historical_reference_is_independent_roof_measurement']=False
        if history:
            old=shape(history);row['current_to_historical_area_ratio']=current.area/old.area if old.area else None
            row['historical_current_area_ratio']=row['current_to_historical_area_ratio']
            principal=max(old.geoms,key=lambda p:p.area) if old.geom_type=='MultiPolygon' else old
            metrics=dimension_metrics(principal);row['historical_visual_size_hypothesis']=metrics
            row['current_dimensions_in_historical_axes']=dimension_metrics(current,metrics['axis_degrees'])
            row['size_review_priority']='REVIEW_ENLARGEMENT_FIRST' if row['current_to_historical_area_ratio']>1.1 else 'PRESERVE_CURRENT_UNTIL_INDEPENDENT_SIZE_EVIDENCE'
            history_features.append(dict(type='Feature',geometry=deepcopy(history),properties=dict(CODE=owner,geometry_role='HISTORICAL_VISUAL_ROOF_SIZE_HYPOTHESIS_REQUIRES_IMAGE_REVIEW',not_ground_footprint=True,independent_roof_truth=False,source_refs=deepcopy(hypothesis.get('source_refs',source_refs)))))
        if row['roof_reference_geometry']:
            references.append(dict(type='Feature',geometry=row['roof_reference_geometry'],properties=dict(CODE=owner,geometry_role='ROOF_SIZE_REFERENCE_NOT_GROUND_FOOTPRINT',status=row['status'],evidence_level=row['roof_evidence_level'],independent_ground_truth=row['independent_ground_truth'],ground_position_known=False,measured_uncertainty_m=row['measured_uncertainty_m'],source_evidence_kind=roof_observations[owner]['evidence_kind'],human_reviewed=False,field_verified=False,source_refs=deepcopy(roof_observations[owner]['source_refs']))))
        if row['ground_candidate_geometry']:
            ground_candidates.append(dict(type='Feature',geometry=row['ground_candidate_geometry'],properties=dict(CODE=owner,geometry_role='ROOF_SIZED_GROUND_RESEARCH_PROPOSAL',status=row['status'],fresh_admission_required=True,source_refs=deepcopy(source_refs))))
        rows.append(row)
    collection=lambda features:dict(type='FeatureCollection',crs=dict(type='name',properties=dict(name=surface['crs'])),features=features)
    return dict(schema='cad2gis.plan_roof_ground_reference.v1',crs=surface['crs'],per_building=rows,
        roof_size_references=collection(references),ground_position_proposals=collection(ground_candidates),
        historical_size_hypotheses=collection(history_features),
        fixed_assets=deepcopy(fixed_assets),applied_building_changes=0,source_refs=deepcopy(source_refs),
        pending_buildings=[row['owner'] for row in rows if row['pending']],fresh_surface_admission_required=True,
        model_BUILDING_masks_used_as_roof_truth=False,global_scale_or_offset_applied=False)


def run_request(request):
    """Plan-only, read-only reference audit. Never writes admission or prepared data."""
    import json,hashlib,time
    from pathlib import Path
    started=time.perf_counter()
    if request.get('project_id','Plan').upper()!='PLAN':raise ValueError('PLAN_ONLY_ROOF_GROUND_REFERENCE_STAGE')
    source=Path(request['input_directory']).resolve();output=Path(request['output_directory']).resolve()
    if source==output or source in output.parents:raise ValueError('REFERENCE_AUDIT_MUST_NOT_OVERWRITE_SOURCE')
    read=lambda path:json.loads(path.read_text('utf-8-sig'))
    digests={}
    def digest(path):
        path=Path(path).resolve()
        if path not in digests:
            h=hashlib.sha256()
            with path.open('rb') as stream:
                for block in iter(lambda:stream.read(1048576),b''):h.update(block)
            digests[path]=h.hexdigest()
        return digests[path]
    surface_path=source/'design-surfaces.json';surface_bytes_hash=digest(surface_path);surface=read(surface_path)
    if surface['crs']!='EPSG:32629':raise ValueError('PLAN_REFERENCE_METRIC_CRS_REQUIRED')
    admission_path=source/'admission.json';admission=read(admission_path) if admission_path.exists() else {}
    references_path=Path(request['roof_references_file']).resolve();reference_document=read(references_path)
    roof_observations=reference_document.get('roof_observations',{})
    ground_document={};ground_observations={};ground_path=None
    if request.get('ground_observations_file'):
        ground_path=Path(request['ground_observations_file']).resolve();ground_document=read(ground_path)
        ground_observations=ground_document.get('ground_observations',{})
    history={};history_path=None
    if request.get('historical_roof_file'):
        history_path=Path(request['historical_roof_file']).resolve();history_document=read(history_path)
        history={row['imb_code']:dict(geometry=row['geometry'],geometry_role='HISTORICAL_VISUAL_ROOF_HYPOTHESIS',source_refs=[dict(path=str(history_path),sha256=digest(history_path),provider='HISTORICAL_VISUAL_ROOF_PRIOR_NOT_TRUTH')]) for row in history_document.get('building_faces',[])}
    for observation in [*roof_observations.values(),*[item for value in ground_observations.values() for item in (value if isinstance(value,list) else [value])]]:
        for ref in observation.get('source_refs',[]):
            if not Path(ref['path']).is_file() or digest(ref['path'])!=ref.get('sha256'):raise ValueError('REFERENCE_SOURCE_BYTES_DO_NOT_MATCH:'+ref['path'])
    bound=[surface_path,references_path]+([admission_path] if admission_path.exists() else [])+([ground_path] if ground_path else [])+([history_path] if history_path else [])
    refs=[dict(path=str(path),sha256=digest(path),provider='PLAN_REFERENCE_AUDIT_INPUT') for path in bound]
    inventory=build_reference_inventory(surface,roof_observations=roof_observations,ground_observations=ground_observations,historical_roof_hypotheses=history,fixed_assets=admission.get('fixed_assets',[]),source_refs=refs)
    output.mkdir(parents=True,exist_ok=True)
    def write(name,value):
        path=output/name;temporary=path.with_suffix(path.suffix+'.tmp');temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf8');temporary.replace(path)
    audit=dict(schema='cad2gis.plan_roof_ground_reference_audit.v1',project_id='Plan',
        status='PENDING_ROOF_OR_GROUND_REFERENCE' if inventory['pending_buildings'] else 'REQUIRES_FRESH_SURFACE_ADMISSION',
        can_enter_solver=False,building_count=len(inventory['per_building']),roof_size_reference_count=len(inventory['roof_size_references']['features']),
        ground_position_candidate_count=len(inventory['ground_position_proposals']['features']),pending_buildings=inventory['pending_buildings'],
        per_building_actions=[dict(owner=row['owner'],status=row['status'],size_action=row['size_action'],shape_action=row.get('shape_action'),pending=row['pending']) for row in inventory['per_building']],
        current_building_geometry_changed=False,fixed_assets_changed=False,source_admission_status=admission.get('status'),
        source_prepared_modified=False,admission_generated=False,ground_observation_provider_priority=None,
        source_input_sha256={str(path):digest(path) for path in bound},
        pinned_observation_source_sha256={str(path):value for path,value in digests.items() if path not in bound},
        module_sha256=digest(Path(__file__)),source_refs=refs,elapsed_seconds=time.perf_counter()-started)
    # No existing admission/proof is copied or upgraded; all output is reference data.
    write('roof-ground-reference-inventory.json',inventory)
    write('roof-size-research-references.geojson',inventory['roof_size_references'])
    write('ground-position-proposals.geojson',inventory['ground_position_proposals'])
    write('historical-roof-size-hypotheses.geojson',inventory['historical_size_hypotheses'])
    write('roof-references-source.json',reference_document)
    if ground_path:write('ground-observations-source.json',ground_document)
    write('roof-ground-reference-audit.json',audit)
    if hashlib.sha256(surface_path.read_bytes()).hexdigest()!=surface_bytes_hash:raise ValueError('SOURCE_PREPARED_CHANGED_DURING_REFERENCE_AUDIT')
    return audit


def main(argv=None):
    import sys,json
    from pathlib import Path
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf8')
    arguments=sys.argv[1:] if argv is None else argv
    if len(arguments)!=1:raise ValueError('USAGE: plan_roof_ground_reference.py request.json')
    request_path=Path(arguments[0]).resolve();request=json.loads(request_path.read_text('utf-8-sig'))
    for key in ('input_directory','output_directory','roof_references_file','ground_observations_file','historical_roof_file'):
        if request.get(key):request[key]=str((request_path.parent/request[key]).resolve())
    audit=run_request(request)
    print(json.dumps({key:audit[key] for key in ('status','can_enter_solver','building_count','roof_size_reference_count','ground_position_candidate_count','elapsed_seconds')},ensure_ascii=False),flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
