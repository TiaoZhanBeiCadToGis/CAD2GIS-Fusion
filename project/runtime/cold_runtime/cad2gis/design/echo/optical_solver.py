"""Cable endpoint choices on a FIXED carrier scope, never road-fork splice inference."""

import math
from collections import defaultdict

import numpy as np

from cad2gis.scene.models import fingerprint

from .optical_models import OpticalProblem, OpticalResult, OpticalSolution
from .optical_verify import verify_optical
from .solver import _Model


def solve_optical(problem, *, time_limit=30.0, seeds=()):
    problem=OpticalProblem.model_validate(problem.to_record())
    if (isinstance(time_limit,bool) or not isinstance(time_limit,(int,float))
            or not math.isfinite(time_limit) or not 0<time_limit<=1800):raise ValueError('OPTICAL_TIME_LIMIT')
    if len(seeds)>8:raise ValueError('OPTICAL_SEED_LIMIT')
    valid=[]
    for seed in seeds:
        seed=OpticalSolution.model_validate(seed.to_record())
        if verify_optical(problem,seed).status!='PASS':raise ValueError('OPTICAL_SEED_INVALID')
        valid.append(seed)
    best_seed=min(valid,key=lambda s:s.total_cost) if valid else None
    model=build_optical_model(problem)
    constant=sum(c.fixed_cost for c in problem.carriers)
    if best_seed:
        model.row({i:cost for i,cost in enumerate(model.costs) if cost},high=best_seed.total_cost-constant+1e-6)
    result=model.solve(float(time_limit))
    return _extract_optical_result(problem,model,result,constant,best_seed)


def build_optical_model(problem, *, continuous_auxiliaries=False):
    """Shared connectivity/capacity constraints; caller supplies civil objective."""
    model=_Model();total=sum(problem.demands.values());n=len(problem.nodes)
    ranks={node:model.var(('optical-rank',node),upper=n-1,integer=not continuous_auxiliaries) for node in problem.nodes}
    model.row({ranks[problem.root]:1},low=0,high=0)
    devices={};cables={};incoming=defaultdict(dict);outgoing=defaultdict(dict)
    balance={node:{} for node in problem.nodes};usage=defaultdict(dict);branch_flow=defaultdict(dict)
    for node in problem.candidate_branches:
        variables={s.spec_id:model.var(('optical-device',node,s.spec_id),s.cost) for s in problem.rules.branch_specs}
        devices[node]=variables;model.row({i:1 for i in variables.values()},high=1)
        if node in problem.fixed_branches:
            for spec,i in variables.items():
                value=int(spec==problem.fixed_branches[node]);model.row({i:1},low=value,high=value)
    for arc in problem.arcs:
        variables={s.spec_id:model.var(('optical-cable',arc.arc_id,s.spec_id),
            arc.length_m*s.cost+problem.rules.cable_install_cost) for s in problem.rules.cable_specs}
        cables[arc.arc_id]=variables;model.row({i:1 for i in variables.values()},high=1)
        if arc.arc_id in problem.fixed_cables:
            for spec,i in variables.items():
                value=int(spec==problem.fixed_cables[arc.arc_id]);model.row({i:1},low=value,high=value)
        flow=model.var(('optical-flow',arc.arc_id),upper=total,integer=not continuous_auxiliaries)
        if arc.arc_id in problem.fixed_cable_loads:
            load=problem.fixed_cable_loads[arc.arc_id];model.row({flow:1},low=load,high=load)
        terms={flow:1,**{i:-s.capacity for s in problem.rules.cable_specs for i in [variables[s.spec_id]]}}
        model.row(terms,high=0);model.row({flow:-1,**{i:1 for i in variables.values()}},high=0)
        incoming[arc.to_node].update({i:1 for i in variables.values()})
        outgoing[arc.from_node].update({i:1 for i in variables.values()})
        balance[arc.from_node][flow]=1;balance[arc.to_node][flow]=-1
        branch_flow[arc.to_node][flow]=1
        for c in arc.carriers:usage[c][flow]=1
        model.row({ranks[arc.to_node]:1,ranks[arc.from_node]:-1,
                   **{i:-n for i in variables.values()}},low=1-n)
    model.row(outgoing[problem.root],low=1,high=problem.rules.root_outlets)
    for node in problem.demands:model.row(incoming[node],low=1,high=1)
    for node,variables in devices.items():
        model.row({**incoming[node],**{i:-1 for i in variables.values()}},low=0,high=0)
        model.row({**outgoing[node],**{i:-2 for i in variables.values()}},low=0)
        model.row({**outgoing[node],**{i:-problem.rules.branch_outlets for i in variables.values()}},high=0)
        model.row({**branch_flow[node],**{variables[s.spec_id]:-s.capacity for s in problem.rules.branch_specs}},high=0)
    for node in problem.nodes:
        value=total if node==problem.root else -problem.demands.get(node,0)
        model.row(balance[node],low=value,high=value)
    for c in problem.carriers:model.row(usage[c.carrier_id],high=c.capacity)
    return model


def _extract_optical_result(problem,model,result,constant,best_seed):
    bound=getattr(result,'mip_dual_bound',None)
    lower=float(bound)+constant if bound is not None and math.isfinite(bound) else None
    def gap(cost):
        if lower is None:return None
        if cost>0:return max(0.0,(cost-lower)/cost)
        return 0.0 if lower>=0 else None
    if result.status==2:
        if best_seed:raise ValueError('OPTICAL_SOLVER_SEED_INCONSISTENT')
        return OpticalResult(status='INFEASIBLE')
    if result.status not in {0,1} or result.x is None:
        if result.status==1 and best_seed:
            best_seed=best_seed.model_copy(update={'optimality_scope':'VERIFIED_HEURISTIC_INCUMBENT',
                'lower_bound':lower,'relative_gap':gap(best_seed.total_cost)})
            output=OpticalResult(status='FEASIBLE_LIMIT',solution=best_seed)
            output.missing_items.append('OPTICAL_VERIFIED_SEED_USED');return output
        return OpticalResult(status='LIMITED' if result.status==1 else 'ERROR')
    if any(not math.isfinite(float(x)) or abs(x-round(x))>1e-5 for x in result.x):
        raise ValueError('OPTICAL_NONINTEGRAL_INCUMBENT')
    values=np.rint(result.x).astype(np.int64);chosen_devices={};chosen_cables={};flows={}
    for key,i in model.keys.items():
        if key[0]=='optical-device' and values[i]:chosen_devices[key[1]]=key[2]
        if key[0]=='optical-cable' and values[i]:chosen_cables[key[1]]=key[2]
    for key in chosen_cables:flows[key]=int(values[model.keys['optical-flow',key]])
    cost=float(result.fun)+constant
    solution=OpticalSolution(problem_digest=fingerprint(problem),devices=chosen_devices,cables=chosen_cables,
        cable_loads=flows,total_cost=cost,
        optimality_scope='FINITE_FIXED_CARRIER_MODEL' if result.status==0 else 'TIME_LIMIT_INCUMBENT',
        lower_bound=lower,relative_gap=gap(cost))
    verdict=verify_optical(problem,solution)
    if verdict.status!='PASS':raise ValueError('OPTICAL_ORACLE_REJECTED:'+','.join(verdict.conflicts))
    return OpticalResult(status='OPTIMAL' if result.status==0 else 'FEASIBLE_LIMIT',solution=solution)
