"""Public corridor alternatives with private true-entry leaves, not IMB anchors."""
from .design_metric_context import metric_crs
from copy import deepcopy
import heapq
import math

import networkx as nx
from pyproj import Transformer
from shapely.geometry import Point,LineString,mapping,shape
from shapely.ops import transform,unary_union


def private_connector(public_point,service_point,area,other_roofs):
    line=LineString([public_point.coords[0],service_point.coords[0]])
    if line.length<.001 or not area.buffer(.001).covers(line):return None
    if any(line.intersection(roof.buffer(-.001)).length>.001 for roof in other_roofs):return None
    return line


def owned_footprints(imb,source_points,roofs):
    """Resolve against saved geometries; inherited numeric indices can be stale."""
    direct=[i for i,r in enumerate(roofs) if r.covers(imb)]
    if len(direct)==1:return set(direct)
    if len(direct)>1:raise ValueError('OVERLAPPING_BUILDING_OWNERSHIP')
    near=[i for i,r in enumerate(roofs) if r.distance(imb)<=1.]
    if len(near)==1:return set(near)
    observed=[i for i,r in enumerate(roofs) if all(r.distance(p)<=.001 for p in source_points)]
    if len(observed)==1:return set(observed)
    # Public imagery masks are not survey boundaries. For a few source groups
    # outside the mask, require all source-associated points to agree on the
    # same distinctly closest roof within the declared 6m image review bound.
    votes=[]
    for p in [imb,*source_points]:
        distances=sorted((r.distance(p),i) for i,r in enumerate(roofs))
        if distances[0][0]>6. or len(distances)>1 and distances[1][0]-distances[0][0]<3.:break
        votes.append(distances[0][1])
    if len(votes)==len(source_points)+1 and len(set(votes))==1:return {votes[0]}
    raise ValueError('BUILDING_FOOTPRINT_OWNERSHIP_UNRESOLVED')


def prepare_public_graph(raw):
    g=nx.Graph();points={k:shape(v) for k,v in raw['points'].items()}
    for carrier in sorted(raw['problem']['carriers'],key=lambda r:r['carrier_id']):
        if carrier.get('private_building_nodes') or carrier['surface_kind'] in ['BUILDING_PASSAGE','UNCERTAIN_GROUND']:continue
        a,b=carrier['from_node'],carrier['to_node'];line=shape(raw['geometries'][carrier['carrier_id']])
        length=line.length
        if g.has_edge(a,b) and g[a][b]['length_m']<=length:continue
        g.add_edge(a,b,length_m=length,geometry=mapping(line),source_id=carrier['carrier_id'])
    for n in g:g.nodes[n]['geometry']=mapping(points[n])
    return g,points


