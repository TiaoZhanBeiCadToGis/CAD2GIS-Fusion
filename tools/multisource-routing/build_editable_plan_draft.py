"""User-authorized editable Plan draft: roof size + explicitly approximate position.

This is not a solver or a fresh accepted surface. Fixed telecom facts are copied
unchanged. Research positioning may be imperfect; mechanical issues stay visible.
"""
from copy import deepcopy
import math,json,hashlib,re,sys,time
from pathlib import Path
from shapely.geometry import shape,mapping,Point,LineString
from shapely.ops import unary_union,split,transform
from shapely.affinity import translate
from pyproj import Transformer


def principal_polygon(geometry):
    parts=[geometry] if geometry.geom_type=='Polygon' else [g for g in geometry.geoms if g.geom_type=='Polygon']
    if not parts:raise ValueError('DRAFT_ROOF_POLYGON_REQUIRED')
    main=max(parts,key=lambda g:g.area)
    if not main.is_valid:raise ValueError('DRAFT_ROOF_PROXY_INVALID')
    return main,len(parts)-1


def partition_pair_draft(faces,owners,frontage_bearing_degrees):
    a,b=[faces[o] for o in owners];combined=a.union(b)
    if combined.geom_type!='Polygon':raise ValueError('DRAFT_PAIR_UNION_NOT_CONNECTED')
    x,y=(a.centroid.x+b.centroid.x)/2,(a.centroid.y+b.centroid.y)/2
    angle=math.radians(frontage_bearing_degrees);nx,ny=-math.sin(angle),math.cos(angle)
    cutter=LineString([(x-nx*1000,y-ny*1000),(x+nx*1000,y+ny*1000)])
    parts=[g for g in split(combined,cutter).geoms if g.area>1e-8]
    if len(parts)!=2:raise ValueError('DRAFT_PAIR_B_PARTITION_REVIEW_REQUIRED')
    assigned=[]
    for original in (a,b):
        matches=[g for g in parts if g.contains(original.representative_point())]
        if len(matches)!=1:raise ValueError('DRAFT_PAIR_OWNER_ANCHOR_REVIEW_REQUIRED')
        assigned.append(matches[0])
    if assigned[0] is assigned[1]:raise ValueError('DRAFT_PAIR_OWNER_ANCHOR_NOT_DISTINCT')
    output=dict(faces);output.update(dict(zip(owners,assigned)));common=assigned[0].boundary.intersection(assigned[1].boundary)
    if common.geom_type!='LineString':raise ValueError('DRAFT_PAIR_COMMON_BOUNDARY_NOT_ONE_LINE')
    return dict(faces=output,common_boundary=mapping(common),frontage_bearing_degrees=frontage_bearing_degrees,
        partition_position='ROOF_PROXY_OWNER_CENTROID_MIDPOINT_DRAFT',old_outer_joint_locked=False,
        pair_union_symmetric_difference_m2=combined.symmetric_difference(assigned[0].union(assigned[1])).area,
        survey_ground_position_known=False)


