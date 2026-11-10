"""G25: matched public-survey indoor engineering and bounded civil search.

Original manual design is loaded ONLY after generation for audit/display.
"""
import argparse,sys,time,math
from pathlib import Path
from collections import defaultdict,Counter
from copy import deepcopy
import geopandas as gpd
import networkx as nx
from shapely.geometry import shape,mapping
from shapely.ops import unary_union
WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from scripts.research_box_shared_corridors import construct,route_geometry,box_rows
from scripts.research_global_facility_civil import read,dump,sha
from cad2gis.design.echo.projection import EchoProjection
from cad2gis.design.echo.facility_optical import check_facility,solve_facility,improve_facility
from cad2gis.design.box_shared import single_box_catalog
from cad2gis.design.indoor_facility import rebuild_banks,box_errors
from cad2gis.design.imb_coverage import audit_coverage


def prepare(name,root):
    source=root/'g23_global_facility_civil_20261024/release'/name
    base,expanded,old,prior,points,geometries,meta,crs=construct(source)
    projection_file=root/'g22_survey_shared_civil_20261024_final'/name/'rebuilt-projection.json'
    projection=EchoProjection.model_validate(read(projection_file))
    p,old,policy,evidence=rebuild_banks(expanded,old,projection)
    seeds={'old':old}
    # Prior source is another survey-generated topology, not the raw manual GT.
    # External banks lack shaft evidence; never smuggle them into a strict seed.
    try:
        _,candidate,_,_=rebuild_banks(expanded,prior,projection)
        if check_facility(p,candidate)['status']=='PASS':seeds['g23']=candidate
    except ValueError:pass
    warm=min(seeds.values(),key=lambda s:check_facility(p,s)['budget']['total_cost'])
    move=improve_facility(p,warm,passes=1);seeds['warm']=move['solution']
    q,rebound=single_box_catalog(p,seeds,box12_cost=290.,box24_cost=380.,max_service_m=0.,indoor=policy)
    pins={str(f):sha(f) for f in [projection_file,*source.iterdir()] if f.is_file()}
    return q,rebound,points,geometries,meta,crs,evidence,pins


def logical_network(p,s,points):
    boxes,alloc=box_rows(p,s,points);bybox=defaultdict(dict)
    for a in alloc:bybox[a['facility'],a['box_id']][a['level']]=bybox[a['facility'],a['box_id']].get(a['level'],0)+a['units']
    records=[];shafts=[]
    for box in boxes:
        b=box['building'];groups=p['indoor']['buildings'][b]['groups'];allocation=bybox[box['facility'],box['box_id']]
        errors=box_errors({**box,'allocations':allocation},groups,allowed_capacities=p['indoor']['allowed_capacities'],max_span=p['indoor']['max_group_span'])
        if errors:raise ValueError('INDOOR_EXPORTED_BOX:'+str(errors))
        records.append(dict(building=b,facility=box['facility'],box_id=box['box_id'],capacity=box['capacity'],reserve=box['reserve'],allocations=allocation,
            floor_low=min(groups[k]['index'] for k in allocation),floor_high=max(groups[k]['index'] for k in allocation),
            shaft_id=groups[next(iter(allocation))]['shaft_id'],units=box['assigned'],from_id='ENTRY',to_id=box['box_id'],
            connection_mode='PARALLEL_RESEARCH',length_m=None,length_priced=False,installation_position='UNCONFIRMED'))
    for b,v in p['indoor']['buildings'].items():
        groups=v['groups']
        for level in sorted({g['index'] for g in groups.values()}):
            load=sum(g['units'] for g in groups.values() if g['index']>=level)
            if load>p['indoor']['riser_capacity']:raise ValueError('INDOOR_SHAFT_SEGMENT_CAPACITY')
            shafts.append(dict(building=b,from_level=level-1,to_level=level,units=load,capacity=p['indoor']['riser_capacity'],length_m=None,evidence='PROVISIONAL_PRIVATE_SHAFT_RESEARCH_EQUAL_FLOOR_DEMAND'))
    return dict(boxes=records,shaft_segments=shafts,confirmed_household_connectivity=False,geometry_measured=False)


def coverage(p,s,network,premises):
    assigned=Counter()
    for d in s['assignments']:
        b=p['demands'][d]['building'];assigned[p['indoor']['buildings'][b]['source_uuid']]+=p['demands'][d]['units']
    facts={r.uuid:dict(code=r.code,units=int(r.units)) for r in premises.itertuples()}
    if check_facility(p,s)['status']!='PASS':raise ValueError('COVERAGE_UNROOTED_SOLUTION')
    valid={v['source_uuid']:True for v in p['indoor']['buildings'].values()}
    return audit_coverage(facts,dict(assigned),rooted_buildings=set(assigned),indoor_valid=valid)


