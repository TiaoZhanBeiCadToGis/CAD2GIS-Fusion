"""Post-verification Plan portfolio selection and same-scope manual comparison."""
from pathlib import Path
from collections import Counter
import argparse,csv,html,json,math,sys
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha


def case_geometry(case):
    from shapely.geometry import shape
    from shapely.ops import unary_union
    from cad2gis.design.eight_layer_output import _line_geometry
    base=read(case/'static-catalog.json');points={k:shape(v) for k,v in base['points'].items()};geoms={k:shape(v) for k,v in base['geometries'].items()}
    lines=[];owners=[]
    for j in (1,2):
        c=read(case/f'pm-{j}/catalog.json');s=read(case/f'pm-{j}/result.json')['solution'];aa={a['arc_id']:a for a in c['problem']['arcs']}
        for k in s['cables']:
            if aa[k].get('kind')=='INDOOR_PASS_THROUGH':continue
            lines.append(_line_geometry(c['problem'],points,geoms,aa[k]));owners.append(j)
    for s in read(case/'transport.json')['segments']:
        lines.append(_line_geometry(base['problem'],points,geoms,s));owners.append(0)
    summary=read(case/'summary.json');civil=unary_union([geoms[k] for k in summary['selected_carriers']])
    assert math.isclose(sum(g.length for g in lines),summary['cable_m'],abs_tol=1e-4)
    assert math.isclose(civil.length,summary['civil_m'],abs_tol=1e-4)
    return lines,civil,owners,points


def geometry_metrics(lines,civil):
    from shapely import set_precision,union_all
    from shapely.strtree import STRtree
    from shapely.geometry import Point
    normalized=[set_precision(g,1e-5) for g in lines if g.length>1e-8];net=union_all(normalized,grid_size=1e-5)
    tree=STRtree(normalized);shared=0.;bends=0
    for seg in net.geoms if hasattr(net,'geoms') else [net]:
        mid=seg.interpolate(.5,normalized=True);count=0
        for i in tree.query(mid.buffer(1e-4)):
            g=normalized[int(i)]
            if g.distance(mid)<=1e-4 and seg.difference(g.buffer(1e-4)).length<=1e-4:count+=1
        if count>=2:shared+=seg.length
    for g in lines:
        xy=list(g.coords)
        for a,b,c in zip(xy,xy[1:],xy[2:]):
            u=(b[0]-a[0],b[1]-a[1]);v=(c[0]-b[0],c[1]-b[1]);lu=math.hypot(*u);lv=math.hypot(*v)
            if min(lu,lv)>=.2 and math.degrees(math.acos(max(-1,min(1,(u[0]*v[0]+u[1]*v[1])/(lu*lv)))))>=15:bends+=1
    straight=sum(Point(g.coords[0]).distance(Point(g.coords[-1])) for g in lines)
    return dict(shared_corridor_m=shared,shared_fraction_of_civil=shared/civil.length,cable_occupied_m=net.length,
        cumulative_turns_ge15deg=bends,curvature_ratio=sum(g.length for g in lines)/straight,
        shared_precision_grid_m=1e-5,shared_coverage_tolerance_m=1e-4)


