"""Independent full demand, obstacle and private/shared access reconstruction."""
import argparse,sys,math
from pathlib import Path
from collections import defaultdict
import networkx as nx
from shapely.geometry import shape,Point
from shapely.ops import transform as transform_shape
WORK=Path(__file__).resolve().parents[1]
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from scripts.research_global_facility_civil import read,dump
from scripts.verify_indoor_constrained_civil import verify as verify_indoor
from scripts.research_full_hca03_access import prepare_full
from cad2gis.scene.models import EngineeringPackage
from cad2gis.design.survey_shared_civil import survey_only
from cad2gis.design.echo.network import metric_transform


def verify_access_layers(folder):
    import geopandas as gpd
    meta=read(folder/'corridors.json');p=read(folder/'problem.json');points=read(folder/'physical_points.json');gs=read(folder/'physical_geometry.json')
    boxes=read(folder/'new_indoor_network.json')['boxes'];audit=read(folder/'new_coverage_audit.json')['by_building'];gp=folder/'actual_routes.gpkg'
    restored=gpd.read_file(gp,layer='restored_IMB');civil=gpd.read_file(gp,layer='new_access_shared_civil');routes=gpd.read_file(gp,layer='new_access_route_candidates')
    def reject():raise ValueError('FULL_ACCESS_GIS')
    mapping=meta['new_building_map'];expected={k for k in read(folder/'budget.json')['selected_carriers'] if k.startswith('access:')}
    if len(restored)!=len(mapping) or set(restored.uuid)!=set(mapping) or len(civil)!=len(expected) or set(civil.carrier_id)!=expected:reject()
    for r in restored.itertuples():
        b=mapping[r.uuid];bs=[v for v in boxes if v['building']==b];vals=meta['access_candidates']['routes'][r.uuid]
        if r.code!=p['indoor']['buildings'][b]['code'] or r.units!=sum(v['units'] for v in bs) or r.pbo_count!=len(bs) or r.status!=audit[r.uuid]['status']:reject()
        if bool(r.ownership_pending)!=any(v['target_ownership']=='RESEARCH_UNIQUE_NEAR_FOOTPRINT_UNCONFIRMED' for v in vals) or not r.geometry.equals_exact(shape(points[b]),1e-7):reject()
    for r in civil.itertuples():
        line=shape(gs[r.carrier_id])
        if not r.geometry.equals_exact(line,1e-7) or not math.isclose(r.length_m,line.length,abs_tol=1e-7):reject()
    candidates={(u,i+1):v for u,vals in meta['access_candidates']['routes'].items() for i,v in enumerate(vals)}
    if len(routes)!=len(candidates) or set(zip(routes.source_uuid,routes.route_no))!=set(candidates):reject()
    for r in routes.itertuples():
        v=candidates[r.source_uuid,r.route_no]
        if r.target_ownership!=v['target_ownership'] or not math.isclose(r.length_m,v['length_m'],abs_tol=1e-7) or not r.geometry.equals_exact(shape(v['geometry']),1e-7):reject()
    return dict(restored_IMB=len(restored),new_access_shared_civil=len(civil),new_access_route_candidates=len(routes))


def verify_routes(terminals,sources,footprints,a,*,target_snap_m=2.):
    if set(a['routes'])!=set(terminals) or a['unrouted']:raise ValueError('FULL_ACCESS_MISSING_DEMAND')
    flat=[part for poly in footprints for part in (poly.geoms if poly.geom_type=='MultiPolygon' else [poly])];total=0;pending=[]
    for tid,target in terminals.items():
        if not a['routes'][tid]:raise ValueError('FULL_ACCESS_EMPTY_ROUTES')
        for v in a['routes'][tid]:
            line=shape(v['geometry'])
            if line.geom_type!='LineString' or Point(line.coords[-1]).distance(target)>1e-6:raise ValueError('FULL_ACCESS_ENDPOINT')
            if not math.isclose(line.length,v['length_m'],abs_tol=1e-6) or line.length>a['max_route_m']+1e-6:raise ValueError('FULL_ACCESS_LENGTH')
            if not v['source_ids'] or any(k not in sources for k in v['source_ids']) or not any(Point(line.coords[0]).distance(sources[k])<1e-6 for k in v['source_ids']):raise ValueError('FULL_ACCESS_SOURCE_ANCHOR')
            own=[i for i,poly in enumerate(flat) if poly.covers(target)]
            if v['target_ownership']=='RESEARCH_UNIQUE_NEAR_FOOTPRINT_UNCONFIRMED':
                if own:raise ValueError('FULL_ACCESS_OWNER_DOWNGRADE')
                own=[i for i,poly in enumerate(flat) if poly.distance(target)<=target_snap_m]
                if len(own)!=1:raise ValueError('FULL_ACCESS_AMBIGUOUS_OWNER')
                pending.append(tid)
            elif v['target_ownership']!=('POINT_CONTAINED_IN_PUBLIC_FOOTPRINT' if own else 'NO_CONFIRMED_TARGET_FOOTPRINT'):raise ValueError('FULL_ACCESS_OWNER_EVIDENCE')
            if set(v['target_footprint_indices'])!=set(own):raise ValueError('FULL_ACCESS_OWNER_BINDING')
            if any(line.intersection(poly).length>1e-7 for i,poly in enumerate(flat) if i not in own):raise ValueError('FULL_ACCESS_NON_TARGET_OBSTACLE')
            if v['permission_confirmed'] is not False or v['installation_and_entry_confirmed'] is not False:raise ValueError('FULL_ACCESS_FALSE_APPROVAL')
            total+=1
    return dict(routed_demands=len(terminals),candidates=total,ownership_pending=sorted(set(pending)),obstacle_checks='PASS',construction_grade=False)


