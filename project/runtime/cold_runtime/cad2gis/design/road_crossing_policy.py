"""Road-side candidate corridors and short normal crossing portals in metric CRS.

Widths and crossing spacing are explicit research inputs, not surveyed permits.
Road polygons are not themselves an unrestricted routing surface.
"""
import math
from shapely.geometry import LineString,Point,shape
from shapely.ops import unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree


def _g(g):return shape(g) if isinstance(g,dict) else g


def calibrate_carriageway_widths(roads,protected_points,*,clearance_m=.5,min_half_width_m=2.):
    """Reconcile estimated widths with fixed indoor installation evidence.

    This adjusts a width hypothesis, never a surveyed road boundary or a point.
    Impossible clearances remain a conflict instead of creating a road hole.
    """
    from copy import deepcopy
    adjusted=deepcopy(roads);audit=[]
    if not adjusted or clearance_m<=0 or min_half_width_m<=0:raise ValueError('ROAD_CLEARANCE_POLICY')
    for source in protected_points:
        point=_g(source['geometry'])
        i=min(range(len(adjusted)),key=lambda j:_g(adjusted[j]['geometry']).distance(point))
        road=adjusted[i];distance=_g(road['geometry']).distance(point);maximum=distance-clearance_m
        if maximum>=road['half_width_m']:continue
        if maximum<min_half_width_m:raise ValueError('ROAD_SOURCE_INSTALLATION_CONFLICT:'+str(source['id']))
        audit.append(dict(source_id=source['id'],road_id=road['id'],source_distance_m=distance,
            old_half_width_m=road['half_width_m'],new_half_width_m=maximum,
            clearance_m=clearance_m,source_point_moved=False,width_is_research_hypothesis=True))
        road['half_width_m']=maximum
    return adjusted,audit


def build_roadside_policy(roads,road_surface,*,roof_obstacles=(),portal_spacing_m=40.,verge_width_m=2.,portal_halfwidth_m=.35):
    values=[portal_spacing_m,verge_width_m,portal_halfwidth_m]
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in values):raise ValueError('ROAD_POLICY_PARAMETER')
    surface=_g(road_surface);roofs=unary_union([_g(g) for g in roof_obstacles]);obstructed=roofs.buffer(.6)
    available=surface.difference(obstructed);records=[];coreparts=[]
    for r in roads:
        line=_g(r['geometry']);width=r['half_width_m']
        if (type(width) not in (int,float) or not math.isfinite(width) or width<=0
                or line.geom_type!='LineString' or line.is_empty or not line.is_valid):raise ValueError('ROAD_WIDTH_OR_CENTERLINE')
        records.append(dict(id=r['id'],line=line,width=width));coreparts.append(line.buffer(width,join_style=2))
    if not records:raise ValueError('ROAD_CENTERLINES_REQUIRED')
    # Surface holes denote missing/unsuitable candidate ground. They cannot
    # erase the exclusion road that private connectors must also respect.
    core=unary_union(coreparts)
    verge=core.buffer(verge_width_m,join_style=2).difference(core.buffer(-.001)).intersection(available)
    portals=[]
    for r in records:
        line,width=r['line'],r['width'];count=max(1,math.ceil(line.length/portal_spacing_m))
        for j in range(count):
            distance=(j+.5)*line.length/count;p=line.interpolate(distance)
            a=line.interpolate(max(0.,distance-.5));b=line.interpolate(min(line.length,distance+.5))
            dx,dy=b.x-a.x,b.y-a.y;length=math.hypot(dx,dy)
            if length<1e-6:continue
            dx,dy=dx/length,dy/length;nx,ny=-dy,dx;span=width+verge_width_m
            cross=LineString([(p.x-nx*span,p.y-ny*span),(p.x+nx*span,p.y+ny*span)])
            clipped=cross.intersection(available)
            pieces=list(clipped.geoms) if hasattr(clipped,'geoms') else [clipped]
            candidates=[]
            for part in pieces:
                if part.is_empty or part.geom_type!='LineString' or part.distance(p)>.001:continue
                along=[(x-p.x)*nx+(y-p.y)*ny for x,y in [part.coords[0],part.coords[-1]]]
                if min(along)<-width-.1 and max(along)>width+.1:candidates.append(part)
            if not candidates:continue
            cross=max(candidates,key=lambda g:g.length)
            polygon=cross.buffer(portal_halfwidth_m,cap_style=2)
            if cross.intersection(obstructed).length>.001:continue
            portals.append(dict(id=str(r['id'])+':cross:'+str(j+1),road_id=r['id'],center=[p.x,p.y],
                tangent=[dx,dy],geometry=polygon.intersection(available),
                centerline=cross,crossing_length_m=cross.intersection(core).length,permission_confirmed=False))
    cross=unary_union([r['geometry'] for r in portals])
    allowed=verge.union(cross).difference(obstructed)
    audit_core=core.buffer(-.002);forbidden=audit_core.difference(cross.buffer(.001))
    return dict(traffic_core=core,verges=verge,portals=portals,portal_union=cross,allowed=allowed,
        widths_are_assumptions=True,portal_spacing_m=portal_spacing_m,verge_width_m=verge_width_m,
        same_constraints_for_cost_and_length=True,road_ids=[r['id'] for r in records],
        _audit_core=audit_core,_forbidden=forbidden,_prepared_forbidden=prep(forbidden),
        _portal_index=STRtree([p['geometry'] for p in portals]))


def audit_route(line,policy,*,include_surface_distance=True):
    line=_g(line);core=policy.get('_audit_core')
    if core is None:core=policy['traffic_core'].buffer(-.002)
    inside=line.intersection(core)
    unapproved=inside.difference(policy['portal_union'].buffer(.001)).length
    hits=[];angles=[];excess=0.
    candidates=policy['portals'] if '_portal_index' not in policy else [policy['portals'][i] for i in policy['_portal_index'].query(inside)]
    for p in candidates:
        cut=inside.intersection(p['geometry'])
        if cut.length<1e-8:continue
        hits.append(p['id']);pieces=list(cut.geoms) if hasattr(cut,'geoms') else [cut]
        excess+=max(0.,cut.length-p['crossing_length_m']/math.sin(math.radians(75))-.05)
        for part in pieces:
            if part.geom_type!='LineString' or part.length<1e-8:continue
            for a,b in zip(part.coords,list(part.coords)[1:]):
                vx,vy=b[0]-a[0],b[1]-a[1];den=math.hypot(vx,vy)
                if den<1e-8:continue
                cosine=min(1.,abs((vx*p['tangent'][0]+vy*p['tangent'][1])/den))
                angles.append(math.degrees(math.acos(cosine)))
    return dict(unapproved_carriageway_m=unapproved,carriageway_m=inside.length,
        crossing_portals=sorted(set(hits)),crossing_count=len(set(hits)),
        crossing_excess_m=excess,
        crossing_angle_degrees=min(angles,default=90.),outside_candidate_surface_m=line.difference(policy['allowed'].buffer(.001)).length if include_surface_distance else None)


def route_allowed(line,policy,*,allow_private_ground=False):
    line=_g(line)
    if '_prepared_forbidden' in policy and policy['_prepared_forbidden'].intersects(line) and line.intersection(policy['_forbidden']).length>.001:return False
    value=audit_route(line,policy,include_surface_distance=not allow_private_ground)
    return (value['unapproved_carriageway_m']<=.001 and value['crossing_angle_degrees']>=75. and value['crossing_excess_m']<=.001
            and (allow_private_ground or value['outside_candidate_surface_m']<=.001))
