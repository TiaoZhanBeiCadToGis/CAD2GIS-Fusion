"""Bounded per-template fixed-endpoint physical-carrier route study."""
from pathlib import Path
import sys,json,argparse,time,threading,os
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.source_route_shortcuts import SourceCarrierRouter

def run(repo,name,output):
    import geopandas as gpd
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from shapely.geometry import mapping
    from cad2gis.design.eight_layer_output import LAYERS
    from cad2gis.design.independent_runs import sha
    started=time.monotonic();timer=threading.Timer(120,lambda:os._exit(124));timer.daemon=True;timer.start()
    target=output/name;target.mkdir(parents=True,exist_ok=False)
    source=repo/'project/data/reference/golden'/name/'Shape'
    pins={str(p):sha(p) for p in source.iterdir() if p.suffix.lower() in {'.shp','.shx','.dbf','.prj','.cpg'}}
    layers={k:gpd.read_file(source/(k+'.shp')) for k in LAYERS}
    if any(f.crs!=layers['CABLE'].crs for f in layers.values()):raise ValueError('CRS_MISMATCH')
    source_layers=layers
    metric_crs=layers['CABLE'].estimate_utm_crs() if layers['CABLE'].crs.is_geographic else layers['CABLE'].crs
    layers={k:f.to_crs(metric_crs) for k,f in layers.items()}
    old=layers['CABLE'].copy();new=old.copy();router=SourceCarrierRouter(layers['INFRASTRUCTURE'].geometry);changes=[]
    for i,row in old.iterrows():
        g=row.geometry
        if g is None or g.is_empty or g.geom_type!='LineString':continue
        result=router.shorter(g)
        if result.equals_exact(g,0) or g.length-result.length<.01:continue
        assert result.coords[0]==g.coords[0] and result.coords[-1]==g.coords[-1]
        new.at[i,'geometry']=result
        # Source field values are retained as original evidence; geometry length
        # is recorded independently rather than overwriting a supplied length.
        changes.append(dict(native_row=int(i),code=str(row.get('CODE')),before_m=g.length,after_m=result.length,saved_m=g.length-result.length,old_geometry=mapping(g),new_geometry=mapping(result),approval='REVIEW_CANDIDATE_SOURCE_CARRIER_OCCUPANCY_AND_CAPACITY_NOT_REVERIFIED'))
        print(name,'IMPROVED',i,round(g.length-result.length,3),flush=True)
    metric_layers=layers
    layers={k:f.copy() for k,f in source_layers.items()}
    exported=new.to_crs(source_layers['CABLE'].crs)
    from shapely.geometry import LineString
    for change in changes:
        i=change['native_row'];xy=list(exported.at[i,'geometry'].coords);original=source_layers['CABLE'].at[i,'geometry'];xy[0]=original.coords[0];xy[-1]=original.coords[-1];layers['CABLE'].at[i,'geometry']=LineString(xy)
    gpkg=target/'candidate-eight-layers.gpkg'
    for k,frame in layers.items():frame.to_file(gpkg,layer=k,driver='GPKG',layer_options={'FID':'gpkg_rowid'})
    assert all(sha(Path(p))==h for p,h in pins.items())
    reopened={k:gpd.read_file(gpkg,layer=k) for k in LAYERS}
    assert all(len(layers[k])==len(reopened[k]) for k in LAYERS)
    assert all(a.equals_exact(b,0) for a,b in zip(layers['SITE'].geometry,reopened['SITE'].geometry))
    fig,axes=plt.subplots(1,2,figsize=(16,10),layout='constrained')
    for ax,frame,title in zip(axes,[old,new],['Source cable routes','Candidate: shortest available source carrier path']):
        metric_layers['INFRASTRUCTURE'].plot(ax=ax,color='#b6c1ca',linewidth=.6)
        frame.plot(ax=ax,color='#d43e9e',linewidth=1.1)
        metric_layers['SITE'].plot(ax=ax,color='#164c9d',markersize=36,zorder=8)
        for _,r in metric_layers['SITE'].iterrows():ax.annotate(str(r.get('CODE','SITE')),r.geometry.coords[0],fontsize=7)
        ax.set_title(title);ax.set_aspect('equal');ax.tick_params(labelsize=6)
    fig.suptitle(name+' | fixed SITE and cable endpoints | review candidate')
    fig.savefig(target/'routes-before-after.png',dpi=160);plt.close(fig)
    report=dict(template=name,status='CANDIDATE_OPTIMIZATION_PERFORMED',source_pins=pins,changed_cables=len(changes),source_cable_m=float(old.length.sum()),candidate_cable_m=float(new.length.sum()),saved_cable_m=float(old.length.sum()-new.length.sum()),source_SITE_and_all_cable_endpoints_fixed=True,all_eight_layers_reopened=True,source_files_unchanged=True,source_cable_attributes_preserved=True,candidate_attribute_reconciliation_pending=bool(changes),carrier_occupancy_capacity_and_permission_require_review=True,optimization_scope='Each cable independently, same endpoints, only explicit source infrastructure; no claim of joint optical/civil/cost optimum',elapsed_s=time.monotonic()-started,changes=changes)
    (target/'route-optimization.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k not in {'changes','source_pins'}},ensure_ascii=True),flush=True);timer.cancel()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--name',required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();run(a.repo,a.name,a.output)
