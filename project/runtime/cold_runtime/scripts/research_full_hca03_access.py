"""Public-only full-demand access hypotheses and matched105-building solve."""
import argparse,sys
from pathlib import Path
from copy import deepcopy
from collections import defaultdict
import networkx as nx
from shapely.geometry import shape,mapping
from shapely.ops import transform as transform_shape
WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from scripts.research_global_facility_civil import read,dump,sha
from scripts.research_indoor_constrained_civil import run as run_indoor
from cad2gis.scene.models import EngineeringPackage,fingerprint
from cad2gis.design.survey_shared_civil import survey_only
from cad2gis.design.echo.network import metric_transform
from cad2gis.design.echo.indoor_models import IndoorRules
from cad2gis.design.echo.facility_optical import check_facility,improve_facility
from cad2gis.design.indoor_facility import strict_plan
from cad2gis.design.obstacle_access import propose_access
from cad2gis.design.access_catalog import collapse_banks,integrate_routes,refresh_arcs,complete_seed
from cad2gis.design.box_shared import single_box_catalog


def export_access(folder,crs):
    """Rebuild the access overlays from canonical solve records, including unused alternatives."""
    import geopandas as gpd
    meta=read(folder/'corridors.json');p=read(folder/'problem.json');pts=read(folder/'physical_points.json');geoms=read(folder/'physical_geometry.json')
    boxes=read(folder/'new_indoor_network.json')['boxes'];coverage=read(folder/'new_coverage_audit.json')['by_building'];selected=read(folder/'budget.json')['selected_carriers']
    rows=[];alternatives=[]
    for u,b in sorted(meta['new_building_map'].items()):
        routes=meta['access_candidates']['routes'][u];bs=[v for v in boxes if v['building']==b]
        rows.append(dict(uuid=u,code=p['indoor']['buildings'][b]['code'],units=sum(v['units'] for v in bs),status=coverage[u]['status'],pbo_count=len(bs),
            ownership_pending=any(v['target_ownership']=='RESEARCH_UNIQUE_NEAR_FOOTPRINT_UNCONFIRMED' for v in routes),geometry=shape(pts[b])))
        alternatives.extend(dict(source_uuid=u,route_no=i+1,length_m=v['length_m'],target_ownership=v['target_ownership'],geometry=shape(v['geometry'])) for i,v in enumerate(routes))
    civil=[dict(carrier_id=k,length_m=shape(geoms[k]).length,geometry=shape(geoms[k])) for k in selected if k.startswith('access:')]
    for layer,values in [('restored_IMB',rows),('new_access_shared_civil',civil),('new_access_route_candidates',alternatives)]:
        if values:gpd.GeoDataFrame(values,geometry='geometry',crs=crs).to_file(folder/'actual_routes.gpkg',layer=layer,driver='GPKG',index=False)


def run_full(root,output,template_root,seconds=4.,passes=1):
    prepared=prepare_full('HCA03',root)
    run_indoor('HCA03',root,output,template_root,seconds,passes,prepared=prepared)
    export_access(output/'HCA03',prepared[5])


