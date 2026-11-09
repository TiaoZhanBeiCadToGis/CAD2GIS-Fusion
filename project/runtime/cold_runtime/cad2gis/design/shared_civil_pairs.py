"""Named-pair extension of shared civil works; optical contracts never change.

The objective is built civil edges once, each cable separately, physical branch
chambers once. No device, splice, optical capacity or duct occupancy is inferred.
"""
import math
import time
from collections import Counter
from itertools import pairwise
import networkx as nx
import numpy as np
from scipy.optimize import milp,Bounds,LinearConstraint
from scipy.sparse import lil_matrix
from .shared_civil import _metric,_prices,PENDING


def _edge(a,b):return tuple(sorted((a,b)))


def _validate(g,contracts,civil_per_m,chamber_each):
    _metric(g.graph.get('crs'));_prices(civil_per_m,0.,chamber_each)
    if g.is_directed() or g.is_multigraph() or not contracts:raise ValueError('PAIR_GRAPH_OR_CONTRACTS')
    for n,d in g.nodes(data=True):
        if not isinstance(n,str) or len(d.get('xy',()))!=2 or not all(math.isfinite(v) for v in d['xy']):raise ValueError('PAIR_NODE')
    for a,b,d in g.edges(data=True):
        if a==b or not math.isfinite(d.get('length_m',math.nan)) or d['length_m']<=0:raise ValueError('PAIR_EDGE')
        rate=d.get('civil_rate_override',civil_per_m)
        if not math.isfinite(rate) or rate<0:raise ValueError('PAIR_PRICE')
    if any(not g.has_edge(a,b) for a,b in g.graph.get('mandatory_edges',[])):raise ValueError('PAIR_MANDATORY_EDGE')
    for key,c in contracts.items():
        if not isinstance(key,str) or c['source']==c['target'] or c['source'] not in g or c['target'] not in g:raise ValueError('PAIR_ENDPOINT')
        if not math.isfinite(c['cable_per_m']) or c['cable_per_m']<0:raise ValueError('PAIR_PRICE')


def measure_pair_paths(g,contracts,paths,*,civil_per_m,chamber_each):
    """Recompute from complete paths, independent of optimization flows/charges."""
    _validate(g,contracts,civil_per_m,chamber_each)
    if set(paths)!=set(contracts):raise ValueError('PAIR_PATH_SET')
    usage=Counter(_edge(a,b) for a,b in g.graph.get('mandatory_edges',[]));lengths={};cable_cost=0.;cable_m=0.
    for key,c in contracts.items():
        p=paths[key]
        if len(p)<2 or p[0]!=c['source'] or p[-1]!=c['target'] or len(set(p))!=len(p):raise ValueError('PAIR_PATH_ENDPOINT_OR_CYCLE')
        if any(g.nodes[n].get('terminal_only',False) for n in p[1:-1]):raise ValueError('PAIR_TERMINAL_TRANSIT')
        if any(not g.has_edge(a,b) for a,b in pairwise(p)):raise ValueError('PAIR_PATH_EDGE_MISSING')
        length=sum(g[a][b]['length_m'] for a,b in pairwise(p));lengths[key]=length
        usage.update(_edge(a,b) for a,b in pairwise(p))
        cable_cost+=length*c['cable_per_m']
        if c.get('kind','CABLE')=='CABLE':cable_m+=length
    h=nx.Graph();h.add_edges_from(usage)
    chambers=sorted(n for n in h if (h.degree(n)>=3 or g.nodes[n].get('requires_chamber',False)) and not g.nodes[n].get('chamber_exempt',False))
    edges=[dict(a=a,b=b,length_m=g[a][b]['length_m'],contracts=count) for (a,b),count in sorted(usage.items())]
    civil=sum(e['length_m'] for e in edges)
    civil_cost=sum(e['length_m']*g[e['a']][e['b']].get('civil_rate_override',civil_per_m) for e in edges)
    return dict(paths={k:list(p) for k,p in paths.items()},path_lengths=lengths,edges=edges,civil_m=civil,cable_m=cable_m,
        cable_cost=cable_cost,civil_cost=civil_cost,chambers=chambers,chamber_cost=len(chambers)*chamber_each,
        total_cost=civil_cost+cable_cost+len(chambers)*chamber_each,
        construction_grade=False,pending=list(PENDING)+['ORIGINAL_OPTICAL_CONTRACTS_FROZEN','FINITE_CORRIDOR_CATALOG'])


