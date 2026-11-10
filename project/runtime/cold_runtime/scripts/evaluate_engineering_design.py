"""Post-freeze engineering correction: actual outdoor paths and unmeasured indoor links."""
import argparse
from collections import Counter,defaultdict
from pathlib import Path
import shutil
import sys
import time
import json
import hashlib

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha,check_freeze,verify_generated_run
from scripts.evaluate_independent_design import _manual_price,write_reference_frame,cable_geometry


def evaluate(run,old_run,old_maps,manual,sources,output):
    import geopandas as gpd
    from pyproj import Transformer
    from shapely.geometry import shape
    from shapely.ops import transform
    started=time.monotonic();run=Path(run);output=Path(output)
    frozen=check_freeze(run)
    # Gate must complete before any manual or earlier design is opened.
    verification=verify_generated_run(run,read(run/'input.json'))
    dump(run/'independent-verification.json',verification)
    if 'surface' not in verification:raise ValueError('SURFACE_RUN_REQUIRED')
    output.mkdir(parents=True,exist_ok=False)
    old_run=Path(old_run);old_maps=Path(old_maps);manual=Path(manual);sources=Path(sources)
    old_freeze=check_freeze(old_run)
    old_result=read(old_run/'result.json');old_input=read(old_run/'input.json')
    catalog=read(run/'catalog.json');result=read(run/'result.json');value=read(run/'input.json');prices=read(run/'prices.json')
    if value['premises']!=old_input['premises'] or read(old_run/'prices.json')!=prices:
        raise ValueError('OLD_NEW_FACTS_OR_PRICE_MISMATCH')
    crs=catalog['metric_crs'];gp=output/'actual_routes.gpkg'
    frames={name:gpd.read_file(manual/(name+'.shp')).to_crs(crs) for name in ['IMB','SITE','BOITE','CABLE','PTECH','INFRASTRUCTURE']}
    manual_budget=_manual_price(frames,prices)
    manual_pins={str(f):sha(f) for name in frames for f in manual.glob(name+'.*') if f.is_file()}
    def write(rows,name):
        if len(rows):
            frame=rows if isinstance(rows,gpd.GeoDataFrame) else gpd.GeoDataFrame(rows,geometry='geometry',crs=crs)
            write_reference_frame(frame,gp,name)
    for name,frame in frames.items():write(frame,'manual_'+name)
    for name in ['all_IMB','root','pbo','bpe','shared_civil','complete_cables']:
        write(gpd.read_file(old_maps/'actual_routes.gpkg',layer='new_'+name).to_crs(crs),'old_'+name)
    tf=Transformer.from_crs(value['crs'],crs,always_xy=True)
    geo=lambda g:transform(tf.transform,shape(g))
    for role in ['roads','buildings']:
        write([dict(id=r['id'],geometry=geo(r['geometry'])) for r in value['context'] if r['role']==role],'context_'+role)
    write([dict(id=r['id'],code=r['code'],units=r['units'],status=result['outcomes'][r['id']]['status'],
        survey_facts=json.dumps(r['properties'],ensure_ascii=False),geometry=geo(r['geometry'])) for r in value['premises']],'new_all_IMB')
    write([dict(id=r['id'],code=r['code'],authority=r['authority'],geometry=geo(r['geometry'])) for r in value['known_sites']],'new_root')
    meta=catalog['access_evidence']['__surface__']
    write([dict(id=str(i),evidence='PUBLIC_SOURCE_OR_IMAGE_INTERPRETATION_UNCONFIRMED',geometry=shape(g)) for i,g in enumerate(meta['roofs'])],'surface_roofs')
    write([dict(width_confirmed=False,permission_confirmed=False,geometry=shape(meta['pavement']))],'assumed_road_surface')
    write([dict(id=r['id'],kind=r['kind'],source_digest=r['source_digest'],confirmed=False,geometry=geo(r['geometry'])) for r in value['surfaces']],'source_surfaces')
    p=catalog['problem'];s=result['solution'];budget=verification['budget']
    points={k:shape(g) for k,g in catalog['points'].items()};gs={k:shape(g) for k,g in catalog['geometries'].items()}
    cs={c['carrier_id']:c for c in p['carriers']};arcs={a['arc_id']:a for a in p['arcs']}
    cable_counts=Counter(k for a in s['cables'] for k in arcs[a]['carriers'])
    capacity_specs={x['spec_id']:x['capacity'] for x in p['cable_specs']}
    core_proxies=Counter()
    for a,sp in s['cables'].items():
        for k in arcs[a]['carriers']:core_proxies[k]+=capacity_specs[sp]
    def civil(k):
        c=cs[k]
        return dict(carrier_id=k,kind=c['surface_kind'],from_node=c['from_node'],to_node=c['to_node'],
            length_m=c['length_m'],permission_confirmed=False,unpriced_item=c.get('unpriced_item'),
            research_penalty=c.get('research_penalty',0.),cable_count=cable_counts[k],
            cable_core_proxy=core_proxies[k],duct_fill_confirmed=False,geometry=gs[k])
    write([civil(k) for k in budget['selected_carriers']],'new_shared_civil')
    write([civil(k) for k in cs],'all_candidate_corridors')
    write([dict(arc_id=k,source=arcs[k]['from_node'],target=arcs[k]['to_node'],specification=sp,
        load=budget['cable_loads'][k],length_m=arcs[k]['length_m'],geometry=cable_geometry(p,points,gs,arcs[k]))
        for k,sp in s['cables'].items() if arcs[k].get('kind')!='INDOOR_PASS_THROUGH'],'new_complete_cables')
    write([dict(id=k,specification=sp,geometry=points[k]) for k,sp in s['devices'].items()],'new_bpe')
    allocations=defaultdict(dict);loads=Counter()
    for atom,f in s['assignments'].items():
        d=p['demands'][atom];allocations[f][d['level']]=allocations[f].get(d['level'],0)+d['units'];loads[f]+=d['units']
    boxes=[]
    for f,sp in s['pbos'].items():
        row=p['facilities'][f];spec=next(v for v in row['specs'] if v['spec_id']==sp)
        boxes.append(dict(facility=f,building=row['building'],capacity=spec['capacity'],reserve=spec['reserve'],
            units=loads[f],floor_low=row['floor_low'],floor_high=row['floor_high'],
            installation='LOGICAL_FLOOR_WINDOW_NOT_MEASURED',geometry=points[row['node']]))
    write(boxes,'new_pbo')
    dump(output/'indoor-connections.json',dict(geometry_measured=False,length_priced=False,
        boxes=[{k:v for k,v in b.items() if k!='geometry'}|dict(allocations=allocations[b['facility']]) for b in boxes],
        selected_links=verification['engineering_quote']['unpriced_work']['indoor_links']))
    from cad2gis.design.engineering_quote import engineering_quote
    old_quote=engineering_quote(read(old_run/'catalog.json')['problem'],old_result['solution'])
    quote=verification['engineering_quote'];dump(output/'engineering-quote.json',quote)
    write([(dict(r)|dict(roles=json.dumps(r['roles']),geometry=points[r['node']] if r['node'] is not None else gs[r['carrier_id']].interpolate(r['fraction'],normalized=True))) for r in quote['unpriced_work']['access_candidates']],'new_access_review')
    new=dict(coverage_buildings=verification['coverage_buildings'],all_units=verification['all_units'],
        pbo_count=len(s['pbos']),bpe_count=len(s['devices']),budget=budget,**verification['surface'])
    old=dict(coverage_buildings=len(old_input['premises']),all_units=old_input['total_units'],
        pbo_count=len(old_result['solution']['pbos']),bpe_count=len(old_result['solution']['devices']),
        budget=old_result['check']['budget'],known_subtotal=old_result['check']['budget']['total_cost'])
    reference=dict(budget=manual_budget['budget'],pbo_count=int((frames['BOITE']['TYPE']=='PBO').sum()),
        bpe_count=int((frames['BOITE']['TYPE']=='BPE').sum()),all_buildings=len(frames['IMB']),
        all_units=int(frames['IMB']['NB_LOC_TOT'].sum()),known_subtotal=manual_budget['budget']['total_cost'])
    new['known_subtotal']=quote['known_priced_subset']
    old['known_subtotal']=old_quote['known_priced_subset']
    reference['known_subtotal']=reference['budget']['total_cost']-reference['budget']['chamber_cost']
    comparison=dict(currency='MAD_HT',manual=reference,old=old,new=new,independent_verification=verification,
        read_references_after_verification=True,freeze_digest=frozen['freeze_digest'],old_freeze_digest=old_freeze['freeze_digest'],
        same_demands_and_unit_prices=True,same_surface_constraints=False,direct_savings_claim_allowed=False,
        pending=result['pending'],additional_unpriced_items=new['unpriced_items'],
        engineering_quote=quote,old_engineering_quote=old_quote,
        known_subtotal_scope='PRICED_SUBSET_EXCLUDES_ALL_ACCESS_ALLOWANCES_AND_CROSSING_RISK; NOT_COMPLETE_QUOTE',
        manual_access_reference=reference['budget']['chamber_cost'],
        image_date='UNCONFIRMED',source_attribution='Esri World Imagery / Maxar / Earthstar Geographics / GIS User Community',
        source_detail='One residential envelope refined using independent imagery; other OSM footprints unchanged and unconfirmed',
        common_carrier_civil_m=sum(cs[k]['length_m'] for k,n in cable_counts.items() if n>=2),
        maximum_cables_on_one_carrier=max(cable_counts.values(),default=0),
        duct_fill_and_physical_diameter_confirmed=False,
        source_pins=dict(manual=manual_pins,old_gpkg=sha(old_maps/'actual_routes.gpkg')),
        generated_without_manual_or_history_input=True,construction_grade=False)
    dump(output/'comparison.json',comparison)
    image=sources/'world-imagery-z18.jpg';meta_image=read(sources/'imagery-z18-acquisition.json')
    if sha(image)!=meta_image['sha256']:raise ValueError('IMAGE_CHANGED')
    shutil.copy2(image,output/'source_imagery.jpg');dump(output/'imagery-source.json',meta_image)
    e=meta_image['extent3857'];w,h=meta_image['size']
    vrt=f'''<VRTDataset rasterXSize="{w}" rasterYSize="{h}"><SRS>EPSG:3857</SRS><GeoTransform>{e[0]}, {(e[2]-e[0])/w}, 0, {e[3]}, 0, {-((e[3]-e[1])/h)}</GeoTransform>'''
    for band,color in [(1,'Red'),(2,'Green'),(3,'Blue')]:
        vrt+=f'<VRTRasterBand dataType="Byte" band="{band}"><ColorInterp>{color}</ColorInterp><SimpleSource><SourceFilename relativeToVRT="1">source_imagery.jpg</SourceFilename><SourceBand>{band}</SourceBand><SrcRect xOff="0" yOff="0" xSize="{w}" ySize="{h}"/><DstRect xOff="0" yOff="0" xSize="{w}" ySize="{h}"/></SimpleSource></VRTRasterBand>'
    (output/'source_imagery.vrt').write_text(vrt+'</VRTDataset>',encoding='utf8')
    for path,digest in manual_pins.items():
        if sha(path)!=digest:raise ValueError('MANUAL_CHANGED')
    if check_freeze(run)!=frozen or check_freeze(old_run)!=old_freeze:raise ValueError('FROZEN_RUN_CHANGED')
    render(output)
    dump(output/'export-timing.json',dict(total_s=time.monotonic()-started))
    return comparison