def prepare_full(name,root):
    if name!='HCA03':raise ValueError('FULL_ACCESS_CASE')
    source=root/'g25_indoor_engineering_20261024/release'/name;publicfile=root/'g20_candidate_hardening_20261022'/name/'input/package.json'
    atomic=read(source/'problem.json');oldatomic=read(source/'old-solution.json');prioratomic=read(source/'solution.json')
    p,old=collapse_banks(atomic,oldatomic);other,prior=collapse_banks(atomic,prioratomic)
    if p!=other:raise ValueError('ACCESS_BASE_CATALOG')
    public=survey_only(EngineeringPackage.model_validate(read(publicfile)))
    facts={str(o.fw_uuid):o for o in public.objects if o.object_type=='IMB'}
    policy=deepcopy(atomic['indoor']);known={v['source_uuid'] for v in policy['buildings'].values()}
    if not known<=set(facts):raise ValueError('ACCESS_PUBLIC_IDENTITY')
    missing=sorted(set(facts)-known);crs='EPSG:26191';tf=metric_transform(public.manifest.project_crs,crs)
    pts={k:shape(v) for k,v in read(source/'physical_points.json').items()};geoms={k:shape(v) for k,v in read(source/'physical_geometry.json').items()}
    terms={u:transform_shape(tf.transform,shape(facts[u].geometry.to_record())) for u in missing}
    graph=nx.Graph();graph.add_edges_from((c['from_node'],c['to_node']) for c in p['carriers']);connected=nx.node_connected_component(graph,p['root']);terminalnodes={d['node'] for d in p['demands'].values()}
    carriers={c['carrier_id']:geoms[c['carrier_id']] for c in p['carriers'] if c['from_node'] in connected and not {c['from_node'],c['to_node']}&terminalnodes}
    footprints=[transform_shape(tf.transform,shape(c.geometry.to_record())) for c in public.context if c.role=='buildings' and c.geometry]
    proposed=propose_access(terms,carriers,footprints,max_route_m=120.,clearance_m=.3,count=3,target_snap_m=2.)
    if proposed['unrouted']:raise ValueError('FULL_DEMAND_RETAINED_UNROUTED:'+','.join(proposed['unrouted']))
    rate=sum(c['fixed_cost'] for c in p['carriers'])/sum(c['length_m'] for c in p['carriers'])
    nodes={u:'candidate-terminal:'+u for u in missing};routes=[v['geometry'] for values in proposed['routes'].values() for v in values]
    p,pts,geoms,noding=integrate_routes(p,pts,geoms,{nodes[u]:point for u,point in terms.items()},routes,civil_per_m=rate)
    flat=[part for poly in footprints for part in (poly.geoms if poly.geom_type=='MultiPolygon' else [poly])]
    for c in p['carriers']:
        if not c['carrier_id'].startswith('access:'):continue
        crossed={i for i,poly in enumerate(flat) if geoms[c['carrier_id']].intersection(poly).length>1e-7}
        if crossed:
            owners=[nodes[u] for u,values in proposed['routes'].items() if values and crossed<=set(values[0]['target_footprint_indices'])]
            if not owners:raise ValueError('ACCESS_NON_TARGET_BUILDING_CARRIER')
            c['private_building_nodes']=owners
    oldbranches=set(atomic['branches']);p['branches']=[n for n in p['branches'] if n in oldbranches or not any(poly.covers(pts[n]) for poly in flat)]
    evidence=read(source/'indoor_source_evidence.json');base_rules=IndoorRules.model_validate(next(iter(evidence['rules'].values())))
    for u in missing:
        b=nodes[u];fact=facts[u];rules,plan=strict_plan(fact,base_rules);evidence['rules'][b]=rules.to_record();evidence['plans'][b]=plan.to_record()
        layoutid,layout=min(plan.layouts.items(),key=lambda v:(len(v[1].boxes),v[0]));boxes=[v.to_record() for v in layout.boxes]
        p['demands'][b]=dict(node=b,units=plan.total_units,reserve=sum(v['reserve'] for v in boxes))
        f='PBO:'+fingerprint([b,b])[:24];p['facilities'][f]=dict(node=b,source_group=b,requires_chamber=False,placement='BUILDING_ENTRY',kind='LEGACY_BANK',specs=[dict(spec_id=layoutid,capacity=sum(v['capacity'] for v in boxes),reserve=sum(v['reserve'] for v in boxes),cost=290.*len(boxes),boxes=len(boxes),box_layout=boxes)])
        p['assignments'].append(dict(group=b,facility=f,carriers=[],length_m=0.))
        policy['buildings'][b]=dict(code=fact.code,source_uuid=u,shaft_evidence='SOURCE_VERTICAL_PATH_PRESENT_COUNT_POSITION_UNCONFIRMED',missing_items=plan.missing_items+['SHAFT_COUNT_POSITION_CAPACITY_UNCONFIRMED','ACTUAL_PBO_MOUNTING_FLOOR_UNCONFIRMED'],groups={g.group_id:dict(index=i+1,shaft_id=b+':provisional-private-shaft',units=g.units) for i,g in enumerate(plan.groups)})
    parents=set(old['devices'])|set(prior['devices'])
    p=refresh_arcs(p,extra_parents={f:parents for f,v in p['facilities'].items() if v['source_group'] in set(nodes.values())})
    fullold=complete_seed(p,old,list(nodes.values()));fallback_reason=None
    try:fullprior=complete_seed(p,prior,list(nodes.values()))
    except ValueError as exc:
        if not str(exc).startswith('ACCESS_NO_ROOTED_SPARE_CAPACITY:'):raise
        fullprior=deepcopy(fullold);fallback_reason=str(exc)
    warm=improve_facility(p,fullprior,passes=2)['solution']
    q,seeds=single_box_catalog(p,{'old':fullold,'prior':fullprior,'warm':warm},box12_cost=290.,box24_cost=380.,max_service_m=0.,indoor=policy)
    if len(policy['buildings'])!=len(facts) or sum(d['units'] for d in q['demands'].values())!=sum(int(f.properties['NB_LOC_TOT']) for f in facts.values()):raise ValueError('FULL_DEMAND_CONSERVATION')
    for values in proposed['routes'].values():
        for v in values:v['geometry']=mapping(v['geometry'])
    meta=dict(accepted_links=len(routes),full_scope=True,previous_buildings=len(known),all_buildings=len(facts),new_building_map=nodes,access_candidates=proposed,noding=noding,
        source='PUBLIC_FACTS_AND_FOOTPRINTS_NO_MANUAL_DESIGN',root_degree_after=graph.degree(p['root']),construction_grade=False,prior_seed_capacity_fallback=fallback_reason)
    pins={str(f):sha(f) for f in [publicfile,*source.iterdir()] if f.is_file()}
    q['pending']+=['NEW_ACCESS_120M_RESEARCH_LIMIT_NOT_OPERATOR_STANDARD','WALL_VICINITY_SUPPORT_ENTRANCE_PERMISSION_UNCONFIRMED','UNIQUE_NEAR_FOOTPRINT_2M_OWNERSHIP_REQUIRES_REVIEW','NEW_ACCESS_PRICED_AS_CONSERVATIVE_TRENCH_PROXY_NOT_CONFIRMED_FACADE_RATE']
    return q,seeds,pts,geoms,meta,crs,evidence,pins


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--data-root',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);ap.add_argument('--template-root',type=Path,required=True);ap.add_argument('--seconds',type=float,default=4.);ap.add_argument('--passes',type=int,default=1);a=ap.parse_args()
    run_full(a.data_root,a.output,a.template_root,a.seconds,a.passes)
