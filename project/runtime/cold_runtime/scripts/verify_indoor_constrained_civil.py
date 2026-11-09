"""Independent exported floor/shaft, source coverage, geometry and bill checks."""
import argparse,sys,math
from pathlib import Path
from collections import defaultdict,Counter
import geopandas as gpd
import pandas as pd
from shapely.geometry import shape
WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from scripts.research_global_facility_civil import read,dump,sha
from scripts.verify_box_shared_corridors import verify_exports,close
from scripts.research_indoor_constrained_civil import prepare
from cad2gis.design.echo.facility_optical import check_facility
from cad2gis.design.imb_coverage import audit_coverage


def verify_indoor_network(p,s,v):
    policy=p['indoor'];byfacility=defaultdict(list)
    for d,f in s['assignments'].items():byfacility[f].append(d)
    expected={};assigned=Counter()
    for f,key in s['pbos'].items():
        site=p['facilities'][f];spec=next(x for x in site['specs'] if x['spec_id']==key)
        if site['kind']=='LEGACY_BANK':
            for box in spec['box_layout']:expected[f,box['box_id']]=(site['source_group'],box)
        else:
            atoms=byfacility[f];b=p['demands'][atoms[0]]['building'];allocation=Counter()
            for d in atoms:
                if p['demands'][d]['building']!=b:raise ValueError('INDOOR_EXPORT_CROSS_BUILDING')
                allocation[p['demands'][d]['level']]+=p['demands'][d]['units']
            expected[f,f]=(b,dict(capacity=spec['capacity'],reserve=max(spec['reserve'],sum(p['demands'][d]['reserve'] for d in atoms)),allocations=dict(allocation)))
    if len(v['boxes'])!=len(expected) or {(r['facility'],r['box_id']) for r in v['boxes']}!=set(expected):raise ValueError('INDOOR_EXPORT_BOX_SET')
    reserved=Counter()
    for row in v['boxes']:
        b,box=expected[row['facility'],row['box_id']];groups=policy['buildings'][b]['groups'];allocation=row['allocations']
        if row['building']!=b or allocation!=box['allocations']:raise ValueError('INDOOR_EXPORT_FLOORS')
        if row['capacity']!=box['capacity'] or row['capacity'] not in policy['allowed_capacities']:raise ValueError('INDOOR_EXPORT_PRODUCT')
        if type(row['reserve']) is not int or row['reserve']<box['reserve'] or sum(allocation.values())+row['reserve']>row['capacity']:raise ValueError('INDOOR_EXPORT_RESERVE')
        reserved[row['facility']]+=row['reserve']
        low=min(groups[k]['index'] for k in allocation);high=max(groups[k]['index'] for k in allocation)
        shafts={groups[k]['shaft_id'] for k in allocation}
        if high-low+1>policy['max_group_span'] or len(shafts)!=1 or row['shaft_id']!=next(iter(shafts)) or row['floor_low']!=low or row['floor_high']!=high:raise ValueError('INDOOR_EXPORT_SHAFT_SPAN')
        if (row['length_m'] is not None or row['length_priced'] is not False or row['units']!=sum(allocation.values()) or
            row['from_id']!='ENTRY' or row['to_id']!=row['box_id'] or row['connection_mode']!='PARALLEL_RESEARCH' or row['installation_position']!='UNCONFIRMED'):raise ValueError('INDOOR_EXPORT_EVIDENCE')
        for k,n in allocation.items():assigned[b,k]+=n
    expectedgroups={(b,k):g['units'] for b,vv in policy['buildings'].items() for k,g in vv['groups'].items() if g['units']}
    if dict(assigned)!=expectedgroups:raise ValueError('INDOOR_EXPORT_DEMAND_CONSERVATION')
    for f,keys in byfacility.items():
        spec=next(x for x in p['facilities'][f]['specs'] if x['spec_id']==s['pbos'][f])
        if reserved[f]!=max(spec['reserve'],sum(p['demands'][d]['reserve'] for d in keys)):raise ValueError('INDOOR_EXPORT_MINIMUM_RESERVE')
    segments={}
    for b,vv in policy['buildings'].items():
        for level in {g['index'] for g in vv['groups'].values()}:
            segments[b,level]=sum(g['units'] for g in vv['groups'].values() if g['index']>=level)
    if len(v['shaft_segments'])!=len(segments):raise ValueError('INDOOR_EXPORT_SHAFT_SEGMENTS')
    seen=set()
    for row in v['shaft_segments']:
        key=row['building'],row['to_level']
        if (key in seen or key not in segments or row['units']!=segments[key] or row['from_level']!=row['to_level']-1 or
            row['capacity']!=policy['riser_capacity'] or row['units']>row['capacity'] or row['length_m'] is not None):raise ValueError('INDOOR_EXPORT_SHAFT_LOAD')
        seen.add(key)
    if v['confirmed_household_connectivity'] is not False or v['geometry_measured'] is not False:raise ValueError('INDOOR_EXPORT_APPROVAL')
    return dict(buildings=len(policy['buildings']),boxes=len(expected),shaft_segments=len(segments))