def render(output):
    import geopandas as gpd
    import matplotlib;matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from shapely.ops import unary_union,transform
    from pyproj import Transformer
    from PIL import Image
    output=Path(output);gp=output/'actual_routes.gpkg';c=read(output/'comparison.json')
    plt.rcParams['font.sans-serif']=['Microsoft YaHei','SimHei','DejaVu Sans']
    names=['manual_CABLE','manual_BOITE','manual_SITE','context_buildings','context_roads','surface_roofs','assumed_road_surface']
    names += [f'{case}_{suffix}' for case in ['new','old'] for suffix in ['all_IMB','root','pbo','bpe','shared_civil','complete_cables']]
    layers={name:gpd.read_file(gp,layer=name) for name in names};imb=layers['new_all_IMB']
    bounds=unary_union(list(layers['manual_CABLE'].geometry)+list(layers['new_shared_civil'].geometry)).bounds
    colors={'FREE_GROUND':'#168575','BUILDING_ENTRY':'#2680b6','ROAD_CROSSING':'#cb2860','BUILDING_PASSAGE':'#e78821','ROOT_BOUNDARY_APPROACH':'#a25a30'}
    def draw(ax,case,detail=False):
        layers['surface_roofs' if case=='new' else 'context_buildings'].plot(ax=ax,color='#e6e9ed',edgecolor='#c9d0d7',linewidth=.45)
        if case=='new':layers['assumed_road_surface'].plot(ax=ax,color='#dce3e8',alpha=.65,linewidth=0)
        else:layers['context_roads'].plot(ax=ax,color='#cfd5dc',linewidth=.45)
        if case=='manual':
            layers['manual_CABLE'].plot(ax=ax,color='#168575',linewidth=1.3)
            boxes=layers['manual_BOITE'];boxes[boxes.TYPE=='PBO'].plot(ax=ax,color='#285b91',markersize=10)
            boxes[boxes.TYPE=='BPE'].plot(ax=ax,color='#e9a12e',marker='^',markersize=24)
            layers['manual_SITE'].plot(ax=ax,color='#b42b52',marker='*',markersize=90)
        else:
            if case=='new':
                for kind,color in colors.items():
                    rows=layers['new_shared_civil'];rows=rows[rows.kind==kind]
                    if len(rows):rows.plot(ax=ax,color=color,linewidth=2.5 if kind in {'ROAD_CROSSING','BUILDING_PASSAGE'} else 1.5,
                        linestyle='--' if kind=='BUILDING_PASSAGE' else '-',zorder=4)
            else:layers['old_shared_civil'].plot(ax=ax,color='#168575',linewidth=1.7)
            layers[case+'_pbo'].plot(ax=ax,color='#285b91',markersize=10,zorder=7)
            layers[case+'_bpe'].plot(ax=ax,color='#e9a12e',marker='^',markersize=24,zorder=8)
            layers[case+'_root'].plot(ax=ax,color='#b42b52',marker='*',markersize=90,zorder=8)
        imb.plot(ax=ax,facecolor='none',edgecolor='#223c40',marker='s',markersize=38,linewidth=.8,zorder=10)
        if detail:
            for r in imb.itertuples():ax.annotate(r.code[-4:],(r.geometry.x,r.geometry.y),xytext=(3,4),textcoords='offset points',fontsize=6,color='#394c53',zorder=12)
        ax.set_aspect('equal');ax.axis('off')
    legend=[Line2D([],[],marker='s',mfc='none',mec='#223c40',ls='none',label='51 个 IMB / 1018 需求'),
        Line2D([],[],color='#168575',label='共享地面承载'),Line2D([],[],color='#2680b6',label='专用入户候选'),
        Line2D([],[],color='#cb2860',lw=2,label='显式穿路（待核 / 未完整计价）'),
        Line2D([],[],color='#e78821',ls='--',label='建筑出入口候选（待核）'),
        Line2D([],[],marker='^',color='#e9a12e',ls='none',label='光学 BPE'),
        Line2D([],[],marker='o',color='#285b91',ls='none',label='PBO（同楼多盒叠加）')]
    for detail,b in [(False,bounds),(True,unary_union(list(imb.geometry)).bounds)]:
        x0,y0,x1,y1=b;dx=max(12,(x1-x0)*.07);dy=max(12,(y1-y0)*.12)
        fig,axes=plt.subplots(1,3,figsize=(20,8))
        for ax,case,title in zip(axes,['manual','old','new'],['人工完整图：独立对照','G29：楼内盒均为室外馈线末端','G31：楼内串接 / 有根光学候选']):
            draw(ax,case,detail);d=c[case]
            extra=f" · 穿路 {d['road_crossings']} / 建筑通道 {d['building_passages']}" if case=='new' else ''
            ax.set_title(f"{title}\n已计价部分（剔除接入井预估） {d['known_subtotal']/10000:.2f} 万 MAD HT\n{d['pbo_count']} PBO / {d['bpe_count']} BPE{extra}",fontsize=10)
            ax.set_xlim(x0-dx,x1+dx);ax.set_ylim(y0-dy,y1+dy)
            ax.plot([x0,x0+100],[y0-dy*.5,y0-dy*.5],color='#486170',lw=2);ax.text(x0+50,y0-dy*.4,'100m',ha='center',fontsize=8)
        fig.suptitle('PLAN · 光学模型修正后的实际连线'+('：住宅区放大' if detail else '：全图'),fontsize=17)
        fig.legend(handles=legend,loc='lower center',ncol=4,bbox_to_anchor=(.5,.06),frameon=False,fontsize=9)
        fig.text(.5,.015,'全部 IMB 保留。仅左侧住宅粗轮廓补入独立影像判读内院；其余原 OSM 轮廓保留，未虚构精度。\n道路宽度 / 路侧带为研究假设；穿路恢复、建筑通道、许可、楼内长度等未完整计价。PM/PON及产品、楼内和施工条件未匹配，不能直接宣称工程降本。',ha='center',fontsize=9,color='#586970')
        fig.subplots_adjust(left=.015,right=.985,bottom=.22,top=.81,wspace=.04)
        fig.savefig(output/('PLAN_人工_旧智能_修正版_'+('住宅放大' if detail else '全图')+'.png'),dpi=180,facecolor='white');plt.close(fig)
    # Independent imagery overlay shows whether the real route is in a court,
    # on a roadside band, or crosses a building/road under a pending hypothesis.
    meta=read(output/'imagery-source.json');e=meta['extent3857'];tf=Transformer.from_crs(imb.crs,3857,always_xy=True)
    fig,ax=plt.subplots(figsize=(16,10));ax.imshow(Image.open(output/'source_imagery.jpg'),extent=[e[0],e[2],e[1],e[3]],alpha=.9)
    civil=layers['new_shared_civil'].to_crs(3857)
    for kind,color in colors.items():
        rows=civil[civil.kind==kind]
        if len(rows):rows.plot(ax=ax,color=color,linewidth=3. if kind in {'ROAD_CROSSING','BUILDING_PASSAGE'} else 2.,linestyle='--' if kind=='BUILDING_PASSAGE' else '-',zorder=3)
    pts=imb.to_crs(3857);pts.plot(ax=ax,facecolor='#fff5a7',edgecolor='#161616',markersize=24,zorder=7)
    for r in pts.itertuples():ax.annotate(r.code[-4:],(r.geometry.x,r.geometry.y),xytext=(4,3),textcoords='offset points',fontsize=7,color='white',bbox=dict(facecolor='#111111',alpha=.5,edgecolor='none',pad=.5),zorder=10)
    layers['new_bpe'].to_crs(3857).plot(ax=ax,color='#ffd047',edgecolor='#242424',marker='^',markersize=35,zorder=8)
    layers['new_root'].to_crs(3857).plot(ax=ax,color='#ff507b',edgecolor='white',marker='*',markersize=180,zorder=9)
    bb=civil.total_bounds;ax.set_xlim(bb[0]-30,bb[2]+30);ax.set_ylim(bb[1]-30,bb[3]+30);ax.axis('off')
    ax.set_title('PLAN 修正版：实际候选承载 + 全量 IMB · 公开影像核对\n粉色＝穿路待核；橙虚线＝建筑通道待核；蓝色＝专用入户；绿色＝共享地面承载',fontsize=14)
    fig.text(.5,.025,'影像：Esri World Imagery / Maxar / Earthstar Geographics / GIS User Community；影像拍摄日期未确认。\n轮廓及地面高度为影像判读候选，设备、入口与施工条件仍需设计人员审核。',ha='center',fontsize=9)
    fig.subplots_adjust(left=.02,right=.98,bottom=.09,top=.9);fig.savefig(output/'PLAN_修正版_影像实际连线.png',dpi=190);plt.close(fig)
    render_reference_imagery(output)
    render_shared_usage(output)
    render_optical_comparison(output)


