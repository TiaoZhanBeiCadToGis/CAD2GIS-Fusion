"""Evidence-bound comparison of complete EJA physical-entry experiments."""
from collections import Counter
from datetime import datetime
import html
import json
from pathlib import Path
import sys

from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform
import eja_solver as solver
from courtyard_entry_routing import measure_shared_trunk

root=Path(sys.argv[1]).resolve()
baseline=Path(solver.read(root/'baseline.json')['directory'])
cases=[('原方案：多入口',baseline),('各组单入口',root/'SINGLE_NEAR'),
       ('各组单入口：共享树构网',root/'SINGLE_SHARED'),
       ('配对共管：近邻构网',root/'PAIRED_NEAR'),('配对共管：共享构网',root/'PAIRED_SHARED')]
rows=[];evidence=[]


def summary(title,job,mode):
    folder=job/'solve/delivery'/mode
    package=solver.read(folder/'design-records.json');quote=solver.read(folder/'verification.json')
    account=solver.read(folder/'accounting.json');proof=solver.read(folder/'solver-proof.json')
    selection=solver.read(folder/'selection.json');contract=proof.get('courtyard_entry_contract')
    row=dict(case=title,job=str(job),mode=mode,**account,counts={k:len(v) for k,v in package['layers'].items()},
             chamber_count=quote['ptech_types'].get('CHAMBRE',0),ptech_types=quote['ptech_types'],
             households=quote['households'],buildings=quote['buildings'],pbo_count=quote['pbo_count'],pbo_ports=quote['pbo_ports'],
             missing_required=quote['mandatory_missing_count'],capacity_status=quote['capacity_checks']['status'],
             crossings=proof['crossings']['full_crossings'],non_normal_crossings=proof['crossings']['non_normal_events'],
             full_replayed=selection['replayed'],feasible=selection['feasible'],screens=selection['total_screen_plans'],
             qgz=str(job/('候选_'+mode+'.qgz')),qgz_sha256=solver.sha(job/('候选_'+mode+'.qgz')))
    if contract:
        tree=solver.load_graph(package['goal_candidate']['screen']['tree'])
        external=[]
        for group in contract['groups'][:2]:
            region=shape(group['region'])
            external.append(next(n for n in group['gate_edge'] if n in tree and not region.covers(shape(tree.nodes[n]['geometry']))))
        measured=measure_shared_trunk(tree,external)
        row['actual_common_upstream_m']=measured['shared_trunk_m']
        solver.dump(folder/'actual-shared-trunk.json',measured)
        row['entries']=[g['entry_count'] for g in proof['courtyard_entry_audit']['groups'][:2]]
        row['pair_common_approach']=bool(contract.get('paired_approach'))
        assert row['entries']==[1,1] and all(g['status']=='PASS' for g in proof['courtyard_entry_audit']['groups'])
        native=solver.read(job/'native-completion.json');assert native['status']=='PASS'
        avoid=solver.read(job/'public-building-avoidance-audit.json')[mode]
        row['public_building_intrusion_m']=avoid['public_trunk_inside_building_m']
        row['foreign_private_intrusion_m']=avoid['private_entry_inside_foreign_building_m']
        assert avoid['status']=='PASS'
        carriers=solver.read(job/'shared-carrier-audit.json')[mode];assert carriers['status']=='PASS'
        row['carrier_relations']=carriers['relationship_count']
        assert solver.sha(job/'prepared/design-surfaces.json')==solver.read(root/'baseline.json')['surface_sha256']
        indoor=solver.read(folder/'indoor-audit.json')
        assert indoor['status']=='PASS' and indoor['terminal_connections']==47 and not indoor['source_route_geometry_changed']
        row['fixed_indoor_segments']=indoor['fixed_route_segments']
        assert proof['fixed_source_identity']['status']=='PASS'
        tf=Transformer.from_crs(package['crs'],32629,always_xy=True).transform
        wells=[(r['properties']['CODE'],transform(tf,shape(r['geometry']))) for r in package['layers']['PTECH']
               if r['properties']['TYPE']=='CHAMBRE']
        close=[]
        for i,(code,point) in enumerate(wells):
            for other,geometry in wells[i+1:]:
                distance=point.distance(geometry)
                if distance<8:
                    close.append(dict(first=code,second=other,distance_m=distance,priority=distance<5,
                                      action='REVIEW_NOT_AUTOMATIC_MERGE'))
        solver.dump(folder/'near-well-review.json',dict(threshold_m=8,priority_threshold_m=5,pairs=close))
        row['wells_under_8m']=len(close)
        row['wells_under_5m']=sum(r['priority'] for r in close)
    else:
        original_counts=solver.read(root/('baseline-'+mode+'-entry-counts.json'))
        row['entries']=[g['entry_count'] for g in original_counts['groups']]
        row['actual_common_upstream_m']=None
    assert (row['buildings'],row['households'],row['pbo_count'],row['pbo_ports'])==(47,804,93,1116)
    assert row['capacity_status']=='PASS' and row['non_normal_crossings']==0
    return row


