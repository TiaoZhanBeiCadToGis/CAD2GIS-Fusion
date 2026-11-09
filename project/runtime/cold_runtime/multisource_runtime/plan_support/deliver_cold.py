"""Package only current fully checked cold-start results and their metrics."""
from pathlib import Path
import sys,json,csv,shutil,html,hashlib,os
ROOT=Path(os.environ.get('FIBERWEAVE_PROJECT_ROOT',str(Path(__file__).resolve().parents[2])));OUT=Path(os.environ.get('FIBERWEAVE_SOLVER_OUTPUT',str(ROOT/'outputs/plan-cold-start-nine-constraints-20261105')))
sys.stdout.reconfigure(encoding='utf8')
from audit_constraints import require_eligible
from constraint_gate import select_length
def read(p):return json.loads(Path(p).read_text('utf8'))
def dump(p,v):Path(p).write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),'utf8')
ledger=[]
for folder in OUT.glob('*/replays-v2/GROUP*-*-*'):
    if not (folder/'constraint-well-review.json').exists():continue
    proof=require_eligible(folder);a=read(folder/'accounting.json');q=read(folder/'verification.json');p=read(folder/'design-records.json')
    ledger.append(dict(folder=str(folder),variant=folder.parents[1].name,candidate=folder.name,mode=p['goal_candidate']['mode_generated'],**a,length_objective_m=q['cable_m']+q['civil_unique_m'],gate_counts=proof['details']['geometry']['entrance']['counts']))
assert ledger
selected={'COST':min(ledger,key=lambda r:(r['total_mad'],r['length_objective_m'],r['candidate'])),'LENGTH':select_length(ledger)}
for mode,r in selected.items():
    folder=Path(r['folder']);dest=OUT/'delivery'/mode;dest.mkdir(parents=True,exist_ok=True)
    for file in folder.glob('*.json'):shutil.copy2(file,dest/file.name)
    audit=read(dest/'constraint-audit.json');old=read(dest/'group-entry-audit.json');entry=audit['details']['geometry']['entrance']
    dump(dest/'group-entry-audit.json',dict(old,**entry,final_public_unauthorized_length_m=sum(x['outside_allowed_m'] for rows in audit['details']['geometry']['outside_allowed'].values() for x in rows)))
    dump(dest/'delivery-summary.json',r)
