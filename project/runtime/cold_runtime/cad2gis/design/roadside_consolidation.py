"""Collective roadside alternatives, with distinct physical road traversals.

No road-crossing money surcharge is invented. Gateway restrictions generate
engineering alternatives; full replayed money/metre objectives rank them.
"""
from copy import deepcopy
import math
import time
import networkx as nx
from shapely.geometry import shape,Point,LineString,mapping
from shapely.ops import unary_union
from shapely.strtree import STRtree
from .full_service_geometry import canonical_line_union
from .reviewed_surface_routing import road_route_allowed

def _g(v):return shape(v) if isinstance(v,dict) else v

def _crosses(line,policy):
    return policy['_prepared_core'].intersects(line) and line.intersection(policy['_audit_core']).length>.01

def prepare_roadside_groups(public,root,entry_options,policy):
    base=nx.Graph();base.add_nodes_from((n,deepcopy(d)) for n,d in public.nodes(data=True));cross=[]
    for a,b,d in public.edges(data=True):
        source_partial=root in [a,b] and policy['_audit_core'].covers(_g(public.nodes[root]['geometry']))
        if not source_partial and _crosses(_g(d['geometry']),policy):cross.append((a,b,deepcopy(d)))
        else:base.add_edge(a,b,**deepcopy(d))
    components=sorted(nx.connected_components(base),key=lambda c:(-len(c),min(c)))
    membership={n:i for i,c in enumerate(components) for n in c};options={};owners={};removed=0
    for code,rows in entry_options.items():
        accepted=[deepcopy(r) for r in rows if not _crosses(_g(r['geometry']),policy)]
        if not accepted:raise ValueError('NO_SAME_SIDE_ENTRY:'+code)
        ids={membership[r['node']] for r in accepted}
        if len(ids)!=1:raise ValueError('AMBIGUOUS_ENTRY_SIDE:'+code)
        options[code]=accepted;owners[code]=next(iter(ids));removed+=len(rows)-len(accepted)
    return dict(base=base,cross=cross,membership=membership,components=components,options=options,
        owners=owners,removed=removed,root=root)

def group_roadside_graph(public,root,entry_options,policy,*,strategy='ROOT_STAR',gateway_rank=0,decomposition=None):
    if strategy not in {'ROOT_STAR','MEDIAN_STAR','MEDIAN_MST'} or type(gateway_rank) is not int or gateway_rank<0:raise ValueError('ROADSIDE_STRATEGY')
    d=decomposition or prepare_roadside_groups(public,root,entry_options,policy)
    base=d['base'];membership=d['membership'];root_side=membership[root];required={root_side,*d['owners'].values()}
    root_distance=nx.single_source_dijkstra_path_length(public,root,weight='length_m');distances={}
    if strategy!='ROOT_STAR':
        for side in required:
            if side==root_side:anchor=root
            else:
                codes=[c for c,s in d['owners'].items() if s==side]
                targets=[Point(_g(d['options'][c][0]['geometry']).coords[-1]) for c in codes]
                pool={r['node'] for c in codes for r in d['options'][c]}
                anchor=min(pool,key=lambda n:(sum(_g(public.nodes[n]['geometry']).distance(p) for p in targets),n))
            distances[side]=nx.single_source_dijkstra_path_length(base,anchor,weight='length_m')
    candidates={}
    for a,b,data in d['cross']:
        i,j=membership[a],membership[b]
        if i==j or i not in required or j not in required:continue
        if strategy=='ROOT_STAR':score=min(root_distance[a],root_distance[b])+data['length_m']
        else:score=distances[i][a]+data['length_m']+distances[j][b]
        pair=tuple(sorted([i,j]));candidates.setdefault(pair,[]).append((score,a,b,data))
    selected={};component_graph=nx.Graph();component_graph.add_nodes_from(required)
    for pair,rows in candidates.items():
        diverse=[]
        for row in sorted(rows,key=lambda r:(r[0],r[1],r[2])):
            center=_g(row[3]['geometry']).interpolate(.5,normalized=True)
            if any(center.distance(_g(x[3]['geometry']).interpolate(.5,normalized=True))<8 for x in diverse):continue
            diverse.append(row)
            if len(diverse)>gateway_rank:break
        chosen=diverse[min(gateway_rank,len(diverse)-1)];selected[pair]=chosen
        component_graph.add_edge(*pair,weight=chosen[0])
    if strategy.endswith('_STAR'):
        pairs=[tuple(sorted([root_side,s])) for s in sorted(required-{root_side})]
        if any(pair not in selected for pair in pairs):raise ValueError('ROADSIDE_STAR_UNREACHABLE')
    else:
        if not nx.is_connected(component_graph):raise ValueError('ROADSIDE_COMPONENTS_UNREACHABLE')
        pairs=[tuple(sorted([a,b])) for a,b in nx.minimum_spanning_tree(component_graph,weight='weight').edges]
    keep={n for side in required for n in d['components'][side]};out=base.subgraph(keep).copy();gateways=[]
    for pair in pairs:
        score,a,b,data=selected[pair];out.add_edge(a,b,**deepcopy(data))
        gateways.append(dict(side_a=membership[a],side_b=membership[b],a=a,b=b,length_m=data['length_m'],geometry=deepcopy(data['geometry'])))
    if not nx.is_connected(out):raise ValueError('ROADSIDE_RESULT_DISCONNECTED')
    audit=dict(strategy=strategy,gateway_rank=gateway_rank,side_components=len(required),root_side=root_side,
        minimum_component_tree_links=len(required)-1,gateways=gateways,
        removed_private_crossing_options=d['removed'],buildings=len(d['options']),
        crossing_price_surcharge=0,private_entries_are_own_leaves=True)
    return out,deepcopy(d['options']),audit

