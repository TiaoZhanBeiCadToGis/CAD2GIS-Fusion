"""Bounded multi-pair MILP neighborhoods, audited on the whole network each time."""
import math,time
from itertools import pairwise
import networkx as nx
from .shared_civil_pairs import measure_pair_paths,optimize_pair_paths


def refine_pair_neighborhoods(g,contracts,paths,*,civil_per_m,chamber_each,time_limit=60.,group_size=8,max_groups=4):
    if (not math.isfinite(time_limit) or time_limit<=0 or isinstance(group_size,bool) or not 1<=group_size<=32
            or isinstance(max_groups,bool) or not 1<=max_groups<=32):raise ValueError('NEIGHBORHOOD_LIMIT')
    baseline=measure_pair_paths(g,contracts,paths,civil_per_m=civil_per_m,chamber_each=chamber_each)
    current=baseline;records=[];start=time.monotonic()
    # Nearby source ends form groups; sources from distinct PMs keep identity.
    ordered=sorted(contracts,key=lambda k:(contracts[k].get('kind','CABLE')!='CABLE',
        g.nodes[contracts[k]['source']]['xy'][0],g.nodes[contracts[k]['source']]['xy'][1],k))
    groups=[ordered[i:i+group_size] for i in range(0,len(ordered),group_size)]
    # Sample the full project rather than only its first street.
    if len(groups)>max_groups:groups=[groups[round(i*(len(groups)-1)/max(1,max_groups-1))] for i in range(max_groups)]
    for index,keys in enumerate(groups):
        remaining=time_limit-(time.monotonic()-start)
        if remaining<=.1:break
        selected=set(keys)
        paid={tuple(sorted((a,b))) for k,p in current['paths'].items() if k not in selected for a,b in pairwise(p)}
        paid.update(tuple(sorted(e)) for e in g.graph.get('mandatory_edges',[]))
        outside=nx.Graph();outside.add_edges_from(paid)
        local=g.copy();local.graph['mandatory_edges']=sorted(paid)
        for a,b,d in local.edges(data=True):
            if tuple(sorted((a,b))) in paid:d['civil_rate_override']=0.
        for n,d in local.nodes(data=True):
            if n in outside and outside.degree(n)>=3:d['chamber_exempt']=True
        subset={k:contracts[k] for k in keys};seed={k:current['paths'][k] for k in keys}
        solved=optimize_pair_paths(local,subset,seed,civil_per_m=civil_per_m,chamber_each=chamber_each,
            time_limit=max(.1,remaining/(len(groups)-index)))
        proposal={**current['paths'],**solved['paths']}
        candidate=measure_pair_paths(g,contracts,proposal,civil_per_m=civil_per_m,chamber_each=chamber_each)
        before=current['total_cost'];accepted=candidate['total_cost']<before-1e-6
        if accepted:current=candidate
        records.append(dict(contracts=keys,solver_status=solved['status'],local_gap=solved['solver_gap'],
            local_solver_status=solved['solver_status'],global_before=before,global_after=current['total_cost'],accepted=accepted))
    assert current['total_cost']<=baseline['total_cost']+1e-5
    current.update(status='AUDITED_JOINT_NEIGHBORHOODS',baseline_checked=True,baseline_cost=baseline['total_cost'],
        baseline_retained=current['paths']==baseline['paths'],neighborhoods=records,solver_gap=None,
        global_optimum_claimed=False,elapsed_s=time.monotonic()-start)
    return current
