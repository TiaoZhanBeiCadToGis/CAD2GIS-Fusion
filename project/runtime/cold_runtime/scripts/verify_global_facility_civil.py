"""Reconstruct source catalogue, quantities, positions and matched prices."""
import argparse,hashlib,json,math,sys
from pathlib import Path
import geopandas as gpd
from shapely.geometry import Point,LineString,shape
from shapely.ops import transform as transform_shape,unary_union
WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from cad2gis.design.echo.facility_optical import check_facility
from cad2gis.design.facility_catalog import facility_catalog
from cad2gis.design.echo.optical_models import OpticalProblem
from cad2gis.design.echo.projection import EchoProjection
from cad2gis.design.echo.models import EchoSolution
from cad2gis.design.echo.indoor_layers import checked_layouts
from cad2gis.design.echo.network import metric_transform


def read(p):return json.loads(p.read_text('utf-8'))
def close(a,b):
    if not math.isclose(float(a),float(b),rel_tol=1e-8,abs_tol=.001):raise ValueError('ARTIFACT_AMOUNT_OR_QUANTITY')


def verify_geometry(p,s,points,geometries,data):
    checked=check_facility(p,s)
    if checked['status']!='PASS':raise ValueError('ARTIFACT_DECISIONS')
    b=checked['budget'];carriers={c['carrier_id']:c for c in p['carriers']};arcs={a['arc_id']:a for a in p['arcs']}
    def route(start,keys):
        current=start;xy=[]
        for k in keys:
            c=carriers[k];coords=list(geometries[k].coords)
            if c['from_node']==current:current=c['to_node']
            elif c['to_node']==current:coords.reverse();current=c['from_node']
            else:raise ValueError('ARTIFACT_PATH')
            if xy and Point(xy[-1]).distance(Point(coords[0]))>1e-6:raise ValueError('ARTIFACT_PATH_GAP')
            xy+=coords if not xy else coords[1:]
        return LineString(xy) if len(xy)>1 else points[start]
    def same(actual,expected):
        if not actual.equals_exact(expected,1e-5):raise ValueError('ARTIFACT_GEOMETRY')
    cables=data['new_complete_cables'];civil=data['new_shared_civil'];pbo=data['new_pbo'];service=data['new_building_services']
    if len(cables)!=len(s['cables']) or set(cables.arc_id)!=set(s['cables']):raise ValueError('ARTIFACT_CABLE_SET')
    specs={v['spec_id']:v for v in p['cable_specs']}
    cable_cost=0.
    for row in cables.itertuples():
        a=arcs[row.arc_id];spec=specs[s['cables'][row.arc_id]]
        same(row.geometry,route(a['from_node'],a['carriers']));close(row.length_m,row.geometry.length)
        close(row.load,b['cable_loads'][row.arc_id]);close(row.capacity,spec['capacity'])
        if row.spec!=s['cables'][row.arc_id]:raise ValueError('ARTIFACT_CABLE_SPEC')
        cable_cost+=row.geometry.length*spec['cost']+p.get('cable_install_cost',0.)
    close(cable_cost,b['cable_cost'])
    if len(civil)!=len(b['selected_carriers']) or set(civil.carrier_id)!=set(b['selected_carriers']):raise ValueError('ARTIFACT_CIVIL_SET')
    for row in civil.itertuples():same(row.geometry,geometries[row.carrier_id])
    close(unary_union(civil.geometry).length,b['civil_m']);close(civil.length.sum(),b['civil_m'])
    if set(pbo.facility)!=set(s['pbos']):raise ValueError('ARTIFACT_PBO_SET')
    for f,k in s['pbos'].items():
        spec=next(v for v in p['facilities'][f]['specs'] if v['spec_id']==k);rows=pbo.loc[pbo.facility==f]
        if len(rows)!=spec['boxes']:raise ValueError('ARTIFACT_PBO_COUNT')
        close(rows.capacity.sum(),spec['capacity']);close(rows.reserve.sum(),spec['reserve'])
        close(rows.assigned.sum(),sum(p['demands'][d]['units'] for d,v in s['assignments'].items() if v==f))
        expected={v['box_id']:v for v in spec['box_layout']}
        if len(expected)!=len(rows) or set(rows.box_id)!=set(expected):raise ValueError('ARTIFACT_PBO_IDENTITIES')
        for row in rows.itertuples():
            box=expected[row.box_id];close(row.capacity,box['capacity']);close(row.reserve,box['reserve']);close(row.assigned,sum(box['allocations'].values()))
            if 'source_group' in p['facilities'][f] and row.building!=p['facilities'][f]['source_group']:raise ValueError('ARTIFACT_PBO_BUILDING')
        for geom in rows.geometry:same(geom,points[p['facilities'][f]['node']])
    options={(a['group'],a['facility']):a for a in p['assignments']}
    if len(service)!=len(s['assignments']) or set(service.building)!=set(s['assignments']):raise ValueError('ARTIFACT_SERVICE_SET')
    for row in service.itertuples():
        f=s['assignments'][row.building]
        if row.facility!=f:raise ValueError('ARTIFACT_SERVICE_FACILITY')
        a=options[row.building,f];same(row.geometry,route(p['facilities'][f]['node'],a['carriers']));close(row.length_m,row.geometry.length);close(row.units,p['demands'][row.building]['units'])
    for key,expected in [('new_bpe',set(s['devices'])),('new_chambers',set(b['chambers']))]:
        rows=data.get(key)
        if rows is None:
            if expected:raise ValueError('ARTIFACT_DEVICE_MISSING')
            continue
        if len(rows)!=len(expected) or set(rows.node)!=expected:raise ValueError('ARTIFACT_DEVICE_SET')
        for row in rows.itertuples():same(row.geometry,points[row.node])
        if key=='new_bpe':
            if any(row.spec!=s['devices'][row.node] for row in rows.itertuples()):raise ValueError('ARTIFACT_BPE_SPEC')
    return dict(status='PASS',actual_cables='PASS',civil_union='PASS',pbo_and_services='PASS',supports='PASS',budget=b)


