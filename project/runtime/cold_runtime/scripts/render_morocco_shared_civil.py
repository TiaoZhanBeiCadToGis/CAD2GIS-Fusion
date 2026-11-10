"""Complete source/joint route maps and a conditional cost comparison report."""
import argparse,csv,json,math,hashlib,shutil,sys
from pathlib import Path
import geopandas as gpd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.font_manager import FontProperties
from shapely.ops import unary_union
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from scripts.research_morocco_shared_civil import PROJECTS,CRS,CIVIL,CHAMBER,clear_new_line,export_layer,dump,sha

def _lines(geom):
    if geom.is_empty:return []
    if geom.geom_type=='LineString':return [geom]
    return [g for part in getattr(geom,'geoms',[]) for g in _lines(part)]

def _plot_lines(ax,geometries,color,width=1.,alpha=1.,style='-'):
    for geom in geometries:
        for line in _lines(geom):
            x,y=line.xy;ax.plot(x,y,color=color,lw=width,alpha=alpha,ls=style)

def _changed(a,b):return a.hausdorff_distance(b)>.01 or abs(a.length-b.length)>.01

def enrich_and_render(output,templates,previous_prices):
    font=FontProperties(fname='C:/Windows/Fonts/msyh.ttc');plt.rcParams['font.family']=font.get_name()
    summaries=json.loads((output/'comparison.json').read_text(encoding='utf-8'))
    for s in summaries:
        name=s['project'];dest=output/name;gpkg=dest/'actual_routes.gpkg'
        original=gpd.read_file(gpkg,layer='original_outdoor_cables');joint=gpd.read_file(gpkg,layer='joint_outdoor_cables')
        civil0=gpd.read_file(gpkg,layer='original_shared_civil');civil1=gpd.read_file(gpkg,layer='joint_shared_civil')
        sites=gpd.read_file(gpkg,layer='source_SITE');boxes=gpd.read_file(gpkg,layer='source_BOITE');imb=gpd.read_file(gpkg,layer='source_IMB')
        source=gpd.read_file(templates/PROJECTS[name]/'Shape/CABLE.shp').to_crs(CRS)
        fixed=source[source.MODE_POSE!='SOUTERRAIN'].copy();export_layer(fixed,gpkg,'source_fixed_cables')
        old=dict(zip(original.contract_id,original.geometry));new=dict(zip(joint.contract_id,joint.geometry))
        changed=[key for key in old if _changed(old[key],new[key])]
        # Replace the initial numerical-equality diagnostic with metre-tolerant
        # actual changes; nanometre noding is never displayed as a new route.
        changed_rows=joint[joint.contract_id.isin(changed)].copy()
        if len(changed_rows):export_layer(changed_rows,gpkg,'changed_cables_over_1cm')
        buildings=gpd.read_file(gpkg,layer='context_buildings') if 'context_buildings' in set(gpd.list_layers(gpkg).name) else gpd.GeoDataFrame(geometry=[],crs=CRS)
        roads=gpd.read_file(gpkg,layer='context_roads') if 'context_roads' in set(gpd.list_layers(gpkg).name) else gpd.GeoDataFrame(geometry=[],crs=CRS)
        s.update(original_subtotal_excluding_all_chambers=s['original_priced_subtotal']-(s['existing_chamber_count']+s['original_inferred_extra_chambers'])*CHAMBER,
            joint_subtotal_excluding_all_chambers=s['joint_priced_subtotal']-(s['existing_chamber_count']+s['joint_inferred_extra_chambers'])*CHAMBER,
            changed_complete_optical_cables=len(changed),all_source_cables=len(source),fixed_non_underground_cables=len(fixed))
        baseline=json.loads((dest/'original_routes.json').read_text(encoding='utf-8'));r=json.loads((dest/'joint_routes.json').read_text(encoding='utf-8'))
        s['joint_milp_neighborhoods']=len(r['neighborhoods']);s['joint_milp_calls']=sum(x['local_solver_status'] is not None for x in r['neighborhoods'])
        union0=unary_union(list(civil0.geometry));union1=unary_union(list(civil1.geometry))
        new_segments=union1.difference(union0.buffer(.02));retired_segments=union0.difference(union1.buffer(.02))
        bounds=gpd.GeoSeries([*civil0.geometry,*civil1.geometry,*imb.geometry],crs=CRS).total_bounds
        pad=max(bounds[2]-bounds[0],bounds[3]-bounds[1])*.06
        pms=sorted(set(str(v) for v in original.REF_PM));palette=['#3566A0','#8C58AA','#A47633'];pm_colors={pm:palette[i%3] for i,pm in enumerate(pms)}
        fig,axes=plt.subplots(1,3,figsize=(19,10),dpi=170)
        for index,ax in enumerate(axes):
            if len(buildings):buildings.plot(ax=ax,facecolor='#EBEEF2',edgecolor='#D6DCE2',linewidth=.35,zorder=0)
            if len(roads):roads.plot(ax=ax,color='#D1D8DD',linewidth=.6,zorder=1)
            if index<2:
                civil=civil0 if index==0 else civil1;cab=original if index==0 else joint
                civil.plot(ax=ax,color='#339060',linewidth=2.5,alpha=.75,zorder=2)
                for pm in pms:
                    cab[cab.REF_PM.astype(str)==pm].plot(ax=ax,color=pm_colors[pm],linewidth=.8,zorder=3)
                fixed.plot(ax=ax,color='#6989AE',linewidth=.6,zorder=3)
            else:
                _plot_lines(ax,[union0],color='#BCC9C2',width=1.1)
                _plot_lines(ax,[retired_segments],color='#CC7455',width=1.8,style='--')
                _plot_lines(ax,[new_segments],color='#C73580',width=2.1)
            assigned=imb.BPE_CODE.isin(boxes.CODE)
            imb[assigned].plot(ax=ax,color='#67747E',markersize=6,zorder=4)
            if (~assigned).any():imb[~assigned].plot(ax=ax,facecolor='none',edgecolor='#C13540',markersize=28,linewidth=.9,zorder=6)
            boxes[boxes.TYPE=='PBO'].plot(ax=ax,color='#1B62A5',markersize=8,zorder=5)
            boxes[boxes.TYPE=='BPE'].plot(ax=ax,color='#E4A14A',marker='^',edgecolor='white',linewidth=.3,markersize=28,zorder=6)
            sites.plot(ax=ax,color='#B62648',marker='*',markersize=110,zorder=8)
            for _,site in sites.iterrows():ax.annotate(f"{site.TYPE}\n{site.CODE}",(site.geometry.x,site.geometry.y),xytext=(5,5),textcoords='offset points',fontsize=7,color='#87223A')
            ax.set_xlim(bounds[0]-pad,bounds[2]+pad);ax.set_ylim(bounds[1]-pad,bounds[3]+pad);ax.set_aspect('equal');ax.set_axis_off()
            if index<2:
                cost=s['original_priced_subtotal'] if index==0 else s['joint_priced_subtotal'];length=s['original_civil_m'] if index==0 else s['joint_civil_m']
                ax.set_title(f"{'原图保底' if index==0 else '共享土建联合候选'}\n含统一井价情景 {cost/10000:.2f}万 MAD HT\n共享承载 {length:.1f}m",fontsize=12)
            else:ax.set_title('实际承载差异\n洋红：新增/替换段；虚线：不再采用段\n光学端点、PM归属、芯数记录不变',fontsize=11)
            scale=100 if bounds[2]-bounds[0]>250 else 50;x=bounds[0];y=bounds[1]-pad*.4
            ax.plot([x,x+scale],[y,y],color='#3B4D58',lw=2);ax.text(x+scale/2,y+pad*.16,f'{scale}m',ha='center',fontsize=8)
        fig.suptitle(f'{name} 原图与共享土建联合优化实际连线\n同一组原始光学合同；{len(imb)}栋资料范围，未确认分配两边均保留',fontsize=18,y=.98)
        handles=[Line2D([0],[0],color='#339060',lw=3,label='共用土建承载'),Line2D([0],[0],color='#3566A0',lw=1,label='实际光缆（多PM以颜色区分）'),
            Line2D([0],[0],marker='^',color='none',markerfacecolor='#E4A14A',label='原BPE'),Line2D([0],[0],marker='o',color='none',markerfacecolor='#1B62A5',label='原PBO'),
            Line2D([0],[0],marker='o',color='none',markeredgecolor='#C13540',label='分配引用待确认IMB')]
        fig.legend(handles=handles,loc='lower center',ncol=5,frameon=False,bbox_to_anchor=(.5,.055),fontsize=10)
        fig.text(.03,.025,'研究候选：用地/施工许可、管孔占用和井型仍待确认；物理交叉/分支不是新增光学接续。闭环及异常源线路保持原样。',fontsize=10,color='#535F65')
        fig.subplots_adjust(left=.02,right=.98,top=.86,bottom=.12,wspace=.08)
        fig.savefig(dest/'actual_routes_comparison.png',dpi=170)
        ib=imb.total_bounds;ip=max(ib[2]-ib[0],ib[3]-ib[1])*.08
        for ax in axes:
            ax.set_xlim(ib[0]-ip,ib[2]+ip);ax.set_ylim(ib[1]-ip,ib[3]+ip)
        fig.suptitle(f'{name} 建筑服务区放大：原图 / 联合候选 / 承载差异\nPM与光学端点固定，绿色是物理承载，不代表新增光学接续',fontsize=18,y=.98)
        fig.savefig(dest/'actual_routes_detail.png',dpi=170);plt.close(fig)
        dump(dest/'comparison.json',s)
        # Every routed/held cable is still available, including indoor/riser lines.
        pins=json.loads((dest/'source_hashes.json').read_text(encoding='utf-8'));assert all(sha(p)==h for p,h in pins.items())
    dump(output/'comparison.json',summaries)
    with (output/'comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
        fields=[k for k,v in summaries[0].items() if not isinstance(v,(dict,list))];w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(summaries)
    for filename in ['price_catalog.json','price_catalog.csv']:
        shutil.copy2(previous_prices/filename,output/filename)
    table=''.join(f"<tr><td>{s['project']}</td><td>{s['original_subtotal_excluding_all_chambers']/10000:.2f}</td><td>{s['joint_subtotal_excluding_all_chambers']/10000:.2f}</td><td>{s['original_priced_subtotal']/10000:.2f}</td><td>{s['joint_priced_subtotal']/10000:.2f}</td><td>{s['changed_complete_optical_cables']}</td></tr>" for s in summaries)
    panels=''.join(f"<h2>{s['project']}</h2><p>{s['all_buildings']}栋资料，{s['all_demand_units']}需求。原始PBO有效引用数{s['valid_original_box_references']}，此数仅用于引用核查，不等于已经验证到户覆盖。保留{s['pbo_count']}个PBO、{s['bpe_count']}个BPE；PM/NRO：{'，'.join(x['CODE'] for x in s['source_sites'])}。联合MILP邻域调用{s['joint_milp_calls']}次。</p><img src='{s['project']}/actual_routes_comparison.png'><details><summary>展开建筑服务区放大图</summary><img src='{s['project']}/actual_routes_detail.png'></details><p><a href='{s['project']}/actual_routes.gpkg'>QGIS完整线路</a> · <a href='{s['project']}/pending.json'>源数据待确认项</a> · <a href='{s['project']}/joint_routes.json'>联合求解及保底记录</a></p>" for s in summaries)
    report=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>四套摩洛哥共享土建联合对比</title><style>body{{max-width:1450px;margin:35px auto;padding:0 25px;font:16px/1.8 system-ui,"Microsoft YaHei";color:#233B35}}table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #d5dfda;padding:10px;text-align:right}}td:first-child,th:first-child{{text-align:left}}th{{background:#edf4f0}}img{{width:100%}}.note{{background:#fff3dc;padding:18px}}h2{{margin-top:36px}}a{{color:#246C5B}}</style>
<h1>四套摩洛哥工程：共享土建联合算法对比</h1><p>2026-10-24 · 金额单位：万MAD，HT未税 · 实际几何路线，不是示意直线</p>
<div class="note">这是固定原图光学合同的回顾性走线优化，原图设计明确作为约束输入。不是从场勘盲测生成整套光学设计，也不是重新优化PM/PBO/BPE选址。两边保留同样的IMB资料、PM结构、设备、光缆芯数和原始占用/可用字段；字段语义或源引用有疑问时双方都待确认。完整施工报价和施工级可行性尚未确认。</div>
<h2>相同范围下的成本对比</h2><table><tr><th>工程</th><th>原图不含井小计</th><th>联合候选不含井小计</th><th>原图含统一井价情景</th><th>联合候选含统一井价情景</th><th>实际改变的光缆数</th></tr>{table}</table>
<p>不含井小计包括唯一地下承载、室外光缆材料及相同PBO/BPE材料。含井情景额外使用5952.38 MAD/座的统一700×700混凝土井代理，包括原图CHAMBRE数量和模型推断的额外物理分支井。原图各井型不等于此代理，额外井也没有实勘确认。两列都只是可计项目的条件小计，不是完整造价。与上一轮相比，本轮将CABLE与INFRA共同构成的承载几何纳入，并补充井成本情景，因此不能把不同轮次金额直接相减。</p>
<p>目标函数同时计算共享土建、逐根光缆材料和物理分支井。本轮全网通过共享费用启发式构造可行解，再进行每组最多8条合同的联合MILP邻域求解，每次候选都重新核算全网目标；只保留不更贵的结果。全图模型因规模阈值转为这种限时邻域方式，不宣称全局最优。其他合同保持固定，邻域里的“已支付土建”仅表示同一候选内被其他线路共享，不表示真实现网可以免费复用。</p>
<h2>对齐和保底</h2><p>Plan保持原来的两个PM与一个NRO，其余工程保留各自PM。所有原始光学端点、CAPACITE、MODULO、NB_FIBRE_U、NB_FIBRE_D、REF_PM等字段逐项冻结，未再采用“一需求一芯”的替代假设；这些字段本身未被工程审核为正确。HCA02的45栋未分配、HCA03的引用异常都没有被默默补齐。原图室外INFRA的端点连接也作为合同保留，避免简单删除未挂光缆的预留承载来制造收益；管孔组合/可用容量仍待专业核实，连接守恒不等于管孔容量已验证。</p>
<p>首尾重合或非简单的源线路冻结其几何和材料费，对应承载边强制保留。模型检查通过只表示这些冻结合同的物理路径在给定图上成立，不表示源图异常已经解决。原图和新候选使用相同许可假设：原始画出的承载作为来源证据保留；新增OSM道路和短接入段只生成待审候选，避开已知第三方建筑，不能据此确认施工权。</p>
<h2>价格与尚缺项目</h2><p>沿用本日摩洛哥Protecom公开材料挂牌价及CYPE Maroc预算数据，见<a href='price_catalog.csv'>价目与来源</a>。光缆按米销售口径需供应商确认，不同光纤等级/护套、原图4/8/16/64芯的替代报价需复核。统一管沟截面0.40×0.80m，1×110mm包封管预算代理{CIVIL:.2f} MAD/m，不能认为原图2WAY、多孔PVC或NR字段已被证明等价。</p>
<p>尚未计入PM/NRO/ODF、分光器及适配器、实际楼内垂直光缆、光缆牵引、盘留损耗、逐纤接续、测试验收、穿路恢复、许可、运输、承包利润和税等。原始状态DEPLOYE/EN PROJET原样保留，但统一采用重新新建的条件预算，不能解释为今天的新增投资。</p>
{panels}<h2>验证</h2><p>核验记录见<a href='verification.json'>verification.json</a>：输入哈希、导出后光学字段、几何端点、完整光缆长度、承载并集、全网金额和保底约束。GeoPackage包括原/新室外光缆、所有冻结室内/立管/立面光缆、承载、原始设备与建筑点、待审额外井及背景道路/建筑。绿色承载的变化可以大于光缆变化；无必要的光学改变不会为了让图片显得不同而生成。</p></html>'''
    (output/'report.html').write_text(report,encoding='utf-8')
    (output/'README.txt').write_text('先打开report.html。两套对比保持原始光学合同；完整线路在各工程actual_routes.gpkg。金额为条件小计，工程级验证和缺失价格待确认。\n',encoding='utf-8')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--templates',type=Path,required=True);p.add_argument('--previous-prices',type=Path,required=True);a=p.parse_args()
    enrich_and_render(a.output,a.templates,a.previous_prices)
