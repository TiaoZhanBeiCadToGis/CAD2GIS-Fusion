"""Continuous-facade ground-footprint research; no inferred heights or moved assets."""
from copy import deepcopy
import math
from shapely.affinity import rotate
from shapely.geometry import Polygon, LineString, mapping, shape
from shapely.ops import split, unary_union, snap
from shapely import coverage_simplify


def _line_intersection(a,b,c,d):
    ux,uy=b[0]-a[0],b[1]-a[1];vx,vy=d[0]-c[0],d[1]-c[1];cross=ux*vy-uy*vx
    if abs(cross)<1e-10:raise ValueError('PARALLEL_FACADE_CORNER_REVIEW_REQUIRED')
    t=((c[0]-a[0])*vy-(c[1]-a[1])*vx)/cross
    point=(a[0]+t*ux,a[1]+t*uy)
    ratio=(point[0]-c[0])/vx if abs(vx)>abs(vy) else (point[1]-c[1])/vy
    return (c[0]+ratio*vx,c[1]+ratio*vy)


def align_facade_to_line(body,line,anchor,*,maximum_adjustment_m=.75):
    """Fit a whole neighbouring facade to one shared research line."""
    xy=list(body.exterior.coords)[:-1];c,d=list(line.coords)[0],list(line.coords)[-1];vx,vy=d[0]-c[0],d[1]-c[1];vl=math.hypot(vx,vy);mid=line.interpolate(.5,normalized=True);candidates=[]
    for i,a in enumerate(xy):
        b=xy[(i+1)%len(xy)];ux,uy=b[0]-a[0],b[1]-a[1];ul=math.hypot(ux,uy)
        if ul<1 or abs(ux*vy-uy*vx)/(ul*vl)>.1:continue
        edge=LineString([a,b]);distance=edge.distance(mid)
        if distance<=maximum_adjustment_m:candidates.append((distance,-ul,i))
    if not candidates:raise ValueError('SHARED_FACADE_IMAGE_LOCATION_REVIEW_REQUIRED')
    i=min(candidates)[2];n=len(xy);a=xy[i];b=xy[(i+1)%n]
    start=_line_intersection(xy[i-1],a,c,d);end=_line_intersection(b,xy[(i+2)%n],c,d)
    if max(math.dist(start,a),math.dist(end,b))>maximum_adjustment_m:raise ValueError('SHARED_FACADE_IMAGE_LOCATION_REVIEW_REQUIRED')
    xy[i]=start;xy[(i+1)%n]=end;result=Polygon(xy,[list(h.coords) for h in body.interiors])
    if not result.is_valid or result.is_empty:raise ValueError('SHARED_FACADE_TOPOLOGY_REVIEW_REQUIRED')
    if body.covers(anchor) and not result.covers(anchor) and result.distance(anchor)>1e-8:raise ValueError('SHARED_FACADE_IMB_REVIEW_REQUIRED')
    return result


def prune_thin_appendages(body,*,maximum_width_m=.3,minimum_length_m=2):
    """Remove narrow strips between opposing long walls, without buffering."""
    xy=list(body.exterior.coords);edges=[(a,b) for a,b in zip(xy,xy[1:]) if math.dist(a,b)>minimum_length_m];remove=[]
    for i,(a,b) in enumerate(edges):
        length=math.dist(a,b);ux,uy=(b[0]-a[0])/length,(b[1]-a[1])/length;nx,ny=-uy,ux
        for c,d in edges[i+1:]:
            other=math.dist(c,d);vx,vy=(d[0]-c[0])/other,(d[1]-c[1])/other
            if ux*vx+uy*vy>-.995:continue
            width=((c[0]-a[0])*nx+(c[1]-a[1])*ny+(d[0]-a[0])*nx+(d[1]-a[1])*ny)/2
            if abs(width)>maximum_width_m or abs(width)<1e-8:continue
            t=[(q[0]-a[0])*ux+(q[1]-a[1])*uy for q in (c,d)];lo=max(0,min(t));hi=min(length,max(t))
            if hi-lo<minimum_length_m:continue
            strip=Polygon([(a[0]+lo*ux,a[1]+lo*uy),(a[0]+hi*ux,a[1]+hi*uy),(a[0]+hi*ux+width*nx,a[1]+hi*uy+width*ny),(a[0]+lo*ux+width*nx,a[1]+lo*uy+width*ny)])
            remove.append(strip.intersection(body))
    if not remove:return dict(geometry=body,removed_area_m2=0.)
    candidate=body.difference(unary_union(remove))
    if candidate.geom_type=='MultiPolygon':candidate=max(candidate.geoms,key=lambda p:p.area)
    if candidate.geom_type!='Polygon' or not candidate.is_valid:return dict(geometry=body,removed_area_m2=0.)
    return dict(geometry=candidate,removed_area_m2=body.area-candidate.area)


