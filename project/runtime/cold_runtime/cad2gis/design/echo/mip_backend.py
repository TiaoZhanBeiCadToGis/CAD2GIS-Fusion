"""Documented standalone HiGHS interface with independently checked MIP starts."""
import math
from types import SimpleNamespace
from pathlib import Path

import numpy as np
from scipy.sparse import coo_array


def solve_mip(model, *, time_limit, start=None, relative_gap=0., log_file=None):
    import highspy
    if not math.isfinite(time_limit) or time_limit<=0 or not 0<=relative_gap<1:
        raise ValueError('MIP_OPTIONS')
    n=len(model.costs);types=np.asarray(model.integrality,dtype=np.int32)
    if start is not None:
        start=np.asarray(start,dtype=float)
        if (start.shape!=(n,) or not np.isfinite(start).all() or (start< -1e-6).any()
            or (start>np.asarray(model.upper)+1e-6).any()
            or (np.abs(start[types==1]-np.rint(start[types==1]))>1e-6).any()):
            raise ValueError('MIP_START_BOUNDS_OR_INTEGRALITY')
        for terms,low,high in zip(model.rows,model.low,model.high):
            value=sum(start[i]*v for i,v in terms.items())
            if value<low-1e-5 or value>high+1e-5:raise ValueError('MIP_START_ROW')
    rr=[];cc=[];vv=[]
    for r,terms in enumerate(model.rows):
        for c,v in terms.items():rr.append(r);cc.append(c);vv.append(v)
    a=coo_array((np.asarray(vv,dtype=float),(rr,cc)),shape=(len(model.rows),n)).tocsc()
    lp=highspy.HighsLp();lp.num_col_=n;lp.num_row_=len(model.rows)
    lp.col_cost_=np.asarray(model.costs,dtype=float);lp.col_lower_=np.zeros(n);lp.col_upper_=np.asarray(model.upper,dtype=float)
    lp.row_lower_=np.asarray(model.low);lp.row_upper_=np.asarray(model.high)
    lp.integrality_=[highspy.HighsVarType.kInteger if t else highspy.HighsVarType.kContinuous for t in types]
    lp.a_matrix_.format_=highspy.MatrixFormat.kColwise
    lp.a_matrix_.start_=a.indptr.astype(np.int32);lp.a_matrix_.index_=a.indices.astype(np.int32);lp.a_matrix_.value_=a.data
    h=highspy.Highs();h.setOptionValue('output_flag',bool(log_file));h.setOptionValue('log_to_console',False)
    messages=[]
    # Native Windows log-file opening does not reliably accept UTF-8 project
    # paths. Capture documented Python logging events and write with pathlib.
    if log_file:h.cbLogging.subscribe(lambda event:messages.append(event.message))
    h.setOptionValue('time_limit',float(time_limit));h.setOptionValue('mip_rel_gap',float(relative_gap))
    h.setOptionValue('random_seed',0);h.setOptionValue('threads',1)
    if h.passModel(lp)!=highspy.HighsStatus.kOk:raise ValueError('MIP_MODEL_REJECTED')
    if start is not None:
        sol=highspy.HighsSolution();sol.col_value=start;sol.value_valid=True
        if h.setSolution(sol)!=highspy.HighsStatus.kOk:raise ValueError('MIP_START_REJECTED')
    h.run();status=h.getModelStatus();info=h.getInfo();sol=h.getSolution()
    if log_file:Path(log_file).write_text(''.join(messages),encoding='utf-8')
    state=0 if status==highspy.HighsModelStatus.kOptimal else 2 if status==highspy.HighsModelStatus.kInfeasible else 1
    feasible=info.primal_solution_status==highspy.SolutionStatus.kSolutionStatusFeasible
    return SimpleNamespace(status=state,x=np.asarray(sol.col_value) if feasible else None,
        fun=info.objective_function_value if feasible else None,mip_dual_bound=info.mip_dual_bound,
        mip_gap=info.mip_gap,mip_node_count=info.mip_node_count,message=h.modelStatusToString(status),
        mip_start_submitted=start is not None,solver_version=h.version(),elapsed_s=h.getRunTime())
