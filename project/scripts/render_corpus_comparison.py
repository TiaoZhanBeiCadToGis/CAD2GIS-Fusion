"""Measured same-coordinate CAD/GIS comparisons; source replay is labelled."""
from pathlib import Path
import argparse,hashlib,json,shutil,sys
PROJECT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(PROJECT))
import ezdxf,pyogrio
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from ezdxf.addons.drawing import Frontend,RenderContext,config
from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
from shapely.geometry import shape
from shapely.ops import unary_union
from cad2gis.delivery_workflow import save
from cad2gis.source_replay import file_hash


def reuse_identical_geometry(root, previous):
    """Reuse pixels only after original bytes, CAD facts, geometry and CRS checks."""
    if not (previous/'comparison/geometry-audit.json').exists():return False
    current=json.loads((root/'audit/source_evidence/source_index.json').read_text(encoding='utf8'))
    old=json.loads((previous/'audit/source_evidence/source_index.json').read_text(encoding='utf8'))
    if current['source_sha256']!=old['source_sha256']:return False
    # ODA can change DXF header timestamps without changing CAD facts. Compare
    # every historical occurrence field; newly added WCS evidence is additive.
    current_by_id={r['occurrence_id']:r for r in current['records']}
    if len(current_by_id)!=len(old['records']):return False
    for record in old['records']:
        now=current_by_id.get(record['occurrence_id'],{})
        if any(now.get(key)!=value for key,value in record.items()):return False
    facts_hash=hashlib.sha256(json.dumps(old['records'],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    def fingerprint(folder):
        gpkg=next((folder/'gpkg').glob('*.gpkg'));result={}
        for layer in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO'):
            frame=pyogrio.read_dataframe(gpkg,layer=layer)
            geometries=sorted(g.wkb_hex if g is not None else 'NULL' for g in frame.geometry)
            result[layer]=dict(count=len(frame),crs=str(frame.crs),wkb_sha256=hashlib.sha256('\n'.join(geometries).encode()).hexdigest())
        return result
    before,after=fingerprint(previous),fingerprint(root)
    if before!=after:return False
    folder=root/'comparison';folder.mkdir(exist_ok=True)
    expected=[f'{kind}-{view}.png' for kind in ('source','output','overlay') for view in ('full','detail')]
    if not all((previous/'comparison'/name).is_file() for name in expected):return False
    for name in expected:shutil.copy2(previous/'comparison'/name,folder/name)
    audit=json.loads((previous/'comparison/geometry-audit.json').read_text(encoding='utf8'))
    audit['unresolved']=current['unresolved'];save(folder/'geometry-audit.json',audit)
    save(folder/'render-reuse.json',dict(source_sha256=current['source_sha256'],parsed_dxf_sha256=file_hash(root/'audit/source_evidence/source.dxf'),
        previous_delivery=str(previous),matched_source_fact_count=len(old['records']),matched_source_facts_sha256=facts_hash,exact_geometry_and_crs_match=after,
        images={name:file_hash(folder/name) for name in expected},note='Only rendering is reused; current conversion and audit are independent.'))
    print(root.parent.name,'reused exact-geometry rendering',flush=True)
    return True


def render(root):
    source=root/'audit/source_evidence';index=json.loads((source/'source_index.json').read_text(encoding='utf8'))
    routes=[r for r in index['records'] if r['layout']=='Model' and not r['insert_chain'] and r['layer']=='通信线路长度统计' and r.get('geometry',{}).get('type')=='LineString']
    if not routes:raise ValueError('No source route layer; choose an evidenced region explicitly')
    source_lines=[shape(r['geometry']) for r in routes];union=unary_union(source_lines)
    x0,y0,x1,y1=union.bounds;width=x1-x0;height=y1-y0
    cx=(x0+x1)/2;cy=(y0+y1)/2;width=max(width*1.1,height*1.1*1.5);height=width/1.5
    extent=[cx-width/2,cy-height/2,cx+width/2,cy+height/2]
    detail=[cx-width*.13,cy-height*.13,cx+width*.13,cy+height*.13]
    folder=root/'comparison';folder.mkdir(exist_ok=True)
    doc=ezdxf.readfile(source/'source.dxf')
    fig=plt.figure(figsize=(15,10),dpi=120);ax=fig.add_axes([0,0,1,1])
    cfg=config.Configuration(background_policy=config.BackgroundPolicy.WHITE,color_policy=config.ColorPolicy.COLOR)
    # Render original entities intersecting the evidenced road-plan viewport.
    # Avoid spending minutes drawing far-away survey fragments and paper sheets
    # that will be clipped out of both comparison panels anyway.
    selected=set()
    for record in index['records']:
        if record['layout']!='Model' or record['insert_chain']:continue
        b=record.get('bounds')
        if record['type']=='INSERT' or (b and b[2]>=extent[0] and b[0]<=extent[2] and b[3]>=extent[1] and b[1]<=extent[3]):
            selected.add(record['handle'])
    frontend=Frontend(RenderContext(doc),MatplotlibBackend(ax),config=cfg)
    frontend.draw_layout(doc.modelspace(),finalize=True,filter_func=lambda entity:entity.dxf.handle in selected)
    fig.set_size_inches(15,10,forward=True)
    ax.set_position([0,0,1,1]);ax.set_axis_off();ax.set_aspect('equal',adjustable='box')
    for name,bounds in [('full',extent),('detail',detail)]:
        ax.set_xlim(bounds[0],bounds[2]);ax.set_ylim(bounds[1],bounds[3]);fig.savefig(folder/f'source-{name}.png',dpi=120,facecolor='white')
    plt.close(fig)
    gpkg=next((root/'gpkg').glob('*.gpkg'));geometries=[];counts={};source_handles=set()
    for name,_ in pyogrio.list_layers(gpkg):
        if name not in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO'):continue
        frame=pyogrio.read_dataframe(gpkg,layer=name);counts[name]=len(frame)
        for _,row in frame.iterrows():
            geom=row.geometry
            if geom is not None and not geom.is_empty:geometries.append((name,geom))
            for column in ('SOURCE_HANDLE','HANDLE'):
                value=row.get(column)
                if isinstance(value,str):source_handles.add(value)
    lines=[g for name,g in geometries if name=='INFRASTRUCTURE' and g.geom_type in ('LineString','MultiLineString')]
    delivered=unary_union(lines) if lines else None
    tolerance=max(width,1)*1e-8
    coverage=union.intersection(delivered.buffer(tolerance)).length/union.length if delivered is not None else 0
    precision=delivered.intersection(union.buffer(tolerance)).length/delivered.length if delivered is not None and delivered.length else 0
    save(folder/'geometry-audit.json',dict(source_sha256=index['source_sha256'],source_route_count=len(routes),
        source_route_layer='通信线路长度统计',source_union_length_cad_units=union.length,
        source_route_length_coverage=coverage,delivered_route_length_on_source=precision,tolerance_cad_units=tolerance,
        delivered_counts=counts,extent=extent,detail_extent=detail,source_crs=index.get('source_crs'),
        absolute_accuracy=None,note='Union length overlap in unchanged CAD coordinates, not business truth or surveyed accuracy. Source is ODA/ezdxf replay, with unresolved XREF/font limitations.',unresolved=index['unresolved']))
    for name,bounds in [('full',extent),('detail',detail)]:
        for overlay in (False,True):
            fig=plt.figure(figsize=(15,10),dpi=120);ax=fig.add_axes([0,0,1,1]);ax.set_axis_off();ax.set_aspect('equal')
            if overlay:ax.imshow(plt.imread(folder/f'source-{name}.png'),extent=[bounds[0],bounds[2],bounds[1],bounds[3]],alpha=.45)
            for layer,g in geometries:
                if g.geom_type in ('LineString','MultiLineString'):
                    segments=[list(p.coords) for p in g.geoms] if g.geom_type=='MultiLineString' else [list(g.coords)]
                    ax.add_collection(LineCollection(segments,colors='#b3421c' if layer=='INFRASTRUCTURE' else '#236bb2',linewidths=1.5))
                elif g.geom_type=='Point':ax.plot(g.x,g.y,'o',color='#56348b',markersize=3)
                elif g.geom_type=='Polygon':ax.plot(*g.exterior.xy,color='#73847d',linewidth=.7)
            ax.set_xlim(bounds[0],bounds[2]);ax.set_ylim(bounds[1],bounds[3]);fig.savefig(folder/f'{"overlay" if overlay else "output"}-{name}.png',dpi=120,facecolor='white');plt.close(fig)
    print(root.parent.name,'geometry coverage',coverage,'on-source',precision,flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('deliveries',type=Path,nargs='+');p.add_argument('--reuse-phase');a=p.parse_args()
    for root in a.deliveries:
        root=root.resolve()
        previous=root.parents[2]/a.reuse_phase/root.parent.name/'delivery' if a.reuse_phase else None
        if previous is None or not reuse_identical_geometry(root,previous):render(root)
