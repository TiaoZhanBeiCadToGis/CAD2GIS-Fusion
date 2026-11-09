"""User-authorized simple reference surfaces, with fixed-point mechanical checks.

Only geometry fitting and reference admission run here, never a network solve.
No fixed telecom point, source indoor geometry, capacity or demand is changed.
"""
from copy import deepcopy
from itertools import combinations
import math,json,hashlib,sys,time
from pathlib import Path
from shapely.geometry import Point,Polygon,LineString,MultiPoint,mapping,shape,GeometryCollection,box
from shapely.ops import unary_union,nearest_points,snap,transform,split
from shapely.affinity import rotate,affine_transform
from pyproj import Transformer


def _principal(g):
    parts=[g] if g.geom_type=='Polygon' else [p for p in g.geoms if p.geom_type=='Polygon']
    if not parts:raise ValueError('PRIMITIVE_SOURCE_POLYGON_REQUIRED')
    return max(parts,key=lambda p:p.area)


def _xy(g):
    return list(g.exterior.coords)[:-1] if g.geom_type=='Polygon' else list(g.coords)


def _dot(n,p):return n[0]*p[0]+n[1]*p[1]


def _clip(poly,n,c):
    xy=list(poly.exterior.coords)[:-1];result=[]
    for a,b in zip(xy,xy[1:]+xy[:1]):
        da,db=_dot(n,a)-c,_dot(n,b)-c;ia,ib=da<=1e-9,db<=1e-9
        if ia:result.append(a)
        if ia!=ib:
            t=da/(da-db);result.append((a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])))
    if len(result)<3:return GeometryCollection()
    return Polygon(result)


def _anchors(feature):
    p=feature['properties'];imb=shape(p['fixed_owner_reference']['analysis_geometry']);points=[imb]
    rows=p.get('source_pbos') or p.get('source_building_contract',{}).get('slots',[])
    points.extend(shape(r['geometry']) for r in rows if r.get('geometry'))
    return points


def _axis(roof):
    xy=list(roof.minimum_rotated_rectangle.exterior.coords);a,b=max(zip(xy,xy[1:]),key=lambda pair:math.dist(*pair))
    return round((math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))%90)*2)/2


def _separator(points_a,points_b,roof_a,roof_b,axes,forced=None):
    ha,hb=MultiPoint(points_a).convex_hull,MultiPoint(points_b).convex_hull
    if ha.intersects(hb):raise ValueError('FIXED_OWNER_ANCHOR_HULLS_INTERSECT')
    a,b=nearest_points(ha,hb);distance=a.distance(b);fallback=((b.x-a.x)/distance,(b.y-a.y)/distance)
    directions=[forced] if forced else [(math.cos(math.radians(t)),math.sin(math.radians(t))) for axis in axes for t in (axis,axis+90)]
    valid=[]
    for n in directions+[fallback] if not forced else directions:
        pa=[_dot(n,p.coords[0]) for p in points_a];pb=[_dot(n,p.coords[0]) for p in points_b]
        if sum(pb)/len(pb)<sum(pa)/len(pa):n=(-n[0],-n[1]);pa=[-v for v in pa];pb=[-v for v in pb]
        low,high=max(pa),min(pb);gap=high-low
        if gap>1e-6:valid.append((gap,n,low,high))
    if not valid:raise ValueError('FIXED_OWNER_POINTS_NOT_SEPARABLE_IN_REQUIRED_DIRECTION')
    # Prefer the source facade axes whenever they separate the point clusters.
    if not forced and len(valid)>1:valid=valid[:-1] or valid
    gap,n,low,high=max(valid,key=lambda row:row[0]);margin=min(.05,gap*.2)
    common=roof_a.boundary.intersection(roof_b.boundary)
    target=_dot(n,common.representative_point().coords[0]) if forced and common.length>.1 else (max(_dot(n,p) for p in _xy(roof_a))+min(_dot(n,p) for p in _xy(roof_b)))/2
    offset=min(high-margin,max(low+margin,target))
    return n,offset,dict(anchor_gap_m=gap,reference_offset=target,chosen_offset=offset,position_adjusted_to_fixed_ownership=True)


def _initial_rectangle(roof,reference,points,axis,wall=None):
    u=(math.cos(math.radians(axis)),math.sin(math.radians(axis)));v=(-u[1],u[0]);origin=points[0].coords[0]
    coordinates=[(_dot(u,(x-origin[0],y-origin[1])),_dot(v,(x-origin[0],y-origin[1]))) for x,y in _xy(roof)]
    sx=max(x for x,y in coordinates)-min(x for x,y in coordinates);sy=max(y for x,y in coordinates)-min(y for x,y in coordinates)
    ratio=sx/sy;width=math.sqrt(roof.area*ratio);height=math.sqrt(roof.area/ratio)
    fixed=[(_dot(u,(p.x-origin[0],p.y-origin[1])),_dot(v,(p.x-origin[0],p.y-origin[1]))) for p in points]
    xmin,xmax=min(p[0] for p in fixed)-.1,max(p[0] for p in fixed)+.1;ymin,ymax=min(p[1] for p in fixed)-.1,max(p[1] for p in fixed)+.1
    width=max(width,xmax-xmin);height=max(height,ymax-ymin)
    cp=(reference.centroid.x-origin[0],reference.centroid.y-origin[1]);cx=min(xmin+width/2,max(xmax-width/2,_dot(u,cp)));cy=min(ymin+height/2,max(ymax-height/2,_dot(v,cp)))
    left,right=cx-width/2,cx+width/2
    if wall:
        n,c=wall;at=(c-_dot(n,origin))/(_dot(n,u));positive=_dot(n,u)>0
        if positive:right=at;left=right-max(width,right-xmin)
        else:left=at;right=left+max(width,xmax-left)
    bottom,top=cy-height/2,cy+height/2
    return Polygon([(origin[0]+x*u[0]+y*v[0],origin[1]+x*u[1]+y*v[1]) for x,y in [(left,bottom),(right,bottom),(right,top),(left,top)]])


def _few_vertices(poly,points):
    # Removing a convex vertex is an inward cut: it cannot create overlap.
    xy=list(poly.exterior.coords)[:-1];changed=True
    while changed and len(xy)>3:
        changed=False
        for i,p in enumerate(xy):
            a=xy[i-1];b=xy[(i+1)%len(xy)];cross=abs((p[0]-a[0])*(b[1]-p[1])-(p[1]-a[1])*(b[0]-p[0]))
            if cross<1e-7:xy.pop(i);changed=True;break
    poly=Polygon(xy)
    if len(xy)<=4:return poly,None
    best=None
    for k in (4,3):
        for selected in combinations(xy,k):
            candidate=Polygon(selected)
            if candidate.is_valid and all(candidate.covers(p) for p in points) and (best is None or candidate.area>best.area):best=candidate
    if best is not None and best.area>=poly.area*.6:return best,'INSCRIBED_SIMPLE_RESEARCH_ADJUSTMENT'
    return poly,'FIXED_ANCHORS_REQUIRE_FEW_VERTEX_EXCEPTION'


