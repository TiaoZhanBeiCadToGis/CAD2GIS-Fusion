"""Paired boundary research corrections; no routing tolerance or ground buffer.

The caller supplies one evidence-reviewed continuous boundary and its owners.
Only that ring arc is replaced. A raster uncertainty bound is an evidence bound
for a new research face, never permission for a route to cross an old building.
"""
import hashlib
import math
import re
from shapely.geometry import LineString,Point,Polygon,MultiPolygon,shape,mapping
from shapely.ops import substring,unary_union,split


def partition_pair_perpendicular(faces,owners,*,outer_baseline,outer_joint,
                                 owner_anchors,authorization,source_refs,
                                 fixed_points=None,endpoint_exceptions=(),
                                 hard_exclusions=(),numeric_precision_m=.001):
    """Partition the complete pair union by an explicitly selected frontage normal.

    The old inner endpoint is not an input. Outside fixed IMB points cannot be
    guessed into a face: callers supply distinct, verified inside owner anchors.
    Fixed endpoints are never moved. A now-insufficient existing exception is
    reported as blocking admission, not expanded to fit the proposed geometry.
    """
    if authorization!='USER_CONFIRMED_PERPENDICULAR_COMMON_BOUNDARY':raise ValueError('PERPENDICULAR_BOUNDARY_AUTHORIZATION_REQUIRED')
    if len(owners)!=2 or len(set(owners))!=2 or not set(owners)<=set(faces):raise ValueError('TWO_EXISTING_OWNERS_REQUIRED')
    if not source_refs or any(not r.get('path') or not re.fullmatch(r'[a-fA-F0-9]{64}',r.get('sha256','')) for r in source_refs):raise ValueError('HASHED_SOURCE_EVIDENCE_REQUIRED')
    if outer_baseline.geom_type!='LineString' or len(outer_baseline.coords)!=2 or outer_baseline.length<=.3:raise ValueError('ONE_EXPLICIT_STRAIGHT_FRONTAGE_BASELINE_REQUIRED')
    all_pair=unary_union([faces[o] for o in owners])
    if all_pair.geom_type not in {'Polygon','MultiPolygon'} or not all_pair.is_valid:raise ValueError('ONE_VALID_CONTIGUOUS_PAIR_UNION_REQUIRED')
    components=[all_pair] if all_pair.geom_type=='Polygon' else list(all_pair.geoms)
    active=[g for g in components if g.boundary.distance(outer_joint)<=numeric_precision_m]
    if len(active)!=1:raise ValueError('ONE_VALID_CONTIGUOUS_PAIR_UNION_REQUIRED')
    pair=active[0];detached={o:faces[o].difference(pair) for o in owners}
    if pair.boundary.distance(outer_joint)>numeric_precision_m or outer_baseline.distance(outer_joint)>numeric_precision_m:raise ValueError('OUTER_JOINT_MUST_BE_ON_BASELINE_AND_PAIR_OUTLINE')
    a,b=outer_baseline.coords;u=((b[0]-a[0])/outer_baseline.length,(b[1]-a[1])/outer_baseline.length);normal=(-u[1],u[0]);x,y=outer_joint.coords[0];reach=max(pair.bounds[2]-pair.bounds[0],pair.bounds[3]-pair.bounds[1])*4+10
    cutter=LineString([(x-normal[0]*reach,y-normal[1]*reach),(x+normal[0]*reach,y+normal[1]*reach)])
    parts=list(split(pair,cutter).geoms)
    if len(parts)!=2 or any(g.geom_type!='Polygon' or not g.is_valid for g in parts):raise ValueError('PERPENDICULAR_CUT_MUST_CREATE_TWO_VALID_FACES')
    assignment={}
    for owner in owners:
        anchor=owner_anchors.get(owner)
        matches=[i for i,g in enumerate(parts) if anchor is not None and g.contains(anchor)]
        if len(matches)!=1:raise ValueError('OWNER_ANCHOR_NOT_UNIQUE_INSIDE_PAIR_PARTITION')
        assignment[owner]=matches[0]
    if len(set(assignment.values()))!=2:raise ValueError('OWNER_ANCHOR_NOT_UNIQUE_DISTINCT_PARTITIONS')
    output=dict(faces);output.update({o:parts[assignment[o]].union(detached[o]) for o in owners});common=parts[assignment[owners[0]]].boundary.intersection(parts[assignment[owners[1]]].boundary)
    if common.geom_type!='LineString' or common.is_empty or common.distance(outer_joint)>numeric_precision_m:raise ValueError('ONE_COMPLETE_STRAIGHT_SHARED_BOUNDARY_REQUIRED')
    if any(common.intersection(g).length>.001 for g in hard_exclusions):raise ValueError('PERPENDICULAR_BOUNDARY_HARD_EXCLUSION')
    checks=[];blocking=[]
    for owner,points in (fixed_points or {}).items():
        if owner not in owners:continue
        foreign=next(o for o in owners if o!=owner)
        for point in points:
            before_foreign_depth=point.distance(faces[foreign].boundary) if faces[foreign].contains(point) else 0.
            depth=point.distance(output[foreign].boundary) if output[foreign].contains(point) else 0.
            old_exception=next((e for e in endpoint_exceptions if e.get('authorization')=='USER_CONFIRMED' and e.get('owner')==owner and e.get('foreign_building')==foreign and shape(e['target']).distance(point)<=numeric_precision_m),None)
            allowed_depth=old_exception.get('max_depth_m',0) if old_exception else 0
            newly_foreign=not faces[foreign].contains(point) and output[foreign].contains(point)
            insufficient=depth>numeric_precision_m and (newly_foreign or old_exception is not None and depth>allowed_depth+numeric_precision_m)
            row=dict(owner=owner,target=mapping(point),foreign_building=foreign,previous_foreign_depth_m=before_foreign_depth,proposed_foreign_depth_m=depth,existing_exception_depth_m=allowed_depth,fixed_point_moved=False,admission_blocked=insufficient)
            checks.append(row)
            if insufficient:blocking.append(dict(reason='FIXED_ENDPOINT_FOREIGN_DEPTH_REVIEW_REQUIRED',**row))
    return dict(faces=output,boundary=common,eligible_for_admission=not blocking,blocking=blocking,proof=dict(authorization=authorization,source_refs=source_refs,outer_baseline=mapping(outer_baseline),outer_joint=mapping(outer_joint),perpendicular_dot_product=u[0]*normal[0]+u[1]*normal[1],baseline_angle_deg=math.degrees(math.atan2(u[1],u[0]))%180,old_inner_endpoint_fixed=False,complete_pair_width_intersection=mapping(common),owner_anchors={o:mapping(owner_anchors[o]) for o in owners},pair_union_symmetric_difference_m2=all_pair.symmetric_difference(unary_union([output[o] for o in owners])).area,pair_overlap_m2=output[owners[0]].intersection(output[owners[1]]).area,pair_holes_preserved=True,external_pair_boundary_preserved=True,detached_parts_preserved=True,fixed_points_moved=False,fixed_point_checks=checks,engineering_roof_tolerance_added_m=0,public_ground_added_m2=0,fresh_admission_required=True))


