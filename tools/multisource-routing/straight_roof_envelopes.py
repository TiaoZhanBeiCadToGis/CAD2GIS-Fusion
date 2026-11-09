"""Fit bounded, outward straight walls while retaining real concave corners.

The reference provides the facade corner sequence. Evidence vertices determine
outward support lines. This is a research outline, never a surveyed footprint.
"""
import math
from copy import deepcopy
from shapely.geometry import Point,LineString,Polygon,MultiPoint,shape,mapping
from shapely.ops import unary_union,split


def is_building_only_road_reclip(old_road,new_road,old_buildings,new_buildings):
    return (new_road.difference(old_road).area<=1e-6 and
            old_road.difference(new_road).difference(new_buildings.difference(old_buildings)).area<=1e-6)


def fit_straight_envelope(observed,reference,*,max_offset_m=.75,extra_observed_points=()):
    if not 0<max_offset_m<=2:raise ValueError('BOUNDED_WALL_EVIDENCE_REQUIRED')
    if reference.geom_type!='Polygon' or not reference.is_valid:raise ValueError('SINGLE_REFERENCE_CORNER_SEQUENCE_REQUIRED')
    xy=list(reference.exterior.coords)[:-1]
    changed=True
    while changed and len(xy)>3:
        changed=False
        for i,b in enumerate(xy):
            a,c=xy[i-1],xy[(i+1)%len(xy)];u=(b[0]-a[0],b[1]-a[1]);v=(c[0]-b[0],c[1]-b[1]);scale=math.hypot(*u)*math.hypot(*v)
            if scale<1e-10 or (u[0]*v[0]+u[1]*v[1]>0 and abs(u[0]*v[1]-u[1]*v[0])<=scale*1e-5):
                xy.pop(i);changed=True;break
    origin=reference.centroid
    local=[(x-origin.x,y-origin.y) for x,y in xy]
    ccw=reference.exterior.is_ccw
    edges=[]
    for a,b in zip(local,local[1:]+local[:1]):
        dx,dy=b[0]-a[0],b[1]-a[1];length=math.hypot(dx,dy)
        if length<1e-5:raise ValueError('REFERENCE_WALL_TOO_SHORT')
        normal=(dy/length,-dx/length) if ccw else (-dy/length,dx/length)
        edges.append(dict(line=LineString([a,b]),normal=normal,offset=normal[0]*a[0]+normal[1]*a[1]))
    parts=[observed] if observed.geom_type=='Polygon' else list(observed.geoms)
    samples=[(x-origin.x,y-origin.y) for part in parts for x,y in part.exterior.coords]
    samples.extend((p.x-origin.x,p.y-origin.y) for p in extra_observed_points)
    for sample in samples:
        distances=[e['line'].distance(Point(sample)) for e in edges];nearest=min(distances)
        for edge,distance in zip(edges,distances):
            if distance>nearest+1e-7:continue
            n=edge['normal'];edge['offset']=max(edge['offset'],n[0]*sample[0]+n[1]*sample[1])
    shifts=[]
    for edge,a in zip(edges,local):
        n=edge['normal'];shift=edge['offset']-n[0]*a[0]-n[1]*a[1];shifts.append(shift)
        if shift>max_offset_m+1e-7:raise ValueError('WALL_EVIDENCE_OFFSET_EXCEEDED:'+str(shift))
    output=[]
    for previous,current in zip(edges[-1:]+edges[:-1],edges):
        a,b=previous['normal'],current['normal'];c,d=previous['offset'],current['offset'];det=a[0]*b[1]-a[1]*b[0]
        if abs(det)<1e-5:raise ValueError('REFERENCE_CONSECUTIVE_WALLS_PARALLEL')
        output.append(((c*b[1]-a[1]*d)/det+origin.x,(a[0]*d-c*b[0])/det+origin.y))
    result=Polygon(output,[list(r.coords) for r in reference.interiors])
    if not result.is_valid or result.is_empty:raise ValueError('STRAIGHT_WALL_FIT_INVALID')
    removed=observed.difference(result).area
    if removed>1e-6:raise ValueError('STRAIGHT_WALL_FIT_WOULD_REMOVE_OBSERVED_ROOF:'+str(removed))
    if any(not result.buffer(1e-7).covers(p) for p in extra_observed_points):raise ValueError('OBSERVED_ROOF_POINT_EXCLUDED')
    return dict(geometry=result,proof=dict(status='RESEARCH_OUTLINE_FITTED',wall_count=len(output),
        maximum_outward_evidence_offset_m=max(shifts),wall_offsets_m=shifts,
        before_vertices=sum(len(g.exterior.coords)-1 for g in parts),after_vertices=len(output),
        observed_roof_removed_m2=removed,added_research_area_m2=result.difference(observed).area,
        reference_corner_sequence_preserved=True,reference_holes_preserved=True,
        fixed_equipment_moved=False,engineering_tolerance_changed=False,ground_wall_verified=False))