def audit_manual_frames(frames):
    """Audit source building-service relations, not only IMB device endpoints.

    A referenced/owned rooted PBO is building-level design evidence. It does
    not verify subscriber ports, every floor, construction or actual service.
    """
    graph=nx.DiGraph();graph.add_nodes_from(frames['SITE']['CODE'])
    for r in frames['CABLE'].itertuples():
        if isinstance(r.ORIGINE,str) and isinstance(r.EXTREMITE,str):graph.add_edge(r.ORIGINE,r.EXTREMITE)
    reached=set(frames['SITE']['CODE'])
    for root in list(reached):reached.update(nx.descendants(graph,root))
    boxes=defaultdict(list)
    for box in frames['BOITE'].itertuples():boxes[box.CODE].append(box)
    rows=[];indoor=[v for v in frames['CABLE'].itertuples() if getattr(v,'MODE_POSE',None)=='COLONNE MONTANTE']
    for r in frames['IMB'].itertuples():
        direct=r.CODE in reached;refboxes=boxes.get(r.BPE_CODE,[])
        reference=len(refboxes)==1 and r.BPE_CODE in reached
        owned=[b.CODE for values in boxes.values() if len(values)==1 for b in values if b.TYPE=='PBO' and b.CODE in reached and getattr(b,'CODE_PTC',None)==r.CODE]
        service=set(owned)|({r.BPE_CODE} if reference and refboxes[0].TYPE=='PBO' else set())
        status='EXPLICIT_CABLE_PATH' if direct else 'BUILDING_PBO_PATH' if service else 'BOX_REFERENCE_PATH' if reference else 'SOURCE_RELATION_UNRESOLVED'
        rows.append(dict(code=r.CODE,units=int(r.NB_LOC_TOT),direct_cable_identity_reachable=direct,
            referenced_box_reachable=reference,building_service_relation_reachable=direct or bool(service),service_box_codes=sorted(service),
            source_reference=r.BPE_CODE,service_box_modes={k:getattr(boxes[k][0],'MODE_POSE',None) for k in sorted(service)},
            source_riser_cables=[c.CODE for c in indoor if c.ORIGINE in service or c.EXTREMITE in service],status=status))
    audit=dict(total_buildings=len(rows),total_units=sum(r['units'] for r in rows),explicit_cable_path_buildings=sum(r['direct_cable_identity_reachable'] for r in rows),
        building_service_path_buildings=sum(r['building_service_relation_reachable'] for r in rows),
        box_reference_unclassified_buildings=sum(r['status']=='BOX_REFERENCE_PATH' for r in rows),
        unresolved_source_buildings=sum(r['status']=='SOURCE_RELATION_UNRESOLVED' for r in rows),
        with_source_riser_buildings=sum(bool(r['source_riser_cables']) for r in rows),
        source_box_capacity_conflicts=[dict(code=b.CODE,capacity=int(b.CAPACITE),registered_units=int(b.NB_LOGEMEN)) for values in boxes.values() for b in values if b.TYPE=='PBO' and b.CAPACITE is not None and b.NB_LOGEMEN is not None and b.NB_LOGEMEN>b.CAPACITE],
        by_code={r['code']:r for r in rows},confirmed_household_connectivity=False,source_unresolved_is_not_proof_of_unserved=True,
        service_definition='ROOTED_PBO_WITH_EXPLICIT_IMB_REFERENCE_OR_BOX_BUILDING_OWNER; NOT_SUBSCRIBER_DROP_VERIFICATION')
    return audit


def manual_audit(name,template_root,crs,dest):
    folder={'PLAN':'Plan_de_récolement','EJA02':'EJA02-MRJ02','HCA02':'HCA02','HCA03':'HCA03'}[name]
    path=template_root/folder/'Shape';frames={k:gpd.read_file(path/(k+'.shp')).to_crs(crs) for k in ['IMB','SITE','BOITE','CABLE']}
    pins={str(p):sha(p) for k in frames for p in path.glob(k+'.*') if p.is_file()}
    audit=audit_manual_frames(frames)
    dump(dest/'manual_coverage_audit.json',audit)
    return frames,audit,pins


