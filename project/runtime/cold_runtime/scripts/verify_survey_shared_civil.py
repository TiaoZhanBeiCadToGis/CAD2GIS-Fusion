"""Independent exported geometry/quantity/budget reconciliation, not solver flags."""
import argparse,csv,hashlib,json,math,sys
from collections import Counter
from pathlib import Path

import geopandas as gpd
from shapely.geometry import shape
from shapely.ops import transform,unary_union

WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from cad2gis.scene.models import EngineeringPackage,fingerprint
from cad2gis.design.echo.projection import EchoProjection
from cad2gis.design.echo.optical_models import OpticalProblem,OpticalSolution
from cad2gis.design.echo.optical_verify import verify_optical
from cad2gis.design.echo.network import metric_transform
from cad2gis.design.echo.projection import project_echo
from cad2gis.design.echo.strategy_models import StrategyFamily
from cad2gis.design.echo.strategy_profiles import make_strategy_family
from cad2gis.design.echo.models import EchoSolution
from cad2gis.design.echo.oracle import verify_echo
from cad2gis.design.echo.indoor_layers import checked_layouts
from cad2gis.design.survey_shared_civil import complete_cable_geometry,survey_only,augment_shared_branches,expand_survey_catalog


def close(a,b):
    if not math.isclose(a,b,abs_tol=1e-4,rel_tol=1e-8):raise ValueError(f'ARTIFACT_QUANTITY_OR_COST:{a}!={b}')


def verify_geometry_budget(projection,problem,seed,cables,civil,*,chamber_each):
    solution=OpticalSolution.model_validate(seed['solution']);check=verify_optical(problem,solution)
    if check.status!='PASS':raise ValueError('ARTIFACT_OPTICAL:'+','.join(check.conflicts))
    cs={s.spec_id:s for s in problem.rules.cable_specs};bs={s.spec_id:s for s in problem.rules.branch_specs}
    arcs={a.arc_id:a for a in problem.arcs};carriers={c.carrier_id:c for c in problem.carriers}
    if len(cables)!=len(solution.cables) or set(cables.arc_id)!=set(solution.cables):raise ValueError('ARTIFACT_CABLE_SET')
    expected_used={cid for a in solution.cables for cid in arcs[a].carriers}
    if len(civil)!=len(expected_used) or set(civil.carrier_id)!=expected_used:raise ValueError('ARTIFACT_CIVIL_SET')
    cable_m=0.;cable_cost=0.
    for row in cables.itertuples():
        spec=solution.cables[row.arc_id]
        expected=complete_cable_geometry(projection,problem,row.arc_id)
        if not row.geometry.equals_exact(expected,.00001):raise ValueError('ARTIFACT_CABLE_GEOMETRY')
        if row.spec!=spec or row.load!=check.cable_loads[row.arc_id]:raise ValueError('ARTIFACT_CABLE_SPEC_OR_LOAD')
        close(row.length_m,row.geometry.length);close(row.amount_mad_ht,row.geometry.length*cs[spec].cost)
        cable_m+=row.geometry.length;cable_cost+=row.geometry.length*cs[spec].cost+problem.rules.cable_install_cost
    tf=metric_transform(projection.source_crs,problem.rules.metric_crs);degree=Counter();civil_cost=0.
    for row in civil.itertuples():
        c=carriers[row.carrier_id];expected=transform(tf.transform,shape(projection.routes[c.carrier_id].geometry.to_record()))
        if not row.geometry.equals_exact(expected,.00001):raise ValueError('ARTIFACT_CIVIL_GEOMETRY')
        close(row.geometry.length,c.length_m);civil_cost+=c.fixed_cost;degree.update([c.from_node,c.to_node])
    civil_m=unary_union(list(civil.geometry)).length
    close(civil_m,sum(carriers[c].length_m for c in expected_used))
    chambers=sorted(({n for n,d in degree.items() if d>=3}|set(solution.devices))-{problem.root})
    device_cost=sum(bs[s].cost for s in solution.devices.values());pit_cost=len(chambers)*chamber_each
    budget=seed['budget']
    for k,v in dict(civil_m=civil_m,cable_m=cable_m,civil_cost=civil_cost,cable_cost=cable_cost,
        bpe_cost=device_cost,chamber_cost=pit_cost,total_cost=civil_cost+cable_cost+device_cost+pit_cost).items():close(v,budget[k])
    if set(budget['selected_carriers'])!=expected_used or budget['chambers']!=chambers:raise ValueError('ARTIFACT_USAGE_OR_CHAMBERS')
    return dict(status='PASS',civil_m=civil_m,cable_m=cable_m,total_without_pbo=budget['total_cost'])