def build_draft_faces(surface,roof_references,history,*,source_refs=()):
    out=deepcopy(surface);prior={r['imb_code']:r for r in history['building_faces']};observed=roof_references.get('roof_observations',{})
    faces={};originals={};ledger=[];source_shapes={}
    for feature in out['layers']['buildings']:
        code=feature['properties']['CODE'];original=principal_polygon(shape(feature['geometry']))[0];originals[code]=original
        reference=observed.get(code);proxy=shape(reference['geometry'] if reference else prior[code]['geometry'])
        body,removed=principal_polygon(proxy);source_shapes[code]=body
        dx,dy=original.centroid.x-body.centroid.x,original.centroid.y-body.centroid.y
        faces[code]=translate(body,dx,dy)
        ledger.append(dict(owner=code,size_source='CROSSCHECKED_CLOSED_ROOF_RESEARCH' if reference else 'HISTORICAL_ROOF_ONLY_SIZE_PROXY_DRAFT_NOT_GT',
            positioning='LOCAL_CENTROID_ALIGNMENT_DRAFT',translation_xy_m=[dx,dy],position_is_approximate=True,height_inferred_m=None,
            fixed_points_used_for_fitting=False,old_area_m2=original.area,roof_proxy_area_m2=body.area,removed_detached_roof_parts=removed,
            roof_holes_preserved=True,source_refs=deepcopy(reference.get('source_refs',source_refs) if reference else source_refs)))
    # Preserve known within-group adjacency instead of introducing overlaps
    # by independently centering differently inflated old envelopes.
    for group,first,last in [('G1',1,17),('G2',18,32),('G3',33,51)]:
        members=[code for code in faces if re.fullmatch(r'JAD-MAR-BAT-\d{4}',code) and first<=int(code[-4:])<=last]
        if not members:continue
        reference=unary_union([source_shapes[code] for code in members]).centroid
        target=unary_union([originals[code] for code in members]).centroid
        dx,dy=target.x-reference.x,target.y-reference.y
        for code in members:faces[code]=translate(source_shapes[code],dx,dy)
        for row in ledger:
            if row['owner'] in members:row.update(positioning='COHERENT_GROUP_CENTROID_ALIGNMENT_DRAFT',group_id=group,translation_xy_m=[dx,dy],within_group_roof_relative_layout_preserved=True)
    pair_owners=['JAD-MAR-BAT-0008','JAD-MAR-BAT-0009'];pair=None
    if all(code in faces for code in pair_owners):
        pair=partition_pair_draft(faces,pair_owners,140.2440362867);faces=pair.pop('faces')
        for row in ledger:
            if row['owner'] in pair_owners:row.update(positioning='COHERENT_GROUP_POSITION_PLUS_B_NORMAL_PARTITION_DRAFT',B_partition_reassigns_ownership_area=True,old_A_position_not_locked=True)
    issues=dict(uncovered_imb=[],positive_owner_overlaps=[],owned_pbo_outside_face=[],pbo_in_foreign_face=[])
    codes=list(faces)
    for i,a in enumerate(codes):
        for b in codes[i+1:]:
            area=faces[a].intersection(faces[b]).area
            if area>1e-6:issues['positive_owner_overlaps'].append(dict(owners=[a,b],overlap_m2=area))
    for feature in out['layers']['buildings']:
        props=feature['properties'];code=props['CODE'];g=faces[code];feature['geometry']=mapping(g)
        props.update(geometry_role='CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE',review_status='ACCEPTED_RESEARCH',authorization='USER_ACCEPTED_RESEARCH_ASSUMPTION',
            ground_uncertainty='USER_AUTHORIZED_INACCURATE_EDITABLE_DRAFT_POSITION',reason='ROOF_SIZE_CONTROL_WITH_LOCAL_APPROXIMATE_POSITION_FOR_USER_CORRECTION',
            ground_wall_verified=False,human_reviewed=False,HUMAN_REVIEWED=False,field_verified=False,height_m=None,source_point_moved=False)
        props['editable_draft']=dict(user_authorized_inaccurate_draft=True,ground_position_approximate=True,not_ground_truth=True,roof_size_from_building_mask=False,requires_user_boundary_acceptance=True)
        props['latest_roof_reference_geometry']=mapping(source_shapes[code])
        reference=props.get('fixed_owner_reference',{}).get('analysis_geometry')
        if reference:
            imb=shape(reference)
            if not g.covers(imb):issues['uncovered_imb'].append(dict(owner=code,gap_m=g.distance(imb),geometry=deepcopy(reference),fixed_point_moved=False))
        for pbo in props.get('source_pbos',[]):
            point=shape(pbo['geometry'])
            if not g.covers(point):issues['owned_pbo_outside_face'].append(dict(owner=code,pbo=pbo.get('CODE'),gap_m=g.distance(point),geometry=deepcopy(pbo['geometry'])))
            for foreign,other in faces.items():
                if foreign!=code and other.contains(point):issues['pbo_in_foreign_face'].append(dict(owner=code,pbo=pbo.get('CODE'),foreign_owner=foreign,foreign_depth_m=point.distance(other.boundary),geometry=deepcopy(pbo['geometry'])))
        row=next(r for r in ledger if r['owner']==code);row.update(draft_area_m2=g.area,geometry_type=g.geom_type,vertices=len(g.exterior.coords),imb_covered=not any(i['owner']==code for i in issues['uncovered_imb']))
    candidates=[]
    for i,a in enumerate(codes):
        for b in codes[i+1:]:
            common=faces[a].boundary.intersection(faces[b].boundary)
            lines=[common] if common.geom_type=='LineString' else list(common.geoms) if common.geom_type=='MultiLineString' else []
            for j,line in enumerate(lines):
                if line.length<.3:continue
                groups={next((row.get('group_id') for row in ledger if row['owner']==code),None) for code in (a,b)}
                group=next(iter(groups)) if len(groups)==1 else None;identifier=f'DRAFT:{a}:{b}:{j}'
                candidates.append(dict(type='Feature',geometry=mapping(line),properties=dict(CODE=identifier,id=identifier,owners=[a,b],group_id=group,
                    geometry_role='DRAFT_SHARED_BOUNDARY_CANDIDATE_REQUIRES_USER_ACCEPTANCE',requires_fresh_portal_admission=True,
                    old_portal_proof_reused=False,maximum_external_entries_per_group=2,source_refs=deepcopy(source_refs))))
    out['layers']['shared_boundary_corridors']=[]
    out['layers']['shared_boundary_source_roofs']=[dict(type='Feature',geometry=mapping(faces[f['properties']['CODE']]),properties=dict(CODE=f['properties']['CODE'],geometry_role='DRAFT_OWNERSHIP_REFERENCE_REQUIRES_USER_ACCEPTANCE',requires_review=True,field_verified=False,source_refs=deepcopy(source_refs))) for f in out['layers']['buildings']]
    out['source_authorized_shared_boundary_registry']=dict(status='INVALIDATED_FOR_NEW_EDITABLE_DRAFT',fresh_portal_admission_required=True,old_proof_reused=False)
    out['surface_admission_status']='BLOCKED'
    out['editable_draft_review']=dict(status='EDITABLE_RESEARCH_DRAFT',user_authorized_inaccurate_position=True,building_mask_not_size_control=True,
        requires_user_boundary_acceptance=True,research_position_pending_can_be_accepted_by_user=True,hard_geometry_issues_not_waived=True,
        old_ground_baseline_pending_superseded_by_draft_authorization=True,mechanical_issues=issues,pair_B_partition=pair,fixed_source_points_moved=False)
    return dict(surface=out,ledger=ledger,issues=issues,faces=faces,pair_B_partition=pair,draft_shared_boundary_candidates=candidates)