def verify_project(folder):
    p=read(folder/'problem.json');s=read(folder/'solution.json');summary=read(folder/'comparison.json');pins=read(folder/'source_hashes.json')
    if any(hashlib.sha256(Path(path).read_bytes()).hexdigest()!=h for path,h in pins.items()):raise ValueError('ARTIFACT_SOURCE_CHANGED')
    source=next(Path(path).parent for path in pins if path.endswith('joint-problem.json') and 'g22_survey_shared_civil_20261024_final' in path)
    optical=OpticalProblem.model_validate(read(source/'joint-problem.json'));projection=EchoProjection.model_validate(read(source/'rebuilt-projection.json'))
    carrier=EchoSolution.model_validate(read(source/'g20-carrier-solution.json'));checked_layouts(projection,carrier)
    rates={v['item']:v['rate_mad_ht'] for v in read(source/'price_catalog.json')};layouts={}
    for d,plan in projection.indoor_plans.items():
        order=[carrier.devices[d],*sorted(set(plan.layouts)-{carrier.devices[d]})];layouts[d]=[]
        for k in order:
            v=plan.layouts[k];layouts[d].append(dict(spec_id=k,capacity=sum(b.capacity for b in v.boxes),reserve=sum(b.reserve for b in v.boxes),
                cost=sum(rates['PBO12' if b.capacity<=12 else 'PBO24'] for b in v.boxes),boxes=len(v.boxes),box_layout=[b.to_record() for b in v.boxes]))
    if layouts!=read(folder/'layout-options.json'):raise ValueError('ARTIFACT_INDOOR_SOURCE')
    old=read(source/'baseline.json')['solution'];name=summary['project'];limit=35. if name in {'EJA02','HCA02'} else 60.
    rebuilt,oldseed=facility_catalog(optical,layouts,max_service_m=limit,drop_per_unit_m=1.7,chamber_each=5952.38,devices=old['devices'],cables=old['cables'])
    # Pending prose is not part of decisions, but every generative numeric field is bound.
    if {k:v for k,v in rebuilt.items() if k!='pending'}!={k:v for k,v in p.items() if k!='pending'}:raise ValueError('ARTIFACT_SOURCE_CATALOG')
    if oldseed!=read(folder/'old-solution.json'):raise ValueError('ARTIFACT_OLD_BASELINE')
    routing=EchoProjection.model_validate(read(source/'routing-catalog-projection.json'));tf=metric_transform(routing.source_crs,optical.rules.metric_crs)
    points={n:transform_shape(tf.transform,shape(g.to_record())) for n,g in routing.points.items()}
    geometries={c['carrier_id']:transform_shape(tf.transform,shape(routing.routes[c['carrier_id']].geometry.to_record())) for c in p['carriers']}
    gp=folder/'actual_routes.gpkg';data={n:gpd.read_file(gp,layer=n) for n in gpd.list_layers(gp).name}
    if any(str(v.crs)!=optical.rules.metric_crs for v in data.values()):raise ValueError('ARTIFACT_CRS')
    geometry=verify_geometry(p,s,points,geometries,data);b=geometry.pop('budget');oldbudget=check_facility(p,oldseed)['budget']
    if b!=read(folder/'budget.json'):raise ValueError('ARTIFACT_BUDGET')
    close(summary['old_total'],oldbudget['total_cost']);close(summary['new_total'],b['total_cost'])
    close(summary['saving_percent'],100*(oldbudget['total_cost']-b['total_cost'])/oldbudget['total_cost'])
    close(summary['old_bpe'],len(oldseed['devices']));close(summary['new_bpe'],len(s['devices']));close(summary['new_pbo'],len(data['new_pbo']))
    close(summary['prior_bpe'],len(read(source/'joint-result.json')['solution']['devices']))
    if summary['new_total']>summary['old_total']+.001:raise ValueError('ARTIFACT_WORSE_THAN_BASELINE')
    if summary['bpe_added']!=sorted(set(s['devices'])-set(oldseed['devices'])) or summary['bpe_removed']!=sorted(set(oldseed['devices'])-set(s['devices'])):raise ValueError('ARTIFACT_BPE_CHANGE')
    for layer in ['all_premises','survey_root','old_shared_civil','old_complete_cables','old_bpe','old_chambers','unchanged_pbo']:
        original=gpd.read_file(source/'actual_routes.gpkg',layer=layer)
        if not data[layer].equals(original):raise ValueError('ARTIFACT_OLD_LAYER:'+layer)
    manual=Path(next(path for path in pins if path.endswith('actual_routes.gpkg') and 'morocco_shared_civil_' in path))
    for layer in ['original_outdoor_cables','original_shared_civil','source_SITE','source_BOITE','source_IMB']:
        f=gpd.read_file(manual,layer=layer).to_crs(optical.rules.metric_crs)
        if not data['manual_'+layer].equals(f):raise ValueError('ARTIFACT_MANUAL_LAYER')
    result=dict(project=name,status='PASS',source_reconstruction='PASS',old_and_manual_layers='PASS',geometry=geometry,mathematical_capacity_reserve='PASS',financial_reconstruction='PASS',construction_grade=False)
    (folder/'independent_verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');return result


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('output',type=Path);a=ap.parse_args();results=[]
    for n in ['PLAN','EJA02','HCA02','HCA03']:
        if (a.output/n/'comparison.json').exists():results.append(verify_project(a.output/n))
    if not results:raise ValueError('NO_COMPLETED_PROJECT')
    (a.output/'independent_verification.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(results,ensure_ascii=False,indent=2))