def prepare_buildings(raw,original,audit,public,points,*,layout='SOURCE_SPLIT'):
    project=Transformer.from_crs(original['crs'],metric_crs(),always_xy=True).transform
    boxes={r['CODE']:r for r in original['layers']['BOITE']};cables={r['CODE']:r for r in original['layers']['CABLE']}
    info={r['code']:r for r in raw['demand_index'].values()};surface=raw['access_evidence']['__surface__']
    roofs=[shape(r) for r in surface['roofs']];hard=[shape(r) for r in surface['hard_roofs']];area=shape(surface['area'])
    buildings={};options={}
    for group in audit['buildings']:
        code=group['imb_code'];local=[cables[k] for k in group['riser_cables']]
        first=set(group['pbo_codes'])-{r['EXTREMITE'] for r in local}
        if len(first)!=1:raise ValueError('ACTUAL_ENTRY_AMBIGUOUS')
        order=[next(iter(first))]
        while len(order)<len(group['pbo_codes']):
            nexts=[r['EXTREMITE'] for r in local if r['ORIGINE']==order[-1]]
            if len(nexts)!=1:raise ValueError('ACTUAL_ENTRY_NONLINEAR_SOURCE')
            order.append(nexts[0])
        slots=[];risers=[]
        if layout=='SOURCE_SPLIT':
            for k in order:
                b=boxes[k];slots.append(dict(source_pbo_codes=[k],capacity=12 if b['NB_LOGEMEN']<=12 else 24,
                    units=int(b['NB_LOGEMEN']),geometry=mapping(transform(project,shape(b['geometry'])))))
            for a,b in zip(order,order[1:]):
                r=next(r for r in local if r['ORIGINE']==a and r['EXTREMITE']==b)
                risers.append(mapping(transform(project,shape(r['geometry']))))
        elif layout=='CAPACITY_RISER':
            total=group['demand'];firstunits=min(total,24)
            slots.append(dict(source_pbo_codes=order,capacity=24,units=firstunits,
                              geometry=mapping(transform(project,shape(boxes[order[0]]['geometry'])))))
            if total>24:
                where=transform(project,shape(boxes[order[-1]]['geometry']))
                slots.append(dict(source_pbo_codes=order,capacity=12,units=total-24,geometry=mapping(where)))
                risers.append(mapping(LineString([shape(slots[0]['geometry']).coords[0],where.coords[0]])))
        else:raise ValueError('BUILDING_LAYOUT')
        row=info[code];node=row['node'];access=raw['access_evidence'][node]
        inherited={idx for a in access['alternatives'] for idx in a.get('target_footprint_indices',[])}
        source_points=[transform(project,shape(boxes[k]['geometry'])) for k in order]
        owned=owned_footprints(shape(raw['points'][node]),source_points,roofs)
        owned_shape=unary_union([roofs[i] for i in owned]).buffer(.02)
        others=[h.difference(owned_shape) for h in hard if not owned_shape.covers(h)]
        target=shape(slots[0]['geometry'])
        candidates=set()
        for carrier in raw['problem']['carriers']:
            if node in carrier.get('private_building_nodes',[]):
                candidates.update(n for n in [carrier['from_node'],carrier['to_node']] if n in public)
        nearby=sorted((points[n].distance(target),n) for n in public if points[n].distance(target)<35.)
        candidates.update(n for _,n in nearby[:16]);accepted=[]
        for public_node in sorted(candidates):
            line=private_connector(points[public_node],target,area,others)
            if line is not None:
                accepted.append(dict(node=public_node,geometry=mapping(line),length_m=line.length,owned_roof_indices=sorted(owned)))
        if not accepted:raise ValueError('NO_SAFE_ACTUAL_ENTRY:'+code)
        options[code]=accepted
        buildings[code]=dict(entry_node='entry:'+code,slots=slots,riser_geometries=risers,
            layout_kind=layout,source_pbo_codes=order,units=group['demand'],ports=sum(r['capacity'] for r in slots),
            whole_building_riser_assumption=layout=='CAPACITY_RISER',owned_roof_indices=sorted(owned))
        buildings[code]['inherited_footprint_indices']=sorted(inherited)
        buildings[code]['footprint_index_rebound']=owned!=inherited
        buildings[code]['footprint_location_review']=not any(roofs[i].covers(shape(raw['points'][node])) for i in owned)
    return buildings,options


def build_shared_tree(public,root,options,*,guide='SPT',detour_limit=1.5,branch_activation_cost=False):
    predecessor,distance=nx.dijkstra_predecessor_and_distance(public,root,weight='length_m')
    def public_path(end):
        path=[end]
        while path[-1]!=root:path.append(sorted(predecessor[path[-1]])[0])
        return path[::-1]
    baseline={k:min(distance[r['node']]+r['length_m'] for r in opts if r['node'] in distance) for k,opts in options.items()}
    tree=nx.Graph();tree.add_node(root,**deepcopy(public.nodes[root]));used={root}
    sequence=sorted(options,key=lambda k:(baseline[k],k),reverse=guide.endswith('_FAR'))
    for building in sequence:
        opts=options[building]
        if guide=='SPT':
            choice=min(opts,key=lambda r:(distance.get(r['node'],math.inf)+r['length_m'],r['node']))
            route=public_path(choice['node'])
        else:
            cost_mode=guide.startswith('COST');old_weight=28. if cost_mode else 1.;new_weight=368. if cost_mode else 2.
            lengths=nx.single_source_dijkstra_path_length(tree,root,weight='length_m')
            def activation(n):
                if not (cost_mode and branch_activation_cost) or n==root or tree.degree(n)!=2:return 0.
                price=public.nodes[n].get('support_cost_mad',6000.)
                if type(price) not in (int,float) or not math.isfinite(price) or price<0:raise ValueError('SHARED_BRANCH_SUPPORT_PRICE')
                return price
            best={n:old_weight*lengths[n]+activation(n) for n in used};travel=dict(lengths);prev={};queue=[(v,n) for n,v in best.items()]
            heapq.heapify(queue);limit=detour_limit*baseline[building];wanted={r['node'] for r in opts};settled=set()
            while queue and not wanted<=settled:
                value,n=heapq.heappop(queue)
                if value!=best.get(n):continue
                settled.add(n)
                for neighbor,edge in public[n].items():
                    if neighbor in used:continue
                    length=travel[n]+edge['length_m']
                    if length>limit:continue
                    candidate=value+new_weight*edge['length_m']
                    if candidate<best.get(neighbor,math.inf):
                        best[neighbor]=candidate;travel[neighbor]=length;prev[neighbor]=n;heapq.heappush(queue,(candidate,neighbor))
            feasible=[r for r in opts if r['node'] in best and travel[r['node']]+r['length_m']<=limit]
            if not feasible:raise ValueError('SHARED_TREE_DETOUR_BOUND:'+building)
            choice=min(feasible,key=lambda r:(best[r['node']]+new_weight*r['length_m'],r['node']))
            route=[choice['node']]
            while route[-1] not in used:route.append(prev[route[-1]])
            route.reverse()
        for a,b in zip(route,route[1:]):
            tree.add_node(a,**deepcopy(public.nodes[a]));tree.add_node(b,**deepcopy(public.nodes[b]));tree.add_edge(a,b,**deepcopy(public[a][b]))
        used.update(route)
        target='entry:'+building;line=shape(choice['geometry'])
        tree.add_node(target,geometry=mapping(Point(line.coords[-1])),private_building=building)
        tree.add_edge(choice['node'],target,length_m=line.length,geometry=choice['geometry'],private_building=building)
    if not nx.is_tree(tree):raise ValueError('SHARED_TREE_CYCLE')
    if any(tree.degree('entry:'+k)!=1 for k in options):raise ValueError('PRIVATE_ENTRY_TRANSIT')
    return tree


