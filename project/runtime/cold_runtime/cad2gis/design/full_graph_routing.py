"""Opt-in public-graph path choices; physical cycles do not imply optical cycles.

The metric tree remains a reproducible seed. Only admitted carriers are used;
every compressed chain expands back to its exact original carrier sequence.
"""
from collections import defaultdict,Counter
from copy import deepcopy
from itertools import pairwise, islice
import math
import random
import time
import networkx as nx
from cad2gis.scene.models import fingerprint


def routing_search_options(rules):
    q=rules.get('routing_search')
    if q is None:return None
    fields={'version','paths_per_pair','neighborhood_buildings','rounds','solver_seconds','seconds'}
    if not isinstance(q,dict) or not fields<=set(q) or set(q)-fields-{'objective'} or q['version']!='1':raise ValueError('ROUTING_SEARCH_FIELDS')
    if q.get('objective','TOTAL_SEARCH_SCORE') not in {'TOTAL_SEARCH_SCORE','KNOWN_COST_CABLE_PARETO'}:
        raise ValueError('ROUTING_SEARCH_OBJECTIVE')
    for key,low,high in [('paths_per_pair',1,5),('neighborhood_buildings',1,16),('rounds',0,100)]:
        if type(q[key]) is not int or not low<=q[key]<=high:raise ValueError('ROUTING_SEARCH_'+key.upper())
    for key,high in [('solver_seconds',60.),('seconds',3600.)]:
        if type(q[key]) not in (int,float) or not math.isfinite(q[key]) or not 0<q[key]<=high:
            raise ValueError('ROUTING_SEARCH_'+key.upper())
    return q


def known_objective(p):return p.get('routing_search',{}).get('objective')=='KNOWN_COST_CABLE_PARETO'


def routing_value(p,check):
    from .engineering_quote import known_cost_value
    return known_cost_value(p,check['budget']) if known_objective(p) else check['budget']['total_cost']


def routing_improves(p,before,after):
    return (after.get('status')=='PASS' and routing_value(p,after)<routing_value(p,before)-1e-6
        and (not known_objective(p) or after['budget']['cable_m']<=before['budget']['cable_m']+1e-6))


def admitted(c):
    return c.get('surface_kind') not in {'BUILDING_PASSAGE','UNCERTAIN_GROUND'}


