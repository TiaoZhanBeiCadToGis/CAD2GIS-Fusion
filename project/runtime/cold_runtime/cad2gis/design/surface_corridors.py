"""Surface-bound research carriers, with explicit road and building passages.

Only free-space candidates are geometrically noded together. Crossing/passages
are added afterwards and connect at their endpoints only. No pavement position,
building entry or permission is upgraded into a surveyed engineering fact.
"""
from itertools import combinations, pairwise
from collections import Counter
import math
import time
import networkx as nx
from shapely.geometry import Point, LineString, Polygon, mapping, shape
from shapely.geometry import box
from shapely.strtree import STRtree
from shapely.ops import unary_union, nearest_points, substring
from cad2gis.scene.models import fingerprint
from .access_catalog import integrate_routes, _lines, _hits
from .obstacle_access import propose_access


def _parts(g):
    if g.is_empty:return []
    return list(g.geoms) if hasattr(g,'geoms') else [g]


def _samples(line,spacing=15.):
    return [line.interpolate(i*line.length/max(1,math.ceil(line.length/spacing)))
            for i in range(max(1,math.ceil(line.length/spacing))+1)]


def _axis_uncovered_length(axis,network_lines,spatial=None):
    """Measure full line support without unstable micro-buffers of dense meshes.

    Exact noded line coverage is strongest. A local analytic interval check also
    admits the existing 1e-6m node tolerance; crossing contacts do not count as
    length and actual gaps remain missing. No corridor geometry is widened.
    """
    if not network_lines:return axis.length
    if spatial is None:spatial=STRtree(network_lines)
    x0,y0,x1,y1=axis.bounds
    nearby=sorted(spatial.query(box(x0-1e-5,y0-1e-5,x1+1e-5,y1+1e-5)))
    if not nearby:return axis.length
    close=[network_lines[int(i)] for i in nearby]
    exact_missing=axis.difference(unary_union(close)).length
    if exact_missing<1e-5:return exact_missing
    missing=0.;eps=1e-6
    for a,b in pairwise(axis.coords):
        dx,dy=b[0]-a[0],b[1]-a[1];length=math.hypot(dx,dy)
        if length<1e-12:continue
        ux,uy=dx/length,dy/length;intervals=[]
        for line in close:
            for c,d in pairwise(line.coords):
                cx,cy=c[0]-a[0],c[1]-a[1];ex,ey=d[0]-a[0],d[1]-a[1]
                if abs(cx*uy-cy*ux)>eps or abs(ex*uy-ey*ux)>eps:continue
                lo,hi=sorted([cx*ux+cy*uy,ex*ux+ey*uy]);lo=max(0.,lo);hi=min(length,hi)
                if hi>lo:intervals.append((lo,hi))
        covered=0.;start=end=None
        for lo,hi in sorted(intervals):
            if end is None:start,end=lo,hi
            elif lo<=end+eps:end=max(end,hi)
            else:covered+=end-start;start,end=lo,hi
        if end is not None:covered+=end-start
        missing+=max(0.,length-covered)
    return min(exact_missing,missing)


