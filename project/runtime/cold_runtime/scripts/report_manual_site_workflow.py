"""Quantity advice, human SITE marking, fixed-site route comparison."""
from pathlib import Path
import sys,argparse,csv,html
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump
from scripts.verify_auto_pm import frozen
from cad2gis.design.site_permissions import require_site_layer_permissions


def report(root):
    proof=read(root/'independent-verification.json');assert proof['status']=='PASS';registry=read(root/'formal-site-registry.json');allrows=[]
    for name in ['cost-01','length-01','cost-512-02','length-512-02','accepted-cost-incumbent-05','preserved-pure-length-04']:
        run=root/name;f=frozen(run);assert any(p['freeze_digest']==f['digest'] for p in proof['run_freezes'])
        for row in read(run/'cases.json'):allrows.append(dict(**row,run=name,case=str(run/(row['mode'].lower()+'-'+row['scenario_id']))))
    fixed=[r for r in allrows if r['k']==2];cost=min(fixed,key=lambda r:r['estimate_mad_ht']);length=min((r for r in fixed if r['mode']=='LENGTH'),key=lambda r:r['objective_m']);selection={}
    for mode,r in [('COST',cost),('LENGTH',length)]:
        sites=read(Path(r['case'])/'sites.json');require_site_layer_permissions([dict(properties=dict(TYPE='PM',CODE=s['site']['code']),geometry=s['site']['geometry']) for s in sites],registry)
        selection[mode]=dict(case=r['case'],k=2,run=r['run'],site_locations_selected_by_human=True,site_locations_optimized_or_moved=False,cable_m=r['cable_m'],civil_m=r['civil_m'],estimate_mad_ht=r['estimate_mad_ht'])
    dump(root/'final-selection.json',selection);manual=read(root.parent/'g45_construction_alignment_20261031/comparison.json')['metrics']['MANUAL'];rows=[]
    for mode,r in [('COST',cost),('LENGTH',length)]:
        rows.append(dict(mode=mode,manually_marked_pm_count=2,cable_m=r['cable_m'],civil_m=r['civil_m'],line_cost_excluding_pm_mad_ht=1.1*sum(r['cost_components'][k] for k in ['civil','cable','boxes']),pm_opening_cost_mad_ht=r['cost_components']['pm'],total_including_pm_mad_ht=r['estimate_mad_ht'],source=r['run']))
    dump(root/'comparison.json',dict(status='VERIFIED_FIXED_MANUAL_SITE_DESIGN',workflow='System advises PM quantity; human marks SITE; optimize assignments and routes with selected coordinates fixed',formal_manually_selected_pm_codes=registry['manually_selected_site_codes'],formal_site_locations_generated=False,selection=selection,selected_comparison=rows,manual_reference=dict(cable_m=manual['cable_m'],civil_m=manual['civil_m'],line_cost_excluding_pm_mad_ht=manual['estimate']['total'],pm_opening_cost_unknown=True),quantity_advice=read(root/'quantity-advice.json'),quantity_trials_do_not_change_manual_selection=True,global_optimum_claimed=False))
    with (root/'固定人工SITE_方案对比.csv').open('w',encoding='utf-8-sig',newline='') as h:w=csv.DictWriter(h,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    escape=html.escape
    def table(head,rows):return '<table><tr>'+''.join('<th>'+escape(str(x))+'</th>' for x in head)+'</tr>'+''.join('<tr>'+''.join('<td>'+escape(str(x))+'</td>' for x in row)+'</tr>' for row in rows)+'</table>'
    show=[[r['mode'],2,f"{r['cable_m']/1000:.3f}",f"{r['civil_m']/1000:.3f}",f"{r['line_cost_excluding_pm_mad_ht']/10000:.2f}",f"{r['pm_opening_cost_mad_ht']/10000:.2f}",f"{r['total_including_pm_mad_ht']/10000:.2f}"] for r in rows]
    body=f'''<!doctype html><html lang="zh"><meta charset="utf-8"><title>系统建议数量，人工标注SITE</title><style>body{{font:16px/1.8 "Microsoft YaHei",sans-serif;max-width:1160px;margin:38px auto;padding:0 22px;color:#153047;background:#f3f7fa}}section{{background:white;padding:24px;margin:20px 0;border-radius:12px}}th,td{{padding:10px;border-bottom:1px solid #dae3eb;text-align:left}}table{{width:100%;border-collapse:collapse;font-size:14px}}th{{background:#e8f0f6}}img{{max-width:100%}}a{{color:#136a9c}}</style><h1>系统建议 PM 数量，人工标注 SITE，固定地点优化线路</h1><section><p><b>正式 SITE 由人工选择并标注。</b>系统不生成、移动或替换正式 SITE。人工确认场地可用及许可后，系统固定点位，优化服务分配、分光容量、共沟和光缆。</p><p>本轮两处 PM 是你已实勘并确认允许安装的原有 SITE，均在现有建筑掩膜外，距掩膜边界约 8.1 米、12.9 米。本轮正式点集固定为这两处；以前自动生成的点位只作为研究记录，取消正式 SITE 推荐资格。</p></section><section><h2>数量建议与人工选址分开</h2>{table(['研究柜型有效容量','1018户的容量下限'],[[o['effective_capacity'],o['capacity_lower_bound_count']] for o in read(root/'quantity-advice.json')['options']])}<p>这张表只给容量下限，不等于线路最优数量。需求分组、端口、实际线路及费用还会影响结果。人工选定并标注 SITE 后，再检查数量是否合适。此前单点 A、单点 B 和双点试算仅用于数量比较，不会自动删掉或替换人工选中的 SITE。</p><p>两台有效512柜可通过整栋分配承载510户和508户，本轮已试算；它的重新布线费用仍高于保留下来的已有可行方案，因此没有为了缩小柜体而强行替换原分组。</p></section><section><h2>固定两个人工 SITE 的最终候选</h2>{table(['目标','人工PM数','光缆km','共沟土建km','线路万DH','PM柜价万DH','含PM总概算万DH'],show)}<p>总概算已含 PM 柜价，并统一计入10%预留。当前保留的两台研究柜型预算合计13万DH，计入预留后影响总概算14.3万DH。柜型容量、价格及光预算仍是比赛研究参数，不代表设备已安装或已核验采购适配。</p><img src="已确认SITE_成本与纯长度线路.png"><p>新构造器的部分候选更差，已完整保留，不用它们覆盖原成果。最终候选保留既有已验证拓扑：成本方案只修复截图附近的冗余平行尾段，按全网土建并集和光缆费用判断收益；纯长度候选保持原几何求解结果。均未移动人工 SITE。</p></section><section><h2>与人工整网方案比较</h2><p>人工方案室外光缆约 {manual['cable_m']/1000:.3f} km、共享土建约 {manual['civil_m']/1000:.3f} km，同口径线路概算 {manual['estimate']['total']/10000:.2f} 万DH。人工 PM 开设成本未核实，费用同比只比较不含 PM 的线路部分，不把不同价格范围混在一起。</p><p>本轮共核验51栋、1018户和35段已审阅通道；独立检查 SITE 许可依据、点集和坐标不变、建筑掩膜、PM/BPE端口、上联芯数守恒、实际线路长度及共沟并集。场地许可依据是本次用户确认，未冒充独立审核许可文件。路线仍为有限搜索下的可行候选，不宣称全局最优。</p><p><a href="COST-eight-layer/PLAN_标准八层设计草案.qgz">成本候选QGIS</a> · <a href="LENGTH-eight-layer/PLAN_标准八层设计草案.qgz">纯长度候选QGIS</a> · <a href="固定人工SITE_方案对比.csv">对比表</a> · <a href="旧自动点位_仅研究记录_非正式SITE.geojson">旧自动点位研究记录（非正式SITE）</a></p></section></html>'''
    (root/'人工标注SITE_数量建议与线路对比.html').write_text(body,encoding='utf8');print('FIXED_MANUAL_SITE_REPORT_READY',selection['COST']['cable_m'],selection['LENGTH']['cable_m'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);a=p.parse_args();report(a.root)