def reconcile_face_coverage(faces,anchors,*,simplify_m=0,protected_owners=()):
    """Remove overlapping area only; never transfer a separate neighbouring wing."""
    out=dict(faces);ledger=[];codes=list(out)
    for i,a in enumerate(codes):
        for b in codes[i+1:]:
            overlap=out[a].intersection(out[b])
            if overlap.area<=1e-8:continue
            candidates=[]
            for loser,winner in ((a,b),(b,a)):
                if loser in protected_owners:continue
                clipped=out[loser].difference(out[winner])
                if clipped.geom_type!='Polygon' or not clipped.is_valid:continue
                if out[loser].covers(anchors[loser]) and not clipped.covers(anchors[loser]):continue
                candidates.append((len(clipped.exterior.coords),loser,winner,clipped))
            if not candidates:continue
            _,loser,winner,clipped=min(candidates,key=lambda x:x[:3]);out[loser]=clipped
            ledger.append(dict(owners=[a,b],clipped_owner=loser,overlap_removed_m2=overlap.area,nonoverlapping_body_transferred_m2=0,requires_image_review=True))
    if simplify_m:
        simplified=coverage_simplify(list(out.values()),simplify_m,simplify_boundary=False)
        if all(g.geom_type=='Polygon' and g.is_valid for g in simplified):out=dict(zip(codes,simplified))
    return dict(faces=out,ledger=ledger)


def partition_paired_bodies(a,b,divider,anchor_a,anchor_b):
    """Use one infinite straight partition for both owners, preserving their union."""
    combined=a.union(b);first,last=list(divider.coords)[0],list(divider.coords)[-1]
    dx,dy=last[0]-first[0],last[1]-first[1];length=math.hypot(dx,dy)
    reach=max(combined.bounds[2]-combined.bounds[0],combined.bounds[3]-combined.bounds[1])*10+10
    cutter=LineString([(first[0]-dx/length*reach,first[1]-dy/length*reach),(first[0]+dx/length*reach,first[1]+dy/length*reach)])
    pieces=[p for p in split(combined,cutter).geoms if p.area>1e-8]
    if len(pieces)!=2:raise ValueError('PAIRED_PARTITION_REVIEW_REQUIRED')
    matches=[next((p for p in pieces if p.contains(anchor)),None) for anchor in (anchor_a,anchor_b)]
    if any(p is None for p in matches) or matches[0] is matches[1]:raise ValueError('DISTINCT_OWNER_ANCHORS_REQUIRED')
    # A divider may resolve the overlap; it cannot annex a neighbour's wing.
    if matches[0].difference(a).area>1e-6 or matches[1].difference(b).area>1e-6:
        raise ValueError('PARTITION_WOULD_TRANSFER_NONOVERLAPPING_BUILDING_BODY')
    return tuple(matches)


def facade_axis(body):
    edges=[]
    for a,b in zip(body.exterior.coords,list(body.exterior.coords)[1:]):
        length=math.dist(a,b)
        if length>=2:edges.append((math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))%90,length))
    if not edges:return 0.
    distance=lambda a,b:min(abs(a-b),90-abs(a-b))
    center=max(edges,key=lambda item:sum(w for angle,w in edges if distance(angle,item[0])<3))[0]
    selected=[(a+round((center-a)/90)*90,w) for a,w in edges if distance(a,center)<3]
    return sum(a*w for a,w in selected)/sum(w for _,w in selected)%90