def report(repo,root,output):
    import geopandas as gpd
    from shapely.ops import unary_union
    from scripts.export_plan_joint import verify_source_binding,verified_pins
    output.mkdir(exist_ok=False)
    base=repo/'project/data/output/local_confidential/plugin_demo_analysis';g47=base/'g47_permitted_pm_sites_20261031'
    cases=[]
    candidates=[root/'verified-length-baseline-02',root/'verified-cost-baseline-02',*root.glob('final-*')]
    candidates+=[p.parent for p in (root/'warm-portfolio-03').glob('*/independent-verification.json')]
    for case in candidates:
        proof_path=case/'independent-verification.json'
        if not proof_path.is_file():continue
        proof=read(proof_path);assert proof['status']=='PASS';verify_source_binding(case,proof)
        row=read(case/'summary.json');row['case']=str(case);row['line_cost_mad_ht']=1.1*sum(row['cost_components'][k] for k in ['civil','cable','boxes'])
        lines,civil,owners,points=case_geometry(case);row['geometry']=geometry_metrics(lines,civil);cases.append(row)
    cost=min(cases,key=lambda r:(r['estimate_mad_ht'],r['cable_m']))
    length=min((r for r in cases if r['mode']=='LENGTH'),key=lambda r:(r['objective_m'],r['cable_m']))
    selection={k:{n:r[n] for n in ['case','mode','proposal_id','cable_m','civil_m','objective_m','estimate_mad_ht','cost_components','geometry']} for k,r in [('COST',cost),('LENGTH',length)]}
    dump(output/'final-selection.json',selection)
    old=read(g47/'comparison.json');manual=dict(old['manual_reference']);gp=base/'g42_competition_solve_20261031/manual-reference.gpkg'
    mf=gpd.read_file(gp,layer='manual_CABLE').to_crs(32629);manual_lines=list(mf.loc[mf.MODE_POSE!='COLONNE MONTANTE','geometry'])
    infra=gpd.read_file(gp,layer='manual_INFRASTRUCTURE').to_crs(32629)
    manual_civil=unary_union([*mf.loc[mf.MODE_POSE=='SOUTERRAIN','geometry'],*infra.loc[infra.TYPE=='SOUTERRAIN','geometry']])
    assert math.isclose(sum(g.length for g in manual_lines),manual['cable_m'],abs_tol=1e-4)
    assert math.isclose(manual_civil.length,manual['civil_m'],abs_tol=1e-4)
    manual['geometry']=geometry_metrics(manual_lines,manual_civil)
    rows=[dict(scenario='人工方案',cable_m=manual['cable_m'],civil_m=manual['civil_m'],line_cost_mad_ht=manual['line_cost_excluding_pm_mad_ht'],total_including_pm=None)]
    for r in old['selected_comparison']:rows.append(dict(scenario='原'+r['mode'],cable_m=r['cable_m'],civil_m=r['civil_m'],line_cost_mad_ht=r['line_cost_excluding_pm_mad_ht'],total_including_pm=r['total_including_pm_mad_ht']))
    for label,r in [('新成本推荐',cost),('新纯长度推荐',length)]:
        rows.append(dict(scenario=label,cable_m=r['cable_m'],civil_m=r['civil_m'],line_cost_mad_ht=r['line_cost_mad_ht'],total_including_pm=r['estimate_mad_ht']))
    for r in rows:
        r['vs_manual_cable_pct']=100*(r['cable_m']/manual['cable_m']-1);r['vs_manual_civil_pct']=100*(r['civil_m']/manual['civil_m']-1)
        r['vs_manual_model_line_cost_pct']=100*(r['line_cost_mad_ht']/manual['line_cost_excluding_pm_mad_ht']-1)
    with (output/'方案对比.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    data=dict(status='INDEPENDENT_SOURCE_BOUND_RESEARCH_COMPARISON',selection=selection,rows=rows,manual=manual,
        candidates=cases,fixed_sites=['NRO','PM1','PM2'],coverage=dict(buildings=51,units=1018,reviewed_corridors=35),
        manual_hardware_equivalence_verified=False,manual_pm_opening_cost_unknown=True,global_optimum_claimed=False,
        lengths_scope='MEASURED_OUTDOOR_PHYSICAL_CABLE_NOT_CORE_KM;UNMEASURED_INDOOR_EXCLUDED',
        candidate_scope='SIX_WHOLE_BUILDING_ASSIGNMENT_PROPOSALS_PLUS_BOUNDED_TREE_AND_MILP_SEARCH',
        pins={str(p):sha(p) for p in [g47/'comparison.json',gp,*[Path(r['case'])/'independent-verification.json' for r in cases]]})
    dump(output/'comparison.json',data)
    render(base,output,manual_lines,rows,old,selection)
    lines=''.join('<tr>'+''.join('<td>'+html.escape(str(x))+'</td>' for x in [r['scenario'],f"{r['cable_m']/1000:.3f}",f"{r['civil_m']/1000:.3f}",f"{r['line_cost_mad_ht']/10000:.2f}",'-' if r['total_including_pm'] is None else f"{r['total_including_pm']/10000:.2f}"] )+'</tr>' for r in rows)
    selected=''.join('<li>'+label+'：PM负载 '+str([s['load'] for s in read(Path(r['case'])/'sites.json')])+'；柜型 '+str([s['type'] for s in read(Path(r['case'])/'sites.json')])+'；PBO '+str(sum(p['pbo'] for p in r['pm']))+'；BPE '+str(sum(p['bpe'] for p in r['pm'])+len(read(Path(r['case'])/'transport.json')['junctions']))+'</li>' for label,r in [('成本推荐',cost),('纯长度推荐',length)])
    body=f'''<!doctype html><html lang="zh"><meta charset="utf-8"><title>Plan联合优化与人工对比</title><style>body{{max-width:1350px;margin:30px auto;padding:24px;font:16px/1.8 "Microsoft YaHei",sans-serif;color:#193044;background:#f4f7fb}}section{{padding:24px;background:white;margin:18px 0;border-radius:12px}}table{{width:100%;border-collapse:collapse}}td,th{{padding:10px;border-bottom:1px solid #ddd}}img{{width:100%}}a{{color:#086b9e}}</style><h1>Plan：固定人工SITE的联合优化</h1><section><p>51栋、1018户全部参与；NRO、PM1、PM2保持人工实勘许可坐标。搜索整栋归属调整、BPE合并/拆分/迁移、子树改接、PBO配置及多芯共缆；所有候选重算树的实际芯数、容量、出缆口和整网共享土建。道路交点不自动成为光缆熔接点。</p><table><tr><th>方案</th><th>光缆km</th><th>去重土建km</th><th>不含PM线路概算万MAD HT</th><th>含PM概算万MAD HT</th></tr>{lines}</table><p>费用采用已经确认的比赛估算规则：唯一土建400 MAD/m；各芯数安装光缆按原价格表；PBO290、BPE650；统一加10%预留。人工PM柜价未知，仅按不含PM的线路概算同比。金额是模型比较，不是实际采购报价或工程节省承诺。</p><ul>{selected}</ul><img src="人工_原成本_新推荐_线路对比.png"><img src="成本与纯长度_线路对比.png"></section><section><h2>这次改变了什么</h2><p>过去的短路搜索主要固定原有父子关系和箱体分组，即使每条路径较短，仍可能多次重复长馈线。现在先保留每栋真实楼内连接，再联合调整室外分组及多芯汇聚。设备增加或合并都计费；需求和端口不允许被省略。两个分区完成可行接入后，逐分区以另一分区的当前线路计算边际成本，最终用实际几何并集检查整网收益。</p><p>纯长度目标为“累计物理光缆米数＋唯一土建米数”，设备价格为0，各芯数每米系数相同；费用只在方案完成后复评。成本目标仍可能接受部分费用与长度的取舍，所以另保留纯长度方案。</p><h2>字段与验证</h2><p>八大图层使用官方141个字段，不增加或删减业务列；已知原始SITE和楼栋事实保留，设计编号与引用按统一规则生成。每条光缆另有规划芯数预留台账，不能把规划占用伪写成已投产占用。无依据的厂家、型号、安装方式、室内实测长度仍留空并标为待核实；空图层保持正式字段结构。</p><p>正式记录和QGIS另经严格源几何/通行权/物理载体绑定、51栋1018户守恒、PM/BPE容量端口、上联芯数及光预算、几何长度/全网并集、最小充分光缆规格验证。QGIS含GPKG及八层SHP，验证原目录及移动目录重开、字段属性与几何一致。</p><p>搜索限于现有经审核通道、有限BPE候选、整栋分配邻域和有时限求解；未证明全局最优。人工与算法的室内设计和设备产品不完全等价，未测室内长度不计入上述长度。现场通行许可、具体管径填充与产品施工参数仍需实测。</p><p><a href="方案对比.csv">下载对比表</a> · <a href="comparison.json">完整候选和验证依据</a> · <a href="../COST-QGIS/PLAN_标准八层设计草案.qgz">成本推荐QGIS</a> · <a href="../LENGTH-QGIS/PLAN_标准八层设计草案.qgz">纯长度QGIS</a></p></section></html>'''
    (output/'Plan联合优化对比.html').write_text(body,encoding='utf8');print('PLAN_COMPARISON_READY',json.dumps([(r['scenario'],r['cable_m'],r['line_cost_mad_ht']) for r in rows],ensure_ascii=True),flush=True)


