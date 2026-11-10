"""Produce a readable report from completed, verified EJA delivery artifacts."""
import argparse,hashlib,html,json
from datetime import datetime
from pathlib import Path

def read(path):return json.loads(path.read_text('utf8'))
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('job');args=parser.parse_args();job=Path(args.job)
    state=read(job/'run-status.json');assert state['status']=='COMPLETE',state
    withdrawn=job/'user-building-crossing-review.json'
    if withdrawn.is_file() and read(withdrawn).get('candidate_recommendation_suspended'):
        raise ValueError('WITHDRAWN_BUILDING_BOUNDARY_CONFLICT_REQUIRES_NEW_SOLVE')
    native=read(job/'native-export-proof.json');assert native['status']=='NATIVE_REOPEN_VERIFIED'
    for name,digest in {**native['files_sha256'],**native['assets_sha256']}.items():assert sha(job/name)==digest,name
    manual=read(job/'manual-comparison.json');carrier=read(job/'shared-carrier-audit.json')
    parent=Path(read(job/'prepared-parent-proof.json')['parent_prepared_directory'])/'design-surfaces.json'
    assert sha(parent)==sha(job/'prepared/design-surfaces.json'),'LATEST_SURFACE_BYTES_MISMATCH'
    results={};manual_c=manual['length_fields']['CABLE']['field_total_m'];manual_i=manual['length_fields']['INFRASTRUCTURE']['field_total_m'];manual_cost=manual['total_without_contingency_mad']
    for mode in ['COST','LENGTH']:
        folder=job/'solve/delivery'/mode;account=read(folder/'accounting.json');verify=read(folder/'verification.json');proof=read(folder/'solver-proof.json')
        assert verify['status']=='PASS' and proof['status']=='PASS'
        assert (verify['buildings'],verify['households'],verify['pbo_count'])==(47,804,93)
        assert carrier[mode]['status']=='PASS' and abs(carrier[mode]['quote_geometry_difference_m'])<.001
        package=read(folder/'design-records.json')
        results[mode]=dict(account,buildings=verify['buildings'],households=verify['households'],pbo_count=verify['pbo_count'],
            pbo_ports=verify['pbo_ports'],ptech_count=len(package['layers']['PTECH']),layer_counts=verify['layer_counts'],
            mandatory_missing_count=verify['mandatory_missing_count'],
            cost_reduction_percent=100*(1-account['total_mad']/manual_cost),
            joint_length_reduction_percent=100*(1-account['joint_field_m']/(manual_c+manual_i)),
            native_qgz=str(job/f'候选_{mode}.qgz'),carrier_audit=carrier[mode]['groups']['OUTDOOR_UNDERGROUND'])
    times=read(job/'stage-timings.json');elapsed=sum(row['elapsed_seconds'] for row in times)
    wall_elapsed=(datetime.fromisoformat(state['time_utc'])-min(datetime.fromisoformat(r['started_utc']) for r in times)).total_seconds()
    metric=dict(status='VERIFIED_PROVISIONAL_RESEARCH',input_surface_sha256=sha(parent),same_latest_three_class_surface=True,
        manual=manual,results=results,stage_elapsed_seconds=elapsed,wall_elapsed_seconds=wall_elapsed,stages=times,
        independent_cancelled_preflight_attempts_excluded=True,global_optimum_claimed=False)
    (job/'本轮新版求解指标.json').write_text(json.dumps(metric,ensure_ascii=False,indent=2),'utf8')
    cost,length=results['COST'],results['LENGTH']
    source=read(job/'fixed-inputs/original-records.json')
    table=[['指标','人工原图','新成本候选','新长度候选'],
        ['概算／万 MAD HT',f'{manual_cost/10000:.4f}',f"{cost['total_mad']/10000:.4f}",f"{length['total_mad']/10000:.4f}"],
        ['光缆字段长度／m',f'{manual_c:.2f}',f"{cost['cable_field_m']:.2f}",f"{length['cable_field_m']:.2f}"],
        ['设施字段长度／m',f'{manual_i:.2f}',f"{cost['infra_field_m']:.2f}",f"{length['infra_field_m']:.2f}"],
        ['去重设施几何长度／m','另见人工概算',f"{cost['civil_unique_m']:.2f}",f"{length['civil_unique_m']:.2f}"],
        ['PTECH／个',str(len(source['layers']['PTECH'])),str(cost['ptech_count']),str(length['ptech_count'])],
        ['光缆／条',str(len(source['layers']['CABLE'])),str(cost['layer_counts']['CABLE']),str(length['layer_counts']['CABLE'])],
        ['设施／条',str(len(source['layers']['INFRASTRUCTURE'])),str(cost['layer_counts']['INFRASTRUCTURE']),str(length['layer_counts']['INFRASTRUCTURE'])],
        ['成本下降率','—',f"{cost['cost_reduction_percent']:.2f}%",f"{length['cost_reduction_percent']:.2f}%"],
        ['联合字段长度下降率','—',f"{cost['joint_length_reduction_percent']:.2f}%",f"{length['joint_length_reduction_percent']:.2f}%"],
        ['室外共用管道／段','—',str(cost['carrier_audit']['shared_carrier_count']),str(length['carrier_audit']['shared_carrier_count'])],
        ['室外共用管道去重长度／m','—',f"{cost['carrier_audit']['shared_carrier_unique_m']:.2f}",f"{length['carrier_audit']['shared_carrier_unique_m']:.2f}"]]
    md=['# EJA02 最新三类地面求解结果','',
        '本轮从最新版地面重新建图与求解，没有把旧线路作为新方案。建筑面避让，道路执行原定穿路规则，其余地面允许公共管道、光缆合法直连。固定 PM、IMB、93 个 PBO 和原楼内几何保留。','',
        ' | '.join(table[0]),' | '.join(['---']*4)]+[' | '.join(row) for row in table[1:]]
    recovered=(job/'recovery-proof.json').is_file()
    recovery_text='首次长度交付回放因约 0.035 毫米数值重合节点索引失败。修复后对两种候选重新完整回放，原失败记录和恢复证明均保留，失败及恢复运行耗时都计入上面的合计。' if recovered else '本轮直接使用修正后的建筑面重新建图、求解、回放及原生导出，阶段失败记录以表中实际状态为准。'
    md+=['','费用含室内外，采用同一计价规则，不含预备费和增值税。光缆逐条计量，共用管道土建去重计量。',
        '青色为管道、橙色为光缆；同一通道上的两种线色表示承载关系，不表示挖两条沟。共用统计来自明确承载关系表，没有按空间邻近推测。','',
        f'两方案均覆盖 47 栋、804 户和全部 93 个固定 PBO；配置端口分别为 {cost["pbo_ports"]}、{length["pbo_ports"]}。八层 141 业务字段原生重开核验通过。',
        f'必填属性待确认分别 {cost["mandatory_missing_count"]}、{length["mandatory_missing_count"]} 项，未用无依据值填补。研究边界尚需人工复核，不代表施工许可或全局最优。','',
        '## 查看图纸','',
        '- [新成本候选](候选_COST.qgz) · [成本线路图](COST_新版三类地面_线路图.png)',
        '- [新长度候选](候选_LENGTH.qgz) · [长度线路图](LENGTH_新版三类地面_线路图.png)',
        '- [本轮通行面](通行网络与待核项.qgz) · [共享承载核验](shared-carrier-audit.json)','',
        '插件选择 EJA02 → 多源通行设计 → 查看本次核验成果 → 选择 COST 或 LENGTH → 加载当前候选。',
        '也可用打开已有任务选择本目录；仅加载当前候选，不会重新运行求解。','',
        '## 阶段耗时','',f'本轮各阶段运行合计 {elapsed:.2f} 秒（{elapsed/60:.2f} 分钟）。从本轮开始到完成的墙钟时间为 {wall_elapsed/60:.2f} 分钟，包含中途诊断修复间隔。缓存复用单独记录，未记为重新模型推理；此前两次受控取消的预检查另存，不计入本轮。','',
        recovery_text,'',
        '阶段 | 状态 | 秒','--- | --- | ---']
    md += [f"{r['label']} | {r['status']} | {r['elapsed_seconds']:.2f}" for r in times]
    (job/'本轮新版求解说明.md').write_text('\n'.join(md),'utf8')
    rows=''.join('<tr>'+''.join(f'<{("th" if i==0 else "td")}>{html.escape(c)}</{("th" if i==0 else "td")}>' for c in row)+'</tr>' for i,row in enumerate(table))
    time_rows=''.join('<tr><td>'+html.escape(r['label'])+'</td><td>'+html.escape(r['status'])+'</td><td>'+f"{r['elapsed_seconds']:.2f}"+'</td></tr>' for r in times)
    body=f'''<!doctype html><meta charset="utf-8"><title>EJA02 新版三类地面求解</title>
    <style>body{{font:17px 'Microsoft YaHei',sans-serif;max-width:1250px;margin:32px auto;padding:0 20px;color:#17334b;line-height:1.7}}table{{border-collapse:collapse;width:100%}}td,th{{padding:10px;border:1px solid #b6c8d6;text-align:center}}th{{background:#123b5b;color:white}}img{{width:100%}}a{{color:#006ca5}}h1,h2{{line-height:1.3}}</style>
    <h1>EJA02 · 新版三类地面求解结果</h1><p>最新版地面重新建图。建筑避让，道路按规则穿越，其余地面允许合法直连；费用含室内外、不含预备费。原生工程已重开核验。</p>
    <table>{rows}</table><p>47 栋 / 804 户 / 93 个固定 PBO；原楼内几何保留。共用管道土建只计一次，光缆各自计长、计价。</p>
    <p><a href="候选_COST.qgz">打开成本 QGIS</a> · <a href="候选_LENGTH.qgz">打开长度 QGIS</a> · <a href="本轮新版求解说明.md">完整说明与阶段耗时</a> · <a href="shared-carrier-audit.json">承载关系核验</a></p>
    <h2>新成本候选</h2><img src="COST_新版三类地面_线路图.png"><h2>新长度候选</h2><img src="LENGTH_新版三类地面_线路图.png">
    <h2>阶段耗时</h2><p>阶段运行合计 {elapsed/60:.2f} 分钟；开始至完成 {wall_elapsed/60:.2f} 分钟。影像缓存复用，不代表新推理。{recovery_text}</p>
    <table><tr><th>阶段</th><th>状态</th><th>秒</th></tr>{time_rows}</table>
    <p>青色为管道，橙色为管内光缆。研究边界及缺少依据的属性保留待核，不代表施工许可或全局最优。</p>'''
    (job/'打开查看_本轮新版图纸与指标.html').write_text(body,'utf8')
    (job/'打开查看_多源设计与阶段耗时.html').write_text(body,'utf8')
    print(json.dumps(dict(results=results,stage_elapsed_seconds=elapsed),ensure_ascii=False,indent=2))

if __name__=='__main__':main()
