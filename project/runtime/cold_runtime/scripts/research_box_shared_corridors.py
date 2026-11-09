"""Survey-only single PBO boxes, shared access and bounded joint neighborhoods."""
import argparse,json,math,sys,time
from pathlib import Path
from collections import defaultdict,Counter
import geopandas as gpd
from shapely.geometry import Point,LineString,shape,mapping
from shapely.ops import transform as transform_shape,unary_union
WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from scripts.research_global_facility_civil import read,dump,sha
from cad2gis.design.echo.projection import EchoProjection
from cad2gis.design.echo.network import metric_transform
from cad2gis.design.echo.facility_optical import check_facility,solve_facility,improve_facility
from cad2gis.design.box_shared import single_box_catalog,repack_boxes,restrict_catalog
from cad2gis.design.box_corridors import expand_corridors


def construct(source):
    p=read(source/'problem.json');old=read(source/'old-solution.json');prior=read(source/'solution.json')
    routing_source=next(Path(k) for k in read(source/'source_hashes.json') if k.endswith('routing-catalog-projection.json'))
    routing=EchoProjection.model_validate(read(routing_source))
    # Use the existing metric CRS from the native source layer, not a country default.
    crs=str(gpd.read_file(source/'actual_routes.gpkg',layer='survey_root').crs)
    tf=metric_transform(routing.source_crs,crs)
    pts={n:transform_shape(tf.transform,shape(v.to_record())) for n,v in routing.points.items()}
    geoms={c['carrier_id']:transform_shape(tf.transform,shape(routing.routes[c['carrier_id']].geometry.to_record())) for c in p['carriers']}
    roads=list(gpd.read_file(source/'actual_routes.gpkg',layer='context_roads').geometry)
    buildings=list(gpd.read_file(source/'actual_routes.gpkg',layer='context_buildings').geometry)
    rate=sum(c['fixed_cost'] for c in p['carriers'])/sum(c['length_m'] for c in p['carriers'])
    expanded,pts,geoms,meta=expand_corridors(p,pts,geoms,roads,buildings,civil_per_m=rate)
    return p,expanded,old,prior,pts,geoms,meta,crs


def route_geometry(p,points,geometries,start,keys):
    carriers={c['carrier_id']:c for c in p['carriers']};current=start;xy=[]
    for k in keys:
        c=carriers[k];coords=list(geometries[k].coords)
        if c['from_node']==current:current=c['to_node']
        elif c['to_node']==current:coords.reverse();current=c['from_node']
        else:raise ValueError('BOX_EXPORT_PATH')
        if xy and Point(xy[-1]).distance(Point(coords[0]))>1e-6:raise ValueError('BOX_EXPORT_PATH_GAP')
        xy.extend(coords if not xy else coords[1:])
    return LineString(xy) if len(xy)>1 else points[start]


def box_rows(p,s,points):
    rows=[];allocations=[];groups=defaultdict(list)
    for d,f in s['assignments'].items():groups[f].append(d)
    for f,k in s['pbos'].items():
        v=p['facilities'][f];spec=next(x for x in v['specs'] if x['spec_id']==k);vals=groups[f]
        if v['kind']=='LEGACY_BANK':
            reserves={b['box_id']:b['reserve'] for b in spec['box_layout']}
            required=max(spec['reserve'],sum(p['demands'][d]['reserve'] for d in vals));extra=max(0,required-sum(reserves.values()))
            for box in sorted(spec['box_layout'],key=lambda b:b['box_id']):
                take=min(extra,box['capacity']-sum(box['allocations'].values())-reserves[box['box_id']])
                reserves[box['box_id']]+=take;extra-=take
            if extra:raise ValueError('BOX_LEGACY_RESERVE_CAPACITY')
            for box in spec['box_layout']:
                rows.append(dict(facility=f,box_id=box['box_id'],building=v['source_group'],capacity=box['capacity'],reserve=reserves[box['box_id']],assigned=sum(box['allocations'].values()),placement=v['placement'],geometry=points[v['node']]))
            remaining={d:p['demands'][d]['units'] for d in vals}
            for box in spec['box_layout']:
                for level,units in sorted(box['allocations'].items()):
                    for d in sorted(vals):
                        if p['demands'][d]['level']!=level or not units:continue
                        take=min(units,remaining[d])
                        if take:
                            allocations.append(dict(atom=d,facility=f,box_id=box['box_id'],source_box=p['demands'][d]['source_box'],level=level,building=p['demands'][d]['building'],units=take))
                            units-=take;remaining[d]-=take
                    if units:raise ValueError('BOX_LEVEL_ALLOCATION')
            if any(remaining.values()):raise ValueError('BOX_ATOM_UNASSIGNED')
        else:
            buildings=sorted({p['demands'][d]['building'] for d in vals});reserve=max(spec['reserve'],sum(p['demands'][d]['reserve'] for d in vals))
            rows.append(dict(facility=f,box_id=f,building='|'.join(buildings),capacity=spec['capacity'],reserve=reserve,assigned=sum(p['demands'][d]['units'] for d in vals),placement=v['placement'],geometry=points[v['node']]))
            allocations.extend(dict(atom=d,facility=f,box_id=f,level=p['demands'][d]['level'],building=p['demands'][d]['building'],units=p['demands'][d]['units'],minimum_reserve=p['demands'][d]['reserve']) for d in vals)
    return rows,allocations


