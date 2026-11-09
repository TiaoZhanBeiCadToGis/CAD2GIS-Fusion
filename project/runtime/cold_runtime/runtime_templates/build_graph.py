"""Reviewed polygons, continuous visibility and source-owned underground entries."""
from pathlib import Path
import json,sys,math,time,os
ROOT=Path(os.environ['FIBERWEAVE_PROJECT_ROOT']);WORK=Path(os.environ['FIBERWEAVE_SOLVER_ENGINE']);sys.path.insert(0,str(WORK))
import numpy as np
import networkx as nx
from shapely.geometry import Point,LineString,shape,mapping
from shapely.ops import unary_union,transform
from shapely.prepared import prep
from shapely.strtree import STRtree
from pyproj import Transformer
from cad2gis.design.reviewed_surface_routing import admit_surfaces,entry_line,road_policy,road_route_allowed
OUT=Path(__file__).resolve().parent;INP=OUT/'inputs';DEST=OUT/os.environ.get('GRAPH_VERSION','graph-01');START=time.monotonic()
def read(p):return json.loads(p.read_text(encoding='utf8'))
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
def event(**v):print(json.dumps(dict(**v,elapsed_seconds=round(time.monotonic()-START,2))),flush=True)
def main():
    DEST.mkdir(exist_ok=False);record=read(INP/'design-surfaces.json');policy=admit_surfaces(record);buildings=read(INP/'buildings.json');original=read(INP/'original-records.json')
    policy['fixed_entry_points']={c:[shape(s['geometry']) for s in b['slots']] for c,b in buildings.items()}
    free=policy['public_allowed'];allowed=policy['_prepared_allowed'];points={};keys={};road=road_policy(policy['roads'],verge_m=1.)
    # Source building wall bearings orient the grid; no source outdoor line
    # geometry, BOITE layout or manually drawn pipe route seeds this graph.
    bearings=[]
    for g in policy['buildings'].values():
        for a,b in zip(g.exterior.coords,list(g.exterior.coords)[1:]):
            length=math.dist(a,b)
            if length>4:bearings.append((math.atan2(b[1]-a[1],b[0]-a[0])%(math.pi/2),length))
    hist=np.zeros(90)
    for angle,length in bearings:hist[round(math.degrees(angle))%90]+=length
    theta=math.radians(int(hist.argmax()));cos,sin=math.cos(theta),math.sin(theta);origin=free.centroid
    def node(p):
        if road['core'].contains(p):return None
        xy=round(p.x,4),round(p.y,4)
        if xy not in keys:keys[xy]='surface:'+str(len(keys)+1);points[keys[xy]]=Point(xy)
        return keys[xy]
    def rotated(x,y):return Point(origin.x+x*cos-y*sin,origin.y+x*sin+y*cos)
    # Offset roof edges offer constructible facade-side support alternatives.
    for g in [*policy['buildings'].values(),*policy['other_buildings']]:
        shell=g.buffer(.3,join_style=2).simplify(.08)
        for part in shell.geoms if hasattr(shell,'geoms') else [shell]:
            for ring in [part.exterior,*part.interiors]:
                for xy in ring.coords:
                    p=Point(xy)
                    if allowed.covers(p):node(p)
    for part in free.simplify(.1).geoms if hasattr(free.simplify(.1),'geoms') else [free.simplify(.1)]:
        for ring in [part.exterior,*part.interiors]:
            for xy in ring.coords:
                p=Point(xy)
                if allowed.covers(p):node(p)
    radius=max(origin.distance(Point(x,y)) for x,y in [free.bounds[:2],free.bounds[2:]])+10
    for x in np.arange(-radius,radius+6,6):
        for y in np.arange(-radius,radius+6,6):
            p=rotated(x,y)
            if allowed.covers(p):node(p)
    # Crossings are generated from actual local road boundaries at continuous
    # stations, including every relevant roof/frontage projection, not fixed
    # locations every40m. Both ends lie in the allowed road-edge band.
    crossing_edges=[]
    for p in list(points.values()):
        if road['core'].distance(p)>5:continue
        boundary=road['segments'][road['index'].nearest(p)];a,b=boundary.coords;dx,dy=b[0]-a[0],b[1]-a[1];norm=math.hypot(dx,dy);dx,dy=-dy/norm,dx/norm
        cast=LineString([(p.x-dx*45,p.y-dy*45),(p.x+dx*45,p.y+dy*45)]).intersection(road['core'])
        parts=[g for g in (cast.geoms if hasattr(cast,'geoms') else [cast]) if g.geom_type=='LineString' and not g.is_empty and g.distance(p)<8]
        if not parts:continue
        part=min(parts,key=lambda g:g.distance(p));a,b=list(part.coords)[0],list(part.coords)[-1];vx,vy=b[0]-a[0],b[1]-a[1];norm=math.hypot(vx,vy)
        if norm<.1:continue
        a=Point(a[0]-vx/norm*.7,a[1]-vy/norm*.7);b=Point(b[0]+vx/norm*.7,b[1]+vy/norm*.7);cross=LineString([a,b])
        if allowed.covers(cross) and road_route_allowed(cross,road):
            u,v=node(a),node(b)
            if u and v:crossing_edges.append((u,v,LineString([points[u],points[v]])))
    names=list(points);geoms=[points[n] for n in names];index=STRtree(geoms);graph=nx.Graph();near=STRtree(list(policy['buildings'].values()))
    for n,p in points.items():
        distance=p.distance(list(policy['buildings'].values())[near.nearest(p)])
        graph.add_node(n,geometry=mapping(p),support_cost_mad=100. if distance<=1.5 else 6000.)
    for i,a in enumerate(names):
        if i%500==0:event(phase='VISIBILITY_GRAPH',processed=i,total=len(names))
        candidates=index.query(geoms[i],predicate='dwithin',distance=35)
        for j in candidates:
            if j<=i:continue
            line=LineString([geoms[i],geoms[j]])
            if line.length<.05 or not allowed.covers(line):continue
            if not road_route_allowed(line,road):continue
            graph.add_edge(a,names[j],geometry=mapping(line),length_m=line.length,source_id='REVIEWED_SURFACE_VISIBILITY')
    for a,b,line in crossing_edges:graph.add_edge(a,b,length_m=line.length,geometry=mapping(line),source_id='CONTINUOUS_NORMAL_ROAD_CROSSING')
    tf=Transformer.from_crs(4326,32629,always_xy=True).transform
    sites={};contacts={}
    for site in original['layers']['SITE']:
        code=site['CODE'];root=transform(tf,shape(site['geometry']));root_name='site:'+code
        owned=[g for g in policy['buildings'].values() if g.buffer(.002).covers(root)]
        root_prepared=prep(free.union(unary_union(owned)).buffer(.001));roots=[]
        for distance,n in sorted((p.distance(root),n) for n,p in points.items() if n in graph and graph.degree(n)>0):
            if distance>60:break
            line=LineString([root,points[n]])
            if root_prepared.covers(line) and road_route_allowed(line,road):roots.append((distance,n,line))
            if len(roots)>=12:break
        if not roots:raise ValueError('SITE_ACCESS_NOT_FOUND:'+code)
        _,n,line=roots[0];points[root_name]=root;graph.add_node(root_name,geometry=mapping(root),support_cost_mad=6000.)
        graph.add_edge(root_name,n,length_m=line.length,geometry=mapping(line),source_id='FIXED_SOURCE_SITE_ACCESS')
        sites[code]=root_name;contacts[code]=dict(node=root_name,host=n,length_m=line.length,geometry=mapping(line),owned_roofs=len(owned))
    root=sites[next(r['CODE'] for r in original['layers']['SITE'] if r['TYPE']=='NRO')]
    seed=read(INP/'schema-bootstrap.json');transports=[r for r in seed['layers']['CABLE'] if r['properties']['TYPE_CABLE']=='TRANSPORT']
    box_codes={r['properties'][f] for r in transports for f in ['ORIGINE','EXTREMITE'] if r['properties'][f] not in sites}
    assert len(box_codes)==1
    box_code=next(iter(box_codes));box_row=next(r for r in seed['layers']['BOITE'] if r['properties']['CODE']==box_code)
    before=transform(tf,shape(box_row['geometry']))
    eligible=[n for n in graph if n not in sites.values() and road['core'].distance(points[n])>=.00001]
    selected=min(eligible,key=lambda n:(points[n].distance(before),n));gap=points[selected].distance(before)
    assert gap<=8.,('TRANSPORT_JUNCTION_ACCESS',gap)
    dump(DEST/'site-contacts.json',dict(sites=sites,contacts=contacts,transport_junction=dict(code=box_code,node=selected,source_geometry=mapping(before),proposed_geometry=mapping(points[selected]),displacement_m=gap,source_fact=False)))
    dump(DEST/'all-graph-checkpoint.json',dict(nodes={n:graph.nodes[n] for n in graph},edges=[dict(from_node=a,to_node=b,**v) for a,b,v in graph.edges(data=True)]))
    graph=graph.subgraph(nx.node_connected_component(graph,root)).copy()
    assert set(sites.values())<=set(graph),'FIXED_SITES_DISCONNECTED';options={};failed=[]
    for code,b in buildings.items():
        target=shape(b['slots'][0]['geometry']);choices=[]
        for distance,n in sorted((p.distance(target),n) for n,p in points.items() if n in graph and n not in sites.values()):
            if distance>65:break
            line=entry_line(points[n],target,code,policy)
            if line is None or line.intersection(road['_audit_core']).length>.01:continue
            choices.append(dict(node=n,geometry=mapping(line),length_m=line.length,owned_roof_indices=b['owned_roof_indices']))
            if len(choices)>=32:break
        if not choices:
            failed.append(code);dump(DEST/('entry-debug-'+code+'.json'),dict(nearest=[dict(node=n,distance=d,geometry=mapping(points[n])) for d,n in sorted((p.distance(target),n) for n,p in points.items() if n in graph)[:12]],own_entry_covers_target=policy['_entry_cache'][code].covers(target)))
        options[code]=choices;event(phase='ENTRY_READY',building=code,options=len(choices))
    dump(DEST/'entry-failures.json',failed)
    if failed:raise ValueError('MISSING_OWNED_ENTRY:'+str(failed))
    raw=read(INP/'raw-road-catalog.json');raw.pop('road_crossing_policy',None)
    codes=sorted(policy['buildings']);roofs=[policy['buildings'][c] for c in codes]
    surface=raw['access_evidence']['__surface__'];surface.update(area=mapping(free),roofs=[mapping(g) for g in roofs],hard_roofs=[mapping(policy['deep_buildings'])],
        pavement=mapping(policy['roads'].buffer(-1.)),road_interpretation_surface=mapping(policy['roads'].buffer(-1.)))
    raw['points']={n:mapping(p) for n,p in points.items()};raw['image_surface_contract']=dict(source=str(INP/'design-surfaces.json'),tolerance_m=0,road_boundary_tolerance_m=1,greenery_cost_penalty=0,entry_pose='SOUTERRAIN',manual_outdoor_geometry_seed=False)
    dump(DEST/'raw-road-catalog.json',raw);dump(DEST/'entry-options.json',options)
    dump(DEST/'public-graph.json',dict(nodes={n:graph.nodes[n] for n in graph},edges=[dict(from_node=a,to_node=b,**v) for a,b,v in graph.edges(data=True)]))
    dump(DEST/'surface-geometries.json',dict(allowed=mapping(free),roads=mapping(policy['roads']),road_core=mapping(road['core']),deep_buildings=mapping(policy['deep_buildings']),grid_bearing_degrees=math.degrees(theta),grid_step_m=6,visibility_radius_m=35,road_boundary_band_m=1.))
    event(status='GRAPH_READY',nodes=len(graph),edges=graph.number_of_edges(),options=sum(map(len,options.values())),public_area_m2=free.area)
if __name__=='__main__':main()
