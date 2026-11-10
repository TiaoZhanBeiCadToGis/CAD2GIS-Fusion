"""Cold survey task interface shared by native UI and local callers.

This interface launches only bundled algorithms. A survey manifest is data,
never a command, script path or network credential.
"""
from pathlib import Path
from datetime import datetime,timezone
import json,os,subprocess,sys,time
import hashlib

FACT_FILES=('design-surfaces.json','buildings.json','original-records.json','source-profile.json','groups.json')
DESIGN_KEYS=('layers','schema','relationships','association_expectations','physical_design','full_service_contract','fixed_indoor_contract','service_zone_design','cost_policy','goal_candidate','goal_delivery','group_entry_design','service_roles')

def _design_sha(package):
    return hashlib.sha256(json.dumps({k:package[k] for k in DESIGN_KEYS if k in package},ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf8')).hexdigest()

def seal_result(output,contract_path):
    output=Path(output).resolve();manifest=output/'新方案交付与指标.json'
    data=json.loads(manifest.read_text('utf8'));contract_sha=hashlib.sha256(Path(contract_path).read_bytes()).hexdigest()
    files={manifest.relative_to(output).as_posix():hashlib.sha256(manifest.read_bytes()).hexdigest()}
    for mode in ('COST','LENGTH'):
        base=output/'delivery'/mode;p=json.loads((base/'design-records.json').read_text('utf8'));proof=json.loads((base/'constraint-audit.json').read_text('utf8'))
        if not proof.get('eligible_for_selection') or set(proof.get('categories',{}))!={str(i) for i in range(1,10)} or any(v not in ('PASS','PASS_WITH_DISCLOSED_GAPS') for v in proof['categories'].values()):raise ValueError('CURRENT_NINE_CATEGORIES_NOT_PASSED:'+mode)
        if proof.get('current_design_sha256')!=_design_sha(p) or proof.get('constraint_contract_sha256')!=contract_sha:raise ValueError('STALE_DESIGN_OR_CONTRACT_PROOF:'+mode)
        native=base/'QGIS';receipts=[native/'原生交付核验.json',native/'入口工程原生复核.json'];receipt=next((path for path in receipts if path.exists()),None)
        if receipt is None or json.loads(receipt.read_text('utf8')).get('status')!='PASS' or not list(native.glob('*.qgz')) or not list(native.glob('*.gpkg')):raise ValueError('NATIVE_EXPORT_INCOMPLETE:'+mode)
        for file in base.rglob('*'):
            if file.is_file():files[file.relative_to(output).as_posix()]=hashlib.sha256(file.read_bytes()).hexdigest()
    proof={'status':'COMPLETE','constraint_contract_sha256':contract_sha,'files_sha256':files}
    (output/'final-delivery-proof.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2),'utf8')
    return proof

def verify_result(manifest,contract_path):
    manifest=Path(manifest).resolve();output=manifest.parent
    seal=output/'final-delivery-proof.json'
    if not seal.exists():raise ValueError('NATIVE_EXPORT_NOT_SEALED')
    proof=json.loads(seal.read_text('utf8'));contract_sha=hashlib.sha256(Path(contract_path).read_bytes()).hexdigest()
    if proof.get('status')!='COMPLETE' or proof.get('constraint_contract_sha256')!=contract_sha:raise ValueError('STALE_CONTRACT_PROOF')
    status=output/'run-status.json'
    if status.exists() and json.loads(status.read_text('utf8')).get('status')!='COMPLETE':raise ValueError('JOB_NOT_COMPLETE')
    files=proof.get('files_sha256',{})
    if manifest.relative_to(output).as_posix() not in files:raise ValueError('UNBOUND_RESULT_MANIFEST')
    for relative,expected in files.items():
        file=(output/relative).resolve()
        if not file.is_relative_to(output) or not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest()!=expected:raise ValueError('EXPORTED_RESULT_CHANGED:'+relative)
    for mode in ('COST','LENGTH'):
        base=output/'delivery'/mode;current=json.loads((base/'design-records.json').read_text('utf8'));audit=json.loads((base/'constraint-audit.json').read_text('utf8'))
        if not audit.get('eligible_for_selection') or set(audit.get('categories',{}))!={str(i) for i in range(1,10)} or any(v not in ('PASS','PASS_WITH_DISCLOSED_GAPS') for v in audit['categories'].values()):raise ValueError('CURRENT_NINE_CATEGORIES_NOT_PASSED:'+mode)
        if audit.get('current_design_sha256')!=_design_sha(current) or audit.get('constraint_contract_sha256')!=contract_sha:raise ValueError('STALE_DESIGN_OR_CONTRACT_PROOF:'+mode)
    return json.loads(manifest.read_text('utf8'))

def resolve_survey(path):
    manifest=Path(path).expanduser().resolve()
    value=json.loads(manifest.read_text('utf8'))
    if value.get('format')!='fiberweave.plan-survey.v1':raise ValueError('UNSUPPORTED_SURVEY_MANIFEST')
    data=(manifest.parent/value.get('data_directory','.')).resolve()
    if not data.is_relative_to(manifest.parent):raise ValueError('SURVEY_DATA_OUTSIDE_BUNDLE')
    missing=[f for f in FACT_FILES if not (data/f).is_file()]
    if missing:raise ValueError('MISSING_SURVEY_FACTS:'+','.join(missing))
    return dict(manifest=str(manifest),data_directory=str(data),name=value.get('name',manifest.stem))

def plan_phases():
    rows=[('init','准备场勘输入',60,['fresh_solve.py','init']),
          ('graph','生成新公共路由图',180,['fresh_solve.py','graph']),
          ('choose','选择受约束入口',100,['fresh_solve.py','choose']),
          ('prepare','重新配置需求归属',80,['fresh_solve.py','prepare','TWO']),
          ('solve_cost','求解成本候选',160,['fresh_solve.py','screen','TWO','COST','GROUP0']),
          ('solve_length','求解纯长度候选',160,['fresh_solve.py','screen','TWO','LENGTH','GROUP0']),
          ('replay_cost','回放成本候选并审查当前井距',190,['fresh_solve.py','replay','TWO','COST','0','GROUP0']),
          ('replay_length','回放纯长度候选并审查当前井距',190,['fresh_solve.py','replay','TWO','LENGTH','0','GROUP0']),
          ('deliver','核验九类约束并统计指标',80,['deliver_cold.py']),
          ('native_export','导出原生八图层工程',180,['export_portable.py'])]
    return [dict(name=n,label=l,timeout_seconds=t,command=c) for n,l,t,c in rows]

def run_job(request_path,runtime_root):
    runtime=Path(runtime_root).resolve();request=json.loads(Path(request_path).read_text('utf8'))
    survey=resolve_survey(request['survey_manifest']);out=Path(request['output_directory']).expanduser().resolve()
    if (out/'inputs').exists():raise ValueError('OUTPUT_ALREADY_HAS_RUN_INPUTS')
    out.mkdir(parents=True,exist_ok=True);logs=out/'logs';logs.mkdir(exist_ok=True)
    env=os.environ.copy();env.update(FIBERWEAVE_PROJECT_ROOT=str(out.parent),FIBERWEAVE_SOLVER_INPUTS=survey['data_directory'],FIBERWEAVE_SOLVER_OUTPUT=str(out),FIBERWEAVE_SOLVER_ENGINE=str(runtime),FIBERWEAVE_SOLVER_TEMPLATES=str(runtime/'runtime_templates'),FIBERWEAVE_SOLVER_CONTRACT=str(runtime/'config/plan_constraints_20261105.json'),PYTHONIOENCODING='utf-8',QT_QPA_PLATFORM='offscreen')
    env['PYTHONPATH']=str(runtime)+os.pathsep+str(runtime.parent/'vendor')+os.pathsep+env.get('PYTHONPATH','')
    cancel=out/'cancel.request'
    def emit(status,**values):
        data=dict(status=status,time_utc=datetime.now(timezone.utc).isoformat(),output_directory=str(out),**values)
        temporary=out/'run-status.tmp';temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8');temporary.replace(out/'run-status.json')
        print(json.dumps(data,ensure_ascii=False),flush=True)
    for i,phase in enumerate(plan_phases()):
        if cancel.exists():emit('CANCELLED');return 2
        emit('RUNNING',phase=phase['name'],label=phase['label'],percent=round(i*100/len(plan_phases())))
        started=time.monotonic();command=[sys.executable,str(runtime/'runtime'/phase['command'][0]),*phase['command'][1:]]
        with (logs/(phase['name']+'.log')).open('w',encoding='utf8') as log:
            child=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,env=env,cwd=str(runtime))
            while child.poll() is None:
                if cancel.exists() or time.monotonic()-started>phase['timeout_seconds']:
                    child.terminate()
                    try:child.wait(timeout=3)
                    except subprocess.TimeoutExpired:child.kill();child.wait()
                    emit('CANCELLED' if cancel.exists() else 'FAILED',phase=phase['name'],reason='用户取消' if cancel.exists() else '阶段超时',log=str(logs/(phase['name']+'.log')))
                    return 2 if cancel.exists() else 1
                time.sleep(.2)
            if child.returncode:
                emit('FAILED',phase=phase['name'],reason='阶段检查未通过',log=str(logs/(phase['name']+'.log')));return 1
    summary=out/'新方案交付与指标.json'
    if not summary.exists():emit('FAILED',reason='缺少当前结果清单');return 1
    emit('COMPLETE',percent=100,result_manifest=str(summary),label='两套新方案与核验材料已生成')
    return 0