class FullGraphPaths:
    """Cached distance paths plus a bounded, diverse finite route pool.

    Keep parallel physical chains via distinct edge vertices. Public degree-two
    nodes can be contracted only across equal engineering classes. Device sites,
    private entries, terminals and the root always survive contraction.
    """
    def __init__(self,catalog):
        self.c=catalog;self.p=catalog.problem
        self.cs={c['carrier_id']:c for c in self.p['carriers']}
        self.terminals={d['node'] for d in self.p['demands'].values()}
        self.existing={};self.short={};self.reverse_short={};self.segments={}
        for a in self.p['arcs']:self.existing[a['from_node'],a['to_node'],tuple(a['carriers'])]=a
        g=nx.MultiGraph();g.add_nodes_from(self.p['nodes']);private=[]
        protected={self.p['root'],*self.p['branches'],*self.terminals}
        for c in sorted(self.cs.values(),key=lambda r:r['carrier_id']):
            if not admitted(c):continue
            a,b=c['from_node'],c['to_node']
            if c.get('private_building_nodes'):
                private.append(c);protected.update([a,b]);continue
            g.add_edge(a,b,key=c['carrier_id'],keys=[c['carrier_id']],start=a,end=b,
                signature=tuple(c.get(k) for k in ['surface_kind','construction_mode','permission_confirmed','capacity']))
        def oriented(d,a):return d['keys'] if d['start']==a else list(reversed(d['keys']))
        for n in sorted(list(g)):
            if n in protected or g.degree(n)!=2:continue
            edges=list(g.edges(n,keys=True,data=True))
            (_,a,ka,da),(_,b,kb,db)=edges
            if a==b or da['signature']!=db['signature']:continue
            keys=oriented(da,a)+oriented(db,n)
            g.remove_node(n)
            g.add_edge(a,b,key='chain:'+fingerprint(keys),keys=keys,start=a,end=b,signature=da['signature'])
        self.contracted_nodes=len(g)
        self.g=nx.DiGraph();self.g.add_nodes_from(g.nodes)
        for a,b,k,d in sorted(g.edges(keys=True,data=True),key=lambda r:str(r[2])):
            self._segment(d['start'],d['end'],d['keys'])
        # Private entry direction is always toward its owner, which is a sink.
        for c in private:
            a,b=c['from_node'],c['to_node'];owners=set(c['private_building_nodes'])
            for x,y in [(a,b),(b,a)]:
                if x not in self.terminals and y in owners:self._segment(x,y,[c['carrier_id']],directed=True)

    def _segment(self,a,b,keys,directed=False):
        token=('physical-chain',len(self.segments));self.segments[token]=(a,b,keys)
        length=sum(self.cs[k]['length_m'] for k in keys)
        fixed=sum(self.cs[k]['fixed_cost'] for k in keys)
        for x,y in [(a,b)] if directed else [(a,b),(b,a)]:
            if x in self.terminals:continue
            self.g.add_edge(x,token,segment=token,weight=length/2,fixed=fixed/2)
            self.g.add_edge(token,y,segment=token,weight=length/2,fixed=fixed/2)

    def physical(self,n):return self.p['facilities'][n]['node'] if n in self.p['facilities'] else n

    def paths(self,source):
        source=self.physical(source)
        if source not in self.short:
            pred,dist=nx.dijkstra_predecessor_and_distance(self.g,source,weight='weight')
            self.short[source]=(dist,pred)
        return self.short[source]

    def distance(self,a,b):return self.paths(a)[0].get(self.physical(b),float('inf'))

    def _append(self,a,b,nodes):
        keys=[]
        for x,t,y in zip(nodes[::2],nodes[1::2],nodes[2::2]):
            start,end,seq=self.segments[t];keys.extend(seq if x==start else reversed(seq))
        sig=(a,b,tuple(keys))
        if sig not in self.existing:
            row=dict(arc_id='full-graph:'+fingerprint([a,b,keys]),from_node=a,to_node=b,
                carriers=keys,length_m=sum(self.cs[k]['length_m'] for k in keys))
            self.p['arcs'].append(row);self.existing[sig]=row
        return self.existing[sig]

    def ensure(self,a,b):
        target=self.physical(b);dist,pred=self.paths(a)
        if target not in dist:return None
        nodes=[target];source=self.physical(a)
        while nodes[-1]!=source:nodes.append(pred[nodes[-1]][0])
        return self._append(a,b,list(reversed(nodes)))

    def alternatives(self,a,b,*,count=3,usage=None,cable_rate=1.,known_cost=False):
        source,target=self.physical(a),self.physical(b)
        first=self.ensure(a,b)
        if first is None:return []
        choices=[first];seen={tuple(first['carriers'])}
        def add(nodes):
            row=self._append(a,b,nodes);sig=tuple(row['carriers'])
            if sig not in seen:choices.append(row);seen.add(sig)
        if count>1:
            used=usage or {}
            from .engineering_quote import carrier_known_cost
            marginal={t:sum(self.cs[k]['length_m']*cable_rate+(0. if used.get(k,0) else
                carrier_known_cost(self.p,self.cs[k]) if known_cost else self.cs[k]['fixed_cost'])
                for k in seq)/2 for t,(_,_,seq) in self.segments.items()}
            add(nx.shortest_path(self.g,source,target,weight=lambda x,y,d:marginal[d['segment']]))
        if len(choices)<count:
            # Limit Yen to a distance corridor. Length and marginal routes above
            # still use the entire graph; this is a finite alternative-pool
            # bound, never a physical feasibility or optimality assertion.
            if target not in self.reverse_short:
                self.reverse_short[target]=nx.single_source_dijkstra_path_length(self.g.reverse(copy=False),target,weight='weight')
            forward=self.paths(a)[0];reverse=self.reverse_short[target]
            limit=first['length_m']*1.5+10.
            selected={n for n,d in forward.items() if d+reverse.get(n,float('inf'))<=limit+1e-6}
            graph=self.g.subgraph(selected)
            for nodes in islice(nx.shortest_simple_paths(graph,source,target,weight='weight'),count*3):
                add(nodes)
                if len(choices)>=count:break
        return choices[:count]


