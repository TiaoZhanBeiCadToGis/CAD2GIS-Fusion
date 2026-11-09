"""Actual survey/manual GIS lines plus separate nongeographic indoor diagrams."""
import argparse,json
from pathlib import Path
import geopandas as gpd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib import font_manager
font_manager.fontManager.addfont('C:/Windows/Fonts/msyh.ttc')
plt.rcParams.update({'font.family':'Microsoft YaHei','axes.unicode_minus':False,'font.size':9})


def read(p):return json.loads(p.read_text('utf8'))


def draw(folder,old_title=None):
    s=read(folder/'comparison.json');gp=folder/'actual_routes.gpkg';layers={n:gpd.read_file(gp,layer=n) for n in gpd.list_layers(gp).name}
    box='#245d93';green='#187f6a';orange='#de9227';pink='#bb2351'
    outline=layers['new_all_IMB'].total_bounds;allbounds=layers['manual_CABLE'].total_bounds
    civil=layers['new_shared_civil'].total_bounds
    full=[min(outline[0],allbounds[0],civil[0]),min(outline[1],allbounds[1],civil[1]),max(outline[2],allbounds[2],civil[2]),max(outline[3],allbounds[3],civil[3])]
    def limits(bounds):
        x0,y0,x1,y1=bounds;dx=max(x1-x0,20);dy=max(y1-y0,20)
        return [x0-dx*.06,x1+dx*.06,y0-dy*.06,y1+dy*.06]
    for zoom,title in [(False,'全图'),(True,'住宅区放大')]:
        fig,axs=plt.subplots(1,3,figsize=(17,7.6));lim=limits(outline if zoom else full)
        for ax,label in zip(axs,['manual','old','new']):
            layers['context_buildings'].plot(ax=ax,facecolor='#edf0f3',edgecolor='#d2dae0',linewidth=.35,zorder=0)
            layers['context_roads'].plot(ax=ax,color='#d5dce2',linewidth=.5,zorder=1)
            if label=='manual':
                layers['manual_CABLE'].plot(ax=ax,color=green,linewidth=.9,zorder=2)
                devices=layers['manual_BOITE'];devices[devices.TYPE=='PBO'].plot(ax=ax,color=box,markersize=8,zorder=4)
                devices[devices.TYPE=='BPE'].plot(ax=ax,color=orange,marker='^',markersize=17,zorder=5)
                layers['manual_SITE'].plot(ax=ax,color=pink,marker='*',markersize=75,zorder=6)
                imb=layers['manual_IMB'];complete=imb.audit_status.isin(['EXPLICIT_CABLE_PATH','BUILDING_PBO_PATH']);ref=imb.audit_status.isin(['BOX_REFERENCE_ONLY_PENDING_DROP','BOX_REFERENCE_PATH']);missing=imb.audit_status.isin(['UNROUTED_PENDING','SOURCE_RELATION_UNRESOLVED'])
                for mask,c,marker in [(complete,green,'s'),(ref,orange,'s'),(missing,pink,'x')]:
                    if mask.any():imb[mask].plot(ax=ax,facecolor='none' if marker=='s' else c,edgecolor=c,color=c if marker=='x' else None,marker=marker,markersize=28,linewidth=1.,zorder=10)
                price=s['manual_original_priced_subtotal_not_directly_comparable']/10000
                ma=read(folder/'manual_coverage_audit.json');count=ma.get('building_service_path_buildings',ma['explicit_cable_path_buildings'])
                ax.set_title(f'原人工设计（原图保留）\n原图部分估价 {price:.2f} 万 MAD HT *\n楼栋接入关系 {count}/{ma["total_buildings"]}（含楼内PBO）',fontsize=10,pad=12)
            else:
                layers[label+'_shared_civil'].plot(ax=ax,color=green,linewidth=2.2,zorder=2)
                layers[label+'_complete_cables'].plot(ax=ax,color='#457dc1',linewidth=.65,zorder=3)
                layers[label+'_pbo'].plot(ax=ax,color=box,markersize=8,zorder=4)
                layers[label+'_bpe'].plot(ax=ax,color=orange,marker='^',markersize=17,zorder=5)
                layers['survey_root'].plot(ax=ax,color=pink,marker='*',markersize=75,zorder=6)
                imb=layers[label+'_all_IMB'];connected=imb.status=='ROUTED_CANDIDATE_INDOOR_PENDING'
                imb[connected].plot(ax=ax,facecolor='none',edgecolor=green,marker='s',markersize=29,linewidth=1.1,zorder=10)
                if (~connected).any():
                    imb[~connected].plot(ax=ax,color=pink,marker='x',markersize=40,linewidth=1.5,zorder=11)
                    for r in imb[~connected].itertuples():ax.annotate(str(r.code).split('-')[-1],(r.geometry.x,r.geometry.y),xytext=(4,3),textcoords='offset points',color=pink,fontsize=7)
                text=(old_title or '旧智能拓扑＋统一楼内条件') if label=='old' else '新联合优化＋楼层／竖井约束'
                b=s[label+'_budget'];ax.set_title(f'{text}\n{b["total_cost"]/10000:.2f} 万 MAD HT | {s[label+"_pbo"]} PBO\nIMB {s["coverage_buildings"]}/{s["all_buildings"]} | 需求 {s["units"]}/{s["all_units"]}',fontsize=10,pad=12)
            ax.set_xlim(lim[:2]);ax.set_ylim(lim[2:]);ax.set_aspect('equal');ax.axis('off')
            length=100 if lim[1]-lim[0]>400 else 50
            x=lim[0]+(lim[1]-lim[0])*.06;y=lim[2]+(lim[3]-lim[2])*.04
            ax.plot([x,x+length],[y,y],color='#486170',lw=2);ax.text(x+length/2,y+(lim[3]-lim[2])*.012,f'{length} m',ha='center',fontsize=8)
        legend=[Line2D([],[],marker='s',mfc='none',mec=green,color='none',label='原图楼栋接入关系／智能接入候选'),Line2D([],[],marker='s',mfc='none',mec=orange,color='none',label='原图服务盒可达，楼栋关系待核'),Line2D([],[],marker='x',color=pink,ls='none',label='原图关联待核／智能未完整接入'),Line2D([],[],marker='o',color=box,ls='none',label='PBO（同址盒叠加，数量见标题）'),Line2D([],[],marker='^',color=orange,ls='none',label='光学 BPE'),Line2D([],[],color=green,label='承载路线'),Line2D([],[],color='#457dc1',label='光缆')]
        fig.legend(handles=legend,loc='lower center',ncol=4,bbox_to_anchor=(.5,.065),frameon=False,fontsize=8)
        fig.suptitle(f'{folder.name} · 人工／旧智能／新联合实际连线 · {title}',fontsize=16,y=.99)
        fig.text(.5,.014,'楼栋接入不要求CABLE端点直接写IMB编码；通过原图PBO关系核验，不代表逐户端口／容量全部合格。\n同条件智能对比：12口PBO、预留≥2、最多两连续楼层组、研究竖井64；楼内长度／安装待核。* 人工口径不同，不直接计算降本率。',ha='center',fontsize=8,color='#56636c')
        fig.subplots_adjust(left=.015,right=.985,top=.87,bottom=.20,wspace=.035)
        fig.savefig(folder/(f'{folder.name}_三方实际连线'+('_住宅区放大' if zoom else '')+'.png'),dpi=210,facecolor='white');plt.close(fig)
    # Most-demand building, old/new floor allocations shown independently of XY map.
    p=read(folder/'problem.json');b=max(p['indoor']['buildings'],key=lambda b:sum(g['units'] for g in p['indoor']['buildings'][b]['groups'].values()));building=p['indoor']['buildings'][b]
    fig,axs=plt.subplots(1,2,figsize=(12,6));groups=building['groups'];top=max(g['index'] for g in groups.values())
    for ax,label in zip(axs,['old','new']):
        net=read(folder/(label+'_indoor_network.json'));rows=[r for r in net['boxes'] if r['building']==b]
        for level in range(1,top+1):
            units=sum(g['units'] for g in groups.values() if g['index']==level)
            ax.axhline(level,color='#e0e5e9',lw=1);ax.text(.05,level+.07,f'楼层组{level}：{units} 户',fontsize=9)
        ax.scatter([.8],[0],marker='*',s=90,color=pink);ax.text(.9,-.13,'ENTRY 建筑入口',fontsize=9)
        for i,row in enumerate(rows):
            y=(row['floor_low']+row['floor_high'])/2;x=1.6+(i%2)*.6
            ax.plot([.8,x],[0,y],color=green,lw=1.1);ax.scatter([x],[y],color=box,s=75,zorder=5)
            ax.text(x+.1,y,f'PBO {i+1}\n{row["units"]}+{row["reserve"]} / {row["capacity"]}',fontsize=8,va='center')
            for k,units in row['allocations'].items():
                level=groups[k]['index'];ax.plot([x,3.3],[y,level],color='#ad5b97',lw=1);ax.text(3.4,level-.08,f'{units} 户',fontsize=8)
        ax.set_title(('旧智能（同条件补齐）' if label=='old' else '新联合（受约束选盒）')+f'：{len(rows)} 盒')
        ax.set_xlim(0,4.1);ax.set_ylim(-.4,top+.65);ax.axis('off')
    fig.suptitle(f'{folder.name} · {building["code"]} 楼内逻辑候选（不是实测施工位置）',fontsize=13)
    fig.text(.5,.02,'楼层组户数为研究均分；源资料只说明竖向通路存在，数量／坐标／容量仍待确认。\n连线表达分配及负荷，不代表实测长度；每盒最多服务两个连续楼层组，保留原最低预留。',ha='center',fontsize=9)
    fig.subplots_adjust(bottom=.16,top=.85,wspace=.06);fig.savefig(folder/(folder.name+'_楼层竖井与PBO分配.png'),dpi=180,facecolor='white');plt.close(fig)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('output',type=Path);a=ap.parse_args()
    for n in ['EJA02','PLAN','HCA02','HCA03']:
        if (a.output/n/'comparison.json').exists():draw(a.output/n)