def _improve(g,contracts,start,civil_per_m,chamber_each,deadline):
    current=measure_pair_paths(g,contracts,start,civil_per_m=civil_per_m,chamber_each=chamber_each)
    for sweep in range(3):
        changed=False
        names=sorted(contracts,key=lambda k:(-current['path_lengths'][k],k),reverse=bool(sweep%2))
        for key in names:
            if time.monotonic()>=deadline:return current
            usage=Counter(_edge(a,b) for p in current['paths'].values() for a,b in pairwise(p))
            usage.update(_edge(a,b) for a,b in g.graph.get('mandatory_edges',[]))
            usage.subtract(_edge(a,b) for a,b in pairwise(current['paths'][key]))
            c=contracts[key]
            def weight(a,b,d):
                if any(g.nodes[n].get('terminal_only',False) and n not in {c['source'],c['target']} for n in [a,b]):return None
                return d['length_m']*(c['cable_per_m']+(0 if usage[_edge(a,b)]>0 else d.get('civil_rate_override',civil_per_m)))+1e-10
            p=nx.shortest_path(g,c['source'],c['target'],weight=weight)
            if p==current['paths'][key]:continue
            paths={**current['paths'],key:p}
            candidate=measure_pair_paths(g,contracts,paths,civil_per_m=civil_per_m,chamber_each=chamber_each)
            if candidate['total_cost']<current['total_cost']-1e-7:current=candidate;changed=True
        if not changed:break
    return current


