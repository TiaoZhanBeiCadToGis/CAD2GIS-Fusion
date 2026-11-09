"""Proposed civil technical points and real support-to-support carrier links.

Thresholds/prices are explicit competition assumptions, not surveyed assets or
an engineering standard. Physical noding never creates an optical splice.
"""
from collections import Counter
import math
import networkx as nx
from shapely.geometry import Point,LineString
from shapely.ops import unary_union,substring
from shapely.strtree import STRtree


def consolidate_numerical_points(points,links,*,tolerance=1e-4):
    """Merge sub-0.1mm noding artifacts, not distinct construction locations."""
    from copy import deepcopy
    result={};aliases={};removed=[]
    order=sorted(points,key=lambda n:(points[n]['type']!='IMMEUBLE','DEVICE_ACCESS' not in points[n]['reasons'],n))
    for ident in order:
        row=points[ident];near=[n for n,r in result.items() if row['geometry'].distance(r['geometry'])<=tolerance]
        target=min(near,key=lambda n:row['geometry'].distance(result[n]['geometry'])) if near else ident
        aliases[ident]=target
        if target==ident:result[ident]=deepcopy(row)
        else:result[target]['reasons']=sorted(set(result[target]['reasons'])|set(row['reasons'])|{'NUMERICAL_NODE_CONSOLIDATION'})
    output=[]
    for link in links:
        row=deepcopy(link);row['from_id']=aliases[row['from_id']];row['to_id']=aliases[row['to_id']]
        if row['from_id']==row['to_id']:
            if row['length_m']>tolerance:raise ValueError('PTECH_NONNUMERICAL_LOOP')
            removed.append(dict(link_id=row['link_id'],length_m=row['length_m'],source_carriers=row['source_carriers']));continue
        output.append(row)
    return result,output,dict(tolerance_m=tolerance,collapsed_points=len(points)-len(result),aliases=aliases,removed_numerical_links=removed)