def _corners(runs):
    return [(cur['value'],prev['value']) if cur['vertical'] else (prev['value'],cur['value']) for prev,cur in zip(runs[-1:]+runs[:-1],runs)]


def _fit_ring(coords,simplify_m):
    xy=list(Polygon(coords).simplify(simplify_m,preserve_topology=True).exterior.coords);groups=[]
    # A long diagonal is a major corner, not a staircase to orthogonalize.
    if len(coords)<=10 and any(math.dist(a,b)>3.25 and min(abs(b[0]-a[0]),abs(b[1]-a[1]))>.4*max(abs(b[0]-a[0]),abs(b[1]-a[1])) for a,b in zip(xy,xy[1:])):
        return xy,[]
    for a,b in zip(xy,xy[1:]):
        dx,dy=b[0]-a[0],b[1]-a[1];length=math.hypot(dx,dy)
        if length<1e-8:continue
        vertical=abs(dy)>abs(dx);value=(a[0]+b[0])/2 if vertical else (a[1]+b[1])/2
        if groups and groups[-1]['vertical']==vertical:
            r=groups[-1];r['value']=(r['value']*r['weight']+value*length)/(r['weight']+length);r['weight']+=length
        else:groups.append(dict(vertical=vertical,value=value,weight=length))
    if len(groups)>1 and groups[0]['vertical']==groups[-1]['vertical']:
        a,b=groups[0],groups.pop();a['value']=(a['value']*a['weight']+b['value']*b['weight'])/(a['weight']+b['weight']);a['weight']+=b['weight']
    while len(groups)>=6:
        small=next((i for i,g in enumerate(groups) if g['weight']<1.5 and abs(groups[i-1]['value']-groups[(i+1)%len(groups)]['value'])<1.5),None)
        if small is None:break
        start=(small-1)%len(groups);groups=groups[start:]+groups[:start];a,b=groups[0],groups[2]
        merged=dict(vertical=a['vertical'],value=(a['value']*a['weight']+b['value']*b['weight'])/(a['weight']+b['weight']),weight=a['weight']+b['weight'])
        groups=[merged]+groups[3:]
    if len(groups)<4:return xy,[]
    return _corners(groups),groups


def fit_ground_body(geometry,imb,*,axis_degrees=None,simplify_m=.65,ground_baselines=(),allow_uncovered_imb=False,**kwargs):
    parts=[geometry] if geometry.geom_type=='Polygon' else [p for p in geometry.geoms if p.geom_type=='Polygon']
    if not parts:raise ValueError('POLYGON_BUILDING_REQUIRED')
    original_body=max(parts,key=lambda p:p.area);pruned=prune_thin_appendages(original_body);body=pruned['geometry'];axis=facade_axis(body) if axis_degrees is None else axis_degrees
    origin=body.centroid.coords[0];local=rotate(body,-axis,origin=origin)
    outer,runs=_fit_ring(local.exterior.coords,simplify_m)
    holes=[list(h.coords) if Polygon(h).area<1 else _fit_ring(h.coords,simplify_m)[0] for h in local.interiors];used=[]
    for baseline in ground_baselines:
        if not baseline.get('evidence'):raise ValueError('VISIBLE_GROUND_BASELINE_EVIDENCE_REQUIRED')
        line=rotate(LineString(baseline['coordinates']),-axis,origin=origin);a,b=line.coords
        vertical=abs(b[1]-a[1])>abs(b[0]-a[0]);value=(a[0]+b[0])/2 if vertical else (a[1]+b[1])/2
        candidates=[i for i,r in enumerate(runs) if r['vertical']==vertical]
        if not candidates:raise ValueError('BASELINE_REQUIRES_FACADE_REVIEW')
        i=min(candidates,key=lambda n:abs(runs[n]['value']-value));runs[i]['value']=value;used.append(deepcopy(baseline))
    fitted=Polygon(_corners(runs) if used else outer,holes)
    if not fitted.is_valid or fitted.is_empty:raise ValueError('FACADE_FIT_TOPOLOGY_REVIEW_REQUIRED')
    result=rotate(fitted,axis,origin=origin);covered=result.covers(imb) or result.distance(imb)<1e-8
    if not covered and not allow_uncovered_imb:raise ValueError('IMB_GROUND_BASELINE_REVIEW_REQUIRED')
    return dict(geometry=result,ledger=dict(axis_degrees=axis,discarded_detached_parts=len(parts)-1,
        discarded_detached_area_m2=sum(p.area for p in parts if p is not original_body),before_vertices=len(original_body.exterior.coords),
        pruned_attached_thin_area_m2=pruned['removed_area_m2'],
        after_vertices=len(result.exterior.coords),principal_area_before_m2=body.area,area_after_m2=result.area,
        imb_covered=covered,imb_gap_m=result.distance(imb),ground_baselines=used,pbo_used_to_extend_face=False,
        roof_to_ground_translation_inferred=False,pending=[] if covered else ['IMB_GROUND_BASELINE_REVIEW_REQUIRED']))