def build_surface_graph(*, roads, roofs, area, terminals, root, civil_per_m,
        clearance_m, road_widths, verge_m, max_access_m, max_link_m,
        crossing_spacing_m, crossing_penalty_m, deadline_at=None, access_alternatives=2,
        road_review_area=None, road_surface=None, coarse_passage_m=20., coarse_passage_count=0,
        uncertain_areas=(),allow_unconfirmed_building_transit=True,interior_spines=False,ground_areas=(),
        reviewed_corridor_axes=(),require_reviewed_corridors_connected=False):
    hard_roofs=list(roofs);uncertain_areas=list(uncertain_areas);roofs=[*hard_roofs,*uncertain_areas]
    for v in [civil_per_m,clearance_m,verge_m,max_access_m,max_link_m,crossing_spacing_m,*road_widths.values()]:
        if type(v) not in (int,float) or not math.isfinite(v) or v<=0:
            raise ValueError('SURFACE_POSITIVE_FINITE_POLICY')
    if type(crossing_penalty_m) not in (int,float) or not math.isfinite(crossing_penalty_m) or crossing_penalty_m<0:
        raise ValueError('SURFACE_NONNEGATIVE_CROSSING_PROXY')
    if type(access_alternatives) is not int or not 1<=access_alternatives<=8:raise ValueError('SURFACE_ENTRY_ALTERNATIVES')
    if type(coarse_passage_count) is not int or not 0<=coarse_passage_count<=8:raise ValueError('SURFACE_COARSE_PASSAGE_COUNT')
    if type(allow_unconfirmed_building_transit) is not bool:raise ValueError('SURFACE_BUILDING_TRANSIT_POLICY')
    if type(interior_spines) is not bool:raise ValueError('SURFACE_INTERIOR_SPINES_POLICY')
    if type(require_reviewed_corridors_connected) is not bool:raise ValueError('SURFACE_CORRIDOR_CONNECTIVITY_POLICY')
    reviewed_corridor_axes=list(reviewed_corridor_axes)
    if require_reviewed_corridors_connected and not reviewed_corridor_axes:raise ValueError('SURFACE_CORRIDOR_AXES_REQUIRED')
    if type(coarse_passage_m) not in (int,float) or not math.isfinite(coarse_passage_m) or not 0<coarse_passage_m<=20:raise ValueError('SURFACE_COARSE_PASSAGE_LIMIT')
    def tick():
        if deadline_at is not None and time.monotonic()>=deadline_at:raise TimeoutError('SURFACE_DEADLINE')
    valid=[];excluded=[]
    for r in roads:
        if (str(r.get('access','')).lower() in {'private','no'} or
            str(r.get('bridge','no')).lower() not in {'no','false','0'} or
            str(r.get('tunnel','no')).lower() not in {'no','false','0'} or
            str(r.get('layer','0')) not in {'0','0.0',''}):
            excluded.append(r['geometry'].buffer(road_widths.get(r['highway'],8.)/2,cap_style=2,join_style=2))
            continue
        line=r['geometry'].intersection(area)
        for part in _lines(line):
            if part.length>1e-6:valid.append(dict(r,geometry=part))
    pavement=unary_union([r['geometry'].buffer(road_widths.get(r['highway'],8.)/2,
        cap_style=2,join_style=2) for r in valid]).intersection(area)
    if (road_review_area is None)!=(road_surface is None):raise ValueError('SURFACE_ROAD_INTERPRETATION_PAIR')
    if road_surface is not None:
        if (road_review_area.geom_type not in {'Polygon','MultiPolygon'} or road_surface.geom_type not in {'Polygon','MultiPolygon'} or
            road_review_area.is_empty or road_surface.is_empty or not road_review_area.is_valid or not road_surface.is_valid or
            not area.covers(road_review_area) or not road_review_area.covers(road_surface)):
            raise ValueError('SURFACE_ROAD_INTERPRETATION_BINDING')
        # Unreviewed roads keep their original uncertainty; independent imagery
        # only changes the explicitly declared interpretation coverage.
        pavement=pavement.difference(road_review_area).union(road_surface).intersection(area)
    excluded_union=unary_union(excluded).intersection(area)
    blocked=unary_union([poly.buffer(clearance_m,join_style=2) for poly in roofs]+[excluded_union])
    free=area.difference(unary_union([pavement,blocked]))
    # This geometry is immutable during graph construction. Buffer it once:
    # the same tolerance is checked for thousands of boundary link candidates.
    free_expanded=free.buffer(1e-6)
    side=pavement.buffer(verge_m,join_style=2).boundary.intersection(area)
    # Roof perimeter rings include internal courtyards where independent
    # interpretation supplied a hole; a missing hole is never guessed here.
    boundaries=[*_lines(side)]
    for roof in roofs:
        boundaries.extend(_lines(roof.buffer(clearance_m+0.05,join_style=2).boundary.intersection(area)))
    boundaries=[v for line in boundaries for v in _lines(line.difference(pavement).difference(blocked)) if v.length>1.]
    candidates=list(boundaries);adaptive_crossings=[]
    def clear(line):
        return free_expanded.covers(line) and line.length>1e-6
    axis_ids=set()
    for row in reviewed_corridor_axes:
        tick()
        if set(row)!={'id','geometry'} or not isinstance(row['id'],str) or row['id'] in axis_ids:
            raise ValueError('SURFACE_CORRIDOR_AXIS_ID')
        axis_ids.add(row['id']);axis=row['geometry']
        if axis.geom_type!='LineString' or not axis.is_valid or not axis.is_simple or not clear(axis):
            raise ValueError('SURFACE_CORRIDOR_AXIS_BLOCKED:'+row['id'])
        # A source-bound bent passage is an actual candidate path, not merely
        # a polygon whose bounding-box spine might omit an elbow. Connections
        # remain within free ground and are noded with all public boundaries.
        candidates.append(axis)
        for endpoint in [Point(axis.coords[0]),Point(axis.coords[-1])]:
            links=[]
            for boundary in sorted(boundaries,key=lambda g:g.distance(endpoint)):
                tick()
                if boundary.distance(endpoint)>max_link_m:break
                target=nearest_points(endpoint,boundary)[1]
                link=LineString([endpoint,target])
                if clear(link) and not any(target.distance(p)<1. for p in links):
                    candidates.append(link);links.append(target)
                    if len(links)>=3:break
    # Concave facade outlines are obstacles, not mandatory routes. Hull chords
    # offer straight ground corridors across exterior recesses, when clear.
    for roof in roofs:
        hull=roof.buffer(clearance_m+.05,join_style=2).convex_hull.boundary
        for a,b in pairwise(hull.coords):
            g=LineString([a,b])
            if clear(g):candidates.append(g)
    # Sparse links between nearby same-surface boundaries, independent of any
    # manual cable or historical smart network. No free segment crosses a road.
    samples=[_samples(v,20.) for v in boundaries]
    for i,j in combinations(range(len(boundaries)),2):
        tick()
        if boundaries[i].distance(boundaries[j])>max_link_m:continue
        a,b=nearest_points(boundaries[i],boundaries[j]);opts=[(a,b)]
        for point in samples[i]:opts.append((point,nearest_points(point,boundaries[j])[1]))
        for point in samples[j]:opts.append((nearest_points(point,boundaries[i])[1],point))
        accepted=[];crossed=[]
        for a,b in sorted(opts,key=lambda ab:ab[0].distance(ab[1])):
            line=LineString([a,b])
            if line.length>max_link_m:continue
            if not clear(line):
                if (len(crossed)<2 and area.covers(line) and line.intersection(blocked).length<1e-7 and
                    len(_lines(line.intersection(pavement)))==1 and line.intersection(pavement).length>1. and
                    not any(a.distance(x)<10. and b.distance(y)<10. for x,y in crossed)):
                    crossed.append((a,b));adaptive_crossings.append(line)
                continue
            if any(a.distance(x)<10. and b.distance(y)<10. for x,y in accepted):continue
            accepted.append((a,b));candidates.append(line)
            if len(accepted)>=2:break
    interior=None
    if interior_spines:
        from .interior_corridors import propose_interior_spines
        interior=propose_interior_spines(free=free,boundaries=boundaries,regions=ground_areas,
            protected_points=terminals.values(),max_link_m=max_link_m,deadline_at=deadline_at)
        candidates.extend(interior['lines'])
    p=dict(nodes=['root'],root='root',branches=[],demands={},facilities={},assignments=[],arcs=[],carriers=[])
    p,points,geometries,_=integrate_routes(p,{'root':root},{},{},candidates,civil_per_m=civil_per_m,fast_nodes=True)
    # The supplied root may be in the interior of an existing long carrier.
    # Cut that carrier exactly at the root instead of inventing an approach.
    p,points,geometries,_=integrate_routes(p,points,geometries,{'root':root},[],civil_per_m=civil_per_m,fast_nodes=True)
    aliases={n for n,v in points.items() if n!='root' and v.distance(root)<1e-6}
    for c in p['carriers']:
        for end in ['from_node','to_node']:
            if c[end] in aliases:c[end]='root'
    for c in p['carriers']:c.update(surface_kind='FREE_GROUND',permission_confirmed=False)
    # Building entries may pass through their own roof only, never pavement.
    # A finite local obstacle set avoids a quadratic global visibility graph.
    entry_routes=[];evidence={};unrouted=[]
    for key,target in sorted(terminals.items()):
        tick()
        nearby=sorted(geometries,key=lambda k:(geometries[k].distance(target),k))[:32]
        local_roofs=[x for x in roofs if x.distance(target)<=max_access_m]
        road_parts=[x for x in _parts(unary_union([pavement,excluded_union])) if x.distance(target)<=max_access_m]
        own=[i for i,r in enumerate(local_roofs) if r.covers(target)]
        no_entry=unary_union([r.buffer(clearance_m,join_style=2) for i,r in enumerate(local_roofs) if i not in own]+road_parts)
        routes=[];options=[]
        # Nearby visible entries are exact geometric checks, not a shortcut
        # through obstacles. Only ambiguous entries need visibility expansion.
        for sid in nearby:
            source=geometries[sid]
            for point in [nearest_points(target,source)[1],Point(source.coords[0]),Point(source.coords[-1])]:
                g=LineString([point,target])
                if (g.length<1e-6 or g.length>max_access_m or not area.covers(g) or
                    g.intersection(no_entry).length>1e-7 or
                    any(g.intersection(local_roofs[i]).length>20. for i in own) or
                    any(other!=key and g.distance(pt)<1e-7 for other,pt in terminals.items())):continue
                if any(point.distance(Point(r['geometry'].coords[0]))<2. for r in options):continue
                options.append(dict(geometry=g,length_m=g.length,source_ids=[sid],
                    target_footprint_indices=own,target_ownership='PUBLIC_INTERPRETED_ROOF_UNCONFIRMED',
                    mode='SURFACE_VISIBLE_LOCAL_ENTRY',installation_and_entry_confirmed=False,permission_confirmed=False))
        # Preserve different entrance sides so joint costing can choose a
        # slightly longer lead into an already shared trench across the block.
        sectors=set()
        for r in sorted(options,key=lambda r:(r['length_m'],r['source_ids'])):
            pt=Point(r['geometry'].coords[0]);sector=int((math.atan2(pt.y-target.y,pt.x-target.x)+math.pi)/(math.pi/2))%4
            if sector in sectors:continue
            sectors.add(sector);routes.append(r)
            if len(routes)>=access_alternatives:break
        if not routes:
            local_area=target.buffer(min(max_access_m,60.))
            local_roofs=[x for x in local_roofs if x.intersects(local_area)]
            road_parts=[part for x in road_parts for part in _parts(x.intersection(local_area))]
            result=propose_access({key:target},{k:geometries[k] for k in nearby},local_roofs+road_parts,
                max_route_m=max_access_m,clearance_m=clearance_m,count=access_alternatives,
                non_exemptible=range(len(local_roofs),len(local_roofs)+len(road_parts)),max_own_transit_m=20.)
            routes=[r for r in result['routes'][key] if area.buffer(1e-6).covers(r['geometry'])]
        entry_routes.extend((r['geometry'],key) for r in routes)
        evidence[key]=dict(installation_confirmed=False,alternatives=[{k:v for k,v in r.items() if k!='geometry'} for r in routes])
        if not routes:unrouted.append(key)
    # An entry is a whole private edge. Noding intersecting entry alternatives
    # would make fragments inside a roof look like public transit segments.
    points.update(terminals)
    entry_owners={fingerprint(mapping(g)):key for g,key in entry_routes}
    typed=[(g,'BUILDING_ENTRY',None,0.) for g,key in entry_routes]
    typed.extend((g,'ROAD_CROSSING','ROAD_CROSSING_RESTORATION_AND_PERMISSION',crossing_penalty_m*civil_per_m) for g in adaptive_crossings)
    # Explicit normal crossings, away from junction interiors where possible.
    for row in valid:
        line=row['geometry'];count=max(1,math.ceil(line.length/crossing_spacing_m))
        for i in range(count):
            tick();s=(i+.5)*line.length/count;mid=line.interpolate(s)
            a=line.interpolate(max(0,s-.5));b=line.interpolate(min(line.length,s+.5))
            dx,dy=b.x-a.x,b.y-a.y;norm=math.hypot(dx,dy)
            if norm<1e-8:continue
            reach=road_widths.get(row['highway'],8.)+verge_m+4
            normal=LineString([(mid.x-dy/norm*reach,mid.y+dx/norm*reach),(mid.x+dy/norm*reach,mid.y-dx/norm*reach)])
            hits=sorted(_hits(normal.intersection(side)),key=normal.project)
            left=[h for h in hits if normal.project(h)<reach-1e-5]
            right=[h for h in hits if normal.project(h)>reach+1e-5]
            if not left or not right:continue
            g=LineString([left[-1],right[0]])
            if (not area.covers(g) or g.intersection(blocked).length>1e-6 or
                len(_lines(g.intersection(pavement)))!=1 or g.length>reach*1.8):continue
            typed.append((g,'ROAD_CROSSING','ROAD_CROSSING_RESTORATION_AND_PERMISSION',crossing_penalty_m*civil_per_m))
    # Enclosed courtyards need explicit candidate passages, not an assertion
    # that the observed open ground is already connected through a building.
    diagnostics=[]
    for roof_index,roof in enumerate(hard_roofs if allow_unconfirmed_building_transit else []):
        for courtyard_index,ring in enumerate(roof.interiors):
            courtyard=Polygon(ring)
            inner=courtyard.buffer(-clearance_m-.05).boundary
            if inner.is_empty or inner.length<1e-6:
                diagnostics.append(dict(code='COURTYARD_CLEARANCE_LEAVES_NO_ROUTE',roof_index=roof_index,courtyard_index=courtyard_index))
                continue
            outer=roof.buffer(clearance_m+.05,join_style=2).exterior
            options=[]
            for a in _samples(inner,20.):
                b=nearest_points(a,outer)[1];g=LineString([a,b])
                if (g.length<=20 and area.covers(g) and g.intersection(pavement).length<1e-6 and g.intersection(excluded_union).length<1e-6 and
                    not any(g.intersection(other).length>1e-6 for other in roofs if other is not roof)):
                    options.append(g)
            chosen=[]
            for g in sorted(options,key=lambda g:g.length):
                if any(Point(g.coords[0]).distance(Point(v.coords[0]))<20 for v in chosen):continue
                chosen.append(g);typed.append((g,'BUILDING_PASSAGE','BUILDING_PASSAGE_PERMISSION_AND_WORKS',crossing_penalty_m*civil_per_m))
                if len(chosen)>=4:break
    # Coarse public outlines are not surveyed prohibitions. Optional bounded
    # building/facade access hypotheses are explicit pending carriers, never
    # free-ground edges or silent permission to trench through a building.
    if coarse_passage_count and allow_unconfirmed_building_transit:
        for roof in hard_roofs:
            tick();ring=roof.buffer(clearance_m+.05,join_style=2).exterior
            sampled=_samples(ring,max(10.,ring.length/80.));options=[]
            for a,b in combinations(sampled,2):
                g=LineString([a,b])
                if not 1.<g.length<=coarse_passage_m or not area.covers(g):continue
                if g.intersection(roof).length<1. or g.intersection(pavement).length>1e-6 or g.intersection(excluded_union).length>1e-6:continue
                if any(g.intersection(other).length>1e-6 for other in roofs if other is not roof):continue
                along=abs(ring.project(a)-ring.project(b));benefit=min(along,ring.length-along)-g.length
                options.append((benefit,g))
            chosen=[]
            for _,g in sorted(options,key=lambda x:(-x[0],x[1].length)):
                if any(Point(g.coords[0]).distance(Point(v.coords[0]))<10. and Point(g.coords[-1]).distance(Point(v.coords[-1]))<10. for v in chosen):continue
                chosen.append(g);typed.append((g,'BUILDING_PASSAGE','BUILDING_PASSAGE_PERMISSION_AND_WORKS',crossing_penalty_m*civil_per_m))
                if len(chosen)>=coarse_passage_count:break
    # Preserve the supplied root coordinate. If the assumed road band covers
    # it, the short approach is an explicit pending event, never a silent snap.
    if geometries and not any('root' in {c['from_node'],c['to_node']} for c in p['carriers']):
        options=sorted(geometries.values(),key=lambda g:g.distance(root))
        for source in options[:20]:
            end=nearest_points(root,source)[1];g=LineString([root,end])
            if g.length<1e-6:continue
            if g.length>30 or not area.covers(g):continue
            if g.intersection(excluded_union).length>1e-6:continue
            if any(g.intersection(x).length>1e-6 for x in roofs if not x.covers(root)):continue
            typed.append((g,'ROOT_BOUNDARY_APPROACH','ROOT_APPROACH_POSITION_AND_WORKS',0.));break
    # Uncertain envelopes remain excluded from FREE_GROUND. Review links expose
    # that uncertainty explicitly, without pretending the envelope is a roof.
    for index,envelope in enumerate(uncertain_areas if allow_unconfirmed_building_transit else []):
        other=unary_union([*hard_roofs,*uncertain_areas[:index],*uncertain_areas[index+1:]])
        boundary=envelope.buffer(clearance_m+.05,join_style=2).exterior
        samples=_samples(boundary,max(8.,boundary.length/48.));proposals=[]
        for a,b in combinations(samples,2):
            tick();g=LineString([a,b])
            if not 1.<g.length<=max_link_m or not area.covers(g):continue
            if g.intersection(envelope).length<1e-5:continue
            if any(g.intersection(v).length>1e-6 for v in [other,pavement,excluded_union]):continue
            detour=abs(boundary.project(a)-boundary.project(b));detour=min(detour,boundary.length-detour)
            proposals.append((detour-g.length,g.wkb_hex,g))
        chosen=[]
        for _,_,g in sorted(proposals,key=lambda r:(-r[0],r[1])):
            if any(g.centroid.distance(q.centroid)<5. for q in chosen):continue
            chosen.append(g);typed.append((g,'UNCERTAIN_GROUND','GROUND_CLASSIFICATION_AND_PERMISSION',crossing_penalty_m*civil_per_m))
            if len(chosen)>=8:break
    # Split existing free carriers at explicit endpoints only. Intersecting
    # crossing interiors never create a new physical or optical connection.
    # Reconcile a root already on a free carrier, including the zero-distance
    # case where no approach edge is needed.
    aliases={n for n,v in points.items() if n!='root' and v.distance(root)<1e-6}
    for c in p['carriers']:
        for end in ['from_node','to_node']:
            if c[end] in aliases:c[end]='root'
    staged=[];all_ends={}
    for line,kind,item,penalty in typed:
        tick();ends=[]
        for endpoint,xy in enumerate([line.coords[0],line.coords[-1]]):
            point=Point(xy);matches=[n for n,v in points.items() if v.distance(point)<1e-6]
            if kind=='BUILDING_ENTRY' and endpoint==1:n=entry_owners[fingerprint(mapping(line))]
            else:n=('root' if 'root' in matches else min(matches)) if matches else 'surface:'+fingerprint([round(point.x,7),round(point.y,7)])[:24]
            ends.append(n)
        new={n:Point(xy) for n,xy in zip(ends,[line.coords[0],line.coords[-1]])}
        all_ends.update(new);staged.append((line,kind,item,penalty,ends))
    if all_ends:
        p,points,geometries,_=integrate_routes(p,points,geometries,all_ends,[],civil_per_m=civil_per_m,fast_nodes=True)
    typed_seen=set()
    for line,kind,item,penalty,ends in staged:
        xy=tuple((round(x,7),round(y,7)) for x,y in line.coords)
        sig=(kind,min(xy,tuple(reversed(xy))),ends[1] if kind=='BUILDING_ENTRY' else None)
        if sig in typed_seen:continue
        typed_seen.add(sig)
        key='surface-'+kind.lower()+':'+fingerprint([ends,mapping(line)])[:24]
        row=dict(carrier_id=key,from_node=ends[0],to_node=ends[1],length_m=line.length,
            fixed_cost=line.length*civil_per_m+penalty,capacity=100000,surface_kind=kind,
            permission_confirmed=False,unpriced_item=item,research_penalty=penalty,
            route_weight_m=line.length+penalty/civil_per_m)
        if kind=='BUILDING_ENTRY':row['private_building_nodes']=[ends[1]]
        p['carriers'].append(row)
        geometries[key]=line
    points.update(terminals)
    if reviewed_corridor_axes:
        public=nx.Graph();public.add_node('root')
        outdoor=[c for c in p['carriers'] if not c.get('private_building_nodes')
            and c['surface_kind'] not in {'BUILDING_PASSAGE','UNCERTAIN_GROUND'}]
        public.add_edges_from((c['from_node'],c['to_node']) for c in outdoor)
        connected=nx.node_connected_component(public,'root')
        rooted_lines=[geometries[c['carrier_id']] for c in outdoor if c['from_node'] in connected]
        rooted_tree=STRtree(rooted_lines)
        axis_checks={}
        for r in reviewed_corridor_axes:
            missing=_axis_uncovered_length(r['geometry'],rooted_lines,rooted_tree)
            axis_checks[r['id']]=dict(root_connected=missing<1e-5,uncovered_m=missing,
                axis_length_m=r['geometry'].length,axis_free_ground=True,
                position_and_width_confirmed=False,permission_confirmed=False)
        failed=[key for key,v in axis_checks.items() if not v['root_connected']]
        if require_reviewed_corridors_connected and failed:
            raise ValueError('SURFACE_CORRIDOR_NOT_ROOT_CONNECTED:'+str(dict(
                failed={key:axis_checks[key]['uncovered_m'] for key in failed},
                rooted_nodes=len(connected),public_nodes=public.number_of_nodes())))
    result=dict(carriers=p['carriers'],points=points,geometries=geometries,
        access_evidence=evidence,unrouted=unrouted,pavement=pavement,roofs=roofs,
        area=area,excluded=excluded_union,diagnostics=diagnostics,construction_grade=False)
    if reviewed_corridor_axes:result['reviewed_corridor_axes']=axis_checks
    if interior is not None:
        result['interior_corridors']=dict(method=interior['method'],region_count=interior['region_count'],
            spine_count=len(interior['spines']),spines=[mapping(g) for g in interior['spines']],
            permission_confirmed=False,construction_grade=False)
    return result


