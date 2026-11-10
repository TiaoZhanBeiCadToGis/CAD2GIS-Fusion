"""Audited refinement of the user's own verified PM candidates; not a cold solve."""
from pathlib import Path
import sys,json,time,argparse,multiprocessing as mp
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
WORK=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True


def verify_summary_row(bound,models,q,row):
    pm=[]
    for j,model in enumerate(models,1):
        r=model['result'];budget=r['check']['budget']
        pm.append(dict(pm=j,units=model['input']['total_units'],cable_m=budget['cable_m'],civil_m=budget['civil_m'],pbo=len(r['solution']['pbos']),bpe=len(r['solution']['devices'])))
    expected=dict(bound=int(bound),pm=pm,**q,objective_m=q['cable_m']+q['civil_m'])
    if row!=expected:raise ValueError('ALIGNMENT_SUMMARY_BINDING')
    return expected


def require_parent_proof(v,freeze_digest):
    if (v.get('status')!='PASS' or v.get('freeze_digest')!=freeze_digest
        or v.get('raw_source_graph_rebuilt') is not True
        or v.get('case_summaries_independently_reconstructed') is not True
        or v.get('selection_independently_bound_to_oracles') is not True
        or v.get('global_pm_attachment_check',{}).get('status')!='PASS'):
        raise ValueError('PARENT_NOT_VERIFIED')


def parent_bundle(parent,proof):
    from verify_pm_hierarchy import check_freeze
    from cad2gis.design.independent_runs import read,sha
    f=check_freeze(parent);v=read(proof)
    require_parent_proof(v,f['digest'])
    cases={str(b):[dict(input=read(parent/f'downstream-{b}/pm-{j}/input.json'),rules=read(parent/f'downstream-{b}/pm-{j}/rules.json'),
        prices=read(parent/f'downstream-{b}/pm-{j}/prices.json'),catalog=read(parent/f'downstream-{b}/pm-{j}/catalog.json'),result=read(parent/f'downstream-{b}/pm-{j}/result.json')) for j in (1,2)] for b in (4,6)}
    return dict(parent_freeze=f,parent_proof_sha256=sha(proof),input=read(parent/'input.json'),rules=read(parent/'rules.json'),prices=read(parent/'prices.json'),
                anchors=read(parent/'anchors.json'),assignment=read(parent/'assignment.json'),static_catalog=read(parent/'static-catalog.json'),transport=read(parent/'transport.json'),cases=cases)


