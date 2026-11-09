"""Opt-in g20 survey -> shared civil + physical price research bridge.

Reads sealed masked-input candidates, never original completed design layers.
Run PLAN first; output directories must be new. All prices remain conditional.
"""
import argparse,csv,hashlib,json,math,shutil,sys,time
from pathlib import Path

import geopandas as gpd
from shapely.geometry import Point,shape
from shapely.ops import transform as transform_shape,unary_union

WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from cad2gis.scene.models import EngineeringPackage,fingerprint
from cad2gis.design.echo.projection import EchoProjection,project_echo
from cad2gis.design.echo.models import EchoSolution
from cad2gis.design.echo.strategy_models import StrategyFamily
from cad2gis.design.echo.strategy_profiles import make_strategy_family
from cad2gis.design.echo.oracle import verify_echo
from cad2gis.design.echo.indoor_layers import checked_layouts
from cad2gis.design.echo.network import metric_transform
from cad2gis.design.echo.optical_models import OpticalProblem,OpticalSolution
from cad2gis.design.echo.optical_verify import verify_optical
from cad2gis.design.echo.shared_optical import solve_shared_optical
from cad2gis.design.survey_shared_civil import survey_only,augment_shared_branches,expand_survey_catalog,rebind_decisions,shared_pair_feedback,complete_cable_geometry


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def dump(path,value):Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def frame(rows,crs):return gpd.GeoDataFrame(rows,geometry='geometry',crs=crs)