def render_shared_usage(output):
    import geopandas as gpd
    import matplotlib;matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from PIL import Image
    output=Path(output);meta=read(output/'imagery-source.json');e=meta['extent3857']
    rows=gpd.read_file(output/'actual_routes.gpkg',layer='new_shared_civil').to_crs(3857)
    pts=gpd.read_file(output/'actual_routes.gpkg',layer='new_all_IMB').to_crs(3857)
    plt.rcParams['font.sans-serif']=['Microsoft YaHei','SimHei','DejaVu Sans']
    fig,ax=plt.subplots(figsize=(16,10));ax.imshow(Image.open(output/'source_imagery.jpg'),extent=[e[0],e[2],e[1],e[3]])
    for r in rows.itertuples():
        x,y=r.geometry.xy;ax.plot(x,y,color='#ffe52d' if r.cable_count>=2 else '#42dcde',lw=1.2+min(5,r.cable_count*.22),zorder=3)
    chosen=[]
    for r in rows.sort_values(['cable_count','length_m'],ascending=False).itertuples():
        if r.cable_count<2 or r.length_m<4:continue
        point=r.geometry.interpolate(.5,normalized=True)
        if any(point.distance(v)<45 for v in chosen):continue
        chosen.append(point);ax.annotate(f'{r.cable_count}条光缆共用承载',(point.x,point.y),xytext=(4,5),textcoords='offset points',fontsize=8,
            color='#111111',bbox=dict(facecolor='#fffbd3',alpha=.9,edgecolor='none',pad=2),zorder=8)
        if len(chosen)>=10:break
    pts.plot(ax=ax,color='white',edgecolor='#162a30',markersize=16,zorder=9)
    b=rows.total_bounds;ax.set_xlim(b[0]-25,b[2]+25);ax.set_ylim(b[1]-25,b[3]+25);ax.axis('off')
    ax.set_title('PLAN：同一承载上的光缆共享情况\n黄色粗线＝多条光缆共用；青色细线＝一条光缆；白点＝全部 IMB',fontsize=15)
    fig.text(.5,.04,'共享土建按选中的承载计一次，各条光缆材料按实际长度计；共管仍需核实管径、占用率、敷设和接头条件。\nEsri World Imagery / Maxar / Earthstar Geographics / GIS User Community；影像日期待核。',ha='center',fontsize=9)
    fig.subplots_adjust(left=.02,right=.98,top=.9,bottom=.1);fig.savefig(output/'PLAN_共用承载光缆数.png',dpi=180);plt.close(fig)