def verify(folder,root):
    result=verify_indoor(folder,root,prepare_fn=prepare_full);p=read(folder/'problem.json');s=read(folder/'solution.json');meta=read(folder/'corridors.json')
    source=root/'g25_indoor_engineering_20261024/release/HCA03';original=read(source/'problem.json')
    public=survey_only(EngineeringPackage.model_validate(read(root/'g20_candidate_hardening_20261022/HCA03/input/package.json')))
    facts={str(o.fw_uuid):o for o in public.objects if o.object_type=='IMB'};known={v['source_uuid'] for v in original['indoor']['buildings'].values()};tf=metric_transform(public.manifest.project_crs,'EPSG:26191')
    terms={u:transform_shape(tf.transform,shape(facts[u].geometry.to_record())) for u in set(facts)-known}
    geometries={k:shape(v) for k,v in read(source/'physical_geometry.json').items()};oldterminals={d['node'] for d in original['demands'].values()}
    graph=nx.Graph();graph.add_edges_from((c['from_node'],c['to_node']) for c in original['carriers']);reachable=nx.node_connected_component(graph,original['root'])
    sources={c['carrier_id']:geometries[c['carrier_id']] for c in original['carriers'] if c['from_node'] in reachable and not {c['from_node'],c['to_node']}&oldterminals}
    footprints=[transform_shape(tf.transform,shape(c.geometry.to_record())) for c in public.context if c.role=='buildings' and c.geometry]
    routes=verify_routes(terms,sources,footprints,meta['access_candidates']);flat=[part for poly in footprints for part in (poly.geoms if poly.geom_type=='MultiPolygon' else [poly])]
    binding={v['source_uuid']:b for b,v in p['indoor']['buildings'].items()}
    if set(binding)!=set(facts) or len(binding)!=len(p['indoor']['buildings']):raise ValueError('FULL_ACCESS_DENOMINATOR')
    for label in ['old','new']:
        a=read(folder/(label+'_coverage_audit.json'))
        if a['fully_routed_buildings']!=len(facts) or a['routed_units']!=sum(int(o.properties['NB_LOC_TOT']) for o in facts.values()):raise ValueError('FULL_ACCESS_INCOMPLETE_SOLUTION')
    gs={k:shape(v) for k,v in read(folder/'physical_geometry.json').items()};arcs={a['arc_id']:a for a in p['arcs']};incoming={arcs[k]['to_node']:k for k in s['cables']};served=defaultdict(set)
    for d,f in s['assignments'].items():
        n=f;b=p['demands'][d]['building']
        while n!=p['root']:
            arc=arcs[incoming[n]]
            for c in arc['carriers']:served[c].add(b)
            n=arc['from_node']
    for c in p['carriers']:
        if not c['carrier_id'].startswith('access:'):continue
        crossed={i for i,poly in enumerate(flat) if gs[c['carrier_id']].intersection(poly).length>1e-7}
        expected={meta['new_building_map'][u] for u,vals in meta['access_candidates']['routes'].items() if crossed and crossed<=set(vals[0]['target_footprint_indices'])}
        if set(c.get('private_building_nodes',[]))!=expected:raise ValueError('FULL_ACCESS_PRIVATE_CARRIER')
        if expected and any(b not in expected for b in served[c['carrier_id']]):raise ValueError('FULL_ACCESS_PRIVATE_SHORTCUT')
    newedges=[c for c in p['carriers'] if c['carrier_id'].startswith('access:') and served[c['carrier_id']]]
    additions=[];network=read(folder/'new_indoor_network.json')
    for u in sorted(terms):
        b=binding[u];boxes=[v for v in network['boxes'] if v['building']==b]
        additions.append(dict(code=facts[u].code,source_uuid=u,building=b,units=sum(v['units'] for v in boxes),boxes=len(boxes),rooted=True,ownership_pending=u in routes['ownership_pending']))
    result.update(full_scope=dict(buildings=len(facts),units=sum(int(o.properties['NB_LOC_TOT']) for o in facts.values())),access_candidates=routes,new_buildings=additions,
        new_selected_civil_m=sum(c['length_m'] for c in newedges),new_shared_civil_m=sum(c['length_m'] for c in newedges if len(served[c['carrier_id']])>=2),private_access_guard='PASS',access_gis=verify_access_layers(folder))
    dump(folder/'full_access_verification.json',result);return result


if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('folder',type=Path);ap.add_argument('--data-root',type=Path,required=True);a=ap.parse_args();print(verify(a.folder,a.data_root))