def fit_owner_primitives(features,*,protected_open=(),road_obstacles=(),b_frontage_degrees=140.2440362867):
    copied=deepcopy(features);points={};roofs={};reference={};axes={};planes={};separators=[]
    for f in copied:
        code=f['properties']['CODE'];points[code]=_anchors(f);roofs[code]=_principal(shape(f['properties'].get('latest_roof_reference_geometry',f['geometry'])));reference[code]=_principal(shape(f['geometry']));axes[code]=_axis(roofs[code]);planes[code]=[]
    join_points={code:[] for code in points};shared_pairs=[]
    codes=list(points);b_pair={'JAD-MAR-BAT-0008','JAD-MAR-BAT-0009'};b_walls={}
    # One facade frame for each originally attached row. This removes
    # raster-angle noise without merging ownership IDs or filling courtyards.
    adjacency={code:set() for code in codes}
    for a,b in combinations(codes,2):
        if roofs[a].boundary.intersection(roofs[b].boundary).length>.3:adjacency[a].add(b);adjacency[b].add(a)
    remaining=set(codes)
    while remaining:
        component={remaining.pop()};stack=list(component)
        while stack:
            for other in adjacency[stack.pop()]:
                if other not in component:component.add(other);remaining.discard(other);stack.append(other)
        ordered=sorted(axes[code] for code in component);axis=ordered[len(ordered)//2]
        if b_pair<=component:axis=b_frontage_degrees%90
        for code in component:axes[code]=axis
    if b_pair<=set(codes):
        for code in b_pair:axes[code]=b_frontage_degrees
    for i,a in enumerate(codes):
        for b in codes[i+1:]:
            forced=(math.cos(math.radians(b_frontage_degrees)),math.sin(math.radians(b_frontage_degrees))) if {a,b}==b_pair else None
            prior_common=roofs[a].boundary.intersection(roofs[b].boundary)
            prior_lines=[prior_common] if prior_common.geom_type=='LineString' else [g for g in getattr(prior_common,'geoms',[]) if g.geom_type=='LineString']
            if forced is None and prior_common.length>.3 and prior_lines:
                facade=max(prior_lines,key=lambda g:g.length);p,q=facade.coords[0],facade.coords[-1];length=math.dist(p,q)
                old_normal=(-(q[1]-p[1])/length,(q[0]-p[0])/length)
                directions=[(math.cos(math.radians(axes[a]+t)),math.sin(math.radians(axes[a]+t))) for t in (0,90)]
                candidate=max(directions,key=lambda n:abs(_dot(n,old_normal)))
                try:n,c,trace=_separator(points[a],points[b],reference[a],reference[b],[axes[a],axes[b]],forced=candidate)
                except ValueError:n,c,trace=_separator(points[a],points[b],reference[a],reference[b],[axes[a],axes[b]])
            else:n,c,trace=_separator(points[a],points[b],reference[a],reference[b],[axes[a],axes[b]],forced=forced)
            planes[a].append((n,c,b));planes[b].append(((-n[0],-n[1]),-c,a));separators.append(dict(owners=[a,b],normal=n,offset=c,**trace))
            if forced:b_walls[a]=(n,c);b_walls[b]=((-n[0],-n[1]),-c)
            common=roofs[a].boundary.intersection(roofs[b].boundary)
            if common.length>.3:
                line=max([common] if common.geom_type=='LineString' else [g for g in common.geoms if g.geom_type=='LineString'],key=lambda g:g.length)
                projected=[]
                for x,y in (line.coords[0],line.coords[-1]):
                    d=c-_dot(n,(x,y));projected.append(Point(x+d*n[0],y+d*n[1]))
                join_points[a].extend(projected);join_points[b].extend(projected);shared_pairs.append((a,b,n,c))
    initials={code:_initial_rectangle(roofs[code],reference[code],points[code]+join_points[code],axes[code],b_walls.get(code)) for code in codes}
    ledger=[];result={}
    for f in copied:
        code=f['properties']['CODE'];poly=initials[code];initial_area=poly.area
        for n,c,other in planes[code]:
            if initials[code].intersects(initials[other]):poly=_clip(poly,n,c)
        for obstacle in [*protected_open,*road_obstacles]:
            if not poly.intersects(obstacle):continue
            hull=MultiPoint(points[code]).convex_hull
            if hull.intersects(obstacle):continue
            a,b=nearest_points(hull,obstacle);distance=a.distance(b)
            if distance<1e-6:continue
            n=((b.x-a.x)/distance,(b.y-a.y)/distance)
            directions=[(math.cos(math.radians(axes[code]+t)),math.sin(math.radians(axes[code]+t))) for t in (0,90,180,270)]
            valid=[d for d in directions if max(_dot(d,p.coords[0]) for p in points[code])+1e-5<min(_dot(d,p) for p in _xy(obstacle))]
            if valid:n=max(valid,key=lambda d:_dot(d,n))
            c=min(_dot(n,p) for p in _xy(obstacle))
            poly=_clip(poly,n,c-min(.01,distance*.2))
        if poly.is_empty or not poly.is_valid:raise ValueError('PRIMITIVE_FIT_EMPTY_OR_INVALID:'+code)
        poly,exception=_few_vertices(poly,points[code]+[nearest_points(p,poly)[1] for p in join_points[code] if poly.distance(p)<1e-7]);result[code]=poly;f['geometry']=mapping(poly)
        ledger.append(dict(owner=code,axis_degrees=axes[code],roof_proxy_area_m2=roofs[code].area,initial_rectangle_area_m2=initial_area,primitive_area_m2=poly.area,
            size_ratio_to_roof_proxy=poly.area/roofs[code].area,vertices=len(poly.exterior.coords)-1,exception=exception,
            fixed_IMB_and_PBO_used_as_constraints=True,fixed_points_moved=False,height_inferred_m=None,source_indoor_geometry_changed=False,positioning='USER_AUTHORIZED_APPROXIMATE_FIXED_OWNER_CONSTRAINED',centroid_shift_xy_m=[poly.centroid.x-reference[code].centroid.x,poly.centroid.y-reference[code].centroid.y]))
    # Canonicalize old shared facades on the new separators. A single split
    # gives both faces exactly the same wall at large projected coordinates.
    for a,b,n,c in shared_pairs:
        left=snap(result[a],result[b],1e-7);right=snap(result[b],left,1e-7)
        combined=left.union(right)
        if combined.geom_type!='Polygon':continue
        center=combined.centroid;offset=c-_dot(n,center.coords[0]);x=center.x+offset*n[0];y=center.y+offset*n[1]
        cutter=LineString([(x-n[1]*1000,y+n[0]*1000),(x+n[1]*1000,y-n[0]*1000)])
        parts=[g for g in split(combined,cutter).geoms if g.area>1e-7]
        matched={code:[g for g in parts if all(g.covers(p) for p in points[code])] for code in (a,b)}
        if any(len(gs)!=1 for gs in matched.values()) or matched[a][0].equals(matched[b][0]):continue
        for code in (a,b):
            result[code]=matched[code][0]
            next(f for f in copied if f['properties']['CODE']==code)['geometry']=mapping(result[code])
            row=next(row for row in ledger if row['owner']==code)
            row.update(primitive_area_m2=result[code].area,vertices=len(result[code].exterior.coords)-1,shared_facade_canonically_noded=True)
    # Shared corner nodes are retained topologically; remove computationally
    # collinear intermediate coordinates together, not face by face.
    from shapely import coverage_simplify
    cleaned=coverage_simplify([result[code] for code in codes],.001)
    for code,g in zip(codes,cleaned):
        if all(g.covers(p) for p in points[code]) and g.symmetric_difference(result[code]).area<1e-5:result[code]=g
        next(f for f in copied if f['properties']['CODE']==code)['geometry']=mapping(result[code])
        row=next(row for row in ledger if row['owner']==code);vertices=len(result[code].exterior.coords)-1
        row.update(primitive_area_m2=result[code].area,size_ratio_to_roof_proxy=result[code].area/roofs[code].area,vertices=vertices,exception='SHARED_FACADE_AND_FIXED_ANCHOR_FEW_VERTEX_EXCEPTION' if vertices>4 else row['exception'])
    issues=dict(uncovered_imb=[],uncovered_owned_pbo=[],foreign_pbo=[],owner_overlaps=[],invalid=[])
    for code in codes:
        g=result[code]
        if not g.covers(points[code][0]):issues['uncovered_imb'].append(code)
        for p in points[code][1:]:
            if not g.covers(p):issues['uncovered_owned_pbo'].append(code)
            for other in codes:
                if other!=code and result[other].covers(p):issues['foreign_pbo'].append(dict(owner=code,foreign=other,geometry=mapping(p)))
    for i,a in enumerate(codes):
        for b in codes[i+1:]:
            area=result[a].intersection(result[b]).area
            if area>1e-6:issues['owner_overlaps'].append(dict(owners=[a,b],area_m2=area))
    return dict(features=copied,ledger=ledger,issues=issues,separators=separators,geometries=result)


def preserve_reference_polygon_shapes(features,source_features):
    """Keep source-supported corners/notches without a fixed vertex class.

    Current accepted ground envelopes constrain the result. Roof-reference
    recesses are mapped into that frame; source uncertainty, fixed anchors and
    complete confirmed party walls take precedence over adding a recess.
    This can remove envelope area, never add an obstacle inside a road.
    """
    from shapely import maximum_inscribed_circle
    result=deepcopy(features);sources={f['properties']['CODE']:f for f in source_features}
    current={f['properties']['CODE']:shape(f['geometry']) for f in features};ledger=[];required={}
    def source_lines(feature):
        props=feature['properties'];lines=[]
        for row in [*props.get('source_building_contract',{}).get('riser_geometries',[]),*props.get('source_owned_terminal_cables',[])]:
            geometry=shape(row.get('geometry',row));crs=row.get('crs','EPSG:32629')
            if crs!='EPSG:32629':geometry=transform(Transformer.from_crs(crs,32629,always_xy=True).transform,geometry)
            lines.append(geometry)
        return unary_union(lines)
    for f in result:
        code=f['properties']['CODE'];base=current[code];points=_anchors(f)
        required[code]=base.intersection(source_lines(f))
        src=sources[code];roof=_principal(shape(src['properties'].get('latest_roof_reference_geometry',src['geometry'])))
        angle=_axis(roof);local=rotate(roof,-angle,origin=(0,0));frame=rotate(base,-angle,origin=(0,0));a,b,c,d=local.bounds;x,y,z,w=frame.bounds
        sx,sy=(z-x)/(c-a),(w-y)/(d-b)
        recesses=box(a,b,c,d).difference(local);parts=[recesses] if recesses.geom_type=='Polygon' else [g for g in getattr(recesses,'geoms',[]) if g.geom_type=='Polygon']
        seams=unary_union([base.boundary.intersection(g.boundary) for other,g in current.items() if other!=code]);poly=base;decisions=[]
        for pocket in parts:
            if pocket.area<2 or maximum_inscribed_circle(pocket,tolerance=.1).length*2<1:continue
            mapped=rotate(affine_transform(pocket.simplify(.25,preserve_topology=True),[sx,0,0,sy,x-sx*a,y-sy*b]),angle,origin=(0,0))
            source_hole=any(Polygon(ring).covers(pocket.representative_point()) for ring in local.interiors)
            candidate=poly.difference(mapped);reason=None
            if candidate.is_empty or candidate.geom_type!='Polygon' or not candidate.is_valid:reason='WOULD_SPLIT_OR_INVALIDATE_SINGLE_BUILDING'
            elif not source_hole and len(candidate.interiors)>len(poly.interiors):reason='SOURCE_RECESS_CANNOT_CREATE_NEW_COURTYARD'
            elif source_hole and not poly.contains(mapped):reason='SOURCE_COURTYARD_NOT_CONTAINED_IN_REFERENCE_BODY'
            elif any(not candidate.covers(p) for p in points):reason='FIXED_IMB_OR_PBO_WOULD_BE_REMOVED'
            elif required[code].difference(candidate).length>.001:reason='FIXED_INDOOR_OR_EXISTING_TERMINAL_SEGMENT_WOULD_BE_REMOVED'
            elif seams.difference(candidate.boundary).length>.001:reason='CONFIRMED_SHARED_WALL_WOULD_CHANGE'
            elif poly.area-candidate.area<1e-6:reason='OUTSIDE_CURRENT_REFERENCE_ENVELOPE'
            if not reason:poly=candidate
            decisions.append(dict(source_recess_area_m2=pocket.area,adopted=not reason,reason=reason or 'SOURCE_SUPPORTED_RECESS_WITH_FIXED_OWNERSHIP'))
        f['geometry']=mapping(poly);f['properties'].update(IMB_CODE=code,footprint_shape_policy='REFERENCE_POLYGON',fixed_vertex_count_required=False)
        ledger.append(dict(owner=code,policy='REFERENCE_POLYGON',vertices=len(poly.exterior.coords)-1,interior_rings=len(poly.interiors),concavity_area_m2=poly.convex_hull.area-poly.area,decisions=decisions,fixed_points_moved=False,reference_is_not_wall_survey=True))
    # Remove only numerically redundant collinear nodes as one shared coverage.
    # Do not change engineering tolerances or independently round party walls.
    from shapely import coverage_simplify
    cleaned=coverage_simplify([shape(f['geometry']) for f in result],.001)
    for f,g,row in zip(result,cleaned,ledger):
        before=shape(f['geometry']);code=f['properties']['CODE']
        if (g.geom_type=='Polygon' and g.is_valid and g.symmetric_difference(before).area<1e-5
                and all(g.covers(p) for p in _anchors(f)) and required[code].difference(g).length<=.001):
            f['geometry']=mapping(g);row.update(vertices=len(g.exterior.coords)-1,numerical_collinear_cleanup_area_m2=g.symmetric_difference(before).area)
    return dict(features=result,ledger=ledger)


def join_reviewed_local_facades(a,b,*,maximum_reference_gap_m=4.):
    """Attach overlapping portions of explicitly reviewed local facing walls.

    Corner neighbors need not face along their centroid vector. Keep both
    existing footprints intact; add a bounded strip to one owner only.
    """
    def edges(g):
        for p,q in zip(g.exterior.coords,list(g.exterior.coords)[1:]):
            dx,dy=q[0]-p[0],q[1]-p[1];length=math.hypot(dx,dy)
            if length<1:continue
            unit=(dx/length,dy/length);normal=(unit[1],-unit[0]) if g.exterior.is_ccw else (-unit[1],unit[0])
            yield p,q,unit,normal
    options=[];old=a.union(b)
    for p,q,u,na in edges(a):
        for r,s,v,nb in edges(b):
            if abs(sum(u[i]*v[i] for i in (0,1)))<.95 or sum(na[i]*nb[i] for i in (0,1))>-.9:continue
            project=lambda point:sum((point[i]-p[i])*u[i] for i in (0,1))
            ra,rb=project(r),project(s);lo=max(0,min(ra,rb));hi=min(math.dist(p,q),max(ra,rb))
            if hi-lo<1:continue
            pa=lambda t:(p[0]+t*u[0],p[1]+t*u[1])
            pb=lambda t:(r[0]+(s[0]-r[0])*(t-ra)/(rb-ra),r[1]+(s[1]-r[1])*(t-ra)/(rb-ra))
            aa,ab,ba,bb=pa(lo),pa(hi),pb(lo),pb(hi)
            gaps=[math.dist(aa,ba),math.dist(ab,bb)]
            if min(gaps)<1e-5 or max(gaps)>maximum_reference_gap_m:continue
            if any(sum((y[i]-x[i])*na[i] for i in (0,1))<=0 for x,y in ((aa,ba),(ab,bb))):continue
            bridge=Polygon([aa,ab,bb,ba])
            if not bridge.is_valid or bridge.area<1e-6 or bridge.intersection(old).area>1e-6:continue
            for owner in (0,1):
                # Insert projected subsegment endpoints into both incident
                # rings. Never buffer the strip into artificial thin flanges.
                left=snap(a,bridge,1e-7).union(bridge).difference(b) if owner==0 else a
                right=b if owner==0 else snap(b,bridge,1e-7).union(bridge).difference(a)
                left=snap(left,right,1e-7);right=snap(right,left,1e-7)
                if any(g.geom_type!='Polygon' or not g.is_valid for g in (left,right)):continue
                if a.difference(left).area>1e-6 or b.difference(right).area>1e-6 or left.intersection(right).area>1e-6:continue
                common=left.boundary.intersection(right.boundary)
                if common.length<1:continue
                options.append((max(gaps),bridge.area,owner,left,right,bridge,common))
    if not options:raise ValueError('REVIEWED_LOCAL_FACADE_ATTACHMENT_NOT_FOUND')
    _,_,owner,left,right,bridge,common=min(options,key=lambda row:row[:3])
    return left,right,dict(common_boundary_geometry=mapping(common),common_boundary_length_m=common.length,added_attachment_geometry=mapping(left.union(right).difference(old)),position_basis='EXPLICIT_REVIEWED_LOCAL_FACADE_ONE_SIDED_ATTACHMENT',maximum_reference_gap_m=maximum_reference_gap_m,numerical_noding_m=1e-7,numerical_buffer_used=False,shared_wall_position_surveyed=False,public_passage_created=False,old_roofs_removed_m2=0)


def join_reviewed_full_facades(a,b,paths,*,maximum_reference_gap_m=10.):
    """Reconstruct a full explicitly interpreted frontage, not a neck.

    Each supplied boundary chain must already belong to its stated owner.
    Only their local hull is partitioned; the two original faces stay intact.
    """
    if len(paths)!=2 or any(path.geom_type!='LineString' or path.length<1 for path in paths):raise ValueError('TWO_REVIEWED_FACADE_PATHS_REQUIRED')
    for g,path in zip((a,b),paths):
        if path.difference(g.boundary.buffer(.001)).length>.001:raise ValueError('REVIEWED_FACADE_PATH_NO_LONGER_ON_OWNER_BOUNDARY')
    reference=max(paths,key=lambda path:path.length)
    edges=list(zip(reference.coords,list(reference.coords)[1:]));p,q=max(edges,key=lambda pair:math.dist(*pair));length=math.dist(p,q);u=((q[0]-p[0])/length,(q[1]-p[1])/length);n=(-u[1],u[0])
    if (b.centroid.x-a.centroid.x)*n[0]+(b.centroid.y-a.centroid.y)*n[1]<0:n=(-n[0],-n[1])
    project=lambda point:sum((point[i]-p[i])*n[i] for i in (0,1))
    near=max(project(x) for x in paths[0].coords);far=min(project(x) for x in paths[1].coords)
    if far-near<1e-5:raise ValueError('FULL_FACADE_SEPARATING_AXIS_AMBIGUOUS')
    gap=max(abs(project(x)-project(y)) for x in paths[0].coords for y in paths[1].coords)
    if gap>maximum_reference_gap_m:raise ValueError('FULL_FACADE_REFERENCE_GAP_TOO_LARGE')
    offset=(near+far)/2;center=(p[0]+n[0]*offset,p[1]+n[1]*offset);divider=LineString([(center[0]-1000*u[0],center[1]-1000*u[1]),(center[0]+1000*u[0],center[1]+1000*u[1])])
    bridge=MultiPoint([x for path in paths for x in path.coords]).convex_hull
    parts=list(split(bridge,divider).geoms)
    if len(parts)!=2:raise ValueError('FULL_FACADE_PARTITION_AMBIGUOUS')
    side=lambda g:project(g.representative_point().coords[0])<offset
    left=a.union(unary_union([g for g in parts if side(g)])).difference(b);right=b.union(unary_union([g for g in parts if not side(g)])).difference(a)
    left=snap(left,right,1e-7);right=snap(right,left,1e-7)
    if any(g.geom_type!='Polygon' or not g.is_valid for g in (left,right)):raise ValueError('FULL_FACADE_INVALID_OWNER_POLYGON')
    if a.difference(left).area>1e-6 or b.difference(right).area>1e-6 or left.intersection(right).area>1e-6:raise ValueError('FULL_FACADE_WOULD_CUT_OR_OVERLAP_OWNERS')
    common=left.boundary.intersection(right.boundary)
    if common.length<1:raise ValueError('FULL_FACADE_SHARED_WALL_MISSING')
    return left,right,dict(common_boundary_geometry=mapping(common),common_boundary_length_m=common.length,added_attachment_geometry=mapping(left.union(right).difference(a.union(b))),position_basis='EXPLICIT_REVIEWED_WHOLE_FACADE_LOCAL_PARTITION',maximum_reference_gap_m=maximum_reference_gap_m,actual_reference_gap_m=gap,shared_wall_position_surveyed=False,public_passage_created=False,old_roofs_removed_m2=0,numerical_buffer_used=False)


def apply_reviewed_building_contacts(features,source_features,reviews,*,hard_exclusions=(),scope=None,protected_points=()):
    """Repair explicitly image-reviewed attachments, never by row or distance.

    Geometry contact and permission to use a shared entry remain separate.
    An unresolved corner is retained as a review item, not widened into a wall.
    """
    from straight_roof_envelopes import join_confirmed_facades
    result=deepcopy(features);by_code={f['properties']['CODE']:f for f in result};source={f['properties']['CODE']:shape(f['geometry']) for f in source_features};ledger=[]
    exclusion=unary_union(list(hard_exclusions))
    for review in reviews:
        a,b=review['owners'];row=dict(owners=[a,b],status='REVIEW_REQUIRED',field_verified=False)
        if a==b or a not in by_code or b not in by_code:raise ValueError('BUILDING_CONTACT_OWNERS_REQUIRED')
        if not review.get('evidence') or review.get('review_status') not in ('IMAGE_SUPPORTED_RESEARCH','DO_NOT_JOIN_SOURCE_SEPARATED'):raise ValueError('BUILDING_CONTACT_IMAGE_REVIEW_REQUIRED')
        row['evidence']=review['evidence'];ga,gb=[shape(by_code[c]['geometry']) for c in (a,b)]
        if review['review_status']=='DO_NOT_JOIN_SOURCE_SEPARATED' or source[a].distance(source[b])>.001:
            row.update(status='NOT_JOINED',reason='SOURCE_CONTACT_NOT_ESTABLISHED');ledger.append(row);continue
        row['reference_attachment_kind']=review.get('reference_attachment_kind','SOURCE_SHARED_LINE')
        if row['reference_attachment_kind']=='CORNER_CONTACT' or (source[a].boundary.intersection(source[b].boundary).length<=1 and row['reference_attachment_kind']!='FACADE_ATTACHMENT'):
            row.update(reason='SOURCE_POINT_CONTACT_REQUIRES_FACADE_REVIEW');ledger.append(row);continue
        if ga.boundary.intersection(gb.boundary).length>1:
            row.update(status='ALREADY_CONNECTED',reason='EXISTING_SHARED_WALL');ledger.append(row);continue
        try:
            method=review.get('repair_method','FACING_FACADE_MIDLINE')
            if method not in ('FACING_FACADE_MIDLINE','LOCAL_FACADE_ATTACHMENT','FULL_REVIEWED_FACADE_ATTACHMENT'):raise ValueError('UNKNOWN_CONTACT_REPAIR_METHOD')
            maximum=10. if method=='FULL_REVIEWED_FACADE_ATTACHMENT' else 5.
            gap_limit=review.get('maximum_reference_attachment_gap_m',10. if method=='FULL_REVIEWED_FACADE_ATTACHMENT' else 4.)
            if type(gap_limit) not in (int,float) or not math.isfinite(gap_limit) or not 0<gap_limit<=maximum:raise ValueError('CONTACT_REFERENCE_GAP_BOUND_REQUIRED')
            if method=='FULL_REVIEWED_FACADE_ATTACHMENT':left,right,proof=join_reviewed_full_facades(ga,gb,[shape(g) for g in review.get('reference_facade_paths',[])],maximum_reference_gap_m=gap_limit)
            else:
                join=join_reviewed_local_facades if method=='LOCAL_FACADE_ATTACHMENT' else join_confirmed_facades
                left,right,proof=join(ga,gb,maximum_reference_gap_m=gap_limit)
            combined=left.union(right)
            if any(not ga.union(gb).covers(point) and combined.covers(point) for point in protected_points):raise ValueError('CONTACT_WOULD_CAPTURE_FIXED_ASSET')
            if combined.intersection(exclusion).area>1e-6:raise ValueError('CONTACT_WOULD_OCCUPY_ROAD_OR_STATIC_BUILDING')
            if scope is not None and combined.difference(scope).area>1e-6:raise ValueError('CONTACT_WOULD_LEAVE_DESIGN_SCOPE')
            for code,feature in by_code.items():
                before=shape(feature['geometry']);candidate=left if code==a else right if code==b else before
                if code not in (a,b) and combined.intersection(before).area>1e-6:raise ValueError('CONTACT_WOULD_OVERLAP_THIRD_BUILDING:'+code)
                for point in _anchors(feature):
                    if not candidate.covers(point):raise ValueError('CONTACT_WOULD_REMOVE_FIXED_OWNER_POINT:'+code)
                    if code not in (a,b) and combined.covers(point):raise ValueError('CONTACT_WOULD_CAPTURE_FOREIGN_POINT:'+code)
            for code,feature in by_code.items():
                if code in (a,b):continue
                geometry=shape(feature['geometry'])
                for old,new in ((ga,left),(gb,right)):
                    shared=old.boundary.intersection(geometry.boundary)
                    revised=new.boundary.intersection(geometry.boundary)
                    if shared.difference(revised.buffer(.001)).length>.001:raise ValueError('CONTACT_WOULD_BREAK_EXISTING_SHARED_WALL')
                    if revised.difference(shared.buffer(.001)).length>.001:raise ValueError('CONTACT_WOULD_CREATE_UNREVIEWED_THIRD_SHARED_WALL:'+code)
            by_code[a]['geometry']=mapping(left);by_code[b]['geometry']=mapping(right)
            row.update(status='APPLIED',reason='SOURCE_AND_IMAGE_SUPPORTED_ADJACENT_FACADE',**proof)
        except ValueError as error:row['reason']=str(error)
        ledger.append(row)
    return dict(features=result,ledger=ledger)


def review_osm_axes(features,review):
    """Apply bounded image-reference corrections to shared OSM vertices.

    The raw OSM features stay immutable, including every way identity. This is
    a research interpretation, not an assertion that the OSM position is false.
    """
    copied=deepcopy(features);review=review or {};limit=review.get('max_offset_m',5.)
    if type(limit) not in (float,int) or not math.isfinite(limit) or not 0<limit<=5:raise ValueError('ROAD_REVIEW_OFFSET_BOUND')
    ids={str(f['properties'].get('osm_id',f['properties'].get('CODE'))):f for f in features};updates={};ledger=[]
    key=lambda xy:tuple(round(v,7) for v in xy[:2])
    for row in review.get('node_updates',[]):
        source=ids.get(str(row['osm_id']))
        if source is None:raise ValueError('ROAD_REVIEW_UNKNOWN_OSM_WAY')
        g=shape(source['geometry']);index=row['vertex_index']
        if g.geom_type!='LineString' or type(index) is not int or not 0<=index<len(g.coords):raise ValueError('ROAD_REVIEW_VERTEX_REQUIRED')
        xy=list(g.coords)[index];delta=row['offset_xy_m']
        if len(delta)!=2 or any(type(v) not in (float,int) or not math.isfinite(v) for v in delta) or math.hypot(*delta)>limit:raise ValueError('ROAD_REVIEW_OFFSET_BOUND')
        if not row.get('evidence'):raise ValueError('ROAD_REVIEW_IMAGE_EVIDENCE_REQUIRED')
        target=(xy[0]+delta[0],xy[1]+delta[1]);k=key(xy)
        if k in updates and math.dist(updates[k],target)>1e-7:raise ValueError('ROAD_REVIEW_SHARED_NODE_CONFLICT')
        updates[k]=target;ledger.append(dict(osm_id=str(row['osm_id']),vertex_index=index,original_xy=list(xy),reviewed_xy=list(target),offset_m=math.hypot(*delta),evidence=row['evidence'],shared_feature_count=sum(any(key(p)==k for p in shape(f['geometry']).coords) for f in features if shape(f['geometry']).geom_type=='LineString'),field_verified=False))
    for f in copied:
        g=shape(f['geometry'])
        if g.geom_type!='LineString':raise ValueError('ROAD_REVIEW_LINESTRING_REQUIRED')
        f['geometry']=mapping(LineString([updates.get(key(xy),xy) for xy in g.coords]))
    from three_class_surfaces import _axis_topology
    before=_axis_topology([shape(f['geometry']) for f in features]);after=_axis_topology([shape(f['geometry']) for f in copied])
    for field in ('road_axis_graph_components','dangling_end_count','junction_count'):
        if before[field]!=after[field]:raise ValueError('ROAD_REVIEW_AXIS_TOPOLOGY_CHANGED:'+field)
    return dict(features=copied,ledger=ledger,axis_topology_before=before,axis_topology_after=after,raw_osm_changed=False)


def fit_joint_road_building_primitives(features,roads,*,protected_open=(),static_features=()):
    result=fit_owner_primitives(features,protected_open=protected_open,road_obstacles=roads['rectangles'])
    conflicts=[]
    for f in result['features']+list(static_features):
        area=shape(f['geometry']).intersection(roads['union']).area
        if area>1e-6:conflicts.append(dict(owner=f['properties']['CODE'],area_m2=area,reason='UNRESOLVED_ROAD_BUILDING_REFERENCE_CONFLICT'))
    result.update(road_conflicts=conflicts,road_geometry_clipped_by_buildings=False)
    return result


def build_rectangular_roads(features,config=None,*,static_obstacles=()):
    from three_class_surfaces import _settings,_width,_tags,NONMOTOR
    settings=_settings(config);rectangles=[];motor=[];ledger=[];bands=[];motor_bands=[];flat=bool((config or {}).get('flat_ends'))
    for f in features:
        tags=_tags(f);highway=tags.get('highway')
        if highway not in settings['class_widths_m']:continue
        width,basis=_width(tags,settings);width+=2*settings['margin_each_side_m'];g=shape(f['geometry']);lines=[g] if g.geom_type=='LineString' else list(g.geoms);nominal=width
        if static_obstacles and basis=='CONFIGURABLE_HIGHWAY_CLASS_DEFAULT':
            available=2*min(g.distance(obstacle) for obstacle in static_obstacles)-.02
            if max(1.,nominal*.75)<=available<width:width=available;basis='RESEARCH_WIDTH_BOUNDED_BY_STATIC_FACADE'
        for line in lines:
            if flat:
                band=line.buffer(width/2,cap_style='flat',join_style='mitre',mitre_limit=2)
                bands.append(band)
                if highway not in NONMOTOR:motor_bands.append(band)
            for a,b in zip(line.coords,list(line.coords)[1:]):
                length=math.dist(a,b)
                if length<.01:continue
                ux,uy=(b[0]-a[0])/length,(b[1]-a[1])/length;nx,ny=-uy,ux;r=width/2;end=0 if flat else r
                rectangle=Polygon([(a[0]-ux*end+nx*r,a[1]-uy*end+ny*r),(b[0]+ux*end+nx*r,b[1]+uy*end+ny*r),(b[0]+ux*end-nx*r,b[1]+uy*end-ny*r),(a[0]-ux*end-nx*r,a[1]-uy*end-ny*r)])
                rectangles.append(rectangle)
                if highway not in NONMOTOR:motor.append(rectangle)
                ledger.append(dict(osm_id=str(tags.get('osm_id','')),highway=highway,width_m=width,nominal_width_m=nominal,width_basis=basis,end_cap='FLAT_REVIEWED_AXIS' if flat else 'SQUARE_RECTANGLE',round_join=False,width_surveyed=False))
    return dict(rectangles=rectangles,motor_rectangles=motor,union=unary_union(bands if flat else rectangles),motor_union=unary_union(motor_bands if flat else motor),ledger=ledger,round_buffers_used=False)

def _feature(code,geometry,refs,**properties):
    attributes=dict(CODE=code,source_refs=deepcopy(refs),human_reviewed=False,HUMAN_REVIEWED=False,field_verified=False,construction_permission_granted=False,authorization='USER_ACCEPTED_RESEARCH_ASSUMPTION',review_status='ACCEPTED_RESEARCH',ground_reference_status='INTERPRETED_NOT_SURVEYED');attributes.update(properties)
    return dict(type='Feature',geometry=mapping(geometry),properties=attributes)


def _group(code,project):
    if project=='Plan':
        number=int(code[-4:]);return 'G1' if number<=17 else 'G2' if number<=32 else 'G3'
    return None


def build_shared_references(features,project,refs):
    cores=[];roofs=[]
    for f in features:
        code=f['properties']['CODE'];roofs.append(_feature(code,shape(f['geometry']),refs,geometry_role='SOURCE_CONFIRMED_BUILDING_ROOF',source_basis='USER_AUTHORIZED_SIMPLIFIED_REFERENCE',group_id=_group(code,project)))
    for a,b in combinations(features,2):
        ca,cb=[f['properties']['CODE'] for f in (a,b)];group=_group(ca,project)
        if group is None or group!=_group(cb,project):continue
        common=shape(a['geometry']).boundary.intersection(shape(b['geometry']).boundary)
        lines=[common] if common.geom_type=='LineString' else [g for g in getattr(common,'geoms',[]) if g.geom_type=='LineString']
        for i,line in enumerate(lines):
            if line.length<.3:continue
            identifier=f'PRIMITIVE:{ca}:{cb}:{i}'
            core=_feature(identifier,line,refs,id=identifier,group_id=group,owners=[ca,cb],geometry_role='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE',authorization='USER_CONFIRMED_SHARED_BOUNDARY_ENTRY',source_basis='USER_AUTHORIZED_SIMPLIFIED_REFERENCE',shared_wall_geometry=mapping(line),maximum_shared_boundary_entries_per_group=3,fresh_portal_admission_required=True,old_portal_proof_reused=False)
            cores.append(core)
    return roofs,cores



def resolve_shared_entry_option(request):
    value=request.get('allow_shared_boundary_entry',request['project_id']=='Plan')
    if type(value) is not bool:raise ValueError('ALLOW_SHARED_BOUNDARY_ENTRY_MUST_BE_BOOL')
    return value


def configure_shared_references(surface,record,roofs,cores,enabled):
    if type(enabled) is not bool:raise ValueError('ALLOW_SHARED_BOUNDARY_ENTRY_MUST_BE_BOOL')
    neutral=deepcopy(cores)
    for feature in neutral:
        properties=feature['properties'];properties.pop('authorization',None)
        properties.update(geometry_role='NEUTRAL_SHARED_BOUNDARY_ADJACENCY',entry_authorized=False)
    surface.setdefault('routing_policy',{})['allow_shared_boundary_entry']=enabled
    record.setdefault('routing_policy',{})['allow_shared_boundary_entry']=enabled
    layers=surface['layers'];layers['shared_boundary_source_roofs']=roofs
    layers['shared_boundary_adjacency_reference']=neutral
    active=cores if enabled else []
    layers['shared_boundary_corridors']=active
    return active


def _protected_courts(features,project):
    if project!='Plan':return []
    courts=[]
    for group in ('G1','G2','G3'):
        fs=[f for f in features if _group(f['properties']['CODE'],project)==group];union=unary_union([shape(f['geometry']) for f in fs]);gap=union.convex_hull.difference(union)
        candidates=[gap] if gap.geom_type=='Polygon' else [g for g in gap.geoms if g.geom_type=='Polygon']
        largest=max(candidates,key=lambda g:g.area)
        from shapely import maximum_inscribed_circle
        circle=maximum_inscribed_circle(largest,tolerance=.25);center=Point(circle.coords[0]);angle=_axis(union.convex_hull)
        # Protect an existing, image-reference courtyard core, never fill an
        # entire group hull. Inset rectangle is a negative constraint only.
        for half in (12,10,8,6,4,2):
            core=rotate(Polygon([(center.x-half,center.y-half),(center.x+half,center.y-half),(center.x+half,center.y+half),(center.x-half,center.y+half)]),angle,origin=center)
            if largest.covers(core) and not any(MultiPoint(_anchors(f)).convex_hull.intersects(core) for f in features):
                courts.append(core);break
    return courts


def run_request(request):
    started=time.perf_counter();project=request['project_id'];allow_shared=resolve_shared_entry_option(request);source=Path(request['input_directory']).resolve();out=Path(request['output_directory']).resolve()
    if source==out or source in out.parents:raise ValueError('NEW_PRIMITIVE_OUTPUT_DIRECTORY_REQUIRED')
    if request.get('accepted_research_assumptions') is not True:raise ValueError('EXPLICIT_APPROXIMATE_REFERENCE_ACCEPTANCE_REQUIRED')
    read=lambda p:json.loads(Path(p).read_text('utf-8-sig'));digest=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
    paths=[source/'design-surfaces.json',source/'admission.json',Path(request['osm_roads_file']).resolve()]
    review=request.get('road_reference_review')
    if isinstance(review,str):paths.append(Path(review).resolve());review=read(paths[-1])
    if review is not None:
        if not isinstance(review,dict) or not review:raise ValueError('ROAD_REVIEW_SOURCES_REQUIRED')
        if project!='Plan':raise ValueError('PLAN_ROAD_REFERENCE_REVIEW_PROJECT_REQUIRED')
        if review.get('provider')!='Esri' or review['provider']!=request.get('primary_provider','Esri'):raise ValueError('ROAD_REVIEW_PRIMARY_IMAGE_MISMATCH')
        source_refs=review.get('source_refs') or []
        if not any(r.get('provider')=='Esri' and Path(r.get('path','')).suffix.lower() in ('.tif','.tiff','.jpg','.jpeg','.png') for r in source_refs):raise ValueError('ROAD_REVIEW_ESRI_SOURCE_REQUIRED')
        if not any(r.get('provider')=='OSM' and Path(r.get('path','')).resolve()==paths[2] and r.get('sha256')==digest(paths[2]) for r in source_refs):raise ValueError('ROAD_REVIEW_ACTUAL_OSM_SOURCE_REQUIRED')
        if review.get('building_adjacency_reviews') and not any(r.get('provider')=='BUILDING_REFERENCE' and Path(r.get('path','')).resolve()==paths[0] and r.get('sha256')==digest(paths[0]) for r in source_refs):raise ValueError('BUILDING_CONTACT_ACTUAL_REFERENCE_SOURCE_REQUIRED')
        for ref in review.get('source_refs',[]):
            path=Path(ref['path']).resolve()
            if not path.is_file() or digest(path)!=ref['sha256']:raise ValueError('ROAD_REVIEW_SOURCE_SHA256_MISMATCH')
            paths.append(path)
        image=Path(request.get('primary_image_file',''))
        if not image.is_file() or not any(ref.get('provider')=='Esri' and ref.get('sha256')==digest(image) for ref in source_refs):raise ValueError('ROAD_REVIEW_SELECTED_IMAGE_SOURCE_REQUIRED')
    if request.get('contract_path'):paths.append(Path(request['contract_path']).resolve())
    refs=[dict(path=str(p),sha256=digest(p),provider='USER_AUTHORIZED_PRIMITIVE_REFERENCE_INPUT') for p in paths]
    surface=read(paths[0]);original_surface=deepcopy(surface);previous=read(paths[1]);osm=read(paths[2]);features=deepcopy(osm['features']);crs=osm.get('crs','EPSG:4326');crs=crs.get('properties',{}).get('name') if isinstance(crs,dict) else crs
    if crs!='EPSG:32629':
        convert=Transformer.from_crs(crs,32629,always_xy=True).transform
        for f in features:f['geometry']=mapping(transform(convert,shape(f['geometry'])))
    aligned=review_osm_axes(features,review) if review else None
    if aligned:features=aligned['features']
    road_config=dict(request.get('road_config') or {})
    if review:road_config.update(review.get('road_config',{}));road_config['flat_ends']=True
    static_source=surface['layers'].get('obstacles_static',[])
    roads=build_rectangular_roads(features,road_config,static_obstacles=[shape(f['geometry']) for f in static_source] if review else ())
    courts=_protected_courts(surface['layers']['buildings'],project)
    fitted=fit_joint_road_building_primitives(surface['layers']['buildings'],roads,protected_open=courts,static_features=static_source) if review else fit_owner_primitives(surface['layers']['buildings'],protected_open=courts)
    shape_policy=request.get('shape_policy','FIXED_PRIMITIVES')
    if shape_policy not in ('FIXED_PRIMITIVES','REFERENCE_POLYGON'):raise ValueError('UNKNOWN_FOOTPRINT_SHAPE_POLICY')
    shape_result=None
    if shape_policy=='REFERENCE_POLYGON':
        shape_result=preserve_reference_polygon_shapes(fitted['features'],surface['layers']['buildings']);fitted['features']=shape_result['features']
        for row,f in zip(fitted['ledger'],fitted['features']):
            g=shape(f['geometry']);row.update(primitive_area_m2=g.area,vertices=len(g.exterior.coords)-1,size_ratio_to_roof_proxy=g.area/row['roof_proxy_area_m2'],shape_policy=shape_policy)
    contact_result=None
    if review and review.get('building_adjacency_reviews'):
        protected=[]
        for asset in previous['fixed_assets']:
            geometry=shape(asset['geometry']);crs=asset.get('crs','EPSG:32629')
            if crs!='EPSG:32629':geometry=transform(Transformer.from_crs(crs,32629,always_xy=True).transform,geometry)
            if geometry.geom_type=='Point':protected.append(geometry)
        contact_result=apply_reviewed_building_contacts(fitted['features'],surface['layers']['buildings'],review['building_adjacency_reviews'],hard_exclusions=[roads['union'],*courts,*[shape(f['geometry']) for f in static_source]],scope=unary_union([shape(f['geometry']) for f in surface['layers']['design_scope']]),protected_points=protected)
        fitted['features']=contact_result['features']
    layers=surface['layers'];owners=fitted['features'];scope=unary_union([shape(f['geometry']) for f in layers['design_scope']]);static=deepcopy(layers.get('obstacles_static',[]))
    for f in owners:
        row=next(row for row in fitted['ledger'] if row['owner']==f['properties']['CODE']);g=shape(f['geometry']);row.update(primitive_area_m2=g.area,vertices=len(g.exterior.coords)-1,size_ratio_to_roof_proxy=g.area/row['roof_proxy_area_m2'])
        p=f['properties'];p.update(geometry_role='CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE',review_status='ACCEPTED_RESEARCH',authorization='USER_ACCEPTED_RESEARCH_ASSUMPTION',ground_uncertainty='USER_AUTHORIZED_APPROXIMATE_PRIMITIVE_REFERENCE',reason='USER_REQUEST_SIMPLE_REFERENCE_GEOMETRY_FIXED_OWNER_CONSTRAINED',ground_wall_verified=False,human_reviewed=False,HUMAN_REVIEWED=False,field_verified=False,construction_permission_granted=False,source_basis='USER_AUTHORIZED_SIMPLIFIED_REFERENCE',source_refs=deepcopy(refs))
        p.pop('editable_draft',None)
    for f in static:
        f['properties'].update(geometry_role='GROUND_FOOTPRINT',ground_reference_status='INTERPRETED_NOT_SURVEYED',source_refs=deepcopy(refs),human_reviewed=False,field_verified=False)
    building_union=unary_union([shape(f['geometry']) for f in owners+static]);road=roads['union'].intersection(scope);motor=roads['motor_union'].intersection(scope)
    if not review:road=road.difference(building_union);motor=motor.difference(building_union)
    public=scope.difference(building_union);open_ground=scope.difference(building_union.union(road))
    motor_features=[_feature('PRIMITIVE_MOTOR_ROADS',motor,refs,geometry_role='ROAD_AREA',ground_reference_status='INTERPRETED_NOT_SURVEYED',source_basis='OSM_SQUARE_RECTANGLE_UNION')]
    public_features=[_feature('PRIMITIVE_RESEARCH_PUBLIC',public,refs,geometry_role='RESEARCH_ROUTING_SURFACE',other_land_open_authorization='USER_EXPLICIT_THREE_CLASS_POLICY')]
    record=dict(schema='cad2gis.primitive_reference_admission_record.v1',project_id=project,crs=surface['crs'],routing_policy={**deepcopy(surface.get('routing_policy',{})),'allow_shared_boundary_entry':allow_shared,'maximum_shared_boundary_entries_per_group':3},layers=dict(design_scope=deepcopy(layers['design_scope']),building_ownership_envelopes=owners,building_ground_research=static,roads_ground_research=motor_features,unknown_ground=[],routing_surface_candidates=public_features))
    here=Path(__file__).resolve()
    for root in (here.parents[1],here.parents[2]/'project'):
        if (root/'cad2gis/design/multisource_surface_contract.py').is_file():sys.path.insert(0,str(root));break
    from cad2gis.design.multisource_surface_contract import build_surface_admission
    fresh=build_surface_admission(record,project_id=project,fixed_assets=deepcopy(previous['fixed_assets']),accepted_research_assumptions=True)
    issues=fitted['issues'];issues['static_overlap']=[dict(owner=f['properties']['CODE'],area_m2=shape(f['geometry']).intersection(unary_union([shape(g['geometry']) for g in static])).area) for f in owners if shape(f['geometry']).intersection(unary_union([shape(g['geometry']) for g in static])).area>1e-6]
    issues['nonunique_imb']=[f['properties']['CODE'] for f in owners if sum(shape(g['geometry']).covers(_anchors(f)[0]) for g in owners)!=1]
    issues['invalid']=[f['properties']['CODE'] for f in owners if shape(f['geometry']).geom_type!='Polygon' or not shape(f['geometry']).is_valid]
    issues['class_partition']=[key for key,area in dict(building_road_overlap=building_union.intersection(road).area,building_open_overlap=building_union.intersection(open_ground).area,road_open_overlap=road.intersection(open_ground).area,scope_gap=scope.difference(building_union.union(road).union(open_ground)).area).items() if area>1e-6]
    if review:issues['joint_road_building_conflicts']=fitted['road_conflicts']
    hard=[key for key,rows in issues.items() if rows]
    if hard:fresh['blocking_reasons']=list(dict.fromkeys(fresh.get('blocking_reasons',[])+['PRIMITIVE_MECHANICAL_'+key.upper() for key in hard]));fresh['status']='BLOCKED'
    # Fresh contract can reject faces; keep all geometry for a blocked preview,
    # but never convert such a preview into graph eligibility.
    layers.update(buildings=owners,obstacles_static=static,roads=motor_features,routing_surface_candidates=public_features,unknown_ground=[],nonmotor_roads_reference=[])
    if review:
        layers['nonmotor_roads_reference']=[_feature('REVIEWED_NONMOTOR_ROADS',road.difference(motor),refs,geometry_role='NONMOTOR_REFERENCE_NOT_MOTOR_CROSSING')]
    roofs,adjacent_cores=build_shared_references(owners,project,refs);cores=configure_shared_references(surface,record,roofs,adjacent_cores,allow_shared)
    fresh['routing_policy']=deepcopy(record['routing_policy'])
    surface['source_authorized_shared_boundary_registry']=dict(status='FRESH_PRIMITIVE_SOURCE_CANDIDATES' if allow_shared else 'DISABLED_BY_SHARED_ENTRY_POLICY',allow_shared_boundary_entry=allow_shared,adjacency_reference_count=len(adjacent_cores),source_basis='USER_AUTHORIZED_SIMPLIFIED_REFERENCE',candidate_count=len(cores),fresh_portal_admission_required=True,old_proof_reused=False)
    surface['routing_policy']['maximum_shared_boundary_entries_per_group']=3
    surface['routing_policy']['unconfirmed_ground']='USER_ACCEPTED_THREE_CLASS_RESEARCH_OTHER_LAND_OPEN'
    surface['unknown_ground']=[];surface['surface_admission_status']=fresh['status'];surface['schema']='cad2gis.primitive_reference_solver_surfaces.v1'
    surface['unknown_resolution']=dict(policy='USER_AUTHORIZED_THREE_CLASS_REFERENCE_COMPLEMENT',active_unknown_area_m2=0)
    surface['three_class_review']=dict(report=dict(status=fresh['status'],policy='USER_AUTHORIZED_SIMPLIFIED_REFERENCE',road_end_cap='SQUARE_RECTANGLE',fresh_admission=True,source_inputs=deepcopy(refs)))
    for key in ('editable_draft_review','manual_revision','boundary_regularization_receipt'):surface.pop(key,None)
    classes=dict(buildings=owners,other_buildings=static,roads=[_feature('PRIMITIVE_ALL_ROADS',road,refs)],open_ground=[_feature('PRIMITIVE_OPEN_GROUND',open_ground,refs)])
    receipt=dict(schema='cad2gis.user_authorized_primitive_reference.v1',status=fresh['status'],building_count=len(owners),fixed_assets_exact_equal=fresh['fixed_assets']==previous['fixed_assets'],fixed_indoor_contracts_exact_equal=all(f['properties'].get('source_building_contract')==next(old['properties'].get('source_building_contract') for old in original_surface['layers']['buildings'] if old['properties']['CODE']==f['properties']['CODE']) and f['properties'].get('source_owned_terminal_cables')==next(old['properties'].get('source_owned_terminal_cables') for old in original_surface['layers']['buildings'] if old['properties']['CODE']==f['properties']['CODE']) for f in owners),mechanical_issues=issues,per_building=fitted['ledger'],shared_boundary_candidate_count=len(cores),shared_boundary_adjacency_reference_count=len(adjacent_cores),allow_shared_boundary_entry=allow_shared,maximum_shared_boundary_entries_per_group=3,source_refs=refs,road_rectangles=roads['ledger'],round_buffers_used=False,road_area_m2=road.area,open_area_m2=open_ground.area,public_area_m2=public.area,protected_courtyard_core_areas_m2=[c.area for c in courts],building_road_overlap_m2=building_union.intersection(road).area,module_sha256=digest(__file__),optimizer_executed=False,graph_generated=False,source_geometry_is_reference_not_survey=True,source_fixed_points_moved=False,elapsed_seconds=time.perf_counter()-started)
    surface['primitive_reference_review']=deepcopy(receipt);fresh['design_surfaces']=deepcopy(surface)
    if shape_result:
        receipt['general_polygon_review']=shape_result['ledger'];surface['primitive_reference_review']=deepcopy(receipt);fresh['design_surfaces']=deepcopy(surface)
    if contact_result:
        receipt['building_contact_review']=contact_result['ledger'];surface['primitive_reference_review']=deepcopy(receipt);fresh['design_surfaces']=deepcopy(surface)
    if review:
        receipt['joint_road_building_review']=dict(raw_osm_changed=False,road_geometry_clipped_by_buildings=False,road_node_adjustments=aligned['ledger'],axis_topology_before=aligned['axis_topology_before'],axis_topology_after=aligned['axis_topology_after'],building_road_overlap_before_any_building_subtraction_m2=building_union.intersection(road).area,road_position_review_provider=review.get('provider','Esri'),widths_surveyed=False,engineering_constraint_values_changed=False,source_refs=deepcopy(review.get('source_refs',[])))
        surface['primitive_reference_review']=deepcopy(receipt);fresh['design_surfaces']=deepcopy(surface)
    out.mkdir(parents=True,exist_ok=True)
    write=lambda name,value:(out/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),'utf8')
    fc=lambda fs:dict(type='FeatureCollection',crs=dict(type='name',properties=dict(name='EPSG:32629')),features=fs)
    write('design-surfaces.json',surface);write('admission.json',fresh);write('record.json',record);write('primitive-ledger.json',receipt);write('primitive-request.json',request)
    write('primitive-building-faces.geojson',fc(owners));write('primitive-shared-boundary-candidates.geojson',fc(cores));write('primitive-shared-boundary-adjacency.geojson',fc(layers['shared_boundary_adjacency_reference']));write('primitive-protected-courtyard-cores.geojson',fc([_feature(str(i),g,refs) for i,g in enumerate(courts)]));write('primitive-road-rectangles.geojson',fc([_feature(str(i),g,refs) for i,g in enumerate(roads['rectangles'])]))
    for key,fs in classes.items():write('three_class_'+key+'.geojson',fc(fs))
    if review:write('reviewed-osm-road-axes.geojson',fc(features));write('joint-road-building-review.json',receipt['joint_road_building_review'])
    if shape_result:write('general-polygon-review.json',shape_result['ledger'])
    if contact_result:write('building-contact-review.json',contact_result['ledger'])
    return receipt


if __name__=='__main__':
    if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf8')
    result=run_request(json.loads(Path(sys.argv[1]).read_text('utf-8-sig')))
    print(json.dumps({key:result[key] for key in ('status','building_count','mechanical_issues','shared_boundary_candidate_count','fixed_assets_exact_equal','fixed_indoor_contracts_exact_equal','elapsed_seconds')},ensure_ascii=False),flush=True)
    raise SystemExit(0 if result['status']=='ADMITTED_RESEARCH' else 2)