def worker(dest):
    from cad2gis.design.independent_io import GenerationIOGuard
    dest=Path(dest)
    with GenerationIOGuard(inputs=[dest/'parent-bundle.json'],output=dest,code_root=WORK) as guard:
        from cad2gis.design.independent_runs import read,dump,sha
        from cad2gis.scene.models import fingerprint
        from cad2gis.design.construction_alignment import refine_bundle
        b=read(dest/'parent-bundle.json');started=time.monotonic()
        def progress(r):
            r['elapsed_s']=time.monotonic()-started
            with (dest/'progress.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(r,ensure_ascii=True)+'\n')
            print(r['phase'],r.get('accepted',''),r.get('summary',''),flush=True)
        answer=refine_bundle(b,progress)
        for name,obj in [('input.json',b['input']),('rules.json',b['rules']),('prices.json',b['prices']),('anchors.json',b['anchors']),('assignment.json',b['assignment']),('static-catalog.json',answer['static_catalog']),('transport.json',answer['transport'])]:dump(dest/name,obj)
        summaries=[]
        for bound,models in answer['cases'].items():
            case=dest/('downstream-'+bound);case.mkdir();pm=[]
            for j,model in enumerate(models,1):
                d=case/('pm-'+str(j));d.mkdir()
                for name,v in model.items():dump(d/(name+'.json'),v)
                r=model['result'];q=r['check']['budget'];pm.append(dict(pm=j,units=model['input']['total_units'],cable_m=q['cable_m'],civil_m=q['civil_m'],pbo=len(r['solution']['pbos']),bpe=len(r['solution']['devices'])))
            q=answer['after'][bound];summary=dict(bound=int(bound),pm=pm,**q,objective_m=q['cable_m']+q['civil_m']);dump(case/'summary.json',summary);summaries.append(summary)
        dump(dest/'cases.json',summaries);dump(dest/'selection.json',min(summaries,key=lambda r:(r['objective_m'],r['bound'])))
        dump(dest/'refinement.json',{k:v for k,v in answer.items() if k not in ['cases','static_catalog','transport']})
        dump(dest/'read-audit.json',guard.report())
        if guard.denied:raise ValueError('REFINEMENT_IO_DENIED')
        f=dict(status='FROZEN_FIXED_OPTICAL_TOPOLOGY_ALIGNMENT',parent_freeze=b['parent_freeze']['digest'],cold_generation=False,
            pins={str(p.relative_to(dest)).replace('\\','/'):sha(p) for p in dest.rglob('*.json') if p.name!='freeze.json'})
        f['digest']=fingerprint(f);dump(dest/'freeze.json',f)


def verify(run,parent,parent_proof,output):
    from verify_pm_hierarchy import check_freeze,verify_global_pm_attachments
    from cad2gis.design.independent_runs import read,dump,sha
    from cad2gis.design.construction_alignment import refine_bundle
    from cad2gis.scene.models import fingerprint
    f=check_freeze(run);b=parent_bundle(parent,parent_proof)
    assert fingerprint(b)==fingerprint(read(run/'parent-bundle.json')),'PARENT_BUNDLE_BINDING'
    replay=refine_bundle(b,lambda r:print(r['phase'],r.get('accepted',''),flush=True))
    assert fingerprint(replay['static_catalog'])==fingerprint(read(run/'static-catalog.json')),'ALIGNED_STATIC_REPLAY'
    assert fingerprint(replay['transport'])==fingerprint(read(run/'transport.json')),'TRANSPORT_REPLAY'
    for bound,models in replay['cases'].items():
        for j,model in enumerate(models,1):
            for name,v in model.items():assert fingerprint(v)==fingerprint(read(run/f'downstream-{bound}/pm-{j}/{name}.json')),('MODEL_REPLAY',bound,j,name)
        summary=read(run/f'downstream-{bound}/summary.json');q=replay['after'][bound]
        verify_summary_row(bound,models,q,summary)
        assert sum(m['input']['total_units'] for m in models)==1018 and sum(len(m['input']['premises']) for m in models)==51,'FULL_COVERAGE'
    expected={k:v for k,v in replay.items() if k not in ['cases','static_catalog','transport']}
    assert fingerprint(expected)==fingerprint(read(run/'refinement.json')),'TRACE_REPLAY'
    summaries=read(run/'cases.json')
    assert summaries==[read(run/f'downstream-{b}/summary.json') for b in (4,6)],'CASES_BINDING'
    assert read(run/'selection.json')==min(summaries,key=lambda r:(r['objective_m'],r['bound'])),'SELECTION_BINDING'
    ports=verify_global_pm_attachments(run);assert check_freeze(run)==f
    dump(output,dict(status='PASS',freeze_digest=f['digest'],parent_freeze=b['parent_freeze']['digest'],parent_raw_source_proof_sha256=b['parent_proof_sha256'],
        refinement_replayed_independently=True,raw_source_graph_rebuilt=False,parent_raw_source_rebuild_verified=True,cold_generation=False,
        fixed_optical_topology=True,coverage_buildings=51,units=1018,generation_io_denials=0,case_summaries_independently_reconstructed=True,
        summary_binding_strict=True,parent_proof_gate_strict=True,
        selection_independently_bound_to_oracles=True,global_pm_attachment_check=dict(status='PASS',cases=ports),
        before=replay['before'],after=replay['after'],accepted_chains=len(replay['accepted']),policy=replay['policy'],construction_grade=False,global_optimum_claimed=False,
        limits=['Original interpreted roof/road masks and device positions fixed','No field-confirmed clearance or bend radius','Indoor geometry remains unmeasured','Bounded visibility refinement of own verified G44 routes; not an independent cold design']))
    print('INDEPENDENT_ALIGNMENT_REPLAY_PASS',len(replay['accepted']),flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--parent',type=Path,required=True);p.add_argument('--parent-proof',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--verify',type=Path);p.add_argument('--seconds',type=float,default=600);a=p.parse_args()
    if a.verify:verify(a.verify,a.parent,a.parent_proof,a.output);return
    from cad2gis.design.independent_runs import dump
    a.output.mkdir(exist_ok=False);dump(a.output/'parent-bundle.json',parent_bundle(a.parent,a.parent_proof));started=time.monotonic()
    proc=mp.get_context('spawn').Process(target=worker,args=(str(a.output),));proc.start()
    while proc.is_alive() and time.monotonic()-started<a.seconds:proc.join(1.)
    timeout=proc.is_alive()
    if timeout:proc.terminate();proc.join(5.)
    dump(a.output/'supervisor.json',dict(worker_exitcode=proc.exitcode,hard_timeout=timeout,elapsed_s=time.monotonic()-started,fresh_spawn=True,cold_generation=False))
    if timeout or proc.exitcode!=0:raise RuntimeError('ALIGNMENT_FAILED_DRAFT_RETAINED')


if __name__=='__main__':mp.freeze_support();main()