def verify_preserved_baseline(old_problem,old_solution,problem,baseline):
    if verify_optical(old_problem,old_solution).status!='PASS':raise ValueError('PINNED_BASELINE_INVALID')
    for key in ['root','demands','rules','fixed_branches','fixed_cables','fixed_cable_loads']:
        if getattr(old_problem,key)!=getattr(problem,key):raise ValueError('BASELINE_SCOPE_CHANGED:'+key)
    s=OpticalSolution.model_validate(baseline['solution'])
    arcs={a.arc_id:a for a in problem.arcs}
    if any(arcs.get(a.arc_id)!=a for a in old_problem.arcs):raise ValueError('BASELINE_ARC_CHANGED')
    if (s.devices!=old_solution.devices or s.cables!=old_solution.cables or s.cable_loads!=old_solution.cable_loads):
        raise ValueError('BASELINE_DECISIONS_CHANGED')


def comparison_values(old,joint,*,pbo_count,pbo_cost):
    b=old['budget'];j=joint['budget'];total=b['total_cost']+pbo_cost
    result=dict(old_total_mad_ht=total,joint_total_mad_ht=j['total_cost']+pbo_cost,
        saving_mad_ht=b['total_cost']-j['total_cost'],saving_percent=100*(b['total_cost']-j['total_cost'])/total,
        old_no_chambers_subtotal=b['total_cost']-b['chamber_cost']+pbo_cost,
        joint_no_chambers_subtotal=j['total_cost']-j['chamber_cost']+pbo_cost,
        unchanged_pbo_count=pbo_count,unchanged_pbo_cost=pbo_cost)
    for label,seed in [('old',old),('joint',joint)]:
        result[label+'_civil_m']=seed['budget']['civil_m'];result[label+'_cable_m']=seed['budget']['cable_m']
        result[label+'_bpe']=len(seed['solution']['devices']);result[label+'_chambers']=len(seed['budget']['chambers'])
        result[label+'_semantic_digest']=fingerprint(dict(devices=seed['solution']['devices'],cables=seed['solution']['cables']))
    result['old_candidate_retained']=result['old_semantic_digest']==result['joint_semantic_digest']
    return result


def verify_comparison_fields(summary,old,joint,*,pbo_count,pbo_cost):
    for k,v in comparison_values(old,joint,pbo_count=pbo_count,pbo_cost=pbo_cost).items():
        if k not in summary:raise ValueError('COMPARISON_FIELD_MISSING:'+k)
        if isinstance(v,(int,float)) and not isinstance(v,bool):close(v,summary[k])
        elif summary[k]!=v:raise ValueError('COMPARISON_FIELD_CHANGED:'+k)