def optimize_pair_paths(g,contracts,baseline_paths,*,civil_per_m,chamber_each,time_limit=30.):
    """Whole-network fixed-charge search with an always retained valid incumbent.

    Large graph instances retain an audited marginal-cost incumbent rather than
    allocating an unbounded multi-commodity matrix. A size/time limit is never
    described as optimality. Continuous per-pair flows have no shared-capacity
    coupling; extracted shortest paths are checked against the exact objective.
    """
    if not math.isfinite(time_limit) or time_limit<=0:raise ValueError('PAIR_TIME_LIMIT')
    baseline=measure_pair_paths(g,contracts,baseline_paths,civil_per_m=civil_per_m,chamber_each=chamber_each)
    start=time.monotonic();deadline=start+min(10.,time_limit*.25)
    best=_improve(g,contracts,baseline_paths,civil_per_m,chamber_each,deadline)
    def shortest_for(c):
        def weight(a,b,d):
            if any(g.nodes[n].get('terminal_only',False) and n not in {c['source'],c['target']} for n in [a,b]):return None
            return d['length_m']
        return nx.shortest_path(g,c['source'],c['target'],weight=weight)
    shortest={k:shortest_for(c) for k,c in contracts.items()}
    if time.monotonic()<deadline:
        alternative=_improve(g,contracts,shortest,civil_per_m,chamber_each,deadline)
        if alternative['total_cost']<best['total_cost']-1e-7:best=alternative
    if baseline['total_cost']<=best['total_cost']+1e-7:best=baseline
    status='AUDITED_JOINT_HEURISTIC';solver_status=None;bound=None;gap=None;witness=None
    nodes=list(g);edges=list(g.edges);E=len(edges);names=list(contracts);K=len(names)
    branches=[n for n in nodes if (g.degree(n)>=3 or g.nodes[n].get('requires_chamber',False)) and not g.nodes[n].get('chamber_exempt',False)]
    B=len(branches);size=E+2*E*K+B
    if E*K<=60000 and size<=125000:
        costs=np.zeros(size);costs[:E]=[g[a][b].get('civil_rate_override',civil_per_m)*g[a][b]['length_m'] for a,b in edges]
        costs[E+2*E*K:]=chamber_each
        rows=[];lo=[];hi=[]
        def row(d,l,h):rows.append(d);lo.append(l);hi.append(h)
        incident={n:[] for n in nodes}
        for i,(a,b) in enumerate(edges):incident[a].append(i);incident[b].append(i)
        for k,key in enumerate(names):
            c=contracts[key];flows={n:{} for n in nodes};offset=E+2*E*k
            for i,(a,b) in enumerate(edges):
                f=offset+2*i;r=f+1;costs[f]=costs[r]=c['cable_per_m']*g[a][b]['length_m']
                row({f:1,r:1,i:-1},-np.inf,0.)
                flows[a][f]=1.;flows[a][r]=-1.;flows[b][f]=-1.;flows[b][r]=1.
            for n in nodes:
                value=1. if n==c['source'] else -1. if n==c['target'] else 0.
                if flows[n]:row(flows[n],value,value)
        for j,n in enumerate(branches):row({**{i:1. for i in incident[n]},E+2*E*K+j:-(len(incident[n])-2)},-np.inf,2.)
        # A feasible cost cutoff prevents spending time on worse-than-baseline designs.
        row({i:float(v) for i,v in enumerate(costs) if v},-np.inf,best['total_cost']+1e-5)
        matrix=lil_matrix((len(rows),size))
        for i,d in enumerate(rows):
            for j,v in d.items():matrix[i,j]=v
        scale=max(1.,civil_per_m,chamber_each/100,max(c['cable_per_m'] for c in contracts.values()))
        integrality=np.zeros(size);integrality[:E]=1;integrality[E+2*E*K:]=1
        low_bounds=np.zeros(size);high_bounds=np.ones(size);mandatory={_edge(a,b) for a,b in g.graph.get('mandatory_edges',[])}
        for j,n in enumerate(branches):
            if g.nodes[n].get('requires_chamber',False):low_bounds[E+2*E*K+j]=1.
        for k,key in enumerate(names):
            c=contracts[key]
            for i,(a,b) in enumerate(edges):
                if any(g.nodes[n].get('terminal_only',False) and n not in {c['source'],c['target']} for n in [a,b]):
                    high_bounds[E+2*E*k+2*i:E+2*E*k+2*i+2]=0.
        for i,(a,b) in enumerate(edges):
            if _edge(a,b) in mandatory:low_bounds[i]=1.
        answer=milp(costs/scale,integrality=integrality,bounds=Bounds(low_bounds,high_bounds),
            constraints=LinearConstraint(matrix.tocsc(),lo,hi),options={'time_limit':max(.01,time_limit-(time.monotonic()-start)),'mip_rel_gap':1e-6})
        solver_status=int(answer.status)
        if answer.x is not None:
            h=nx.Graph();h.add_nodes_from(nodes)
            for i,(a,b) in enumerate(edges):
                if answer.x[i]>.5:h.add_edge(a,b,**g[a][b])
            if all(nx.has_path(h,c['source'],c['target']) for c in contracts.values()):
                # Respect terminal barriers again during extraction, independently
                # of continuous flow values on the activated carrier subgraph.
                paths={}
                for k,c in contracts.items():
                    allowed=[n for n in h if not g.nodes[n].get('terminal_only',False) or n in {c['source'],c['target']}]
                    paths[k]=nx.shortest_path(h.subgraph(allowed),c['source'],c['target'],weight='length_m')
                candidate=measure_pair_paths(g,contracts,paths,civil_per_m=civil_per_m,chamber_each=chamber_each)
                if candidate['total_cost']<best['total_cost']-1e-7:best=candidate
                witness=float(answer.fun)*scale
                if answer.status==0 and math.isclose(best['total_cost'],witness,abs_tol=.01,rel_tol=1e-7):status='FINITE_PAIR_GRAPH_OPTIMAL'
        raw_bound=getattr(answer,'mip_dual_bound',None)
        if raw_bound is not None and math.isfinite(raw_bound):
            bound=float(raw_bound)*scale
            if bound<=best['total_cost']+.01:gap=max(0.,(best['total_cost']-bound)/max(1.,best['total_cost']))
            else:raise ValueError('PAIR_BOUND_EXCEEDS_AUDITED_INCUMBENT')
    else:status='SIZE_LIMIT_AUDITED_JOINT_HEURISTIC'
    assert best['total_cost']<=baseline['total_cost']+1e-5
    best.update(status=status,baseline_checked=True,baseline_cost=baseline['total_cost'],
        baseline_retained=best['paths']==baseline['paths'],solver_status=solver_status,solver_lower_bound=bound,
        solver_gap=gap,solver_objective=witness,elapsed_s=time.monotonic()-start,model_variables=size,
        geometry_graph_nodes=len(nodes),geometry_graph_edges=E)
    return best