def join_confirmed_facades(a,b,*,maximum_reference_gap_m=10.):
    """Fill only a confirmed missing attachment between two facing facades."""
    if a.distance(b)>maximum_reference_gap_m:raise ValueError('CONFIRMED_FACADE_GAP_REQUIRES_REVIEW')
    dx,dy=b.centroid.x-a.centroid.x,b.centroid.y-a.centroid.y;length=math.hypot(dx,dy)
    if length<1e-5:raise ValueError('CONFIRMED_FACADE_DIRECTION_AMBIGUOUS')
    toward=(dx/length,dy/length)
    def facing(g,direction):
        xy=list(g.exterior.coords);rows=[]
        for p,q in zip(xy,xy[1:]):
            dx,dy=q[0]-p[0],q[1]-p[1];length=math.hypot(dx,dy)
            if length<5:continue
            normal=(dy/length,-dx/length) if g.exterior.is_ccw else (-dy/length,dx/length)
            if sum(normal[i]*direction[i] for i in [0,1])<.9:continue
            rows.append((sum((p[i]+q[i])/2*direction[i] for i in [0,1]),p,q,normal))
        if not rows:raise ValueError('CONFIRMED_FACING_FACADE_NOT_FOUND')
        return max(rows)
    fa,fb=facing(a,toward),facing(b,(-toward[0],-toward[1]));normal=fa[3]
    offset=sum(sum(normal[i]*(row[1][i]+row[2][i])/2 for i in [0,1]) for row in [fa,fb])/2
    bridge=MultiPoint([fa[1],fa[2],fb[1],fb[2]]).convex_hull
    combined=unary_union([a,b,bridge])
    if combined.geom_type!='Polygon' or not combined.is_valid:raise ValueError('CONFIRMED_ATTACHMENT_NOT_CONTINUOUS')
    center=combined.centroid;shift=offset-normal[0]*center.x-normal[1]*center.y;x,y=center.x+shift*normal[0],center.y+shift*normal[1]
    cutter=LineString([(x-normal[1]*1000,y+normal[0]*1000),(x+normal[1]*1000,y-normal[0]*1000)])
    parts=list(split(combined,cutter).geoms);result=[]
    for old in [a,b]:
        eligible=[p for p in parts if p.covers(old.representative_point())]
        if len(eligible)!=1 or old.difference(eligible[0]).area>1e-6:raise ValueError('CONFIRMED_ATTACHMENT_CUTS_EXISTING_ROOF')
        result.append(eligible[0])
    left,right=result;common=left.boundary.intersection(right.boundary)
    if common.length<1 or left.intersection(right).area>1e-6:raise ValueError('CONFIRMED_SHARED_WALL_INVALID')
    return left,right,dict(common_boundary_geometry=mapping(common),common_boundary_length_m=common.length,
        added_attachment_geometry=mapping(bridge.difference(a.union(b))),
        position_basis='RESEARCH_MIDLINE_BETWEEN_CONFIRMED_ADJACENT_FACADES',
        shared_wall_position_surveyed=False,public_passage_created=False,old_roofs_removed_m2=0)