for title,job in cases:
    for mode in ['COST','LENGTH']:
        rows.append(summary(title,job,mode))
for row in rows:
    old=next(r for r in rows if r['mode']==row['mode'] and r['job']==str(baseline))
    row['cost_delta_from_previous_mad']=row['total_mad']-old['total_mad']
    row['cost_reduction_from_previous_percent']=100*(1-row['total_mad']/old['total_mad'])
    row['length_objective_reduction_from_previous_percent']=100*(1-row['length_objective_m']/old['length_objective_m'])
pair_selection={}
single_selection={}
for mode in ['COST','LENGTH']:
    paired=[r for r in rows if Path(r['job']).name.startswith('PAIRED_') and r['mode']==mode]
    chosen=min(paired,key=lambda r:r['total_mad'] if mode=='COST' else r['length_objective_m'])
    pair_selection[mode]=chosen['job']
    independent=[r for r in rows if Path(r['job']).name.startswith('SINGLE_') and r['mode']==mode]
    single_selection[mode]=min(independent,key=lambda r:r['total_mad'] if mode=='COST' else r['length_objective_m'])['job']
solver.dump(root/'comparison-case-selection.json',dict(paired=pair_selection,single=single_selection))
solver.dump(root/'全部候选指标与核验.json',dict(rows=rows,source=solver.read(root/'baseline.json'),
    paired_selection=pair_selection,single_selection=single_selection,official_acceptance=False,global_optimum_claimed=False))


def markdown_table(headers,body):
    return '| '+' | '.join(headers)+' |\n| '+' | '.join(['---']*len(headers))+' |\n'+''.join('| '+' | '.join(map(str,row))+' |\n' for row in body)


def html_table(headers,body):
    return '<table><tr>'+''.join('<th>'+html.escape(str(h))+'</th>' for h in headers)+'</tr>'+''.join('<tr>'+''.join('<td>'+html.escape(str(c))+'</td>' for c in row)+'</tr>' for row in body)+'</table>'


heading='# EJA02 两组单入口与外部共管比较\n\n'
intro='同一版已修正建筑面、OSM道路约束、Google冻结影像和公共候选图。新增线路树、馈线分组及完整资源回放；没有重跑影像模型。原成果保留，所有长度和造价均含室内外，不含预备费。\n\n'
md=heading+intro
page='<h1>EJA02 两组单入口与外部共管比较</h1><p>'+intro+'</p>'
cost_winner=min((r for r in rows if r['mode']=='COST'),key=lambda r:r['total_mad'])
length_winner=min((r for r in rows if r['mode']=='LENGTH'),key=lambda r:r['length_objective_m'])
recommendation=(f"本轮成本优先推荐{cost_winner['case']}，{cost_winner['total_mad']/10000:.4f}万MAD HT；"
                f"长度优先推荐{length_winner['case']}，长度目标{length_winner['length_objective_m']:.2f}米，"
                f"对应造价{length_winner['total_mad']/10000:.4f}万MAD HT。不同目标会选出不同候选，单入口和强制配对不应被当作所有项目的固定最优规则。")