def run(name,root,output,time_limit):
    started=time.monotonic();dest=output/name;dest.mkdir(exist_ok=False);pins={}
    def load(path):
        pins[str(path)]=sha(path)
        return json.loads(path.read_text(encoding='utf-8'))
    old=root/'g20_candidate_hardening_20261022';staged=root/'g21_optical_staged_20261023'/name
    raw=EngineeringPackage.model_validate(load(staged/'input-package.json'));survey=survey_only(raw)
    if name=='EJA02':
        family=StrategyFamily.model_validate(load(root/'g1y_strategy_candidates_20261021/real-example/family.json'))
        family=make_strategy_family(family.base_policy,family.base_network,family.rules);profile='ECONOMY'
    else:
        variant={'PLAN':'research60','HCA02':'research35','HCA03':'research_partial60'}[name]
        profile='CONSTRUCTION' if name=='HCA02' else 'ECONOMY'
        family=StrategyFamily.model_validate(load(old/name/variant/'family.json'))
    cfg=family.profiles[profile]
    projection=project_echo(survey,cfg.policy,network=cfg.network)
    sealed=EchoProjection.model_validate(load(staged/'carrier-projection.json'))
    if fingerprint(projection)!=fingerprint(sealed):raise ValueError('CURRENT_SANITIZED_PROJECTION_DIFFERS_FROM_G20')
    carrier_solution=EchoSolution.model_validate(load(staged/'carrier-solution.json'))
    if verify_echo(projection.problem,carrier_solution,controls=projection.flow_controls).status!='PASS':raise ValueError('G20_BASELINE_INVALID')
    layouts=checked_layouts(projection,carrier_solution)
    priced=root/'morocco_cost_comparison_20261024'/name
    old_problem=OpticalProblem.model_validate(load(priced/'problem.json'));old_solution=OpticalSolution.model_validate(load(priced/'solution.json'))
    if verify_optical(old_problem,old_solution).status!='PASS':raise ValueError('PHYSICAL_PRICED_BASELINE_INVALID')
    # Bind the old priced problem back to the masked g20-derived g21 problem.
    reference=OpticalProblem.model_validate(load(staged/'RECOMMENDED/problem.json'))
    for attr in ['source_digest','root','nodes','demands','candidate_branches','arcs']:
        if getattr(reference,attr)!=getattr(old_problem,attr):raise ValueError('PRICED_BASELINE_LINEAGE:'+attr)
    prices=load(root/'morocco_shared_civil_20261024/price_catalog.json');rates={x['item']:x['rate_mad_ht'] for x in prices}
    civil=rates['DUCT_110_CONCRETE']+.32*rates['EXCAVATION_PROXY']+(.32-.04-math.pi*.11**2/4)*rates['SAND_BACKFILL']
    chamber=float(rates['CHAMBER_700X700_PROXY'])
    for c in old_problem.carriers:
        if not math.isclose(c.fixed_cost,c.length_m*civil,abs_tol=1e-6):raise ValueError('PRICE_SCOPE_MISMATCH')
    for s in old_problem.rules.cable_specs:
        if s.cost!=rates['CABLE_'+s.spec_id]:raise ValueError('CABLE_PRICE_MISMATCH')
    dump(dest/'survey-input.json',survey.to_record());dump(dest/'rebuilt-projection.json',projection.to_record())
    dump(dest/'g20-carrier-solution.json',carrier_solution.to_record());dump(dest/'old-priced-problem.json',old_problem.to_record())
    dump(dest/'old-priced-solution.json',old_solution.to_record());dump(dest/'price_catalog.json',prices)
    projection,branch_audit=augment_shared_branches(projection,old_problem,survey,max_lead_m=cfg.network.physical_access.max_lead_m)
    dump(dest/'routing-catalog-projection.json',projection.to_record());dump(dest/'shared-branch-candidates.json',branch_audit)
    expanded=expand_survey_catalog(projection,old_problem,civil_per_m=civil)
    baseline=rebind_decisions(expanded,old_solution.devices,old_solution.cables,chamber_each=chamber)
    print(name,'BOUND_SURVEY',len(survey.objects),'CANDIDATE_ROADS',len(expanded.carriers),'SHARED_HUBS',branch_audit['nodes'],'ARCS',len(expanded.arcs),'BASELINE',round(baseline['budget']['total_cost']),flush=True)
    expanded,pair_seed,pair_audit=shared_pair_feedback(expanded,baseline,chamber_each=chamber,time_limit=min(60.,time_limit*.5))
    baseline=rebind_decisions(expanded,old_solution.devices,old_solution.cables,chamber_each=chamber)
    dump(dest/'pair-feedback.json',pair_audit)
    print(name,'PAIR_FEEDBACK',pair_audit['changed_proposals'],'ACCEPTED',pair_audit['accepted'],'COST',round(pair_seed['budget']['total_cost']),flush=True)
    joint=solve_shared_optical(expanded,chamber_each=chamber,time_limit=time_limit,seeds=[baseline,pair_seed])
    if joint['solution'] is None:raise ValueError('VERIFIED_INCUMBENT_LOST')
    dump(dest/'joint-problem.json',expanded.to_record());dump(dest/'joint-result.json',joint);dump(dest/'pair-feedback.json',pair_audit)
    dump(dest/'baseline.json',baseline)
    pbo=[];feeds=[];pbo_cost=0.
    tf=metric_transform(projection.source_crs,expanded.rules.metric_crs)
    for site,layout in layouts.items():
        spatial=projection.indoor_spatial[site].layouts[carrier_solution.devices[site]]
        for box in layout.boxes:
            rate=rates['PBO12' if box.capacity<=12 else 'PBO24']
            if box.capacity>24:raise ValueError('UNPRICED_PBO')
            pbo_cost+=rate
            pbo.append(dict(site=site,building_uuid=str(projection.indoor_plans[site].building_uuid),box_id=box.box_id,
                capacity=box.capacity,reserve=box.reserve,demand=sum(box.allocations.values()),amount_mad_ht=rate,
                geometry=transform_shape(tf.transform,shape(spatial.nodes[box.box_id].to_record()))))
        for key,feed in spatial.feeds.items():
            feeds.append(dict(building_uuid=str(projection.indoor_plans[site].building_uuid),box_id=key,
                geometry_status='UNCONFIRMED_INDOOR_2D_SCHEMATIC',geometry=transform_shape(tf.transform,shape(feed.geometry.to_record()))))
    raw_all=survey
    if name=='HCA03':raw_all=survey_only(EngineeringPackage.model_validate(load(old/name/'input/package.json')))
    covered={str(d.fw_uuid) for d in survey.objects if d.object_type=='IMB'}
    premises=[]
    for o in raw_all.objects:
        if o.object_type!='IMB':continue
        premises.append(dict(uuid=str(o.fw_uuid),code=o.code,units=int(o.properties['NB_LOC_TOT']),
            status='CANDIDATE_CONNECTED' if str(o.fw_uuid) in covered else 'BLOCKED_PENDING_EVIDENCE',
            geometry=transform_shape(tf.transform,shape(o.geometry.to_record()))))
    crs=expanded.rules.metric_crs;gpkg=dest/'actual_routes.gpkg';bills=[];geometry_checks=[]
    def export(rows,layer):
        if rows:frame(rows,crs).to_file(gpkg,layer=layer,driver='GPKG',index=False)
    geometry_by_carrier={c.carrier_id:transform_shape(tf.transform,shape(projection.routes[c.carrier_id].geometry.to_record())) for c in expanded.carriers}
    def cable_rows(problem,solution):
        arc_by_id={a.arc_id:a for a in problem.arcs};specs={s.spec_id:s for s in problem.rules.cable_specs};rows=[]
        for key,spec in solution['cables'].items():
            a=arc_by_id[key];geom=complete_cable_geometry(projection,problem,key)
            rows.append(dict(arc_id=key,from_node=a.from_node,to_node=a.to_node,spec=spec,
                capacity=specs[spec].capacity,load=solution['cable_loads'][key],reserve=specs[spec].capacity-solution['cable_loads'][key],
                length_m=geom.length,amount_mad_ht=geom.length*specs[spec].cost,geometry=geom))
        return rows
    for label,seed in [('old',baseline),('joint',joint)]:
        solution=seed['solution'];budget=seed['budget'];rows=cable_rows(expanded,solution)
        union=unary_union([geometry_by_carrier[c] for c in budget['selected_carriers']])
        if not math.isclose(union.length,budget['civil_m'],abs_tol=.02,rel_tol=1e-7):raise ValueError('GEOMETRY_UNION_OVERLAP_OR_UNNODED')
        if not math.isclose(sum(r['length_m'] for r in rows),budget['cable_m'],abs_tol=.02):raise ValueError('GEOMETRY_CABLE_LENGTH')
        export(rows,label+'_complete_cables')
        export([dict(carrier_id=c,length_m=geometry_by_carrier[c].length,geometry=geometry_by_carrier[c]) for c in budget['selected_carriers']],label+'_shared_civil')
        export([dict(node=n,spec=s,geometry=transform_shape(tf.transform,shape(projection.points[n].to_record()))) for n,s in solution['devices'].items()],label+'_bpe')
        export([dict(node=n,amount_mad_ht=chamber,geometry=transform_shape(tf.transform,shape(projection.points[n].to_record()))) for n in budget['chambers']],label+'_chambers')
        for r in rows:bills.append(dict(scenario=label,item='OUTDOOR_CABLE',identity=r['arc_id'],quantity=r['length_m'],unit='m_2d',amount_mad_ht=r['amount_mad_ht']))
        for component in ['civil_cost','bpe_cost','chamber_cost']:
            bills.append(dict(scenario=label,item=component,identity='SCENARIO_TOTAL',quantity=1,unit='subtotal',amount_mad_ht=budget[component]))
        bills.append(dict(scenario=label,item='PBO',identity='UNCHANGED_INDOOR',quantity=len(pbo),unit='piece',amount_mad_ht=pbo_cost))
        total=sum(b['amount_mad_ht'] for b in bills if b['scenario']==label)
        if not math.isclose(total,budget['total_cost']+pbo_cost,abs_tol=.01):raise ValueError('BOQ_RECONCILIATION')
        geometry_checks.append(dict(scenario=label,status='PASS',unique_civil_m=union.length,cable_m=sum(r['length_m'] for r in rows)))
    export([dict(carrier_id=k,geometry=geometry_by_carrier[k]) for k in carrier_solution.corridors],'legacy_g20_carriers')
    export([dict(carrier_id=k,geometry=v) for k,v in geometry_by_carrier.items()],'all_g20_candidate_corridors')
    export(premises,'all_premises');export(pbo,'unchanged_pbo');export(feeds,'indoor_schematic_feeds')
    export([dict(node=expanded.root,geometry=transform_shape(tf.transform,shape(projection.points[expanded.root].to_record())))],'survey_root')
    contexts=[]
    for c in survey.context:
        if c.geometry and c.role in {'roads','buildings'}:contexts.append(dict(role=c.role,geometry=transform_shape(tf.transform,shape(c.geometry.to_record()))))
    for role in ['roads','buildings']:export([c for c in contexts if c['role']==role],'context_'+role)
    old_sol=baseline['solution'];new_sol=joint['solution']
    digest=lambda sol:fingerprint(dict(devices=sol['devices'],cables=sol['cables']))
    b=baseline['budget'];j=joint['budget'];pending=[
        'CONDITIONAL_PRICE_CABLE_METRE_UNIT_VENDOR_CONFIRMATION', 'ONE_DEMAND_UNIT_ONE_FIBRE_ASSUMED_NO_ADDITIONAL_OUTDOOR_RESERVE',
        'PBO_INDOOR_PLACEMENT_AND_FLOOR_DISTRIBUTION_UNCONFIRMED','PBO_SITING_UNCHANGED_FOR_MATCHED_COMPARISON',
        'ROOT_PORTS_8_ASSUMED_PM_NRO_ODF_AND_SPLITTING_UNCONFIRMED','CHAMBER_700X700_PROXY_NOT_CONFIRMED_LOCAL_TYPE',
        'CHAMBER_UNION_PHYSICAL_FORKS_AND_SELECTED_BPE_HOSTS_NO_CONFIRMED_EXTERNAL_MOUNTS',
        'DUCT_OCCUPANCY_BENDS_PULLING_CROSSING_PERMISSION_UNVERIFIED',
        'EXCLUDED_RESTORATION_SPECIAL_CROSSINGS_LABOUR_SPLICES_TESTING_ROOT_EQUIPMENT_AND_INDOOR_VERTICAL_CABLE',
        'FINITE_G20_CORRIDOR_AND_OPTICAL_PATH_CATALOG_NOT_GLOBAL_OPTIMUM','NO_NATIVE_G3_OR_PLUGIN_UI_ACCEPTANCE_THIS_RUN']
    if name in {'PLAN','HCA03'}:pending.append('60M_LEAD_RESEARCH_SENSITIVITY_NOT_CONFIRMED_SITE_PERMISSION')
    if name in {'HCA02','HCA03'}:pending.append('SANITIZED_TEMPLATE_REPLAY_NOT_INDEPENDENT_SURVEY_BLIND_TEST')
    blocked=[r for r in premises if r['status'].startswith('BLOCKED')]
    summary=dict(project=name,status='VERIFIED_RESEARCH',survey_projection_exact=True,survey_facts_only=True,
        premises=len(covered),demand_units=sum(expanded.demands.values()),blocked_buildings=len(blocked),blocked_units=sum(r['units'] for r in blocked),
        old_total_mad_ht=b['total_cost']+pbo_cost,joint_total_mad_ht=j['total_cost']+pbo_cost,
        saving_mad_ht=b['total_cost']-j['total_cost'],saving_percent=100*(b['total_cost']-j['total_cost'])/(b['total_cost']+pbo_cost),
        old_no_chambers_subtotal=b['total_cost']-b['chamber_cost']+pbo_cost,joint_no_chambers_subtotal=j['total_cost']-j['chamber_cost']+pbo_cost,
        old_civil_m=b['civil_m'],joint_civil_m=j['civil_m'],old_cable_m=b['cable_m'],joint_cable_m=j['cable_m'],
        old_bpe=len(old_sol['devices']),joint_bpe=len(new_sol['devices']),old_chambers=len(b['chambers']),joint_chambers=len(j['chambers']),
        unchanged_pbo_count=len(pbo),unchanged_pbo_cost=pbo_cost,all_candidate_corridors=len(expanded.carriers),
        shared_branch_candidate_nodes=branch_audit['nodes'],shared_branch_candidate_edges=branch_audit['edges'],
        legacy_selected_corridors=len(carrier_solution.corridors),baseline_used_corridors=len(b['selected_carriers']),
        legacy_fixed_carrier_priced_total=old_solution.total_cost+pbo_cost,
        old_semantic_digest=digest(old_sol),joint_semantic_digest=digest(new_sol),old_candidate_retained=digest(old_sol)==digest(new_sol),
        solver_status=joint['status'],finite_catalog_gap=joint['relative_gap'],finite_catalog_bound=joint['lower_bound'],
        construction_grade=False,full_engineering_total=None,pending=pending,elapsed_s=time.monotonic()-started)
    dump(dest/'comparison.json',summary);dump(dest/'pending.json',pending)
    with (dest/'boq.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(bills[0]));writer.writeheader();writer.writerows(bills)
    for path,digest_value in pins.items():
        if sha(path)!=digest_value:raise ValueError('INPUT_CHANGED_DURING_RUN')
    dump(dest/'source_hashes.json',pins);dump(dest/'verification.json',dict(status='PASS',source_unchanged=True,
        sanitized_reprojection_exact=True,optical_checks='PASS',geometry_checks=geometry_checks,boq_reconciliation='PASS',
        old_raw_candidate_not_quoted_as_physical_spec=True,construction_grade=False))
    oldmap=old/name/('experience_qgis/'+profile+'-map.png')
    if oldmap.exists():shutil.copy2(oldmap,dest/'legacy_g20_map.png')
    print(name,json.dumps(summary,ensure_ascii=False),flush=True)
    return summary


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--data-root',type=Path,required=True);ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--project',choices=['PLAN','EJA02','HCA02','HCA03'],required=True);ap.add_argument('--time-limit',type=float,default=120.)
    a=ap.parse_args();a.output.mkdir(exist_ok=True);run(a.project,a.data_root,a.output,a.time_limit)


if __name__=='__main__':main()