def render_revision_delta(output,previous):
    import geopandas as gpd
    import matplotlib;matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from PIL import Image
    output=Path(output);previous=Path(previous);new=read(output/'comparison.json');old=read(previous/'comparison.json')
    if new['independent_verification']['status']!='PASS':raise ValueError('LATEST_VERIFICATION_REQUIRED_BEFORE_REFERENCE')
    rows=[gpd.read_file(p/'actual_routes.gpkg',layer='new_shared_civil').to_crs(3857) for p in [previous,output]]
    pts=gpd.read_file(output/'actual_routes.gpkg',layer='new_all_IMB').to_crs(3857)
    m=read(output/'imagery-source.json');e=m['extent3857'];im=Image.open(output/'source_imagery.jpg')
    plt.rcParams['font.sans-serif']=['Microsoft YaHei','SimHei','DejaVu Sans']
    fig,axes=plt.subplots(1,2,figsize=(22,10));b=pts.total_bounds
    for ax,frame,c,title in zip(axes,rows,[old,new],['用户指出问题的中间候选','增加直行/自适应穿路与共享土建后的候选']):
        ax.imshow(im,extent=[e[0],e[2],e[1],e[3]]);frame.plot(ax=ax,color='#11dfbd',linewidth=2)
        cross=frame[frame.kind=='ROAD_CROSSING']
        if len(cross):cross.plot(ax=ax,color='#ee2b70',linewidth=3)
        pts.plot(ax=ax,facecolor='#fff7ad',edgecolor='#151515',markersize=14,zorder=8)
        d=c['new'];ax.set_title(f"{title}\n共享承载{d['budget']['civil_m']:.1f}m / 穿路{d['road_crossings']}处 / 已知小计{d['known_subtotal']/10000:.2f}万MAD HT",fontsize=13)
        ax.set_xlim(b[0]-25,b[2]+25);ax.set_ylim(b[1]-25,b[3]+25);ax.set_aspect('equal');ax.axis('off')
    fig.suptitle('PLAN：整图重新生成后的实际承载对照（保留全部51栋/1018需求）',fontsize=17)
    fig.text(.5,.05,'新方案增加可见直行、候选入口和自适应穿路；共享费用进入联合路径评价。额外穿路惩罚参数不同，真实施工费用仍有未计价项。\n不复制人工走线；共管尺寸/许可、楼内长度/产品出缆仍待核。公开影像：Esri World Imagery / Maxar / Earthstar / GIS User Community。',ha='center',fontsize=10)
    fig.subplots_adjust(left=.01,right=.99,top=.86,bottom=.14,wspace=.025);fig.savefig(output/'PLAN_中间候选与共享优化_同底图.png',dpi=180);plt.close(fig)


