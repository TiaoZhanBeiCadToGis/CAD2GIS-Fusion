"""Run a bounded G57 shared-well/pipe scenario, preserving all parent artifacts."""
from pathlib import Path
import argparse
import hashlib
import json
import sys
import time

WORK=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(WORK))

from cad2gis.design.shared_well_optimization import optimize_shared_wells,package_from_shared_wells,_quote,_routes
from cad2gis.design.shared_well_verify import verify_shared_wells,verify_shared_well_package
from scripts.export_plan_ptech import remap_reservations


def run(base,output,mode,baseline_candidate_dir=None):
    base=Path(base);target=Path(output)/mode
    if target.exists():raise ValueError('SHARED_WELL_OUTPUT_ALREADY_EXISTS')
    g56=base/'g56_constructible_20261101';parentdir=g56/'building-context'/mode
    paths=dict(parent=parentdir/'records/design-records.json',physical=parentdir/'physical-design.json',
        source_catalog=g56/'alignment'/mode/'static-catalog.json',parent_prices=parentdir/'selection-audit.json',
        ledger=parentdir/'planned-core-reservations.json',profile=base/'g48_manual_site_field_convergence_20261031/final-records-04/source-field-profile.json',
        producer=WORK/'cad2gis/design/shared_well_optimization.py',verifier=WORK/'cad2gis/design/shared_well_verify.py',driver=Path(__file__).resolve())
    read=lambda p:json.loads(Path(p).read_text(encoding='utf8'))
    sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
    pins={str(p.resolve()):sha(p) for p in paths.values()}
    parent,physical,catalog,prices,ledger,profile=[read(paths[name]) for name in ['parent','physical','source_catalog','parent_prices','ledger','profile']]
    surface=catalog['access_evidence']['__surface__'];roofs={str(i):g for i,g in enumerate(surface['roofs'])};pavement=surface['pavement']
    fixed={k:v for k,v in prices['cost_components'].items() if k not in {'civil','ptech','cable'}}
    started=time.monotonic();print('SHARED_WELL_SEARCH_START',mode,flush=True)
    candidate,audit=optimize_shared_wells(physical,parent,roofs=roofs,pavement=pavement,mode=mode,fixed_costs=fixed)
    if baseline_candidate_dir is not None:
        baselinepath=Path(baseline_candidate_dir)/mode/'physical-design.json'
        previous=read(baselinepath);pins[str(baselinepath.resolve())]=sha(baselinepath)
        previous_quote=_quote(previous,physical,_routes(parent,physical),fixed)
        def objective(q):return (q['total_mad_ht'],q['length_objective_m'],q['point_count']) if mode=='COST' else (q['length_objective_m'],q['point_count'],q['total_mad_ht'])
        audit['previous_verified_baseline_quote']=previous_quote
        audit['previous_verified_baseline_selected']=objective(previous_quote)<objective(audit['selected_quote'])
        if audit['previous_verified_baseline_selected']:
            audit['current_search_quote']=audit['selected_quote'];audit['selected_quote']=previous_quote
            candidate=previous;candidate['shared_well_optimization']['enumeration']=audit
    # A draft checkpoint is recoverable after an independent-gate failure;
    # final records and PASS claims are written only after both gates pass.
    draft=target/'draft';draft.mkdir(parents=True,exist_ok=False)
    for name,value in [('physical-design.json',candidate),('optimization-audit.json',audit),
                       ('status.json',dict(status='DRAFT_PENDING_INDEPENDENT_VERIFICATION'))]:
        (draft/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')
    proof=verify_shared_wells(candidate,physical,roofs=roofs,pavement=pavement,
        protected_point_ids=candidate['shared_well_optimization']['protected_point_ids'])
    package,export=package_from_shared_wells(parent,physical,candidate,profile)
    (draft/'design-records.json').write_text(json.dumps(package,ensure_ascii=False,indent=2),encoding='utf8')
    filtered=remap_reservations(ledger,package,export['code_map'])
    if filtered!=ledger:raise ValueError('SHARED_WELL_OPTICAL_LEDGER_CHANGED')
    packageproof=verify_shared_well_package(package,parent,candidate,physical,filtered,ledger,mode=mode)
    if any(sha(path)!=digest for path,digest in pins.items()):raise ValueError('SHARED_WELL_INPUT_CHANGED_DURING_RUN')
    records=target/'records';records.mkdir(parents=True,exist_ok=False)
    def dump(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')
    dump(target/'physical-design.json',candidate);dump(target/'optimization-audit.json',audit)
    dump(target/'selection-audit.json',dict(status='INDEPENDENT_PHYSICAL_AND_PACKAGE_PASS',mode=mode,
        selected_quote=audit['selected_quote'],baseline_quote=audit['baseline_quote'],
        existing_prices_are_research_allowances=True,installation_permission_confirmed=False,
        exact_chamber_specification_confirmed=False,global_continuous_optimum_claimed=False))
    dump(target/'context-inputs.json',dict(roofs=roofs,pavement=pavement,protected_point_ids=candidate['shared_well_optimization']['protected_point_ids']))
    dump(records/'design-records.json',package);dump(records/'field-evidence.json',package['field_evidence']);dump(records/'schema.json',package['schema'])
    dump(records/'planned-core-reservations.json',filtered);dump(records/'delivery-verification.json',export)
    dump(target/'planned-core-reservations.json',filtered);dump(target/'package-export-audit.json',export)
    for path in [target/'physical-design.json',target/'context-inputs.json',records/'design-records.json',target/'optimization-audit.json']:
        pins[str(path.resolve())]=sha(path)
    inherited=read(parentdir/'source-pins.json');pins={**inherited,**pins};proof['pins']=dict(pins)
    dump(target/'shared-well-proof.json',proof);packageproof['pins']=dict(pins);dump(target/'package-proof.json',packageproof);dump(target/'source-pins.json',pins)
    print(json.dumps(dict(status='PASS',mode=mode,elapsed_seconds=time.monotonic()-started,
        counts=candidate['counts'],retired_wells=len(candidate['shared_well_optimization']['retired_points']),
        quote=audit['selected_quote'],clusters=candidate['shared_well_optimization']['clusters'],
        finite_pool=audit['finite_pool_size'],feasible=audit['feasible_candidates'],heuristic_accepts=len(audit['stage_heuristic']['accepted'])),ensure_ascii=True),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for key in ('base','output'):parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--mode',choices=['COST','LENGTH'],required=True)
    parser.add_argument('--baseline-candidate-dir',type=Path)
    args=parser.parse_args();run(args.base,args.output,args.mode,args.baseline_candidate_dir)
