"""Approximate outdoor gaps under an explicit human all-pairs access assumption.

Premise points locate buildings, not measured wall lines. Returned polygons are
conditional ground interpretations; they never establish construction permission.
"""
import math
from itertools import pairwise
from shapely.geometry import Point,LineString
from .access_catalog import _lines


def propose_building_gaps(roof,courtyard,premises,*,width_m,max_length_m,include_end_pairs=False):
    if type(include_end_pairs) is not bool:raise ValueError('REVIEWED_GAP_END_PAIRS_POLICY')
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in [width_m,max_length_m]):
        raise ValueError('REVIEWED_GAP_DIMENSIONS')
    if (roof.is_empty or not roof.is_valid or roof.geom_type!='Polygon' or
        courtyard.is_empty or not courtyard.is_valid or courtyard.geom_type!='Polygon' or
        roof.intersection(courtyard).area>1e-6 or
        not roof.convex_hull.buffer(1e-6).covers(courtyard)):
        raise ValueError('REVIEWED_GAP_REGION')
    if not isinstance(premises,dict) or any(not isinstance(k,str) or p.geom_type!='Point' or p.is_empty or not p.is_valid for k,p in premises.items()):
        raise ValueError('REVIEWED_GAP_PREMISES')
    rectangle=list(courtyard.minimum_rotated_rectangle.exterior.coords)[:4]
    edges=[(Point(a).distance(Point(b)),a,b) for a,b in pairwise([*rectangle,rectangle[0]])]
    _,a,b=max(edges,key=lambda r:(r[0],r[1],r[2]))
    dx,dy=b[0]-a[0],b[1]-a[1];norm=math.hypot(dx,dy);u=(dx/norm,dy/norm)
    if u<(0.,0.):u=(-u[0],-u[1])
    v=(-u[1],u[0]);center=courtyard.centroid
    rows={-1:[],1:[]};rejected=[]
    for key,point in sorted(premises.items()):
        if not roof.covers(point):continue
        side=(point.x-center.x)*v[0]+(point.y-center.y)*v[1]
        station=(point.x-center.x)*u[0]+(point.y-center.y)*u[1]
        rows[1 if side>=0 else -1].append((station,key,point))
    reach=math.hypot(roof.bounds[2]-roof.bounds[0],roof.bounds[3]-roof.bounds[1])+max_length_m
    corridors=[]
    pairs=[]
    for side in [-1,1]:
        for left,right in pairwise(sorted(rows[side],key=lambda r:(r[0],r[1]))):
            pairs.append((left,right,v))
    if include_end_pairs and all(rows.values()):
        ordered=[sorted(rows[side],key=lambda r:(r[0],r[1])) for side in [-1,1]]
        # End-cap neighbours lie on opposite sides of the courtyard axis.
        # Their access is a separate opt-in human hypothesis; use the axial
        # direction here rather than the side-row normal.
        for end in [0,-1]:pairs.append((ordered[0][end],ordered[1][end],u))
    for left,right,direction in pairs:
        pair=sorted([left[1],right[1]])
        mid=Point((left[2].x+right[2].x)/2,(left[2].y+right[2].y)/2)
        cross=LineString([(mid.x-direction[0]*reach,mid.y-direction[1]*reach),(mid.x+direction[0]*reach,mid.y+direction[1]*reach)])
        parts=_lines(cross.intersection(roof))
        candidates=[g for g in parts if g.distance(courtyard)<1e-6]
        if not candidates:
            rejected.append(dict(premise_pair=pair,reason='NO_COURTYARD_CONTACT'));continue
        segment=min(candidates,key=lambda g:(g.distance(mid),g.wkb_hex))
        if segment.length>max_length_m:
            rejected.append(dict(premise_pair=pair,reason='GAP_TOO_DEEP'));continue
        # Extend beyond both interpreted roof edges so clearance buffers
        # cannot leave a false sealed endpoint. No road exemption follows.
        x,y=segment.coords[0];xx,yy=segment.coords[-1]
        distance=math.hypot(xx-x,yy-y);vx,vy=(xx-x)/distance,(yy-y)/distance
        line=LineString([(x-vx,y-vy),(xx+vx,yy+vy)])
        polygon=line.buffer(width_m/2,cap_style=2,join_style=2)
        if any(polygon.buffer(.05).covers(p) for p in premises.values()):
            rejected.append(dict(premise_pair=pair,reason='PREMISE_POINT_CONFLICT'));continue
        corridors.append(dict(premise_pair=pair,geometry=polygon,centerline=line,
            position_and_width_confirmed=False,permission_confirmed=False))
    return dict(corridors=sorted(corridors,key=lambda r:(r['premise_pair'],r['geometry'].wkb_hex)),
        rejected=rejected,method=('HUMAN_REVIEWED_ALL_PAIRS_AND_END_GAPS_V2' if include_end_pairs
            else 'HUMAN_REVIEWED_ALL_PAIRS_APPROXIMATE_NORMAL_GAPS_V1'),
        construction_grade=False)
