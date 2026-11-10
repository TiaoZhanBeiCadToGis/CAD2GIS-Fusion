"""Joint optical choices and shared civil activation on a finite survey graph.

Old OpticalProblem serialization and its fixed-scope witness remain unchanged.
The actual selected-carrier budget is separate and independently recomputed.
"""
import math
from collections import Counter,defaultdict

import numpy as np

from cad2gis.scene.models import fingerprint
from .optical_models import OpticalProblem,OpticalSolution
from .optical_solver import build_optical_model
from .optical_verify import check_optical_decisions,verify_optical
from .solver import _Model


def measure_shared_optical(problem,devices,cables,*,chamber_each):
    problem=OpticalProblem.model_validate(problem.to_record())
    if isinstance(chamber_each,bool) or not math.isfinite(chamber_each) or chamber_each<0:
        raise ValueError('SHARED_CHAMBER_PRICE')
    check=check_optical_decisions(problem,devices=devices,cables=cables)
    if check.status!='PASS':raise ValueError('SHARED_OPTICAL_INVALID:'+','.join(check.conflicts))
    arcs={a.arc_id:a for a in problem.arcs};carriers={c.carrier_id:c for c in problem.carriers}
    selected=sorted({c for a in cables for c in arcs[a].carriers});degree=Counter()
    for c in selected:degree.update([carriers[c].from_node,carriers[c].to_node])
    chambers=sorted(({n for n,d in degree.items() if d>=3}|set(devices))-{problem.root})
    cs={s.spec_id:s.cost for s in problem.rules.cable_specs}
    bs={s.spec_id:s.cost for s in problem.rules.branch_specs}
    civil=sum(carriers[c].fixed_cost for c in selected)
    cable=sum(arcs[a].length_m*cs[s]+problem.rules.cable_install_cost for a,s in cables.items())
    device=sum(bs[s] for s in devices.values());pits=len(chambers)*chamber_each
    return dict(selected_carriers=selected,chambers=chambers,civil_m=sum(carriers[c].length_m for c in selected),
        cable_m=sum(arcs[a].length_m for a in cables),civil_cost=civil,cable_cost=cable,
        bpe_cost=device,chamber_cost=pits,total_cost=civil+cable+device+pits,
        carrier_loads=check.carrier_loads,cable_loads=check.cable_loads)


def make_shared_seed(problem,devices,cables,*,chamber_each):
    budget=measure_shared_optical(problem,devices,cables,chamber_each=chamber_each)
    check=check_optical_decisions(problem,devices=devices,cables=cables)
    witness=OpticalSolution(problem_digest=fingerprint(problem),devices=devices,cables=cables,
        cable_loads=check.cable_loads,total_cost=check.total_cost,optimality_scope='VERIFIED_HEURISTIC_INCUMBENT')
    return dict(solution=witness.to_record(),budget=budget)


