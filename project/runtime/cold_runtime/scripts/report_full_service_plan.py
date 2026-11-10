"""Reconciled source/full-service metrics and real-coordinate comparison maps."""
from collections import Counter
import csv
import html
import json
from pathlib import Path
import sys
from xml.etree import ElementTree as ET

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from PIL import Image
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from pyproj import Transformer
from shapely.geometry import shape,Point
from shapely.ops import transform,unary_union
from cad2gis.design.full_service_candidates import CABLE_PRICES,PBO_PRICES,PM_SPECS,verify_and_quote
from cad2gis.design.construction_alignment import bend_count
from scripts.investigate_plan_service import dump,sha


def main(root):
    read=lambda path:json.loads(path.read_text(encoding='utf8'))
    selected=root/'final';original=read(root/'source-audit/original-records.json');audit=read(root/'source-audit/manual-building-audit.json')
    packages={mode:read(selected/mode/'design-records.json') for mode in ['COST','LENGTH']}
    manual=dict(crs=original['crs'],layers={layer:[dict(geometry=r['geometry'],properties={k:v for k,v in r.items() if k!='geometry'}) for r in rows] for layer,rows in original['layers'].items()})
    packages={'MANUAL':manual,**packages};stats={};features={}
    for mode,package in packages.items():
        tf=Transformer.from_crs(package['crs'],'EPSG:32629',always_xy=True).transform
        cables=[(r['properties'],transform(tf,shape(r['geometry']))) for r in package['layers']['CABLE']]
        infra=[transform(tf,shape(r['geometry'])) for r in package['layers']['INFRASTRUCTURE']]
        pc=Counter(r['properties']['TYPE'] for r in package['layers']['PTECH']);bc=Counter(r['properties']['TYPE'] for r in package['layers']['BOITE'])
        if mode=='MANUAL':
            pm_ports=Counter()
            for r in package['layers']['BOITE']:
                p=r['properties']
                if p['TYPE']=='PBO':pm_ports[p['REF_PM']]+=p['CAPACITE']
            pm_cost=sum(next(price for capacity,price in PM_SPECS if capacity>=ports) for ports in pm_ports.values())
            components=dict(civil=340*unary_union(infra).length,ptech=sum(pc[k]*v for k,v in [('CHAMBRE',6000),('IMMEUBLE',150),('ANCRAGE FACADE',100)]),
                cable=sum(g.length*CABLE_PRICES[int(p['CAPACITE'])] for p,g in cables),
                boxes=sum(PBO_PRICES[r['properties']['CAPACITE']] if r['properties']['TYPE']=='PBO' else 650*max(144,r['properties']['CAPACITE'])/144 for r in package['layers']['BOITE']),pm=pm_cost)
            quote=dict(cable_m=sum(g.length for p,g in cables),civil_unique_m=unary_union(infra).length,
                total_mad_with_10percent=1.1*sum(components.values()),cost_components=components,
                households=1018,buildings=51,pbo_count=bc['PBO'],bpe_count=bc['BPE'],pbo_ports=sum(pm_ports.values()),
                pbo_capacity_counts=dict(Counter(r['properties']['CAPACITE'] for r in package['layers']['BOITE'] if r['properties']['TYPE']=='PBO')),
                exterior_cable_m=sum(g.length for p,g in cables if p['MODE_POSE']!='COLONNE MONTANTE'),
                riser_plan_cable_m=sum(g.length for p,g in cables if p['MODE_POSE']=='COLONNE MONTANTE'),
                layer_counts={k:len(v) for k,v in package['layers'].items()},ptech_types=dict(pc),official_acceptance=False)
        else:quote=verify_and_quote(package)
        union=unary_union([g for p,g in cables]);quote.update(cable_unique_m=union.length,
            cable_geometric_overlap_percent=100*(1-union.length/quote['cable_m']),
            bends_15deg=sum(bend_count(g) for p,g in cables),fiber_core_m=sum(g.length*p['CAPACITE'] for p,g in cables),
            cable_count_by_capacity=dict(Counter(p['CAPACITE'] for p,g in cables)))
        stats[mode]=quote
        if mode!='MANUAL':
            pending=quote['quality']['missing_required'];dump(selected/mode/'必填字段待核查.json',pending)
            with (selected/mode/'逐栋完整服务分配.csv').open('w',encoding='utf-8-sig',newline='') as f:
                w=csv.writer(f);w.writerow(['IMB','生成PBO','原人工服务PBO','分配户数','盒体容量','楼栋入口'])
                for r in package['relationships']['premise_pbo']:
                    w.writerow([r['premise_code'],r['pbo_code'],r.get('source_pbo_code'),r['allocated_units'],r['service_capacity'],package['full_service_contract']['entry_references'][r['premise_code']]])
        for layer in package['layers']:
            features[mode,layer]=[(r['properties'],transform(Transformer.from_crs(package['crs'],'EPSG:3857',always_xy=True).transform,shape(r['geometry']))) for r in package['layers'][layer]]
    dump(root/'三方案完整指标.json',stats)
    rows=[('服务楼栋数','buildings'),('服务户数','households'),('PBO数量','pbo_count'),('BPE数量','bpe_count'),
          ('PBO总容量','pbo_ports'),('光缆累计图面长度m','cable_m'),('其中外部光缆m','exterior_cable_m'),
          ('其中竖向光缆图面m','riser_plan_cable_m'),('通道去重图面长度m','civil_unique_m'),
          ('光缆15度以上折角数','bends_15deg'),('光缆几何重复长度比例%','cable_geometric_overlap_percent'),
          ('纤芯米','fiber_core_m'),('估算费用含10%预留MAD','total_mad_with_10percent')]
    table=[]
    for name,key in rows:table.append([name,*[stats[m][key] for m in ['MANUAL','COST','LENGTH']]])
    for layer in manual['layers']:table.append([layer+'数量',*[stats[m]['layer_counts'][layer] for m in ['MANUAL','COST','LENGTH']]])
    for type_ in ['CHAMBRE','IMMEUBLE','ANCRAGE FACADE']:table.append(['PTECH '+type_,*[stats[m]['ptech_types'].get(type_,0) for m in ['MANUAL','COST','LENGTH']]])
    for key in ['civil','ptech','cable','boxes','pm']:table.append(['费用 '+key+' MAD',*[stats[m]['cost_components'][key] for m in ['MANUAL','COST','LENGTH']]])
    with (root/'三方案完整指标.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['指标','人工完整原图','成本候选','长度候选']);w.writerows(table)
    # Same-level crossings have become explicit shared nodes; mixed levels
    # remain a grade-review list, never automatic chambers.
    p=packages['COST'];tf=Transformer.from_crs(p['crs'],'EPSG:32629',always_xy=True).transform
    lines=[(r['properties'],transform(tf,shape(r['geometry']))) for r in p['layers']['INFRASTRUCTURE']]
    mixed=[]
    for i,(a,ga) in enumerate(lines):
        for b,gb in lines[i+1:]:
            if a['TYPE']==b['TYPE']:continue
            hit=ga.intersection(gb)
            if hit.geom_type=='Point' and min(hit.distance(Point(g.coords[j])) for g in [ga,gb] for j in [0,-1])>.001:
                mixed.append(dict(infra_a=a['CODE'],type_a=a['TYPE'],infra_b=b['CODE'],type_b=b['TYPE'],point_m=[hit.x,hit.y],requires_grade_review=True))
    well_pairs=[];wells=[(r['properties']['CODE'],transform(tf,shape(r['geometry']))) for r in p['layers']['PTECH'] if r['properties']['TYPE']=='CHAMBRE']
    for i,(a,ga) in enumerate(wells):
        for b,gb in wells[i+1:]:
            d=ga.distance(gb)
            if d<=8:well_pairs.append(dict(a=a,b=b,distance_m=d,priority=d<=5))
    dump(root/'工程审查清单.json',dict(mixed_level_crossings=mixed,well_pairs_within_8m=well_pairs,
        rule='井类8m审查入口，5m内优先；不自动合井或升级人孔井',unknown_vertical_construction_length=True,
        all_required_fields_verified=False,conditional_55_pbo_not_equivalent_without_riser_access_confirmation=True))
    # Render maps in the imagery's native projection; all reported lengths use UTM.
    imagery=root.parent/'g29_plan_corridor_revision_20261026/PLAN-A-reviewed'
    vrt=ET.parse(imagery/'source_imagery.vrt').getroot();gt=[float(x) for x in vrt.findtext('GeoTransform').split(',')]
    width=int(vrt.attrib['rasterXSize']);height=int(vrt.attrib['rasterYSize']);image=Image.open(imagery/'source_imagery.jpg')
    image_extent=(gt[0],gt[0]+width*gt[1],gt[3]+height*gt[5],gt[3])
    plt.rcParams.update({'font.family':'Microsoft YaHei','axes.unicode_minus':False})
    bounds=unary_union([g for m in packages for pr,g in features[m,'CABLE']]).bounds
    colors={'JAD-MAR-0001':'#26d9e3','JAD-MAR-0002':'#ffce55'}
    def render(file,zoom=False):
        fig,axes=plt.subplots(1,3,figsize=(21,7.5),dpi=170)
        if zoom:
            view=unary_union([g for pr,g in features['MANUAL','IMB']]).bounds
        else:view=bounds
        x0,y0,x1,y1=view;pad=max(x1-x0,y1-y0)*.06;view=(x0-pad,x1+pad,y0-pad,y1+pad)
        for ax,mode,title in zip(axes,['MANUAL','COST','LENGTH'],['人工完整原图','成本候选：保留原服务位置','长度候选：保留原服务位置']):
            ax.imshow(image,extent=image_extent,origin='upper',alpha=.9)
            for pr,g in features[mode,'INFRASTRUCTURE']:
                ax.plot(*g.xy,color='#40566a',lw=2.8,alpha=.7,zorder=2)
            for pr,g in features[mode,'CABLE']:
                color='#fb65d5' if pr.get('TYPE_CABLE')=='TRANSPORT' else colors.get(pr.get('REF_PM'),'#f3d36b')
                ax.plot(*g.xy,color=color,lw=1.25 if pr.get('MODE_POSE')!='COLONNE MONTANTE' else 1.8,zorder=3)
            for pr,g in features[mode,'IMB']:ax.scatter(g.x,g.y,s=6,c='#202a35',marker='s',edgecolors='white',linewidths=.3,zorder=4)
            for pr,g in features[mode,'BOITE']:
                if pr['TYPE']=='PBO':ax.scatter(g.x,g.y,s=7,c=colors.get(pr.get('REF_PM'),'#ffffff'),edgecolors='white',linewidths=.35,zorder=5)
            for pr,g in features[mode,'SITE']:
                label='NRO' if pr['TYPE']=='NRO' else 'PM1' if pr['CODE']=='JAD-MAR-0001' else 'PM2'
                ax.scatter(g.x,g.y,s=34,c='#fb65d5',edgecolors='white',linewidths=.8,zorder=6)
                ax.annotate(label,(g.x,g.y),xytext=(4,5),textcoords='offset points',color='white',fontsize=9,weight='bold',bbox=dict(facecolor='#263442',alpha=.75,pad=1.5,edgecolor='none'),zorder=7)
            s=stats[mode];ax.set_title(f'{title}\n光缆 {s["cable_m"]/1000:.3f} km · PBO {s["pbo_count"]} · 预算 {s["total_mad_with_10percent"]/10000:.2f} 万MAD',fontsize=11,pad=10)
            ax.set_xlim(view[0],view[1]);ax.set_ylim(view[2],view[3]);ax.set_aspect('equal');ax.axis('off')
        fig.suptitle('完整服务范围：51栋 / 1018户；人工全部141个PTECH均计入',fontsize=15,y=.98)
        fig.text(.5,.035,'粉色：NRO—PM传输；青／黄：PM1／PM2配线；白边圆点：PBO。图面长度含原49条竖向线，不代表已知楼层施工高度。',ha='center',fontsize=10)
        fig.subplots_adjust(left=.01,right=.99,bottom=.08,top=.9,wspace=.025);fig.savefig(root/file,facecolor='white');plt.close(fig)
    render('完整网络线路对比.png');render('楼栋服务线路放大对比.png',True)
    fig,axes=plt.subplots(2,2,figsize=(12,10),dpi=150)
    for j,codes in enumerate([{'UNF-CHA-0025','UNF-CHA-0027'},{'UNF-CHA-0037','UNF-CHA-0039'}]):
        focus=unary_union([g for pr,g in features['LENGTH','PTECH'] if pr['CODE'] in codes]).centroid
        for ax,mode in zip(axes[j],['COST','LENGTH']):
            ax.imshow(image,extent=image_extent,origin='upper',alpha=.8)
            for pr,g in features[mode,'INFRASTRUCTURE']:ax.plot(*g.xy,color='#f4cc37',lw=2.5)
            for pr,g in features[mode,'CABLE']:ax.plot(*g.xy,color='#28a5d8',lw=.8,alpha=.7)
            count=0
            for pr,g in features[mode,'PTECH']:
                if abs(g.x-focus.x)>13 or abs(g.y-focus.y)>13:continue
                if pr['TYPE']=='CHAMBRE':count+=1
                ax.scatter(g.x,g.y,s=45,c='#fffaf0',edgecolors='#e55135',marker='D',zorder=5)
                ax.annotate(pr['CODE'].rsplit('-',1)[-1],(g.x,g.y),xytext=(5,6),textcoords='offset points',fontsize=9,bbox=dict(facecolor='white',alpha=.8,pad=1))
            ax.set_xlim(focus.x-13,focus.x+13);ax.set_ylim(focus.y-13,focus.y+13);ax.set_aspect('equal');ax.axis('off')
            ax.set_title(('成本候选' if mode=='COST' else '长度候选')+f' · 局部井类点 {count} 个',fontsize=12)
    fig.suptitle('5米内井对复核：费用目标与长度目标的局部取舍',fontsize=15)
    fig.text(.5,.02,'相同尺度；数字为PTECH编号末4位。井型、规格和安装条件待核查，未自动认定为人孔井。',ha='center',fontsize=10)
    fig.subplots_adjust(left=.03,right=.97,top=.92,bottom=.06,hspace=.12,wspace=.06);fig.savefig(root/'井类近距取舍对比.png',facecolor='white');plt.close(fig)
    def fmt(v):return f'{v:,.2f}' if isinstance(v,float) else str(v)
    tr=''.join('<tr>'+''.join('<td>'+html.escape(fmt(v))+'</td>' for v in row)+'</tr>' for row in table)
    building_rows=''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in [r['imb_code'],r['demand'],r['anchor_pbo'],', '.join(r['pbo_codes']),r['pbo_ports'],r['allocated_units'],r['anchor_direction']])+'</tr>' for r in audit['buildings'])
    conditional=read(root/'attempt04/conditional-selection.json')['COST']['quote']
    improvement=100*(1-stats['COST']['total_mad_with_10percent']/stats['MANUAL']['total_mad_with_10percent'])
    text=f'''<!doctype html><html lang="zh"><meta charset="utf-8"><title>Plan完整服务调查与优化</title><style>body{{font:16px/1.65 "Microsoft YaHei",sans-serif;color:#183044;max-width:1500px;margin:32px auto;padding:0 24px}}table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{border:1px solid #d2dce3;padding:7px;text-align:left}}th{{background:#edf5f9}}img{{width:100%}}.note{{background:#fff3db;padding:14px}}</style>
    <h1>Plan：逐栋完整服务调查与两目标优化</h1>
    <p>51栋、1018户，49组双PBO＋2组单PBO。入口字段锚定整栋PBO链，并非完整盒体清单。原图全部141个PTECH、118个BOITE、120条CABLE、193条INF均保留统计。</p>
    <p>原图有1个7.1异常：PBO-JAD-MAR-0054容量12、覆盖14户。原图逐栋分配均守恒；7.2按PM汇总通过。BAT-0026的BPE_CODE引用链末端0056，而非上游0055。118个原CABLE_AMONT引用与当前CABLE.CODE不直接匹配，原值保留并另列问题。</p>
    <p>主候选保留全部100个原服务位置及逐点服务户数，0054按需求选24容量。两目标先在同一16项候选池中交叉选择，再对8m内井类点按各自目标复核。成本候选进一步合并2座邻近井，长度候选保留较短通道，最终两者有局部差异。删除3个仅过线BPE；几何去回绕、地下共管节点明确设计，没有新增光学接续。</p>
    <img src="完整网络线路对比.png"><img src="楼栋服务线路放大对比.png"><img src="井类近距取舍对比.png">
    <h2>统一估价与完整指标</h2><p>人工与算法同价：土建340 MAD/图面去重米；井类6000、楼栋150、外墙100；PBO12为290，PBO24为580（无24容量报价，采用两倍12容量的保守研究假设）；BPE按144容量650起算，较大规格线性估计；PM按所配PBO端口总容量选择256/512/1024柜，35000/50000/80000。两套算法和人工均按此规则计PM。再加10%预留。设备安装、熔接测试等未独立核价，仍属于预留概算。</p>
    <p>该估价下主候选较人工原图低约{improvement:.2f}%，这是统一假设下的研究估算。新价格口径将24容量盒体和PM端口规模纳入，不能与先前95点或统一盒体价的数字直接混用。</p>
    <table><tr><th>指标</th><th>人工完整原图</th><th>成本候选</th><th>长度候选</th></tr>{tr}</table>
    <h2>校验范围与待核查</h2><p>户数、盒体容量、入口链、原服务位置、49条原竖向几何、设备端点、PTECH支撑、承载路径、无自交及地下节点回放通过；工作簿6.4/6.5/7.1/7.2单独复核通过。标准八层及141个字段原样交付，QGIS/GPKG/SHP实际回读核验。</p>
    <p class="note">仍为研究草案，并非全部官方规则验收通过：当前成本候选有{stats['COST'].get('mandatory_missing_count')}项必填属性缺失，详见逐字段清单。新共管节点井型与安装条件、先前建筑支撑安装假设仍需核查。楼层竖向真实施工长度未知，未按假造层高估算；所有长度和相关预算均为二维图面部分。非全局最优。</p>
    <p>另保留55个PBO条件候选：图面光缆{conditional['cable_m']:.2f}m，估价{conditional['total_mad_with_10percent']:.2f}MAD。它依赖24容量入口盒可通过楼内竖向布线服务整栋的假设，未替代100个原分散位置的服务核查，未作为主方案降本结论。</p>
    <p>井类执行8m进入审查、5m优先；本轮井对审查记录{len(well_pairs)}对。混合敷设层级交叉待核查{len(mixed)}处，不能仅因二维相交就认定共管或自动增加井。</p>
    <h2>逐栋人工调查</h2><table><tr><th>IMB</th><th>需求</th><th>原BPE_CODE</th><th>完整PBO组</th><th>容量合计</th><th>户数合计</th><th>引用方向</th></tr>{building_rows}</table>
    <p><a href="final/COST/QGIS/PLAN_标准八层设计草案.qgz">成本QGIS工程</a> · <a href="final/LENGTH/QGIS/PLAN_标准八层设计草案.qgz">长度QGIS工程</a> · <a href="三方案完整指标.csv">指标CSV</a> · <a href="source-audit/逐栋IMB-PBO-光缆关联.csv">原始逐栋关系</a></p></html>'''
    (root/'完整服务调查与方案对比.html').write_text(text,encoding='utf8')
    (root/'最新成果入口.txt').write_text('主成果：final/COST/QGIS/PLAN_标准八层设计草案.qgz\n主成果：final/LENGTH/QGIS/PLAN_标准八层设计草案.qgz\n成本候选进一步合井，长度候选保留较短通道。保留原100个服务位置；55盒另属条件候选。\n报告：完整服务调查与方案对比.html\n此前版本全部保留，不作为当前完整服务交付。',encoding='utf8')
    print(json.dumps(dict(status='REPORT_GENERATED',manual_cost=stats['MANUAL']['total_mad_with_10percent'],cost=stats['COST']['total_mad_with_10percent'],cable_m=stats['COST']['cable_m'],well_review_pairs=well_pairs,mixed_level_crossings=len(mixed),bends=[stats[m]['bends_15deg'] for m in stats],ptech=[stats[m]['layer_counts']['PTECH'] for m in stats]),ensure_ascii=True),flush=True)


if __name__=='__main__':main(Path(sys.argv[1]).resolve())