def render_reference_imagery(output):
    """Manual, old and revised actual geometry on the identical imagery/grid."""
    import geopandas as gpd
    import matplotlib;matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from PIL import Image
    output=Path(output);gp=output/'actual_routes.gpkg';meta=read(output/'imagery-source.json');e=meta['extent3857']
    plt.rcParams['font.sans-serif']=['Microsoft YaHei','SimHei','DejaVu Sans']
    im=Image.open(output/'source_imagery.jpg')
    imb=gpd.read_file(gp,layer='new_all_IMB').to_crs(3857)
    manual=gpd.read_file(gp,layer='manual_CABLE').to_crs(3857)
    data={case:gpd.read_file(gp,layer=case+'_shared_civil').to_crs(3857) for case in ['old','new']}
    sites=gpd.read_file(gp,layer='manual_SITE').to_crs(3857)
    for suffix,bounds in [('住宅',imb.total_bounds),('全图',manual.total_bounds)]:
        fig,axes=plt.subplots(1,3,figsize=(24,9))
        for ax,case,title in zip(axes,['manual','old','new'],['人工原始光缆：独立对照','G29 智能承载','G31：有根承载与楼内串接候选']):
            ax.imshow(im,extent=[e[0],e[2],e[1],e[3]])
            if case=='manual':
                manual.plot(ax=ax,color='#f3c320',linewidth=1.8,zorder=5)
                sites.plot(ax=ax,marker='*',color='#ed3b71',edgecolor='white',markersize=100,zorder=8)
            else:data[case].plot(ax=ax,color='#16e1c0',linewidth=1.8,zorder=5)
            imb.plot(ax=ax,facecolor='#fff7ad',edgecolor='#151515',markersize=13,zorder=9)
            if suffix=='住宅':
                for r in imb.itertuples():ax.annotate(r.code[-4:],(r.geometry.x,r.geometry.y),xytext=(2,2),textcoords='offset points',fontsize=5.5,color='white',bbox=dict(facecolor='#111111',alpha=.55,edgecolor='none',pad=.25),zorder=10)
            ax.set_xlim(bounds[0]-20,bounds[2]+20);ax.set_ylim(bounds[1]-25,bounds[3]+25);ax.set_aspect('equal');ax.axis('off');ax.set_title(title,fontsize=13)
        fig.suptitle('PLAN：人工与智能方案在同一公开影像、同一范围下的实际线路 · '+suffix,fontsize=18)
        fig.text(.5,.045,'人工面板保留原始光缆，不能据线条认定新挖管道；智能面板显示候选承载。黄色点为同一批51个IMB。\n影像：Esri World Imagery / Maxar / Earthstar Geographics / GIS User Community，拍摄日期待核；人工线路仅在生成后对照。',ha='center',fontsize=10)
        fig.subplots_adjust(left=.01,right=.99,bottom=.13,top=.86,wspace=.025)
        fig.savefig(output/('PLAN_同底图_人工_旧智能_修正版_'+suffix+'.png'),dpi=180,facecolor='white');plt.close(fig)


