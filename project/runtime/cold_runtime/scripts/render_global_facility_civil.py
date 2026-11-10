"""Three-way actual geometry: human original / old smart design / joint design."""
import argparse,json,html,sys
from pathlib import Path
import geopandas as gpd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from shapely.geometry import box
from shapely.ops import unary_union
import networkx as nx

plt.rcParams.update({'font.sans-serif':['Microsoft YaHei','SimHei','DejaVu Sans'],'axes.unicode_minus':False,'font.size':9})


def render(folder):
    s=json.loads((folder/'comparison.json').read_text('utf-8'));p=json.loads((folder/'problem.json').read_text('utf-8'))
    gp=folder/'actual_routes.gpkg';data={n:gpd.read_file(gp,layer=n) for n in gpd.list_layers(gp).name}
    old=unary_union(data['old_shared_civil'].geometry);new=unary_union(data['new_shared_civil'].geometry)
    shared=old.intersection(new).length
    g=nx.Graph()
    for e in p['carriers']:g.add_edge(e['from_node'],e['to_node'],length_m=e['length_m'])
    forced=[];demandnodes={v['node'] for v in p['demands'].values()}
    for a,b in nx.bridges(g):
        h=g.copy();length=h[a][b]['length_m'];h.remove_edge(a,b)
        opposite=set(g)-nx.node_connected_component(h,p['root'])
        if opposite&demandnodes:forced.append(length)
    metrics=dict(old_civil_overlap_percent=100*shared/old.length,new_civil_overlap_percent=100*shared/new.length,
        mandatory_bridge_m=sum(forced),mandatory_bridge_scope='FINITE_SURVEY_GRAPH_INCLUDING_BUILDING_LEADS',
        root_degree=g.degree(p['root']),old_civil_m=old.length,new_civil_m=new.length)
    (folder/'route_similarity.json').write_text(json.dumps(metrics,ensure_ascii=False,indent=2),encoding='utf-8')
    allgeom=[*data['manual_original_outdoor_cables'].geometry,*data['old_shared_civil'].geometry,*data['new_shared_civil'].geometry]
    x0,y0,x1,y1=unary_union(allgeom).bounds;pad=max(x1-x0,y1-y0)*.07;extent=(x0-pad,x1+pad,y0-pad,y1+pad)
    def draw(ax,label,limits,detail=False):
        region=box(limits[0],limits[2],limits[1],limits[3])
        for k,c in [('context_buildings','#e7edf1'),('context_roads','#d0d8df')]:
            if k in data:
                f=data[k].loc[data[k].intersects(region)]
                if not f.empty:f.plot(ax=ax,color=c,edgecolor='#c4cdd5',linewidth=.35,zorder=0)
        if label=='manual':
            civil=data['manual_original_shared_civil'];cables=data['manual_original_outdoor_cables']
            boite=data['manual_source_BOITE'];bpe=boite.loc[boite.TYPE=='BPE'];pbo=boite.loc[boite.TYPE=='PBO'];roots=data['manual_source_SITE']
            ms=s['manual_comparison']
            title=f"原有人工设计（仅评估参考）\n{ms['original_priced_subtotal']/10000:.2f}万 MAD HT｜原图 SITE/容量口径\n有效盒体引用 {ms['valid_original_box_references']}/{ms['all_buildings']} 栋 · BPE {len(bpe)} · PBO {len(pbo)}"
        else:
            civil=data[label+'_shared_civil'];cables=data[label+'_complete_cables'];bpe=data[label+'_bpe'];pbo=data['unchanged_pbo' if label=='old' else 'new_pbo'];roots=data['survey_root']
            title=f"{'旧智能设计·统一计价基线' if label=='old' else '新智能设计·设备与共享土建'}\n{s[label+'_total']/10000:.2f}万 MAD HT｜土建 {civil.length.sum():.1f}m\nBPE {len(bpe)} · PBO {len(pbo)}"
            if label=='new' and 'shared_cross_building_boxes' in s:title+=f" · 跨楼共享盒 {s['shared_cross_building_boxes']}"
        civil.plot(ax=ax,color='#16816c',linewidth=1.7 if detail else 1.1,zorder=2)
        cables.plot(ax=ax,color='#287bba',linewidth=.75 if detail else .4,alpha=.75,zorder=3)
        if label=='old':data['indoor_schematic_feeds'].plot(ax=ax,color='#6d77a4',linewidth=.45,zorder=4)
        if label=='new':
            feeds=data['new_building_services'];lines=feeds.loc[feeds.geometry.geom_type=='LineString']
            if not lines.empty:lines.plot(ax=ax,color='#b8478d',linewidth=1.1,zorder=5)
        if 'shared_cross_building_boxes' in s:
            data['all_premises'].plot(ax=ax,color='#647b83',marker='s',markersize=8 if detail else 3,zorder=5)
        if not pbo.empty:pbo.plot(ax=ax,color='#124a73',markersize=12 if detail else 5,zorder=6)
        if detail and label=='new' and 'shared_cross_building_boxes' in s:
            visible=pbo.loc[pbo.intersects(region)]
            for _,part in visible.groupby(visible.geometry.to_wkt()):
                point=part.geometry.iloc[0];shared=any('|' in str(v) for v in part.building)
                text=f"PBO×{len(part)} {int(part.assigned.sum())}/{int(part.capacity.sum())}"
                if shared:text+=' 跨楼'
                ax.annotate(text,(point.x,point.y),xytext=(5,7),textcoords='offset points',fontsize=7,color='#8b2f77' if shared else '#124a73')
        if not bpe.empty:bpe.plot(ax=ax,color='#df9427',edgecolor='white',linewidth=.3,marker='D',markersize=25 if detail else 12,zorder=7)
        if label=='new':
            moved=bpe.loc[bpe.node.isin(s['bpe_added'])]
            if not moved.empty:moved.plot(ax=ax,facecolor='none',edgecolor='#b94798',marker='o',markersize=70 if detail else 36,linewidth=1.0,zorder=8)
        roots.plot(ax=ax,color='#bd2449',marker='*',markersize=90,zorder=8)
        if label!='manual':
            blocked=data['all_premises'].loc[data['all_premises'].status!='CANDIDATE_CONNECTED']
            if not blocked.empty:blocked.plot(ax=ax,color='#ce2040',marker='x',markersize=40,zorder=9)
        ax.set_title(title,fontsize=10,pad=13);ax.set(xlim=limits[:2],ylim=limits[2:]);ax.set_aspect('equal');ax.axis('off')
        length=20 if limits[1]-limits[0]<220 else 100;sx=limits[0]+.06*(limits[1]-limits[0]);sy=limits[2]+.035*(limits[3]-limits[2])
        ax.plot([sx,sx+length],[sy,sy],color='#375a69',lw=2);ax.text(sx+length/2,sy+.015*(limits[3]-limits[2]),f'{length}m',ha='center',fontsize=8)
    legend=[Line2D([],[],color='#16816c',lw=2,label='共享土建'),Line2D([],[],color='#287bba',lw=1,label='完整光缆'),Line2D([],[],color='#124a73',marker='o',lw=0,label='PBO（多盒可同址）'),Line2D([],[],color='#df9427',marker='D',lw=0,label='光学BPE'),Line2D([],[],color='#bd2449',marker='*',lw=0,label='SITE / 根'),Line2D([],[],color='#b8478d',lw=1,label='新PBO至建筑服务段'),Line2D([],[],color='#b94798',marker='o',markerfacecolor='none',lw=0,label='相对旧方案新增BPE位置')]
    if 'shared_cross_building_boxes' in s:legend.append(Line2D([],[],color='#647b83',marker='s',lw=0,label='建筑IMB需求点'))
    for filename,limits,detail in [('three_way_actual_routes.png',extent,False)]:
        fig,axes=plt.subplots(1,3,figsize=(21,7.8))
        for ax,label in zip(axes,['manual','old','new']):draw(ax,label,limits,detail)
        fig.suptitle(f"{s['project']}：原人工设计 / 旧智能设计 / 新联合设计\n智能方案覆盖 {s['coverage_buildings']} 栋 / {s['units']} 需求；待确认 {s['blocked_buildings']} 栋 / {s['blocked_units']} 需求",fontsize=16,y=.98)
        fig.text(.5,.10,'人工原图与智能方案的SITE结构、容量和预留口径不同，不据此计算人工对智能的降本率。价格均为条件小计，非完整工程报价。',ha='center',color='#666b76',fontsize=10)
        fig.text(.5,.074,'公开背景：© OpenStreetMap contributors · ODbL 1.0；设备、施工与入户位置均为待审核候选。',ha='center',color='#78818a',fontsize=8)
        fig.legend(handles=legend,loc='lower center',ncol=4,frameon=False);fig.subplots_adjust(top=.76,bottom=.18,wspace=.08)
        fig.savefig(folder/filename,dpi=170);plt.close(fig)
    changed=data['new_bpe'].loc[data['new_bpe'].node.isin(s['bpe_added'])]
    if 'shared_cross_building_boxes' in s:
        shared=data['new_pbo'].loc[data['new_pbo'].building.astype(str).str.contains('|',regex=False)]
        if not shared.empty:changed=shared
    center=changed.geometry.iloc[0] if not changed.empty else data['all_premises'].geometry.iloc[len(data['all_premises'])//2]
    width=max(90,min(200,max(x1-x0,y1-y0)*.3));detail=(center.x-width/2,center.x+width/2,center.y-width/2,center.y+width/2)
    fig,axes=plt.subplots(1,3,figsize=(18,7))
    for ax,label in zip(axes,['manual','old','new']):draw(ax,label,detail,True)
    detail_title=' 同一位置实际连线放大（共享盒与设备调整）' if 'shared_cross_building_boxes' in s else ' 同一位置实际连线放大（优先选择BPE变化处）'
    fig.suptitle(s['project']+detail_title,fontsize=15);fig.legend(handles=legend,loc='lower center',ncol=3,frameon=False)
    fig.subplots_adjust(top=.78,bottom=.14,wspace=.08);fig.savefig(folder/'three_way_detail.png',dpi=170);plt.close(fig)
    return s,metrics


def main(root):
    rows=[]
    for name in ['PLAN','EJA02','HCA02','HCA03']:
        if (root/name/'comparison.json').exists():rows.append(render(root/name))
    body='<meta charset="utf-8"><title>设备与共享土建联合设计</title><style>body{font:16px sans-serif;max-width:1500px;margin:40px auto;color:#183747}img{width:100%}td,th{padding:10px;border-bottom:1px solid #ddd}</style><h1>原人工设计、旧智能设计、新联合设计</h1><p>人工原图只用于评估和显示，未进入新方案生成。其SITE、容量与预留口径不同，人工价仅作参考。智能旧新采用相同最低需求和预留。</p><table><tr><th>工程</th><th>人工参考小计</th><th>旧智能</th><th>前轮共享路由</th><th>本轮新方案</th><th>旧新下降</th><th>旧走廊保留比例</th></tr>'
    for s,m in rows:
        n=s['project'];body+=f"<tr><td>{n}</td><td>{s['manual_comparison']['original_priced_subtotal']/10000:.2f}</td><td>{s['old_total']/10000:.2f}</td><td>{s['prior_shared_total']/10000:.2f}</td><td>{s['new_total']/10000:.2f}</td><td>{s['saving_percent']:.2f}%</td><td>{m['old_civil_overlap_percent']:.1f}%</td></tr>"
    body+='</table><p>金额单位：万 MAD HT；未计完整安装、光学端口、熔接测试、楼内实测垂直线路及特殊施工。外置PBO安装和入户报价待确认。全局求解有真实可行起点；全图分块和协调搜索的结果不等于全局最优。</p>'
    for s,m in rows:
        n=s['project'];body+=f'<h2>{n}</h2><p>BPE {s["old_bpe"]} → {s["new_bpe"]}；PBO {s["old_pbo"]} → {s["new_pbo"]}；外移楼栋PBO组 {s["relocated_building_banks"]}。全局差距 {s["global_gap_after_sweeps"]:.1%}。候选图必经承载（含建筑引入）{m["mandatory_bridge_m"]:.1f}m。</p><a href="{n}/three_way_actual_routes.png"><img src="{n}/three_way_actual_routes.png"></a><a href="{n}/three_way_detail.png">查看同一位置放大</a> · <a href="{n}/actual_routes.gpkg">QGIS数据</a>'
        if (root/n/(n+'_三方方案待审核.qgz')).exists():body+=f' · <a href="{n}/{n}_三方方案待审核.qgz">打开三组切换QGIS工程</a>'
    (root/'report.html').write_text(body,encoding='utf-8')


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('output',type=Path);main(ap.parse_args().output)