def audit_road_traversals(lines,policy):
    merged=canonical_line_union([_g(g) for g in lines]);inside=merged.intersection(policy['_audit_core'])
    pieces=[g for g in (inside.geoms if hasattr(inside,'geoms') else [inside]) if g.geom_type=='LineString' and g.length>.01]
    if not pieces:return dict(distinct_physical_events=0,full_crossings=0,partial_accesses=0,events=[])
    noded=canonical_line_union(pieces);graph=nx.Graph();positions={}
    for line in noded.geoms if hasattr(noded,'geoms') else [noded]:
        for a,b in zip(line.coords,list(line.coords)[1:]):
            ka,kb=tuple(round(v,5) for v in a),tuple(round(v,5) for v in b)
            if ka==kb:continue
            positions.setdefault(ka,a);positions.setdefault(kb,b);graph.add_edge(ka,kb,geometry=LineString([positions[ka],positions[kb]]))
    events=[]
    for component in sorted(nx.connected_components(graph),key=lambda c:min(c)):
        local=graph.subgraph(component);g=unary_union([r['geometry'] for _,_,r in local.edges(data=True)])
        ends=[Point(positions[n]) for n in local if local.degree(n)==1]
        inner=[p for p in ends if policy['_audit_core'].boundary.distance(p)>.002]
        partial=bool(inner);full=not partial and len(ends)>=2;normal=road_route_allowed(g,policy)
        events.append(dict(event_id='X'+str(len(events)+1).zfill(2),kind='PARTIAL_ACCESS' if partial else 'FULL_CROSSING' if full else 'OTHER_OCCUPANCY',
            length_m=g.length,normal_crossing=normal,geometry=mapping(g),center=mapping(g.centroid)))
    return dict(distinct_physical_events=len(events),full_crossings=sum(e['kind']=='FULL_CROSSING' for e in events),
        partial_accesses=sum(e['kind']=='PARTIAL_ACCESS' for e in events),non_normal_events=sum(not e['normal_crossing'] for e in events),events=events)

