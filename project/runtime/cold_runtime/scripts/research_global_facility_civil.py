"""Opt-in whole-area facility/civil study; manual geometry is evaluation only."""
import argparse,hashlib,json,math,sys,time
from pathlib import Path
from itertools import pairwise
import geopandas as gpd
from shapely.geometry import Point,LineString,shape
from shapely.ops import transform as transform_shape,unary_union
import networkx as nx

WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from cad2gis.design.echo.optical_models import OpticalProblem
from cad2gis.design.echo.projection import EchoProjection
from cad2gis.design.echo.models import EchoSolution
from cad2gis.design.echo.indoor_layers import checked_layouts
from cad2gis.design.echo.network import metric_transform
from cad2gis.design.echo.facility_optical import solve_facility,check_facility,improve_facility
from cad2gis.design.facility_catalog import facility_catalog


def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def read(p):return json.loads(p.read_text('utf-8'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def run(name,root,output,global_seconds=30.,local_seconds=3.,passes=2):
    started=time.monotonic();dest=output/name;dest.mkdir(exist_ok=False);source=root/'g22_survey_shared_civil_20261024_final'/name
    pins={str(p):sha(p) for p in source.iterdir() if p.is_file()}
    projection=EchoProjection.model_validate(read(source/'rebuilt-projection.json'))
    routing=EchoProjection.model_validate(read(source/'routing-catalog-projection.json'))
    carrier=EchoSolution.model_validate(read(source/'g20-carrier-solution.json'));checked_layouts(projection,carrier)
    optical=OpticalProblem.model_validate(read(source/'joint-problem.json'));rates={x['item']:x['rate_mad_ht'] for x in read(source/'price_catalog.json')}
    layouts={};layout_records={}
    for d,plan in projection.indoor_plans.items():
        chosen=carrier.devices[d];options=[]
        for key in [chosen,*sorted(set(plan.layouts)-{chosen})]:
            v=plan.layouts[key];capacity=sum(b.capacity for b in v.boxes);reserve=sum(b.reserve for b in v.boxes)
            if any(b.capacity>24 for b in v.boxes):raise ValueError('UNPRICED_BANK_BOX')
            cost=sum(rates['PBO12' if b.capacity<=12 else 'PBO24'] for b in v.boxes)
            options.append(dict(spec_id=key,capacity=capacity,reserve=reserve,cost=cost,boxes=len(v.boxes),box_layout=[b.to_record() for b in v.boxes]))
            layout_records[d,key]=v.to_record()
        layouts[d]=options
    previous=read(source/'joint-result.json');old=read(source/'baseline.json');oldsummary=read(source/'comparison.json');prior_bpe_count=len(previous['solution']['devices'])
    limit=35. if name=='HCA02' else 60. if name in {'PLAN','HCA03'} else 35.
    # Same frozen conditional Moroccan price source; drop fibre is a new explicit proxy.
    p,seed=facility_catalog(optical,layouts,max_service_m=limit,drop_per_unit_m=1.7,chamber_each=5952.38,
        devices=previous['solution']['devices'],cables=previous['solution']['cables'])
    _,oldseed=facility_catalog(optical,layouts,max_service_m=limit,drop_per_unit_m=1.7,chamber_each=5952.38,
        devices=old['solution']['devices'],cables=old['solution']['cables'])
    p['pending']+=['DROP_1CORE_1_70_MAD_PER_SUBSCRIBER_METRE_PROXY_NOT_CONFIRMED_PRODUCT',
        'SAME_MINIMUM_INDOOR_RESERVE_AS_OLD_BANK','NO_CROSS_BUILDING_BANK_CONSOLIDATION_IN_THIS_MOROCCO_ADAPTER',
        'NO_NEW_MANUAL_DESIGN_INPUT','ROOT_ODF_SPLITTERS_PORTS_AND_VERTICAL_CABLE_EXCLUDED']
    dump(dest/'problem.json',p);dump(dest/'old-solution.json',oldseed);dump(dest/'prior-shared-solution.json',seed);dump(dest/'layout-options.json',layouts)
    oldbudget=check_facility(p,oldseed)['budget'];priorbudget=check_facility(p,seed)['budget']
    if not math.isclose(oldbudget['total_cost'],oldsummary['old_total_mad_ht'],abs_tol=.01):raise ValueError('OLD_MATCHED_PRICE_DRIFT')
    if not math.isclose(priorbudget['total_cost'],oldsummary['joint_total_mad_ht'],abs_tol=.01):raise ValueError('PRIOR_MATCHED_PRICE_DRIFT')
    tf=metric_transform(routing.source_crs,optical.rules.metric_crs)
    points={n:transform_shape(tf.transform,shape(g.to_record())) for n,g in routing.points.items()}
    print(name,'START',len(p['branches']),'BPE sites',len(p['facilities']),'PBO banks',len(p['arcs']),'arcs',flush=True)
    def numeric_catalog(v):
        if isinstance(v,dict):return {k:numeric_catalog(x) for k,x in v.items() if k!='box_layout'}
        if isinstance(v,list):return [numeric_catalog(x) for x in v]
        return v
    for stage in ['production','final']:
        pilot=root/('g23_global_facility_civil_20261024/'+stage)/name
        if (pilot/'solution.json').exists() and numeric_catalog(read(pilot/'problem.json'))==numeric_catalog(p):
            candidate=read(pilot/'solution.json');check=check_facility(p,candidate)
            if check['status']=='PASS' and check['budget']['total_cost']<check_facility(p,seed)['budget']['total_cost']:
                seed=candidate;pins[str(pilot/'solution.json')]=sha(pilot/'solution.json');pins[str(pilot/'problem.json')]=sha(pilot/'problem.json')
    descent=improve_facility(p,seed,passes=3);seed=descent['solution'];dump(dest/'initial-coordinate-search.json',descent)
    print(name,'COORDINATE',round(descent['budget']['total_cost']),'EVALUATIONS',descent['evaluated'],flush=True)
    result=solve_facility(p,time_limit=global_seconds,seed=seed,log_file=dest/'global.log');best=result['solution'];history=[]
    dump(dest/'global-result.json',result)
    print(name,'GLOBAL',round(result['budget']['total_cost']),result['solver_message'],'GAP',result['relative_gap'],flush=True)
    # Spatial sweep covers every building. Outside decisions are fixed; all
    # capacities, upstream flow and costs are still verified on the full graph.
    demands=sorted(p['demands'],key=lambda d:(points[p['demands'][d]['node']].x,points[p['demands'][d]['node']].y,d))
    groups=[demands[i:i+6] for i in range(0,len(demands),6)]
    for sweep in range(passes):
        if sweep:groups=list(reversed(groups))
        changes=0
        for number,group in enumerate(groups):
            center=unary_union([points[p['demands'][d]['node']] for d in group]).centroid
            near=sorted(p['branches'],key=lambda b:(points[b].distance(center),b))[:16]
            free=set(near)|{f for f,v in p['facilities'].items() if v['source_group'] in group}
            # Include parents currently serving these banks so relocation is not
            # prevented by fixed outside incoming cable decisions.
            for a in p['arcs']:
                if a['arc_id'] in best['cables'] and a['to_node'] in free:free.add(a['from_node'])
            free.discard(p['root']);before=check_facility(p,best)['budget']['total_cost']
            local=solve_facility(p,time_limit=local_seconds,seed=best,free_nodes=free)
            after=local['budget']['total_cost']
            history.append(dict(sweep=sweep,index=number,groups=group,free_nodes=len(free),before=before,after=after,
                elapsed_s=local['elapsed_s'],message=local['solver_message'],local_gap=local['relative_gap']))
            if after<before-1e-5:best=local['solution'];changes+=1
            dump(dest/'checkpoint.json',dict(solution=best,history=history))
            print(name,'SWEEP',sweep,number,'COST',round(after),'SAVE',round(before-after),flush=True)
        if not changes:break
    descent=improve_facility(p,best,passes=2);best=descent['solution'];dump(dest/'final-coordinate-search.json',descent)
    checked=check_facility(p,best)
    if checked['status']!='PASS':raise ValueError('FINAL_ORACLE')
    budget=checked['budget'];dump(dest/'solution.json',best);dump(dest/'budget.json',budget);dump(dest/'neighborhoods.json',history)
    geometry_by_carrier={c['carrier_id']:transform_shape(tf.transform,shape(routing.routes[c['carrier_id']].geometry.to_record())) for c in p['carriers']}
    carriers={c['carrier_id']:c for c in p['carriers']};arcs={a['arc_id']:a for a in p['arcs']}
    def line(start,keys):
        coords=[];current=start
        for key in keys:
            e=carriers[key];xy=list(geometry_by_carrier[key].coords)
            if e['from_node']==current:current=e['to_node']
            elif e['to_node']==current:xy.reverse();current=e['from_node']
            else:raise ValueError('GEOMETRY_ROUTE_GAP')
            if coords and Point(coords[-1]).distance(Point(xy[0]))>1e-6:raise ValueError('GEOMETRY_ROUTE_GAP')
            coords.extend(xy if not coords else xy[1:])
        return LineString(coords) if len(coords)>1 else points[start]
    gpkg=dest/'actual_routes.gpkg';crs=optical.rules.metric_crs
    def export(rows,layer):
        if rows:gpd.GeoDataFrame(rows,geometry='geometry',crs=crs).to_file(gpkg,layer=layer,driver='GPKG',index=False)
    # Context and old whole-area geometry copied from the sealed prior study.
    for layer in gpd.list_layers(source/'actual_routes.gpkg').name:
        if layer in {'context_buildings','context_roads','all_premises','survey_root','old_shared_civil','old_complete_cables','old_bpe','old_chambers','unchanged_pbo','indoor_schematic_feeds'}:
            f=gpd.read_file(source/'actual_routes.gpkg',layer=layer);f.to_file(gpkg,layer=layer,driver='GPKG',index=False)
    specs={s['spec_id']:s for s in p['cable_specs']};rows=[]
    for k,sp in best['cables'].items():
        a=arcs[k];geom=line(a['from_node'],a['carriers'])
        if not math.isclose(geom.length,a['length_m'],abs_tol=.001):raise ValueError('CABLE_GEOMETRY_LENGTH')
        rows.append(dict(arc_id=k,from_node=a['from_node'],to_node=a['to_node'],spec=sp,load=budget['cable_loads'][k],capacity=specs[sp]['capacity'],length_m=geom.length,geometry=geom))
    export(rows,'new_complete_cables')
    export([dict(carrier_id=k,length_m=geometry_by_carrier[k].length,geometry=geometry_by_carrier[k]) for k in budget['selected_carriers']],'new_shared_civil')
    export([dict(node=n,spec=sp,geometry=points[n]) for n,sp in best['devices'].items()],'new_bpe')
    export([dict(node=n,geometry=points[n]) for n in budget['chambers']],'new_chambers')
    pborows=[]
    for f,sp in best['pbos'].items():
        v=p['facilities'][f];layout=layout_records[v['source_group'],sp]
        for box in layout['boxes']:
            pborows.append(dict(facility=f,box_id=box['box_id'],building=v['source_group'],capacity=box['capacity'],reserve=box['reserve'],
                assigned=sum(box['allocations'].values()),placement=v['placement'],geometry=points[v['node']]))
    export(pborows,'new_pbo')
    services=[];options={(a['group'],a['facility']):a for a in p['assignments']}
    for d,f in best['assignments'].items():
        a=options[d,f];geom=line(p['facilities'][f]['node'],a['carriers'])
        services.append(dict(building=d,facility=f,units=p['demands'][d]['units'],length_m=geom.length,geometry=geom))
    export(services,'new_building_services')
    union=unary_union([geometry_by_carrier[k] for k in budget['selected_carriers']])
    if not math.isclose(union.length,budget['civil_m'],abs_tol=.02):raise ValueError('CIVIL_GEOMETRY_OVERLAP')
    summary=dict(project=name,coverage_buildings=oldsummary['premises'],units=oldsummary['demand_units'],blocked_buildings=oldsummary['blocked_buildings'],blocked_units=oldsummary['blocked_units'],
        old_total=oldbudget['total_cost'],prior_shared_total=priorbudget['total_cost'],new_total=budget['total_cost'],saving_percent=100*(oldbudget['total_cost']-budget['total_cost'])/oldbudget['total_cost'],
        old_bpe=len(oldseed['devices']),prior_bpe=prior_bpe_count,new_bpe=len(best['devices']),
        bpe_added=sorted(set(best['devices'])-set(oldseed['devices'])),bpe_removed=sorted(set(oldseed['devices'])-set(best['devices'])),
        old_pbo=sum(next(x for x in p['facilities'][f]['specs'] if x['spec_id']==sp)['boxes'] for f,sp in oldseed['pbos'].items()),new_pbo=len(pborows),
        relocated_building_banks=sum(p['facilities'][f]['node']!=p['demands'][d]['node'] for d,f in best['assignments'].items()),
        old_budget=oldbudget,new_budget=budget,global_bound=result['lower_bound'],global_gap_after_sweeps=max(0.,(budget['total_cost']-result['lower_bound'])/budget['total_cost']) if result['lower_bound'] is not None else None,
        global_solver_status=result['solver_message'],full_area_sweeps=len({h['sweep'] for h in history}),neighborhoods=len(history),elapsed_s=time.monotonic()-started,
        construction_grade=False,global_optimum_claimed=False,pending=p['pending'])
    # Only after generation/export is sealed, read manual data for evaluation.
    manual=root/'morocco_shared_civil_20261024_run8'/name;manual_gp=manual/'actual_routes.gpkg'
    summary['manual_comparison']=read(manual/'comparison.json');summary['manual_direct_savings_comparable']=False
    pins[str(manual_gp)]=sha(manual_gp);pins[str(manual/'comparison.json')]=sha(manual/'comparison.json')
    for layer in ['original_outdoor_cables','original_shared_civil','source_SITE','source_BOITE','source_IMB']:
        f=gpd.read_file(manual_gp,layer=layer).to_crs(crs);f.to_file(gpkg,layer='manual_'+layer,driver='GPKG',index=False)
    dump(dest/'comparison.json',summary);dump(dest/'source_hashes.json',pins)
    if any(sha(Path(path))!=v for path,v in pins.items()):raise ValueError('SOURCE_CHANGED')
    dump(dest/'verification.json',dict(status='PASS',rooted_optical_capacity_and_reserve='PASS',source_hashes='PASS',geometry_union='PASS',manual_generation_input=False))
    print(name,'DONE',round(summary['old_total']),round(summary['new_total']),'BPE',summary['old_bpe'],summary['new_bpe'],'RELOCATED',summary['relocated_building_banks'],flush=True)
    return summary


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--data-root',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);ap.add_argument('--project',required=True,choices=['PLAN','EJA02','HCA02','HCA03']);ap.add_argument('--global-seconds',type=float,default=30.);ap.add_argument('--local-seconds',type=float,default=3.);ap.add_argument('--passes',type=int,default=2)
    a=ap.parse_args();a.output.mkdir(exist_ok=True);run(a.project,a.data_root,a.output,a.global_seconds,a.local_seconds,a.passes)