def verify_source_lineage(folder):
    """Rebuild from the actual hash-pinned sources, not a green exported flag."""
    load=lambda p:json.loads(Path(p).read_text('utf-8'));pins=load(folder/'source_hashes.json')
    paths=[Path(p) for p in pins]
    def one(filename,parent=None):
        matches=[p for p in paths if p.name==filename and (parent is None or parent in p.parts)]
        if len(matches)!=1:raise ValueError('PINNED_LINEAGE_AMBIGUOUS:'+filename)
        return matches[0]
    raw=EngineeringPackage.model_validate(load(one('input-package.json')));survey=survey_only(raw)
    if fingerprint(survey)!=fingerprint(load(folder/'survey-input.json')):raise ValueError('SANITIZED_INPUT_SNAPSHOT_CHANGED')
    name=folder.name;family=StrategyFamily.model_validate(load(one('family.json')))
    if name=='EJA02':family=make_strategy_family(family.base_policy,family.base_network,family.rules)
    profile='CONSTRUCTION' if name=='HCA02' else 'ECONOMY';cfg=family.profiles[profile]
    projection=project_echo(survey,cfg.policy,network=cfg.network)
    pinned=EchoProjection.model_validate(load(one('carrier-projection.json')))
    if fingerprint(projection)!=fingerprint(pinned) or fingerprint(projection)!=fingerprint(load(folder/'rebuilt-projection.json')):
        raise ValueError('SOURCE_PROJECTION_SNAPSHOT_CHANGED')
    carrier=EchoSolution.model_validate(load(one('carrier-solution.json')))
    if verify_echo(projection.problem,carrier,controls=projection.flow_controls).status!='PASS':raise ValueError('SOURCE_CARRIER_INVALID')
    if fingerprint(carrier)!=fingerprint(load(folder/'g20-carrier-solution.json')):raise ValueError('SOURCE_CARRIER_SNAPSHOT_CHANGED')
    old_problem=OpticalProblem.model_validate(load(one('problem.json','morocco_cost_comparison_20261024')))
    old_solution=OpticalSolution.model_validate(load(one('solution.json','morocco_cost_comparison_20261024')))
    if fingerprint(old_problem)!=fingerprint(load(folder/'old-priced-problem.json')) or fingerprint(old_solution)!=fingerprint(load(folder/'old-priced-solution.json')):
        raise ValueError('PRICED_SOURCE_SNAPSHOT_CHANGED')
    original_prices=load(one('price_catalog.json'))
    if original_prices!=load(folder/'price_catalog.json'):raise ValueError('PRICE_SNAPSHOT_CHANGED')
    routing,audit=augment_shared_branches(projection,old_problem,survey,max_lead_m=cfg.network.physical_access.max_lead_m)
    if fingerprint(routing)!=fingerprint(load(folder/'routing-catalog-projection.json')) or audit!=load(folder/'shared-branch-candidates.json'):
        raise ValueError('DERIVED_ROUTING_CATALOG_CHANGED')
    rates={r['item']:r['rate_mad_ht'] for r in original_prices}
    civil=rates['DUCT_110_CONCRETE']+.32*rates['EXCAVATION_PROXY']+(.32-.04-math.pi*.11**2/4)*rates['SAND_BACKFILL']
    expected=expand_survey_catalog(routing,old_problem,civil_per_m=civil)
    actual=OpticalProblem.model_validate(load(folder/'joint-problem.json'))
    for key in ['source_digest','root','nodes','demands','rules','carriers','candidate_branches','fixed_branches','fixed_cables','fixed_cable_loads']:
        if getattr(expected,key)!=getattr(actual,key):raise ValueError('JOINT_SOURCE_BINDING:'+key)
    actual_arcs={a.arc_id:a for a in actual.arcs}
    if any(actual_arcs.get(a.arc_id)!=a for a in expected.arcs):raise ValueError('ORIGINAL_CATALOG_PATH_CHANGED_OR_REMOVED')
    verify_preserved_baseline(old_problem,old_solution,actual,load(folder/'baseline.json'))
    return dict(status='PASS',survey=survey,projection=projection,carrier=carrier,pinned_paths=paths)


def verify_point_layer(gpkg,layer,expected):
    names=set(gpd.list_layers(gpkg).name)
    if not expected:
        if layer in names and len(gpd.read_file(gpkg,layer=layer)):raise ValueError('UNEXPECTED_MAP_LAYER:'+layer)
        return
    rows=gpd.read_file(gpkg,layer=layer)
    if len(rows)!=len(expected) or set(rows.node)!=set(expected):raise ValueError('MAP_POINT_IDENTITIES:'+layer)
    for row in rows.itertuples():
        if row.geometry.distance(expected[row.node])>1e-5:raise ValueError('MAP_POINT_GEOMETRY:'+layer)


