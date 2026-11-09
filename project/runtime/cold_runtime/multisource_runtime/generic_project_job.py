"""One cancellable project pipeline for imported, reviewed building FTTH inputs.

Manifests supply data, never executable commands. Every district uses the same
graph/search/replay implementation, followed by a whole-project replay/quote.
"""
from copy import deepcopy
import csv
import hashlib
import html
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
from uuid import uuid4

from generic_project_import import read, write, sha


def _utc():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def verify_prepared(directory, manifest):
    directory = Path(directory).resolve(); proof = read(directory/'prepared-proof.json')
    if proof.get('status') != 'PREPARED' or proof.get('surface_model') != 'IMPORTED':
        raise ValueError('GENERIC_PREPARED_PROOF_REQUIRED')
    if proof.get('project_id') != manifest['project_id'] or proof.get('survey_manifest_sha256') != manifest['manifest_sha256']:
        raise ValueError('PREPARED_PROJECT_OR_MANIFEST_CHANGED_REPREPARE')
    if not proof.get('files_sha256'): raise ValueError('PREPARED_PIN_SET_EMPTY')
    for name, digest in proof['files_sha256'].items():
        path = (directory/name).resolve()
        if not path.is_relative_to(directory) or not path.is_file() or sha(path) != digest:
            raise ValueError('PREPARED_FILES_CHANGED:'+name)
    admission = read(directory/'admission.json')
    if admission.get('status') != 'ADMITTED_RESEARCH' or admission.get('blocking_reasons'):
        raise ValueError('GENERIC_SURFACE_ADMISSION_BLOCKED')
    return directory


def seal_prepared(directory, manifest):
    write(Path(directory)/'prepared-proof.json', dict(status='PREPARED',project_id=manifest['project_id'],
        surface_model='IMPORTED',survey_manifest_sha256=manifest['manifest_sha256'],
        allow_shared_boundary_entry=manifest.get('config',{}).get('allow_shared_boundary_entry',False),
        files_sha256={p.relative_to(directory).as_posix():sha(p)for p in Path(directory).rglob('*')
            if p.is_file() and p.name!='prepared-proof.json' and not p.name.endswith('.tmp')},
        publication_status='PROVISIONAL',sealed_utc=_utc()))


def _snapshot(manifest, output):
    """Private mutable JSON copies, without duplicating imagery or model caches."""
    bundle=output/'source-bundle';data=bundle/'data';data.mkdir(parents=True)
    source=Path(manifest['data_directory'])
    for name,digest in manifest['project_data_sha256'].items():
        path=(source/name).resolve()
        if not path.is_relative_to(source) or sha(path)!=digest:raise ValueError('PROJECT_INPUT_CHANGED:'+name)
        dest=data/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dest)
    source_manifest=read(manifest['manifest_path'])
    source_manifest.update(data_directory='data',input_request='data/source-request.json')
    source_manifest['config']['generic_input']='project-input.json'
    write(bundle/'project.json',source_manifest)
    return read(data/'project-input.json')


def _record_timings(out, rows):
    write(out/'stage-timings.json',rows)
    with (out/'stage-timings.csv').open('w',encoding='utf-8-sig',newline='')as stream:
        writer=csv.DictWriter(stream,fieldnames=['phase','label','status','started_utc','finished_utc','elapsed_seconds','log'],extrasaction='ignore')
        writer.writeheader();writer.writerows(rows)