def _arc(ring,start,end):
    if start<end:return substring(ring,start,end)
    first=substring(ring,start,ring.length);last=substring(ring,0,end)
    xy=list(first.coords)+list(last.coords)[1:]
    return LineString(xy)


def _ring_replacement(coords,old,precision):
    ring=LineString(coords);a=Point(old.coords[0]);b=Point(old.coords[-1])
    if ring.distance(a)>precision or ring.distance(b)>precision:return None
    ia=ring.project(a);ib=ring.project(b)
    if abs(ia-ib)<precision:return None
    ab=_arc(ring,ia,ib);ba=_arc(ring,ib,ia)
    matches=[part for part in (ab,ba) if part.hausdorff_distance(old)<=precision and abs(part.length-old.length)<=precision*max(2,len(old.coords))]
    if len(matches)!=1:return None
    keep=ba if matches[0] is ab else ab
    xy=list(keep.coords)
    # Preserve the caller's exact confirmed endpoints on both faces.
    ends=[tuple(old.coords[0]),tuple(old.coords[-1])]
    xy[0]=min(ends,key=lambda q:Point(q).distance(Point(xy[0])))
    xy[-1]=min(ends,key=lambda q:Point(q).distance(Point(xy[-1])))
    return xy+[xy[0]]


def _replace_face(face,old,precision):
    polygons=[face] if face.geom_type=='Polygon' else list(face.geoms) if face.geom_type=='MultiPolygon' else []
    if not polygons:raise ValueError('POLYGON_FACE_REQUIRED')
    changed=0;output=[]
    for polygon in polygons:
        rings=[list(polygon.exterior.coords),*[list(r.coords) for r in polygon.interiors]]
        for i,ring in enumerate(rings):
            replacement=_ring_replacement(ring,old,precision)
            if replacement is not None:rings[i]=replacement;changed+=1
        output.append(Polygon(rings[0],rings[1:]))
    if changed!=1:raise ValueError('ONE_COMPLETE_SHARED_RING_ARC_REQUIRED')
    value=output[0] if face.geom_type=='Polygon' else MultiPolygon(output)
    if not value.is_valid or value.is_empty:raise ValueError('REGULARIZED_FACE_INVALID')
    return value


def regularize_shared_boundary(faces,owners,old_boundary,*,authorization,
                               source_refs,max_deviation_m,fixed_points=None,
                               hard_exclusions=(),boundary_validator=None,
                               numeric_precision_m=.001):
    """Return new paired faces, an exact chord and a reproducible proof.

    Other faces, holes and non-selected ring arcs remain unchanged. Fixed points
    are immutable and must keep their previous membership in every affected
    face. The two-owner union and pairwise overlap must be unchanged; this only
    exchanges ownership across the reviewed common seam and adds no ground.
    """
    if authorization not in {'USER_CONFIRMED_STRAIGHT_COMMON_BOUNDARY','REVIEWED_RASTER_STAIRCASE_WITHIN_IMAGE_UNCERTAINTY'}:
        raise ValueError('STRAIGHT_BOUNDARY_AUTHORIZATION_REQUIRED')
    if not source_refs or any(not r.get('path') or not re.fullmatch(r'[a-fA-F0-9]{64}',r.get('sha256','')) for r in source_refs):raise ValueError('HASHED_SOURCE_EVIDENCE_REQUIRED')
    if len(owners)!=2 or len(set(owners))!=2 or not set(owners)<=set(faces):raise ValueError('TWO_EXISTING_OWNERS_REQUIRED')
    if not math.isfinite(max_deviation_m) or max_deviation_m<=0 or not 0<numeric_precision_m<=.001:raise ValueError('DEVIATION_EVIDENCE_BOUND_REQUIRED')
    old=old_boundary
    if old.geom_type!='LineString' or not old.is_simple or old.length<=numeric_precision_m:raise ValueError('ONE_SIMPLE_COMPLETE_BOUNDARY_REQUIRED')
    chord=LineString([old.coords[0],old.coords[-1]])
    if chord.length<=numeric_precision_m:raise ValueError('DISTINCT_ENDPOINTS_REQUIRED')
    deviation=old.hausdorff_distance(chord)
    if deviation>max_deviation_m+1e-8:raise ValueError('IMAGE_EVIDENCE_DEVIATION_EXCEEDED')
    if any(chord.intersection(g).length>1e-6 for g in hard_exclusions):raise ValueError('STRAIGHT_BOUNDARY_HARD_EXCLUSION')
    if boundary_validator is not None and not boundary_validator(chord):raise ValueError('STRAIGHT_BOUNDARY_ENGINEERING_RULE_FAILED')
    output=dict(faces)
    for owner in owners:output[owner]=_replace_face(faces[owner],old,numeric_precision_m)
    before=unary_union([faces[o] for o in owners]);after=unary_union([output[o] for o in owners]);union_delta=before.symmetric_difference(after).area
    if union_delta>1e-6:raise ValueError('PAIRED_UNION_CHANGED')
    overlap_before=faces[owners[0]].intersection(faces[owners[1]]).area;overlap_after=output[owners[0]].intersection(output[owners[1]]).area
    if abs(overlap_after-overlap_before)>1e-6:raise ValueError('PAIRED_OVERLAP_CHANGED')
    common=output[owners[0]].boundary.intersection(output[owners[1]].boundary)
    if chord.difference(common).length>numeric_precision_m:raise ValueError('PAIRED_STRAIGHT_SEAM_NOT_SHARED')
    points=[p for rows in (fixed_points or {}).values() for p in rows]
    for owner in owners:
        if any(faces[owner].covers(p)!=output[owner].covers(p) for p in points):raise ValueError('FIXED_POINT_OWNERSHIP_CHANGED')
    return dict(faces=output,boundary=chord,proof=dict(authorization=authorization,source_refs=source_refs,owners=list(owners),old_boundary_sha256=hashlib.sha256(old.wkb).hexdigest(),new_boundary_sha256=hashlib.sha256(chord.wkb).hexdigest(),old_length_m=old.length,new_length_m=chord.length,max_deviation_m=deviation,evidence_deviation_bound_m=max_deviation_m,numeric_precision_m=numeric_precision_m,engineering_roof_tolerance_added_m=0,public_ground_added_m2=0,paired_union_symmetric_difference_m2=union_delta,paired_overlap_delta_m2=overlap_after-overlap_before,face_area_delta_m2={o:output[o].area-faces[o].area for o in owners},face_symmetric_difference_m2={o:output[o].symmetric_difference(faces[o]).area for o in owners},fixed_points_moved=False,fixed_point_membership_preserved=True,unselected_ring_arcs_preserved=True,old_source_hashes_remain_historical=True,fresh_surface_admission_and_graph_proof_required=True))


