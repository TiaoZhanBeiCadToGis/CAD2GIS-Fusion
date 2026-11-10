"""Replace unnecessary public bends with exact, admitted straight chords."""
from copy import deepcopy
import math
import networkx as nx
from shapely.geometry import Point,LineString,shape,mapping


def attach_legal_pm_access(graph,root,points,*,ground_validator,road_validator,radius_m=40.,maximum_candidates=32):
    candidates=[]
    for distance,name in sorted((point.distance(root),name) for name,point in points.items() if name in graph and graph.degree(name)):
        if distance>radius_m:break
        if distance<.001:continue
        line=LineString([root,points[name]])
        if ground_validator(line) and road_validator(line):candidates.append((distance,name,line))
    if not candidates:raise ValueError('PM_ACCESS_NOT_FOUND')
    sectors={}
    for row in candidates:
        p=points[row[1]];sector=int((math.atan2(p.y-root.y,p.x-root.x)+math.pi)/(2*math.pi)*16)%16
        sectors.setdefault(sector,row)
    chosen={row[1]:row for row in sectors.values()}
    for row in candidates:
        if len(chosen)>=maximum_candidates:break
        chosen[row[1]]=row
    graph.add_node('root',geometry=mapping(root),support_cost_mad=6000.)
    for distance,name,line in chosen.values():graph.add_edge('root',name,geometry=mapping(line),length_m=line.length,
        source_id='FIXED_SOURCE_PM_ACCESS',root_access_candidate=True)
    return dict(candidate_count=len(chosen),legal_candidates_considered=len(candidates),maximum_candidates=maximum_candidates,
        fixed_pm_position_unchanged=True,one_nearest_exit_forcing_removed=True)


def select_pm_exit_seed(graph,options,*,demand_weights=None,maximum_evaluations=8):
    """Choose a feasible seed exit by network reach, not Euclidean proximity.

    This is a finite seed search, not a PM hardware or routing restriction.
    All lawful exits remain in the frozen candidate graph.
    """
    if graph.degree('root')<=1:return graph,dict(candidate_count=graph.degree('root'),evaluated=0)
    root=shape(graph.nodes['root']['geometry']);neighbors=list(graph.neighbors('root'))
    ranked=sorted(neighbors,key=lambda n:(graph['root'][n]['length_m'],str(n)));selected=[ranked[0]]
    def angle(n):
        p=shape(graph.nodes[n]['geometry']);return math.atan2(p.y-root.y,p.x-root.x)
    while len(selected)<min(maximum_evaluations,len(ranked)):
        remaining=[n for n in ranked if n not in selected]
        selected.append(max(remaining,key=lambda n:(min(abs(math.atan2(math.sin(angle(n)-angle(s)),math.cos(angle(n)-angle(s)))) for s in selected),-graph['root'][n]['length_m'])))
    base=nx.subgraph_view(graph,filter_edge=lambda a,b:a!='root' and b!='root');ledger=[]
    for host in selected:
        distances=nx.single_source_dijkstra_path_length(base,host,weight='length_m');lead=graph['root'][host]['length_m'];score=0.
        for code,rows in options.items():
            value=min((distances.get(row['node'],float('inf'))+row.get('length_m',0) for row in rows),default=float('inf'))
            score+=(lead+value)*(demand_weights.get(code,1) if demand_weights else 1)
        if math.isfinite(score):ledger.append(dict(node=host,network_distance_proxy=score,lead_m=lead))
    if not ledger:raise ValueError('NO_PM_EXIT_SEED_REACHES_ALL_DEMAND')
    best=min(ledger,key=lambda row:(row['network_distance_proxy'],row['lead_m'],str(row['node'])))
    result=graph.copy();result.remove_edges_from([('root',n) for n in neighbors if n!=best['node']])
    return result,dict(candidate_count=len(neighbors),evaluated=len(ledger),chosen=best,ledger=ledger,
        fixed_nearest_exit_forced=False,seed_only=True,pm_hardware_limits_unchanged=True)


def straighten_public_chains(tree,*,public_validator):
    if not nx.is_tree(tree):raise ValueError('PUBLIC_STRAIGHTENING_REQUIRES_TREE')
    result=deepcopy(tree);protected={n for n in tree if tree.degree(n)!=2 or str(n).startswith(('entry:','site:')) or n=='root'}
    if 'root' in tree:protected.update(tree.neighbors('root'))
    for node in tree:
        if str(node).startswith('entry:'):protected.update(tree.neighbors(node))
    def locked(data):
        return bool(data.get('private_building') or data.get('portal_id') or data.get('manual_candidate_id')
            or data.get('manual_shared_boundary_candidates') or data.get('source_id')=='FIXED_SOURCE_PM_ACCESS')
    for a,b,data in tree.edges(data=True):
        if locked(data):protected.update((a,b))
    visited=set();ledger=[]
    for start in sorted(protected,key=str):
        for neighbor in sorted(tree.neighbors(start),key=str):
            edge=frozenset((start,neighbor))
            if edge in visited or locked(tree[start][neighbor]):continue
            chain=[start,neighbor];visited.add(edge)
            while chain[-1] not in protected:
                following=next(n for n in tree.neighbors(chain[-1]) if n!=chain[-2]);chain.append(following);visited.add(frozenset(chain[-2:]))
            coordinates=[]
            for a,b in zip(chain,chain[1:]):
                segment=list(shape(tree[a][b]['geometry']).coords)
                origin=shape(tree.nodes[a]['geometry'])
                if Point(segment[-1]).distance(origin)<Point(segment[0]).distance(origin):segment.reverse()
                coordinates.extend(segment if not coordinates else segment[1:])
            before=LineString(coordinates);chord=LineString([shape(tree.nodes[chain[0]]['geometry']),shape(tree.nodes[chain[-1]]['geometry'])])
            if before.length-chord.length<=1e-5 or chord.length<=.001:continue
            valid=bool(public_validator(chord));row=dict(from_node=chain[0],to_node=chain[-1],before_m=before.length,
                after_m=chord.length,accepted=valid,before_geometry=mapping(before),proposed_geometry=mapping(chord))
            ledger.append(row)
            if not valid:continue
            data=deepcopy(tree[chain[0]][chain[1]]);data.update(geometry=mapping(chord),length_m=chord.length,
                source_id='ADMITTED_DIRECT_PUBLIC_CHAIN',straightening_original_source_ids=[tree[a][b].get('source_id') for a,b in zip(chain,chain[1:])])
            if 'weight' in data:data['weight']=chord.length
            result.remove_edges_from(zip(chain,chain[1:]));result.remove_nodes_from(chain[1:-1]);result.add_edge(chain[0],chain[-1],**data)
    if not nx.is_tree(result) or any(result.nodes[n]!=tree.nodes[n] for n in protected):raise ValueError('PUBLIC_STRAIGHTENING_ANCHOR_OR_TOPOLOGY_CHANGED')
    return result,dict(status='PASS',accepted_chords=sum(r['accepted'] for r in ledger),
        rejected_chords=sum(not r['accepted'] for r in ledger),length_saved_m=sum(r['before_m']-r['after_m'] for r in ledger if r['accepted']),
        engineering_tolerance_increased=False,fixed_root_and_private_geometry_unchanged=True,ledger=ledger)
