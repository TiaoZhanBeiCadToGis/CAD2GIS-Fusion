"""Actual full-area wiring with a labelled inset for the four restored IMBs."""
import argparse,sys
from pathlib import Path
import geopandas as gpd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from scripts.render_indoor_comparison import draw
from scripts.research_global_facility_civil import read


def render(folder):
    draw(folder,old_title='旧智能自动补齐4栋（全量保底）')
    gp=folder/'actual_routes.gpkg';frames={n:gpd.read_file(gp,layer=n) for n in ['new_all_IMB','new_shared_civil','new_complete_cables','new_pbo','new_bpe','survey_root','context_roads','context_buildings']}
    meta=read(folder/'corridors.json');s=read(folder/'comparison.json');check=read(folder/'full_access_verification.json');restored=frames['new_all_IMB'][frames['new_all_IMB'].uuid.isin(meta['new_building_map'])]
    assert len(restored)==4 and len(frames['new_all_IMB'])==105 and set(frames['new_all_IMB'].status)=={'ROUTED_CANDIDATE_INDOOR_PENDING'}
    added=frames['new_shared_civil'][frames['new_shared_civil'].carrier_id.str.startswith('access:')]
    fig,axs=plt.subplots(1,2,figsize=(14,8.5));bounds=frames['new_shared_civil'].total_bounds;center=restored.geometry.union_all().centroid
    for ax,zoom in zip(axs,[False,True]):
        frames['context_buildings'].plot(ax=ax,color='#edf0f3',edgecolor='#cbd4dc',linewidth=.5,zorder=0)
        frames['context_roads'].plot(ax=ax,color='#c5d2dc',linewidth=.65,zorder=1)
        frames['new_shared_civil'].plot(ax=ax,color='#16816b',linewidth=1.9 if zoom else 1.4,zorder=2)
        frames['new_complete_cables'].plot(ax=ax,color='#316eaf',linewidth=.65,zorder=3)
        added.plot(ax=ax,color='#ba3785',linewidth=2.6,zorder=4)
        frames['new_pbo'].plot(ax=ax,color='#1b5e91',markersize=11 if zoom else 6,zorder=5)
        frames['new_bpe'].plot(ax=ax,color='#d99a2b',marker='^',markersize=23 if zoom else 11,zorder=6)
        frames['new_all_IMB'].plot(ax=ax,facecolor='none',edgecolor='#0e6d55',marker='s',markersize=30 if zoom else 17,linewidth=1.,zorder=7)
        frames['survey_root'].plot(ax=ax,color='#bd244b',marker='*',markersize=100 if zoom else 65,zorder=8)
        restored.plot(ax=ax,facecolor='none',edgecolor='#ba3785',marker='o',markersize=105 if zoom else 55,linewidth=1.5,zorder=9)
        for row in restored.itertuples():
            suffix=row.code[-4:];extra='新增2 PBO' if suffix=='0097' else '归属待核' if suffix=='0051' else '恢复接入候选'
            label=f'{suffix}：8/8\n{extra}' if zoom else suffix
            offsets={'0037':(8,10),'0038':(8,-19),'0051':(-82,-15),'0097':(8,-15)};ax.annotate(label,(row.geometry.x,row.geometry.y),xytext=offsets[suffix],textcoords='offset points',fontsize=9 if zoom else 7,color='#a52874',weight='bold',bbox=dict(boxstyle='round,pad=.2',fc='white',ec='none',alpha=.82),zorder=15)
        if zoom:ax.set_xlim(center.x-85,center.x+85);ax.set_ylim(center.y-80,center.y+80)
        else:
            dx=bounds[2]-bounds[0];dy=bounds[3]-bounds[1];ax.set_xlim(bounds[0]-.06*dx,bounds[2]+.06*dx);ax.set_ylim(bounds[1]-.06*dy,bounds[3]+.06*dy)
        ax.set_aspect('equal');ax.axis('off');x0,x1=ax.get_xlim();y0,y1=ax.get_ylim();length=50 if zoom else 100;x=x0+.06*(x1-x0);y=y0+.03*(y1-y0)
        ax.plot([x,x+length],[y,y],color='#4e6573',lw=2);ax.text(x+length/2,y+.015*(y1-y0),f'{length} m',ha='center',fontsize=8)
        ax.set_title('全量105栋实际连线候选' if not zoom else '新增接入范围放大：共享支路与绕障／沿墙候选',fontsize=12,pad=13)
    fig.suptitle(f'HCA03 全量接入候选：105/105 栋 · 776/776 需求单位\n{ s["new_total"]/10000:.2f} 万 MAD HT | {s["new_bpe"]} BPE | {s["new_pbo"]} PBO',fontsize=15,y=.98)
    fig.legend(handles=[Line2D([],[],color='#16816b',lw=2,label='共用承载路线'),Line2D([],[],color='#316eaf',label='实际光缆候选'),Line2D([],[],color='#ba3785',lw=2,label='本轮新增绕障／沿墙／共享支路'),Line2D([],[],marker='s',mfc='none',mec='#0e6d55',color='none',label='全部 IMB 接入候选'),Line2D([],[],marker='^',color='#d99a2b',ls='none',label='光学 BPE'),Line2D([],[],marker='o',color='#1b5e91',ls='none',label='PBO（同址盒叠加）')],loc='lower center',ncol=3,bbox_to_anchor=(.5,.065),fontsize=9,frameon=False)
    fig.text(.5,.012,f'新增选中承载 {check["new_selected_civil_m"]:.2f} m，其中 {check["new_shared_civil_m"]:.2f} m 由多个建筑共用。\n0051：2m内唯一邻近建筑归属仍待核；入口、沿墙安装及权属未确认。楼内位置／长度未实测，图示为候选而非施工认证。',ha='center',fontsize=9,color='#52636c')
    fig.subplots_adjust(left=.02,right=.98,top=.85,bottom=.20,wspace=.05);fig.savefig(folder/'HCA03_105栋全量实际连线与新增接入放大.png',dpi=200,facecolor='white');plt.close(fig)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);a=ap.parse_args();render(a.folder)