def write_report(out,project):
    """Human-readable evidence for the panel's report button."""
    out=Path(out);summary=read(out/'multisource-result.json')if(out/'multisource-result.json').exists()else {}
    timing=read(out/'stage-timings.json')if(out/'stage-timings.json').exists()else []
    escape=lambda value:html.escape(str(value))
    text='<!doctype html><meta charset="utf-8"><title>通用项目核验与阶段耗时</title><style>body{font:17px/1.75 Microsoft YaHei;max-width:1200px;margin:35px auto;padding:0 20px;color:#17324b}table{border-collapse:collapse;width:100%;margin:15px 0}td,th{border:1px solid #aabecb;padding:8px}th{background:#17324b;color:white}a{color:#007e92}</style>'
    text+='<h1>'+escape(project['name'])+' · 研究设计候选</h1><p>项目：'+escape(project['project_id'])+'；计算坐标系：'+escape(project['metric_crs'])+'；币种：'+escape(project['price_catalog']['currency'])+'。成本不含预备费。源固定位置与全部需求冻结，缺证字段仍待核，未宣称现场验收或全局最优。</p>'
    if project.get('settings',{}).get('plan_nro_upstream')is True:
        text+='<p><strong>本轮新增求解NRO—PM上联，并按上下游已计价总量选优。</strong>旧上联只作来源对照，不重复计价。新上联采用下游PBO端口需求配置纤芯；NRO实际可用端口和可能扩容设备、费用仍待核，列明已知概算范围，不把未知费用当零成本。</p>'
    elif project.get('settings',{}).get('source_upstream_policy')=='PRESERVE_PENDING_CONTEXT':
        text+='<p><strong>本次概算与长度目标仅覆盖PM下游设计范围。</strong>既有上联原件另存为待核背景，不作为已确认承载、复用容量或施工许可，不计入本轮设计目标。不能将本表与旧版全网总价直接比较。<a href="fixed-inputs/source-upstream-context.json">上联原件与待核依据</a></p>'
    text+='<p><a href="通行网络与待核项.qgz">通行面与待核项</a> · <a href="source-bundle/project.json">冻结项目清单</a> · <a href="fixed-inputs/indoor-planning-audit.json">源楼内与系统提议统计</a></p>'
    if summary.get('candidates'):text+='<p><a href="候选_COST.qgz">成本候选</a> · <a href="候选_LENGTH.qgz">长度候选</a> · <a href="solve/delivery/COST/solver-proof.json">成本核验证据</a> · <a href="solve/delivery/LENGTH/solver-proof.json">长度核验证据</a></p>'
    text+='<h2>本项目冻结清单</h2><p>'+escape(project['inventory'])+'</p>'
    if summary.get('metrics'):
        text+='<h2>本轮完整候选</h2><table><tr><th>指标</th><th>成本候选</th><th>长度候选</th></tr>'+''.join('<tr>'+''.join('<td>'+escape(v)+'</td>'for v in row)+'</tr>'for row in summary['metrics'])+'</table>'
    zone_package=out/'solve/delivery/COST/design-records.json'
    if zone_package.is_file()and read(zone_package).get('service_zone_design',{}).get('policy')=='OWNED_ASSET_FOOTPRINT':
        text+='<h2>PM实际服务范围</h2><p>按最终唯一PM归属包含完整建筑占地、设备、整条光缆及明确承载设施；未涉及空地不强制分配。实际资产外缘1米仅为具名制图显示包络，原建筑面不变，不是实测用地边界或通行许可；显示边带裁去其它PM的独占楼面。共享承载及显示边带交叠独立记录，不代表楼栋或需求重复归属。一个PM一条ZPM，多面片及孔洞保留。</p><p><a href="solve/delivery/COST/design-records.json">成本候选完整区域依据</a> · <a href="solve/delivery/LENGTH/design-records.json">长度候选完整区域依据</a></p>'
    elif zone_package.is_file()and read(zone_package).get('service_zone_design',{}).get('policy')=='CONTIGUOUS_CLOSED_REGION':
        text+='<h2>完整闭合服务分区</h2><p>参照四套模板的区域表达，每个PM使用一个无孔洞的闭合外边界，包含所属完整建筑、设备、光缆及承载设施，内部道路和空地作为区域的一部分。NRO区域包住关联PM服务区、NRO及上联服务设施。按最终唯一服务归属生成，源区域原件另存对照；新区域为规划表达，不改变场勘点、建筑占地和线路，也不新增通行或施工许可。共享设施及边界叠覆另列依据。</p>'
    portfolio_path=out/'solve/pm-assignment-portfolio.json'
    if portfolio_path.is_file():
        portfolio=read(portfolio_path)
        text+='<h2>PM归属候选比较</h2><p>原归属方案保留。允许整栋重新分配；原图REF_PM、固定点位及需求未修改。合法路径距离仅用于提出候选，最终按完整重放的造价或联合长度选择。失败或缺少核验证据的候选不参与选优。</p>'
        text+='<table><tr><th>归属方案</th><th>变更楼栋</th><th>状态</th><th>成本目标</th><th>长度目标/m</th></tr>'
        for row in portfolio['candidates']:
            assignment=row.get('assignment_proof',{}).get('root_assignments',{})
            changed=sum(pm!=project['root_assignments'].get(code)for code,pm in assignment.items())
            values=[row['id'],changed,row['status'],row.get('goals',{}).get('COST',{}).get('objective','未通过'),row.get('goals',{}).get('LENGTH',{}).get('objective','未通过')]
            text+='<tr>'+''.join('<td>'+escape(v)+'</td>'for v in values)+'</tr>'
        text+='</table><p><a href="pm-assignment-proposals.json">归属提案与路径依据</a> · <a href="solve/pm-assignment-portfolio.json">全方案核验与选优明细</a></p>'
    text+='<h2>阶段实测耗时</h2><table><tr><th>阶段</th><th>状态</th><th>秒</th></tr>'+''.join('<tr><td>'+escape(row.get('label',row['phase']))+'</td><td>'+escape(row['status'])+'</td><td>'+escape(round(row['elapsed_seconds'],3))+'</td></tr>'for row in timing)+'</table><p><a href="stage-timings.csv">阶段计时 CSV</a> · <a href="multisource-result.json">完整指标 JSON</a> · <a href="native-export-proof.json">原生重开证明</a></p>'
    reused=sorted({row['source_job']for row in timing if row.get('status')in {
        'REUSED_IDENTICAL_FROZEN_DOWNSTREAM','REVALIDATED_DOWNSTREAM_PROPOSALS_CURRENT_ENGINE'}})
    if reused:
        text+='<p>复用行的耗时仅表示本轮输入、代码及成果哈希核对时间，不是原求解耗时。原运行的阶段计时与已核成果保留在以下来源；本轮仍重新执行全项目组合、归属、容量、几何和概算核验。</p><ul>'+''.join('<li>'+escape(path)+'/stage-timings.csv</li>'for path in reused)+'</ul>'
    (out/'打开查看_多源设计与阶段耗时.html').write_text(text,'utf8')


