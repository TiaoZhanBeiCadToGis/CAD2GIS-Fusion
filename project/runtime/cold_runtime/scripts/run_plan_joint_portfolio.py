"""Two bounded independent Plan workers, persisted logs and progress."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import subprocess,json,time,sys,argparse

def run(repo,output,seconds):
    script=Path(__file__).with_name('optimize_plan_joint.py');started=time.monotonic()
    proposals=json.loads((output/'assignment-proposals.json').read_text('utf8'))['proposals']
    tasks=[('LENGTH' if 'length-neighbor' in p['id'] else 'COST',p['id'])
           for p in proposals if p['id']!='old-assignment']
    def one(task):
        mode,p=task;case=output/(mode.lower()+'-'+p)
        if (case/'independent-verification.json').exists():return dict(mode=mode,proposal=p,status='PRESERVED_VERIFIED')
        log=output/(mode.lower()+'-'+p+'-console.log')
        command=[sys.executable,str(script),'--repo',str(repo),'--output',str(output),'--mode',mode,'--proposal',p,'--seconds',str(seconds)]
        print(json.dumps(dict(phase='CASE_DISPATCH',mode=mode,proposal=p)),flush=True)
        with log.open('w',encoding='utf8') as f:
            try:answer=subprocess.run(command,stdout=f,stderr=subprocess.STDOUT,timeout=330)
            except subprocess.TimeoutExpired:return dict(mode=mode,proposal=p,status='PROCESS_TIMEOUT')
        proof=case/'independent-verification.json'
        return dict(mode=mode,proposal=p,status='PASS' if answer.returncode==0 and proof.exists() else 'FAILED_PRESERVED',
            exit_code=answer.returncode,elapsed_portfolio_s=round(time.monotonic()-started,1))
    results=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in as_completed([pool.submit(one,t) for t in tasks]):
            r=future.result();results.append(r);print(json.dumps(r),flush=True)
            (output/'portfolio-progress.json').write_text(json.dumps(results,indent=2),encoding='utf8')
    return results

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--seconds',type=float,default=20)
    a=p.parse_args();run(a.repo,a.output,a.seconds)