def reconstruct_plan_ground_footprints(surface,admission,*,config=None,source_refs=None):
    config=config or {};out=deepcopy(surface);ledger=[];faces={};pending=[];originals={};anchors={}
    for feature in out['layers']['buildings']:
        props=feature['properties'];code=props['CODE'];imb=shape(props['fixed_owner_reference']['analysis_geometry'])
        original=shape(feature['geometry'])
        originals[code]=original;anchors[code]=imb
        try:
            result=fit_ground_body(original,imb,axis_degrees=config.get('axis_overrides',{}).get(code),
                simplify_m=config.get('simplify_m',.65),ground_baselines=config.get('ground_baselines',{}).get(code,()),allow_uncovered_imb=True)
        except ValueError as exc:
            if str(exc)!='FACADE_FIT_TOPOLOGY_REVIEW_REQUIRED':raise
            parts=[original] if original.geom_type=='Polygon' else list(original.geoms);body=max(parts,key=lambda p:p.area)
            proposed=body.simplify(config.get('simplify_m',.65),preserve_topology=True)
            result=dict(geometry=proposed,ledger=dict(axis_degrees=facade_axis(body),discarded_detached_parts=len(parts)-1,
                discarded_detached_area_m2=sum(p.area for p in parts if p is not body),before_vertices=len(body.exterior.coords),after_vertices=len(proposed.exterior.coords),
                principal_area_before_m2=body.area,area_after_m2=proposed.area,imb_covered=proposed.covers(imb),imb_gap_m=proposed.distance(imb),
                pbo_used_to_extend_face=False,roof_to_ground_translation_inferred=False,pending=[str(exc)],method='TOPOLOGY_PRESERVING_PREVIEW_ONLY'))
        feature['geometry']=mapping(result['geometry']);faces[code]=result['geometry']
        if code in config.get('preserve_pending_owners',[]):
            parts=[original] if original.geom_type=='Polygon' else list(original.geoms)
            pruned=prune_thin_appendages(max(parts,key=lambda p:p.area),maximum_width_m=config.get('thin_appendage_width_overrides',{}).get(code,.3))
            faces[code]=pruned['geometry'].simplify(config.get('simplify_m',.65),preserve_topology=True);feature['geometry']=mapping(faces[code])
            result['ledger']['pruned_attached_thin_area_m2']=pruned['removed_area_m2']
            result['ledger']['after_vertices']=len(faces[code].exterior.coords)
            result['ledger']['pending'].append('NEW_FACADE_OUTER_JOINT_IMAGE_REVIEW_REQUIRED')
        props['ground_footprint_research']=dict(method='CONTINUOUS_FACADE_RUN_FIT',source_refs=deepcopy(source_refs or []),requires_image_review=True)
        ledger.append(dict(owner=code,**result['ledger']));pending.extend(dict(owner=code,reason=r) for r in result['ledger']['pending'])
    paired=[];cores=surface['layers'].get('shared_boundary_corridors',[]);joint_facades=[]
    for core in cores:
        owners=core['properties'].get('owners',[])
        if len(owners)!=2 or any(o not in faces for o in owners):continue
        a,b=owners
        if a in config.get('preserve_pending_owners',[]) or b in config.get('preserve_pending_owners',[]):
            joint_facades.append(dict(owners=owners,status='PENDING_EXPLICIT_FRONTAGE_LOCATION'));continue
        line=shape(core['geometry'])
        if line.geom_type!='LineString' or line.length<.3:continue
        try:
            ga=align_facade_to_line(faces[a],line,anchors[a]);gb=align_facade_to_line(faces[b],line,anchors[b])
            ga=snap(ga,gb,1e-7);gb=snap(gb,ga,1e-7)
        except ValueError as exc:
            joint_facades.append(dict(owners=owners,status='LOCATION_REVIEW_REQUIRED',reason=str(exc)));continue
        if not ga.is_valid or not gb.is_valid:continue
        faces[a],faces[b]=ga,gb
        joint_facades.append(dict(owners=owners,status='COHERENT_SHARED_FACADE_PROPOSAL',divider=mapping(line),maximum_endpoint_adjustment_m=.75,source_role='RESEARCH_LOCATION_PRIOR_NOT_SURVEY',requires_image_review=True))
    for _ in range(3):
        changed=False;codes=list(faces)
        for i,a in enumerate(codes):
            for b in codes[i+1:]:
                overlap=faces[a].intersection(faces[b])
                if overlap.area<=1e-6:continue
                if a in config.get('preserve_pending_owners',[]) or b in config.get('preserve_pending_owners',[]):continue
                lines=[]
                for core in cores:
                    if set(core['properties'].get('owners',[]))=={a,b}:
                        g=shape(core['geometry'])
                        lines.extend([g] if g.geom_type=='LineString' else list(g.geoms))
                if not lines:
                    # Existing owner walls are a location prior, never surveyed truth.
                    for code in (a,b):
                        g=originals[code];g=max(g.geoms,key=lambda p:p.area) if g.geom_type=='MultiPolygon' else g
                        xy=list(g.exterior.coords)
                        lines.extend(LineString([u,v]) for u,v in zip(xy,xy[1:]) if math.dist(u,v)>2)
                    lines.sort(key=lambda g:g.distance(overlap.centroid))
                else:lines.sort(key=lambda g:-g.length)
                for line in lines:
                    try:
                        aa=anchors[a] if faces[a].contains(anchors[a]) else faces[a].representative_point()
                        bb=anchors[b] if faces[b].contains(anchors[b]) else faces[b].representative_point()
                        ga,gb=partition_paired_bodies(faces[a],faces[b],line,aa,bb)
                    except ValueError:continue
                    if ga.geom_type!='Polygon' or gb.geom_type!='Polygon':continue
                    faces[a],faces[b]=ga,gb;changed=True
                    paired.append(dict(owners=[a,b],divider=mapping(line),union_preserved=True,overlap_before_m2=overlap.area,source='CURRENT_SHARED_WALL_RESEARCH_PRIOR',requires_image_review=True));break
        if not changed:break
    reconciled=reconcile_face_coverage(faces,anchors,simplify_m=.5,protected_owners=config.get('preserve_pending_owners',()))
    faces=reconciled['faces']
    for feature in out['layers']['buildings']:feature['geometry']=mapping(faces[feature['properties']['CODE']])
    overlaps=[];codes=list(faces)
    for i,a in enumerate(codes):
        for b in codes[i+1:]:
            area=faces[a].intersection(faces[b]).area
            if area>1e-6:overlaps.append(dict(owners=[a,b],area_m2=area))
    pending.extend(dict(reason='PAIRED_FACADE_OWNERSHIP_REVIEW_REQUIRED',**row) for row in overlaps)
    for feature in out['layers'].get('shared_boundary_source_roofs',[]):
        code=feature.get('properties',{}).get('CODE')
        if code in faces:feature['geometry']=mapping(faces[code])
    shared=[]
    for i,a in enumerate(codes):
        for b in codes[i+1:]:
            common=faces[a].boundary.intersection(faces[b].boundary)
            lines=[common] if common.geom_type=='LineString' else list(common.geoms) if common.geom_type=='MultiLineString' else []
            for j,line in enumerate(lines):
                if line.length>.3:
                    prior=next((core for core in cores if set(core['properties'].get('owners',[]))=={a,b}),None)
                    props=deepcopy(prior['properties']) if prior else {}
                    identifier=f'GROUND:{a}:{b}:{j}'
                    props.update(CODE=identifier,id=identifier,owners=[a,b],geometry_role='RECONSTRUCTED_GROUND_SHARED_BOUNDARY_REQUIRES_REVIEW',shared_wall_geometry=mapping(line),status='RESEARCH_GEOMETRY_REQUIRES_FRESH_ADMISSION',requires_review=True,field_verified=False,ground_wall_verified=False,source_refs=deepcopy(source_refs or []))
                    if not prior:props['requires_group_authorization_review']=True
                    shared.append(dict(type='Feature',geometry=mapping(line),properties=props))
    out['layers']['shared_boundary_corridors']=shared
    pbo_reviews=[]
    for feature in out['layers']['buildings']:
        owner=feature['properties']['CODE']
        for pbo in feature['properties'].get('source_pbos',[]):
            point=shape(pbo['geometry'])
            for foreign,g in faces.items():
                if foreign!=owner and g.contains(point):
                    depth=point.distance(g.boundary)
                    exception=next((e for e in surface.get('routing_policy',{}).get('fixed_entry_endpoint_exceptions',[]) if e.get('authorization')=='USER_CONFIRMED' and e.get('owner')==owner and e.get('foreign_building')==foreign and shape(e['target']).distance(point)<.001),None)
                    allowed=exception.get('max_depth_m',0) if exception else 0
                    row=dict(owner=owner,pbo=pbo.get('CODE'),foreign_owner=foreign,foreign_depth_m=depth,previous_foreign_depth_m=point.distance(originals[foreign].boundary) if originals[foreign].contains(point) else 0,
                        authorized_depth_m=allowed,target_geometry=deepcopy(pbo['geometry']),fixed_point_moved=False,admission_blocked=depth>allowed+.001)
                    pbo_reviews.append(row)
                    if row['admission_blocked']:pending.append(dict(reason='FIXED_PBO_FOREIGN_FACE_REVIEW_REQUIRED',**row))
    for row in ledger:
        g=faces[row['owner']];original=originals[row['owner']]
        row['final_vertices']=len(g.exterior.coords);row['final_area_m2']=g.area
        row['final_boundary_hausdorff_m']=g.boundary.hausdorff_distance(max([original] if original.geom_type=='Polygon' else list(original.geoms),key=lambda p:p.area).boundary)
        row['final_imb_covered']=g.covers(anchors[row['owner']]) or g.distance(anchors[row['owner']])<1e-8
        row['final_imb_gap_m']=g.distance(anchors[row['owner']])
    out['surface_admission_status']='PLAN_GROUND_FOOTPRINT_REVIEW_REQUIRED'
    out['ground_footprint_review']=dict(status='REVIEW_REQUIRED',pending=pending,old_admission_reusable=False,graph_generation_allowed=False,fresh_admission_required=True,
        prior_shared_core_registry_reusable=False,whole_facade_short_step_research_limit_m=1.5)
    all_polygons=all(g.geom_type=='Polygon' and g.is_valid for g in faces.values())
    all_covered=all(g.covers(anchors[o]) or g.distance(anchors[o])<1e-8 for o,g in faces.items())
    validation=dict(one_polygon_per_imb=all_polygons and all_covered and len(faces)==config.get('expected_buildings',51),one_connected_polygon_per_owner=all_polygons,
        building_count=len(faces),expected_buildings=config.get('expected_buildings',51),all_imb_covered=all_covered,
        overlaps=overlaps,eligible_for_fresh_admission=not pending,fixed_assets_unchanged=True)
    return dict(design_surfaces=out,building_faces=faces,shared_cores=shared,ledger=ledger,joint_facade_ledger=joint_facades,paired_facade_ledger=paired,coverage_ledger=reconciled['ledger'],validation=validation,
        pending_fixed_pbo_reviews=pbo_reviews,fixed_assets=deepcopy(admission['fixed_assets']))