def run_job(request_path,runtime_root):
    request_path=Path(request_path).resolve();runtime=Path(runtime_root).resolve()
    out=None;lock=None;timings=[];run_id=uuid4().hex
    def emit(status,**values):
        data=dict(status=status,run_id=run_id,time_utc=_utc(),output_directory=str(out)if out else None,**values)
        if out:write(out/'run-status.json',data)
        print(json.dumps(data,ensure_ascii=False),flush=True)
        return data
    try:
        from cad2gis.design.multisource_routing_job import resolve_manifest,verify_native_export
        request=read(request_path);mode=request.get('mode','ALL')
        if mode not in {'PREPARE','SOLVE','ALL'}:raise ValueError('MODE_MUST_BE_PREPARE_SOLVE_OR_ALL')
        if request.get('accepted_research_assumptions')is not True:raise ValueError('RESEARCH_ASSUMPTIONS_MUST_BE_ACCEPTED')
        value=Path(request['survey_manifest']);manifest=resolve_manifest(value if value.is_absolute()else request_path.parent/value)
        if manifest.get('solver_kind')!='GENERIC':raise ValueError('GENERIC_MANIFEST_REQUIRED')
        bound=manifest.get('config',{}).get('allow_shared_boundary_entry',False)
        if 'allow_shared_boundary_entry'in request and (type(request['allow_shared_boundary_entry'])is not bool or request['allow_shared_boundary_entry']!=bound):
            raise ValueError('共边规则已更改，请在导入与配置中保存项目后重新生成通行网络')
        value=Path(request['output_directory']).expanduser();output=(value if value.is_absolute()else request_path.parent/value).resolve()
        for protected in [runtime,Path(manifest['data_directory'])]:
            if output==protected or output.is_relative_to(protected):raise ValueError('OUTPUT_OVERLAPS_RUNTIME_OR_SOURCE')
        if output==Path(manifest['manifest_directory']):raise ValueError('OUTPUT_CANNOT_REPLACE_PROJECT_DIRECTORY')
        output.mkdir(parents=True,exist_ok=True)
        # A job directory is a snapshot, not a cache that can expose stale winners.
        if any((output/name).exists()for name in ['source-bundle','prepared','solve','run-status.json']):
            raise ValueError('NEW_EMPTY_JOB_DIRECTORY_REQUIRED')
        candidate=output/'.multisource-job.lock'
        fd=os.open(candidate,os.O_CREAT|os.O_EXCL|os.O_WRONLY);os.write(fd,run_id.encode());os.close(fd);lock=candidate;out=output
        cancel=out/'cancel.request';env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONIOENCODING='utf-8',QT_QPA_PLATFORM='offscreen',
            PYTHONPATH=os.pathsep.join([str(runtime),str(runtime/'multisource_runtime'),str(runtime.parent/'vendor'),os.environ.get('PYTHONPATH','')]))
        def stage(label,command,timeout=1800):
            if cancel.exists():raise InterruptedError('USER_CANCELLED')
            started=time.perf_counter();utc=_utc();log=out/'logs'/(str(len(timings)).zfill(3)+'-'+label+'.log');log.parent.mkdir(exist_ok=True)
            description={'native-surfaces':'导出并核对通行工程','native-results':'导出并核对双候选','whole-project-replay':'全项目归属、承载、容量与造价复核'}.get(label,label)
            if label in {'pm-assignment-probe-graph','pm-assignment-legal-routes'}:
                description={'pm-assignment-probe-graph':'构建PM分配探测通行图','pm-assignment-legal-routes':'核验PM到各楼栋的合法路径'}[label]
            else:
                parts=label.split('-');position=next((i for i,p in enumerate(parts)if p.startswith('pm')and p[2:].isdigit()),None)
                if position is not None:
                    description=parts[position].upper()+' · '+({'COST':'成本','LENGTH':'长度'}.get(parts[position+1],''))+' · '+{'graph':'构建通行图','screen':'比较候选策略','refine':'优化与简化线路','replay':'完整资源复核'}.get(parts[-1],parts[-1])
            emit('RUNNING',event='STAGE_STARTED',phase=label,label=description,progress=min(94,len(timings)*5))
            with log.open('w',encoding='utf8')as stream:
                process=subprocess.Popen(command,env=env,stdout=stream,stderr=subprocess.STDOUT,cwd=runtime)
                try:
                    heartbeat=time.perf_counter()
                    while process.poll()is None:
                        if cancel.exists():raise InterruptedError('USER_CANCELLED')
                        if time.perf_counter()-started>timeout:raise TimeoutError('STAGE_TIMEOUT:'+label)
                        if time.perf_counter()-heartbeat>10:
                            emit('RUNNING',event='STAGE_HEARTBEAT',phase=label,elapsed_seconds=time.perf_counter()-started);heartbeat=time.perf_counter()
                        time.sleep(.15)
                    if process.returncode:raise ValueError('STAGE_FAILED:'+label+':'+log.read_text('utf8',errors='replace')[-2500:])
                finally:
                    if process.poll()is None:
                        from eja_solver import stop_process_tree
                        stop_process_tree(process)
                    timings.append(dict(phase=label,label=description,status='PASS'if process.returncode==0 else 'STOPPED_OR_FAILED',started_utc=utc,
                        finished_utc=_utc(),elapsed_seconds=time.perf_counter()-started,log=str(log)))
                    _record_timings(out,timings)
        project=_snapshot(manifest,out)
        source_project_snapshot=deepcopy(project)
        from generic_upstream_contract import resolve_upstream_plan,estimate_scope
        from generic_project_import import service_zone_policy
        upstream_plan=resolve_upstream_plan(project)
        zone_policy=service_zone_policy(project['settings'])
        if manifest.get('config',{}).get('service_zone_policy','OWNED_ASSET_FOOTPRINT')!=zone_policy:
            raise ValueError('SERVICE_ZONE_FROZEN_MANIFEST_MISMATCH')
        frozen_upstream=manifest.get('config',{}).get('plan_nro_upstream',False)
        if type(frozen_upstream)is not bool or frozen_upstream!=upstream_plan['enabled']:
            raise ValueError('UPSTREAM_PLAN_FROZEN_MANIFEST_MISMATCH')
        if project.get('blocking_issues'):raise ValueError('PROJECT_INPUT_BLOCKED:'+str(project['blocking_issues']))
        project['surfaces']['analysis_crs']=project['metric_crs']
        prepared=out/'prepared';prepared.mkdir()
        source_path=out/'source-bundle/data/project-input.json'
        if mode=='SOLVE':
            parent=verify_prepared(request['prepared_directory'],manifest)
            if sha(parent/'project-input.json')!=sha(source_path):raise ValueError('PREPARED_SOURCE_INPUT_MISMATCH')
            for path in parent.rglob('*'):
                if path.is_file():
                    dest=prepared/path.relative_to(parent);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,dest)
        elif request.get('manual_revision_directory'):
            from manual_surface_review import apply_request
            revision=Path(request['manual_revision_directory']);revision_manifest=read(revision/'revision-manifest.json')
            parent=verify_prepared(revision_manifest['base_directory'],manifest)
            if sha(parent/'project-input.json')!=sha(source_path):raise ValueError('MANUAL_REVISION_SOURCE_INPUT_MISMATCH')
            prepared.rmdir()
            response=apply_request(dict(action='APPLY_VALIDATED',project_id=project['project_id'],input_directory=str(parent),
                output_directory=str(prepared),manual_revision_directory=str(revision),
                allow_shared_boundary_entry=project['settings'].get('allow_shared_boundary_entry',False)))
            if response.get('status')!='APPLIED_VALIDATED_REVISION':raise ValueError('MANUAL_REVISION_NOT_APPLIED:'+str(response))
        else:
            from generic_surface_admission import build_generic_admission
            record,admission=build_generic_admission(project,source_path=source_path)
            write(prepared/'record.json',record);write(prepared/'admission.json',admission)
            write(prepared/'design-surfaces.json',admission.get('design_surfaces',project['surfaces']))
        write(prepared/'project-input.json',read(source_path))
        admission=read(prepared/'admission.json')
        if admission.get('status')!='ADMITTED_RESEARCH' or admission.get('blocking_reasons'):
            emit('BLOCKED_GEOMETRY',reason=admission.get('blocking_reasons'),prepared_directory=str(prepared));return 3
        project['surfaces']=read(prepared/'design-surfaces.json')
        # User edits change surface inputs only. Fixed demand/positions stay frozen.
        from generic_project_model import prepare_project_model,write_solver_inputs,subset_for_root
        started=time.perf_counter();model=prepare_project_model(project,runtime)
        model['surfaces']=project['surfaces'];write_solver_inputs(out/'fixed-inputs',model)
        fixed_pins={p.name:sha(p)for p in(out/'fixed-inputs').glob('*.json')}
        seal_prepared(prepared,manifest);verify_prepared(prepared,manifest)
        timings.append(dict(phase='input-completeness-and-indoor-planning',status='PASS',elapsed_seconds=time.perf_counter()-started,finished_utc=_utc()))
        _record_timings(out,timings)
        native_request=dict(project_id=project['project_id'],project_name=project['name'],metric_crs=project['metric_crs'],
            output_directory=str(out),prepared_directory=str(prepared),input_directory=str(out/'fixed-inputs'),solver_directory=str(out/'solve'),
            currency=project['price_catalog']['currency'],local_geotiff=project['settings'].get('local_geotiff'),
            source_upstream_policy=project['settings'].get('source_upstream_policy','STRICT_VERIFIED'),
            plan_nro_upstream=upstream_plan['enabled'],service_zone_policy=zone_policy)
        native_path=out/'native-request.json';write(native_path,native_request)
        def native(results):
            command=[sys.executable,'-B',str(runtime/'multisource_runtime/generic_native_export.py'),str(native_path)]
            if not results:command.append('--surfaces-only')
            stage('native-results'if results else 'native-surfaces',command,600)
            verify_native_export(out,require_results=results)
        native(False)
        if mode=='PREPARE':
            write_report(out,project)
            emit('PREPARED',prepared_directory=str(prepared),project_id=project['project_id'],progress=100,native_export_verified=True);return 0
        def solve_assignment(project,model,work,fixed_directory,prefix=''):
            fixed_pins={p.name:sha(p)for p in fixed_directory.glob('*.json')}
            roots=sorted({b['pm_code']for b in model['buildings'].values()});root_requests=[];reused_districts=[]
            for index,root in enumerate(roots):
                part=subset_for_root(model,project,root,runtime);folder=work/'districts'/('PM_'+str(index+1));fixed=folder/'fixed-inputs'
                write_solver_inputs(fixed,part)
                write(fixed/'surface-admission.json',admission)
                reuse_source=request.get('reuse_completed_districts_from')
                if reuse_source:
                    if upstream_plan['enabled']or zone_policy=='CONTIGUOUS_CLOSED_REGION':
                        from generic_upstream_downstream_proposals import find_proposals_from_sources as find_reusable_district_from_sources,verify_proposals as verify_receipt
                    else:
                        from generic_district_reuse import find_reusable_district_from_sources,verify_receipt
                    reuse_started=time.perf_counter()
                    try:
                        receipt=find_reusable_district_from_sources(reuse_source,project=source_project_snapshot,
                            fixed_directory=fixed,root_code=root,assignment_id=work.name if prefix else 'BASELINE',runtime_root=runtime)
                        verify_receipt(receipt)
                    except (ValueError,OSError,KeyError,TypeError)as error:
                        write(folder/'downstream-reuse.json',dict(status='NOT_REUSED',reason=str(error),fresh_search_required=True))
                    else:
                        root_requests.append(receipt['request_path']);reused_districts.append(receipt)
                        write(folder/'downstream-reuse.json',receipt)
                        proposal_migration=upstream_plan['enabled']or zone_policy=='CONTIGUOUS_CLOSED_REGION'
                        timings.append(dict(phase=prefix+'pm'+str(index+1)+'-reuse',label=root+' · 当前引擎重核下游候选'if proposal_migration else root+' · 核对并复用完整下游结果',
                            status='REVALIDATED_DOWNSTREAM_PROPOSALS_CURRENT_ENGINE'if proposal_migration else'REUSED_IDENTICAL_FROZEN_DOWNSTREAM',finished_utc=_utc(),elapsed_seconds=time.perf_counter()-reuse_started,
                            source_job=receipt['source_job'],source_request=receipt['request_path'],
                            full_global_replay_still_required=True))
                        _record_timings(out,timings)
                        emit('RUNNING',event='IDENTICAL_DOWNSTREAM_REUSED',phase=prefix+'pm'+str(index+1)+'-reuse',
                            root_code=root,source_job=receipt['source_job'],full_global_replay_still_required=True)
                        continue
                ports=sum(b['ports']for b in part['buildings'].values());n=len(part['buildings'])
                maximum=min(6,n);minimum=max(1,math.ceil(ports/288))
                if minimum>maximum:raise ValueError('PM_OUTLET_OR_FEEDER_CAPACITY_INSUFFICIENT:'+root)
                guides={'COST':['SPT','MST_NEAR','COST_SHARE','LENGTH_SHARE'],'LENGTH':['SPT','MST_NEAR','LENGTH_SHARE']}
                from generic_group_constraints import district_group_constraints,local_strategy_groups
                groups=local_strategy_groups(project.get('groups',[]),set(part['buildings']))
                entry_contracts=district_group_constraints(project['surfaces']['layers']['buildings'],project.get('groups',[]),set(part['buildings']))
                if groups:
                    for key in guides:guides[key]+= ['COURTYARD_NEAR','COURTYARD_SINGLE_SHARED']
                    if len(groups)==2:
                        for key in guides:guides[key]+=['COURTYARD_PAIRED_NEAR','COURTYARD_SHARED']
                options=project['settings'].get('search',{})
                budgets=dict(graph_seconds=300,tree_seconds=90,partition_seconds=180,replay_seconds=240,
                    group_seconds=.02,optical_seconds=1.,refine_seconds=180,feedback_seconds=3,junction_seconds=4,exchange_seconds=3,well_review_seconds=30.)
                # Bounded tuning changes search effort, never validation or constraints.
                for key,value in options.get('budgets',{}).items():
                    if key=='upstream_seconds':
                        if type(value)not in(int,float)or not math.isfinite(value)or not 0<value<=1800:
                            raise ValueError('SEARCH_BUDGET_INVALID:'+key)
                        continue  # Whole-network search, never a district command.
                    if key not in budgets or type(value)not in(int,float)or not math.isfinite(value)or value<=0:raise ValueError('SEARCH_BUDGET_INVALID:'+key)
                    budgets[key]=min(float(value),1800.)
                child=dict(engine_root=str(runtime),project_id=project['project_id'],metric_crs=project['metric_crs'],root_code=root,
                    input_directory=str(fixed),output_directory=str(folder/'solve'),surface_admission_file=str(fixed/'surface-admission.json'),
                    require_source_contract=True,no_roads_confirmed=project['settings'].get('no_roads_confirmed',False),
                    price_catalog=project['price_catalog'],group_counts=list(range(minimum,maximum+1)),guides=guides,
                    partition_orders=2,replay_limit=min(12,max(2,int(options.get('replay_limit',6)))),budgets=budgets,
                    generic_group_entry_groups=groups,
                    generic_group_entry_contracts=entry_contracts,
                    generic_portal_groups=project.get('groups',[]),
                    maximum_shared_boundary_entries_per_group=project['surfaces']['routing_policy'].get('maximum_shared_boundary_entries_per_group',2),
                    well_review_maxpairs=int(options.get('well_review_maxpairs',30)),
                    courtyard_entry_search=dict(enabled=bool(groups),groups=groups),allow_shared_boundary_entry=project['settings'].get('allow_shared_boundary_entry',False))
                child_path=folder/'request.json';write(child_path,child);root_requests.append(str(child_path))
                solver=runtime/'multisource_runtime/eja_solver.py'
                stage(prefix+'pm'+str(index+1)+'-graph',[sys.executable,'-B',str(solver),'graph',str(child_path)],budgets['graph_seconds']+60)
                for objective in ['COST','LENGTH']:
                    for phase in ['screen','refine','replay']:
                        stage(prefix+'pm'+str(index+1)+'-'+objective+'-'+phase,[sys.executable,'-B',str(solver),phase,str(child_path),objective],1800)
            aggregate=dict(runtime_root=str(runtime),project=project,fixed_input_directory=str(fixed_directory),
                fixed_files_sha256=fixed_pins,root_requests_sha256={path:sha(path)for path in root_requests},
                root_requests=root_requests,reused_districts=reused_districts,output_directory=str(work/'solve'))
            if upstream_plan['enabled']:
                aggregate['upstream_request_path']=str(out/'pm-assignment-probe/request.json')
                aggregate['upstream_request_sha256']=sha(out/'pm-assignment-probe/request.json')
            aggregate_path=work/'aggregate-request.json';write(aggregate_path,aggregate)
            stage(prefix+'whole-project-replay',[sys.executable,'-B',str(runtime/'multisource_runtime/generic_project_replay.py'),str(aggregate_path)],3600 if upstream_plan['enabled']else 900)
            return work/'solve'

        from generic_pm_assignment import propose_assignments,apply_assignment
        from generic_assignment_portfolio import select_portfolio
        route_costs={};probe_audit=dict(status='NOT_REQUESTED')
        enabled=project['settings'].get('allow_pm_reassignment',False)
        if upstream_plan['enabled']or(enabled and len(project['root_assignments']) and len(set(project['root_assignments'].values()))>1):
            probe=out/'pm-assignment-probe';probe.mkdir()
            probe_request=dict(engine_root=str(runtime),project_id=project['project_id'],metric_crs=project['metric_crs'],
                root_code=sorted(set(project['root_assignments'].values()))[0],input_directory=str(out/'fixed-inputs'),
                output_directory=str(probe/'solve'),surface_admission_file=str(prepared/'admission.json'),
                require_source_contract=True,no_roads_confirmed=project['settings'].get('no_roads_confirmed',False),
                price_catalog=project['price_catalog'],generic_group_entry_groups=project.get('groups',[]),
                generic_portal_groups=project.get('groups',[]),
                maximum_shared_boundary_entries_per_group=project['surfaces']['routing_policy'].get('maximum_shared_boundary_entries_per_group',2),
                allow_shared_boundary_entry=project['settings'].get('allow_shared_boundary_entry',False))
            probe_path=probe/'request.json';write(probe_path,probe_request)
            probe_project=probe/'project-input.json';write(probe_project,project)
            try:
                stage('pm-assignment-probe-graph',[sys.executable,'-B',str(runtime/'multisource_runtime/eja_solver.py'),'graph',str(probe_path)],360)
                stage('pm-assignment-legal-routes',[sys.executable,'-B',str(runtime/'multisource_runtime/generic_pm_assignment.py'),
                    'routes',str(probe_path),str(probe_project),str(probe/'route-costs.json')],180)
                probe_audit=read(probe/'route-costs.json');route_costs=probe_audit['route_costs']
            except InterruptedError:raise
            except Exception as error:
                if upstream_plan['enabled']:raise
                probe_audit=dict(status='SKIPPED',reason=str(error),original_assignment_retained=True,
                    missing_route_not_replaced_with_euclidean_distance=True)
        variants=propose_assignments(project,route_costs,maximum_candidates=3)
        write(out/'pm-assignment-proposals.json',dict(probe=probe_audit,variants=variants,
            source_pm_fields_modified=False,selection_requires_complete_replay=True))
        portfolio=[]
        for variant in variants:
            label=variant['id'];variant_project=apply_assignment(project,variant)
            work=out if not enabled else out/'assignment-variants'/label
            try:
                work.mkdir(parents=True,exist_ok=True)
                variant_model=model if label=='BASELINE'else prepare_project_model(variant_project,runtime)
                variant_model['surfaces']=project['surfaces']
                fixed_directory=out/'fixed-inputs'if label=='BASELINE'else work/'fixed-inputs'
                if label!='BASELINE':write_solver_inputs(fixed_directory,variant_model)
                write(work/'pm-assignment.json',variant)
                solver_directory=solve_assignment(variant_project,variant_model,work,fixed_directory,
                    prefix=(label.lower()+'-')if enabled else '')
                portfolio.append(dict(id=label,status='PASS',solver_directory=str(solver_directory),assignment_proof=variant))
            except InterruptedError:raise
            except Exception as error:
                if not enabled:raise
                portfolio.append(dict(id=label,status='FAILED',error=str(error),assignment_proof=variant))
            write(out/'pm-assignment-runs.json',portfolio)
        if enabled:
            from generic_source_context import context_sha256
            context=model.get('source_context')
            select_portfolio(portfolio,out/'solve',expected_demand=[project['inventory']['imb'],project['inventory']['pbo'],project['inventory']['households']],
                expected_scope=estimate_scope(project,context),
                expected_currency=project['price_catalog']['currency'],expected_context_sha256=context_sha256(context)if context else None)
        verify_prepared(prepared,manifest);native(True)
        write_report(out,project)
        emit('COMPLETE',prepared_directory=str(prepared),project_id=project['project_id'],progress=100,native_export_verified=True,
            source_inventory=project['inventory'],strategy_selection='COMPLETE_QUOTE_COST_AND_PRICE_FREE_LENGTH',global_optimum_claimed=False,
            source_upstream_policy=project['settings'].get('source_upstream_policy','STRICT_VERIFIED'),
            planned_upstream_enabled=upstream_plan['enabled'],estimate_scope=estimate_scope(project,model.get('source_context')),
            source_upstream_pending=project['settings'].get('source_upstream_policy')=='PRESERVE_PENDING_CONTEXT')
        return 0
    except InterruptedError as error:
        emit('CANCELLED',reason=str(error));return 2
    except Exception as error:
        if out:write(out/'failure.json',dict(error=str(error),traceback=traceback.format_exc()))
        emit('FAILED',reason=str(error));return 1
    finally:
        if lock:lock.unlink(missing_ok=True)
