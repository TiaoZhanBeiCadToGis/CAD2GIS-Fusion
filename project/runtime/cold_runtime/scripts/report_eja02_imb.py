"""Honest EJA02 report: full source and a separate exterior comparison boundary."""
from collections import Counter
from pathlib import Path
import csv,hashlib,html,json,sys
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
from PIL import Image
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform,unary_union
from cad2gis.design.construction_alignment import bend_count
from cad2gis.design.full_service_candidates import CABLE_PRICES,PBO_PRICES
from scripts.report_goal_delivery import canonical_manual
ROOT=WORK.parents[2]/'project/data/output/local_confidential/plugin_demo_analysis/g62_eja02_from_imb_20261102'
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    original=read(ROOT/'inputs-01/original-records.json');manual,_=canonical_manual(original)
    packages={'MANUAL':manual,**{m:read(ROOT/'final'/m/'design-records.json') for m in ['COST','LENGTH']}}
    q={m:read(ROOT/'final'/m/'verification.json') for m in ['COST','LENGTH']}
    tf=Transformer.from_crs(4326,32629,always_xy=True).transform
    names={'MANUAL':'完整人工原图','COST':'系统成本候选','LENGTH':'系统纯长度候选'};stats={}
    for mode,p in packages.items():
        layers=p['layers'];cables=[(r['properties'],transform(tf,shape(r['geometry']))) for r in layers['CABLE']]
        infra=[(r['properties'],transform(tf,shape(r['geometry']))) for r in layers['INFRASTRUCTURE']]
        boxes=[r['properties'] for r in layers['BOITE']];pt=Counter(r['properties']['TYPE'] for r in layers['PTECH'])
        outside=[(p,g) for p,g in cables if p['MODE_POSE']!='COLONNE MONTANTE'];inside=[(p,g) for p,g in cables if p['MODE_POSE']=='COLONNE MONTANTE']
        outinfra=[g for p,g in infra if p['TYPE']!='COLONNE MONTANTE']
        ports=sum(p['CAPACITE'] for p in boxes if p['TYPE']=='PBO')
        cabinet=next((c,v) for c,v in [(256,35000.),(512,50000.),(1024,80000.),(2048,160000.)] if c>=ports)
        costs=dict(civil=340*unary_union([g for _,g in infra]).length,
            ptech=sum({'CHAMBRE':6000.,'IMMEUBLE':150.,'ANCRAGE FACADE':100.}[t]*n for t,n in pt.items()),
            cable=sum(CABLE_PRICES[p['CAPACITE']]*g.length for p,g in cables),
            boxes=sum(PBO_PRICES[p['CAPACITE']] if p['TYPE']=='PBO' else 650*max(144,p['CAPACITE'])/144 for p in boxes),pm=cabinet[1])
        common={**costs,'civil':340*unary_union(outinfra).length,'cable':sum(CABLE_PRICES[p['CAPACITE']]*g.length for p,g in outside)}
        s=dict(layer_counts={l:len(rows) for l,rows in layers.items()},households=804,buildings=47,
            pbo=sum(b['TYPE']=='PBO' for b in boxes),bpe=sum(b['TYPE']=='BPE' for b in boxes),pbo_ports=ports,
            ptech_types=dict(pt),exterior_cable_m=sum(g.length for _,g in outside),
            known_indoor_plan_cable_m=sum(g.length for _,g in inside) if mode=='MANUAL' else None,
            cable_plan_total_m=sum(g.length for _,g in cables),civil_total_unique_m=unary_union([g for _,g in infra]).length,
            exterior_civil_unique_m=unary_union(outinfra).length,bends_exterior_15deg=sum(bend_count(g) for _,g in outside),
            repeated_exterior_cable_m=sum(g.length for _,g in outside)-unary_union([g for _,g in outside]).length,
            full_record_cost_with_10percent=1.1*sum(costs.values()),common_exterior_cost_with_10percent=1.1*sum(common.values()),
            full_record_cost_components=costs,common_exterior_cost_components=common,pm_catalog_selection=dict(capacity=cabinet[0],price=cabinet[1]),
            official_acceptance=False,indoor_full_service_equivalence_confirmed=False)
        if mode!='MANUAL':
            assert abs(s['full_record_cost_with_10percent']-q[mode]['total_mad_with_10percent'])<.001
            s.update(mandatory_nulls=q[mode]['mandatory_missing_count'],verification=q[mode],construction_and_permissions_confirmed=False)
        stats[mode]=s
    for m in ['COST','LENGTH']:
        stats[m]['common_exterior_cost_change_percent']=100*(stats[m]['common_exterior_cost_with_10percent']/stats['MANUAL']['common_exterior_cost_with_10percent']-1)
        stats[m]['exterior_cable_change_percent']=100*(stats[m]['exterior_cable_m']/stats['MANUAL']['exterior_cable_m']-1)
    rows=[]
    def row(label,key):rows.append([label,*[f'{stats[m][key]:.2f}' if isinstance(stats[m][key],float) else str(stats[m][key]) for m in packages]])
    for label,key in [('需求楼栋数','buildings'),('需求户数','households'),('PBO数量','pbo'),('BPE数量','bpe'),('PBO总端口','pbo_ports'),
        ('外部光缆长度 m','exterior_cable_m'),('外部管道几何去重长度 m','exterior_civil_unique_m'),
        ('完整记录光缆图面总长 m（室内范围不同）','cable_plan_total_m'),('完整记录INF去重总长 m（室内范围不同）','civil_total_unique_m'),
        ('外部光缆≥15度折角数','bends_exterior_15deg'),('外部光缆重复投影长度 m','repeated_exterior_cable_m'),
        ('外部同边界研究概算 MAD，含10%','common_exterior_cost_with_10percent'),('完整记录研究概算 MAD，含10%，室内范围不同','full_record_cost_with_10percent')]:row(label,key)
    for l in ['SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO']:rows.append([l+'对象数',*[str(stats[m]['layer_counts'][l]) for m in packages]])
    with (ROOT/'人工_成本_纯长度_指标对比.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f);w.writerow(['指标',*[names[m] for m in packages]]);w.writerows(rows)
    inputs=[ROOT/'inputs-01/original-records.json',*[ROOT/'final'/m/'design-records.json' for m in ['COST','LENGTH']]]
    result=dict(stats=stats,input_sha256={str(p):sha(p) for p in inputs},
        assumptions=['Single fixed PM delivery boundary; no invented NRO coordinate or uplink',
            'Original regional ZNRO 4406 preserved; case PM has804',
            'New47 proposed PBOs selected from IMB demand, not locked to original93 PBO coordinates',
            'All four-storey entry-to-subscriber service is an unconfirmed whole-building/riser assumption',
            'Original manual93 indoor cable records637.54m remain counted; proposed indoor height/length remains unknown, not measured zero',
            'Common exterior quote excludes source indoor CABLE/INF but retains all device costs; not proof of equal indoor functionality',
            '2048 PM price is two1024 research units160000 MAD, same for original and candidates',
            '24-port PBO price580 is two12-port units290; research approximation',
            'OSM mapped only6 building footprints; public-road and private-entry construction permits unconfirmed'],
        full_test_suite_run=False,global_optimum_claimed=False,official_acceptance=False)
    dump(ROOT/'指标与边界说明.json',result)
    font_manager.fontManager.addfont('C:/Windows/Fonts/msyh.ttc');plt.rcParams['font.family']='Microsoft YaHei';plt.rcParams['axes.unicode_minus']=False
    map_tf=Transformer.from_crs(4326,3857,always_xy=True).transform
    coords=[transform(map_tf,shape(r['geometry'])) for p in packages.values() for r in p['layers']['CABLE']]
    total=unary_union(coords).bounds;pad=25;x0,y0,x1,y1=total;bounds=[x0-pad,x1+pad,y0-pad,y1+pad]
    img=Image.open(ROOT/'imagery/source_imagery.jpg');imeta=read(ROOT/'imagery/imagery-source.json')
    fig,axes=plt.subplots(1,3,figsize=(23,8),dpi=150)
    for ax,(mode,p) in zip(axes,packages.items()):
        ax.imshow(img,extent=imeta['extent_3857'],origin='upper')
        for r in p['layers']['CABLE']:
            g=transform(map_tf,shape(r['geometry']));indoor=r['properties']['MODE_POSE']=='COLONNE MONTANTE'
            ax.plot(*g.xy,color='#F59D23' if indoor else '#38E6F5',linewidth=1.1 if not indoor else 1.4,zorder=3)
        for r in p['layers']['IMB']:
            g=transform(map_tf,shape(r['geometry']));ax.scatter(g.x,g.y,s=11,c='white',marker='s',edgecolors='#202C39',linewidths=.5,zorder=5)
        for r in p['layers']['BOITE']:
            g=transform(map_tf,shape(r['geometry']));isbpe=r['properties']['TYPE']=='BPE'
            ax.scatter(g.x,g.y,s=14 if isbpe else 9,c='#FFEA56' if isbpe else '#29E7F4',marker='^' if isbpe else 'o',edgecolors='#1D2938',linewidths=.4,zorder=6)
        for r in p['layers']['SITE']:
            g=transform(map_tf,shape(r['geometry']));ax.scatter(g.x,g.y,s=80,c='#F251D3',marker='D',edgecolors='white',zorder=8);ax.annotate('PM',(g.x,g.y),xytext=(7,7),textcoords='offset points',color='white',weight='bold',bbox=dict(facecolor='#14334C',alpha=.75,pad=2))
        s=stats[mode];ax.set_title(names[mode]+f'\n外部光缆 {s["exterior_cable_m"]:.2f} m · 管道 {s["exterior_civil_unique_m"]:.2f} m',fontsize=12,pad=12)
        ax.set_xlim(bounds[:2]);ax.set_ylim(bounds[2:]);ax.set_aspect('equal');ax.set_xticks([]);ax.set_yticks([])
    fig.suptitle('EJA02-MRJ02：完整人工与从IMB生成的两套研究候选\n固定1处PM，47栋、804户；青色为外部光缆，橙色为人工原图楼内图面线段',fontsize=16,y=.98)
    fig.text(.5,.025,'底图沿用原模板Google混合影像来源，仅作参照，影像时相未核实。新方案楼内长度未知，完整楼内服务条件待确认。',ha='center',fontsize=10)
    fig.tight_layout(rect=[0,.05,1,.91]);fig.savefig(ROOT/'EJA02_人工_成本_纯长度_线路对比.png',bbox_inches='tight');plt.close(fig)
    headers=['指标',*[names[m] for m in packages]]
    table='<table><thead><tr>'+''.join('<th>'+html.escape(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in r)+'</tr>' for r in rows)+'</tbody></table>'
    links=' · '.join(f'<a href="final/{m}/QGIS/EJA02-MRJ02_{"成本候选" if m=="COST" else "纯长度候选"}.qgz">{names[m]} QGIS</a>' for m in ['COST','LENGTH'])
    text='''<!doctype html><meta charset="utf-8"><title>EJA02-MRJ02设计对比</title><style>body{font:16px "Microsoft YaHei",sans-serif;max-width:1420px;margin:30px auto;line-height:1.7}table{border-collapse:collapse;width:100%}td,th{border:1px solid #bfcfda;padding:8px;text-align:right}td:first-child,th:first-child{text-align:left}th{background:#e9f2f8}.notice{padding:18px;background:#fff0d8}img{width:100%}h1,h2{color:#154467}</style>'''
    text+='<h1>EJA02-MRJ02：从IMB生成成本与纯长度候选</h1><p>47栋、804户；原图仅有一个PM SITE，没有NRO坐标。本轮以固定PM作为供给边界，不虚构NRO点和上联。仅使用IMB需求、固定PM及公开道路生成路由；未将人工光缆、管道和PBO点位作为求解初解。</p>'
    text+='<p class="notice">研究候选，尚非施工方案。47个新PBO的整栋立管服务范围未获现场确认。人工原图637.54米楼内图面光缆完整保留统计；新方案室内长度未知，不把它解释成零米实测，不用缺少室内线段宣称同功能降本。</p>'
    text+='<h2>线路对比</h2><img src="EJA02_人工_成本_纯长度_线路对比.png">'
    text+='<h2>完整指标</h2>'+table
    text+='<p>外部同边界概算：剔除两方楼内CABLE和INF长度计价，保留各方全部设备费用。完整记录概算仍按全部现有图面线段核算，两者分开报告。设备及楼层实际服务范围仍需核对。</p>'
    for m in ['COST','LENGTH']:
        s=stats[m];text+=f'<p>{names[m]}相对人工外部口径：费用变化{s["common_exterior_cost_change_percent"]:+.2f}%，外部光缆变化{s["exterior_cable_change_percent"]:+.2f}%。候选仅为本轮有限搜索中相应目标的较优解，不保证胜过人工。</p>'
    text+='<h2>价格与范围</h2><p>同一研究价格卡：管道340 MAD/m，井6000 MAD、楼栋技术点150 MAD，12口PBO290 MAD、24口PBO580 MAD，BPE按144芯模块650 MAD扩展，统一加10%预留。本图PBO总端口1116，研究柜型按2048口双单元计160000 MAD，人工与算法一致，尚无确切产品及当地报价承诺。</p>'
    text+='<p>原始ZNRO区域NB_PRISES=4406保留；本PM范围需求804，二者含义分开。公开OSM仅6个建筑轮廓，缺失区域不作为施工许可证明；外部简化限制在道路走廊和显式私人接入候选内。底图仅展示，未用于路线生成。</p>'
    text+='<h2>核验与缺项</h2><p>两套均通过模型需求守恒、容量7.1/7.2、有向拓扑、六口、光缆端点、承载覆盖、全线ZPM范围和独立复核；不代表全部官方校验或现场条件通过。</p>'
    text+=f'<p>必填NULL：成本{q["COST"]["mandatory_missing_count"]}项，长度{q["LENGTH"]["mandatory_missing_count"]}项。未知产品、地址或安装条件不通过虚构填满。</p>'
    text+='<h2>文件入口</h2><p>'+links+'</p><p><a href="人工_成本_纯长度_指标对比.csv">指标CSV</a> · <a href="指标与边界说明.json">指标及边界JSON</a> · <a href="independent-review/review.md">独立核验记录</a></p>'
    (ROOT/'EJA02_设计与人工对比.html').write_text(text,encoding='utf-8')
    assert all(sha(Path(p))==v for p,v in result['input_sha256'].items())
    print(json.dumps({'status':'REPORT_GENERATED','exterior_common_costs':{m:s['common_exterior_cost_with_10percent'] for m,s in stats.items()},'full_record_costs':{m:s['full_record_cost_with_10percent'] for m,s in stats.items()}},ensure_ascii=True))


if __name__=='__main__':main()