def planarize_public_tree(tree,root,entries):
    """Node physical crossings and erase cycles inside existing linework only.

    A graph tree can cross itself geometrically when visibility edges or
    shortened chains were never noded. An optical path then contains a loop.
    Preserve fixed root/entry points, node the embedded linework, take a
    metre-only spanning tree, and prune unused leaves. No new chord is added.
    """
    entries=set(entries);fixed=entries|{root};required=set(fixed)
    if not nx.is_tree(tree) or not required<=set(tree):raise ValueError('PLANAR_TREE_INPUT')
    if any(tree.degree(n)!=1 for n in entries):raise ValueError('PLANAR_ENTRY_TRANSIT')
    private=[];private_entries=set();private_hosts=set()
    for a,b,d in tree.edges(data=True):
        if not d.get('private_building'):continue
        terminal=[n for n in [a,b] if n in entries]
        if len(terminal)!=1:raise ValueError('PLANAR_PRIVATE_LEAF')
        end=terminal[0];host=b if a==end else a
        private.append((host,end,deepcopy(d)));private_entries.add(end);private_hosts.add(host)
    required=(entries-private_entries)|private_hosts|{root}
    def key(xy):return round(xy[0],6),round(xy[1],6)
    identifiers={};positions={};attributes={}
    for n in sorted(tree,key=lambda n:(n not in required,n)):
        if n in private_entries:continue
        p=shape(tree.nodes[n]['geometry']);k=key(p.coords[0])
        if k in identifiers:
            if n in required:raise ValueError('PLANAR_FIXED_POINT_COLLISION')
            continue
        identifiers[k]=n;positions[k]=p.coords[0];attributes[n]=deepcopy(tree.nodes[n])
    pieces=unary_union([shape(v['geometry']) for _,_,v in tree.edges(data=True) if not v.get('private_building')])
    graph=nx.Graph();graph.add_node(root,**deepcopy(tree.nodes[root]));serial=0
    def node(xy):
        nonlocal serial
        k=key(xy)
        if k not in identifiers:
            serial+=1;n='planar:'+str(serial)
            while n in tree:serial+=1;n='planar:'+str(serial)
            identifiers[k]=n;positions[k]=xy;attributes[n]=dict(geometry=mapping(Point(xy)))
        n=identifiers[k]
        if n not in graph:graph.add_node(n,**attributes[n])
        return n,positions[k]
    for line in (pieces.geoms if hasattr(pieces,'geoms') else [pieces]):
        for a,b in zip(line.coords,list(line.coords)[1:]):
            u,x=node(a);v,y=node(b)
            if u==v:continue
            g=LineString([x,y]);graph.add_edge(u,v,geometry=mapping(g),length_m=g.length)
    if not nx.is_connected(graph) or not required<=set(graph):raise ValueError('PLANAR_DISCONNECTED')
    result=nx.minimum_spanning_tree(graph,weight='length_m')
    while True:
        unused=[n for n in result if result.degree(n)==1 and n not in required]
        if not unused:break
        result.remove_nodes_from(unused)
    # Private building leads are not public shortcuts. Crossing two such
    # geometries never creates a common branch or changes their source host.
    for host,end,data in private:
        result.add_node(end,**deepcopy(tree.nodes[end]));result.add_edge(host,end,**data)
    if not nx.is_tree(result) or any(result.degree(n)!=1 for n in entries):raise ValueError('PLANAR_ENTRY_TRANSIT')
    for n in fixed|private_hosts:
        if result.nodes[n]['geometry']!=tree.nodes[n]['geometry']:raise ValueError('PLANAR_FIXED_POINT_MOVED')
    before=math.fsum(v['length_m'] for _,_,v in tree.edges(data=True))
    after=math.fsum(v['length_m'] for _,_,v in result.edges(data=True))
    if after>before+.001:raise ValueError('PLANAR_NEW_CORRIDOR')
    return result,dict(new_crossing_nodes=serial,before_m=before,after_m=after,
        source_entry_locations_moved=False,new_chords_added=False,price_free=True)