def build_side_steiner(public,root,options,*,host_strategy='ROOT'):
    """Metre-only shared network, with separately attached private leaves.

    A virtual premise may not connect its different access alternatives and
    become a shortcut through a building. Choose its host before the public
    Steiner approximation, then attach exactly one original private edge.
    """
    distances=nx.single_source_dijkstra_path_length(public,root,weight='length_m')
    if host_strategy not in {'ROOT','NEAREST'}:raise ValueError('ROADSIDE_ENTRY_HOST_STRATEGY')
    def rank(r):
        return (r['length_m'],distances[r['node']],r['node']) if host_strategy=='NEAREST' else (distances[r['node']]+r['length_m'],r['node'])
    chosen={}
    for c,rows in options.items():
        reachable=[r for r in rows if r['node'] in distances]
        if not reachable:raise ValueError('ROADSIDE_ENTRY_UNREACHABLE:'+c)
        chosen[c]=min(reachable,key=rank)
    terminals={root,*[r['node'] for r in chosen.values()]}
    tree=nx.algorithms.approximation.steiner_tree(public.subgraph(distances),terminals,weight='length_m',method='mehlhorn').copy()
    for c,r in chosen.items():
        target='entry:'+c;line=_g(r['geometry']);tree.add_node(target,geometry=mapping(Point(line.coords[-1])),private_building=c)
        tree.add_edge(r['node'],target,geometry=deepcopy(r['geometry']),length_m=r['length_m'],private_building=c)
    if not nx.is_tree(tree) or any(tree.degree('entry:'+c)!=1 for c in options):raise ValueError('ROADSIDE_STEINER_PRIVATE_TRANSIT')
    return tree

def refine_junctions(tree,*,root,node_candidates,public_validator,private_validator,
                     support_cost,mode='COST',radius_m=8,max_passes=2,seconds=20):
    """Relocate generated public branches, keeping source private terminals fixed.

    This is a physical candidate proxy, not the final monetary quotation.
    LENGTH never reads support prices. Every new incident chord is admitted by
    the caller's scope/building/road rules before it can replace an old edge.
    """
    if mode not in {'COST','LENGTH'} or radius_m<=0 or max_passes<1 or seconds<=0:
        raise ValueError('JUNCTION_REFINEMENT_POLICY')
    if not nx.is_tree(tree):raise ValueError('JUNCTION_REFINEMENT_REQUIRES_TREE')
    out=deepcopy(tree);pool=[_g(p) for p in node_candidates];index=STRtree(pool)
    start=time.monotonic();moves=[];tested=0;timed_out=False
    def score(edges,points):
        metres=sum(g.length for g in edges)
        if mode=='LENGTH':return metres
        return metres*340+sum(support_cost(p) for p in points)+sum(max(0,math.ceil((g.length-.0001)/100)-1)*6000 for g in edges)
    for _ in range(max_passes):
        changed=False
        for n in list(out):
            if time.monotonic()-start>=seconds:timed_out=True;break
            if n not in out or n==root or str(n).startswith('entry:') or out.degree(n)<3:continue
            old=_g(out.nodes[n]['geometry']);neighbors=list(out[n]);oldedges=[_g(out[n][v]['geometry']) for v in neighbors]
            occupancy={tuple(round(v,4) for v in _g(out.nodes[k]['geometry']).coords[0]):k for k in out}
            best=None
            for i in index.query(old,predicate='dwithin',distance=radius_m):
                if time.monotonic()-start>=seconds:timed_out=True;break
                q=pool[int(i)];other=occupancy.get(tuple(round(v,4) for v in q.coords[0]))
                if old.distance(q)<.001:continue
                if other is not None and (other not in neighbors or other==root or str(other).startswith('entry:') or out.degree(n)+out.degree(other)-2>6):continue
                replacement=[];valid=True;tested+=1
                for v in neighbors:
                    if v==other:continue
                    line=LineString([q.coords[0],_g(out.nodes[v]['geometry']).coords[0]])
                    owner=out[n][v].get('private_building')
                    if line.length<.001 or not (private_validator(owner,line) if owner else public_validator(line)):
                        valid=False;break
                    replacement.append((v,line))
                if not valid:continue
                before=score(oldedges,[old]);after=score([g for _,g in replacement],[] if other else [q]);gain=before-after
                if gain>.001 and (best is None or gain>best[0]):best=(gain,q,other,replacement)
            if best is None:continue
            gain,q,other,replacement=best;newnode=other if other is not None else n
            attrs={v:deepcopy(out[n][v]) for v,_ in replacement}
            if other is not None:out.remove_node(n)
            else:out.nodes[n]['geometry']=mapping(q)
            for v,line in replacement:
                attrs[v].update(geometry=mapping(line),length_m=line.length)
                out.add_edge(newnode,v,**attrs[v])
            moves.append(dict(node=n,merged_into=other,from_point=mapping(old),to_point=mapping(q),proxy_gain=gain));changed=True
        if not changed or timed_out:break
    if not nx.is_tree(out) or any(out.degree(n)!=1 for n in out if str(n).startswith('entry:')):
        raise ValueError('JUNCTION_REFINEMENT_PRIVATE_TRANSIT')
    return out,dict(mode=mode,moves=moves,tested=tested,timed_out=timed_out,
        elapsed_seconds=time.monotonic()-start,price_basis='PROXY_REQUIRES_FULL_REPLAY',radius_m=radius_m)

