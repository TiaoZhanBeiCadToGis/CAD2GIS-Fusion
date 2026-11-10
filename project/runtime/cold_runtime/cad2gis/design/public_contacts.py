"""Explicit proposed public crossing/ground contacts; never optical splices."""
from copy import deepcopy
from collections import defaultdict
from itertools import pairwise
from math import floor
import networkx as nx
from shapely.geometry import Point,LineString
from shapely.ops import substring
from shapely.strtree import STRtree
from cad2gis.scene.models import fingerprint


def node_public_contacts(catalog,free):
    from .construction_costs import _record
    p=catalog.problem;old={r['carrier_id']:r for r in p['carriers']}
    # Survey lines are not guaranteed to follow their logical endpoint order.
    for key,row in old.items():
        g=catalog.geometries[key]
        if Point(g.coords[0]).distance(catalog.points[row['from_node']])>1e-6:
            if Point(g.coords[-1]).distance(catalog.points[row['from_node']])>1e-6:raise ValueError('PUBLIC_CONTACT_GEOMETRY_ENDPOINT')
            catalog.geometries[key]=LineString(list(g.coords)[::-1])
    grounds=[r for r in p['carriers'] if r.get('surface_kind')=='FREE_GROUND' and not r.get('private_building_nodes')]
    crosses=[r for r in p['carriers'] if r.get('surface_kind')=='ROAD_CROSSING' and not r.get('private_building_nodes')]
    tree=STRtree([catalog.geometries[r['carrier_id']] for r in grounds]);cuts=defaultdict(dict);junctions={};events=[];allowed=free.buffer(1e-6);buckets=defaultdict(set)
    def cell(pt):return floor(pt.x/1e-6),floor(pt.y/1e-6)
    def hits(g):
        if g.is_empty:return []
        if g.geom_type=='Point':return [g]
        if g.geom_type=='MultiPoint':return list(g.geoms)
        return [] # Overlapping public classes remain unresolved.
    for crossing in sorted(crosses,key=lambda r:r['carrier_id']):
        g=catalog.geometries[crossing['carrier_id']]
        for index in sorted(tree.query(g)):
            ground=grounds[int(index)];h=catalog.geometries[ground['carrier_id']]
            for point in hits(g.intersection(h)):
                if not allowed.covers(point):continue
                ends=[]
                for row,line in [(crossing,g),(ground,h)]:
                    for node in ['from_node','to_node']:
                        if catalog.points[row[node]].distance(point)<1e-6:ends.append(row[node])
                if len(set(ends))>1:continue # Preserve separately identified coincident endpoints.
                a=g.project(point);b=h.project(point)
                if (min(a,g.length-a)<1e-6 and min(b,h.length-b)<1e-6):continue
                bx,by=cell(point)
                nearby=[n for dx in (-1,0,1) for dy in (-1,0,1) for n in buckets.get((bx+dx,by+dy),()) if junctions[n].distance(point)<1e-6]
                node=ends[0] if ends else min(nearby) if nearby else 'public-contact:'+fingerprint([round(point.x,7),round(point.y,7)])[:24]
                if not ends:
                    if node in junctions:buckets[cell(junctions[node])].discard(node)
                    junctions[node]=point;buckets[(bx,by)].add(node)
                cuts[crossing['carrier_id']][a]=node;cuts[ground['carrier_id']][b]=node
                events.append(dict(node=node,crossing=crossing['carrier_id'],ground=ground['carrier_id'],geometry=dict(type='Point',coordinates=[point.x,point.y]),
                    status='PROPOSED_PUBLIC_CONTACT_NOT_OPTICAL_SPLICE',permission_confirmed=False))
    if not events:return dict(new_junctions=0,contacts=[],expansion={k:[k] for k in old})
    rows=[];geoms={};expansion={};aliases={}
    for key,row in old.items():
        line=catalog.geometries[key]
        marks={0.:row['from_node'],line.length:row['to_node']};marks.update(cuts.get(key,{}));ordered=sorted(marks)
        if len(ordered)==2:rows.append(row);geoms[key]=line;expansion[key]=[key];continue
        if 'construction_prices' in p and any(v for v in p['construction_prices']['profiles'][row['construction_mode']]['fixed'].values() if v is not None):
            raise ValueError('PUBLIC_CONTACT_FIXED_EVENT_PRICE_NOT_SUPPORTED')
        sequence=[]
        for i,(lo,hi) in enumerate(pairwise(ordered)):
            if hi-lo<1e-6:continue
            g=substring(line,lo,hi);new=key+':public-contact:'+str(i);r=deepcopy(row)
            r.update(carrier_id=new,construction_base_id=new,from_node=marks[lo],to_node=marks[hi],length_m=g.length,public_contact_parent=key,permission_confirmed=False)
            if 'construction_prices' in p:
                record=_record(r,p['construction_prices'],r['construction_mode']);r['construction']=record
                r['fixed_cost']=record['known_subtotal']+record['proxy_subtotal']+r.get('research_penalty',0.)
                r['route_weight_m']=r['fixed_cost']/p['construction_prices']['reference_per_m']
            else:r['fixed_cost']=row['fixed_cost']*g.length/row['length_m']
            rows.append(r);geoms[new]=g;sequence.append(new)
        expansion[key]=sequence
    new_records={r['carrier_id']:r for r in rows};loop_erased=[]
    for a in [*p.get('arcs',[]),*p.get('assignments',[])]:
        current=a.get('from_node') or p['facilities'][a['facility']]['node'];keys=[]
        if current in p.get('facilities',{}):current=p['facilities'][current]['node']
        start=current;oldkeys=list(a['carriers']);oldlength=a.get('length_m',0.)
        for key in a['carriers']:
            r=old[key]
            if current==r['from_node']:keys.extend(expansion[key]);current=r['to_node']
            elif current==r['to_node']:keys.extend(reversed(expansion[key]));current=r['from_node']
            else:raise ValueError('PUBLIC_CONTACT_OLD_PATH')
        nodes=[start];simple=[];positions={start:0};cur=start
        for key in keys:
            r=new_records[key]
            nxt=r['to_node'] if cur==r['from_node'] else r['from_node'] if cur==r['to_node'] else None
            if nxt is None:raise ValueError('PUBLIC_CONTACT_EXPANDED_PATH:'+repr((a.get('arc_id'),cur,key,r['from_node'],r['to_node'])))
            if nxt in positions:
                at=positions[nxt]
                for n in nodes[at+1:]:positions.pop(n,None)
                nodes=nodes[:at+1];simple=simple[:at]
            else:simple.append(key);nodes.append(nxt);positions[nxt]=len(nodes)-1
            cur=nxt
        a['carriers']=simple;a['length_m']=sum(new_records[k]['length_m'] for k in simple)
        if len(simple)!=len(keys):loop_erased.append(dict(arc_id=a.get('arc_id'),old_carriers=oldkeys,old_m=oldlength,new_m=a['length_m']))
    p['carriers']=rows;catalog.geometries=geoms;catalog.points.update(junctions);p['nodes']=sorted(set(p['nodes'])|set(junctions))
    rooted=p.get('rooted_backbone')
    if rooted:
        # New public contacts may turn the old physical seed into a cycle.
        # Rebuild its metric-MST metadata, retaining optical candidates/decisions.
        from .rooted_optical import install_rooted_backbone
        branches=list(p['branches']);arcs=p['arcs']
        install_rooted_backbone(p,catalog.points,max_branches=min(256,max(1,len(branches))),allowed_sites=set(branches))
        p['branches']=branches;p['arcs']=arcs
    return dict(new_junctions=len(junctions),contacts=events,expansion=expansion,loop_erased_arcs=loop_erased)