def verify(folder,root,prepare_fn=prepare):
    pins=read(folder/'source_hashes.json')
    if any(sha(Path(k))!=v for k,v in pins.items()):raise ValueError('INDOOR_SOURCE_CHANGED')
    p,seeds,points,geoms,meta,crs,evidence,_=prepare_fn(folder.name,root)
    if p!=read(folder/'problem.json') or seeds['old']!=read(folder/'old-solution.json') or evidence!=read(folder/'indoor_source_evidence.json'):raise ValueError('INDOOR_SOURCE_CATALOG')
    if {k:shape(v) for k,v in read(folder/'physical_points.json').items()}!=points or {k:shape(v) for k,v in read(folder/'physical_geometry.json').items()}!=geoms:raise ValueError('INDOOR_SOURCE_GEOMETRY')
    data={n:gpd.read_file(folder/'actual_routes.gpkg',layer=n) for n in gpd.list_layers(folder/'actual_routes.gpkg').name}
    if any(str(v.crs)!=crs for v in data.values()):raise ValueError('INDOOR_EXPORT_CRS')
    source=root/'g23_global_facility_civil_20261024/release'/folder.name
    premises=gpd.read_file(source/'actual_routes.gpkg',layer='all_premises');facts={r.uuid:dict(code=r.code,units=int(r.units)) for r in premises.itertuples()}
    budgets={};counts={}
    for label,s in [('old',seeds['old']),('new',read(folder/'solution.json'))]:
        view={'new_'+key:data[label+'_'+key] for key in ['shared_civil','pbo','bpe','chambers','building_services'] if label+'_'+key in data}
        layers=[data[label+'_complete_cables']]
        if label+'_colocated_cables' in data:layers.append(data[label+'_colocated_cables'])
        view['new_complete_cables']=gpd.GeoDataFrame(pd.concat(layers,ignore_index=True),crs=crs)
        budgets[label]=verify_exports(p,s,points,geoms,view,read(folder/(label+'_box_allocations.json')))
        network=read(folder/(label+'_indoor_network.json'));counts[label]=verify_indoor_network(p,s,network)
        assigned=Counter()
        for d in s['assignments']:
            modelsite=p['demands'][d]['building'];sourceid=p['indoor']['buildings'][modelsite]['source_uuid'];assigned[sourceid]+=p['demands'][d]['units']
        audit=audit_coverage(facts,dict(assigned),rooted_buildings=set(assigned),indoor_valid={v['source_uuid']:True for v in p['indoor']['buildings'].values()})
        if audit!=read(folder/(label+'_coverage_audit.json')):raise ValueError('INDOOR_IMB_DENOMINATOR')
        frame=data[label+'_all_IMB']
        if len(frame)!=len(premises) or frame.uuid.duplicated().any() or set(frame.uuid)!=set(premises.uuid):raise ValueError('INDOOR_IMB_DISPLAY_SET')
        oldpoints={r.uuid:r.geometry for r in premises.itertuples()}
        for row in frame.itertuples():
            if row.status!=audit['by_building'][row.uuid]['status'] or not row.geometry.equals_exact(oldpoints[row.uuid],1e-8) or int(row.units)!=facts[row.uuid]['units']:raise ValueError('INDOOR_IMB_DISPLAY_STATE')
    summary=read(folder/'comparison.json');original=read(source/'comparison.json')
    for label in ['old','new']:
        if budgets[label]!=summary[label+'_budget']:raise ValueError('INDOOR_REPORT_BUDGET')
        close(summary[label+'_total'],budgets[label]['total_cost']);close(summary[label+'_pbo'],counts[label]['boxes'])
    if budgets['new']!=read(folder/'budget.json'):raise ValueError('INDOOR_BUDGET_FILE')
    close(summary['saving_percent'],100*(budgets['old']['total_cost']-budgets['new']['total_cost'])/budgets['old']['total_cost'])
    close(summary['all_buildings'],len(premises));close(summary['all_units'],sum(x['units'] for x in facts.values()))
    close(summary['old_legacy_unadjusted_total'],original['old_total']);close(summary['manual_original_priced_subtotal_not_directly_comparable'],original['manual_comparison']['original_priced_subtotal'])
    if summary['policy']!=p['indoor'] or summary['same_engineering_old_new'] is not True or summary['manual_direct_savings_comparable'] is not False or summary['indoor_length_priced'] is not False:raise ValueError('INDOOR_MATCHED_SCOPE')
    result=dict(project=folder.name,status='PASS',source_floors_and_minimum_reserve='PASS',all_IMB_denominator='PASS',floor_span_and_private_shaft='PASS',actual_geometry_and_matched_cost='PASS',old=counts['old'],new=counts['new'],global_optimum_claimed=False,construction_grade=False)
    dump(folder/'independent_verification.json',result);return result


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('output',type=Path);ap.add_argument('--data-root',type=Path,required=True);a=ap.parse_args()
    results=[verify(a.output/n,a.data_root) for n in ['EJA02','PLAN','HCA02','HCA03'] if (a.output/n/'comparison.json').exists()]
    if not results:raise ValueError('INDOOR_NO_COMPLETED_PROJECT')
    dump(a.output/'independent_verification.json',results);print(results)