def run_ground_request(request,*,admission_builder=None):
    """PREPARE CLI adapter. Pending geometry is exported, never sealed as a graph."""
    import json,hashlib,sys,time,shutil
    from pathlib import Path
    started=time.perf_counter();source=Path(request['input_directory']).resolve();output=Path(request['output_directory']).resolve()
    if source==output or source in output.parents:raise ValueError('GROUND_OUTPUT_MUST_NOT_OVERWRITE_INPUT')
    output.mkdir(parents=True,exist_ok=True)
    read=lambda p:json.loads(p.read_text('utf-8-sig'))
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    sp=source/'design-surfaces.json';ap=source/'admission.json';bp=Path(request['buildings_file']).resolve()
    surface=read(sp);previous=read(ap);read(bp)
    preview=source/'design-surfaces-review-required.json'
    if previous.get('status')=='BLOCKED' and preview.is_file():
        surface=read(preview)
    bound=[sp,ap,bp]+([preview] if previous.get('status')=='BLOCKED' and preview.is_file() else [])+([source/'record.json'] if (source/'record.json').exists() else [])
    refs=[dict(provider='PLAN_GROUND_FOOTPRINT_FROZEN_INPUT',path=str(p),sha256=digest(p)) for p in bound]
    config=deepcopy(request.get('config',{}))
    for ref in config.get('source_refs',[]):
        path=Path(ref['path'])
        if not path.is_file() or digest(path)!=ref['sha256']:raise ValueError('GROUND_EVIDENCE_BYTES_DO_NOT_MATCH')
        refs.append(deepcopy(ref))
    result=reconstruct_plan_ground_footprints(surface,previous,config=config,source_refs=refs)
    new=result['design_surfaces'];record=read(source/'record.json') if (source/'record.json').exists() else dict(crs=surface['crs'],layers={})
    if not record.get('layers'):
        for entry in previous.get('provenance',[]):
            if entry.get('input_layer') and entry.get('analysis_geometry'):
                props=deepcopy(entry.get('source_properties',{}));props['geometry_crs']=surface['crs']
                record.setdefault('layers',{}).setdefault(entry['input_layer'],[]).append(dict(type='Feature',properties=props,geometry=deepcopy(entry['analysis_geometry'])))
    record['crs']=surface['crs'];layers=record.setdefault('layers',{})
    layers['building_ownership_envelopes']=deepcopy(new['layers']['buildings'])
    layers['building_ground_research']=deepcopy(new['layers'].get('obstacles_static',[]))
    layers['roads_ground_research']=deepcopy(new['layers'].get('roads',[]))
    layers['design_scope']=deepcopy(new['layers'].get('design_scope',[]))
    layers['unknown_ground']=[deepcopy(f) for f in new['layers'].get('unknown_ground',[]) if not shape(f['geometry']).is_empty]
    layers['routing_surface_candidates']=deepcopy(new['layers'].get('routing_surface_candidates',[]))
    for key in ('building_ownership_envelopes','design_scope','routing_surface_candidates'):
        for feature in layers[key]:
            properties=feature.setdefault('properties',{});properties.setdefault('source_refs',[]).extend(refs);properties['geometry_crs']=surface['crs']
    if admission_builder is None:
        sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'project'))
        from cad2gis.design.multisource_surface_contract import build_surface_admission
        admission_builder=build_surface_admission
    admission=admission_builder(record,project_id=request['project_id'],fixed_assets=deepcopy(result['fixed_assets']),accepted_research_assumptions=request.get('accepted_research_assumptions',False))
    details=deepcopy(new['ground_footprint_review']['pending'])
    if request.get('project_id')=='Plan' and not config.get('confirmed_current_ground_partition'):
        details.append(dict(reason='PLAN_0008_0009_NEW_GROUND_FRONTAGE_OUTER_JOINT_REVIEW_REQUIRED',confirmed_direction_deg=140.2440362867,old_outer_joint_not_reused_as_new_ground_fact=True))
    inherited=previous.get('blocking_reasons',[])
    if previous.get('status')=='BLOCKED' and not inherited:inherited=['UPSTREAM_UNEXPLAINED_GEOMETRY_BLOCK']
    reasons=list(admission.get('blocking_reasons',[]))+list(inherited);reasons.extend(dict.fromkeys(row['reason'] for row in details))
    admission['blocking_reasons']=list(dict.fromkeys(reasons));review=bool(admission['blocking_reasons'])
    if review:admission['status']='BLOCKED';new['surface_admission_status']='BLOCKED'
    else:new['surface_admission_status']=admission['status']
    new['ground_footprint_review'].update(pending=details,graph_generation_allowed=not review,fresh_admission_required=review)
    admission['ground_footprint_review']=deepcopy(new['ground_footprint_review']);admission['design_surfaces']=deepcopy(new)
    admission['upstream_boundary_review']=dict(status=previous.get('status'),
        blocking_reasons=deepcopy(inherited),boundary_regularization_receipt=deepcopy(previous.get('boundary_regularization_receipt')))
    for key in ('shared_boundary_corridors','shared_boundary_source_roofs'):
        admission.setdefault('layers',{})[key]=deepcopy(new['layers'].get(key,[]))
    receipt=dict(schema='cad2gis.plan_ground_footprints.v1',status='REVIEW_REQUIRED' if review else 'REVALIDATED_RESEARCH',review_required=review,
        project_id=request['project_id'],validation=result['validation'],ledger=result['ledger'],joint_facade_ledger=result['joint_facade_ledger'],coverage_ledger=result['coverage_ledger'],
        blocking_details=details,blocking_reasons=admission['blocking_reasons'],pending_fixed_pbo_reviews=result['pending_fixed_pbo_reviews'],
        input_sha256={str(p):digest(p) for p in bound},module_sha256=digest(Path(__file__)),fixed_assets_moved=False,
        fixed_indoor_contracts_changed=False,source_roof_height_inferred=False,engineering_roof_route_tolerance_m=0,historical_admission_reused=False,elapsed_seconds=time.perf_counter()-started)
    def write(name,value):
        path=output/name;temporary=path.with_suffix(path.suffix+'.tmp');temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf8');temporary.replace(path)
    receipt['source_refs']=deepcopy(refs)
    copied=[]
    for path in source.rglob('*'):
        if not path.is_file() or 'proof' in path.name.lower() or path.name in {'record.json','admission.json','design-surfaces.json'}:continue
        relative=path.relative_to(source)
        if any(part in {'graph','snapshot','delivery','logs','prepared'} for part in relative.parts) or path.suffix.lower() in {'.tif','.tiff','.qgz','.gpkg'} or path.stat().st_size>10_000_000:continue
        dest=output/relative;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dest);copied.append(str(relative))
    receipt['upstream_auxiliary_private_copies']=copied
    write('record.json',record);write('admission.json',admission);write('design-surfaces.json',new);write('plan-ground-footprints-ledger.json',receipt)
    if review:write('design-surfaces-review-required.json',new)
    return receipt


def main(argv=None):
    import sys,json
    from pathlib import Path
    sys.stdout.reconfigure(encoding='utf8');args=sys.argv[1:] if argv is None else argv
    if len(args)!=1:raise ValueError('USAGE: plan_ground_footprints.py request.json')
    request=json.loads(Path(args[0]).read_text('utf-8-sig'));receipt=run_ground_request(request)
    print(json.dumps({k:receipt[k] for k in ('status','review_required','project_id','elapsed_seconds')},ensure_ascii=False),flush=True)
    # A completed research stage can feed the display-only three-class stage.
    # The downstream seal/graph gate MUST require admission.status ADMITTED_RESEARCH.
    return 0


if __name__=='__main__':raise SystemExit(main())
