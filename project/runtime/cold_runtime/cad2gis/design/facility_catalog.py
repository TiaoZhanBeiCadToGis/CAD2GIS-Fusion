"""Survey-only optional building PBO banks, BPE sites and physical routes.

Each Moroccan service group is a building. Bank layout options are supplied
from independently checked indoor plans; cross-building sharing is not inferred.
"""
from itertools import pairwise
import networkx as nx
from cad2gis.scene.models import fingerprint
from .echo.facility_optical import validate_facility,check_facility


def facility_catalog(problem,layouts,*,max_service_m,drop_per_unit_m,chamber_each,devices,cables):
    if problem.fixed_branches or problem.fixed_cables or problem.fixed_cable_loads:raise ValueError('FACILITY_LOCK_ADAPTER_REQUIRED')
    if set(layouts)!=set(problem.demands):raise ValueError('FACILITY_LAYOUT_DEMAND_BINDING')
    g=nx.Graph()
    for c in problem.carriers:
        if g.has_edge(c.from_node,c.to_node):raise ValueError('FACILITY_PARALLEL_ADAPTER_REQUIRED')
        g.add_edge(c.from_node,c.to_node,key=c.carrier_id,length_m=c.length_m)
    demands={d:dict(node=d,units=units,reserve=layouts[d][0].get('reserve',0)) for d,units in problem.demands.items()}
    terminals=set(demands);branches=sorted(set(problem.candidate_branches)|{n for n in g if n not in terminals|{problem.root} and g.degree(n)>=2})
    fs={};assign=[];oldids={}
    for d in sorted(demands):
        h=g.subgraph((set(g)-terminals)|{d});dist,paths=nx.single_source_dijkstra(h,d,cutoff=max_service_m,weight='length_m')
        nearby=sorted((n for n in dist if n not in terminals|{problem.root}),key=lambda n:(dist[n],n))[:3]
        for n in [d,*nearby]:
            f='PBO:'+fingerprint([d,n])[:24];options=[s for s in layouts[d] if s['capacity']-max(s['reserve'],demands[d]['reserve'])>=demands[d]['units']]
            if not options:raise ValueError('FACILITY_NO_CAPACITY_LAYOUT')
            fs[f]=dict(node=n,specs=options,requires_chamber=n!=d,source_group=d,placement='BUILDING_ENTRY' if n==d else 'UNCONFIRMED_EXTERNAL_BANK')
            route=list(reversed(paths[n])) if n!=d else [d]
            assign.append(dict(group=d,facility=f,carriers=[g[a][b]['key'] for a,b in pairwise(route)],length_m=float(dist[n]) if n!=d else 0.))
            if n==d:oldids[d]=f
    directed=nx.DiGraph();directed.add_nodes_from(g)
    for a,b,v in g.edges(data=True):
        if a not in terminals:directed.add_edge(a,b,**v)
        if b not in terminals:directed.add_edge(b,a,**v)
    shortest={n:nx.single_source_dijkstra(directed,n,weight='length_m') for n in [problem.root,*branches]}
    arcs={};semantics=set();oldarc={}
    def add(a,b,cs,length,key=None):
        signature=(a,b,tuple(cs))
        if signature in semantics:return next(k for k,v in arcs.items() if (v['from_node'],v['to_node'],tuple(v['carriers']))==signature)
        key=key or 'facility-arc:'+fingerprint(signature)
        arcs[key]=dict(arc_id=key,from_node=a,to_node=b,carriers=list(cs),length_m=float(length));semantics.add(signature)
        return key
    for a in problem.arcs:oldarc[a.arc_id]=add(a.from_node,oldids.get(a.to_node,a.to_node),a.carriers,a.length_m,a.arc_id)
    pairs={(problem.root,n,n) for n in branches}
    for b in branches:
        near=sorted((n for n in branches if n!=b and n in shortest[b][0]),key=lambda n:(shortest[b][0][n],n))[:6]
        pairs.update((b,n,n) for n in near)
    for f,row in fs.items():
        n=row['node'];near=sorted((b for b in branches if n in shortest[b][0]),key=lambda b:(shortest[b][0][n],b))[:4]
        pairs.update((b,f,n) for b in [problem.root,*near])
    for a,b,n in sorted(pairs):
        if n not in shortest[a][0]:continue
        route=shortest[a][1][n];add(a,b,[g[x][y]['key'] for x,y in pairwise(route)],shortest[a][0][n])
    p=dict(root=problem.root,nodes=problem.nodes,demands=demands,branches=branches,
        branch_specs=[s.to_record() for s in problem.rules.branch_specs],branch_outlets=problem.rules.branch_outlets,root_outlets=problem.rules.root_outlets,
        cable_specs=[s.to_record() for s in problem.rules.cable_specs],cable_install_cost=problem.rules.cable_install_cost,
        drop_per_unit_m=drop_per_unit_m,chamber_each=chamber_each,carriers=[c.to_record() for c in problem.carriers],
        facilities=fs,assignments=assign,arcs=list(arcs.values()),source_digest=problem.source_digest,
        pending=['BUILDING_PBO_BANK_RELOCATION_NOT_INDIVIDUAL_FLOOR_SITING','EXTERNAL_BANK_INSTALLATION_AND_DROP_METHOD_UNCONFIRMED'])
    old=dict(devices=dict(devices),pbos={oldids[d]:layouts[d][0]['spec_id'] for d in demands},assignments=dict(oldids),cables={oldarc[k]:v for k,v in cables.items()})
    validate_facility(p)
    if check_facility(p,old)['status']!='PASS':raise ValueError('FACILITY_OLD_BASELINE_INVALID')
    return p,old
