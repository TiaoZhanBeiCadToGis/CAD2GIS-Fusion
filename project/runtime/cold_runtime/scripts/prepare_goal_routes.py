"""Persist new actual-entry corridor/tree candidates with bounded progress."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import time

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
import networkx as nx
from cad2gis.design.actual_entry_routing import prepare_public_graph,prepare_buildings,build_shared_tree,regularize_tree
from cad2gis.design.joint_distribution_tree import optimize_distribution_tree
from scripts.investigate_plan_service import dump,sha


def run(repo,output,limit=240.):
    base=repo/'project/data/output/local_confidential/plugin_demo_analysis';output.mkdir(parents=True,exist_ok=False)
    paths=dict(raw=base/'g56_constructible_20261101/alignment/LENGTH/static-catalog.json',
        original=base/'g58_full_service_20261102/source-audit/original-records.json',
        audit=base/'g58_full_service_20261102/source-audit/manual-building-audit.json',
        seed=base/'g58_full_service_20261102/final/LENGTH/design-records.json',
        sites=base/'g47_permitted_pm_sites_20261031/formal-site-registry.json')
    read=lambda p:json.loads(p.read_text(encoding='utf8'))
    source={k:read(p) for k,p in paths.items()};pins={str(p):sha(p) for p in paths.values()};start=time.monotonic()
    def progress(**row):
        row['elapsed_s']=round(time.monotonic()-start,2)
        with (output/'progress.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(row,ensure_ascii=True)+'\n')
        print(json.dumps(row,ensure_ascii=True),flush=True)
    graph,points=prepare_public_graph(source['raw']);pm_nodes={r['code']:r['node'] for r in source['sites']['sites']}
    progress(phase='PUBLIC_GRAPH_READY',nodes=len(graph),edges=graph.number_of_edges())
    original_boxes={r['CODE']:r for r in source['original']['layers']['BOITE']}
    manual={r['imb_code']:original_boxes[r['pbo_codes'][0]]['REF_PM'] for r in source['audit']['buildings']}
    incumbent=source['seed']['service_zone_design']['ownership'];modes=['COST','LENGTH'];ledger=[]
    for layout in ['SOURCE_SPLIT','CAPACITY_RISER']:
        buildings,options=prepare_buildings(source['raw'],source['original'],source['audit'],graph,points,layout=layout)
        dump(output/(layout+'-buildings.json'),buildings);dump(output/(layout+'-entry-options.json'),options)
        progress(phase='REAL_ENTRIES_READY',layout=layout,buildings=len(buildings),entry_alternatives=sum(map(len,options.values())),pbo=sum(len(v['slots']) for v in buildings.values()))
        distances={pm:nx.single_source_dijkstra_path_length(graph,n,weight='length_m') for pm,n in pm_nodes.items()}
        distance={b:{pm:min(distances[pm].get(o['node'],float('inf'))+o['length_m'] for o in opts) for pm in pm_nodes} for b,opts in options.items()}
        pms=sorted(pm_nodes);ordered=sorted(buildings,key=lambda b:(distance[b][pms[0]]-distance[b][pms[1]],b))
        assignments={'MANUAL':manual,'INCUMBENT':incumbent}
        assignments['NEAREST']={b:min(pms,key=lambda pm:(distance[b][pm],pm)) for b in buildings}
        for cut in [16,22,28,34]:assignments['EXCHANGE-'+str(cut)]={b:pms[0] if j<cut else pms[1] for j,b in enumerate(ordered)}
        # Every guide is evaluated under both objective modes, not only its own.
        for assignment_name,assignment in assignments.items():
            loads=Counter();ports=Counter()
            for b,pm in assignment.items():loads[pm]+=buildings[b]['units'];ports[pm]+=buildings[b]['ports']
            if any(ports[pm]>1024 or ports[pm]==0 for pm in pms):continue
            for guide in ['SPT','LENGTH_SHARE','COST_SHARE']:
                if time.monotonic()-start>limit:progress(phase='BATCH_TIME_LIMIT',evaluated=len(ledger));dump(output/'route-portfolio.json',ledger);return
                key=layout+'-'+assignment_name+'-'+guide;folder=output/key;folder.mkdir()
                progress(phase='NETWORK_START',candidate=key,loads=dict(loads),ports=dict(ports))
                district_trees=[]
                try:
                    for pm in pms:
                        owned={b for b,v in assignment.items() if v==pm}
                        tree=build_shared_tree(graph,pm_nodes[pm],{b:options[b] for b in owned},guide=guide)
                        tree,changes=regularize_tree(tree,source['raw'],buildings)
                        district_trees.append((pm,owned,tree,changes))
                    for mode in modes:
                        network=dict(metric_crs='EPSG:32629',mode=mode,candidate_id=key+'-'+mode,districts=[],
                            metadata=dict(layout=layout,assignment=assignment_name,guide=guide,whole_building_riser_assumption=layout=='CAPACITY_RISER',source_pins=pins))
                        for pm,owned,tree,changes in district_trees:
                            targets={buildings[b]['entry_node']:{'units':buildings[b]['units'],'ports':buildings[b]['ports']} for b in owned}
                            topology=optimize_distribution_tree(tree,pm_nodes[pm],targets,mode=mode,seconds=3.,on_progress=None)
                            if topology.get('status')!='PASS':raise ValueError('OPTICAL_TREE:'+str(topology)[:180])
                            network['districts'].append(dict(pm_code=pm,root=pm_nodes[pm],points={n:tree.nodes[n]['geometry'] for n in tree},
                                edges=[dict(from_node=a,to_node=b,**data) for a,b,data in tree.edges(data=True)],
                                topology=topology,buildings={b:buildings[b] for b in owned},straightening=changes))
                        dump(folder/(mode+'-network.json'),network)
                    row=dict(candidate=key,status='ROUTED')
                    progress(phase='NETWORK_ROUTED',candidate=key,tree_nodes=[len(t) for _,_,t,_ in district_trees])
                except Exception as error:
                    row=dict(candidate=key,status='REJECTED',error=str(error));dump(folder/'rejection.json',row)
                    progress(phase='NETWORK_REJECTED',candidate=key,error=str(error))
                ledger.append(row);dump(output/'route-portfolio.json',ledger)
    assert all(sha(p)==s for p,s in pins.items()),'PARENT_CHANGED'
    progress(phase='ROUTE_PORTFOLIO_FINISHED',evaluated=len(ledger),routed=sum(r['status']=='ROUTED' for r in ledger))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--seconds',type=float,default=240.)
    a=p.parse_args();run(a.repo,a.output,a.seconds)
