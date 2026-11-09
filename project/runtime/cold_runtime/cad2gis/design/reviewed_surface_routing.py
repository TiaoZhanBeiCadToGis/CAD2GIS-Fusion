"""Metric image-surface tolerance and private first-PBO entry ownership.

Greenery supplies neither obstacles nor prices. Adjacent building partitions
are united before erosion so party walls never become public corridors.
"""
import math
from pyproj import CRS
from shapely.geometry import shape,LineString
from shapely.ops import unary_union,nearest_points
from shapely.prepared import prep
from shapely.geometry import Point
from shapely.strtree import STRtree

def admit_surfaces(record,*,tolerance_m=1.5):
    crs=CRS.from_user_input(record['crs'])
    if not crs.is_projected or abs(crs.axis_info[0].unit_conversion_factor-1)>1e-9:raise ValueError('SURFACE_METRIC_CRS')
    routing=record.get('routing_policy',{})
    building_tolerance=routing.get('building_boundary_tolerance_m',tolerance_m)
    ground_tolerance=routing.get('ground_boundary_tolerance_m',tolerance_m)
    for value in (tolerance_m,building_tolerance,ground_tolerance):
        if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=1.5:raise ValueError('SURFACE_BOUNDARY_TOLERANCE')
    layers=record['layers'];buildings={r['properties']['CODE']:shape(r['geometry']) for r in layers['buildings']}
    if len(buildings)!=len(layers['buildings']):raise ValueError('SURFACE_BUILDING_ID')
    others=[shape(r['geometry']) for r in layers.get('obstacles_static',[])]
    candidates=unary_union([shape(r['geometry']) for r in layers['routing_surface_candidates']])
    scope=unary_union([shape(r['geometry']) for r in layers['design_scope']])
    geometries=[*buildings.values(),*others,candidates,scope]
    if any(g.is_empty or not g.is_valid or g.geom_type not in {'Polygon','MultiPolygon'} for g in geometries):raise ValueError('SURFACE_POLYGON')
    blocked=unary_union([*buildings.values(),*others]).buffer(-building_tolerance)
    allowed=candidates.buffer(ground_tolerance,join_style=2).intersection(scope.buffer(ground_tolerance)).difference(blocked)
    roads=unary_union([shape(r['geometry']) for r in layers.get('roads',[])])
    return dict(crs=crs.to_string(),buildings=buildings,other_buildings=others,
        public_allowed=allowed,scope=scope,roads=roads,deep_buildings=blocked,
        tolerance_m=building_tolerance,ground_boundary_tolerance_m=ground_tolerance,greenery_avoidance_enabled=False,greenery_cost_penalty=0,
        _prepared_allowed=prep(allowed.buffer(.001)),_entry_cache={},
        fixed_entry_endpoint_exceptions=routing.get('fixed_entry_endpoint_exceptions',[]))

def entry_line(public_point,target,owner,policy):
    if owner not in policy['buildings']:raise ValueError('ENTRY_OWNER')
    if not policy['_prepared_allowed'].covers(public_point):return None
    own=policy['buildings'][owner];tolerance=policy['tolerance_m']
    fixed=policy.get('fixed_entry_points',{}).get(owner,[])
    source_fixed=any(target.distance(p)<.001 for p in fixed)
    if not own.buffer(tolerance+.001).covers(target) and not source_fixed:return None
    cache=policy['_entry_cache']
    if owner not in cache:
        foreign=unary_union([g for k,g in policy['buildings'].items() if k!=owner]+policy['other_buildings']).buffer(-tolerance)
        # The explicitly source-owned underground first-PBO lead is designed
        # independently of the public road/courtyard candidate envelope.
        # The project boundary and foreign building interiors still apply.
        available=policy['scope'].buffer(policy['ground_boundary_tolerance_m']).difference(foreign)
        cache[owner]=prep(available.buffer(.001))
    line=LineString([public_point,target])
    if line.length>.001 and cache[owner].covers(line):return line
    # A source-fixed endpoint can conflict with a reviewed shared roof boundary.
    # An explicit, point-specific authorization adds only the nearest-boundary
    # terminal leg. It never erodes that roof or changes the public corridor.
    for exception in policy['fixed_entry_endpoint_exceptions']:
        if exception.get('authorization')!='USER_CONFIRMED' or exception.get('owner')!=owner or not source_fixed:continue
        if target.distance(shape(exception['target']))>.001:continue
        foreign=policy['buildings'].get(exception['foreign_building'])
        if foreign is None or not foreign.contains(target):continue
        contact=nearest_points(foreign.boundary,target)[0];depth=contact.distance(target)
        limit=exception['max_depth_m']
        if type(limit) not in (int,float) or not math.isfinite(limit) or limit<0 or depth>limit:continue
        approach=LineString([public_point,contact])
        if not cache[owner].covers(approach):continue
        tail=LineString([contact,target])
        others=unary_union([g for k,g in policy['buildings'].items() if k not in {owner,exception['foreign_building']}]+policy['other_buildings'])
        if tail.intersection(others.buffer(-.001)).length>.001:continue
        return LineString([public_point,contact,target])
    return None


def road_policy(roads,*,verge_m=1.5):
    """Continuous short normal crossings; no predefined portal locations.

    The curb band is an explicit planning assumption inside the reviewed road
    envelope, not an OSM road-width replacement or a vegetation cost.
    """
    if verge_m<=0:raise ValueError('ROAD_VERGE_WIDTH')
    core=roads.buffer(-verge_m);segments=[]
    for g in roads.geoms if hasattr(roads,'geoms') else [roads]:
        for ring in [g.exterior,*g.interiors]:
            for a,b in zip(ring.coords,list(ring.coords)[1:]):
                segment=LineString([a,b])
                if segment.length>2:segments.append(segment)
    return dict(roads=roads,core=core,_audit_core=core.buffer(-.001),_prepared_core=prep(core),segments=segments,index=STRtree(segments),verge_m=verge_m)


def road_route_allowed(line,policy):
    if not policy['_prepared_core'].intersects(line):return True
    inside=line.intersection(policy['_audit_core'])
    for part in inside.geoms if hasattr(inside,'geoms') else [inside]:
        if part.geom_type!='LineString' or part.length<.01:continue
        mid=part.interpolate(.5,normalized=True);boundary=policy['segments'][policy['index'].nearest(mid)];a,b=boundary.coords
        dx,dy=b[0]-a[0],b[1]-a[1];norm=math.hypot(dx,dy);dx,dy=dx/norm,dy/norm
        for a,b in zip(part.coords,list(part.coords)[1:]):
            vx,vy=b[0]-a[0],b[1]-a[1];length=math.hypot(vx,vy)
            if length>1e-8 and abs((vx*dx+vy*dy)/length)>math.cos(math.radians(75))+1e-8:return False
        normal=LineString([(mid.x-dy*100,mid.y+dx*100),(mid.x+dy*100,mid.y-dx*100)]).intersection(policy['core'])
        spans=[g.length for g in (normal.geoms if hasattr(normal,'geoms') else [normal]) if g.geom_type=='LineString' and g.distance(mid)<.001]
        if not spans or part.length>max(spans)/math.sin(math.radians(75))+.05:return False
    return True
