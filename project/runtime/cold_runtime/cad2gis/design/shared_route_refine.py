"""Bounded whole-area physical sharing proposals, with an unchanged optical tree.

Several cables can jointly move into one trench even when moving either alone
would initially cost more. Every proposal is costed by the full common oracle;
capacity, root connectivity, product outlets and floor allocations stay intact.
"""
from collections import Counter
from copy import deepcopy
from itertools import pairwise
import time
import networkx as nx
from networkx.algorithms.approximation.steinertree import steiner_tree
from cad2gis.scene.models import fingerprint
from .echo.facility_optical import check_facility


def improve_shared_routes(catalog,solution,*,deadline_at=None,rounds=2):
    p=catalog.problem;s=deepcopy(solution);check=check_facility(p,s)
    if check['status']!='PASS':raise ValueError('SHARED_ROUTE_VALID_INCUMBENT_REQUIRED')
    if type(rounds) is not int or not 0<=rounds<=8:raise ValueError('SHARED_ROUTE_ROUNDS')
    if 'rooted_backbone' in p:
        return dict(solution=s,check=check,trace=[dict(phase='ROOTED_SHARED_BACKBONE_UNIQUE_PATHS',accepted=False,
            cost=check['budget']['total_cost'])],global_optimum_claimed=False)
    trace=[];carriers={c['carrier_id']:c for c in p['carriers']}
    arcs={a['arc_id']:a for a in p['arcs']};specs={r['spec_id']:r for r in p['cable_specs']}
    terminals={d['node'] for d in p['demands'].values()}
    def remaining():return deadline_at is None or time.monotonic()<deadline_at
    def physical(n):return p['facilities'][n]['node'] if n in p['facilities'] else n
    def append_arc(a,keys):
        sig=[a['from_node'],a['to_node'],keys];key='shared-route:'+fingerprint(sig)
        if key not in arcs:
            row=dict(arc_id=key,from_node=a['from_node'],to_node=a['to_node'],carriers=keys,
                length_m=sum(carriers[k]['length_m'] for k in keys))
            p['arcs'].append(row);arcs[key]=row
        return key
    def accept(proposal,phase):
        nonlocal s,check
        verified=check_facility(p,proposal)
        gain=verified['status']=='PASS' and verified['budget']['total_cost']<check['budget']['total_cost']-1e-6
        if gain:s=proposal;check=verified
        trace.append(dict(phase=phase,accepted=gain,cost=check['budget']['total_cost']))
    if remaining() and rounds:
        # Demand entries are leaves, never paths through another building.
        graph=nx.Graph();graph.add_nodes_from(p['nodes']);private={n:[] for n in terminals}
        for c in p['carriers']:
            a,b=c['from_node'],c['to_node']
            if c.get('private_building_nodes'):
                for owner in c['private_building_nodes']:
                    if owner in private:private[owner].append(c)
                continue
            graph.add_edge(a,b,key=c['carrier_id'],weight=c['fixed_cost']+c['length_m']*min(x['cost'] for x in specs.values()))
        for n,options in private.items():
            if not options:continue
            c=min(options,key=lambda c:(c['fixed_cost'],c['length_m'],c['carrier_id']))
            graph.add_edge(c['from_node'],c['to_node'],key=c['carrier_id'],weight=c['fixed_cost']+c['length_m']*min(x['cost'] for x in specs.values()))
        required={p['root'],*s['devices'],*(physical(f) for f in s['pbos'])}
        hubs=sorted((n for n in graph if graph.degree(n)>=3 and n not in required|terminals),key=lambda n:(-graph.degree(n),n))
        # Spatially spread additional physical junction trials. These are not
        # optical devices and do not consume BPE ports merely by branching.
        chosen=[]
        if hasattr(catalog,'points'):
            for n in hubs:
                if not chosen or min(catalog.points[n].distance(catalog.points[k]) for k in chosen)>20.:
                    chosen.append(n)
                if len(chosen)>=12:break
        else:chosen=hubs[:12]
        for forced in [None,*chosen]:
            if not remaining():break
            targets=required|({forced} if forced else set())
            if not targets<=set(graph) or not all(nx.has_path(graph,p['root'],n) for n in targets):continue
            tree=steiner_tree(graph,sorted(targets),weight='weight',method='mehlhorn')
            proposal=deepcopy(s);proposal['cables']={};valid=True
            for key,sp in s['cables'].items():
                a=arcs[key]
                if a.get('kind')=='INDOOR_PASS_THROUGH':
                    proposal['cables'][key]=sp;continue
                route=nx.shortest_path(tree,physical(a['from_node']),physical(a['to_node']))
                if set(route[1:-1])&terminals:valid=False;break
                keys=[tree[x][y]['key'] for x,y in pairwise(route)]
                proposal['cables'][append_arc(a,keys)]=sp
            if valid:accept(proposal,'JOINT_SHARED_TRENCH_TREE')
    # Remove one cable's usage before valuing an alternative. Civil already
    # used by others costs no second trench; each cable still pays its length.
    for _ in range(rounds):
        if not remaining():break
        old_cost=check['budget']['total_cost']
        for key in list(s['cables']):
            if not remaining():break
            if key not in s['cables']:continue
            a=arcs[key];sp=s['cables'][key];target=physical(a['to_node']);source=physical(a['from_node'])
            if a.get('kind')=='INDOOR_PASS_THROUGH':continue
            usage=Counter(k for arc in s['cables'] if arc!=key for k in arcs[arc]['carriers'])
            graph=nx.DiGraph();graph.add_nodes_from(p['nodes'])
            for c in p['carriers']:
                if c.get('private_building_nodes') and target not in c['private_building_nodes']:continue
                weight=c['length_m']*specs[sp]['cost']+(0. if usage[c['carrier_id']] else c['fixed_cost'])
                for x,y in [(c['from_node'],c['to_node']),(c['to_node'],c['from_node'])]:
                    if x in terminals:continue
                    if not graph.has_edge(x,y) or weight<graph[x][y]['weight']:
                        graph.add_edge(x,y,weight=weight,key=c['carrier_id'])
            try:route=nx.shortest_path(graph,source,target,weight='weight')
            except nx.NetworkXNoPath:continue
            keys=[graph[x][y]['key'] for x,y in pairwise(route)]
            if keys==a['carriers']:continue
            proposal=deepcopy(s);proposal['cables'].pop(key);proposal['cables'][append_arc(a,keys)]=sp
            accept(proposal,'MARGINAL_CIVIL_AND_CABLE_REROUTE')
        if check['budget']['total_cost']>=old_cost-1e-6:break
    return dict(solution=s,check=check,trace=trace,global_optimum_claimed=False)
