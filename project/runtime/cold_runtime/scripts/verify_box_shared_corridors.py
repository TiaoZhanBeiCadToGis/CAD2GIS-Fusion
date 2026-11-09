"""Reconstruct survey-derived catalogue, actual allocations and financial bill."""
import argparse,json,math,sys
from pathlib import Path
from collections import Counter,defaultdict
import geopandas as gpd
from shapely.geometry import shape,Point,LineString
from shapely.ops import unary_union
WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from scripts.research_box_shared_corridors import construct,read,dump,sha
from cad2gis.design.box_shared import single_box_catalog
from cad2gis.design.echo.facility_optical import check_facility


def close(a,b):
    if not math.isclose(float(a),float(b),abs_tol=.001,rel_tol=1e-9):raise ValueError('BOX_ARTIFACT_QUANTITY')


def verify_exports(p,s,points,geometries,data,allocations):
    checked=check_facility(p,s)
    if checked['status']!='PASS':raise ValueError('BOX_ARTIFACT_DECISIONS')
    budget=checked['budget'];fs=p['facilities'];ds=p['demands'];cs={c['carrier_id']:c for c in p['carriers']};arcs={a['arc_id']:a for a in p['arcs']}
    def route(start,keys):
        current=start;xy=[]
        for k in keys:
            c=cs[k];coords=list(geometries[k].coords)
            if c['from_node']==current:current=c['to_node']
            elif c['to_node']==current:coords.reverse();current=c['from_node']
            else:raise ValueError('BOX_ARTIFACT_PATH')
            if xy and Point(xy[-1]).distance(Point(coords[0]))>1e-6:raise ValueError('BOX_ARTIFACT_GAP')
            xy+=coords if not xy else coords[1:]
        return LineString(xy) if len(xy)>1 else points[start]
    def same(actual,expected):
        if not actual.equals_exact(expected,1e-5):raise ValueError('BOX_ARTIFACT_GEOMETRY')
    civil=data['new_shared_civil'];cables=data['new_complete_cables'];pbos=data['new_pbo'];services=data['new_building_services'];specs={s['spec_id']:s for s in p['cable_specs']}
    if len(civil)!=len(budget['selected_carriers']) or set(civil.carrier_id)!=set(budget['selected_carriers']):raise ValueError('BOX_ARTIFACT_CIVIL_SET')
    for row in civil.itertuples():same(row.geometry,geometries[row.carrier_id]);close(row.length_m,row.geometry.length)
    close(unary_union(civil.geometry).length,budget['civil_m']);close(civil.length.sum(),budget['civil_m'])
    if len(cables)!=len(s['cables']) or set(cables.arc_id)!=set(s['cables']):raise ValueError('BOX_ARTIFACT_CABLE_SET')
    for row in cables.itertuples():
        a=arcs[row.arc_id];same(row.geometry,route(a['from_node'],a['carriers']));close(row.length_m,row.geometry.length)
        close(row.load,budget['cable_loads'][row.arc_id]);close(row.capacity,specs[s['cables'][row.arc_id]]['capacity'])
        if row.spec!=s['cables'][row.arc_id] or row.from_node!=a['from_node'] or row.to_node!=a['to_node']:raise ValueError('BOX_ARTIFACT_CABLE_SPEC')
    options={(a['group'],a['facility']):a for a in p['assignments']}
    if len(services)!=len(ds) or set(services.atom)!=set(ds):raise ValueError('BOX_ARTIFACT_SERVICE_SET')
    for row in services.itertuples():
        d=ds[row.atom];f=s['assignments'][row.atom];a=options[row.atom,f]
        if row.facility!=f or row.building!=d['building'] or row.level!=d['level']:raise ValueError('BOX_ARTIFACT_SERVICE_IDENTITY')
        same(row.geometry,route(fs[f]['node'],a['carriers']));close(row.length_m,a['length_m']);close(row.units,d['units']);close(row.minimum_reserve,d['reserve'])
    if set(pbos.facility)!=set(s['pbos']):raise ValueError('BOX_ARTIFACT_PBO_SET')
    grouped=defaultdict(list)
    for row in allocations:
        d=row['atom'];f=s['assignments'].get(d)
        if f!=row['facility'] or row['building']!=ds[d]['building'] or row['level']!=ds[d]['level'] or type(row['units']) is not int or row['units']<=0:raise ValueError('BOX_ARTIFACT_ALLOCATION_IDENTITY')
        if fs[f]['kind']=='SINGLE_BOX':
            if row.get('minimum_reserve')!=ds[d]['reserve']:raise ValueError('BOX_ARTIFACT_ALLOCATION_RESERVE')
        if fs[f]['kind']=='LEGACY_BANK' or 'source_box' in row:
            if row.get('source_box')!=ds[d]['source_box']:raise ValueError('BOX_ARTIFACT_SOURCE_BOX')
        grouped[f,row['box_id']].append(row)
    atomunits=Counter()
    for row in allocations:atomunits[row['atom']]+=row['units']
    if dict(atomunits)!={d:v['units'] for d,v in ds.items()}:raise ValueError('BOX_ARTIFACT_ALLOCATION_CONSERVATION')
    if set(grouped)!={(row.facility,row.box_id) for row in pbos.itertuples()}:raise ValueError('BOX_ARTIFACT_ALLOCATION_BOX_SET')
    for f,k in s['pbos'].items():
        v=fs[f];spec=next(x for x in v['specs'] if x['spec_id']==k);rows=pbos.loc[pbos.facility==f]
        if len(rows)!=spec['boxes'] or rows.box_id.duplicated().any():raise ValueError('BOX_ARTIFACT_BOX_COUNT')
        vals=[d for d,ff in s['assignments'].items() if ff==f]
        if v['kind']=='LEGACY_BANK':expected={b['box_id']:b for b in spec['box_layout']}
        else:
            expected={f:dict(capacity=spec['capacity'],reserve=max(spec['reserve'],sum(ds[d]['reserve'] for d in vals)),allocations=None)}
        if set(rows.box_id)!=set(expected):raise ValueError('BOX_ARTIFACT_BOX_ID')
        required=max(sum(b['reserve'] for b in expected.values()),sum(ds[d]['reserve'] for d in vals))
        if not math.isclose(float(rows.reserve.sum()),required,abs_tol=1e-8,rel_tol=0):raise ValueError('BOX_ARTIFACT_LEGACY_RESERVE')
        for row in rows.itertuples():
            b=expected[row.box_id];close(row.capacity,b['capacity']);same(row.geometry,points[v['node']])
            if not float(row.reserve).is_integer():raise ValueError('BOX_ARTIFACT_INTEGER_RESERVE')
            if v['kind']=='LEGACY_BANK':
                if row.reserve<b['reserve']:raise ValueError('BOX_ARTIFACT_LEGACY_RESERVE')
            else:close(row.reserve,b['reserve'])
            allocated=grouped[f,row.box_id];close(row.assigned,sum(x['units'] for x in allocated))
            if row.assigned+row.reserve>row.capacity:raise ValueError('BOX_ARTIFACT_BOX_CAPACITY')
            if b['allocations'] is not None:
                levels=Counter()
                for a in allocated:levels[a['level']]+=a['units']
                if dict(levels)!=b['allocations']:raise ValueError('BOX_ARTIFACT_BOX_LEVELS')
            buildings='|'.join(sorted({ds[a['atom']]['building'] for a in allocated}))
            if row.building!=buildings or row.placement!=v['placement']:raise ValueError('BOX_ARTIFACT_BOX_BUILDING')
    for layer,expected in [('new_bpe',set(s['devices'])),('new_chambers',set(budget['chambers']))]:
        frame=data.get(layer)
        if frame is None:
            if expected:raise ValueError('BOX_ARTIFACT_SUPPORT_MISSING')
            continue
        if len(frame)!=len(expected) or set(frame.node)!=expected:raise ValueError('BOX_ARTIFACT_SUPPORT_SET')
        for row in frame.itertuples():
            same(row.geometry,points[row.node])
            if layer=='new_bpe' and row.spec!=s['devices'][row.node]:raise ValueError('BOX_ARTIFACT_BPE_SPEC')
    return budget


