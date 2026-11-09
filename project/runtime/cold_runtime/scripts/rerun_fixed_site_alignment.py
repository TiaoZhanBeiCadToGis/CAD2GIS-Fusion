"""Replay local alignment improvement on fixed, accepted manual-SITE incumbents."""
from pathlib import Path
from copy import deepcopy
import sys,json,threading,os,time,argparse
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump

def run(repo,mode,output):
    from cad2gis.design.construction_alignment import refine_bundle,catalog_from_record
    from cad2gis.design.eight_layer_output import _line_geometry,validate_package,_new_code
    from shapely.geometry import shape,mapping
    from shapely.ops import transform
    from pyproj import Transformer
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    started=time.monotonic();timer=threading.Timer(120,lambda:os._exit(124));timer.daemon=True;timer.start()
    g47=repo/'project/data/output/local_confidential/plugin_demo_analysis/g47_permitted_pm_sites_20261031';selection=read(g47/'final-selection.json')[mode];case=Path(selection['case']);target=output/('Plan-'+mode);target.mkdir(parents=True,exist_ok=False)
    models=[{n:read(case/f'pm-{j}'/(n+'.json')) for n in ['input','rules','prices','catalog','result']} for j in [1,2]]
    bundle=dict(static_catalog=read(case/'static-catalog.json'),cases={mode:models},transport=read(case/'transport.json'),anchors=[{'node':r['node']} for r in read(case/'sites.json')],parent_freeze=read(case.parent/'freeze.json'))
    def progress(r):
        print(r['phase'],r.get('accepted',''),flush=True)
        with (target/'progress.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(r)+'\n')
    answer=refine_bundle(bundle,progress)
    dump(target/'refinement.json',{k:v for k,v in answer.items() if k not in {'static_catalog','cases','transport'}})
    dump(target/'static-catalog.json',answer['static_catalog']);dump(target/'transport.json',answer['transport'])
    for j,m in enumerate(answer['cases'][mode],1):
        d=target/f'pm-{j}';d.mkdir()
        for n,v in m.items():dump(d/(n+'.json'),v)
    # Preserve all original business identities/fields while changing route
    # geometry, measured length and physical associations as one transaction.
    pack=read(g47/(mode+'-records')/'design-records.json');before=deepcopy(pack);base=catalog_from_record(answer['static_catalog']);tf=Transformer.from_crs(base.metric_crs,pack['crs'],always_xy=True);geo=lambda g:mapping(transform(tf.transform,g))
    old_codes={r['model_id']:r['code'] for r in pack['relationships']['model_codes'] if r['layer']=='INFRASTRUCTURE'}
    used=answer['after'][mode]['selected_carriers'];codes={k:old_codes.get(k,_new_code('INF','G51',k)) for k in used};cs={r['carrier_id']:r for r in base.problem['carriers']}
    infs={r['properties']['CODE']:r for r in pack['layers']['INFRASTRUCTURE']};newinfs=[]
    for k in used:
        if k in old_codes:row=deepcopy(infs[old_codes[k]])
        else:
            parent=next(r for r in answer['accepted'] if r['new_key']==k)['parents'][0];row=deepcopy(infs[old_codes[parent]]);row['properties'].update(CODE=codes[k],NOM=codes[k],COMMENT='G51_FREE_GROUND_BYPASS;REVIEW_DRAFT')
        row['geometry']=geo(base.geometries[k]);row['properties']['LONGUEUR']=cs[k]['length_m'];newinfs.append(row)
    pack['layers']['INFRASTRUCTURE']=newinfs
    bymodel={r['model_id']:r['code'] for r in pack['relationships']['model_codes'] if r['layer']=='CABLE'};cables={r['properties']['CODE']:r for r in pack['layers']['CABLE']};rels=[];paths=deepcopy(pack['association_expectations']['cable_paths'])
    def cable(model,geom,keys):
        code=bymodel[model];row=cables[code];row['geometry']=geo(geom);row['properties']['LONGUEUR']=geom.length;row['properties']['CODE_INFRA']=codes[keys[0]] if len(keys)==1 else None;paths[code]=[codes[k] for k in keys]
        for i,k in enumerate(keys):rels.append(dict(cable_code=code,infrastructure_code=codes[k],order=i,model_carrier_kind=cs[k].get('surface_kind'),proposed_mode='SOUTERRAIN',installation_confirmed=False))
    for j,m in enumerate(answer['cases'][mode],1):
        cat=catalog_from_record(m['catalog']);arcs={a['arc_id']:a for a in cat.problem['arcs']}
        for key in m['result']['solution']['cables']:
            a=arcs[key]
            if a.get('kind')=='INDOOR_PASS_THROUGH':continue
            original=a.get('alignment_parent_arc',key)
            # Existing arcs may already have an older parent. New aligned arcs
            # refer directly to the current accepted incumbent ID.
            if key in bymodel:original=key
            cable(original,_line_geometry(cat.problem,cat.points,cat.geometries,a),a['carriers'])
    for i,s in enumerate(answer['transport']['segments']):cable('transport:'+str(i),_line_geometry(base.problem,base.points,base.geometries,s),s['carriers'])
    pack['relationships']['cable_infrastructure']=rels;pack['association_expectations']['cable_paths']=paths
    pack['relationships']['model_codes']=[r for r in pack['relationships']['model_codes'] if r['layer']!='INFRASTRUCTURE']+[dict(layer='INFRASTRUCTURE',model_id=k,code=v,identity_basis='G51_FIXED_SITE_ALIGNMENT') for k,v in codes.items()]
    pack['quality']=validate_package(pack);assert before['layers']['SITE']==pack['layers']['SITE'];dump(target/'design-records.json',pack)
    dump(target/'verification.json',dict(status='PASS',algorithm_oracles=[m['result']['check']['status'] for m in answer['cases'][mode]],manual_SITE_exactly_preserved=True,cold_generation=False,parent_case=str(case),before=answer['before'][mode],after=answer['after'][mode],accepted_chains=len(answer['accepted']),elapsed_s=time.monotonic()-started,field_evidence_refresh_required=True))
    fig,axes=plt.subplots(1,2,figsize=(15,9),layout='constrained')
    import geopandas as gpd
    for ax,p,title in zip(axes,[before,pack],['Before','After free-ground bypass']):
        for layer,color,width in [('INFRASTRUCTURE','#b7c1cb',.7),('CABLE','#d739a0',1.3)]:
            geoms=[shape(r['geometry']) for r in p['layers'][layer] if r.get('geometry')];gpd.GeoSeries(geoms,crs=p['crs']).to_crs(base.metric_crs).plot(ax=ax,color=color,linewidth=width)
        ax.set_title(mode+' '+title);ax.set_aspect('equal')
    fig.savefig(target/'routes-before-after.png',dpi=160);plt.close(fig)
    # Critical NRO local view from exact metric evidence.
    root=base.points['root'];fig,ax=plt.subplots(figsize=(9,7),layout='constrained')
    for g in base.access_evidence['__surface__']['roofs']:gpd.GeoSeries([shape(g)]).plot(ax=ax,color='#d9dde2',edgecolor='#84909b')
    oldbase=catalog_from_record(bundle['static_catalog']);oldtransport=next(s for s in bundle['transport']['segments'] if s['from_node']=='root');newtransport=next(s for s in answer['transport']['segments'] if s['from_node']=='root')
    for cat,s,col,label in [(oldbase,oldtransport,'#df40b6','Before'),(base,newtransport,'#009f85','After')]:
        g=_line_geometry(cat.problem,cat.points,cat.geometries,s);ax.plot(*g.xy,color=col,label=label,linewidth=3)
    ax.scatter([root.x],[root.y],color='#124b8f',s=60,zorder=10);ax.annotate('NRO (fixed)',(root.x,root.y));ax.set_xlim(root.x-10,root.x+60);ax.set_ylim(root.y-55,root.y+20);ax.set_aspect('equal');ax.legend();fig.savefig(target/'nro-entry-before-after.png',dpi=180);plt.close(fig);timer.cancel();print('DONE',mode,answer['before'][mode]['cable_m'],answer['after'][mode]['cable_m'],flush=True)
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--mode',choices=['COST','LENGTH'],required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();run(a.repo,a.mode,a.output)