def render(base,output,manual_lines,rows,old,selection):
    import matplotlib;matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from PIL import Image
    from pyproj import Transformer
    from shapely.ops import transform,unary_union
    plt.rcParams['font.sans-serif']=['Microsoft YaHei','DejaVu Sans'];plt.rcParams['axes.unicode_minus']=False
    meta=read(base/'g29_plan_corridor_revision_20261026/sources/imagery-z18-acquisition.json');e=meta['extent3857'];w,h=meta['size'];tf=Transformer.from_crs(32629,3857,always_xy=True)
    def px(x,y,z=None):
        x,y=tf.transform(x,y);return (x-e[0])/(e[2]-e[0])*w,(e[3]-y)/(e[3]-e[1])*h
    bg=Image.open(base/'g29_plan_corridor_revision_20261026/sources/world-imagery-z18.jpg')
    original=Path(old['selection']['COST']['case']);og=case_geometry(original);oldlines=og[0]
    costcase=Path(selection['COST']['case']);lengthcase=Path(selection['LENGTH']['case']);cl=case_geometry(costcase);ll=case_geometry(lengthcase)
    bounds=transform(px,unary_union([*manual_lines,*oldlines,*cl[0],*ll[0]])).bounds;x1,y1,x2,y2=bounds
    pointcache={original:og[3],costcase:cl[3],lengthcase:ll[3]}
    def panel(ax,lines,owners,title,case=None):
        ax.imshow(bg)
        for g,owner in zip(lines,owners):q=transform(px,g);ax.plot(*q.xy,color={0:'#ff60d9',1:'#59def5',2:'#ffd15c'}[owner],lw=1.4)
        if case:
            pts=pointcache[case]
            for s,label in [('root','NRO'),*[(r['node'],'PM'+str(j)) for j,r in enumerate(read(case/'sites.json'),1)]]:
                pt=transform(px,pts[s]);ax.scatter(pt.x,pt.y,s=35,c='#ff60d9',edgecolors='white',zorder=8);ax.annotate(label,(pt.x,pt.y),xytext=(4,5),textcoords='offset points',color='white',fontsize=8,bbox=dict(facecolor='#172638',alpha=.8,pad=2,edgecolor='none'))
        ax.set(xlim=(x1-25,x2+25),ylim=(y2+25,y1-25),title=title);ax.axis('off')
    fig,axs=plt.subplots(1,3,figsize=(21,6.2))
    for ax,lines,owners,title,case in [(axs[0],manual_lines,[1]*len(manual_lines),'人工方案\n光缆2.924km · 土建2.400km',costcase),(axs[1],oldlines,[1]*len(oldlines),'原成本方案\n光缆3.135km · 土建1.796km',original),(axs[2],cl[0],cl[2],f"新成本推荐\n光缆{selection['COST']['cable_m']/1000:.3f}km · 土建{selection['COST']['civil_m']/1000:.3f}km",costcase)]:panel(ax,lines,owners,title,case)
    fig.suptitle('同一人工SITE、同一范围：人工／原保留方案／联合优化',fontsize=17);fig.text(.5,.025,'已测室外范围；不含未测楼内长度。底图：本地缓存 Esri / Maxar 等。',ha='center');fig.tight_layout(rect=(0,.05,1,.94));fig.savefig(output/'人工_原成本_新推荐_线路对比.png',dpi=160);plt.close(fig)
    x1,y1,x2,y2=transform(px,unary_union([*cl[0],*ll[0]])).bounds
    fig,axs=plt.subplots(1,2,figsize=(16,5.5))
    for ax,key,data,case in [(axs[0],'COST',cl,costcase),(axs[1],'LENGTH',ll,lengthcase)]:
        r=selection[key];panel(ax,data[0],data[2],('成本推荐' if key=='COST' else '纯长度推荐')+f"\n光缆{r['cable_m']/1000:.3f}km · 土建{r['civil_m']/1000:.3f}km",case)
    fig.suptitle('人工确认SITE固定；粉色上联，青色／黄色为两个PM配线网',fontsize=15);fig.tight_layout(rect=(0,.02,1,.93));fig.savefig(output/'成本与纯长度_线路对比.png',dpi=160);plt.close(fig)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['repo','root','output']:p.add_argument('--'+n,type=Path,required=True)
    a=p.parse_args();report(a.repo,a.root,a.output)
