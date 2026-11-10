"""Independent rooted-cable arithmetic and bounded exhaustive optical oracle."""

import math
from collections import defaultdict, deque
from itertools import product

from cad2gis.scene.models import fingerprint

from .optical_models import OpticalCheck, OpticalProblem, OpticalResult, OpticalSolution


def _check(problem, devices, cables):
    branches=set(problem.candidate_branches);arcs={a.arc_id:a for a in problem.arcs}
    bs={s.spec_id:s for s in problem.rules.branch_specs};cs={s.spec_id:s for s in problem.rules.cable_specs}
    errors=[]
    if any(k not in branches or v not in bs for k,v in devices.items()):errors.append('OPTICAL_DEVICE_SPECIFICATION')
    if any(k not in arcs or v not in cs for k,v in cables.items()):errors.append('OPTICAL_CABLE_SPECIFICATION')
    if any(devices.get(k)!=v for k,v in problem.fixed_branches.items()):errors.append('OPTICAL_FIXED_BRANCH')
    if any(cables.get(k)!=v for k,v in problem.fixed_cables.items()):errors.append('OPTICAL_FIXED_CABLE')
    if errors:return OpticalCheck(status='FAIL',conflicts=errors)
    incoming=defaultdict(list);outgoing=defaultdict(list)
    for key in cables:
        arc=arcs[key];incoming[arc.to_node].append(key);outgoing[arc.from_node].append(key)
    if incoming[problem.root] or not 1<=len(outgoing[problem.root])<=problem.rules.root_outlets:
        errors.append('OPTICAL_ROOT_OUTLETS')
    for node in problem.demands:
        if len(incoming[node])!=1 or outgoing[node]:errors.append('OPTICAL_TERMINAL_COVERAGE')
    for node in branches:
        if node in devices:
            if len(incoming[node])!=1 or not 2<=len(outgoing[node])<=problem.rules.branch_outlets:
                errors.append('OPTICAL_BRANCH_DEGREE')
        elif incoming[node] or outgoing[node]:errors.append('OPTICAL_SPLICE_DEVICE_REQUIRED')
    if errors:return OpticalCheck(status='FAIL',conflicts=sorted(set(errors)))
    order=[];seen={problem.root};queue=deque([problem.root])
    while queue:
        node=queue.popleft();order.append(node)
        for key in outgoing[node]:
            child=arcs[key].to_node
            if child in seen:return OpticalCheck(status='FAIL',conflicts=['OPTICAL_LOGICAL_CYCLE'])
            seen.add(child);queue.append(child)
    if seen!={problem.root,*problem.demands,*devices}:
        return OpticalCheck(status='FAIL',conflicts=['OPTICAL_NOT_ROOTED'])
    totals=dict(problem.demands);loads={};usage=defaultdict(int)
    for node in reversed(order):
        total=totals.get(node,0)
        if node in devices and (total<=0 or total>bs[devices[node]].capacity):errors.append('OPTICAL_BRANCH_CAPACITY')
        for key in incoming[node]:
            loads[key]=total;arc=arcs[key];totals[arc.from_node]=totals.get(arc.from_node,0)+total
            if not 0<total<=cs[cables[key]].capacity:errors.append('OPTICAL_CABLE_CAPACITY')
            for carrier in arc.carriers:usage[carrier]+=total
    if totals.get(problem.root)!=sum(problem.demands.values()):errors.append('OPTICAL_DEMAND_CONSERVATION')
    if any(loads.get(k)!=v for k,v in problem.fixed_cable_loads.items()):errors.append('OPTICAL_FIXED_CABLE_LOAD')
    for c in problem.carriers:
        if usage[c.carrier_id]>c.capacity:errors.append('OPTICAL_SHARED_CARRIER_CAPACITY')
    cost=sum(c.fixed_cost for c in problem.carriers)+sum(bs[s].cost for s in devices.values())
    cost+=sum(arcs[k].length_m*cs[s].cost+problem.rules.cable_install_cost for k,s in cables.items())
    return OpticalCheck(status='FAIL' if errors else 'PASS',conflicts=sorted(set(errors)),
                        cable_loads=loads,carrier_loads=dict(usage),total_cost=float(cost))


def check_optical_decisions(problem, *, devices, cables):
    problem=OpticalProblem.model_validate(problem.to_record())
    return _check(problem,devices,cables)


def verify_optical(problem, solution):
    try:
        problem=OpticalProblem.model_validate(problem.to_record())
        solution=OpticalSolution.model_validate(solution.to_record())
        verdict=_check(problem,solution.devices,solution.cables)
        if solution.problem_digest!=fingerprint(problem):verdict.conflicts.append('OPTICAL_PROBLEM_BINDING')
        if verdict.status=='PASS':
            if solution.cable_loads!=verdict.cable_loads:verdict.conflicts.append('OPTICAL_LOAD_MISMATCH')
            if not math.isclose(solution.total_cost,verdict.total_cost,rel_tol=1e-9,abs_tol=1e-6):
                verdict.conflicts.append('OPTICAL_COST_MISMATCH')
        verdict.status='FAIL' if verdict.conflicts else 'PASS'
        return verdict
    except (ValueError,TypeError,KeyError,AttributeError):
        return OpticalCheck(status='FAIL',conflicts=['OPTICAL_INVALID_RECORD'])


def enumerate_optical(problem, *, max_states=100000):
    problem=OpticalProblem.model_validate(problem.to_record())
    if type(max_states) is not int or not 1<=max_states<=1000000:raise ValueError('OPTICAL_ENUMERATION_LIMIT')
    choices=[[None,*(s.spec_id for s in problem.rules.branch_specs)] for _ in problem.candidate_branches]
    choices+=[[None,*(s.spec_id for s in problem.rules.cable_specs)] for _ in problem.arcs]
    if math.prod(map(len,choices))>max_states:return OpticalResult(status='LIMIT_EXCEEDED')
    best=None;examined=0;n=len(problem.candidate_branches)
    for values in product(*choices):
        examined+=1
        devices={k:s for k,s in zip(problem.candidate_branches,values[:n]) if s is not None}
        cables={a.arc_id:s for a,s in zip(problem.arcs,values[n:]) if s is not None}
        verdict=_check(problem,devices,cables)
        if verdict.status=='PASS' and (best is None or verdict.total_cost<best.total_cost):
            best=OpticalSolution(problem_digest=fingerprint(problem),devices=devices,cables=cables,
                cable_loads=verdict.cable_loads,total_cost=verdict.total_cost,optimality_scope='FINITE_FIXED_CARRIER_MODEL')
    return OpticalResult(status='OPTIMAL' if best else 'INFEASIBLE',solution=best,examined_states=examined)
