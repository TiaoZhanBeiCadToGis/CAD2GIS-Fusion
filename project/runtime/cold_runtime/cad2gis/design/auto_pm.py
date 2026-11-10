"""Finite capacitated PM facility selection; no manual sites or grouping input."""
import math
from collections import defaultdict
from .echo.solver import _Model
from .echo.mip_backend import solve_mip


def solve_site_assignment(demands,sites,distances,types,*,k,mode,seconds=30.,routes=None,carriers=None,root_routes=None,root_distances=None,cable_rates=None):
    if mode not in {'COST','LENGTH'} or not 1<=k<=len(sites):raise ValueError('AUTO_PM_MODEL_SETTINGS')
    if any(type(v) is not int or v<=0 for v in demands.values()):raise ValueError('AUTO_PM_DEMAND')
    if not types or any(t['capacity']<=0 or t['opening_cost']<0 for t in types):raise ValueError('AUTO_PM_TYPES')
    if any(math.ceil((t['capacity']-math.ceil(.1*t['capacity']))/32)>t['splitter_slots'] for t in types):raise ValueError('AUTO_PM_SPLITTER_SLOTS')
    m=_Model();y={};x={};u={};users=defaultdict(list);sites=sorted(sites)
    root_distances=root_distances or {};cable_rates=cable_rates or {}
    for j in sites:
        for t in types:
            cost=(t['opening_cost']+88.*root_distances.get(j,0.)) if mode=='COST' else root_distances.get(j,0.)
            y[j,t['id']]=m.var(('open',j,t['id']),cost)
        m.row({y[j,t['id']]:1 for t in types},high=1)
    m.row({v:1 for v in y.values()},k,k)
    for i,load in sorted(demands.items()):
        choices={}
        for j in sites:
            distance=distances.get(i,{}).get(j,float('inf'))
            if not math.isfinite(distance):continue
            v=m.var(('assign',i,j),distance*(cable_rates.get(i,28.) if mode=='COST' else 1.));x[i,j]=v;choices[v]=1
            m.row({v:1,**{y[j,t['id']]:-1 for t in types}},high=0)
            for edge in (routes or {}).get((i,j),[]):users[edge].append(v)
        m.row(choices,1,1)
    for j in sites:
        m.row({**{v:demands[i] for (i,s),v in x.items() if s==j},**{y[j,t['id']]:-t['capacity'] for t in types}},high=0)
        m.row({**{v:1 for (i,s),v in x.items() if s==j},**{y[j,t['id']]:-1 for t in types}},low=0)
        for edge in (root_routes or {}).get(j,[]):users[edge].extend(y[j,t['id']] for t in types)
    for edge,variables in sorted(users.items()):
        row=carriers[edge];z=m.var(('civil',edge),row['length_m']*(400. if mode=='COST' else 1.));u[edge]=z
        for v in sorted(set(variables)):m.row({v:1,z:-1},high=0)
        m.row({z:1,**{v:-1 for v in set(variables)}},high=0)
    def vector(chosen,assignment):
        v=[0.]*len(m.costs)
        for j,t in chosen.items():v[y[j,t]]=1.
        for i,j in assignment.items():v[x[i,j]]=1.
        for edge,variables in users.items():v[u[edge]]=float(any(v[n]>.5 for n in variables))
        return v
    def seed_for(opened):
        assignment={}
        for i in demands:
            options=[j for j in opened if (i,j) in x]
            if not options:return None
            assignment[i]=min(options,key=lambda j:(distances[i][j],j))
        loads={j:sum(demands[i] for i,n in assignment.items() if n==j) for j in opened}
        if any(not n for n in loads.values()):return None
        chosen={}
        for j,load in loads.items():
            options=[t for t in types if t['capacity']>=load]
            if not options:return None
            chosen[j]=min(options,key=lambda t:(t['opening_cost'] if mode=='COST' else 0,t['capacity'],t['id']))['id']
        v=vector(chosen,assignment);return (sum(a*b for a,b in zip(v,m.costs)),chosen,assignment,loads,v)
    if k==1:
        candidates=[q for j in sites if (q:=seed_for([j])) is not None]
        if not candidates:return dict(status='INFEASIBLE',assignment=None,solver_status='Exact single-site enumeration')
        score,chosen,assignment,loads,_=min(candidates,key=lambda q:(q[0],str(q[1])))
        return dict(status='FEASIBLE',sites=chosen,assignment=assignment,loads=loads,objective=score,dual_bound=score,relative_gap=0.,solver_status='Exact single-site enumeration',seconds=0.,mip_start_submitted=False,mode=mode,k=k,scope='FINITE_SITES_AND_SHORTEST_ROUTE_POOL_SURROGATE_NOT_FULL_NETWORK_OPTIMUM')
    seeds=[q for offset in range(min(24,len(sites))) if (q:=seed_for([sites[(offset+i*len(sites)//k)%len(sites)] for i in range(k)])) is not None]
    start=min(seeds,key=lambda q:q[0])[-1] if seeds else None
    answer=solve_mip(m,time_limit=seconds,start=start,relative_gap=.005)
    if answer.x is None:return dict(status='INFEASIBLE' if answer.status==2 else 'NO_INCUMBENT',assignment=None,solver_status=answer.message)
    chosen={j:t['id'] for j in sites for t in types if answer.x[y[j,t['id']]]>.5};assignment={i:j for (i,j),v in x.items() if answer.x[v]>.5}
    loads={j:sum(demands[i] for i,s in assignment.items() if s==j) for j in chosen}
    capacities={t['id']:t['capacity'] for t in types}
    if len(chosen)!=k or set(assignment)!=set(demands) or any(not 0<loads[j]<=capacities[t] for j,t in chosen.items()):raise ValueError('AUTO_PM_INDEPENDENT_ASSIGNMENT_CHECK')
    return dict(status='FEASIBLE',sites=chosen,assignment=assignment,loads=loads,objective=answer.fun,dual_bound=answer.mip_dual_bound,relative_gap=answer.mip_gap,
                solver_status=answer.message,seconds=answer.elapsed_s,mip_start_submitted=answer.mip_start_submitted,mode=mode,k=k,scope='FINITE_SITES_AND_SHORTEST_ROUTE_POOL_SURROGATE_NOT_FULL_NETWORK_OPTIMUM')


def prepare_candidates(catalog,policy):
    import numpy as np
    from scipy.spatial import cKDTree
    from shapely.geometry import Point
    from shapely.ops import unary_union
    from .construction_alignment import free_ground
    from .pm_hierarchy import public_graph
    from .full_graph_routing import FullGraphPaths
    free=free_ground(catalog).buffer(1e-6);g=public_graph(catalog);terminal_nodes={d['node'] for d in catalog.problem['demands'].values()}
    area=unary_union([catalog.points[d['node']] for d in catalog.problem['demands'].values()]).convex_hull.buffer(40.)
    admissible=sorted(n for n in g if n!=catalog.problem['root'] and n not in terminal_nodes and g.degree(n)>0 and area.covers(catalog.points[n])
        and free.covers(catalog.points[n].buffer(policy.get('candidate_footprint_radius_m',.25))))
    if not admissible:raise ValueError('AUTO_PM_NO_ADMISSIBLE_FOOTPRINT')
    xy=np.array([[catalog.points[n].x,catalog.points[n].y] for n in admissible]);tree=cKDTree(xy);chosen=[]
    for key,row in sorted(catalog.demand_index.items()):
        if not row['units']:continue
        point=catalog.points[row['node']];_,i=tree.query([point.x,point.y]);n=admissible[int(i)]
        if n not in chosen:chosen.append(n)
    limit=policy['candidate_limit']
    if len(chosen)>limit:chosen=chosen[:limit]
    while len(chosen)<min(limit,len(admissible)):
        centers=np.array([[catalog.points[n].x,catalog.points[n].y] for n in chosen]);dist=((xy[:,None,:]-centers[None,:,:])**2).sum(axis=2).min(axis=1)
        for n in chosen:dist[admissible.index(n)]=-1
        chosen.append(admissible[int(np.argmax(dist))])
    chosen=sorted(chosen);p=catalog.problem;oldbranches=p['branches'];p['branches']=sorted(set(oldbranches)|set(chosen));paths=FullGraphPaths(catalog);p['branches']=oldbranches
    def keys(source,target):
        dist,pred=paths.paths(source)
        if target not in dist:return None
        nodes=[target]
        while nodes[-1]!=source:nodes.append(pred[nodes[-1]][0])
        nodes.reverse();result=[]
        for a,t,b in zip(nodes[::2],nodes[1::2],nodes[2::2]):
            start,end,seq=paths.segments[t];result.extend(seq if start==a else reversed(seq))
        return result
    distances={i:{} for i,r in catalog.demand_index.items() if r['units']};routes={};root_routes={};root_distances={}
    max_distance=policy.get('screening_max_shortest_pm_distance_m',policy.get('maximum_pm_service_distance_m',300.))
    for j in chosen:
        root_routes[j]=keys(p['root'],j);root_distances[j]=paths.distance(p['root'],j)
        for i,row in sorted(catalog.demand_index.items()):
            if not row['units']:continue
            d=paths.distance(j,row['node'])
            if d>max_distance:continue
            distances[i][j]=d;routes[i,j]=keys(j,row['node'])
    return dict(nodes=chosen,eligible_public_footprints=len(admissible),distances=distances,routes=routes,root_routes=root_routes,root_distances=root_distances,
                source_only=True,manual_pm_sites_used=False)


def multi_pm_transport(catalog,pm_nodes,loads,policy):
    import networkx as nx
    from .pm_hierarchy import public_graph,transport_tree,upstream_cores
    from networkx.algorithms.approximation.steinertree import steiner_tree
    g=public_graph(catalog);root=catalog.problem['root']
    component=nx.node_connected_component(g,root)
    if not set(pm_nodes)<=component:raise ValueError('AUTO_PM_TRANSPORT_DISCONNECTED')
    g=g.subgraph(component).copy()
    if len(pm_nodes)==1:
        path=nx.shortest_path(g,root,pm_nodes[0],weight='weight');tree=g.edge_subgraph(list(zip(path,path[1:]))).copy()
    elif len(pm_nodes)==2:tree=transport_tree(g,root,pm_nodes)
    else:tree=steiner_tree(g,[root,*sorted(pm_nodes)],weight='weight',method='mehlhorn')
    if not nx.is_tree(tree):raise ValueError('AUTO_PM_TRANSPORT_TREE')
    parent=dict(nx.bfs_predecessors(tree,root));children={n:[] for n in tree}
    for n,a in parent.items():children[a].append(n)
    core={n:upstream_cores(loads[n],splitter=policy['splitter_ratio'],direct_fraction=policy['direct_fraction']) for n in pm_nodes}
    demand={n:core.get(n,0) for n in tree}
    for n in reversed(list(nx.bfs_tree(tree,root))):
        if n in parent:demand[parent[n]]+=demand[n]
    significant={n for n in tree if tree.degree(n)!=2}|{root,*pm_nodes};segments=[]
    for a in sorted(significant):
        for b in sorted(children[a]):
            nodes=[a,b]
            while nodes[-1] not in significant:nodes.append(children[nodes[-1]][0])
            keys=[tree[x][y]['key'] for x,y in zip(nodes,nodes[1:])];load=demand[b]
            spec=min((s for s in catalog.problem['cable_specs'] if s['capacity']>=load),key=lambda s:(s['capacity'],s['spec_id']))
            segments.append(dict(from_node=a,to_node=nodes[-1],carriers=keys,length_m=sum(tree[x][y]['weight'] for x,y in zip(nodes,nodes[1:])),cores=load,spec_id=spec['spec_id']))
    if any(demand[n]>144 for n in significant-{root,*pm_nodes}):raise ValueError('AUTO_PM_TRANSPORT_BPE_CAPACITY')
    return dict(segments=segments,core_demand=core,shared_trunk_cores=demand[root],junctions=sorted(significant-{root,*pm_nodes}),
        physical_tree_edges=[dict(from_node=a,to_node=b,**d) for a,b,d in sorted(tree.edges(data=True))],method='EXACT_THREE_TERMINAL' if len(pm_nodes)==2 else 'SHORTEST_PATH' if len(pm_nodes)==1 else 'FINITE_GRAPH_STEINER_APPROXIMATION')


def reprice_catalog(catalog,rules,prices):
    from copy import deepcopy
    from .construction_costs import _record
    from .echo.indoor import plan_indoor
    from .echo.indoor_models import IndoorRules
    from cad2gis.scene.models import EngineeringObject
    p=catalog.problem;p['routing_search']=deepcopy(rules['routing_search']);p['cable_specs']=deepcopy(prices['cable_specs']);p['chamber_each']=prices['chamber_each'];p['construction_prices']=deepcopy(prices['construction'])
    for s in p['branch_specs']:s['cost']=prices['bpe_cost']
    for f in p['facilities'].values():
        for s in f['specs']:s['cost']=prices['pbo12_cost']
    for c in p['carriers']:
        record=_record(c,p['construction_prices'],c['construction_mode']);c['construction']=record
        c['fixed_cost']=record['known_subtotal']+record['proxy_subtotal']+c.get('research_penalty',0.);c['route_weight_m']=c['fixed_cost']/p['construction_prices']['reference_per_m']
    ir=IndoorRules.model_validate(rules['indoor'])
    for key,old in catalog.indoor_plans.items():
        new=plan_indoor(EngineeringObject.model_validate(old['source_fact']),ir).to_record()
        canonical=lambda rec:[{k:v for k,v in lay.items() if k!='cost'} for lay in rec['layouts'].values()]
        if new['groups']!=old['groups'] or canonical(new)!=canonical(old):raise ValueError('AUTO_PM_INDOOR_REPRICE_ALLOCATION_CHANGED')
        catalog.indoor_plans[key]=new
    return catalog
