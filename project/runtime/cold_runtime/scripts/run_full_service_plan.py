"""Timed, logged complete-demand portfolio; preserve each evaluated candidate."""
from copy import deepcopy
import argparse
import json
from pathlib import Path
import sys
import time
import traceback

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from scripts.investigate_plan_service import dump,sha
from cad2gis.design.full_service_candidates import build_candidate,verify_and_quote


def run(repo,output):
    base=repo/'project/data/output/local_confidential/plugin_demo_analysis'
    read=lambda p:json.loads(p.read_text(encoding='utf8'))
    audit_root=output/'source-audit' if (output/'source-audit').exists() else output.parent/'source-audit'
    original=read(audit_root/'original-records.json');audit=read(audit_root/'manual-building-audit.json')
    profile_path=base/'g48_manual_site_field_convergence_20261031/final-records-04/source-field-profile.json'
    profile=read(profile_path);pins=read(audit_root/'source-pins.json')
    surface_path=base/'g56_constructible_20261101/alignment/COST/static-catalog.json'
    surface=read(surface_path)['access_evidence']['__surface__'];roofs=surface['roofs']
    if isinstance(roofs,dict):roofs=list(roofs.values())
    pins[str(surface_path)]=sha(surface_path)
    for name in ['full_service_plan.py','full_service_candidates.py','full_service_geometry.py','eight_layer_output.py','design_field_convergence.py']:
        path=WORK/'cad2gis/design'/name;pins[str(path)]=sha(path)
    pins[str(Path(__file__))]=sha(Path(__file__))
    assert all(sha(p)==s for p,s in pins.items()),'SOURCE_PIN'
    started=time.monotonic();portfolio=[];cases={}
    def progress(**r):
        r['elapsed_s']=round(time.monotonic()-started,2)
        with (output/'progress.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(r,ensure_ascii=True)+'\n')
        print(json.dumps(r,ensure_ascii=True),flush=True)
    for parent_mode in ['COST','LENGTH']:
        parent_path=base/'g57_joint_physical_20261102/v3'/parent_mode/'records/design-records.json'
        parent=read(parent_path);pins[str(parent_path)]=sha(parent_path)
        for policy in ['SOURCE_TERMINALS','MIN_PORTS','ALL12','MANUAL_LAYOUT']:
            for contract in [False,True]:
                key=parent_mode+'-'+policy+('-PRUNED' if contract else '-RETAINED')
                folder=output/'portfolio'/key;folder.mkdir(parents=True,exist_ok=False)
                progress(phase='CANDIDATE_START',candidate=key)
                try:
                    package,choices=build_candidate(parent,original,audit,profile,box_policy=policy,contract_bpe=contract,building_roofs=roofs)
                    quote=verify_and_quote(package)
                    package['full_service_contract'].update(candidate_id=key,source_parent=str(parent_path),
                        verified_quote=deepcopy(quote),new_geometry_proof_scope='FULL_SERVICE_SAVED_RECORD_REPLAY')
                    dump(folder/'design-records.json',package);dump(folder/'choices.json',choices);dump(folder/'verification.json',quote)
                    row=dict(candidate=key,status='PASS',quote=quote);cases[key]=folder
                    progress(phase='CANDIDATE_PASS',candidate=key,pbo=quote['pbo_count'],bpe=quote['bpe_count'],
                        cable_m=quote['cable_m'],cost=quote['total_mad_with_10percent'])
                except Exception as error:
                    row=dict(candidate=key,status='REJECTED',error=str(error));dump(folder/'rejection.json',row)
                    (folder/'traceback.txt').write_text(traceback.format_exc(),encoding='utf8')
                    progress(phase='CANDIDATE_REJECTED',candidate=key,error=str(error))
                portfolio.append(row);dump(output/'portfolio.json',portfolio)
    valid=[r for r in portfolio if r['status']=='PASS']
    if not valid:raise ValueError('NO_FULL_SERVICE_FEASIBLE_CANDIDATE')
    selection={};confirmed=[r for r in valid if '-SOURCE_TERMINALS-' in r['candidate']]
    if not confirmed:raise ValueError('NO_SOURCE_TERMINAL_CANDIDATE')
    for mode in ['COST','LENGTH']:
        # No price is used to choose LENGTH, even when geometric lengths tie.
        objective=(lambda r:(r['quote']['total_mad_with_10percent'],r['quote']['length_objective_m'],r['candidate'])) if mode=='COST' else (
            lambda r:(r['quote']['length_objective_m'],r['quote']['pbo_ports'],r['quote']['pbo_count'],r['candidate']))
        winner=min(confirmed,key=objective);target=output/mode;target.mkdir(exist_ok=False)
        package=read(cases[winner['candidate']]/'design-records.json')
        replay=verify_and_quote(package)
        if replay!=winner['quote']:raise ValueError('SAVED_FULL_SERVICE_REPLAY')
        dump(target/'design-records.json',package);dump(target/'verification.json',replay)
        dump(target/'choices.json',read(cases[winner['candidate']]/'choices.json'))
        selection[mode]=dict(candidate=winner['candidate'],quote=replay,records=str(target/'design-records.json'))
        progress(phase='SELECTED_AND_REPLAYED',mode=mode,candidate=winner['candidate'])
    assert all(sha(p)==s for p,s in pins.items()),'SOURCE_CHANGED'
    dump(output/'source-and-code-pins.json',pins);dump(output/'selection.json',selection)
    dump(output/'conditional-selection.json',{mode:min(valid,key=(lambda r:(r['quote']['total_mad_with_10percent'],r['candidate'])) if mode=='COST' else (lambda r:(r['quote']['length_objective_m'],r['candidate']))) for mode in ['COST','LENGTH']})
    progress(phase='PORTFOLIO_FINISHED',feasible=len(valid),evaluated=len(portfolio))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();run(a.repo,a.output)
