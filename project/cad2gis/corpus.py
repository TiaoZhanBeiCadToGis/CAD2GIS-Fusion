"""Content-bound, project-grouped CAD corpus and sequential application runs."""
from __future__ import annotations
import hashlib,json,time,traceback
from datetime import datetime, timezone
from pathlib import Path

def file_digest(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def read_dataset(root):
    root=Path(root).resolve()
    data=json.loads((root/'dataset.json').read_text(encoding='utf8'))
    ids=set();hashes=set();groups={}
    for row in data['records']:
        if not row['id'] or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in row['id']):
            raise ValueError('Sample ID must be a safe path component')
        if row['id'] in ids:raise ValueError('Duplicate sample ID: '+row['id'])
        ids.add(row['id'])
        if row['sha256'] in hashes:raise ValueError('Duplicate bytes must be aliases, not samples')
        hashes.add(row['sha256'])
        if row['split'] not in ('train','test','reference'):raise ValueError('Unknown split')
        group=row['project_group']
        if group in groups and groups[group]!=row['split']:raise ValueError('Project group crosses splits: '+group)
        groups[group]=row['split']
        path=(root/row['path']).resolve()
        if not path.is_relative_to(root):raise ValueError('Source path escapes corpus')
        if not path.is_file() or file_digest(path)!=row['sha256']:raise ValueError('Source bytes changed: '+row['id'])
    return data

def write_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf8');temp.replace(path)

def run_corpus(root,phase='baseline',ids=None,timeout=1200):
    from qgis_plugin.fiberweave.adapter import PluginConversionRequest,WorkerBackend
    import sys
    root=Path(root).resolve(); project=Path(__file__).resolve().parents[1]
    data=read_dataset(root)
    if not phase or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in phase):raise ValueError('Invalid phase')
    dest=root/'runs'/phase
    engine_files = sorted(p for folder in ('cad2gis','config') for p in (project/folder).rglob('*')
                          if p.is_file() and p.suffix in ('.py','.yaml','.yml','.json','.csv','.geojson') and '__pycache__' not in p.parts)
    engine_hashes = {p.relative_to(project).as_posix():file_digest(p) for p in engine_files}
    def verify_engine():
        if any(file_digest(project/name)!=value for name,value in engine_hashes.items()):
            raise ValueError('Engine/config changed during a frozen corpus run; start a new phase')
    freeze={'dataset_sha256':file_digest(root/'dataset.json'),'split':'train then test; project-grouped','engine_and_config_hashes':engine_hashes,
            'profile_policy':'default shared WorkerBackend; no extra per-test mapping','ground_truth':False}
    if (dest/'run-inputs.json').exists():
        if json.loads((dest/'run-inputs.json').read_text(encoding='utf8'))!=freeze:raise ValueError('Dataset changed; use a new phase')
    else:write_json(dest/'run-inputs.json',freeze)
    rows=sorted(data['records'],key=lambda r:(r['split']!='train',r['id']))
    if ids and set(ids)-{r['id'] for r in rows}:raise ValueError('Unknown requested sample ID')
    for row in rows:
        if ids and row['id'] not in ids:continue
        out=dest/row['id'];receipt=out/'result.json'
        if receipt.exists():
            print(row['id'],'existing receipt preserved',flush=True);continue
        verify_engine()
        out.mkdir(parents=True,exist_ok=True); started=time.monotonic()
        item={'id':row['id'],'split':row['split'],'source_sha256':row['sha256'],'source_path':row['path'],
              'phase':phase,'status':'RUNNING','started_at':datetime.now(timezone.utc).isoformat(),'profile_policy':'source-bound existing profile or general rules','engineering_approval':False}
        write_json(out/'status.json',item)
        print(row['split'],row['id'],'START',flush=True)
        try:
            with (out/'worker.log').open('w',encoding='utf8') as log:
                result=WorkerBackend().run(PluginConversionRequest(input_path=str(root/row['path']),output_dir=str(out/'delivery'),
                    engine_root=str(project),python_executable=sys.executable),
                    on_progress=lambda line:(log.write(line+'\n'),log.flush()),is_cancelled=lambda:time.monotonic()-started>timeout)
            if file_digest(root/row['path'])!=row['sha256']:raise ValueError('Source mutated during conversion')
            item.update(status='COMPLETED',result=result)
        except Exception as exc:item.update(status='FAILED',error=str(exc),traceback=traceback.format_exc())
        item['seconds']=round(time.monotonic()-started,3)
        write_json(receipt,item);write_json(out/'status.json',{k:v for k,v in item.items() if k!='result'})
        print(row['id'],item['status'],item['seconds'],item.get('error',''),flush=True)
        verify_engine()
    return dest