def verify_statistics(p,s,summary,budget,meta,*,old,prior):
    ds=p['demands'];fs=p['facilities'];oldbudget=check_facility(p,old)['budget'];priorbudget=check_facility(p,prior)['budget']
    boxes=lambda solution:sum(next(x for x in fs[f]['specs'] if x['spec_id']==k)['boxes'] for f,k in solution['pbos'].items())
    expected=dict(new_total=budget['total_cost'],old_total=oldbudget['total_cost'],prior_shared_total=priorbudget['total_cost'],
        saving_percent=100*(oldbudget['total_cost']-budget['total_cost'])/oldbudget['total_cost'],
        saving_vs_g23_percent=100*(priorbudget['total_cost']-budget['total_cost'])/priorbudget['total_cost'],
        new_pbo=boxes(s),old_pbo=boxes(old),new_bpe=len(s['devices']),old_bpe=len(old['devices']),prior_bpe=len(prior['devices']),
        single_boxes=sum(fs[f]['kind']=='SINGLE_BOX' for f in s['pbos']),
        shared_cross_building_boxes=sum(len({ds[d]['building'] for d,ff in s['assignments'].items() if ff==f})>1 for f in s['pbos']),
        service_atoms=len(ds),units=sum(d['units'] for d in ds.values()),coverage_buildings=len({d['building'] for d in ds.values()}),
        new_corridor_links=meta['accepted_links'],root_candidate_degree=meta['root_degree_after'],
        relocated_building_banks=len({ds[d]['building'] for d,f in s['assignments'].items() if fs[f]['node']!=ds[d]['node']}))
    for k,v in expected.items():close(summary[k],v)
    if summary['new_budget']!=budget or summary['old_budget']!=oldbudget:raise ValueError('BOX_ARTIFACT_REPORT_BUDGET')
    if summary['bpe_added']!=sorted(set(s['devices'])-set(old['devices'])) or summary['bpe_removed']!=sorted(set(old['devices'])-set(s['devices'])):raise ValueError('BOX_ARTIFACT_REPORT_BPE')


