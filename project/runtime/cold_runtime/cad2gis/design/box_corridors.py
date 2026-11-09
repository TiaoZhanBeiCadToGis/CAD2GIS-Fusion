"""Public-road vicinity hypotheses with explicit planar physical junctions.

No completed-design cable is an input. Visibility links stay within a buffered
public road corridor and outside known footprints. Permissions remain pending.
"""
from copy import deepcopy
from itertools import pairwise
from collections import defaultdict
import math
import networkx as nx
from shapely.geometry import Point,LineString
from shapely.ops import unary_union,substring
from cad2gis.scene.models import fingerprint


def expand_corridors(p,points,geometries,roads,buildings,*,civil_per_m,max_link_m=120.,road_buffer_m=8.,max_links=40):
    if (type(max_links) is not int or not 1<=max_links<=128 or
        any(not math.isfinite(v) or v<=0 for v in [max_link_m,road_buffer_m]) or not math.isfinite(civil_per_m) or civil_per_m<0):raise ValueError('CORRIDOR_OPTIONS')
    q=deepcopy(p);pts=dict(points);geoms=dict(geometries)
    terminal={v['node'] for v in p['demands'].values()}
    road_area=unary_union(roads).buffer(road_buffer_m);g=nx.Graph()
    for c in p['carriers']:g.add_edge(c['from_node'],c['to_node'],weight=c['length_m'])
    anchors=sorted(set(points)-terminal)
    candidates=[];examined=0
    for a in anchors:
        near=sorted((b for b in anchors if b!=a and not g.has_edge(a,b)),key=lambda b:(points[a].distance(points[b]),b))[:10]
        for b in near:
            if a>b:continue
            line=LineString([points[a],points[b]]);length=line.length
            if length<1. or length>max_link_m:continue
            examined+=1
            if not road_area.covers(line):continue
            if any(line.intersection(poly).length>1e-6 for poly in buildings):continue
            if any(line.intersection(old).length>1e-6 for old in geoms.values()):continue
            if a not in g or b not in g or not nx.has_path(g,a,b):continue
            detour=nx.shortest_path_length(g,a,b,weight='weight')
            if detour<length*1.15:continue
            candidates.append((-(detour-length),a,b,line))
    # Spatially distributed candidates, including root access, rather than one
    # hand-picked screenshot region. Preserve all old edges and their metadata.
    candidates.sort(key=lambda x:(x[0],x[1],x[2]));selected=[];degree=defaultdict(int)
    rootfirst=[c for c in candidates if p['root'] in c[1:3]]
    for c in [*rootfirst,*candidates]:
        _,a,b,line=c
        if any(a==x[1] and b==x[2] for x in selected):continue
        if degree[a]>=3 or degree[b]>=3:continue
        if any(line.intersection(x[3]).length>1e-6 for x in selected):continue
        selected.append(c);degree[a]+=1;degree[b]+=1
        if len(selected)>=max_links:break
    newlines={'corridor:'+fingerprint([a,b]):(a,b,line) for _,a,b,line in selected}
    all_lines={**{k:(c['from_node'],c['to_node'],geoms[k]) for k,c in ((c['carrier_id'],c) for c in p['carriers'])},**newlines}
    cuts={k:{0.,line.length} for k,(_,_,line) in all_lines.items()}
    def point_hits(hit):
        if hit.is_empty:return []
        if hit.geom_type=='Point':return [hit]
        if hasattr(hit,'geoms'):return [v for item in hit.geoms for v in point_hits(item)]
        return []
    # Old-old crossings retain their original topology. Only proposed corridor
    # intersections create candidate physical junctions (never optical splices).
    for k,(_,_,line) in newlines.items():
        for j,(_,_,other) in all_lines.items():
            if j==k:continue
            for hit in point_hits(line.intersection(other)):
                cuts[k].add(line.project(hit));cuts[j].add(other.project(hit))
    def node(point):
        matches=[n for n,xy in pts.items() if xy.distance(point)<1e-6]
        if matches:return sorted(matches)[0]
        n='road-junction:'+fingerprint([round(point.x,7),round(point.y,7)])[:24];pts[n]=point;return n
    records=[];expanded={};new_geoms={}
    source={c['carrier_id']:c for c in p['carriers']}
    for k,(a,b,line) in all_lines.items():
        ordered=sorted(cuts[k]);pieces=[]
        for i,(lo,hi) in enumerate(pairwise(ordered)):
            if hi-lo<1e-6:continue
            piece=substring(line,lo,hi);start=a if lo<1e-6 else node(Point(piece.coords[0]));end=b if line.length-hi<1e-6 else node(Point(piece.coords[-1]))
            key=k if len(ordered)==2 else k+':part:'+str(i)
            if k in source:
                rec={**source[k], 'carrier_id':key,'from_node':start,'to_node':end,'length_m':piece.length,'fixed_cost':source[k]['fixed_cost']*piece.length/line.length}
            else:rec=dict(carrier_id=key,from_node=start,to_node=end,capacity=100000,length_m=piece.length,fixed_cost=piece.length*civil_per_m)
            records.append(rec);new_geoms[key]=piece;pieces.append(key)
        expanded[k]=pieces
    q['nodes']=sorted(pts);q['carriers']=records
    for a in [*q['arcs'],*q['assignments']]:
        current=a['from_node'] if 'from_node' in a else q['facilities'][a['facility']]['node'];keys=[]
        for k in a['carriers']:
            c=source[k];forward=c['from_node']==current
            if not forward and c['to_node']!=current:raise ValueError('CORRIDOR_OLD_PATH')
            keys.extend(expanded[k] if forward else reversed(expanded[k]));current=c['to_node'] if forward else c['from_node']
        a['carriers']=keys
    physical=nx.Graph()
    for c in records:physical.add_edge(c['from_node'],c['to_node'],key=c['carrier_id'],weight=c['length_m'])
    q['branches']=sorted(set(q['branches'])|{n for n in physical if physical.degree(n)>=3 and n not in terminal|{p['root']}})
    directed=nx.DiGraph();directed.add_nodes_from(physical)
    for a,b,v in physical.edges(data=True):
        if a not in terminal:directed.add_edge(a,b,**v)
        if b not in terminal:directed.add_edge(b,a,**v)
    sources=[p['root'],*q['branches']];short={b:nx.single_source_dijkstra(directed,b,weight='weight') for b in sources}
    signatures={(a['from_node'],a['to_node'],tuple(a['carriers'])) for a in q['arcs']};pairs=set()
    for b in q['branches']:
        pairs.add((p['root'],b,b))
        near=sorted((v for v in q['branches'] if v!=b and v in short[b][0]),key=lambda v:(short[b][0][v],v))[:8]
        pairs.update((b,v,v) for v in near)
    for f,row in q['facilities'].items():
        n=row['node'];near=sorted((b for b in q['branches'] if n in short[b][0]),key=lambda b:(short[b][0][n],b))[:6]
        pairs.update((b,f,n) for b in [p['root'],*near])
    for a,b,n in sorted(pairs):
        if n not in short[a][0]:continue
        route=short[a][1][n];keys=[physical[x][y]['key'] for x,y in pairwise(route)];sig=(a,b,tuple(keys))
        if sig in signatures:continue
        signatures.add(sig);q['arcs'].append(dict(arc_id='corridor-arc:'+fingerprint(sig),from_node=a,to_node=b,carriers=keys,length_m=short[a][0][n]))
    q.setdefault('pending',[]).extend(['PUBLIC_ROAD_8M_VICINITY_NOT_VERIFIED_RIGHT_OF_WAY','NEW_CORRIDOR_JUNCTION_SUPPORTS_AND_PERMISSIONS_UNCONFIRMED','PUBLIC_BUILDING_FOOTPRINTS_INCOMPLETE'])
    return q,pts,new_geoms,dict(examined=examined,accepted_links=len(selected),new_junctions=len(pts)-len(points),root_degree_before=g.degree(p['root']),root_degree_after=physical.degree(p['root']),construction_grade=False,
        links=[dict(from_node=a,to_node=b,length_m=line.length,geometry=line.__geo_interface__) for _,a,b,line in selected])