md+='## 推荐及集成方式\n\n'+recommendation+'\n\n'
integration='项目独立配置与冻结输入 → 构网策略与入口拓扑组合 → 硬约束校验 → 分策略初筛 → 完整资源与造价回放 → 按成本或无价格长度目标分别选优。近邻接入、共享树是构网方法；各组单入口、配对汇合是拓扑策略。新图纸读取自己的组团及入口要求，不能照搬EJA02编号。本次不是任意新图纸自动识别组团的验证。'
md+=integration+'\n\n'
page+='<h2>推荐及集成方式</h2><p><strong>'+recommendation+'</strong></p><p>'+integration+'</p>'
if (root/'RECOMMENDED/native-completion.json').exists():
    page+='<p><a href="RECOMMENDED/候选_COST.qgz">直接打开优胜成本方案</a> · <a href="RECOMMENDED/候选_LENGTH.qgz">直接打开优胜长度方案</a></p>'
    md+='优胜组合：'+str(root/'RECOMMENDED/候选_COST.qgz')+'；'+str(root/'RECOMMENDED/候选_LENGTH.qgz')+'\n\n'
for mode in ['COST','LENGTH']:
    title='成本目标比较' if mode=='COST' else '纯长度目标比较'
    current=[r for r in rows if r['mode']==mode]
    headers=['方案','费用/万MAD HT','光缆/m','设施字段/m','联合字段/m','长度目标/m','PTECH/井','入口数（左/右）']
    data=[[r['case'],f"{r['total_mad']/10000:.4f}",f"{r['cable_field_m']:.2f}",f"{r['infra_field_m']:.2f}",
           f"{r['joint_field_m']:.2f}",f"{r['length_objective_m']:.2f}",str(r['counts']['PTECH'])+'/'+str(r['chamber_count']),
           '/'.join(map(str,r['entries']))]for r in current]
    md+='## '+title+'\n\n'+markdown_table(headers,data)+'\n'
    page+='<h2>'+title+'</h2>'+html_table(headers,data)
    for r in current:
        relative=Path(r['qgz']).relative_to(root).as_posix() if Path(r['job'])!=baseline else '../'+baseline.name+'/候选_'+mode+'.qgz'
        page+='<p><a href="'+html.escape(relative,quote=True)+'">'+r['case']+' · '+mode+' QGIS工程</a></p>'
        md+='- '+r['case']+'：'+r['qgz']+'\n'
    md+='\n'
    picture=mode+'_两组单入口_局部对比.png'
    page+='<img src="'+picture+'" style="width:100%">'
notes='联合字段长度为两层 LONGUEUR 之和；长度目标为逐条光缆几何长度加全设施平面去重长度。不同敷设方式的设施重叠仍分别计价，因此二者可能相差约31米。费用按同一套设施、光缆、箱盒、技术点和PM价格计算。全网重新求解会改变其他区段，不能把所有差额解释成仅删除一条入口。'
count_note='入口按现有建筑集合外包线的实际地下管道穿界位置计数。同一位置的多根光缆去重；原图右组按这一口径有3处穿界，包含支线进出，并非3组独立馈线。单入口两组均为1处。配对方案另外核验共同上游入口。计数线及其25厘米外包余量仅定义候选拓扑范围，不扩大建筑或可通行地面。'
md+='## 口径\n\n'+notes+'\n\n'+count_note+'\n\n'
page+='<h2>口径</h2><p>'+notes+'</p><p>'+count_note+'</p>'
headers=['约束','本轮保留及证据']
constraints=[['固定点位','1个PM、47栋IMB、93个PBO原位置保留；fixed_source_identity核验通过。'],
 ['层级及完整服务','804户完整分配，47个IMB接入终端；IMB叶节点不能跨楼转接。'],
 ['容量与端口','1116个PBO端口；容量、馈线芯数和分支限制由完整回放核验。'],
 ['建筑及相邻边界','建筑工程容差0；0257/0258相邻修正不变；公共线侵入、入楼线侵入别栋均独立核验为0。'],
 ['道路','同一道路面、1米边缘规则、短合法横穿；非正常横穿次数0。'],
 ['承载与安装','每条光缆的连续承载按显式关联和几何核验；不凭靠近推定共管；盒体支撑关联保留。'],
 ['技术点','8米内井对列复核清单、5米内优先，不强制合并；墙挂点、楼栋点不计井间距。不因三向直接选人孔。'],
 ['楼内及属性交付','原93段楼内设施及其路由保留；八层141字段；缺依据属性继续空缺待核。'],
 ['研究假设','建筑与道路尚非实测地面；场勘、产权及施工许可、局部研究边界和缺证据属性仍待确认。']]