def verify_reference_scope(summary,source):
    for key in ['manual_comparison','blocked_buildings','blocked_units','coverage_buildings','units']:
        if summary[key]!=source[key]:raise ValueError('BOX_ARTIFACT_REFERENCE_SCOPE')


def verify(folder):
    pins=read(folder/'source_hashes.json')
    if any(sha(Path(k))!=v for k,v in pins.items()):raise ValueError('BOX_SOURCE_CHANGED')
    source=Path(next(k for k in pins if k.endswith('problem.json'))).parent
    base,expanded,old,prior,pts,geoms,meta,crs=construct(source);name=folder.name
    q,seeds=single_box_catalog(expanded,{'old':old,'prior':prior},box12_cost=290.,box24_cost=380.,max_service_m=60. if name in {'PLAN','HCA03'} else 35.)
    p=read(folder/'problem.json');s=read(folder/'solution.json');summary=read(folder/'comparison.json')
    if p!=q or seeds['old']!=read(folder/'old-solution.json') or json.loads(json.dumps(meta))!=read(folder/'corridors.json'):raise ValueError('BOX_CATALOG_SOURCE_BINDING')
    # Independent demand/floor/reserve reconstruction from old checked layout.
    for building,old_d in base['demands'].items():
        vals=[v for v in p['demands'].values() if v['building']==building]
        close(sum(v['units'] for v in vals),old_d['units']);close(sum(v['reserve'] for v in vals),old_d['reserve'])
        f=old['assignments'][building];sp=old['pbos'][f];layout=next(x for x in base['facilities'][f]['specs'] if x['spec_id']==sp)
        original=Counter();rebuilt=Counter()
        for box in layout['box_layout']:
            for level,units in box['allocations'].items():original[level]+=units
        for d in vals:rebuilt[d['level']]+=d['units']
        if original!=rebuilt:raise ValueError('BOX_FLOOR_CONSERVATION')
    data={n:gpd.read_file(folder/'actual_routes.gpkg',layer=n) for n in gpd.list_layers(folder/'actual_routes.gpkg').name}
    if any(str(v.crs)!=crs for v in data.values()):raise ValueError('BOX_ARTIFACT_CRS')
    b=verify_exports(p,s,pts,geoms,data,read(folder/'box_allocations.json'))
    verify_statistics(p,s,summary,b,meta,old=seeds['old'],prior=seeds['prior'])
    verify_reference_scope(summary,read(source/'comparison.json'))
    if b!=read(folder/'budget.json'):raise ValueError('BOX_BUDGET_RECONSTRUCTION')
    for key,seed in [('old_total',seeds['old']),('prior_shared_total',seeds['prior'])]:close(summary[key],check_facility(q,seed)['budget']['total_cost'])
    close(summary['new_total'],b['total_cost']);close(summary['new_pbo'],len(data['new_pbo']));close(summary['new_bpe'],len(s['devices']))
    close(summary['saving_percent'],100*(summary['old_total']-summary['new_total'])/summary['old_total'])
    if b['total_cost']>summary['prior_shared_total']+.001:raise ValueError('BOX_FALLBACK_COST')
    for layer in data:
        if layer.startswith('manual_') or layer.startswith('old_') or layer in {'all_premises','survey_root','unchanged_pbo','context_roads','context_buildings','indoor_schematic_feeds'}:
            if not data[layer].equals(gpd.read_file(source/'actual_routes.gpkg',layer=layer)):raise ValueError('BOX_REFERENCE_LAYER_CHANGED')
    result=dict(project=name,status='PASS',source_catalog='PASS',demand_floor_and_reserve_conservation='PASS',rooted_optical_capacity='PASS',individual_box_allocations='PASS',actual_geometry_and_shared_civil='PASS',matched_cost='PASS',manual_generation_input=False,construction_grade=False)
    dump(folder/'independent_verification.json',result);return result


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('output',type=Path);a=ap.parse_args();results=[]
    for n in ['PLAN','EJA02','HCA02','HCA03']:
        if (a.output/n/'comparison.json').exists():results.append(verify(a.output/n))
    if not results:raise ValueError('NO_COMPLETED_PROJECT')
    dump(a.output/'independent_verification.json',results);print(results)
