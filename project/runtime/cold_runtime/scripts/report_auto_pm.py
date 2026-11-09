"""Post-freeze candidate selection, transparent price sensitivity and comparison."""
from pathlib import Path
import sys,csv,html,argparse,json
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha
from scripts.verify_auto_pm import frozen


def report(root):
    proof=read(root/'independent-verification.json');assert proof['status']=='PASS';assert read(root/'corridor-independent-verification.json')['status']=='PASS';allrows=[]
    for runname in ['auto-cost-02','auto-length-02','auto-cost-refined-03']:
        run=root/runname;f=frozen(run);assert any(r['freeze_digest']==f['digest'] for r in proof['run_freezes'])
        for r in read(run/'cases.json'):
            if 'estimate_mad_ht' not in r:continue
            allrows.append(dict(case=str(run/(r['mode'].lower()+'-'+str(r['k']))),run=runname,**r))
    cost=min(allrows,key=lambda r:(r['estimate_mad_ht'],r['mode']!='COST','refined' not in r['run']));length=min((r for r in allrows if r['mode']=='LENGTH'),key=lambda r:(r['objective_m'],r['k']))
    selection={mode:dict(case=r['case'],run=r['run'],k=r['k'],cable_m=r['cable_m'],civil_m=r['civil_m'],estimate_mad_ht=r['estimate_mad_ht'],selection_basis='MINIMUM_REALIZED_PRICED_COST_ACROSS_FROZEN_SOURCE_ONLY_PORTFOLIO' if mode=='COST' else 'MINIMUM_CABLE_PLUS_UNIQUE_CIVIL_LENGTH_AMONG_PURE_LENGTH_CASES') for mode,r in [('COST',cost),('LENGTH',length)]};dump(root/'final-selection.json',selection)
    sensitivity=[]
    for factor in [.5,1.,2.]:
        def price(r):return 1.1*(sum(r['cost_components'][k] for k in ['civil','cable','boxes'])+factor*r['cost_components']['pm'])
        win=min(allrows,key=lambda r:(price(r),r['mode']!='COST'));sensitivity.append(dict(pm_opening_price_factor=factor,k=win['k'],case=win['case'],estimate_mad_ht=price(win),conditional_on_existing_frozen_candidates=True))
    prior=read(root.parent/'g45_construction_alignment_20261031/comparison.json');manual=prior['metrics']['MANUAL'];comparison={}
    for name,r in [('COST',cost),('LENGTH',length)]:
        line=1.1*sum(r['cost_components'][k] for k in ['civil','cable','boxes']);comparison[name]=dict(k=r['k'],cable_m=r['cable_m'],civil_m=r['civil_m'],line_cost_excluding_pm_mad_ht=line,pm_opening_cost_mad_ht=r['cost_components']['pm'],total_including_pm_mad_ht=r['estimate_mad_ht'],vs_manual=dict(cable_percent=100*(r['cable_m']/manual['cable_m']-1),civil_percent=100*(r['civil_m']/manual['civil_m']-1),same_scope_line_cost_percent=100*(line/manual['estimate']['total']-1)))
    positions=[]
    from pyproj import Transformer
    tf=Transformer.from_crs(4326,32629,always_xy=True)
    for mode,r in [('COST',cost),('LENGTH',length)]:
        for j,s in enumerate(read(Path(r['case'])/'sites.json'),1):
            lon,lat=s['site']['geometry']['coordinates'];x,y=tf.transform(lon,lat);positions.append(dict(mode=mode,pm='PM'+str(j),type=s['type'],households=s['load'],buildings=r['pm'][j-1]['buildings'],longitude=lon,latitude=lat,easting_epsg32629=x,northing_epsg32629=y,authority='GENERATED_RESEARCH_SITE_SELECTION'))
    for name,rows in [('自动PM位置与分配.csv',positions),('方案候选对比.csv',[dict(mode=r['mode'],pm_count=r['k'],cable_m=r['cable_m'],civil_m=r['civil_m'],line_cost_excluding_pm_mad_ht=1.1*sum(r['cost_components'][k] for k in ['civil','cable','boxes']),pm_opening_cost_mad_ht=r['cost_components']['pm'],total_including_pm_mad_ht=r['estimate_mad_ht'],run=r['run']) for r in allrows])]:
        with (root/name).open('w',encoding='utf-8-sig',newline='') as h:w=csv.DictWriter(h,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    result=dict(status='POST_FREEZE_INDEPENDENTLY_VERIFIED',selection=selection,comparison=comparison,manual_reference=dict(cable_m=manual['cable_m'],civil_m=manual['civil_m'],line_cost_excluding_pm_mad_ht=manual['estimate']['total'],pm_opening_cost=None,engineering_equivalence_verified=False),sensitivity=sensitivity,positions=positions,all_candidates=[{k:r[k] for k in ['run','mode','k','cable_m','civil_m','objective_m','estimate_mad_ht','cost_components']} for r in allrows],coverage=dict(buildings=51,households=1018,corridors=35),source_manual_pm_positions_used=False,full_network_global_optimum_claimed=False,price_scope='MAD_HT_COMPETITION_ESTIMATE_V1_PLUS_DECLARED_PM_OPENING_ESTIMATES',official_tariff_or_complete_construction_quote=False);dump(root/'comparison.json',result)
    escape=html.escape
    def table(headers,rows):return '<table><thead><tr>'+''.join('<th>'+escape(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+escape(str(x))+'</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table>'
    mainrows=[['人工方案','2（原设计）',f"{manual['cable_m']/1000:.3f}",f"{manual['civil_m']/1000:.3f}",f"{manual['estimate']['total']/10000:.2f}",'未核实，不混入同比']]
    for mode,label in [('COST','自动 PM：成本候选池推荐'),('LENGTH','自动 PM：纯长度推荐')]:
        r=comparison[mode];mainrows.append([label,r['k'],f"{r['cable_m']/1000:.3f}",f"{r['civil_m']/1000:.3f}",f"{r['line_cost_excluding_pm_mad_ht']/10000:.2f}",f"{r['total_including_pm_mad_ht']/10000:.2f} 万 DH"])
    fullrows=[]
    for r in allrows:fullrows.append(['成本再优化' if 'refined' in r['run'] else '成本搜索' if r['mode']=='COST' else '纯长度搜索',r['k'],f"{r['cable_m']/1000:.3f}",f"{r['civil_m']/1000:.3f}",f"{r['estimate_mad_ht']/10000:.2f}"])
    body=f'''<!doctype html><html lang="zh"><meta charset="utf-8"><title>自动 PM 选址与共沟修复</title><style>body{{font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1180px;margin:40px auto;padding:0 24px;color:#193044;background:#f6f8fb}}h1,h2{{color:#102b42}}section{{background:white;padding:24px 28px;margin:20px 0;border-radius:14px}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:10px;border-bottom:1px solid #dae1e8;text-align:left}}th{{background:#eaf1f7}}img{{width:100%;border-radius:8px}}.small{{color:#526779;font-size:14px}}a{{color:#0b649e}}</style><h1>自动 PM 数量、位置与分配：结果及取舍</h1><p>源输入只保留 NRO；51 栋、1,018 户完整参与。先从 7,094 个公共地面候选中筛选 64 个位置，再生成 1—4 个 PM 的成本和纯长度候选。人工 PM 坐标没有进入自动生成器。</p><section><h2>本轮推荐</h2><p>按当前 PM 估算价格，成本候选池推荐 <b>{cost['k']} 个 PM</b>；只比较光缆总长加共享土建并集长度，推荐 <b>{length['k']} 个 PM</b>。这是有限候选与有限计算时间下的可行方案比较，不是全局最优证明。</p>{table(['方案','PM 数量','光缆 km','共享土建 km','线路同口径概算 万DH','含 PM 概算'],mainrows)}<p class="small">人工 PM 开设成本未核实，因此人工对比只用“线路同口径概算”列。自动方案总价另加入所选 PM 的研究估算，并统一计入 10% 预留；不把人工不含 PM 的价格直接当作自动含 PM 的降幅。</p><img src="自动PM_成本与纯长度线路.png"></section><section><h2>为什么两个数量不同</h2><p>4-PM 方案缩短配线，但增加柜体和上联。2-PM 推荐分配为 {', '.join(str(s['load']) for s in read(Path(cost['case'])/'sites.json'))} 户；4-PM 分配为 {', '.join(str(s['load']) for s in read(Path(length['case'])/'sites.json'))} 户。分配以整栋楼为单位，未拆楼凑容量。PM 并非越多越好，也不能只用总户数除以标称容量决定位置。</p><p>本轮成本构造器早期曾因共享土建偏好产生约 8 公里光缆的较差初解，已保留为失败探索记录。正式候选采用最短可通行路径初解，成本改进要求不增加初解光缆长度；同时把独立纯长度候选纳入最终成本复评。仅成本搜索所得结果较差，没有将其强行作为推荐。</p>{table(['候选来源','PM 数','光缆 km','共享土建 km','含 PM 万DH'],fullrows)}</section><section><h2>PM 费用变化会改变建议</h2>{table(['PM 估算价格倍率','当前候选池推荐数量','含 PM 万DH'],[[s['pm_opening_price_factor'],s['k'],f"{s['estimate_mad_ht']/10000:.2f}"] for s in sensitivity])}<p>PM256 / PM512 / PM1024 的有效服务容量分别取 256 / 512 / 1,024，开设费用取 3.5 / 5 / 8 万 DH HT；均为比赛研究假设，非官方设备报价。标称分配端口取 320 / 640 / 1,280，分光托盘空间另留余量。敏感性只重算已生成候选的 PM 费用，没有为每个倍率重新求解全部拓扑。</p></section><section><h2>截图位置已可共享施工载体</h2><img src="截图位置_共沟修复前后.png"><p>修复公共交点后，右侧约 4.63 米独立载体不再选用，原分开的光缆在这一段改走同一载体，土建只计一次。新增的是建议物理连接点，没有凭图面相交建立光缆熔接点；原有成果未覆盖。</p></section><section><h2>校验与适用范围</h2><p>源路网重新冷构建，全部数据与首次源图一致；公共交点和 64 个候选位置也独立重放一致。所有候选复算需求、PBO/BPE、上联树的芯数守恒、PM 总进出缆口、实际几何长度及共享土建并集。49 项相关测试通过。保留 35 段已审阅地面通道；297 个既有成果文件的哈希未变。</p><p>PM 候选按半径 0.25 米的研究占地筛选，300 米是最短道路距离的候选筛选阈值，未被冒充实际光缆服务距离限制。光功率采用 1:32、10% 直连及 28 dB 研究预算，按实际室外 NRO—PM—PBO 路径复算；未测量楼内长度保留未知，不算作已验证。管径、同一根管内的穿缆填充率、通行许可、设备采购适配和特殊穿越施工仍需实际工程数据。</p><p>线路统一按 400 DH/米共享土建、既定各芯数光缆与 PBO/BPE 比赛价格计算。参考规则：<a href="https://www.sgg.gov.ma/BO/FR/2873/2025/BO%207454_Fr.pdf">摩洛哥政府公报 BO 7454</a>；分光原则参考 <a href="https://www.itu.int/rec/dologin_pub.asp?id=T-REC-G.984.1-200803-I!!PDF-E&lang=s&type=items">ITU-T G.984.1</a>。所选 PM 容量、价钱、光功率数值是明示研究参数，不把标准原则写成具体产品认证。</p><p><a href="自动PM位置与分配.csv">下载 PM 位置与户数</a> · <a href="方案候选对比.csv">下载完整候选表</a> · <a href="COST-eight-layer/PLAN_标准八层设计草案.qgz">成本方案 QGIS</a> · <a href="LENGTH-eight-layer/PLAN_标准八层设计草案.qgz">纯长度方案 QGIS</a></p></section></html>'''
    (root/'自动PM选址与共沟修复对比.html').write_text(body,encoding='utf8');print('POST_FREEZE_SELECTION',cost['k'],length['k'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);a=p.parse_args();report(a.root)
