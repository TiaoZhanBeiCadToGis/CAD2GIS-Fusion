"""Strict price-free LENGTH eligibility, followed by bounded well pair review."""
from copy import deepcopy
import argparse
import json
from pathlib import Path
import sys

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.scene.models import fingerprint
from cad2gis.design.goal_well_review import review_goal_wells
from cad2gis.design.full_service_candidates import verify_and_quote
from scripts.investigate_plan_service import dump,sha


def collect(root):
    read=lambda p:json.loads(p.read_text(encoding='utf8'));rows=[]
    for version in ['evaluated-01','evaluated-02']:
        for folder in sorted((root/version).glob('*')):
            if not all((folder/n).exists() for n in ['design-records.json','verification.json','finalization-audit.json']):continue
            audit=read(folder/'finalization-audit.json')
            if audit['status']!='PASS':continue
            p=read(folder/'design-records.json');q=read(folder/'verification.json');metadata=p['goal_candidate']['metadata']
            pure=p['goal_candidate']['mode_generated']=='LENGTH' and metadata['guide'] in ['SPT','LENGTH_SHARE']
            rows.append(dict(candidate=folder.name,layout=metadata['layout'],quote=q,records=str(folder/'design-records.json'),pure_length_eligible=pure,
                geometry_digest=fingerprint(p['layers'])))
    return rows


def run(repo,root,layout,revision='02'):
    base=repo/'project/data/output/local_confidential/plugin_demo_analysis';read=lambda p:json.loads(p.read_text(encoding='utf8'))
    raw=read(base/'g56_constructible_20261101/alignment/LENGTH/static-catalog.json');profile=read(base/'g48_manual_site_field_convergence_20261031/final-records-04/source-field-profile.json')
    rows=[r for r in collect(root) if r['layout']==layout]
    costs=sorted(rows,key=lambda r:(r['quote']['total_mad_with_10percent'],r['quote']['length_objective_m'],r['candidate']))
    pure=sorted([r for r in rows if r['pure_length_eligible']],key=lambda r:(r['quote']['length_objective_m'],r['quote']['pbo_ports'],r['candidate']))
    if not pure:raise ValueError('NO_PRICE_FREE_LENGTH_NETWORK')
    seeds=[];seen=set()
    for r in costs:
        if r['geometry_digest'] not in seen:seeds.append((r,'COST'));seen.add(r['geometry_digest'])
        if len(seeds)==2:break
    if pure[0]['geometry_digest'] not in seen:seeds.append((pure[0],'COST'))
    seeds.append((pure[0],'LENGTH'));ledger=[]
    for row,mode in seeds:
        key=mode+'--'+row['candidate']
        completed=next((root/version/key for version in ['well-reviewed-01','well-reviewed-02'] if all((root/version/key/name).exists() for name in ['design-records.json','verification.json','well-review.json'])),None)
        if completed is not None:
            p=read(completed/'design-records.json');q=verify_and_quote(p)
            ledger.append(dict(candidate=key,layout=layout,mode=mode,pure_length_eligible=row['pure_length_eligible'],quote=q,records=str(completed/'design-records.json')))
            print(json.dumps(dict(phase='PRESERVED_COMPLETED_WELL_REVIEW',candidate=key),ensure_ascii=True),flush=True)
            continue
        target=root/('well-reviewed-'+revision)/key;target.mkdir(parents=True,exist_ok=False)
        print(json.dumps(dict(phase='WELL_REVIEW_START',layout=layout,candidate=key),ensure_ascii=True),flush=True)
        def progress(value):print(json.dumps(dict(value,layout=layout,candidate=key),ensure_ascii=True),flush=True)
        p,audit=review_goal_wells(read(Path(row['records'])),mode,raw,profile,seconds=60,maxpairs=30,on_progress=progress)
        q=verify_and_quote(p);p['goal_selection_provenance']=dict(parent_record=row['records'],parent_sha256=sha(row['records']),mode=mode,
            pure_length_eligible=row['pure_length_eligible'],price_used_for_length_selection=False)
        dump(target/'design-records.json',p);dump(target/'verification.json',q);dump(target/'well-review.json',audit)
        ledger.append(dict(candidate=key,layout=layout,mode=mode,pure_length_eligible=row['pure_length_eligible'],quote=q,records=str(target/'design-records.json')))
        dump(root/('well-ledger-'+layout+'.json'),ledger)
        print(json.dumps(dict(phase='WELL_REVIEW_FINISHED',candidate=key,cost=q['total_mad_with_10percent'],length=q['length_objective_m'],accepted=audit['accepted_count'],remaining=audit['remaining_pair_count']),ensure_ascii=True),flush=True)
    for mode in ['COST','LENGTH']:
        # Original tested candidates remain available; local review cannot
        # silently discard a better, untouched feasible incumbent.
        eligible=[r for r in ledger if mode=='COST' or r['mode']=='LENGTH' and r['pure_length_eligible']]
        if mode=='COST':winner=min(eligible,key=lambda r:(r['quote']['total_mad_with_10percent'],r['quote']['length_objective_m'],r['candidate']))
        else:winner=min(eligible,key=lambda r:(r['quote']['length_objective_m'],r['quote']['pbo_ports'],r['candidate']))
        dest=root/('selected-'+revision)/layout/mode;dest.mkdir(parents=True,exist_ok=False)
        p=read(Path(winner['records']));dump(dest/'design-records.json',p);dump(dest/'verification.json',winner['quote']);dump(dest/'selection.json',winner)
    print(json.dumps(dict(phase='LAYOUT_SELECTED',layout=layout),ensure_ascii=True),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--root',type=Path,required=True);p.add_argument('--layout',required=True);p.add_argument('--revision',default='02')
    a=p.parse_args();run(a.repo,a.root,a.layout,a.revision)