def verify_indoor_map(gpkg,lineage,metric_crs):
    projection=lineage['projection'];carrier=lineage['carrier'];layouts=checked_layouts(projection,carrier)
    tf=metric_transform(projection.source_crs,metric_crs);expected={};feeds={}
    for site,layout in layouts.items():
        spatial=projection.indoor_spatial[site].layouts[carrier.devices[site]];building=str(projection.indoor_plans[site].building_uuid)
        for b in layout.boxes:expected[site,b.box_id]=(building,b,transform(tf.transform,shape(spatial.nodes[b.box_id].to_record())))
        for key,feed in spatial.feeds.items():feeds[building,key]=transform(tf.transform,shape(feed.geometry.to_record()))
    rows=gpd.read_file(gpkg,layer='unchanged_pbo')
    if len(rows)!=len(expected) or {(r.site,r.box_id) for r in rows.itertuples()}!=set(expected):raise ValueError('PBO_MAP_IDENTITIES')
    for row in rows.itertuples():
        building,b,geom=expected[row.site,row.box_id]
        if (row.building_uuid!=building or row.capacity!=b.capacity or row.reserve!=b.reserve or row.demand!=sum(b.allocations.values())
            or row.geometry.distance(geom)>1e-5):raise ValueError('PBO_MAP_SOURCE_BINDING')
    lines=gpd.read_file(gpkg,layer='indoor_schematic_feeds')
    if len(lines)!=len(feeds) or {(r.building_uuid,r.box_id) for r in lines.itertuples()}!=set(feeds):raise ValueError('INDOOR_FEED_IDENTITIES')
    if any(not r.geometry.equals_exact(feeds[r.building_uuid,r.box_id],1e-5) for r in lines.itertuples()):raise ValueError('INDOOR_FEED_GEOMETRY')
    return 'PASS'


def verify_premise_and_corridor_maps(gpkg,lineage,routing,problem,summary):
    source=lineage['survey']
    if summary['project']=='HCA03':
        originals=[p for p in lineage['pinned_paths'] if p.name=='package.json']
        if len(originals)!=1:raise ValueError('FULL_SURVEY_FOR_BLOCKED_SCOPE_MISSING')
        source=survey_only(EngineeringPackage.model_validate_json(originals[0].read_text('utf-8')))
    tf=metric_transform(source.manifest.project_crs,problem.rules.metric_crs)
    expected={str(o.fw_uuid):o for o in source.objects if o.object_type=='IMB'}
    connected={str(o.fw_uuid) for o in lineage['survey'].objects if o.object_type=='IMB'}
    rows=gpd.read_file(gpkg,layer='all_premises')
    if len(rows)!=len(expected) or set(rows.uuid)!=set(expected):raise ValueError('PREMISE_MAP_IDENTITIES')
    blocked_units=0;blocked_count=0
    for row in rows.itertuples():
        o=expected[row.uuid];status='CANDIDATE_CONNECTED' if row.uuid in connected else 'BLOCKED_PENDING_EVIDENCE'
        if (row.code!=o.code or row.units!=int(o.properties['NB_LOC_TOT']) or row.status!=status
                or row.geometry.distance(transform(tf.transform,shape(o.geometry.to_record())))>1e-5):raise ValueError('PREMISE_MAP_SOURCE_BINDING')
        if row.uuid not in connected:blocked_count+=1;blocked_units+=row.units
    close(summary['blocked_buildings'],blocked_count);close(summary['blocked_units'],blocked_units)
    close(summary['premises'],len(connected));close(summary['demand_units'],sum(problem.demands.values()))
    for layer,keys in [('legacy_g20_carriers',set(lineage['carrier'].corridors)),('all_g20_candidate_corridors',set(routing.routes))]:
        lines=gpd.read_file(gpkg,layer=layer)
        if len(lines)!=len(keys) or set(lines.carrier_id)!=keys:raise ValueError('SOURCE_CORRIDOR_MAP_SET')
        for row in lines.itertuples():
            geom=transform(tf.transform,shape(routing.routes[row.carrier_id].geometry.to_record()))
            if not row.geometry.equals_exact(geom,1e-5):raise ValueError('SOURCE_CORRIDOR_MAP_GEOMETRY')
    close(summary['all_candidate_corridors'],len(problem.carriers))
    close(summary['legacy_selected_corridors'],len(lineage['carrier'].corridors))
    return 'PASS'