def repair_research_facades(surface,config):
    """Explicitly configured boundary stage; failure stops admission."""
    result=deepcopy(surface);features={f['properties']['CODE']:f for f in result['layers']['buildings']}
    originals={c:shape(f['geometry']) for c,f in features.items()};ledger=[];changed=set()
    pairs=config.get('confirmed_adjacencies',[])
    forced={owner for item in pairs for owner in item['owners']}
    for code,f in features.items():
        old=originals[code];parts=[old] if old.geom_type=='Polygon' else list(old.geoms)
        if code not in forced and old.geom_type=='Polygon' and len(old.exterior.coords)<=20:continue
        reference=shape(f['properties'].get('latest_roof_reference_geometry',f['geometry']))
        try:
            fitted=fit_straight_envelope(old,reference,max_offset_m=config.get('max_outward_evidence_m',2.))
            template_basis='SOURCE_INTERPRETED_REAL_CORNERS'
        except ValueError:
            # Close 2.5cm numerical slits in the template only; every original
            # vertex is still included in the coverage check and support fit.
            main=max(parts,key=lambda p:p.area)
            reference=main.buffer(.025,join_style=2).buffer(-.025,join_style=2).simplify(.65)
            fitted=fit_straight_envelope(old,reference,max_offset_m=config.get('max_outward_evidence_m',2.))
            template_basis='NOISE_CLEANED_LOCAL_CORNER_SEQUENCE'
        candidate=fitted['geometry']
        for other,neighbor in originals.items():
            if other==code or candidate.intersection(neighbor).area<1e-6:continue
            common=old.boundary.intersection(neighbor.boundary)
            lines=[common] if common.geom_type=='LineString' else [g for g in getattr(common,'geoms',[]) if g.geom_type=='LineString']
            lines=[g for g in lines if g.length>1]
            if not lines:
                candidate=candidate.difference(neighbor)
            else:
                edge=max(lines,key=lambda g:g.length);p,q=edge.coords[0],edge.coords[-1];dx,dy=q[0]-p[0],q[1]-p[1];length=math.hypot(dx,dy);x,y=(p[0]+q[0])/2,(p[1]+q[1])/2
                cutter=LineString([(x-dx/length*1000,y-dy/length*1000),(x+dx/length*1000,y+dy/length*1000)])
                choices=[g for g in split(candidate,cutter).geoms if old.difference(g).area<1e-6 and g.intersection(neighbor).area<1e-6]
                if len(choices)!=1:raise ValueError('FACADE_SHARED_OWNERSHIP_REVIEW:'+code)
                candidate=choices[0]
            if candidate.geom_type!='Polygon' or not candidate.is_valid or old.difference(candidate).area>1e-6:raise ValueError('FACADE_NEIGHBOR_CLIP_REVIEW:'+code)
        f['geometry']=mapping(candidate);changed.add(code)
        ledger.append(dict(owner=code,operation='OUTWARD_STRAIGHT_FACADE_FIT',corner_template_basis=template_basis,**fitted['proof']))
    for item in pairs:
        if item.get('no_public_gap') is not True or item.get('authorization')!='USER_CONFIRMED_ADJACENCY':raise ValueError('EXPLICIT_ADJACENCY_CONFIRMATION_REQUIRED')
        a,b=item['owners']
        if a not in features or b not in features:raise ValueError('CONFIRMED_BUILDING_OWNER_MISSING')
        left,right,proof=join_confirmed_facades(shape(features[a]['geometry']),shape(features[b]['geometry']),maximum_reference_gap_m=item.get('maximum_reference_gap_m',10.))
        features[a]['geometry']=mapping(left);features[b]['geometry']=mapping(right);changed.update((a,b))
        ledger.append(dict(owners=[a,b],operation='USER_CONFIRMED_ADJACENT_NO_PUBLIC_GAP',**proof))
    codes=list(features)
    for i,a in enumerate(codes):
        ga=shape(features[a]['geometry'])
        if ga.geom_type!='Polygon' or not ga.is_valid or originals[a].difference(ga).area>1e-6:raise ValueError('FINAL_STRAIGHT_FACADE_REVIEW:'+a)
        for b in codes[i+1:]:
            if ga.intersection(shape(features[b]['geometry'])).area>1e-6:raise ValueError('STRAIGHT_FACADE_OWNER_OVERLAP:'+a+':'+b)
    return dict(surface=result,ledger=ledger,changed_owners=sorted(changed))