def _simplify_exterior(polygon,tolerance,corner_leg,protected_points):
    xy=list(polygon.exterior.coords)[:-1];count=len(xy);anchors=set()
    for i,p in enumerate(xy):
        a=xy[i-1];b=xy[(i+1)%count];u=(p[0]-a[0],p[1]-a[1]);v=(b[0]-p[0],b[1]-p[1]);lengths=(math.hypot(*u),math.hypot(*v))
        turn=abs(math.atan2(u[0]*v[1]-u[1]*v[0],u[0]*v[0]+u[1]*v[1]))
        if max(lengths)>=corner_leg and turn>=math.radians(20):anchors.add(i)
        if any(Point(p).distance(q)<=.001 for q in protected_points):anchors.add(i)
    if len(anchors)<2:
        # No evidence-supported real corners: keep this closed outline unchanged.
        return polygon,[]
    ordered=sorted(anchors);output=[]
    for first,last in zip(ordered,ordered[1:]+[ordered[0]+count]):
        arc=LineString([xy[i%count] for i in range(first,last+1)])
        simple=arc.simplify(tolerance,preserve_topology=True)
        output.extend(list(simple.coords)[:-1])
    output.append(output[0])
    return Polygon(output,[list(r.coords) for r in polygon.interiors]),[xy[i] for i in ordered]


def regularize_uncertain_faces(faces,*,max_deviation_m,source_refs,
                               required_faces=None,fixed_points=None,
                               protected_points=None,hard_exclusions=(),
                               minimum_corner_leg_m=1.5,locked_owners=()):
    """Bounded research-envelope RDP with explicit topology rejection ledger.

    Long-leg corners and caller-protected real corners are anchors. Every hole
    is copied verbatim. Required source ownership faces cannot be cut away.
    No other owner's overlap, fixed-point membership or unknown/road exclusion
    may worsen. This returns new research faces, never enlarged allowed ground.
    """
    if not 0<max_deviation_m<=.5 or minimum_corner_leg_m<1.:
        raise ValueError('RASTER_IMAGE_UNCERTAINTY_BOUND_REQUIRED')
    if not source_refs or any(not r.get('path') or not re.fullmatch(r'[a-fA-F0-9]{64}',r.get('sha256','')) for r in source_refs):raise ValueError('HASHED_SOURCE_EVIDENCE_REQUIRED')
    output=dict(faces);ledger=[];points=[p for rows in (fixed_points or {}).values() for p in rows]
    for owner,old in sorted(faces.items()):
        row=dict(owner=owner,status='UNCHANGED',authorization='REVIEWED_RASTER_STAIRCASE_WITHIN_IMAGE_UNCERTAINTY',source_refs=source_refs,evidence_deviation_bound_m=max_deviation_m,engineering_roof_tolerance_added_m=0,public_ground_added_m2=0,holes_preserved=True,fixed_points_moved=False)
        if owner in locked_owners:row['reason']='IMMUTABLE_EXPLICIT_SOURCE_FACT';ledger.append(row);continue
        try:
            polygons=[old] if old.geom_type=='Polygon' else list(old.geoms) if old.geom_type=='MultiPolygon' else []
            if not polygons:raise ValueError('POLYGON_FACE_REQUIRED')
            parts=[];anchors=[]
            for polygon in polygons:
                part,kept=_simplify_exterior(polygon,max_deviation_m,minimum_corner_leg_m,(protected_points or {}).get(owner,[]));parts.append(part);anchors.extend(kept)
            candidate=parts[0] if old.geom_type=='Polygon' else MultiPolygon(parts)
            before_vertices=sum(len(g.exterior.coords) for g in polygons);after_vertices=sum(len(g.exterior.coords) for g in parts)
            row.update(before_exterior_vertices=before_vertices,after_exterior_vertices=after_vertices,protected_corner_coordinates=anchors)
            if candidate.equals(old) or after_vertices>=before_vertices:ledger.append(row);continue
            if candidate.is_empty or not candidate.is_valid:raise ValueError('REGULARIZED_FACE_INVALID')
            deviation=old.boundary.hausdorff_distance(candidate.boundary)
            if deviation>max_deviation_m+1e-8:raise ValueError('IMAGE_EVIDENCE_DEVIATION_EXCEEDED')
            if any(old.covers(point)!=candidate.covers(point) for point in points):raise ValueError('FIXED_POINT_OWNERSHIP_CHANGED')
            required=(required_faces or {}).get(owner)
            if required is not None and required.difference(candidate).area>1e-6:raise ValueError('SOURCE_OWNERSHIP_FACE_WOULD_BE_CUT')
            gained=candidate.difference(old)
            if any(gained.intersection(g).area>1e-6 for g in hard_exclusions):raise ValueError('UNKNOWN_OR_ROAD_EXCLUSION_GAIN')
            if any(candidate.intersection(g).area>old.intersection(g).area+1e-6 for code,g in output.items() if code!=owner):raise ValueError('FOREIGN_OWNERSHIP_OVERLAP_INCREASE')
            output[owner]=candidate;row.update(status='ACCEPTED_RESEARCH_GEOMETRY_CHANGE',max_deviation_m=deviation,area_delta_m2=candidate.area-old.area,symmetric_difference_m2=candidate.symmetric_difference(old).area,fresh_surface_admission_and_graph_proof_required=True)
        except ValueError as exc:row.update(status='REJECTED',reason=str(exc))
        ledger.append(row)
    return dict(faces=output,ledger=ledger,public_ground_automatically_added=False,engineering_roof_tolerance_added_m=0)