def from_surface_input(value,rules,prices,project,terminals,root,*,deadline_at=None):
    policy=rules['surface']
    required={'road_widths','verge_m','max_link_m','crossing_spacing_m','crossing_penalty_m'}
    if not required<=set(policy) or set(policy)-required-{'coarse_passage_m','coarse_passage_count','allow_unconfirmed_building_transit','interior_spines','require_reviewed_corridors_connected'} or not isinstance(policy['road_widths'],dict):
        raise ValueError('SURFACE_POLICY_ALLOWLIST')
    replaced={key for r in value.surfaces for key in r['replaces_context_ids']}
    roofs=[project(r['geometry']) for r in value.context if r['role']=='buildings' and r['id'] not in replaced]
    roofs += [project(r['geometry']) for r in value.surfaces if r['kind']=='ROOF']
    uncertain=[part for r in value.surfaces if r['kind']=='UNCERTAIN_AREA' for part in _parts(project(r['geometry']))]
    area=unary_union([project(r['geometry']) for r in value.surfaces if r['kind']=='REVIEW_AREA'])
    roofs=[part for roof in roofs if roof.intersects(area) for part in _parts(roof)]
    roads=[dict(id=r['id'],geometry=project(r['geometry']),**r['properties']) for r in value.context if r['role']=='roads']
    road_review=[project(r['geometry']) for r in value.surfaces if r['kind']=='ROAD_REVIEW_AREA']
    road_shapes=[project(r['geometry']) for r in value.surfaces if r['kind']=='ROAD_CANDIDATE']
    image_roads=dict(road_review_area=unary_union(road_review),road_surface=unary_union(road_shapes)) if road_shapes else {}
    result=build_surface_graph(roads=roads,roofs=roofs,area=area,terminals=terminals,root=root,
        civil_per_m=prices['civil_per_m'],clearance_m=rules['clearance_m'],
        max_access_m=rules['max_access_m'],deadline_at=deadline_at,access_alternatives=rules['access_alternatives'],
        uncertain_areas=uncertain,ground_areas=[project(r['geometry']) for r in value.surfaces if r['kind']=='GROUND_CANDIDATE'],
        reviewed_corridor_axes=[dict(id=r['id'],geometry=project(r['routing_axis'])) for r in value.surfaces if 'routing_axis' in r],
        **policy,**image_roads)
    result['access_evidence']['__surface__']=dict(
        pavement=mapping(result['pavement']),area=mapping(area),roofs=[mapping(r) for r in result['roofs']],
        excluded=mapping(result['excluded']),
        diagnostics=result['diagnostics'],
        policy=policy,widths_confirmed=False,permissions_confirmed=False,
        source='CURRENT_PUBLIC_FACTS_AND_INDEPENDENT_IMAGERY_INTERPRETATION',
        construction_grade=False)
    if image_roads:
        result['access_evidence']['__surface__'].update(road_interpretation_confirmed=False,
            road_interpretation_review_area=mapping(image_roads['road_review_area']),
            road_interpretation_surface=mapping(image_roads['road_surface']))
    if uncertain:result['access_evidence']['__surface__'].update(hard_roofs=[mapping(r) for r in roofs],uncertain_areas=[mapping(r) for r in uncertain])
    if 'interior_corridors' in result:result['access_evidence']['__surface__']['interior_corridors']=result['interior_corridors']
    if 'reviewed_corridor_axes' in result:result['access_evidence']['__surface__']['reviewed_corridor_axes']=result['reviewed_corridor_axes']
    reviewed=[r for r in value.surfaces if r['kind']=='GROUND_CANDIDATE' and r['evidence']=='HUMAN_REVIEWED_GROUND_HYPOTHESIS']
    if reviewed:
        result['access_evidence']['__surface__']['reviewed_outdoor_corridors']=[dict(id=r['id'],
            geometry=mapping(project(r['geometry'])),review_digest=r['review_digest'],
            position_and_width_confirmed=False,permission_confirmed=False) for r in reviewed]
    return result


