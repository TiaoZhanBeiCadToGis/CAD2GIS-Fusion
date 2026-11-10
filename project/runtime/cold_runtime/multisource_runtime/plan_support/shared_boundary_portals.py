"""User-scoped proposed duct entries along genuine shared building boundaries.

These centerlines are design proposals, not claims of existing passageways.
Unrestricted ground openings do not appear in this registry or consume quota.
"""
from itertools import combinations
import math
from shapely import set_precision, union_all
from shapely.geometry import LineString, Point
from shapely.ops import unary_union


def numerical_public_ground(roofs, candidates, scope, *, other_roofs=(), precision_m=.001):
    """Join numerical partition cracks before difference; never erode roofs."""
    if not 0<precision_m<=.002:
        raise ValueError('NUMERICAL_GRID_NOT_ENGINEERING_TOLERANCE')
    blocked=union_all([set_precision(g,precision_m) for g in [*roofs.values(),*other_roofs]],grid_size=precision_m)
    return candidates.intersection(scope).difference(blocked)


def validate_centerline(line, roofs, *, epsilon_m=.002):
    if line.is_empty or not line.is_valid or line.geom_type!='LineString':
        return False
    interiors=unary_union([g.buffer(-epsilon_m) for g in roofs.values()])
    return line.intersection(interiors).length<=.005


def extract_portals(roofs, public_allowed, *, group_id, precision_m=.001, extension_m=.35):
    if not group_id or precision_m<=0 or extension_m<=0:
        raise ValueError('PORTAL_POLICY')
    normalized={k:set_precision(g,precision_m) for k,g in roofs.items()}
    portals=[]
    for a,b in combinations(sorted(normalized),2):
        shared=normalized[a].boundary.intersection(normalized[b].boundary)
        parts=list(shared.geoms) if hasattr(shared,'geoms') else [shared]
        for part in parts:
            if part.geom_type!='LineString' or part.length<.3:
                continue
            coords=list(part.coords)
            def extend(p,q):
                dx,dy=p[0]-q[0],p[1]-q[1];norm=math.hypot(dx,dy)
                return (p[0]+extension_m*dx/norm,p[1]+extension_m*dy/norm)
            start=extend(coords[0],coords[1]);end=extend(coords[-1],coords[-2])
            if not all(public_allowed.buffer(.002).covers(Point(p)) for p in (start,end)):
                continue
            line=LineString([start,*coords,end])
            if not validate_centerline(line,roofs):
                continue
            if any(line.hausdorff_distance(LineString(p['coordinates']))<.01 for p in portals):
                continue
            portals.append({'id':group_id+':P'+str(len(portals)+1).zfill(2),
                'group_id':group_id,'owners':[a,b],'coordinates':list(line.coords),
                'shared_wall_coordinates':coords,'length_m':line.length,
                'source':'SHARED_BUILDING_BOUNDARY','status':'PROPOSED_NEW_DUCT_ENTRY',
                'construction_permission_confirmed':False})
    return portals


def audit_portals(lines, portals, *, maximum_per_group=3, epsilon_m=.002):
    if type(maximum_per_group) is not int or maximum_per_group<0:
        raise ValueError('PORTAL_COUNT_POLICY')
    physical=unary_union(lines)
    groups=sorted({p['group_id'] for p in portals});counts={g:0 for g in groups};used=[];physical_ids={g:set() for g in groups}
    for p in portals:
        center=LineString(p.get('shared_wall_coordinates',p['coordinates']))
        overlap=physical.intersection(center.buffer(epsilon_m)).length
        if overlap>min(.05,center.length*.25):
            if p.get('quota_role') not in {'INTERNAL_SHARED_BOUNDARY','VISIBLE_PUBLIC_OPENING'}:
                physical_ids[p['group_id']].add(p.get('physical_entry_id',p['id']));counts[p['group_id']]=len(physical_ids[p['group_id']])
            used.append({'id':p['id'],'group_id':p['group_id'],'overlap_m':overlap})
    return {'status':'PASS' if all(n<=maximum_per_group for n in counts.values()) else 'FAIL',
            'counts':counts,'used':used,'maximum_per_group':maximum_per_group,
            'count_basis':'DISTINCT_PHYSICAL_SHARED_BOUNDARY_ENTRIES;OPEN_GROUND_EXCLUDED',
            'construction_permission_confirmed':False}