def verify_project(folder):
    load=lambda fn:json.loads((folder/fn).read_text('utf-8'))
    for path,digest in load('source_hashes.json').items():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest()!=digest:raise ValueError('SOURCE_HASH_CHANGED:'+path)
    lineage=verify_source_lineage(folder)
    survey=EngineeringPackage.model_validate(load('survey-input.json'))
    if any(o.state!='FACT' or o.object_type not in {'SITE','IMB'} for o in survey.objects):raise ValueError('NON_SURVEY_INPUT')
    if any([survey.topology,survey.planning,survey.carriers,survey.ports,survey.fibres,survey.splices]):raise ValueError('ANSWER_RELATIONS_IN_INPUT')
    problem=OpticalProblem.model_validate(load('joint-problem.json'))
    projection=EchoProjection.model_validate(load('routing-catalog-projection.json'))
    summary=load('comparison.json');old=load('baseline.json');joint=load('joint-result.json')
    gpkg=folder/'actual_routes.gpkg';catalog=load('price_catalog.json');rates={r['item']:r['rate_mad_ht'] for r in catalog}
    indoor=verify_indoor_map(gpkg,lineage,problem.rules.metric_crs)
    source_maps=verify_premise_and_corridor_maps(gpkg,lineage,projection,problem,summary)
    tf=metric_transform(projection.source_crs,problem.rules.metric_crs)
    point=lambda n:transform(tf.transform,shape(projection.points[n].to_record()))
    verify_point_layer(gpkg,'survey_root',{problem.root:point(problem.root)})
    pbo=gpd.read_file(gpkg,layer='unchanged_pbo');pbo_cost=0.
    for row in pbo.itertuples():
        close(row.amount_mad_ht,rates['PBO12' if row.capacity<=12 else 'PBO24'])
        if row.demand+row.reserve>row.capacity:raise ValueError('PBO_RESERVE_CAPACITY')
        pbo_cost+=row.amount_mad_ht
    close(pbo_cost,summary['unchanged_pbo_cost'])
    checks=[]
    for label,seed in [('old',old),('joint',joint)]:
        c=gpd.read_file(gpkg,layer=label+'_complete_cables');civil=gpd.read_file(gpkg,layer=label+'_shared_civil')
        r=verify_geometry_budget(projection,problem,seed,c,civil,chamber_each=rates['CHAMBER_700X700_PROXY'])
        close(r['total_without_pbo']+pbo_cost,summary[label+'_total_mad_ht'])
        verify_point_layer(gpkg,label+'_bpe',{n:point(n) for n in seed['solution']['devices']})
        verify_point_layer(gpkg,label+'_chambers',{n:point(n) for n in seed['budget']['chambers']})
        if seed['solution']['devices']:
            bpe=gpd.read_file(gpkg,layer=label+'_bpe')
            if dict(zip(bpe.node,bpe.spec))!=seed['solution']['devices']:raise ValueError('BPE_MAP_SPEC')
        if seed['budget']['chambers']:
            pits=gpd.read_file(gpkg,layer=label+'_chambers')
            for row in pits.itertuples():close(row.amount_mad_ht,rates['CHAMBER_700X700_PROXY'])
        checks.append(dict(scenario=label,**r))
    if summary['joint_total_mad_ht']>summary['old_total_mad_ht']+.01:raise ValueError('WORSE_THAN_VERIFIED_BASELINE')
    premises=gpd.read_file(gpkg,layer='all_premises');connected=premises.loc[premises.status=='CANDIDATE_CONNECTED']
    if set(connected.uuid)!={str(o.fw_uuid) for o in survey.objects if o.object_type=='IMB'}:raise ValueError('SURVEY_COVERAGE')
    close(connected.units.sum(),sum(problem.demands.values()))
    close(pbo.demand.sum(),sum(problem.demands.values()))
    verify_comparison_fields(summary,old,joint,pbo_count=len(pbo),pbo_cost=pbo_cost)
    with (folder/'boq.csv').open(encoding='utf-8-sig',newline='') as f:boq=list(csv.DictReader(f))
    for label in ['old','joint']:close(sum(float(r['amount_mad_ht']) for r in boq if r['scenario']==label),summary[label+'_total_mad_ht'])
    result=dict(project=summary['project'],status='PASS',source_hashes='PASS',source_reconstruction=lineage['status'],preserved_baseline='PASS',survey_only='PASS',coverage='PASS',
        indoor_and_device_maps=indoor,premise_and_corridor_maps=source_maps,comparison_fields='PASS',
        pbo_reserve_and_demand='PASS',geometry_and_budget=checks,boq='PASS',construction_grade=False)
    (folder/'independent_verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('output',type=Path);args=a.parse_args();results=[]
    for n in ['PLAN','EJA02','HCA02','HCA03']:
        if (args.output/n/'comparison.json').exists():results.append(verify_project(args.output/n))
    if not results:raise ValueError('NO_COMPLETED_PROJECTS')
    (args.output/'independent_verification.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(results,ensure_ascii=False,indent=2))