def improve_full_graph(catalog,solution,*,deadline_at=None,on_progress=None,seed=17):
    """Current-run fixed-box rerouting and adaptive joint location/path repair.

    Adaptive operators release high-detour, spatial, or common-box districts.
    The existing MILP selects facilities, assignments, device sites and routes
    together. Its whole-network oracle decides every acceptance, including all
    cable lengths, once-only civil activation and actual research port bounds.
    """
    from .echo.facility_optical import check_facility,solve_facility
    p=catalog.problem;options=routing_search_options(p);started=time.monotonic()
    at=min(deadline_at if deadline_at is not None else float('inf'),started+options['seconds'])
    paths=FullGraphPaths(catalog);best=deepcopy(solution);check=check_facility(p,best);trace=[]
    if check['status']!='PASS':raise ValueError('ROUTING_SEARCH_VALID_SEED_REQUIRED')
    specs={s['spec_id']:s for s in p['cable_specs']}
    def emit(row):
        row.update(objective_kind=options.get('objective','TOTAL_SEARCH_SCORE'),objective_value=routing_value(p,check),
            cable_m=check['budget']['cable_m'],civil_m=check['budget']['civil_m'])
        trace.append(row)
        if on_progress:on_progress(row)
    def arcs():return {a['arc_id']:a for a in p['arcs']}
    def usage(excluding=()):
        aa=arcs();return Counter(c for k in best['cables'] if k not in excluding for c in aa[k]['carriers'])
    def fixed_routes(label):
        nonlocal best,check
        before=routing_value(p,check);accepted=0;aa=arcs();last_report=time.monotonic()
        emit(dict(phase=label+'_START',cost=check['budget']['total_cost'],before_objective=before,elapsed_s=time.monotonic()-started))
        # Long cables first; subsequent routes see the latest shared trench.
        for key in sorted(best['cables'],key=lambda k:(-aa[k]['length_m'],k)):
            if time.monotonic()>=at-1:break
            old=aa[key]
            if old.get('kind')=='INDOOR_PASS_THROUGH':continue
            sp=best['cables'][key];current_length=old['length_m']
            choices=paths.alternatives(old['from_node'],old['to_node'],count=options['paths_per_pair'],
                usage=usage([key]),cable_rate=specs[sp]['cost'],known_cost=known_objective(p))
            for a in choices:
                if a['arc_id']==key:continue
                if known_objective(p) and a['length_m']>current_length+1e-6:continue
                proposal=deepcopy(best);proposal['cables'].pop(key);proposal['cables'][a['arc_id']]=sp
                verified=check_facility(p,proposal)
                if routing_improves(p,check,verified):
                    best,check=proposal,verified;key=a['arc_id'];current_length=a['length_m'];accepted+=1
            if time.monotonic()-last_report>15.:
                emit(dict(phase=label+'_PROGRESS',accepted_routes=accepted,cost=check['budget']['total_cost'],elapsed_s=time.monotonic()-started))
                last_report=time.monotonic()
        emit(dict(phase=label,accepted_routes=accepted,before=before,cost=check['budget']['total_cost'],
            elapsed_s=time.monotonic()-started,physical_nodes=len(p['nodes']),contracted_nodes=paths.contracted_nodes))
    fixed_routes('FULL_GRAPH_FIXED_BOX_REROUTE')
    buildings=sorted(getattr(catalog,'indoor_plans',{}));rng=random.Random(seed)
    weights={name:1. for name in ['HIGH_DETOUR','SPATIAL','BOX_CLUSTER']};visits=Counter()
    for iteration in range(options['rounds'] if buildings else 0):
        if at-time.monotonic()<5:break
        aa=arcs();outdoor=[(k,aa[k]) for k in best['cables'] if aa[k].get('kind')!='INDOOR_PASS_THROUGH']
        feeds=defaultdict(list);parents=defaultdict(set)
        for key,a in outdoor:
            if a['to_node'] in p['facilities']:
                b=p['facilities'][a['to_node']]['building'];feeds[b].append((key,a));parents[b].add(a['from_node'])
        def point(b):return catalog.points[p['facilities'][feeds[b][0][1]['to_node']]['node']]
        def detour(b):return sum(a['length_m']-paths.distance(a['from_node'],a['to_node']) for k,a in feeds[b])
        available=sorted(feeds)
        if not available:break
        operator=(list(weights)[iteration] if iteration<len(weights) else
            rng.choices(list(weights),weights=list(weights.values()),k=1)[0])
        ranking=sorted(available,key=lambda b:(-detour(b),b)) if operator=='HIGH_DETOUR' else available
        anchor=ranking[visits[operator]%len(ranking)];visits[operator]+=1
        region=sorted(available,key=lambda b:(0 if operator=='BOX_CLUSTER' and parents[b]&parents[anchor] else 1,
            point(anchor).distance(point(b)),b))[:options['neighborhood_buildings']]
        own={f for f,r in p['facilities'].items() if r['building'] in region}
        active_parents={n for b in region for n in parents[b] if n in best['devices']}
        # Bound neighborhood size; inactive sites still allow opening/moving a BPE.
        active_parents=set(sorted(active_parents,key=lambda n:(catalog.points[n].distance(point(anchor)),n))[:4])
        near=sorted((n for n in p['branches'] if n not in best['devices']),
            key=lambda n:(min(catalog.points[n].distance(point(b)) for b in region),n))[:4]
        free=set(own)|active_parents|set(near)
        pool=sorted({p['root'],*best['devices'],*near})
        targets={a['to_node'] for k,a in outdoor if a['from_node'] in active_parents or a['to_node'] in own}|set(near)|active_parents
        used=usage();route_begin=time.monotonic();added=0;last_report=time.monotonic()
        emit(dict(phase='FULL_GRAPH_NEIGHBORHOOD_START',iteration=iteration,operator=operator,
            buildings=region,cost=check['budget']['total_cost'],elapsed_s=time.monotonic()-started))
        for target in sorted(targets):
            sources=sorted((n for n in pool if n!=target),key=lambda n:(paths.distance(n,target),n))[:4]
            # Retain a root connection proposal for each released device.
            if target in p['branches'] and p['root'] not in sources:sources.append(p['root'])
            for source in sources:
                if at-time.monotonic()<options['solver_seconds']+3:break
                added+=len(paths.alternatives(source,target,count=options['paths_per_pair'],usage=used,
                    cable_rate=min(s['cost'] for s in specs.values()),known_cost=known_objective(p)))
                if time.monotonic()-last_report>15.:
                    emit(dict(phase='FULL_GRAPH_ROUTE_POOL_PROGRESS',iteration=iteration,route_choices=added,
                        cost=check['budget']['total_cost'],elapsed_s=time.monotonic()-started))
                    last_report=time.monotonic()
            if at-time.monotonic()<options['solver_seconds']+3:break
        if at-time.monotonic()<3:break
        before=routing_value(p,check);begin=time.monotonic()
        answer=solve_facility(p,seed=best,free_nodes=free,time_limit=min(options['solver_seconds'],max(.05,at-time.monotonic()-2)),
            objective='KNOWN_COST' if known_objective(p) else 'TOTAL_COST',
            max_cable_m=check['budget']['cable_m'] if known_objective(p) else None)
        verified=check_facility(p,answer['solution'])
        if verified['status']!='PASS':raise ValueError('ROUTING_SEARCH_REPAIR_ORACLE:'+str(verified))
        gain=max(0.,before-routing_value(p,verified))
        if routing_improves(p,check,verified):best,check=answer['solution'],verified
        weights[operator]=.8*weights[operator]+.2*(1.+min(20.,gain/100.))
        emit(dict(phase='FULL_GRAPH_ADAPTIVE_MILP_REPAIR',iteration=iteration,operator=operator,
            accepted=gain>1e-6,buildings=region,cost=check['budget']['total_cost'],gain=gain,
            route_pool_s=begin-route_begin,repair_s=time.monotonic()-begin,solver_s=answer['elapsed_s'],
            variables=answer['variables'],relative_gap=answer['relative_gap'],scope=answer['scope'],
            operator_weights=dict(weights),elapsed_s=time.monotonic()-started))
        if iteration%3==2 and at-time.monotonic()>5:fixed_routes('FULL_GRAPH_MARGINAL_REROUTE')
    return dict(solution=best,check=check,trace=trace,elapsed_s=time.monotonic()-started,global_optimum_claimed=False)