def regularize_surface_boundaries(surface,buildings,request):
    """JSON surface adapter for the research-review → admission boundary.

    Mutates a deep copy only. Three layer keys may change: ``buildings``,
    ``shared_boundary_source_roofs``, ``shared_boundary_corridors``. Fixed assets,
    public polygons, roads and all routing engineering tolerances stay unchanged.
    The caller must regenerate admission/proofs before building a public graph.
    """
    from copy import deepcopy
    result=deepcopy(surface);layers=result['layers'];refs=request.get('source_refs',[]);ledger=[];blocking=[]
    def rows(key):
        value=layers.get(key,[]);return value.get('features',[]) if isinstance(value,dict) else value
    def replace_rows(key,value):
        if isinstance(layers.get(key),dict):layers[key]['features']=value
        else:layers[key]=value
    source={f['properties']['CODE']:shape(f['geometry']) for f in rows('shared_boundary_source_roofs')}
    research={f['properties']['CODE']:shape(f['geometry']) for f in rows('buildings')}
    fixed={code:[shape(slot['geometry']) for slot in b.get('slots',[])] for code,b in buildings.items()}
    for code,values in request.get('fixed_points',{}).items():fixed.setdefault(code,[]).extend(shape(x) for x in values)
    excluded=[shape(f['geometry']) for key in ['obstacles_static','unknown_exclusions','unknown_ground','roads'] for f in rows(key)]
    for item in request.get('explicit_shared_boundaries',[]):
        if item.get('method')=='PERPENDICULAR_OUTER_FRONTAGE':
            owners=item['owners'];kwargs=dict(outer_baseline=LineString(item['outer_baseline_coordinates']),outer_joint=Point(item['outer_joint']),owner_anchors={code:Point(xy) for code,xy in item['owner_anchors'].items()},authorization=item['authorization'],source_refs=refs,fixed_points=fixed,endpoint_exceptions=surface.get('routing_policy',{}).get('fixed_entry_endpoint_exceptions',[]),hard_exclusions=[*excluded,*[geometry.buffer(-.002) for code,geometry in research.items() if code not in owners]])
            basis=item.get('partition_geometry_basis','SEPARATE_EXISTING_PAIR_UNIONS')
            res=partition_pair_perpendicular(research,owners,**kwargs)
            if basis=='CURRENT_RESEARCH_PAIR_UNION':
                source_features={f['properties']['CODE']:f for f in rows('shared_boundary_source_roofs')}
                if any(source_features[o]['properties'].get('geometry_role')!='SOURCE_REVISED_OWNERSHIP_ROOF_REFERENCE_NOT_GROUND_WALL' or source_features[o]['properties'].get('immutable_source_geometry') for o in owners):raise ValueError('ACTUAL_FIXED_SOURCE_BOUNDARY_CANNOT_BE_REPLACED_BY_RESEARCH_UNION')
                old_source_union=unary_union([source[o] for o in owners]);source=dict(source);source.update({o:res['faces'][o] for o in owners});src=deepcopy(res);src['faces']=source;src['proof']['old_derived_visual_pair_union_symmetric_difference_m2']=old_source_union.symmetric_difference(unary_union([source[o] for o in owners])).area;src['proof']['old_visual_reference_is_not_immutable_cad_or_survey']=True
            else:src=partition_pair_perpendicular(source,owners,**kwargs);source=src['faces']
            research=res['faces'];core=src['boundary'];blocking.extend(src['blocking']);blocking.extend(res['blocking'])
            corridors=rows('shared_boundary_corridors');matching=[f for f in corridors if set(f['properties'].get('owners',[]))==set(owners)]
            if not matching:raise ValueError('NO_MATCHING_SOURCE_CORRIDOR_FOR_REVIEWED_PAIR')
            fresh=deepcopy(matching[0]);props=fresh['properties'];fresh['geometry']=mapping(core);props.update(shared_wall_geometry=mapping(core),source_segment_ids=[f['properties'].get('id',f['properties'].get('CODE')) for f in matching],boundary_regularization=src['proof'],source_refs=[*props.get('source_refs',[]),*refs])
            replace_rows('shared_boundary_corridors',[f for f in corridors if f not in matching]+[fresh])
            ledger.append(dict(operation='PERPENDICULAR_OUTER_FRONTAGE_COMPLETE_PAIR_PARTITION',owners=owners,partition_geometry_basis=basis,source_proof=src['proof'],research_proof=res['proof'],eligible_for_admission=not src['blocking'] and not res['blocking'],blocking_reasons=[*src['blocking'],*res['blocking']]))
            continue
        if item.get('authorization')!='USER_CONFIRMED_STRAIGHT_COMMON_BOUNDARY':raise ValueError('STRAIGHT_BOUNDARY_AUTHORIZATION_REQUIRED')
        owners=item['owners'];old=LineString(item['old_coordinates']);pair=unary_union([source[o] for o in owners]);before=unary_union([research[o] for o in owners]);normal=dict(research)
        # Resolve only this explicitly reviewed pair's duplicate model coverage
        # inside the immutable old pair union, using its source ownership split.
        for owner in owners:normal[owner]=research[owner].difference(pair).union(source[owner])
        if before.symmetric_difference(unary_union([normal[o] for o in owners])).area>1e-6:raise ValueError('PAIR_REPARTITION_WOULD_CHANGE_ROOF_UNION')
        changes=[]
        for owner in owners:
            for fixed_owner,points in fixed.items():
                for point in points:
                    if research[owner].covers(point)==normal[owner].covers(point):continue
                    exceptions=surface.get('routing_policy',{}).get('fixed_entry_endpoint_exceptions',[])
                    accepted=next((e for e in exceptions if e.get('authorization')=='USER_CONFIRMED' and e.get('owner')==owner==fixed_owner and e.get('foreign_building') in owners and e['foreign_building']!=owner and shape(e['target']).distance(point)<=.001 and source[e['foreign_building']].contains(point) and point.distance(source[e['foreign_building']].boundary)<=e.get('max_depth_m',0)+.001),None)
                    if accepted is None:raise ValueError('FIXED_POINT_OWNERSHIP_CHANGED')
                    changes.append(dict(owner=owner,foreign_building=accepted['foreign_building'],target=mapping(point),existing_authorization='USER_CONFIRMED_FIXED_ENTRY_ENDPOINT_EXCEPTION',fixed_point_moved=False,exception_scope_not_extended=True))
        overlap_removed=research[owners[0]].intersection(research[owners[1]]).area-normal[owners[0]].intersection(normal[owners[1]]).area
        kwargs=dict(authorization='USER_CONFIRMED_STRAIGHT_COMMON_BOUNDARY',source_refs=refs,max_deviation_m=item['max_deviation_m'],fixed_points=fixed,hard_exclusions=excluded)
        src=regularize_shared_boundary(source,owners,old,**kwargs);res=regularize_shared_boundary(normal,owners,old,**kwargs);source=src['faces'];research=res['faces'];chord=src['boundary']
        ledger.append(dict(operation='EXPLICIT_PAIRED_STRAIGHT_COMMON_BOUNDARY',owners=owners,source_proof=src['proof'],research_proof=res['proof'],reviewed_pair_model_overlap_removed_m2=overlap_removed,fixed_endpoint_exception_membership_changes=changes))
        corridors=rows('shared_boundary_corridors');matching=[f for f in corridors if set(f['properties'].get('owners',[]))==set(owners) and shape(f['geometry']).difference(old.buffer(.001)).length<=.002]
        if not matching:raise ValueError('NO_MATCHING_SOURCE_CORRIDOR_FOR_REVIEWED_PAIR')
        fresh=deepcopy(matching[0]);props=fresh['properties'];fresh['geometry']=mapping(chord);props.update(shared_wall_geometry=mapping(chord),source_segment_ids=[f['properties'].get('id',f['properties'].get('CODE')) for f in matching],boundary_regularization=src['proof'],source_refs=[*props.get('source_refs',[]),*refs])
        replace_rows('shared_boundary_corridors',[f for f in corridors if f not in matching]+[fresh])
    generic=request.get('generic',{})
    if generic.get('enabled',False):
        protected={code:[shape(x) for x in points] for code,points in generic.get('protected_points',{}).items()}
        common_kwargs=dict(max_deviation_m=generic.get('max_deviation_m',.5),source_refs=refs,fixed_points=fixed,protected_points=protected,hard_exclusions=excluded,minimum_corner_leg_m=generic.get('minimum_corner_leg_m',1.5))
        visual=request.get('visual_reference_policy')=='USER_AUTHORIZED_UNCERTAIN_VISUAL_REFERENCE_REGULARIZATION'
        if visual:
            initial_source=dict(source);initial_research=dict(research)
            corrigiable={f['properties']['CODE'] for f in rows('shared_boundary_source_roofs') if f['properties'].get('geometry_role')=='SOURCE_REVISED_OWNERSHIP_ROOF_REFERENCE_NOT_GROUND_WALL' and not f['properties'].get('immutable_source_geometry',False)}
            locked=set(source)-corrigiable
            source_out=regularize_uncertain_faces(source,locked_owners=locked,**common_kwargs);source=source_out['faces']
            for row in source_out['ledger']:row['stage']='DERIVED_VISUAL_REFERENCE'
            ledger.extend(source_out['ledger'])
            required={code:initial_source[code] for code in locked}
            generic_out=regularize_uncertain_faces(research,required_faces=required,**common_kwargs);research=generic_out['faces']
            for row in generic_out['ledger']:row['stage']='RESEARCH_AVOIDANCE_ENVELOPE'
            ledger.extend(generic_out['ledger']);rollback={}
            all_points=[point for points in fixed.values() for point in points]
            for code in corrigiable:
                candidate=source[code].intersection(research[code])
                if candidate.geom_type not in {'Polygon','MultiPolygon'} or candidate.is_empty or not candidate.is_valid:rollback[code]='COHERENT_VISUAL_SOURCE_INVALID';continue
                if initial_source[code].boundary.hausdorff_distance(candidate.boundary)>common_kwargs['max_deviation_m']+1e-8:rollback[code]='COHERENT_VISUAL_SOURCE_DEVIATION_EXCEEDED';continue
                if any(initial_source[code].covers(point)!=candidate.covers(point) for point in all_points):rollback[code]='FIXED_POINT_OWNERSHIP_CHANGED';continue
                source[code]=candidate
            # A generic outer-outline proposal cannot silently disconnect a
            # declared shared seam. Such an arc needs the paired topology API.
            for feature in rows('shared_boundary_corridors'):
                properties=feature['properties'];core=shape(properties.get('shared_wall_geometry',feature['geometry']))
                if any(owner in source and core.difference(source[owner].boundary.buffer(.003)).length>.01 for owner in properties.get('owners',[])):
                    for owner in properties.get('owners',[]):
                        if owner in corrigiable:rollback[owner]='SHARED_ARC_REQUIRES_TOPOLOGICAL_PAIR_REVIEW'
            for code,reason in rollback.items():
                source[code]=initial_source[code];research[code]=initial_research[code]
                for row in [*source_out['ledger'],*generic_out['ledger']]:
                    if row['owner']==code and row['status']=='ACCEPTED_RESEARCH_GEOMETRY_CHANGE':row.update(status='REJECTED',reason=reason)
            ledger.append(dict(operation='CORRIGIABLE_VISUAL_REFERENCE_POLICY',authorization=request['visual_reference_policy'],corrigiable_owner_count=len(corrigiable),explicitly_immutable_owner_count=len(locked),whole_old_visual_face_unconditionally_preserved=False,topological_pair_review_rollbacks=rollback,source_fixed_facts_moved=False))
        else:
            generic_out=regularize_uncertain_faces(research,required_faces=source,**common_kwargs);research=generic_out['faces'];ledger.extend(generic_out['ledger'])
    for key,values in [('shared_boundary_source_roofs',source),('buildings',research)]:
        for feature in rows(key):
            code=feature['properties']['CODE'];old=shape(feature['geometry']);new=values[code]
            if old.equals_exact(new,0):continue
            feature['geometry']=mapping(new);feature['properties']['boundary_regularization']=dict(source_refs=refs,previous_geometry_sha256=hashlib.sha256(old.wkb).hexdigest(),new_geometry_sha256=hashlib.sha256(new.wkb).hexdigest(),engineering_roof_tolerance_added_m=0,source_fixed_points_moved=False,requires_fresh_admission=True)
            if key=='buildings' and code in source:feature['properties']['latest_roof_reference_geometry']=mapping(source[code])
    changed=[key for key in ['buildings','shared_boundary_source_roofs','shared_boundary_corridors'] if result['layers'].get(key)!=surface['layers'].get(key)]
    if changed:
        registry=result.get('source_authorized_shared_boundary_registry')
        if isinstance(registry,dict):
            registry['source_candidate_count']=len(rows('shared_boundary_corridors'))
            registry['source_reference_buildings']=deepcopy(rows('shared_boundary_source_roofs'))
            registry['boundary_regularization_requires_new_gate_proof']=True
        result['surface_admission_status']='BOUNDARY_REGULARIZATION_REQUIRES_FRESH_ADMISSION'
        result['boundary_regularization_review']=dict(version=1,source_refs=refs,changed_layer_keys=changed,engineering_roof_tolerance_added_m=0,public_ground_automatically_added=False,fixed_assets_moved=False,fresh_admission_required=True,fresh_public_graph_required=True)
    return dict(surface=result,ledger=ledger,changed_layer_keys=changed,blocking_reasons=blocking,public_ground_automatically_added=False,fixed_assets_moved=False,engineering_roof_tolerance_added_m=0,fresh_admission_required=True,fresh_public_graph_required=True)