md+='## 约束复核\n\n'+markdown_table(headers,constraints)+'\n'
page+='<h2>约束复核</h2>'+html_table(headers,constraints)
headers=['方案/目标','共用上游/m','道路横穿/次','缺必需属性/项','8米内井对/优先5米内','完整回放/通过']
data=[[r['case']+'/'+r['mode'],f"{r['actual_common_upstream_m']:.2f}" if r['actual_common_upstream_m'] is not None else '另见原图',
       r['crossings'],r['missing_required'],str(r.get('wells_under_8m','—'))+'/'+str(r.get('wells_under_5m','—')),
       str(r['full_replayed'])+'/'+str(r['feasible'])]for r in rows]
md+='## 核验数据\n\n'+markdown_table(headers,data)+'\n'
page+='<h2>核验数据</h2>'+html_table(headers,data)
headers=['方案/目标','土建/MAD','技术点/MAD','光缆/MAD','箱盒/MAD','PM/MAD']
data=[[r['case']+'/'+r['mode'],*[f"{r['cost_components_mad'][key]:.2f}"for key in ['civil','ptech','cable','boxes','pm']]]for r in rows]
md+='## 造价构成\n\n'+markdown_table(headers,data)+'\n'
page+='<h2>造价构成</h2>'+html_table(headers,data)
page+='<h2>证据与复现</h2><p><a href="全部候选指标与核验.json">全部指标与来源</a> · <a href="插件小补丁/安装核验.json">插件安装及保护文件核验</a></p>'
for title,job in cases[1:]:
    relative=job.relative_to(root).as_posix()
    page+='<p>'+title+'：<a href="'+relative+'/native-completion.json">原生导出与独立核验</a> · <a href="'+relative+'/public-building-avoidance-audit.json">建筑避让</a> · <a href="'+relative+'/shared-carrier-audit.json">光缆承载</a> · <a href="'+relative+'/stage-timings.csv">阶段耗时</a></p>'
    md+='- '+title+'：'+str(job/'native-completion.json')+'；'+str(job/'stage-timings.csv')+'\n'
    times=solver.read(job/'stage-timings.json')
    seconds=sum(r.get('elapsed_seconds',0) for r in times)
    page+='<p>该方案新计算及导出阶段累计 '+f'{seconds:.2f}'+' 秒。公共图与影像缓存复用；不是场勘到施工图的总时长。</p>'
md+='\n自由共享树候选同样满足两组各一个入口，但没有强制两组在附近汇合；因此保留参与单入口方案的长度选优，不能误标为配对共管。有限候选搜索，不声称全局最优或正式验收。\n'
(root/'单入口与共管_完整比较.md').write_text(md,'utf8')
style='<style>body{font:17px/1.75 Microsoft YaHei,sans-serif;max-width:1550px;margin:35px auto;padding:0 22px;color:#12354e}table{width:100%;border-collapse:collapse;margin:16px 0 26px}td,th{padding:9px;border:1px solid #b3c8d8}th{background:#123b58;color:white}tr:nth-child(even){background:#edf5fa}a{color:#006aaf}</style>'
(root/'打开查看_单入口与共管比较.html').write_text('<!doctype html><meta charset="utf-8"><title>EJA02 单入口比较</title>'+style+page,'utf8')
print(json.dumps(dict(status='PASS',rows=len(rows),paired_selection=pair_selection),ensure_ascii=False))