def run(name,root,output,template_root,seconds=4.,passes=1,resume=False,prepared=None):
    started=time.monotonic();dest=output/name;dest.mkdir(parents=True,exist_ok=resume)
    p,seeds,points,geometries,meta,crs,evidence,pins=prepared if prepared is not None else prepare(name,root)
    if resume:
        if read(dest/'problem.json')!=p or read(dest/'old-solution.json')!=seeds['old']:raise ValueError('INDOOR_RESUME_SOURCE_DRIFT')
        resumed=read(dest/'solution.json');resumed_history=read(dest/'neighborhoods.json')
        if check_facility(p,resumed)['status']!='PASS':raise ValueError('INDOOR_RESUME_INVALID')
    dump(dest/'problem.json',p);dump(dest/'old-solution.json',seeds['old']);dump(dest/'indoor_source_evidence.json',evidence)
    dump(dest/'physical_points.json',{k:mapping(v) for k,v in points.items()});dump(dest/'physical_geometry.json',{k:mapping(v) for k,v in geometries.items()});dump(dest/'corridors.json',meta)
    best=resumed if resume else seeds['warm'];buildings=defaultdict(list)
    for d,v in p['demands'].items():buildings[v['building']].append(d)
    ordered=sorted(buildings,key=lambda b:(points[p['demands'][buildings[b][0]]['node']].x,points[p['demands'][buildings[b][0]]['node']].y,b))
    regions=[ordered[i:i+3] for i in range(0,len(ordered),3)];history=resumed_history if resume else []
    print(name,'STRICT START',len(p['demands']),'atoms',len(p['facilities']),'facilities',round(check_facility(p,best)['budget']['total_cost']),flush=True)
    for sweep in range(0 if resume else passes):
        changes=0
        for i,region in enumerate(regions if sweep%2==0 else reversed(regions)):
            atoms={d for b in region for d in buildings[b]};center=unary_union([points[p['demands'][d]['node']] for d in atoms]).centroid
            free={a['facility'] for a in p['assignments'] if a['group'] in atoms}
            free.update(sorted(p['branches'],key=lambda b:(points[b].distance(center),b))[:8])
            for a in p['arcs']:
                if a['arc_id'] in best['cables'] and a['to_node'] in free:free.add(a['from_node'])
            free.discard(p['root']);before=check_facility(p,best)['budget']['total_cost'];t=time.monotonic()
            result=solve_facility(p,time_limit=seconds,seed=best,free_nodes=free);check=check_facility(p,result['solution'])
            if check['status']!='PASS':raise ValueError('INDOOR_JOINT_ORACLE:'+str(check))
            after=check['budget']['total_cost']
            history.append(dict(sweep=sweep,region=region,before=before,after=after,elapsed_s=time.monotonic()-t,variables=result['variables'],status=result['status'],message=result['solver_message'],restricted_gap=result['relative_gap']))
            if after<before-1e-5:best=result['solution'];changes+=1
            dump(dest/'checkpoint.json',dict(solution=best,history=history));print(name,'BLOCK',i,round(after),'SAVE',round(before-after),result['solver_message'],flush=True)
        if not changes:break
    old=seeds['old'];budget=check_facility(p,best)['budget'];oldbudget=check_facility(p,old)['budget']
    if budget['total_cost']>oldbudget['total_cost']+.001:raise ValueError('INDOOR_FALLBACK_WORSE')
    dump(dest/'solution.json',best);dump(dest/'budget.json',budget);dump(dest/'neighborhoods.json',history)
    networks={label:logical_network(p,s,points) for label,s in [('old',old),('new',best)]}
    for label,v in networks.items():dump(dest/(label+'_indoor_network.json'),v)
    # All generation is finished before manual/reference data is read.
    source=root/'g23_global_facility_civil_20261024/release'/name;gp=dest/'actual_routes.gpkg'
    premises=gpd.read_file(source/'actual_routes.gpkg',layer='all_premises')
    audits={label:coverage(p,s,networks[label],premises) for label,s in [('old',old),('new',best)]}
    for label,v in audits.items():dump(dest/(label+'_coverage_audit.json'),v)
    def export(rows,layer):
        if rows:gpd.GeoDataFrame(rows,geometry='geometry',crs=crs).to_file(gp,layer=layer,driver='GPKG',index=False)
    for layer in ['context_roads','context_buildings','survey_root']:
        gpd.read_file(source/'actual_routes.gpkg',layer=layer).to_file(gp,layer=layer,driver='GPKG',index=False)
    for label,s,b in [('old',old,oldbudget),('new',best,budget)]:
        arcs={a['arc_id']:a for a in p['arcs']};specs={x['spec_id']:x for x in p['cable_specs']}
        rows=[dict(arc_id=k,from_node=arcs[k]['from_node'],to_node=arcs[k]['to_node'],spec=sp,load=b['cable_loads'][k],capacity=specs[sp]['capacity'],length_m=arcs[k]['length_m'],geometry=route_geometry(p,points,geometries,arcs[k]['from_node'],arcs[k]['carriers'])) for k,sp in s['cables'].items()]
        export([r for r in rows if r['geometry'].geom_type=='LineString'],label+'_complete_cables')
        export([r for r in rows if r['geometry'].geom_type=='Point'],label+'_colocated_cables')
        export([dict(carrier_id=k,length_m=geometries[k].length,geometry=geometries[k]) for k in b['selected_carriers']],label+'_shared_civil')
        export([dict(node=n,spec=sp,geometry=points[n]) for n,sp in s['devices'].items()],label+'_bpe')
        export([dict(node=n,geometry=points[n]) for n in b['chambers']],label+'_chambers')
        boxes,alloc=box_rows(p,s,points);export(boxes,label+'_pbo');dump(dest/(label+'_box_allocations.json'),alloc)
        options={(a['group'],a['facility']):a for a in p['assignments']}
        export([dict(atom=d,building=p['demands'][d]['building'],level=p['demands'][d]['level'],facility=f,units=p['demands'][d]['units'],minimum_reserve=p['demands'][d]['reserve'],length_m=options[d,f]['length_m'],geometry=route_geometry(p,points,geometries,p['facilities'][f]['node'],options[d,f]['carriers'])) for d,f in s['assignments'].items()],label+'_building_services')
        f=premises.copy();f['status']=[audits[label]['by_building'][k]['status'] for k in f.uuid];f.to_file(gp,layer=label+'_all_IMB',driver='GPKG',index=False)
        if not math.isclose(unary_union([geometries[k] for k in b['selected_carriers']]).length,b['civil_m'],abs_tol=.02):raise ValueError('INDOOR_CIVIL_UNION')
    manual,ma,manualpins=manual_audit(name,template_root,crs,dest);pins.update(manualpins)
    for layer,frame in manual.items():
        if 'fid' in frame:frame=frame.rename(columns={'fid':'source_fid'})
        if layer=='IMB':frame['audit_status']=[ma['by_code'][k]['status'] for k in frame.CODE]
        frame.to_file(gp,layer='manual_'+layer,driver='GPKG',index=False)
    original=read(source/'comparison.json');prior=read(root/'g24_box_shared_corridors_20261024/release'/name/'comparison.json')
    summary=dict(project=name,old_total=oldbudget['total_cost'],new_total=budget['total_cost'],old_budget=oldbudget,new_budget=budget,
        saving_percent=100*(oldbudget['total_cost']-budget['total_cost'])/oldbudget['total_cost'],
        old_pbo=len(networks['old']['boxes']),new_pbo=len(networks['new']['boxes']),old_bpe=len(old['devices']),new_bpe=len(best['devices']),
        all_buildings=len(premises),all_units=int(premises.units.sum()),coverage_buildings=audits['new']['fully_routed_buildings'],units=audits['new']['routed_units'],
        blocked_buildings=sum(v['status']=='UNROUTED_PENDING' for v in audits['new']['by_building'].values()),blocked_units=int(premises.units.sum())-audits['new']['routed_units'],
        old_legacy_unadjusted_total=original['old_total'],g24_total_not_engineering_comparable=prior['new_total'],
        manual_original_priced_subtotal_not_directly_comparable=original['manual_comparison']['original_priced_subtotal'],
        manual_direct_savings_comparable=False,same_engineering_old_new=True,indoor_length_priced=False,construction_grade=False,global_optimum_claimed=False,
        root_fixed=p['root'],new_corridor_links=meta['accepted_links'],neighborhoods=len(history),elapsed_s=time.monotonic()-started,pending=p['pending'],
        policy=p['indoor'],cost_scope='OUTDOOR_CIVIL_CABLE_BPE_PBO_PITS_ONLY; INDOOR_LENGTHS_PM_NRO_PORTS_SPLITTERS_LABOR_PERMITS_EXCLUDED')
    if any(sha(Path(k))!=v for k,v in pins.items()):raise ValueError('INDOOR_SOURCE_CHANGED')
    dump(dest/'comparison.json',summary);dump(dest/'source_hashes.json',pins)
    print(name,'DONE',round(oldbudget['total_cost']),round(budget['total_cost']),'PBO',len(networks['old']['boxes']),len(networks['new']['boxes']),'IMB',audits['new']['fully_routed_buildings'],'/',len(premises),flush=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--data-root',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);ap.add_argument('--template-root',type=Path,required=True)
    ap.add_argument('--project',choices=['EJA02','PLAN','HCA02','HCA03'],required=True);ap.add_argument('--seconds',type=float,default=4.);ap.add_argument('--passes',type=int,default=1);ap.add_argument('--resume',action='store_true')
    a=ap.parse_args();run(a.project,a.data_root,a.output,a.template_root,a.seconds,a.passes,a.resume)