def solve_shared_optical(problem,*,chamber_each,time_limit=30.,seeds=(),backend='scipy',log_file=None):
    problem=OpticalProblem.model_validate(problem.to_record())
    if isinstance(time_limit,bool) or not math.isfinite(time_limit) or not 0<time_limit<=1800:
        raise ValueError('SHARED_TIME_LIMIT')
    if isinstance(chamber_each,bool) or not math.isfinite(chamber_each) or chamber_each<0:
        raise ValueError('SHARED_CHAMBER_PRICE')
    if len(seeds)>8:raise ValueError('SHARED_SEED_LIMIT')
    valid=[]
    for row in seeds:
        witness=OpticalSolution.model_validate(row['solution'])
        if verify_optical(problem,witness).status!='PASS':raise ValueError('SHARED_SEED_BINDING')
        seed=make_shared_seed(problem,witness.devices,witness.cables,chamber_each=chamber_each)
        if row['budget']!=seed['budget']:raise ValueError('SHARED_SEED_BUDGET')
        valid.append(seed)
    best=min(valid,key=lambda s:s['budget']['total_cost']) if valid else None
    baseline=best
    if backend not in {'scipy','highspy'}:raise ValueError('SHARED_BACKEND')
    model=build_optical_model(problem,continuous_auxiliaries=backend=='highspy');arcs={a.arc_id:a for a in problem.arcs}
    arc_vars={a:[i for k,i in model.keys.items() if k[0]=='optical-cable' and k[1]==a] for a in arcs}
    users=defaultdict(list)
    for a in problem.arcs:
        for c in a.carriers:users[c].extend(arc_vars[a.arc_id])
    selected={};incident=defaultdict(list)
    for c in problem.carriers:
        i=model.var(('shared-carrier',c.carrier_id),c.fixed_cost);selected[c.carrier_id]=i
        incident[c.from_node].append(i);incident[c.to_node].append(i)
        for v in users[c.carrier_id]:model.row({v:1,i:-1},high=0)
        model.row({i:1,**{v:-1 for v in users[c.carrier_id]}},high=0)
    for node,variables in incident.items():
        host=[i for k,i in model.keys.items() if k[0]=='optical-device' and k[1]==node]
        if node==problem.root or (len(variables)<3 and not host):continue
        z=model.var(('shared-chamber',node),chamber_each)
        model.row({**{v:1 for v in variables},z:-max(1,len(variables)-2)},high=2)
        model.row({**{v:1 for v in variables},z:-3,**{v:3 for v in host}},low=0)
        for v in host:model.row({v:1,z:-1},high=0)
    if best:model.row({i:c for i,c in enumerate(model.costs) if c},high=best['budget']['total_cost']+1e-6)
    if backend=='highspy':
        from .mip_backend import solve_mip
        start=shared_start_vector(problem,model,best) if best else None
        answer=solve_mip(model,time_limit=float(time_limit),start=start,log_file=log_file)
    else:answer=model.solve(float(time_limit))
    lower=getattr(answer,'mip_dual_bound',None)
    lower=float(lower) if lower is not None and math.isfinite(lower) else None
    candidate=None
    if answer.status in {0,1} and answer.x is not None:
        if any(not math.isfinite(float(x)) or (model.integrality[i] and abs(x-round(x))>1e-5) for i,x in enumerate(answer.x)):raise ValueError('SHARED_NONINTEGRAL')
        values=np.rint(answer.x).astype(np.int64)
        devices={k[1]:k[2] for k,i in model.keys.items() if k[0]=='optical-device' and values[i]}
        cables={k[1]:k[2] for k,i in model.keys.items() if k[0]=='optical-cable' and values[i]}
        candidate=make_shared_seed(problem,devices,cables,chamber_each=chamber_each)
        if not math.isclose(candidate['budget']['total_cost'],float(answer.fun),abs_tol=1e-4,rel_tol=1e-8):
            raise ValueError('SHARED_OBJECTIVE_MISMATCH')
        if best is None or candidate['budget']['total_cost']<best['budget']['total_cost']-1e-6:best=candidate
    if answer.status==2 and baseline is not None:raise ValueError('SHARED_SEED_INCONSISTENT')
    if best and lower is not None and lower>best['budget']['total_cost']+1e-4:raise ValueError('SHARED_INVALID_BOUND')
    return dict(status=('OPTIMAL' if answer.status==0 else 'FEASIBLE_LIMIT') if best else
        ('INFEASIBLE' if answer.status==2 else 'LIMITED'),solution=best['solution'] if best else None,
        budget=best['budget'] if best else None,lower_bound=lower,
        relative_gap=max(0.,(best['budget']['total_cost']-lower)/max(1.,best['budget']['total_cost'])) if best and lower is not None else None,
        baseline_retained=bool(valid) and best['solution']==valid[0]['solution'],
        verified_seed_retained=baseline is not None and best['solution']==baseline['solution'],
        selected_seed_index=next((i for i,s in enumerate(valid) if best and best['solution']==s['solution']),None),
        solver_has_incumbent=answer.x is not None,
        mip_start_submitted=getattr(answer,'mip_start_submitted',False),integer_variables=sum(model.integrality),
        solver_message=getattr(answer,'message',None),solver_elapsed_s=getattr(answer,'elapsed_s',None),
        solver_nodes=getattr(answer,'mip_node_count',None),solver_version=getattr(answer,'solver_version',None),
        solver_status=int(answer.status),model_variables=len(model.costs),global_optimum_claimed=False,
        optimality_scope='FINITE_OPTICAL_PATH_CATALOG',construction_grade=False,g3_transfer_ready=False)


def shared_start_vector(problem,model,seed):
    """Complete a checked rooted topology with exact loads, depths and supports."""
    solution=seed['solution'];budget=seed['budget'];depth={problem.root:0};arcs={a.arc_id:a for a in problem.arcs}
    pending=set(solution['cables'])
    while pending:
        ready=[a for a in pending if arcs[a].from_node in depth]
        if not ready:raise ValueError('MIP_START_NOT_ROOTED')
        for a in ready:depth[arcs[a].to_node]=depth[arcs[a].from_node]+1;pending.remove(a)
    values=np.zeros(len(model.costs))
    for k,i in model.keys.items():
        if k[0]=='optical-rank':values[i]=depth.get(k[1],0)
        elif k[0]=='optical-flow':values[i]=solution['cable_loads'].get(k[1],0)
        elif k[0]=='optical-device':values[i]=solution['devices'].get(k[1])==k[2]
        elif k[0]=='optical-cable':values[i]=solution['cables'].get(k[1])==k[2]
        elif k[0]=='shared-carrier':values[i]=k[1] in budget['selected_carriers']
        elif k[0]=='shared-chamber':values[i]=k[1] in budget['chambers']
    return values
