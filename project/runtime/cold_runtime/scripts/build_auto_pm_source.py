"""Build neutral source graph with only NRO fixed; no manual PM positions."""
from pathlib import Path
import sys,time,json,argparse,multiprocessing as mp
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK));sys.dont_write_bytecode=True


def worker(dest):
    from cad2gis.design.independent_io import GenerationIOGuard
    dest=Path(dest)
    with GenerationIOGuard(inputs=[dest/n for n in ['input.json','rules.json','prices.json']],output=dest,code_root=WORK) as guard:
        from cad2gis.design.independent_runs import read,dump,sha
        from cad2gis.design.survey_catalog import build_survey_catalog
        from cad2gis.scene.models import fingerprint
        v,r,p=[read(dest/n) for n in ['input.json','rules.json','prices.json']]
        if len(v['known_sites'])!=1:raise ValueError('AUTO_SOURCE_NRO_ONLY_REQUIRED')
        started=time.monotonic();print('SOURCE_NRO_ONLY_GRAPH_BUILD_START',flush=True)
        c=build_survey_catalog(v,r,p)
        if c.unresolved:raise ValueError('SOURCE_UNRESOLVED:'+str(c.unresolved))
        dump(dest/'catalog.json',c.to_record());dump(dest/'read-audit.json',guard.report())
        if guard.denied:raise ValueError('SOURCE_IO_DENIED')
        f=dict(status='SOURCE_NRO_ONLY_GRAPH_FROZEN',pins={n:sha(dest/n) for n in ['input.json','rules.json','prices.json','catalog.json','read-audit.json']},elapsed_s=time.monotonic()-started)
        f['digest']=fingerprint(f);dump(dest/'freeze.json',f);print('SOURCE_GRAPH_FROZEN',len(c.points),f['elapsed_s'],flush=True)


if __name__=='__main__':
    mp.freeze_support();p=argparse.ArgumentParser()
    for k in ['input','rules','prices','output']:p.add_argument('--'+k,type=Path,required=True)
    p.add_argument('--seconds',type=float,default=900);a=p.parse_args();a.output.mkdir(exist_ok=False)
    for n in ['input','rules','prices']:(a.output/(n+'.json')).write_bytes(getattr(a,n).read_bytes())
    started=time.monotonic();proc=mp.get_context('spawn').Process(target=worker,args=(str(a.output),));proc.start()
    while proc.is_alive() and time.monotonic()-started<a.seconds:proc.join(1.)
    timeout=proc.is_alive()
    if timeout:proc.terminate();proc.join(5.)
    (a.output/'supervisor.json').write_text(json.dumps(dict(worker_exitcode=proc.exitcode,hard_timeout=timeout,elapsed_s=time.monotonic()-started)),encoding='utf-8')
    if timeout or proc.exitcode!=0:raise RuntimeError('SOURCE_GRAPH_FAILED_DRAFT_RETAINED')
