"""Bounded portfolio using the existing routing, optical, field and physical engines."""
from copy import deepcopy
import json,sys,time,traceback,math,os
from pathlib import Path
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
import networkx as nx
from shapely.geometry import shape
from cad2gis.design.actual_entry_routing import build_shared_tree,regularize_tree
from cad2gis.design.joint_distribution_tree import optimize_distribution_tree
from cad2gis.design.goal_network_adapter import adapt_goal_network
from cad2gis.design.goal_finalize import finalize_goal_candidate
from cad2gis.design.building_address_derivation import derive_building_addresses
from cad2gis.design.full_service_candidates import verify_and_quote
from cad2gis.design.service_roles import verify_source_roles
REPO=WORK.parents[2];BASE=REPO/'project/data/output/local_confidential/plugin_demo_analysis';ROOT=BASE/'g62_eja02_from_imb_20261102'
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def run():
    inputs=ROOT/'inputs-01';out=ROOT/os.environ.get('EJA_OUTPUT_VERSION','candidates-03');out.mkdir(exist_ok=False);started=time.monotonic();ledger=[]
    def event(**v):
        v['elapsed_seconds']=round(time.monotonic()-started,2)
        text=json.dumps(v,ensure_ascii=True);print(text,flush=True)
        with (ROOT/'progress.jsonl').open('a',encoding='utf-8') as f:f.write(text+'\n')
    graph_record=read(inputs/'public-graph.json');graph=nx.Graph()
    for n,g in graph_record['nodes'].items():graph.add_node(n,geometry=g)
    for e in graph_record['edges']:graph.add_edge(e['from_node'],e['to_node'],**{k:v for k,v in e.items() if k not in ['from_node','to_node']})
    seed=read(inputs/'schema-bootstrap.json');original=read(inputs/'original-records.json');profile=read(inputs/'source-profile.json')
    buildings=read(inputs/'buildings.json');options=read(inputs/'entry-options.json');raw=read(inputs/'raw-road-catalog.json')
    pm=seed['layers']['SITE'][0]['properties']['CODE']
    # Four capacity-bounded optical circuits share the physical road network.
    # They are not extra PM sites. Distinct co-located branch boxes can share
    # one PTECH; the final physical noder coalesces duplicate civil geometry.
    order=sorted(buildings,key=lambda b:(shape(buildings[b]['slots'][0]['geometry']).y,shape(buildings[b]['slots'][0]['geometry']).x,b))
    groups=[];bucket=[];load=0
    for b in order:
        if bucket and load+buildings[b]['ports']>288:groups.append(bucket);bucket=[];load=0
        bucket.append(b);load+=buildings[b]['ports']
    if bucket:groups.append(bucket)
    if os.environ.get('EJA_PARTITION')=='COMPACT':
        codes=sorted(buildings);xy={b:shape(buildings[b]['slots'][0]['geometry']) for b in codes}
        centers=[xy[codes[0]]]
        while len(centers)<4:centers.append(max(xy.values(),key=lambda p:min(p.distance(c) for c in centers)))
        old=None
        from shapely.geometry import Point
        for _ in range(8):
            f=nx.DiGraph();f.add_node('SRC',demand=-len(codes));f.add_node('DST',demand=len(codes))
            for b in codes:
                f.add_edge('SRC',b,capacity=1,weight=0)
                for j,c in enumerate(centers):f.add_edge(b,'G'+str(j),capacity=1,weight=round(100*xy[b].distance(c)**2))
            for j in range(4):f.add_edge('G'+str(j),'DST',capacity=12,weight=0)
            solved=nx.min_cost_flow(f);assignment={b:next(j for j in range(4) if solved[b].get('G'+str(j))) for b in codes}
            groups=[[b for b in codes if assignment[b]==j] for j in range(4)]
            centers=[Point(sum(xy[b].x for b in g)/len(g),sum(xy[b].y for b in g)/len(g)) for g in groups]
            if assignment==old:break
            old=assignment
    if len(groups)>5:raise ValueError('PM_CIRCUIT_OUTLET_CAPACITY')
    event(phase='CAPACITY_CIRCUITS',groups=[dict(buildings=len(g),ports=sum(buildings[b]['ports'] for b in g)) for g in groups])
    pm_neighbor=next(iter(graph['root']));pm_lead=deepcopy(graph['root'][pm_neighbor])
    for guide in ['SPT','LENGTH_SHARE','COST_SHARE']:
        event(phase='CONSTRUCTING_PUBLIC_TREE',guide=guide)
        try:
            trees=[]
            for j,group in enumerate(groups):
                # Distinct entry taps avoid an artificial >6-way optical hub.
                # The min-cost matching uses metres only, for both objectives.
                flow=nx.DiGraph();flow.add_node('SOURCE',demand=-len(group));flow.add_node('SINK',demand=len(group))
                for b in group:
                    bn='B:'+b;flow.add_edge('SOURCE',bn,capacity=1,weight=0)
                    for option in options[b]:
                        rn='R:'+option['node'];flow.add_edge(bn,rn,capacity=1,weight=round(1000*option['length_m']))
                        flow.add_edge(rn,'SINK',capacity=1,weight=0)
                matched=nx.min_cost_flow(flow);chosen={}
                for b in group:
                    n=next(k[2:] for k,v in matched['B:'+b].items() if v)
                    chosen[b]=[next(v for v in options[b] if v['node']==n)]
                try:tree=build_shared_tree(graph,'root',chosen,guide=guide)
                except ValueError:
                    if guide!='COST_SHARE':raise
                    # Geometry remains within the same hard detour limit;
                    # only this COST-guided circuit falls back to metres.
                    tree=build_shared_tree(graph,'root',chosen,guide='SPT')
                    event(phase='COST_CIRCUIT_SPT_FALLBACK',circuit=j+1)
                tree.remove_node('root')
                local_root='site:circuit:'+str(j+1);tree=nx.relabel_nodes(tree,{pm_neighbor:local_root},copy=True)
                tree,changes=regularize_tree(tree,raw,{b:buildings[b] for b in group})
                trees.append((j,group,local_root,tree,changes))
                event(phase='CIRCUIT_TREE_READY',guide=guide,circuit=j+1,physical_nodes=len(tree),shortened_chains=len(changes))
        except Exception as err:
            event(phase='TREE_REJECTED',guide=guide,error=str(err));continue
        for mode in ['COST','LENGTH']:
            folder=out/(guide+'-'+mode);folder.mkdir();key=guide+'-'+mode
            event(phase='OPTICAL_SOLVE_STARTED',candidate=key,circuits=len(trees))
            try:
                merged=nx.Graph();merged.add_node('root',**graph.nodes['root']);all_devices={};all_links=[];changes=[];traces=[]
                for j,group,local_root,tree,delta in trees:
                    targets={buildings[b]['entry_node']:dict(units=buildings[b]['units'],ports=buildings[b]['ports']) for b in group}
                    topology=optimize_distribution_tree(tree,local_root,targets,mode=mode,seconds=2.)
                    if topology['status']!='PASS':raise ValueError('OPTICAL_CIRCUIT:'+str(j+1)+':'+str(topology)[:250])
                    rename={n:n if n.startswith('entry:') else 'circuit'+str(j+1)+':'+n for n in tree}
                    t=nx.relabel_nodes(tree,rename,copy=True);merged=nx.compose(merged,t);hub=rename[local_root]
                    merged.add_edge('root',hub,**pm_lead)
                    units=sum(buildings[b]['units'] for b in group);ports=sum(buildings[b]['ports'] for b in group)
                    all_devices[hub]=max(144,144*math.ceil(units/144))
                    all_devices.update({rename[n]:cap for n,cap in topology['devices'].items()})
                    cap=next(c for c in [12,24,48,72,144,288] if c>=ports)
                    all_links.append(dict(from_node='root',to_node=hub,path_nodes=['root',hub],capacity=cap))
                    all_links.extend(dict(**{k:v for k,v in link.items() if k not in ['from_node','to_node','path_nodes']},
                        from_node=rename[link['from_node']],to_node=rename[link['to_node']],path_nodes=[rename[n] for n in link['path_nodes']]) for link in topology['links'])
                    traces.append(topology['trace']);changes+=delta
                tree=merged;topology=dict(status='PASS',devices=all_devices,links=all_links,trace=traces)
                network=dict(metric_crs='EPSG:32629',mode=mode,candidate_id=out.name+'-'+key,
                    metadata=dict(layout='IMB_DEMAND_BUILDING_ENTRY',guide=guide,partition=os.environ.get('EJA_PARTITION','NORTH_SOUTH'),assignment='FIXED_SINGLE_SOURCE_PM',
                        whole_building_riser_assumption=True,generation_inputs=['IMB_DEMAND','SOURCE_PM','PUBLIC_OSM_ROADS'],manual_routes_read_by_solver=False),
                    districts=[dict(pm_code=pm,root='root',points={n:tree.nodes[n]['geometry'] for n in tree},
                        edges=[dict(from_node=a,to_node=b,**v) for a,b,v in tree.edges(data=True)],
                        topology=topology,buildings=buildings,straightening=changes)])
                dump(folder/'network.json',network)
                p,adapter=adapt_goal_network(seed,original,profile,network)
                p,q,audit=finalize_goal_candidate(p,original,profile,raw)
                if audit['status']!='PASS':raise ValueError('FINAL_GEOMETRY:'+str(audit['official_6_4_6_5_violations']))
                p,addresses=derive_building_addresses(p,profile)
                p['goal_candidate']=dict(candidate_id=key,mode_generated=mode,guide=guide,
                    topology_price_free=mode=='LENGTH',routing_guide_price_free=guide!='COST_SHARE',
                    conditional_building_service=True,from_imb_not_manual_route_seed=True)
                p['goal_delivery']=dict(scope='EJA02_PM_BOUNDARY',source_pm_fixed=True,nro_site_not_invented=True,
                    indoor_vertical_height_unknown=True,indoor_coverage_requires_confirmation=True,
                    pm_2048_price_is_two_1024_units_research_assumption=True,
                    osm_building_mask_incomplete=True,field_permissions_not_claimed=True)
                q=verify_and_quote(p);roles=verify_source_roles(p,tolerance=1e-8)
                if roles['status']=='FAIL':raise ValueError('ROLES:'+str(roles['errors'][:3]))
                dump(folder/'design-records.json',p);dump(folder/'verification.json',q);dump(folder/'adapter-audit.json',adapter)
                dump(folder/'finalization-audit.json',audit);dump(folder/'address-derivation.json',addresses);dump(folder/'roles.json',roles)
                row=dict(candidate=key,status='PASS',mode=mode,guide=guide,verification=q,records=str(folder/'design-records.json'))
                event(phase='CANDIDATE_FINISHED',candidate=key,status='PASS',cost=q['total_mad_with_10percent'],
                    cable_m=q['cable_m'],civil_m=q['civil_unique_m'],pbo=q['pbo_count'],bpe=q['bpe_count'],missing=q['mandatory_missing_count'])
            except Exception as err:
                row=dict(candidate=key,status='REJECTED',error=str(err));dump(folder/'rejection.json',row)
                (folder/'traceback.txt').write_text(traceback.format_exc(),encoding='utf-8')
                event(phase='CANDIDATE_REJECTED',candidate=key,error=str(err))
            ledger.append(row);dump(out/'ledger.json',ledger);dump(ROOT/'candidate-ledger.json',ledger)
    event(phase='PORTFOLIO_COMPLETE',evaluated=len(ledger),accepted=sum(r['status']=='PASS' for r in ledger))


if __name__=='__main__':run()