def audit_surface_solution(catalog,check):
    """Recheck actual selected geometry and separate research scores from money."""
    if not isinstance(catalog,dict):catalog=catalog.to_record()
    meta=catalog['access_evidence']['__surface__'];area=shape(meta['area'])
    pavement=shape(meta['pavement']);roofs=[shape(r) for r in meta['roofs']]
    roof_union=unary_union(roofs);selected=check['budget']['selected_carriers']
    hard_union=unary_union([shape(r) for r in meta.get('hard_roofs',meta['roofs'])])
    uncertain_union=unary_union([shape(r) for r in meta.get('uncertain_areas',[])])
    excluded=shape(meta['excluded']) if 'excluded' in meta else Polygon()
    carriers={r['carrier_id']:r for r in catalog['problem']['carriers']}
    if len(set(selected))!=len(selected) or not set(selected)<=set(carriers):raise ValueError('SURFACE_SELECTION')
    kinds=Counter();unknown=Counter();penalty=0.;paved_m=0.
    for key in selected:
        c=carriers[key];g=shape(catalog['geometries'][key]);kind=c['surface_kind'];kinds[kind]+=1
        if meta.get('policy',{}).get('allow_unconfirmed_building_transit') is False and kind in {'BUILDING_PASSAGE','UNCERTAIN_GROUND'}:
            raise ValueError('SURFACE_UNCONFIRMED_BUILDING_TRANSIT')
        if not area.buffer(1e-5).covers(g):raise ValueError('SURFACE_OUTSIDE_REVIEW_AREA')
        if g.intersection(excluded.buffer(-1e-5)).length>1e-5:raise ValueError('SURFACE_EXCLUDED_RESOURCE')
        road_m=g.intersection(pavement.buffer(-1e-5)).length
        roof_m=g.intersection(roof_union.buffer(-1e-5)).length
        if kind=='FREE_GROUND' and (road_m>1e-5 or roof_m>1e-5):raise ValueError('SURFACE_FREE_CROSSES_BARRIER')
        if kind=='BUILDING_ENTRY':
            if road_m>1e-5:raise ValueError('SURFACE_ENTRY_CROSSES_ROAD')
            own=c.get('private_building_nodes',[])
            if not own:raise ValueError('SURFACE_ENTRY_NOT_PRIVATE')
            for roof in roofs:
                points=[shape(catalog['points'][n]) for n in own]
                if not any(roof.covers(pt) for pt in points) and g.intersection(roof.buffer(-1e-5)).length>1e-5:
                    raise ValueError('SURFACE_ENTRY_CROSSES_OTHER_ROOF')
            if roof_m>20.+1e-5:raise ValueError('SURFACE_ENTRY_TOO_DEEP')
        if kind=='ROAD_CROSSING' and (road_m<1e-6 or roof_m>1e-5):raise ValueError('SURFACE_INVALID_ROAD_CROSSING')
        if kind=='BUILDING_PASSAGE' and (roof_m<1e-6 or road_m>1e-5 or g.length>20.+1e-5):raise ValueError('SURFACE_INVALID_BUILDING_PASSAGE')
        if kind=='UNCERTAIN_GROUND' and (g.intersection(uncertain_union).length<1e-6
            or g.intersection(hard_union).length>1e-5 or road_m>1e-5):raise ValueError('SURFACE_INVALID_UNCERTAIN_GROUND')
        if kind not in {'FREE_GROUND','BUILDING_ENTRY','ROAD_CROSSING','BUILDING_PASSAGE','ROOT_BOUNDARY_APPROACH','UNCERTAIN_GROUND'}:
            raise ValueError('SURFACE_UNKNOWN_KIND')
        if kind in {'ROAD_CROSSING','BUILDING_PASSAGE','ROOT_BOUNDARY_APPROACH','UNCERTAIN_GROUND'}:
            unknown[c['unpriced_item']]+=1
        penalty+=c.get('research_penalty',0.);paved_m+=road_m
    result=dict(status='PASS',road_crossings=kinds['ROAD_CROSSING'],
        building_passages=kinds['BUILDING_PASSAGE'],selected_carrier_types=dict(kinds),
        paved_crossing_or_approach_m=paved_m,research_penalty=penalty,
        search_objective=check['budget']['total_cost'],known_subtotal=check['budget']['total_cost']-penalty,
        unpriced_items=dict(unknown),complete_quotation=False,construction_grade=False,
        surface_widths_and_permission_confirmed=False)
    if meta.get('reviewed_outdoor_corridors'):
        reviewed=unary_union([shape(r['geometry']) for r in meta['reviewed_outdoor_corridors']])
        result['reviewed_outdoor_ground_selected_union_m']=unary_union(
            [shape(catalog['geometries'][k]) for k in selected]).intersection(reviewed).length
        result['reviewed_ground_position_and_width_confirmed']=False
    return result