def augment_gateways(public,grouped,root,options,policy,audit,*,extra_gateways=2,decomposition=None):
    """Test a small number of useful additional shared crossings.

    A minimum component tree can impose long detours. Additional gateways
    are chosen by their true metre shortcut on that tree, never invented fees.
    Final design replay decides whether their length/cost trade-off is useful.
    """
    if type(extra_gateways) is not int or not 0<=extra_gateways<=4:raise ValueError('ROADSIDE_GATEWAY_BUDGET')
    d=decomposition or prepare_roadside_groups(public,root,options,policy);membership=d['membership'];ct=nx.Graph();distance={};gate_nodes={}
    for gate in audit['gateways']:
        ct.add_edge(gate['side_a'],gate['side_b'],gate=gate)
        gate_nodes.setdefault(gate['side_a'],set()).add(gate['a']);gate_nodes.setdefault(gate['side_b'],set()).add(gate['b'])
    def distances(n):
        if n not in distance:distance[n]=nx.single_source_dijkstra_path_length(d['base'],n,weight='length_m')
        return distance[n]
    pair_paths={}
    for i in ct:
        for j in ct:
            if i==j:continue
            path=nx.shortest_path(ct,i,j);first=None;previous=None;middle=0.
            for x,y in zip(path,path[1:]):
                gate=ct[x][y]['gate'];out=gate['a'] if gate['side_a']==x else gate['b'];into=gate['b'] if gate['side_a']==x else gate['a']
                if first is None:first=out
                if previous is not None:middle+=distances(out)[previous]
                middle+=gate['length_m'];previous=into
            pair_paths[i,j]=(first,previous,middle)
    rows=[];centers=[_g(g['geometry']).centroid for g in audit['gateways']]
    for a,b,data in d['cross']:
        if grouped.has_edge(a,b):continue
        i,j=membership[a],membership[b]
        if i not in ct or j not in ct:continue
        center=_g(data['geometry']).centroid
        if any(center.distance(p)<8 for p in centers):continue
        if i==j:before=min(distances(g)[a]+distances(g)[b] for g in gate_nodes[i])
        else:
            first,last,middle=pair_paths[i,j];before=distances(first)[a]+middle+distances(last)[b]
        gain=before-data['length_m']
        if gain>.01:rows.append((gain,a,b,data,center))
    pool=[]
    for row in sorted(rows,key=lambda r:(-r[0],r[1],r[2])):
        if any(row[4].distance(r[4])<8 for r in pool):continue
        pool.append(row)
        if len(pool)>=60:break
    out=grouped.copy();result=deepcopy(audit);result['extra_gateways']=[]
    for _ in range(extra_gateways):
        best=None;cache={}
        for _,a,b,data,center in pool:
            if out.has_edge(a,b):continue
            if a not in cache:cache[a]=nx.single_source_dijkstra_path_length(out,a,weight='length_m')
            gain=cache[a][b]-data['length_m']
            if gain>.01 and (best is None or (gain,a,b)>(best[0],best[1],best[2])):best=(gain,a,b,data)
        if best is None:break
        gain,a,b,data=best;out.add_edge(a,b,**deepcopy(data));gate=dict(side_a=membership[a],side_b=membership[b],a=a,b=b,length_m=data['length_m'],geometry=deepcopy(data['geometry']),path_shortcut_m=gain)
        result['gateways'].append(gate);result['extra_gateways'].append(gate)
    result['gateway_budget']=len(audit['gateways'])+extra_gateways
    return out,result