from source_accounting import manual_statistics
manual=manual_statistics(read(OUT/'inputs/original-records.json'))
manualcost=manual['total_without_contingency_mad'];mc=manual['length_fields']['CABLE']['field_total_m'];mi=manual['length_fields']['INFRASTRUCTURE']['field_total_m']
rows=[['光缆长度/m',mc,*[selected[m]['cable_field_m'] for m in selected]],['土建长度/m',mi,*[selected[m]['infra_field_m'] for m in selected]],['PTECH总数/个',141,*[read(OUT/'delivery'/m/'verification.json')['layer_counts']['PTECH'] for m in selected]],['成本/万MAD HT',manualcost/10000,*[selected[m]['total_mad']/10000 for m in selected]],['成本下降率/%','—',*[100*(1-selected[m]['total_mad']/manualcost) for m in selected]],['长度联合下降率/%','—',*[100*(1-selected[m]['joint_field_m']/(mc+mi)) for m in selected]]]
for label,key,base in [('光缆与土建联合长度/m','joint_field_m',mc+mi),('光缆加去重施工长度目标/m','length_objective_m',None)]:rows.append([label,base,*[selected[m][key] for m in selected]])
for layer in ['SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO']:rows.append([layer+'对象数','本表不重统计人工明细',*[read(OUT/'delivery'/m/'verification.json')['layer_counts'][layer] for m in selected]])
for k,label in [('civil','土建费'),('ptech','技术点费'),('cable','光缆费'),('boxes','箱盒费'),('pm','PM费')]:rows.append([label+'/万MAD',manual['cost_components_without_contingency_mad'].get('infrastructure' if k=='civil' else k,0)/10000,*[selected[m]['cost_components_mad'][k]/10000 for m in selected]])
for k in ['CHAMBRE','ANCRAGE FACADE','IMMEUBLE']:rows.append(['PTECH '+k,'—',*[read(OUT/'delivery'/m/'verification.json')['ptech_types'].get(k,0) for m in selected]])
for k,label,base in [('pbo_count','PBO数',100),('bpe_count','BPE数',18),('pbo_ports','PBO端口数',1260),('households','需求户数',1018),('mandatory_missing_count','必需属性待确认位置',None)]:rows.append([label,base,*[read(OUT/'delivery'/m/'verification.json')[k] for m in selected]])
for k in ['G1','G2','G3']:rows.append([k+'共边入口/处','未按新规则审计',*[selected[m]['gate_counts'][k] for m in selected]])
rows.append(['8米井距审查组数','—',*[read(OUT/'delivery'/m/'well-review-ledger.json')['initial_pair_count'] for m in selected]])
rows.append(['本次接受井合并数','—',*[read(OUT/'delivery'/m/'well-review-ledger.json')['accepted_count'] for m in selected]])
def fmt(v):return '—' if v is None else f'{v:.2f}' if isinstance(v,float) else str(v)
with (OUT/'Plan从零求解_完整指标.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f);w.writerow(['指标','人工原方案','新成本候选','新纯长度候选']);w.writerows([[fmt(v) for v in r] for r in rows])
table='<table><tr><th>指标</th><th>人工原方案</th><th>新成本候选</th><th>新纯长度候选</th></tr>'+''.join('<tr>'+''.join('<td>'+html.escape(fmt(v))+'</td>' for v in r)+'</tr>' for r in rows)+'</table>'
notes=['本轮从场勘面和固定源点重新生成可见图、入口组合、PM分配、传输主干和配线树，未读取旧方案公共图、室外路线、分组、入口组合或完整候选作为输入。复用的是通用算法和已确认的源资料，不是旧线路。',
'每份新候选九类当前规则核验通过，第9类仍披露未知必需属性；工程许可、实际楼高等外部依据未假填，不称正式施工验收。',
'建筑面零工程容差，道路边界1米。用户明确允许的选定共边入口每组≤2，明显开口不计数；0008固定末端约15厘米例外保留。',
'51栋1018户、3SITE、100固定PBO、49源楼内光缆及100源楼内设施走向保留；容量与芯数重新配置。',
'技术点8米内审查、5米内优先，仅统计CHAMBRE。两套方案各一组7.790米已评估并保留，没有强制合并；完整理由见各候选well-review-ledger.json。',
'成本含楼内外土建、光缆、PM、箱盒和技术点，不含10%预备费、不另加VAT。人工精确值147.23万，旧图147.27万为显示差异。',
'图表土建长度按完整LONGUEUR字段总和，选优长度目标为累计光缆加去重设施长度，土建费用按敷设方式去重，两个长度口径分别披露。',
'纯长度按同一可行条件求解，价格仅用于事后概算，不进入长度选优。有限入口、分区与拓扑搜索不证明全局最优。',
'当前只纳入两套完成当前核验的有限候选；失败输入适配和拒绝事务保留日志，不计作有效方案。原G72、G77、v2数据和已安装插件保留。']
body='<!doctype html><meta charset="utf-8"><title>Plan从零求解</title><style>body{max-width:1400px;margin:32px auto;font:16px/1.8 Microsoft YaHei;color:#14334e}table{width:100%;border-collapse:collapse}td,th{border:1px solid #b6cadb;padding:10px;text-align:right}td:first-child,th:first-child{text-align:left}th{background:#174d7c;color:white}li{margin:10px 0}</style><h1>Plan九类约束从零求解</h1>'+table+'<h2>生成与核验口径</h2><ol>'+''.join('<li>'+html.escape(n)+'</li>' for n in notes)+'</ol><p><a href="Plan从零求解_完整指标.csv">下载完整指标CSV</a></p>'
(OUT/'打开查看_Plan新方案与指标.html').write_text(body,'utf8')
dump(OUT/'新方案交付与指标.json',{'status':'CURRENT_NINE_CATEGORY_RESEARCH_RULES_CHECKED','selected':selected,'valid_candidates':len(ledger),'metrics':rows,'notes':notes,'cold_start_input_receipt':read(OUT/'cold-start-inputs.json'),'official_acceptance':False})
print(json.dumps({'selected':selected,'metric_rows':len(rows)},ensure_ascii=False))