def design_technical_network(catalog,selected_carriers,*,building_nodes=(),device_nodes=(),
                             max_span_m=100.,turn_degrees=70.,chamber_each=6000.,
                             building_entry_each=150.,civil_per_m=340.,_quantities_only=False):
    if not math.isfinite(max_span_m) or max_span_m<=0:raise ValueError('PTECH_SPAN')
    keys=sorted(set(selected_carriers))
    if any(k not in catalog.geometries for k in keys):raise ValueError('PTECH_CARRIER')
    if not keys:raise ValueError('PTECH_EMPTY_NETWORK')
    source=[catalog.geometries[k] for k in keys];network=unary_union(source)
    atoms=list(network.geoms) if hasattr(network,'geoms') else [network]
    key=lambda xy:(round(xy[0],6),round(xy[1],6))
    building={key(catalog.points[n].coords[0]) for n in building_nodes}
    device={key(catalog.points[n].coords[0]) for n in device_nodes}
    special={**{p:{'BUILDING_ENTRY'} for p in building},**{p:{'DEVICE_ACCESS'} for p in device-building}}
    graph=nx.Graph();coordinates={};extra_offsets={};atom_tree=STRtree(atoms)
    for p in building|device:
        point=Point(p)
        for index in atom_tree.query(point.buffer(1e-5)):
            line=atoms[int(index)]
            if point.distance(line)<1e-5:
                offset=line.project(point)
                if 1e-6<offset<line.length-1e-6:extra_offsets.setdefault(int(index),set()).add(offset)
    # Split internal polyline turns and exact selected equipment attachment
    # points. All other degree-two graph fragments can later be contracted.
    for index,line in enumerate(atoms):
        if line.geom_type!='LineString':raise ValueError('PTECH_PHYSICAL_LINE_REQUIRED')
        offsets={0.,line.length,*extra_offsets.get(index,())};xy=list(line.coords);at=0.
        for i in range(1,len(xy)-1):
            a,b,c=xy[i-1:i+2];u=(b[0]-a[0],b[1]-a[1]);v=(c[0]-b[0],c[1]-b[1]);lu=math.hypot(*u);lv=math.hypot(*v);at+=lu
            if min(lu,lv)>=.2 and math.degrees(math.acos(max(-1,min(1,(u[0]*v[0]+u[1]*v[1])/(lu*lv)))))>=turn_degrees:
                offsets.add(at);special.setdefault(key(b),set()).add('SHARP_TURN')
        offsets=sorted(offsets)
        for a,b in zip(offsets,offsets[1:]):
            if b-a<1e-7:continue
            g=substring(line,a,b);left,right=key(g.coords[0]),key(g.coords[-1])
            coordinates.setdefault(left,g.coords[0]);coordinates.setdefault(right,g.coords[-1])
            if left==right:raise ValueError('PTECH_COLLAPSED_PHYSICAL_EDGE')
            if graph.has_edge(left,right):raise ValueError('PTECH_PARALLEL_UNNODED_GEOMETRY')
            graph.add_edge(left,right,geometry=g,length=g.length)
    mandatory={n for n in graph if graph.degree(n)!=2 or n in special}
    for component in nx.connected_components(graph):
        own=mandatory&component
        if len(own)<2:
            first=min(own or component);mandatory.add(first)
            distances=nx.single_source_dijkstra_path_length(graph,first,weight='length')
            mandatory.add(max(component,key=lambda n:(distances[n],n)))
    for n in graph:
        if n not in mandatory:
            neighbors=list(graph[n])
            # Source carrier fragments often put a turn at an edge endpoint.
            def near(neighbor):
                g=graph[n][neighbor]['geometry'];xy=list(g.coords)
                if key(xy[-1])==n:xy.reverse()
                return xy[1]
            a,c=map(near,neighbors);b=coordinates[n]
            u=(b[0]-a[0],b[1]-a[1]);v=(c[0]-b[0],c[1]-b[1]);lu=math.hypot(*u);lv=math.hypot(*v)
            if min(lu,lv)>=.2 and math.degrees(math.acos(max(-1,min(1,(u[0]*v[0]+u[1]*v[1])/(lu*lv)))))>=turn_degrees:
                mandatory.add(n);special.setdefault(n,set()).add('SHARP_TURN')
    points={};links=[];visited=set();tree=STRtree(source)
    def point_id(n,reason):
        ident='technical:'+format(n[0],'.6f')+','+format(n[1],'.6f')
        kind='IMMEUBLE' if n in building else 'CHAMBRE'
        if ident not in points:points[ident]=dict(geometry=Point(coordinates.get(n,n)),type=kind,
            reasons=sorted(special.get(n,set())|{reason}),unit_cost=building_entry_each if kind=='IMMEUBLE' else chamber_each,
            status='EN PROJET',installation_confirmed=False)
        return ident
    for start in sorted(mandatory):
        for neighbor in sorted(graph[start]):
            if frozenset((start,neighbor)) in visited:continue
            nodes=[start,neighbor];xy=[]
            while True:
                a,b=nodes[-2:];visited.add(frozenset((a,b)));g=graph[a][b]['geometry'];part=list(g.coords)
                if key(part[0])!=a:part.reverse()
                xy.extend(part if not xy else part[1:])
                if b in mandatory:break
                following=next(n for n in graph[b] if n!=a);nodes.append(following)
            line=LineString(xy);count=max(1,math.ceil((line.length-1e-7)/max_span_m))
            for i in range(count):
                g=substring(line,line.length*i/count,line.length*(i+1)/count);a,b=key(g.coords[0]),key(g.coords[-1])
                coordinates.setdefault(a,g.coords[0]);coordinates.setdefault(b,g.coords[-1])
                left=point_id(a,'PULLING_SPAN' if i else 'CIVIL_ACCESS');right=point_id(b,'PULLING_SPAN' if i<count-1 else 'CIVIL_ACCESS')
                parents=[] if _quantities_only else [keys[int(j)] for j in tree.query(g.buffer(1e-7))
                         if g.intersection(source[int(j)].buffer(1e-7,cap_style=2)).length>1e-6]
                if not parents and not _quantities_only:raise ValueError('PTECH_LINK_LINEAGE:'+g.wkt)
                links.append(dict(link_id='civil-link:'+str(len(links)+1),from_id=left,to_id=right,
                    geometry=g,source_carriers=sorted(parents),length_m=g.length))
    points,links,numerical=consolidate_numerical_points(points,links)
    counts=dict(Counter(p['type'] for p in points.values()));civil=network.length
    if abs(sum(x['length_m'] for x in links)-civil)>1e-4:raise ValueError('PTECH_CIVIL_COVERAGE')
    return dict(status='QUANTITY_ONLY' if _quantities_only else 'PASS',points=points,links=links,counts=counts,civil_m=civil,numerical_consolidation=numerical,
        cost=dict(civil_base=civil_per_m*civil,technical_points=sum(x['unit_cost'] for x in points.values()),
                  chamber_amortization=0.,currency='MAD_HT_RESEARCH_ESTIMATE'),
        policy=dict(max_span_m=max_span_m,turn_degrees=turn_degrees,chamber_each=chamber_each,
            building_entry_each=building_entry_each,civil_per_m=civil_per_m,authority='DECLARED_COMPETITION_ASSUMPTIONS'),
        optical_splices_created=False,construction_grade=False)
