"""Measured route maps from model geometry, with a locally cached basemap."""
from pathlib import Path
from collections import Counter
import sys,argparse,json
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump


def setup(root):
    import matplotlib;matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from PIL import Image
    from pyproj import Transformer
    plt.rcParams['font.sans-serif']=['Microsoft YaHei','DejaVu Sans'];plt.rcParams['axes.unicode_minus']=False
    evidence=root.parent/'g29_plan_corridor_revision_20261026/sources';background=Image.open(evidence/'world-imagery-z18.jpg');extent=read(evidence/'imagery-z18-acquisition.json')['extent3857'];tf=Transformer.from_crs(32629,3857,always_xy=True)
    def pixel(g):
        xy=list(g.coords);x,y=tf.transform([p[0] for p in xy],[p[1] for p in xy]);return [(v-extent[0])*1536/(extent[2]-extent[0]) for v in x],[(extent[3]-v)*1024/(extent[3]-extent[1]) for v in y]
    return plt,background,pixel


def selected(run,bound):
    from shapely.geometry import shape
    base=read(run/'static-catalog.json');geoms={n:shape(g) for n,g in base['geometries'].items()};usage=Counter()
    for s in read(run/'transport.json')['segments']:usage.update(s['carriers'])
    for j in (1,2):
        d=run/('downstream-'+str(bound))/('pm-'+str(j));c=read(d/'catalog.json');r=read(d/'result.json');aa={a['arc_id']:a for a in c['problem']['arcs']}
        for a in r['solution']['cables']:usage.update(set(aa[a]['carriers']))
    return base,geoms,usage


def corridor(root):
    plt,bg,pixel=setup(root);old=root.parent/'g45_construction_alignment_20261031/PLAN-aligned-01';new=root/'corridor-fixed-sites-02';audit=read(old.parent/'nearby-carrier-audit-20261031/shared-status.json')
    fig,axs=plt.subplots(1,2,figsize=(12,5.1));measures=[]
    for ax,run,title in zip(axs,[old,new],['原方案：两条相邻线分别计土建','修复公共交点后：使用同一条载体']):
        base,geoms,usage=selected(run,6);ax.imshow(bg);ax.set(xlim=(991,1096),ylim=(680,610));ax.axis('off');ax.set_title(title,fontsize=13,pad=9)
        for key,count in usage.items():
            x,y=pixel(geoms[key]);ax.plot(x,y,color='#1de1e8' if count>=2 else '#ffcf54',linewidth=2.5,solid_capstyle='round')
        bkeys=[k for k in usage if any(k.startswith(b) for b in audit['B_carriers'])];akeys=[k for k in usage if k.startswith(audit['A_carrier'])]
        measures.append(dict(run=run.name,b_selected_length_m=sum(geoms[k].length for k in bkeys),a_selected_length_m=sum(geoms[k].length for k in akeys),a_parts=[dict(carrier=k,cables=usage[k],length_m=geoms[k].length) for k in akeys]))
    fig.suptitle('你截图位置的共沟修复｜青色：至少两条光缆使用同一物理载体',fontsize=15,y=.99)
    fig.text(.5,.025,'右图原右侧约 4.63 米的独立载体已不再选用；这里仍是施工建议，管径与穿缆填充率尚未核验。',ha='center',fontsize=11)
    fig.subplots_adjust(left=.02,right=.98,top=.90,bottom=.11,wspace=.035);fig.savefig(root/'截图位置_共沟修复前后.png',dpi=180);plt.close(fig)
    dump(root/'screenshot-sharing-verification.json',dict(status='SELECTED_PHYSICAL_CARRIER_RECOMPUTED',measures=measures,old_B_carriers_selected_after=False if not measures[1]['b_selected_length_m'] else True,optical_splice_added=False,duct_fill_verified=False))


def study(root,selection):
    from shapely.geometry import shape
    from scripts.evaluate_independent_design import cable_geometry
    plt,bg,pixel=setup(root);selected_cases=read(selection);fig,axs=plt.subplots(1,2,figsize=(17,4.8));palette=['#59def5','#ffd15c','#a6ee76','#d4a3ff'];permitted=(root/'prepared-01/site-registry.json').is_file()
    for ax,mode in zip(axs,['COST','LENGTH']):
        entry=selected_cases[mode];case=Path(entry['case']);base=read(case/'static-catalog.json');summary=read(case/'summary.json');sites=read(case/'sites.json');points={n:shape(g) for n,g in base['points'].items()};geoms={n:shape(g) for n,g in base['geometries'].items()};ax.imshow(bg);cloud=[]
        for j,site in enumerate(sites,1):
            d=case/('pm-'+str(j));c=read(d/'catalog.json');r=read(d/'result.json');p=c['problem'];aa={a['arc_id']:a for a in p['arcs']}
            for key in r['solution']['cables']:
                if aa[key].get('kind')=='INDOOR_PASS_THROUGH':continue
                line=cable_geometry(p,points,geoms,aa[key]);x,y=pixel(line);ax.plot(x,y,color=palette[j-1],linewidth=1.25,alpha=.95);cloud.extend(zip(x,y))
            x,y=pixel(points[site['node']]);ax.scatter(x,y,marker='D',s=55,c=palette[j-1],edgecolors='white',linewidth=1.2,zorder=8);ax.annotate('PM'+str(j)+' · '+str(site['load'])+'户',(x[0],y[0]),xytext=(6,-12),textcoords='offset points',color='white',fontsize=9,bbox=dict(facecolor='#172638',alpha=.82,pad=2,edgecolor='none'))
        for s in read(case/'transport.json')['segments']:
            line=cable_geometry(base['problem'],points,geoms,s);x,y=pixel(line);ax.plot(x,y,color='#ff65db',linewidth=2.2);cloud.extend(zip(x,y))
        x,y=pixel(points[base['problem']['root']]);ax.scatter(x,y,s=45,c='#ff65db',edgecolors='white',zorder=9);ax.annotate('NRO',(x[0],y[0]),xytext=(5,4),textcoords='offset points',color='white',fontsize=10)
        ax.set_title(('成本候选' if mode=='COST' else '纯长度候选')+'：'+str(summary['k'])+(' 个已确认 PM' if permitted else ' 个自动 PM')+'\n光缆 '+format(summary['cable_m']/1000,'.2f')+' km · 土建 '+format(summary['civil_m']/1000,'.2f')+' km',fontsize=13)
        ax.set(xlim=(min(x for x,y in cloud)-30,max(x for x,y in cloud)+30),ylim=(max(y for x,y in cloud)+25,min(y for x,y in cloud)-25));ax.axis('off')
    fig.suptitle(('PM 数量和位置由人工确定；系统优化分配与线路' if permitted else 'PM 数量、位置及楼栋分配均由算法生成')+'｜粉色为 NRO—PM 上联',fontsize=15)
    fig.text(.5,.015,('场地可用性由用户确认；柜体费用、容量与光功率预算为比赛研究参数。' if permitted else '比赛研究候选；PM 价格、容量与光功率预算为明示假设。源数据未包含人工 PM 位置。')+'底图：Esri / Maxar 等。',ha='center',fontsize=10)
    fig.tight_layout(rect=(0,.04,1,.94));fig.savefig(root/('已确认SITE_成本与纯长度线路.png' if permitted else '自动PM_成本与纯长度线路.png'),dpi=160);plt.close(fig)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--selection',type=Path);a=p.parse_args()
    if (a.root/'corridor-fixed-sites-02').is_dir():corridor(a.root)
    if a.selection:study(a.root,a.selection)