def render_optical_comparison(output):
    import geopandas as gpd
    import matplotlib;matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from PIL import Image
    from shapely.geometry import LineString
    output=Path(output);gp=output/'actual_routes.gpkg';c=read(output/'comparison.json')
    meta=read(output/'imagery-source.json');e=meta['extent3857'];im=Image.open(output/'source_imagery.jpg')
    imb=gpd.read_file(gp,layer='new_all_IMB').to_crs(3857);bb=imb.total_bounds
    plt.rcParams['font.sans-serif']=['Microsoft YaHei','SimHei','DejaVu Sans']
    fig,axes=plt.subplots(1,3,figsize=(25,10))
    for ax,case,title in zip(axes,['manual','old','new'],['人工：原始光缆独立参照','G29：室外馈线＋各盒独立接入','G31：室外馈线＋楼内逻辑串接']):
        ax.imshow(im,extent=[e[0],e[2],e[1],e[3]],alpha=.8)
        rows=gpd.read_file(gp,layer='manual_CABLE' if case=='manual' else case+'_complete_cables').to_crs(3857)
        # Offset solely for legibility; measured lengths remain original geometry.
        for i,r in enumerate(rows.itertuples()):
            line=r.geometry
            if line.geom_type!='LineString' or line.length==0:continue
            if case!='manual':
                off=line.offset_curve(((i%7)-3)*.45)
                if not off.is_empty:line=off
            x,y=line.xy if line.geom_type=='LineString' else ([],[])
            ax.plot(x,y,lw=.65,color=plt.cm.tab20(i%20),alpha=.82,zorder=5)
        if case!='manual':
            gpd.read_file(gp,layer=case+'_bpe').to_crs(3857).plot(ax=ax,marker='^',color='#ffbb26',edgecolor='#333333',markersize=34,zorder=8)
        imb.plot(ax=ax,color='#fff4a3',edgecolor='#111111',markersize=19,zorder=9)
        for r in imb.itertuples():ax.annotate(r.code[-4:],(r.geometry.x,r.geometry.y),xytext=(2,3),textcoords='offset points',fontsize=5.5,color='white',bbox=dict(facecolor='#111111',alpha=.55,edgecolor='none',pad=.3),zorder=10)
        d=c[case];ax.set_title(f"{title}\n{d['pbo_count']} PBO / {d['bpe_count']} BPE；已计价部分 {d['known_subtotal']/10000:.2f} 万 MAD HT",fontsize=12)
        ax.set_xlim(bb[0]-25,bb[2]+25);ax.set_ylim(bb[1]-25,bb[3]+25);ax.set_aspect('equal');ax.axis('off')
    fig.suptitle('PLAN · 51 栋 / 1018 需求：人工、旧智能与新模型的实际光缆对照',fontsize=18)
    fig.text(.5,.055,'彩线为室外光缆：为区分共用承载的多缆，仅显示横向偏移，长度按原坐标计算；同楼多盒位置叠加。楼内串接未测长，另表列出。\n所有接入井预估及穿路风险惩罚单列；PM/PON、设备产品和施工条件仍待核，金额不能作为完整报价或直接降本结论。\nEsri World Imagery / Maxar / Earthstar Geographics / GIS User Community；影像日期待核。',ha='center',fontsize=10)
    fig.subplots_adjust(left=.01,right=.99,bottom=.16,top=.85,wspace=.025)
    fig.savefig(output/'PLAN_人工_G29_G31_实际光缆对照.png',dpi=180);plt.close(fig)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ['run','old-run','old-maps','manual','sources','output']:p.add_argument('--'+key,type=Path,required=True)
    a=p.parse_args();r=evaluate(a.run,a.old_run,a.old_maps,a.manual,a.sources,a.output)
    print({k:r[k]['known_subtotal'] for k in ['manual','old','new']},flush=True)
