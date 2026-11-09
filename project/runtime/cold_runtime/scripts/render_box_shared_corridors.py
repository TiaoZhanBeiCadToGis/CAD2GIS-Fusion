"""Three-way actual routes and measured, matched-scope cost report."""
import argparse,json,sys,html
from pathlib import Path
WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from scripts.render_global_facility_civil import render


def main(root):
    rows=[]
    for name in ['PLAN','EJA02','HCA02','HCA03']:
        if (root/name/'comparison.json').exists():rows.append(render(root/name))
    body='<meta charset="utf-8"><title>单盒共享与走廊联合设计</title><style>body{font:16px sans-serif;max-width:1500px;margin:40px auto;color:#183747}img{width:100%}td,th{padding:10px;border-bottom:1px solid #ddd}</style><h1>人工原设计 / 旧智能 / 新单盒与共享土建联合设计</h1><p>人工图仅用于显示和评估，没有进入新方案生成。新旧智能使用相同需求、最低预留与冻结报价。金额为万 MAD HT 条件小计，并非完整工程报价；人工图的SITE/PM、覆盖、容量口径不同，不直接计算对人工降本率。</p><table><tr><th>工程</th><th>人工参考</th><th>旧智能</th><th>前轮 g23</th><th>本轮</th><th>相对旧智能</th><th>跨楼共享盒</th></tr>'
    for s,m in rows:
        n=s['project'];body+=f"<tr><td>{n}</td><td>{s['manual_comparison']['original_priced_subtotal']/10000:.2f}</td><td>{s['old_total']/10000:.2f}</td><td>{s['prior_shared_total']/10000:.2f}</td><td>{s['new_total']/10000:.2f}</td><td>{s['saving_percent']:.2f}%</td><td>{s['shared_cross_building_boxes']}</td></tr>"
    body+='</table><p>整图大MILP的根松弛仍昂贵。本轮把整图拆为有限时局部联合模型，保留全图上游流量、容量和完整成本复核；到时保留已验证可行解。局部最优不代表全局最优。新走廊在公开道路8米邻域并避让已知建筑，仍需确认道路红线、开挖/跨路许可和现场障碍。单盒楼层分组不是实测楼内垂直布线。</p>'
    for s,m in rows:
        n=s['project'];hist=json.loads((root/n/'neighborhoods.json').read_text('utf8'));optimal=sum(h['status']=='OPTIMAL' for h in hist);changed=sum(h['after']<h['before']-.001 for h in hist)
        body+=f'<h2>{n}</h2><p>覆盖{s["coverage_buildings"]}栋/{s["units"]}需求，待确认{s["blocked_buildings"]}栋/{s["blocked_units"]}需求。BPE {s["old_bpe"]}→{s["new_bpe"]}；PBO {s["old_pbo"]}→{s["new_pbo"]}；单盒候选采用{s["single_boxes"]}个，跨楼共享{s["shared_cross_building_boxes"]}盒。新增可选走廊{s["new_corridor_links"]}条，根候选度数{s["root_candidate_degree"]}。{len(hist)}个局部模型，{optimal}个完成最优证明，{changed}个降低成本；其余到时保留可行解。旧智能走廊保留{m["old_civil_overlap_percent"]:.1f}%。</p><a href="{n}/three_way_actual_routes.png"><img src="{n}/three_way_actual_routes.png"></a><a href="{n}/three_way_detail.png">同位置实际连线放大</a> · <a href="{n}/actual_routes.gpkg">QGIS数据</a> · <a href="{n}/box_allocations.json">逐盒逐楼层分配</a> · <a href="{n}/independent_verification.json">独立核验</a>'
    (root/'report.html').write_text(body,encoding='utf8')
    (root/'comparison.json').write_text(json.dumps([s for s,m in rows],ensure_ascii=False,indent=2),encoding='utf8')


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('output',type=Path);main(ap.parse_args().output)
