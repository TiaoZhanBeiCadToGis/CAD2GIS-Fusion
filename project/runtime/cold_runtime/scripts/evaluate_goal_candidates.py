"""Bounded worker evaluates an explicit layout batch, retaining every result."""
import argparse
import json
from pathlib import Path
import sys
import time
import traceback

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.goal_network_adapter import adapt_goal_network
from cad2gis.design.goal_finalize import finalize_goal_candidate
from scripts.investigate_plan_service import dump,sha


def run(repo,root,layout,only=None,output_version='evaluated-01'):
    base=repo/'project/data/output/local_confidential/plugin_demo_analysis';read=lambda p:json.loads(p.read_text(encoding='utf8'))
    raw=read(base/'g56_constructible_20261101/alignment/LENGTH/static-catalog.json')
    original=read(base/'g58_full_service_20261102/source-audit/original-records.json')
    seed=read(base/'g58_full_service_20261102/final/LENGTH/design-records.json')
    profile=read(base/'g48_manual_site_field_convergence_20261031/final-records-04/source-field-profile.json')
    started=time.monotonic();ledger=[]
    files=sorted((root/'routes-03').glob(layout+'*/*-network.json'))
    for path in files:
        key=path.parent.name+'-'+path.name.split('-')[0]
        if only is not None and key!=only:continue
        folder=root/output_version/key;folder.mkdir(parents=True,exist_ok=False)
        def emit(**r):
            r.update(candidate=key,elapsed_s=round(time.monotonic()-started,2));print(json.dumps(r,ensure_ascii=True),flush=True)
        emit(phase='ADAPT_START')
        try:
            network=read(path);p,adapter=adapt_goal_network(seed,original,profile,network)
            emit(phase='ADAPTED')
            p,q,audit=finalize_goal_candidate(p,original,profile,raw)
            p['goal_candidate']=dict(network_path=str(path),network_sha256=sha(path),metadata=network['metadata'],mode_generated=network['mode'])
            dump(folder/'design-records.json',p);dump(folder/'verification.json',q);dump(folder/'adapter-audit.json',adapter);dump(folder/'finalization-audit.json',audit)
            row=dict(candidate=key,status=audit['status'],quote=q,network_sha256=sha(path),records=str(folder/'design-records.json'))
            emit(phase='EVALUATED',status=row['status'],cost=q['total_mad_with_10percent'],cable_m=q['cable_m'],civil_m=q['civil_unique_m'],pbo=q['pbo_count'],bpe=q['bpe_count'],ptech=q['layer_counts']['PTECH'],missing=q['mandatory_missing_count'])
        except Exception as error:
            row=dict(candidate=key,status='REJECTED',error=str(error));dump(folder/'rejection.json',row)
            (folder/'traceback.txt').write_text(traceback.format_exc(),encoding='utf8');emit(phase='REJECTED',error=str(error))
        ledger.append(row);dump(root/('candidate-ledger-'+layout+'-'+output_version+'.json'),ledger)
    print(json.dumps(dict(phase='EVALUATION_BATCH_DONE',layout=layout,count=len(ledger),accepted=sum(r['status']=='PASS' for r in ledger)),ensure_ascii=True),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--root',type=Path,required=True);p.add_argument('--layout',required=True)
    p.add_argument('--only');p.add_argument('--output-version',default='evaluated-01')
    a=p.parse_args();run(a.repo,a.root,a.layout,a.only,a.output_version)
