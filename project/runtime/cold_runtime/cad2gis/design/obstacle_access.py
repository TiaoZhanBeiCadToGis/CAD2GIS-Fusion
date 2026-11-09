"""Bounded metric visibility routes from public carriers to every demand.

Boundary-following geometry is a wall-vicinity hypothesis, not permission or
an inferred installed support. No completed-design device/cable is an input.
"""
import math
from itertools import combinations
import networkx as nx
from shapely.geometry import Point,LineString
from shapely.ops import unary_union


def propose_access(terminals,sources,footprints,*,max_route_m=120.,clearance_m=.3,count=3,target_snap_m=0.,non_exemptible=(),max_own_transit_m=None):
    if (not terminals or not sources or type(count) is not int or not 1<=count<=8 or
        any(not math.isfinite(v) or v<=0 for v in [max_route_m,clearance_m]) or not math.isfinite(target_snap_m) or target_snap_m<0):raise ValueError('ACCESS_OPTIONS')
    parts=[]
    for poly in footprints:
        if poly.geom_type not in {'Polygon','MultiPolygon'} or not poly.is_valid:raise ValueError('ACCESS_FOOTPRINT')
        parts.extend(poly.geoms if poly.geom_type=='MultiPolygon' else [poly])
    local=[(i,poly) for i,poly in enumerate(parts) if any(poly.distance(t)<=max_route_m for t in terminals.values())]
    inflated={i:poly.buffer(clearance_m,join_style=2) for i,poly in local};allblocked=unary_union(list(inflated.values()))
    anchors={};coords={}
    def key(point):
        k=round(point.x,8),round(point.y,8);coords.setdefault(k,point);return k
    for tid,target in sorted(terminals.items()):
        near=sorted(((line.distance(target),sid,line) for sid,line in sources.items()),key=lambda v:(v[0],v[1]))
        for distance,sid,line in near[:32]:
            if distance>max_route_m:continue
            candidates=[line.interpolate(line.project(target)),Point(line.coords[0]),Point(line.coords[-1])]
            for point in candidates:
                if point.distance(target)>max_route_m or allblocked.contains(point):continue
                k=key(point);anchors.setdefault(k,set()).add(sid)
    merged=allblocked
    polygons=list(merged.geoms) if hasattr(merged,'geoms') else ([] if merged.is_empty else [merged])
    for poly in polygons:
        for xy in list(poly.exterior.coords)[:-1]:key(Point(xy))
        for ring in poly.interiors:
            for xy in list(ring.coords)[:-1]:key(Point(xy))
    if len(coords)>1600:raise ValueError('ACCESS_VISIBILITY_SIZE_LIMIT_ALL_DEMANDS_RETAINED')
    def visible(a,b,obstacles):
        if a.equals(b):return False
        return LineString([a,b]).relate_pattern(obstacles,'F********')
    graph=nx.Graph();graph.add_nodes_from(coords)
    for a,b in combinations(sorted(coords),2):
        distance=coords[a].distance(coords[b])
        if distance<=max_route_m and visible(coords[a],coords[b],allblocked):graph.add_edge(a,b,weight=distance)
    routes={};unrouted=[]
    for tid,target in sorted(terminals.items()):
        own=[i for i,poly in local if i not in non_exemptible and poly.covers(target)];ownership='POINT_CONTAINED_IN_PUBLIC_FOOTPRINT' if own else 'NO_CONFIRMED_TARGET_FOOTPRINT'
        if not own and target_snap_m:
            nearby=[i for i,poly in local if i not in non_exemptible and poly.distance(target)<=target_snap_m]
            if len(nearby)==1:own=nearby;ownership='RESEARCH_UNIQUE_NEAR_FOOTPRINT_UNCONFIRMED'
        blocked=unary_union([v for i,v in inflated.items() if i not in own])
        h=graph.copy();end=('terminal',tid);h.add_node(end)
        for k,point in coords.items():
            distance=point.distance(target)
            if distance<=1e-8:h.add_edge(end,k,weight=0.)
            elif distance<=max_route_m and visible(target,point,blocked):h.add_edge(end,k,weight=distance)
        distances,paths=nx.single_source_dijkstra(h,end,cutoff=max_route_m,weight='weight');choices=[]
        for k in sorted(anchors,key=lambda k:(distances.get(k,float('inf')),k)):
            if k not in distances:continue
            if any(coords[k].distance(Point(v['geometry'].coords[0]))<2. for v in choices):continue
            xy=[coords[v].coords[0] for v in reversed(paths[k][1:])]+[target.coords[0]]
            xy=[v for i,v in enumerate(xy) if i==0 or v!=xy[i-1]]
            if len(xy)<2:continue
            line=LineString(xy)
            if max_own_transit_m is not None and any(line.intersection(parts[i]).length>max_own_transit_m for i in own):continue
            # A neighboring demand is never an accidental transit junction.
            if any(other!=tid and line.distance(point)<1e-7 for other,point in terminals.items()):continue
            if any(line.intersection(poly).length>1e-7 for i,poly in local if i not in own):raise ValueError('ACCESS_OBSTACLE_POSTCHECK')
            choices.append(dict(geometry=line,length_m=line.length,source_ids=sorted(anchors[k]),target_footprint_indices=own,target_ownership=ownership,
                mode='OBSTACLE_AVOIDING_WALL_VICINITY_CANDIDATE',installation_and_entry_confirmed=False,permission_confirmed=False))
            if len(choices)==count:break
        routes[tid]=choices
        if not choices:unrouted.append(tid)
    return dict(routes=routes,unrouted=unrouted,demand_ids=sorted(terminals),vertices=len(coords),visibility_edges=graph.number_of_edges(),
                max_route_m=max_route_m,clearance_m=clearance_m,construction_grade=False)