def regularize_tree(tree,raw,buildings,*,candidate_validator=None):
    """Shorten degree-two corridors without adding a forbidden roof shortcut."""
    from .construction_alignment import regularize_line,bend_count
    surface=raw['access_evidence']['__surface__'];roofs=[shape(g) for g in surface['roofs']]
    free=shape(surface['area']).difference(unary_union([shape(g).buffer(-.001) for g in surface['hard_roofs']]))
    private_ends={n for a,b,d in tree.edges(data=True) if d.get('private_building') for n in [a,b]}
    protected={n for n in tree if tree.degree(n)!=2 or n.startswith('entry:') or n.startswith('site:')}|private_ends
    result=nx.Graph();visited=set();changes=[]
    for start in sorted(protected):
        for neighbor in sorted(tree.neighbors(start)):
            if frozenset((start,neighbor)) in visited:continue
            chain=[start,neighbor];visited.add(frozenset(chain))
            while chain[-1] not in protected:
                chain.append(next(n for n in tree.neighbors(chain[-1]) if n!=chain[-2]));visited.add(frozenset(chain[-2:]))
            xy=[]
            for a,b in zip(chain,chain[1:]):
                coords=list(shape(tree[a][b]['geometry']).coords);pa=shape(tree.nodes[a]['geometry'])
                if Point(coords[-1]).distance(pa)<Point(coords[0]).distance(pa):coords.reverse()
                xy.extend(coords if not xy else coords[1:])
            before=LineString(xy)
            # Every ordered-vertex chord stays inside this line's bounding
            # rectangle. Clip before unioning an owned roof: a whole project's
            # highly fragmented road strips otherwise make each local overlay
            # take minutes without adding any admissible chord.
            window=before.envelope.buffer(1.)
            allowed=free.intersection(window)
            for n in [chain[0],chain[-1]]:
                if n.startswith('entry:'):
                    building=buildings[n[6:]];allowed=allowed.union(unary_union([roofs[i].intersection(window) for i in building['owned_roof_indices']]).buffer(.02))
            if not allowed.buffer(.002).covers(before):allowed=allowed.union(before.buffer(.002))
            proposals=regularize_line(before,allowed,penalties=(0.,),max_vertices=96)
            safe=[g for g in proposals if g.is_simple and allowed.buffer(.001).covers(g) and g.length<=before.length+.0001
                  and (candidate_validator is None or candidate_validator(g))]
            after=min([before,*safe],key=lambda g:(round(g.length,5),bend_count(g),len(g.coords)))
            for n in [chain[0],chain[-1]]:result.add_node(n,**deepcopy(tree.nodes[n]))
            private=next((tree[a][b].get('private_building') for a,b in zip(chain,chain[1:]) if tree[a][b].get('private_building')),None)
            result.add_edge(chain[0],chain[-1],geometry=mapping(after),length_m=after.length,private_building=private)
            if after.length<before.length-.001 or bend_count(after)<bend_count(before):changes.append(dict(before_m=before.length,after_m=after.length,bends_before=bend_count(before),bends_after=bend_count(after)))
    if not nx.is_tree(result):raise ValueError('REGULARIZED_TREE')
    return result,changes