def run(name,root,output,seconds=4.,passes=1):
    started=time.monotonic();source=root/'g23_global_facility_civil_20261024/release'/name;dest=output/name;dest.mkdir(parents=True,exist_ok=False)
    pins={str(f):sha(f) for f in source.iterdir() if f.is_file()}
    base,expanded,old,prior,points,geometries,meta,crs=construct(source)
    dump(dest/'corridors.json',meta)
    # Geometry splitting must not alter the matched old bill of quantities.
    for s in [old,prior]:
        a=check_facility(base,s);b=check_facility(expanded,s)
        if b['status']!='PASS' or not math.isclose(a['budget']['total_cost'],b['budget']['total_cost'],abs_tol=.001):raise ValueError('CORRIDOR_BASELINE_DRIFT')
    print(name,'CORRIDORS',meta['accepted_links'],'ROOT',meta['root_degree_before'],meta['root_degree_after'],flush=True)
    # Improve BPE positions while the previous building-bank model is intact.
    move=improve_facility(expanded,prior,passes=1);dump(dest/'bank-coordinate.json',move)
    p,seeds=single_box_catalog(expanded,{'old':old,'prior':prior,'warm':move['solution']},box12_cost=290.,box24_cost=380.,max_service_m=60. if name in {'PLAN','HCA03'} else 35.)
    dump(dest/'problem.json',p);dump(dest/'old-solution.json',seeds['old']);dump(dest/'prior-solution.json',seeds['prior'])
    dump(dest/'physical_points.json',{k:mapping(v) for k,v in points.items()});dump(dest/'physical_geometry.json',{k:mapping(v) for k,v in geometries.items()})
    best=seeds['warm'];r=repack_boxes(p,best,passes=2);best=r['solution'];dump(dest/'initial-repack.json',r)
    print(name,'REPACK',r['budget']['total_cost'],'ACCEPTED',len(r['history']),'EVALUATED',r['evaluated'],flush=True)
    buildings=defaultdict(list)
    for d,v in p['demands'].items():buildings[v['building']].append(d)
    ordered=sorted(buildings,key=lambda b:(points[p['demands'][buildings[b][0]]['node']].x,points[p['demands'][buildings[b][0]]['node']].y,b))
    regions=[ordered[i:i+3] for i in range(0,len(ordered),3)];history=[]
    for sweep in range(passes):
        changes=0
        for i,region in enumerate(regions if sweep%2==0 else reversed(regions)):
            atoms={d for b in region for d in buildings[b]};center=unary_union([points[p['demands'][d]['node']] for d in atoms]).centroid
            free={a['facility'] for a in p['assignments'] if a['group'] in atoms}
            # Moving a shared box requires all currently assigned groups free.
            atoms.update(d for d,f in best['assignments'].items() if f in free)
            free.update(f for d,f in best['assignments'].items() if d in atoms)
            near=sorted(p['branches'],key=lambda b:(points[b].distance(center),b))[:6];free.update(near)
            for a in p['arcs']:
                if a['arc_id'] in best['cables'] and a['to_node'] in free:free.add(a['from_node'])
            free.discard(p['root']);before=check_facility(p,best)['budget']['total_cost'];t=time.monotonic()
            local=solve_facility(p,time_limit=seconds,seed=best,free_nodes=free)
            checked=check_facility(p,local['solution'])
            if checked['status']!='PASS':raise ValueError('BOX_FULL_ORACLE')
            after=checked['budget']['total_cost']
            history.append(dict(sweep=sweep,region=region,before=before,after=after,elapsed_s=time.monotonic()-t,variables=local['variables'],status=local['status'],message=local['solver_message'],nodes=local['solver_nodes'],restricted_gap=local['relative_gap']))
            if after<before-1e-5:best=local['solution'];changes+=1
            dump(dest/'checkpoint.json',dict(solution=best,history=history));print(name,'BLOCK',i,'COST',round(after),'SAVE',round(before-after),'VARS',local['variables'],local['solver_message'],flush=True)
        if not changes:break
    r=repack_boxes(p,best,passes=1);best=r['solution'];dump(dest/'final-repack.json',r)
    budget=check_facility(p,best)['budget'];oldbudget=check_facility(p,seeds['old'])['budget'];priorbudget=check_facility(p,seeds['prior'])['budget']
    dump(dest/'solution.json',best);dump(dest/'budget.json',budget);dump(dest/'neighborhoods.json',history)
    gp=dest/'actual_routes.gpkg'
    # Read-only old/manual context copies. Manual enters after all generation.
    for layer in gpd.list_layers(source/'actual_routes.gpkg').name:
        if layer.startswith('manual_') or layer in {'context_roads','context_buildings','all_premises','survey_root','old_shared_civil','old_complete_cables','old_bpe','old_chambers','unchanged_pbo','indoor_schematic_feeds'}:
            gpd.read_file(source/'actual_routes.gpkg',layer=layer).to_file(gp,layer=layer,driver='GPKG',index=False)
    def export(rows,layer):
        if rows:gpd.GeoDataFrame(rows,geometry='geometry',crs=crs).to_file(gp,layer=layer,driver='GPKG',index=False)
    arcs={a['arc_id']:a for a in p['arcs']};specs={s['spec_id']:s for s in p['cable_specs']}
    export([dict(arc_id=k,from_node=arcs[k]['from_node'],to_node=arcs[k]['to_node'],spec=sp,load=budget['cable_loads'][k],capacity=specs[sp]['capacity'],length_m=arcs[k]['length_m'],geometry=route_geometry(p,points,geometries,arcs[k]['from_node'],arcs[k]['carriers'])) for k,sp in best['cables'].items()],'new_complete_cables')
    export([dict(carrier_id=k,length_m=geometries[k].length,geometry=geometries[k]) for k in budget['selected_carriers']],'new_shared_civil')
    export([dict(node=n,spec=sp,geometry=points[n]) for n,sp in best['devices'].items()],'new_bpe')
    export([dict(node=n,geometry=points[n]) for n in budget['chambers']],'new_chambers')
    pborows,allocations=box_rows(p,best,points);export(pborows,'new_pbo');dump(dest/'box_allocations.json',allocations)
    options={(a['group'],a['facility']):a for a in p['assignments']}
    export([dict(atom=d,building=p['demands'][d]['building'],level=p['demands'][d]['level'],facility=f,units=p['demands'][d]['units'],minimum_reserve=p['demands'][d]['reserve'],length_m=options[d,f]['length_m'],geometry=route_geometry(p,points,geometries,p['facilities'][f]['node'],options[d,f]['carriers'])) for d,f in best['assignments'].items()],'new_building_services')
    export([dict(from_node=v['from_node'],to_node=v['to_node'],length_m=v['length_m'],status='PROPOSED_PUBLIC_ROAD_VICINITY',geometry=shape(v['geometry'])) for v in meta['links']],'candidate_new_corridors')
    shared=sum(len({p['demands'][d]['building'] for d,v in best['assignments'].items() if v==f})>1 for f in best['pbos'])
    original=read(source/'comparison.json');summary={**original,'new_total':budget['total_cost'],'new_budget':budget,'old_budget':oldbudget,'old_total':oldbudget['total_cost'],'prior_shared_total':priorbudget['total_cost'],
        'saving_percent':100*(oldbudget['total_cost']-budget['total_cost'])/oldbudget['total_cost'],'saving_vs_g23_percent':100*(priorbudget['total_cost']-budget['total_cost'])/priorbudget['total_cost'],
        'new_bpe':len(best['devices']),'prior_bpe':len(seeds['prior']['devices']),'new_pbo':len(pborows),'single_boxes':sum(v.get('kind')=='SINGLE_BOX' for f,v in p['facilities'].items() if f in best['pbos']),
        'shared_cross_building_boxes':shared,'service_atoms':len(p['demands']),'new_corridor_links':meta['accepted_links'],'root_candidate_degree':meta['root_degree_after'],
        'bpe_added':sorted(set(best['devices'])-set(seeds['old']['devices'])),'bpe_removed':sorted(set(seeds['old']['devices'])-set(best['devices'])),
        'relocated_building_banks':len({p['demands'][d]['building'] for d,f in best['assignments'].items() if p['facilities'][f]['node']!=p['demands'][d]['node']}),
        'global_bound':None,'global_gap_after_sweeps':None,'global_solver_status':'BOUNDED_REDUCED_NEIGHBORHOODS_NOT_GLOBAL_PROOF','full_area_sweeps':len({h['sweep'] for h in history}),'neighborhoods':len(history),'elapsed_s':time.monotonic()-started,'pending':p['pending']}
    if budget['total_cost']>priorbudget['total_cost']+.001:raise ValueError('BOX_WORSE_THAN_FALLBACK')
    if any(sha(Path(k))!=v for k,v in pins.items()):raise ValueError('BOX_SOURCE_CHANGED')
    dump(dest/'comparison.json',summary);dump(dest/'source_hashes.json',pins)
    print(name,'DONE',round(oldbudget['total_cost']),round(priorbudget['total_cost']),round(budget['total_cost']),'PBO',len(pborows),'SHARED',shared,flush=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--data-root',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);ap.add_argument('--project',choices=['PLAN','EJA02','HCA02','HCA03'],required=True);ap.add_argument('--seconds',type=float,default=4.);ap.add_argument('--passes',type=int,default=1)
    a=ap.parse_args();a.output.mkdir(parents=True,exist_ok=True);run(a.project,a.data_root,a.output,a.seconds,a.passes)
