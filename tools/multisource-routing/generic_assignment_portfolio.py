"""Compare only complete verified PM-assignment designs for each actual goal."""
from copy import deepcopy
import math
from pathlib import Path
from generic_project_import import read,write,sha


def select_portfolio(candidates,destination,*,expected_demand,expected_scope='FULL_NETWORK_STRICT',
                     expected_currency=None,expected_context_sha256=None):
    destination=Path(destination);ledger=[];accepted={mode:[]for mode in ('COST','LENGTH')}
    for source in candidates:
        row=deepcopy(source);row['goals']={}
        if row.get('status')=='PASS':
            for mode in accepted:
                try:
                    folder=Path(row['solver_directory'])/'delivery'/mode
                    proof=read(folder/'solver-proof.json');account=read(folder/'accounting.json')
                    if proof.get('status')!='PASS' or proof.get('geometry_rechecked')is not True:
                        raise ValueError('FULL_REPLAY_VERIFICATION_REQUIRED')
                    if list(proof.get('complete_demand',[]))!=list(expected_demand):raise ValueError('COMPLETE_DEMAND_CHANGED')
                    if account.get('estimate_scope','FULL_NETWORK_STRICT')!=expected_scope:
                        raise ValueError('DESIGN_ESTIMATE_SCOPE_CHANGED')
                    if expected_currency is not None and account.get('currency')!=expected_currency:
                        raise ValueError('DESIGN_ESTIMATE_CURRENCY_CHANGED')
                    if expected_context_sha256 is not None and account.get('source_upstream_context',{}).get('context_sha256')!=expected_context_sha256:
                        raise ValueError('SOURCE_UPSTREAM_CONTEXT_CHANGED')
                    from generic_upstream_contract import PLANNED_SCOPE
                    if expected_scope==PLANNED_SCOPE:
                        from generic_upstream_package import validate_upstream_package
                        from generic_source_context import context_sha256
                        package=read(folder/'design-records.json')
                        if validate_upstream_package(package).get('status')!='PASS':raise ValueError('FULL_NETWORK_UPSTREAM_REQUIRED')
                        if account.get('planned_upstream_contract_sha256')!=context_sha256(package['planned_upstream_contract']):
                            raise ValueError('FULL_NETWORK_UPSTREAM_CONTRACT_CHANGED')
                    value=account['length_objective_m']if mode=='LENGTH'else account.get('total_cost',account.get('total_mad'))
                    if type(value)not in(int,float)or not math.isfinite(value)or value<0:raise ValueError('INVALID_FULL_OBJECTIVE')
                    files={p.name:sha(p)for p in folder.glob('*.json')}
                    if 'design-records.json'not in files:raise ValueError('FINAL_PACKAGE_MISSING')
                    item=dict(assignment_id=row['id'],directory=str(folder),value=value,accounting=account,
                        files_sha256=files,assignment_proof=row.get('assignment_proof',{}))
                    accepted[mode].append(item);row['goals'][mode]=dict(status='PASS',objective=value,files_sha256=files)
                except (ValueError,KeyError,OSError,TypeError)as error:
                    row['goals'][mode]=dict(status='REJECTED',error=str(error))
            if not any(g['status']=='PASS'for g in row['goals'].values()):row['status']='REJECTED'
        ledger.append(row)
    # Select both before publishing either. A failed portfolio has no winner.
    winners={}
    for mode,rows in accepted.items():
        if not rows:raise ValueError('NO_VERIFIED_PM_ASSIGNMENT:'+mode)
        winners[mode]=min(rows,key=lambda r:(r['value'],r['assignment_id']))
    for mode,winner in winners.items():
        source=Path(winner['directory']);target=destination/'delivery'/mode
        for name,digest in winner['files_sha256'].items():
            if sha(source/name)!=digest:raise ValueError('PM_ASSIGNMENT_DELIVERY_CHANGED:'+name)
            write(target/name,read(source/name))
        proof=read(target/'solver-proof.json')
        proof['pm_assignment']=dict(winner['assignment_proof'],assignment_id=winner['assignment_id'],
            selection_basis='COMPLETE_COST'if mode=='COST'else 'PRICE_FREE_CABLE_PLUS_UNION_INFRA_LENGTH',
            source_directory=str(source),source_files_sha256=winner['files_sha256'],global_optimum_claimed=False)
        write(target/'solver-proof.json',proof)
        write(target/'pm-assignment.json',proof['pm_assignment'])
        write(target/'selection.json',dict(winner=winner,feasible_assignments=len(accepted[mode]),
            source_assignment_candidate_retained=any(r['id']=='BASELINE'for r in candidates),global_optimum_claimed=False))
    write(destination/'pm-assignment-portfolio.json',dict(candidates=ledger,winners=winners,
        estimate_scope=expected_scope,currency=expected_currency,source_upstream_context_sha256=expected_context_sha256,
        baseline_retained=any(r['id']=='BASELINE'for r in candidates),
        route_distance_used_for_proposals_only=True,source_records_modified=False,global_optimum_claimed=False))
    return winners
