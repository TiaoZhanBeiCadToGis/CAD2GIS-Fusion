"""Actual bent cable/civil geometry, never decorative generated imagery."""
import argparse,csv,html,json,sys
from pathlib import Path

import geopandas as gpd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from shapely.geometry import box
from shapely.ops import unary_union

plt.rcParams.update({'font.sans-serif':['Microsoft YaHei','SimHei','DejaVu Sans'],'axes.unicode_minus':False,'font.size':10})


def render(folder):
    s=json.loads((folder/'comparison.json').read_text('utf-8'));gpkg=folder/'actual_routes.gpkg'
    names=set(gpd.list_layers(gpkg).name);data={k:gpd.read_file(gpkg,layer=k) for k in names}
    premises=data['all_premises'];root=data['survey_root'];pbo=data['unchanged_pbo'];indoor=data['indoor_schematic_feeds']
    bounds=unary_union([*premises.geometry,*root.geometry,*data['legacy_g20_carriers'].geometry]).bounds
    x0,y0,x1,y1=bounds;pad=max(x1-x0,y1-y0)*.07;extent=(x0-pad,x1+pad,y0-pad,y1+pad)
    def background(ax,limits):
        area=box(limits[0],limits[2],limits[1],limits[3])
        for k,c,w in [('context_buildings','#e8edf1',.35),('context_roads','#d3dae0',.5)]:
            if k not in data:continue
            d=data[k].loc[data[k].intersects(area)]
            if not d.empty:d.plot(ax=ax,color=c,edgecolor='#cbd3dc' if 'buildings' in k else c,linewidth=w,zorder=0)
        ax.set(xlim=limits[:2],ylim=limits[2:]);ax.set_aspect('equal');ax.axis('off')
    def symbols(ax,label,detail=False):
        connected=premises.loc[premises.status=='CANDIDATE_CONNECTED'];blocked=premises.loc[premises.status!='CANDIDATE_CONNECTED']
        connected.plot(ax=ax,color='#4f7f9e',markersize=8 if detail else 4,zorder=5)
        if not blocked.empty:blocked.plot(ax=ax,color='#c92438',marker='x',markersize=32,zorder=9)
        indoor.plot(ax=ax,color='#596faf',linewidth=.8 if detail else .35,alpha=.9,zorder=6)
        pbo.plot(ax=ax,color='#124a73',markersize=14 if detail else 5,zorder=7)
        pits=label+'_chambers'
        if pits in data:data[pits].plot(ax=ax,facecolor='none',edgecolor='#8d7463',marker='s',markersize=55 if detail else 24,linewidth=.7,zorder=7)
        key=label+'_bpe'
        if key in data:data[key].plot(ax=ax,color='#d99026',marker='D',markersize=27 if detail else 13,edgecolor='white',linewidth=.4,zorder=8)
        root.plot(ax=ax,color='#b91c45',marker='*',markersize=130 if detail else 85,zorder=10)
    def draw(ax,label,limits,title,detail=False):
        background(ax,limits)
        data[label+'_shared_civil'].plot(ax=ax,color='#16816c',linewidth=2.0 if detail else 1.35,zorder=2)
        data[label+'_complete_cables'].plot(ax=ax,color='#287bba',linewidth=.7 if detail else .4,alpha=.7,zorder=3)
        symbols(ax,label,detail);ax.set_title(title,fontsize=11,pad=14)
        scale=20 if limits[1]-limits[0]<200 else 100
        sx=limits[0]+.06*(limits[1]-limits[0]);sy=limits[2]+.035*(limits[3]-limits[2])
        ax.plot([sx,sx+scale],[sy,sy],color='#375a69',lw=2,zorder=20)
        ax.text(sx+scale/2,sy+.015*(limits[3]-limits[2]),f'{scale}m',ha='center',fontsize=8,zorder=20)
    def title(label):
        k='old' if label=='old' else 'joint';name='旧走廊·统一物理选型基线' if k=='old' else '全候选走廊·共享土建联合优化'
        return f"{name}\n含统一井预算 {s[k+'_total_mad_ht']/10000:.2f}万 MAD HT｜共享土建 {s[k+'_civil_m']:.1f}m\n光缆 {s[k+'_cable_m']:.1f}m｜BPE {s[k+'_bpe']}｜井（含BPE支撑）{s[k+'_chambers']}"
    legend=[Line2D([],[],color='#16816c',lw=2,label='共享土建（计一次）'),Line2D([],[],color='#287bba',lw=1,label='完整光缆（每根计长）'),
        Line2D([],[],color='#124a73',marker='o',lw=0,label='PBO及楼内候选'),Line2D([],[],color='#d99026',marker='D',lw=0,label='光学BPE'),
        Line2D([],[],color='#b91c45',marker='*',lw=0,label='场勘根节点'),Line2D([],[],color='#c92438',marker='x',lw=0,label='待证据／未接通建筑'),
        Line2D([],[],color='#8d7463',marker='s',markerfacecolor='none',lw=0,label='分叉／设备支撑井（代理）')]
    fig,axes=plt.subplots(1,2,figsize=(16,6.4));draw(axes[0],'old',extent,title('old'));draw(axes[1],'joint',extent,title('joint'))
    fig.suptitle(f"{s['project']}：从脱敏场勘生成的候选优化前后\n覆盖 {s['premises']} 栋 / {s['demand_units']} 需求；待确认 {s['blocked_buildings']} 栋 / {s['blocked_units']} 需求",fontsize=15,y=.98)
    fig.legend(handles=legend,loc='lower center',ncol=4,fontsize=9,frameon=False)
    fig.text(.5,.09,'价格为条件预算：光缆按米、1需求=1芯、井型和施工条件待确认；楼内线为未确认二维候选，未计实测垂直长度。',ha='center',fontsize=9,color='#6b7280')
    fig.subplots_adjust(top=.75,bottom=.20,wspace=.10);fig.savefig(folder/'actual_routes_comparison.png',dpi=180);plt.close(fig)
    for label in ['old','joint']:
        fig,ax=plt.subplots(figsize=(10,7.5));draw(ax,label,extent,title(label));fig.suptitle(s['project']+' 实际候选连线全景',fontsize=16)
        fig.legend(handles=legend,loc='lower center',ncol=2,frameon=False);fig.subplots_adjust(top=.84,bottom=.14)
        fig.savefig(folder/(label+'_actual_map.png'),dpi=180);plt.close(fig)
    oldset=set(data['old_shared_civil'].carrier_id);newset=set(data['joint_shared_civil'].carrier_id)
    allroads=data['all_g20_candidate_corridors'];added=allroads.loc[allroads.carrier_id.isin(newset-oldset)];removed=allroads.loc[allroads.carrier_id.isin(oldset-newset)]
    fig,ax=plt.subplots(figsize=(10,10));background(ax,extent);data['old_shared_civil'].plot(ax=ax,color='#a9b9c6',linewidth=1,zorder=2)
    if not removed.empty:removed.plot(ax=ax,color='#c95b49',linewidth=2,linestyle='--',zorder=3)
    if not added.empty:added.plot(ax=ax,color='#c53187',linewidth=2,zorder=4)
    symbols(ax,'joint');ax.set_title(f"{s['project']} 土建走廊变化\n新增 {len(added)} 段；移除 {len(removed)} 段（连接与光缆规格变化见GeoPackage）",pad=20)
    fig.legend(handles=[Line2D([],[],color='#a9b9c6',lw=2,label='旧走廊'),Line2D([],[],color='#c95b49',lw=2,ls='--',label='移除'),Line2D([],[],color='#c53187',lw=2,label='新增')],loc='lower center',ncol=3,frameon=False)
    fig.savefig(folder/'actual_routes_difference.png',dpi=180);plt.close(fig)
    changed=[*added.geometry,*removed.geometry]
    if changed:
        center=unary_union(changed).centroid
        # Choose a real changed street, not the empty centre of widely scattered changes.
        center=min(changed,key=lambda g:g.distance(center)).interpolate(.5,normalized=True)
    else:center=premises.geometry.iloc[len(premises)//2]
    width=min(max(x1-x0,y1-y0)*.36,180);width=max(70,width);detail=(center.x-width/2,center.x+width/2,center.y-width/2,center.y+width/2)
    fig,axes=plt.subplots(1,2,figsize=(14,7));draw(axes[0],'old',detail,'同一位置：旧基线',True);draw(axes[1],'joint',detail,'同一位置：共享联合候选',True)
    fig.suptitle(s['project']+' 实际走线局部放大（保持真实坐标）',fontsize=14);fig.legend(handles=legend[:4],loc='lower center',ncol=4,frameon=False)
    fig.subplots_adjust(top=.88,bottom=.1);fig.savefig(folder/'actual_routes_detail.png',dpi=180);plt.close(fig)


def report(root):
    projects=[n for n in ['PLAN','EJA02','HCA02','HCA03'] if (root/n/'comparison.json').exists()]
    rows=[json.loads((root/n/'comparison.json').read_text('utf-8')) for n in projects]
    for r in rows:
        values=[]
        for price in [0.,1000.,3000.,5952.38,9000.]:
            oldcost=r['old_no_chambers_subtotal']+r['old_chambers']*price
            newcost=r['joint_no_chambers_subtotal']+r['joint_chambers']*price
            values.append(dict(chamber_each_mad_ht=price,old_fixed_layout_total=oldcost,joint_fixed_layout_total=newcost,
                difference_old_minus_joint=oldcost-newcost,cheaper_existing_layout='JOINT' if newcost<oldcost else 'OLD',reoptimized=False))
        delta=r['old_chambers']-r['joint_chambers']
        threshold=(r['joint_no_chambers_subtotal']-r['old_no_chambers_subtotal'])/delta if delta else None
        (root/r['project']/'price_sensitivity_fixed_layouts.json').write_text(json.dumps(dict(
            scope='REPRICE_FIXED_LAYOUTS_ONLY_NOT_NEW_OPTIMA',break_even_chamber_each_mad_ht=threshold,scenarios=values),ensure_ascii=False,indent=2),encoding='utf-8')
    (root/'comparison.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    columns=['project','premises','demand_units','blocked_buildings','blocked_units','old_total_mad_ht','joint_total_mad_ht','saving_mad_ht','saving_percent',
        'old_no_chambers_subtotal','joint_no_chambers_subtotal','old_civil_m','joint_civil_m','old_cable_m','joint_cable_m','old_bpe','joint_bpe','old_chambers','joint_chambers','unchanged_pbo_count','solver_status']
    with (root/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=columns,extrasaction='ignore');writer.writeheader();writer.writerows(rows)
    table=''.join(f"<tr><td>{r['project']}</td><td>{r['premises']}栋 / {r['demand_units']}</td><td>{r['old_total_mad_ht']/10000:.2f}</td><td>{r['joint_total_mad_ht']/10000:.2f}</td><td>{r['saving_percent']:.2f}%</td><td>{r['old_civil_m']:.1f} → {r['joint_civil_m']:.1f}</td><td>{r['blocked_buildings']}栋 / {r['blocked_units']}</td></tr>" for r in rows)
    sections=''
    for r in rows:
        n=r['project'];pending=''.join('<li>'+html.escape(x)+'</li>' for x in r['pending'])
        sections+=f'''<h2>{n}</h2><p><a href="{n}/old_actual_map.png">旧基线完整连线</a> · <a href="{n}/joint_actual_map.png">联合优化完整连线</a> · <a href="{n}/actual_routes_difference.png">变化图</a> · <a href="{n}/actual_routes.gpkg">QGIS实际连线数据</a> · <a href="{n}/boq.csv">工程量金额明细</a> · <a href="{n}/verification.json">核验</a></p>
<img src="{n}/actual_routes_comparison.png"><img src="{n}/actual_routes_detail.png"><p>完整候选走廊 {r['all_candidate_corridors']} 段（含新增共享支路 {r.get('shared_branch_candidate_edges',0)} 段、候选汇合点 {r.get('shared_branch_candidate_nodes',0)} 个）；g20旧选择 {r['legacy_selected_corridors']} 段；统一物理选型基线实际使用 {r['baseline_used_corridors']} 段。BPE {r['old_bpe']} → {r['joint_bpe']}，井 {r['old_chambers']} → {r['joint_chambers']}，PBO固定 {r['unchanged_pbo_count']} 个。完整光缆 {r['old_cable_m']:.1f} → {r['joint_cable_m']:.1f}m。</p>
<p>不含井的小计 {r['old_no_chambers_subtotal']/10000:.2f} → {r['joint_no_chambers_subtotal']/10000:.2f}万 MAD HT；它只是同一布局的费用分项，不是另一次无井优化。<a href="{n}/price_sensitivity_fixed_layouts.json">井价敏感性（固定布局重计）</a>。求解 {r['solver_status']}，有限路径目录gap {r['finite_catalog_gap']}；未证明全局最优。</p><details><summary>待确认与范围限制</summary><ul>{pending}</ul></details>'''
    content=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>g20场勘候选：共享土建联合优化</title><style>body{{max-width:1400px;margin:36px auto;padding:0 24px;font:16px/1.7 system-ui,"Microsoft YaHei";color:#173e3b}}table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #d8e3df;padding:12px;text-align:left}}th{{background:#edf5f2}}img{{width:100%;margin:16px 0}}.note{{background:#fff3d9;padding:18px}}a{{color:#126857}}</style>
<h1>从已有场勘自主候选接入共享土建与报价</h1><p>2026-10-24 · 私密研究成果 · MAD HT（未税）</p>
<div class="note">本轮生成入口是g20/g1y脱敏场勘：FACT SITE/IMB＋公开道路建筑；重新投影与封存投影逐项一致。没有读取完整人工设计的BOITE、CABLE、原分配或外围线路作为约束。HCA02/HCA03输入来自脱敏模板回放，不能冒称独立场勘盲测。</div>
<p>保留原始g20候选，另以其旧承载线路上的已核验物理选型候选建立共同预算基线，再开放全部g20候选走廊、光学BPE与光缆决策。共享土建按使用的走廊并集支付一次；每根完整光缆单独计长；物理分叉井与光学接头盒分别计价。最新多端点共享土建求解器产生的路径，经容量和根连通校验后反馈给联合选择模型。</p>
<p><b>“旧基线”不是把g20研究分值换成货币。</b>旧g20存在1024需求单位等研究规格，无法直接当144芯产品报价；这里保留其原图，并复用之前已核验的物理选型结果作可比基线。旧g20的原始设备、道路及未使用承载也保存在每工程目录与GeoPackage；本轮未把无证据的闲置边宣称为必须保留的备用管道。</p>
<table><tr><th>工程</th><th>覆盖 / 需求</th><th>旧基线 万MAD HT</th><th>联合候选 万MAD HT</th><th>已计项目下降</th><th>共享土建 m</th><th>仍待接入</th></tr>{table}</table>
<p>金额计入统一截面管沟代理、光缆材料、PBO/BPE盒体及井情景；井按物理分叉与选中BPE支撑位置的并集计算，不重复计费，也不因改线消除分叉而漏算BPE安装井；没有已确认外部挂装证据时按需安装井预算。不是完整工程报价。按1需求单位=1芯、无额外室外备用率，两侧楼内PBO容量及预留保持一致。光缆每米单位、井型、施工条件仍待确认。单价继承<a href="PLAN/price_catalog.json">本日已调研价格目录与来源</a>，不是多个不同规格报价的市场平均。</p>
<p>未计：PM/NRO/ODF、分光与端口配件、实测楼内垂直光缆、盘留损耗、牵引/熔接/测试人工、穿路和路面恢复、许可、运输及税费。PLAN保持场勘提供的单NRO输入，没有借用原人工设计中的两个PM；60m引入线为研究敏感性设置。</p>{sections}</html>'''
    (root/'report.html').write_text(content,encoding='utf-8')


if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('output',type=Path);args=a.parse_args()
    for n in ['PLAN','EJA02','HCA02','HCA03']:
        if (args.output/n/'comparison.json').exists():render(args.output/n)
    report(args.output)