def run_request(request):
    started=time.perf_counter()
    if request.get('project_id')!='Plan':raise ValueError('EDITABLE_ROOF_DRAFT_PLAN_ONLY')
    source=Path(request['input_directory']).resolve();output=Path(request['output_directory']).resolve()
    if source==output or source in output.parents:raise ValueError('NEW_EDITABLE_DRAFT_DIRECTORY_REQUIRED')
    read=lambda p:json.loads(Path(p).read_text('utf-8-sig'))
    digest=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
    surface_path=source/'design-surfaces.json';admission_path=source/'admission.json';roof_path=Path(request['roof_references_file']);history_path=Path(request['historical_roof_file']);osm_path=Path(request['osm_roads_file'])
    files=[surface_path,admission_path,roof_path,history_path,osm_path];pins={str(p):digest(p) for p in files};refs=[dict(path=str(p),sha256=pins[str(p)],provider='EDITABLE_PLAN_DRAFT_INPUT') for p in files]
    surface=read(surface_path);previous=read(admission_path);roof=read(roof_path);history=read(history_path)
    draft=build_draft_faces(surface,roof,history,source_refs=refs)
    osm=read(osm_path);crs=osm.get('crs','EPSG:4326');crs=crs.get('properties',{}).get('name') if isinstance(crs,dict) else crs;features=deepcopy(osm['features'])
    if crs!='EPSG:32629':
        project=Transformer.from_crs(crs,32629,always_xy=True).transform
        for f in features:f['geometry']=mapping(transform(project,shape(f['geometry'])))
    from three_class_surfaces import rebuild_three_class_surfaces,admit_three_class_result
    draft_admission=deepcopy(previous);draft_admission.update(status='DRAFT',blocking_reasons=[],pending=[])
    result=rebuild_three_class_surfaces(draft['surface'],draft_admission,features,config=request.get('road_config'),source_refs=refs,accepted_research_assumptions=True)
    result=admit_three_class_result(result,project_id='Plan')
    prepared=result['design_surfaces'];admission=result['admission'];mechanical=[]
    if draft['issues']['uncovered_imb']:mechanical.append('DRAFT_IMB_NOT_COVERED')
    if draft['issues']['positive_owner_overlaps']:mechanical.append('DRAFT_OWNER_OVERLAP')
    if draft['issues']['pbo_in_foreign_face']:mechanical.append('DRAFT_FIXED_PBO_FOREIGN_FACE_REVIEW')
    reasons=list(dict.fromkeys(admission.get('blocking_reasons',[])+mechanical+['DRAFT_REQUIRES_USER_BOUNDARY_ACCEPTANCE']))
    admission.update(status='BLOCKED',blocking_reasons=reasons,editable_draft_review=deepcopy(prepared['editable_draft_review']))
    prepared['surface_admission_status']='BLOCKED';admission['design_surfaces']=deepcopy(prepared)
    output.mkdir(parents=True,exist_ok=True)
    def write(name,value):(output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),'utf8')
    collection=lambda features:dict(type='FeatureCollection',crs=dict(type='name',properties=dict(name='EPSG:32629')),features=features)
    write('design-surfaces.json',prepared);write('admission.json',admission);write('record.json',result['admission_record'])
    write('three-class-review.json',result['report'])
    for key,value in result['class_layers'].items():write('three_class_'+key+'.geojson',collection(value))
    write('editable-building-faces.geojson',collection(prepared['layers']['buildings']))
    write('draft-shared-boundary-candidates.geojson',collection(draft['draft_shared_boundary_candidates']))
    issue_features=[]
    for category,rows in draft['issues'].items():
        for i,row in enumerate(rows):
            if row.get('geometry'):issue_features.append(dict(type='Feature',geometry=row['geometry'],properties=dict(CODE=f'{category}:{i}',issue_type=category,**{k:v for k,v in row.items() if k!='geometry'})))
    write('draft-mechanical-issues.geojson',collection(issue_features))
    receipt=dict(schema='cad2gis.editable_plan_roof_sized_draft.v1',status='EDITABLE_RESEARCH_DRAFT_NOT_SOLVED',building_count=len(prepared['layers']['buildings']),
        closed_crosschecked_roof_count=sum(r['size_source']=='CROSSCHECKED_CLOSED_ROOF_RESEARCH' for r in draft['ledger']),historical_roof_proxy_count=sum(r['size_source']!='CROSSCHECKED_CLOSED_ROOF_RESEARCH' for r in draft['ledger']),
        per_building=draft['ledger'],mechanical_issues=draft['issues'],pair_B_partition=draft['pair_B_partition'],
        draft_shared_boundary_candidate_count=len(draft['draft_shared_boundary_candidates']),
        superseded_old_research_pending=previous.get('blocking_reasons',[]),current_blocking_reasons=reasons,source_input_sha256=pins,
        fixed_assets_exact_equal=admission['fixed_assets']==previous['fixed_assets'],fixed_indoor_contracts_preserved=True,
        user_may_accept_research_position_after_editing=True,hard_geometry_not_waived=True,old_portal_proofs_invalidated=True,
        optimizer_executed=False,module_sha256=digest(__file__),elapsed_seconds=time.perf_counter()-started)
    write('editable-draft-ledger.json',receipt);write('request.json',request)
    return receipt


if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf8')
    receipt=run_request(json.loads(Path(sys.argv[1]).read_text('utf-8-sig')))
    print(json.dumps({k:receipt[k] for k in ('status','building_count','closed_crosschecked_roof_count','historical_roof_proxy_count','elapsed_seconds')},ensure_ascii=False),flush=True)