def run_boundary_request(request):
    """Production PREPARE phase: geometry correction then real fresh admission.

    Input/output/buildings paths are trusted top-level builder fields. Config is
    data only and cannot redirect them. All newly attached evidence hashes bind
    actual input bytes. A disabled stage still revalidates and emits new files.
    """
    import json,time,sys,shutil
    from pathlib import Path
    from copy import deepcopy
    from datetime import datetime,timezone
    from shapely.ops import transform
    from pyproj import Transformer
    started=time.perf_counter();input_dir=Path(request['input_directory']).resolve();output_dir=Path(request['output_directory']).resolve();buildings_file=Path(request['buildings_file']).resolve()
    if input_dir==output_dir or input_dir in output_dir.parents:raise ValueError('BOUNDARY_OUTPUT_MUST_NOT_OVERWRITE_INPUT')
    output_dir.mkdir(parents=True,exist_ok=True)
    def read(path):return json.loads(path.read_text('utf-8-sig'))
    def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
    def write(name,value):
        path=output_dir/name;temporary=path.with_suffix(path.suffix+'.tmp');temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf8');temporary.replace(path)
    auxiliary=[];skipped=[]
    core_names={'record.json','admission.json','design-surfaces.json','boundary-regularization-ledger.json','boundary-regularization-artifact-lineage.json'}
    for path in input_dir.rglob('*'):
        if not path.is_file():continue
        relative=path.relative_to(input_dir)
        if path.name in core_names or 'proof' in path.name.lower() or any(part in {'graph','snapshot','delivery','replays-v2','prepared','logs'} for part in relative.parts):continue
        if path.suffix.lower() in {'.tif','.tiff','.gpkg','.qgz'} or path.stat().st_size>10_000_000:skipped.append(str(relative));continue
        dest=output_dir/relative;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dest)
        auxiliary.append(dict(path=str(relative),source_sha256=digest(path),copy_mode='PRIVATE_COPY_UPSTREAM_REVIEW_NOT_FRESH_PROOF'))
    write('boundary-regularization-artifact-lineage.json',dict(upstream_review_files=auxiliary,large_immutable_assets_not_copied=skipped,old_solver_proofs_not_copied=True))
    surface_path=input_dir/'design-surfaces.json';admission_path=input_dir/'admission.json';record_path=input_dir/'record.json'
    surface=read(surface_path);previous=read(admission_path);buildings=read(buildings_file);config=deepcopy(request.get('boundary_regularization_config',{}));enabled=config.get('enabled',True)
    bound_files=[surface_path,admission_path,buildings_file]+([record_path] if record_path.exists() else [])
    refs=[dict(provider='BOUNDARY_REGULARIZATION_FROZEN_INPUT',path=str(path),sha256=digest(path)) for path in bound_files]
    for ref in config.get('source_refs',[]):
        actual=Path(ref.get('path',''))
        if not actual.is_file() or digest(actual)!=ref.get('analysis_sha256',ref.get('sha256')):raise ValueError('BOUNDARY_REVIEW_REQUIRED:SOURCE_EVIDENCE_BYTES_DO_NOT_MATCH')
    config['source_refs']=refs
    generic=config.setdefault('generic',{});generic.setdefault('enabled',True);generic.setdefault('max_deviation_m',config.get('max_displacement_m',.5))
    fixed_assets=deepcopy(previous.get('fixed_assets',[]))
    if not fixed_assets:raise ValueError('BOUNDARY_REVIEW_REQUIRED:FIXED_ASSET_FACTS_REQUIRED')
    fixed_points=deepcopy(config.get('fixed_points',{}))
    for asset in fixed_assets:
        attributes=asset.get('properties',asset);layer=asset.get('layer',attributes.get('layer',attributes.get('feature_type')))
        if layer not in {'IMB','BOITE','SITE'} or not asset.get('geometry'):continue
        point=shape(asset['geometry'])
        if point.geom_type!='Point':continue
        crs=asset.get('crs',attributes.get('geometry_crs',previous.get('crs',surface['crs'])))
        point=transform(Transformer.from_crs(crs,surface['crs'],always_xy=True).transform,point)
        code=attributes.get('CODE',asset.get('CODE','FIXED_ASSET'));fixed_points.setdefault(code,[]).append(mapping(point))
    config['fixed_points']=fixed_points
    for item in config.get('explicit_shared_boundaries',[]):
        if item.get('method')!='PERPENDICULAR_OUTER_FRONTAGE':raise ValueError('BOUNDARY_REVIEW_REQUIRED:EXPLICIT_FRONTAGE_PERPENDICULAR_METHOD_REQUIRED')
        item.setdefault('partition_geometry_basis','CURRENT_RESEARCH_PAIR_UNION')
    result=regularize_surface_boundaries(surface,buildings,config) if enabled else dict(surface=deepcopy(surface),ledger=[],changed_layer_keys=[],blocking_reasons=[],fixed_assets_moved=False,engineering_roof_tolerance_added_m=0)
    facade_config=config.get('outward_facade_fit',{})
    if facade_config.get('enabled'):
        from straight_roof_envelopes import repair_research_facades
        fitted=repair_research_facades(result['surface'],facade_config)
        result['surface']=fitted['surface'];result['ledger'].extend(fitted['ledger'])
        if fitted['changed_owners']:result['changed_layer_keys']=sorted(set(result['changed_layer_keys'])|{'buildings'})
    new_surface=result['surface']
    if record_path.exists():record=read(record_path)
    else:
        record=dict(crs=surface['crs'],layers={})
        for entry in previous.get('provenance',[]):
            layer=entry.get('input_layer');geometry=entry.get('analysis_geometry')
            if not layer or not geometry:continue
            properties=deepcopy(entry.get('source_properties',{}));properties['geometry_crs']=surface['crs']
            record['layers'].setdefault(layer,[]).append(dict(type='Feature',properties=properties,geometry=deepcopy(geometry)))
    record['crs']=surface['crs'];record_layers=record.setdefault('layers',{})
    record_layers['building_ownership_envelopes']=deepcopy(new_surface['layers']['buildings'])
    owner_ids={f['properties']['CODE'] for f in new_surface['layers']['buildings']}
    record_layers['building_ground_research']=deepcopy(surface['layers'].get('obstacles_static',[]))
    record_layers['roads_ground_research']=deepcopy(surface['layers'].get('roads',[]))
    # Current reviewed unknown partition supersedes raw/provenance unknown; do
    # not resurrect areas resolved by named research hypotheses upstream.
    explicit_unknown=new_surface['layers'].get('unknown_ground',previous.get('unknown_ground',[]))
    empty_unknown=[f.get('properties',{}).get('CODE') for f in explicit_unknown if shape(f['geometry']).geom_type=='GeometryCollection' and shape(f['geometry']).is_empty]
    unique={json.dumps(f.get('geometry'),sort_keys=True):deepcopy(f) for f in explicit_unknown if not (shape(f['geometry']).geom_type=='GeometryCollection' and shape(f['geometry']).is_empty)};record_layers['unknown_ground']=list(unique.values())
    if previous.get('status')=='ADMITTED_RESEARCH':
        # Review-stage named positive patches may be absent from old raw record
        # provenance. Bind the actual current reviewed positive geometry bytes,
        # then run the full exclusion/scope subtraction again on new buildings.
        current_ground=unary_union([shape(f['geometry']) for f in surface['layers'].get('routing_surface_candidates',[])])
        if not current_ground.is_empty:
            record_layers.setdefault('routing_surface_candidates',[])
            if isinstance(record_layers['routing_surface_candidates'],dict):record_layers['routing_surface_candidates']=record_layers['routing_surface_candidates'].get('features',[])
            record_layers['routing_surface_candidates'].append(dict(type='Feature',properties=dict(CODE='BOUNDARY_STAGE_CURRENT_REVIEWED_POSITIVE_GROUND',geometry_role='GROUND_SURFACE',review_status='ACCEPTED_RESEARCH',ground_reference_status='INTERPRETED_NOT_SURVEYED',source_refs=refs,field_verified=False,requires_review=True,derivation='CURRENT_REVIEWED_POSITIVE_GEOMETRY_RECLIPPED_AGAINST_CORRECTED_BUILDINGS_SCOPE_UNKNOWN'),geometry=mapping(current_ground)))
    record_layers['design_scope']=deepcopy(surface['layers'].get('design_scope',[]))
    for feature in record_layers['design_scope']:
        properties=feature.setdefault('properties',{});properties.update(geometry_role='DESIGN_SCOPE',review_status='ACCEPTED_RESEARCH',geometry_crs=surface['crs']);properties.setdefault('source_refs',[]).extend(refs)
    if not any(record_layers.get(key) for key in ('routing_surface_candidates','courtyard_voids')):raise ValueError('BOUNDARY_REVIEW_REQUIRED:POSITIVE_GROUND_RECORD_REQUIRED')
    for feature in record_layers['building_ownership_envelopes']:
        feature.setdefault('properties',{}).setdefault('source_refs',[]).extend(refs)
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'project'))
    from cad2gis.design.multisource_surface_contract import build_surface_admission
    admission=build_surface_admission(record,project_id=request['project_id'],fixed_assets=fixed_assets,accepted_research_assumptions=True)
    fresh=deepcopy(new_surface);fresh_layers=deepcopy(admission['layers'])
    for key in ('shared_boundary_corridors','shared_boundary_source_roofs'):
        if key in new_surface['layers']:fresh_layers[key]=deepcopy(new_surface['layers'][key]);admission['layers'][key]=deepcopy(new_surface['layers'][key])
    fresh_layers['unknown_ground']=deepcopy(admission['unknown_ground']);fresh['layers']=fresh_layers;fresh['surface_admission_status']=admission['status']
    def union_rows(rows):return unary_union([shape(f['geometry']) for f in rows])
    extra_blocking=list(dict.fromkeys(row.get('reason','BOUNDARY_REVIEW_REQUIRED') for row in result['blocking_reasons']))
    old_roads=union_rows(surface['layers'].get('roads',[]));new_roads=union_rows(fresh_layers.get('roads',[]))
    if old_roads.symmetric_difference(new_roads).area>1e-6:
        legitimate_reclip=False
        if facade_config.get('enabled'):
            from straight_roof_envelopes import is_building_only_road_reclip
            legitimate_reclip=is_building_only_road_reclip(old_roads,new_roads,
                union_rows(surface['layers'].get('buildings',[])),union_rows(fresh_layers.get('buildings',[])))
        if legitimate_reclip:
            result['ledger'].append(dict(operation='ROAD_RECLIPPED_ONLY_AT_CORRECTED_BUILDING',
                removed_overlap_m2=old_roads.difference(new_roads).area,road_axis_changed=False,unrelated_road_geometry_changed=False))
        else:extra_blocking.append('ROAD_GEOMETRY_CHANGED_DURING_BOUNDARY_ONLY_STAGE')
    if union_rows(surface['layers'].get('design_scope',[])).symmetric_difference(union_rows(fresh_layers.get('design_scope',[]))).area>1e-6:extra_blocking.append('CURRENT_REVIEWED_SCOPE_CHANGED_DURING_BOUNDARY_ONLY_STAGE')
    if union_rows(surface['layers'].get('obstacles_static',[])).symmetric_difference(union_rows(fresh_layers.get('obstacles_static',[]))).area>1e-6:extra_blocking.append('CURRENT_STATIC_EXCLUSIONS_CHANGED_DURING_BOUNDARY_ONLY_STAGE')
    old_unknown=union_rows(surface['layers'].get('unknown_ground',previous.get('unknown_ground',[])));new_unknown=union_rows(admission['unknown_ground'])
    if old_unknown.symmetric_difference(new_unknown).area>1e-6:extra_blocking.append('UNKNOWN_GEOMETRY_CHANGED_DURING_BOUNDARY_ONLY_STAGE')
    admission['blocking_reasons'].extend(extra_blocking)
    if admission['blocking_reasons']:
        preview=deepcopy(fresh);preview['surface_admission_status']='RESEARCH_GEOMETRY_PREVIEW_PENDING_FIXED_ENTRY';preview['boundary_regularization_blocking_details']=deepcopy(result['blocking_reasons'])
        write('design-surfaces-review-required.json',preview)
        admission['status']='BLOCKED';fresh['surface_admission_status']='BLOCKED';fresh_layers['routing_surface_candidates']=[];admission['layers']['routing_surface_candidates']=[]
    receipt=dict(schema='cad2gis.boundary_regularization.v1',status=('REVALIDATED' if enabled else 'NO_OP_REVALIDATED') if admission['status']=='ADMITTED_RESEARCH' else 'BOUNDARY_REVIEW_REQUIRED',enabled=enabled,project_id=request['project_id'],changed_layer_keys=result['changed_layer_keys'],ledger=result['ledger'],blocking_reasons=admission['blocking_reasons'],blocking_details=result['blocking_reasons'],empty_unknown_collections_normalized_to_no_area=empty_unknown,historical_admission_reused=False,fresh_admission_status=admission['status'],fixed_assets_moved=False,fixed_asset_count=len(fixed_assets),engineering_roof_tolerance_added_m=0,input_sha256={str(p):digest(p) for p in bound_files},module_sha256=digest(Path(__file__)),finished_utc=datetime.now(timezone.utc).isoformat(),elapsed_seconds=time.perf_counter()-started)
    admission['boundary_regularization_receipt']=deepcopy(receipt);admission['design_surfaces']=fresh
    for key in ('research_assumptions','unknown_resolution'):
        if key in previous:admission[key]=deepcopy(previous[key])
    if 'source_authorized_shared_boundary_registry' in fresh:write('source_shared_boundary_registry.json',fresh['source_authorized_shared_boundary_registry'])
    write('record.json',record);write('admission.json',admission);write('design-surfaces.json',fresh);write('boundary-regularization-ledger.json',receipt)
    return receipt


def main(argv=None):
    import sys,json
    from pathlib import Path
    sys.stdout.reconfigure(encoding='utf8');args=sys.argv[1:] if argv is None else argv
    if len(args)!=1:raise ValueError('USAGE: boundary_regularization.py request.json')
    request=json.loads(Path(args[0]).read_text('utf-8-sig'))
    try:
        receipt=run_boundary_request(request);print(json.dumps(receipt,ensure_ascii=False),flush=True)
        return 0 if receipt['status'] in {'REVALIDATED','NO_OP_REVALIDATED'} else 2
    except (ValueError,KeyError,TypeError) as exc:
        error=dict(status='BOUNDARY_REVIEW_REQUIRED',reason=str(exc),historical_admission_reused=False)
        out=Path(request['output_directory']);out.mkdir(parents=True,exist_ok=True);(out/'boundary-regularization-ledger.json').write_text(json.dumps(error,ensure_ascii=False,indent=2),'utf8');print(json.dumps(error,ensure_ascii=False),flush=True);return 2


if __name__=='__main__':
    raise SystemExit(main())
