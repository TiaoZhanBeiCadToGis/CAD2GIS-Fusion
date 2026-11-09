"""Plan fixed-SITE/full-demand optimization on newly admitted image surfaces."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import json,sys,time,math,hashlib,traceback
import os
ROOT=Path(os.environ['FIBERWEAVE_PROJECT_ROOT']);WORK=Path(os.environ['FIBERWEAVE_SOLVER_ENGINE']);sys.path.insert(0,str(WORK));sys.stdout.reconfigure(encoding='utf8')
import networkx as nx
from shapely.geometry import shape,Point,LineString,mapping
from shapely.ops import transform,unary_union,substring
from pyproj import Transformer
from cad2gis.design.reviewed_surface_routing import admit_surfaces,road_policy,road_route_allowed,entry_line
from cad2gis.design.roadside_consolidation import build_side_steiner,refine_junctions,audit_road_traversals
from cad2gis.design.actual_entry_routing import regularize_tree,planarize_public_tree
from cad2gis.design.demand_feedback import demand_feedback_tree,partition_orders
from cad2gis.design.optical_partition import partition_optical_tree
from cad2gis.design.partition_refinement import refine_feeder_partition
from cad2gis.design.joint_distribution_tree import optimize_distribution_tree
from cad2gis.design.goal_network_adapter import adapt_goal_network
from cad2gis.design.goal_finalize import finalize_goal_candidate
from cad2gis.design.design_field_convergence import enrich_design_fields
from cad2gis.design.fixed_indoor_survey import configure_fixed_indoor
from cad2gis.design.building_address_derivation import derive_building_addresses
from cad2gis.design.full_service_candidates import verify_and_quote,PM_SPECS
OUT=Path(__file__).resolve().parent;INP=OUT/'inputs';GRAPH=OUT/'graph-01';START=time.monotonic()
PRICES={'SOUTERRAIN':340.,'COLONNE MONTANTE':50.,'IMMEUBLE':50.,'FACADE':50.}
TF=Transformer.from_crs(4326,32629,always_xy=True).transform;BACK=Transformer.from_crs(32629,4326,always_xy=True).transform
def read(p):return json.loads(p.read_text(encoding='utf8'))
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def event(**v):print(json.dumps(dict(**v,elapsed_seconds=round(time.monotonic()-START,2))),flush=True)
def load(p):
    r=read(p);g=nx.Graph();g.add_nodes_from(r['nodes'].items())
    for e in r['edges']:g.add_edge(e['from_node'],e['to_node'],**{k:v for k,v in e.items() if k not in ['from_node','to_node']})
    return g
def serial(g):return dict(nodes=dict(g.nodes(data=True)),edges=[dict(from_node=a,to_node=b,**d) for a,b,d in g.edges(data=True)])
def pathline(g,a,b):
    walk=nx.shortest_path(g,a,b,weight='length_m');coords=[]
    for x,y in zip(walk,walk[1:]):
        xy=list(shape(g[x][y]['geometry']).coords);p=shape(g.nodes[x]['geometry'])
        if Point(xy[-1]).distance(p)<Point(xy[0]).distance(p):xy.reverse()
        coords.extend(xy if not coords else xy[1:])
    return LineString(coords)

def transport_seed(public,contacts):
    p=deepcopy(read(INP/'schema-bootstrap.json'));profile=read(INP/'source-profile.json');source=read(INP/'original-records.json')
    original_sites=deepcopy(p['layers']['SITE']);original_pbo=[deepcopy(r) for r in p['layers']['BOITE'] if r['properties']['TYPE']=='PBO']
    for k in ['field_convergence','quality','fixed_indoor_contract','fixed_indoor_source_inventory']:p.pop(k,None)
    used={r['properties']['CODE'] for rows in p['layers'].values() for r in rows}|{r['CODE'] for rows in source['layers'].values() for r in rows}
    def code(prefix):
        i=1
        while prefix+f'{i:04d}' in used:i+=1
        assert i<10000;value=prefix+f'{i:04d}';used.add(value);return value
    def emit(layer,g,**props):
        values=dict.fromkeys(p['schema'][layer]);values.update(props)
        geo=mapping(transform(BACK,g))
        if 'X' in values:values.update(X=geo['coordinates'][0],Y=geo['coordinates'][1])
        row=dict(geometry=geo,properties=values);p['layers'][layer].append(row);return row
    branch=contacts['transport_junction'];branch_code=branch['code'];assert branch_code not in {r['CODE'] for r in source['layers']['BOITE']}
    branchpoint=shape(public.nodes[branch['node']]['geometry']);b=next(r for r in p['layers']['BOITE'] if r['properties']['CODE']==branch_code)
    b['geometry']=mapping(transform(BACK,branchpoint));b['properties'].update(X=b['geometry']['coordinates'][0],Y=b['geometry']['coordinates'][1],COMMENT='PROPOSED_TRANSPORT_JUNCTION_NEW_SURFACE')
    support_nodes={}
    for identifier,node in {**contacts['sites'],branch_code:branch['node']}.items():
        point=shape(public.nodes[node]['geometry']);sid=code('UNF-CHA-');emit('PTECH',point,CODE=sid,NOM=sid,TYPE='CHAMBRE',NATURE='L2T',NB_BOITIERS=1 if identifier==branch_code else 0,STATUT='EN PROJET',COMMENT='PROPOSED;TRANSPORT_ACCESS')
        support_nodes[identifier]=sid
    b['properties']['CODE_PTC']=support_nodes[branch_code]
    cable_paths=p['association_expectations']['cable_paths'];ledger=[]
    for cable in p['layers']['CABLE']:
        cp=cable['properties']
        if cp['TYPE_CABLE']!='TRANSPORT':continue
        a,z=cp['ORIGINE'],cp['EXTREMITE'];nodes={**contacts['sites'],branch_code:branch['node']};line=pathline(public,nodes[a],nodes[z])
        count=max(1,math.ceil((line.length-1e-7)/100));keys=[];previous=support_nodes[a]
        for i in range(count):
            part=substring(line,line.length*i/count,line.length*(i+1)/count)
            if i==count-1:end=support_nodes[z]
            else:
                end=code('UNF-CHA-');emit('PTECH',Point(part.coords[-1]),CODE=end,NOM=end,TYPE='CHAMBRE',NATURE='L2T',NB_BOITIERS=0,STATUT='EN PROJET',COMMENT='PROPOSED;TRANSPORT_PULLING_SPAN')
            inf=code('UNF-INF-');emit('INFRASTRUCTURE',part,CODE=inf,NOM=inf,ORIGINE=previous,EXTREMITE=end,TYPE='SOUTERRAIN',TYPE_LOG=None,COMPOSITION='2WAY',LONGUEUR=part.length,STATUT='EN PROJET',COMMENT='NEW_SURFACE_TRANSPORT_PATH')
            keys.append(inf);previous=end
        cable['geometry']=mapping(transform(BACK,line));cp.update(LONGUEUR=line.length,CODE_INFRA=keys[0] if len(keys)==1 else None,COMMENT='NEW_SURFACE_TRANSPORT_ROUTE;RETAINED_CORE_CAPACITY')
        cable_paths[cp['CODE']]=keys;ledger.append(dict(cable=cp['CODE'],length_m=line.length,capacity=cp['CAPACITE']))
    for row in p['layers']['INFRASTRUCTURE']:row['properties']['TYPE_LOG']=None
    p['relationships']['cable_infrastructure']=[dict(cable_code=c,infrastructure_code=k,order=i) for c,keys in cable_paths.items() for i,k in enumerate(keys)]
    p['relationships']['model_codes']=[dict(layer=l,code=r['properties']['CODE'],model_id='PLAN_SURFACE_SEED:'+r['properties']['CODE']) for l,rows in p['layers'].items() for r in rows]
    valid={(l,r['properties']['CODE']) for l,rows in p['layers'].items() for r in rows};p['field_evidence']=[e for e in p['field_evidence'] if (e['layer'],e['code']) in valid]
    p=enrich_design_fields(p,profile)
    assert p['layers']['SITE']==original_sites
    assert [r for r in p['layers']['BOITE'] if r['properties']['TYPE']=='PBO']==original_pbo
    dump(INP/'transport-seed.json',p);dump(INP/'transport-routing-audit.json',dict(status='PASS',junction=branch,cables=ledger,source_site_changed=False,source_pbo_changed=False,indoor_geometry_changed=False,retained_transport_capacity=True))
    return p

def prepare():
    public=load(GRAPH/'public-graph.json');contacts=read(GRAPH/'site-contacts.json');seed=transport_seed(public,contacts);buildings=read(INP/'buildings.json');options=read(GRAPH/'entry-options.json')
    scope=transform(TF,shape(seed['service_zone_design']['boundary_geometry'])).buffer(.0005)
    public.remove_edges_from([(a,b) for a,b,d in public.edges(data=True) if not scope.covers(shape(d['geometry']))]);public.remove_nodes_from(list(nx.isolates(public)))
    pms=sorted(c for c,r in contacts['sites'].items() if c!='JAD-MAR1076')
    assert all(contacts['sites'][pm] in public for pm in pms)
    options={c:[r for r in rows if r['node'] in public and scope.covers(shape(r['geometry']))] for c,rows in options.items()}
    assert all(options.values()),[c for c,v in options.items() if not v]
    distance={pm:nx.single_source_dijkstra_path_length(public,contacts['sites'][pm],weight='length_m') for pm in pms}
    costs={c:{pm:min(distance[pm].get(r['node'],math.inf)+r['length_m'] for r in rows) for pm in pms} for c,rows in options.items()}
    old=seed['service_zone_design']['ownership'];assert set(old)==set(buildings)
    assignments={'CURRENT':old,'NEAREST':{c:min(pms,key=lambda pm:(costs[c][pm],pm)) for c in buildings}}
    ordered=sorted(buildings,key=lambda c:(costs[c][pms[0]]-costs[c][pms[1]],c))
    for cut in [28,34,38,40]:assignments['CUT'+str(cut)]={c:pms[0] if i<cut else pms[1] for i,c in enumerate(ordered)}
    good={};seen=set()
    for name,assignment in assignments.items():
        ports={pm:sum(buildings[c]['ports'] for c,p in assignment.items() if p==pm) for pm in pms}
        key=tuple(sorted(assignment.items()))
        if key in seen or any(v<=0 or v>1024 for v in ports.values()):continue
        seen.add(key);good[name]=dict(ownership=assignment,ports=ports)
    folder=OUT/'prepared';folder.mkdir(exist_ok=False);dump(folder/'public-graph.json',serial(public));dump(folder/'entry-options.json',options);dump(folder/'assignments.json',good)
    event(status='PREPARED',distribution_nodes=len(public),distribution_edges=public.number_of_edges(),assignments={n:r['ports'] for n,r in good.items()})

def screen(assignment_name,mode):
    public=load(OUT/'prepared/public-graph.json');options=read(OUT/'prepared/entry-options.json');assignment=read(OUT/'prepared/assignments.json')[assignment_name]['ownership']
    contacts=read(GRAPH/'site-contacts.json');buildings=read(INP/'buildings.json');raw=read(GRAPH/'raw-road-catalog.json');policy=admit_surfaces(read(INP/'design-surfaces.json'));road=road_policy(policy['roads'],verge_m=1.)
    scope=transform(TF,shape(read(INP/'schema-bootstrap.json')['service_zone_design']['boundary_geometry'])).buffer(.0005)
    policy['fixed_entry_points']={c:[shape(b['slots'][0]['geometry'])] for c,b in buildings.items()}
    roofs=list(policy['buildings'].values());pool=[shape(d['geometry']) for n,d in public.nodes(data=True) if not n.startswith('site:')]
    def price(p):
        if road['core'].covers(p):return 6000.
        ds=sorted((p.distance(g),i) for i,g in enumerate(roofs))
        if ds[0][0]>1.5 or len(ds)>1 and ds[1][0]-ds[0][0]<=.1:return 6000.
        return 150. if roofs[ds[0][1]].covers(p) else 100.
    def valid(g):return scope.covers(g) and policy['public_allowed'].buffer(.001).covers(g) and road_route_allowed(g,road)
    def private(owner,g):
        target=shape(buildings[owner]['slots'][0]['geometry']);other=Point(g.coords[0] if Point(g.coords[-1]).distance(target)<.001 else g.coords[-1])
        accepted=entry_line(other,target,owner,policy)
        return scope.covers(g) and accepted is not None and accepted.hausdorff_distance(g)<.002 and g.intersection(road['_audit_core']).length<.01
    folder=OUT/'screens-v2'/(assignment_name+'-'+mode);folder.mkdir(parents=True,exist_ok=False);districts=[]
    for pm in sorted(set(assignment.values())):
        root=contacts['sites'][pm];owned={c:b for c,b in buildings.items() if assignment[c]==pm};local_options={c:options[c] for c in owned};ts={b['entry_node']:dict(units=b['units'],ports=b['ports']) for b in owned.values()}
        tree=build_side_steiner(public,root,local_options,host_strategy='NEAREST')
        tree,changes=regularize_tree(tree,raw,owned,candidate_validator=lambda g:valid(g) or any(private(c,g) for c,b in owned.items() if min(Point(g.coords[-1]).distance(shape(b['slots'][0]['geometry'])),Point(g.coords[0]).distance(shape(b['slots'][0]['geometry'])))<.001))
        tree,planar=planarize_public_tree(tree,root,set(ts))
        tree,feedback=demand_feedback_tree(tree,public,root,ts,civil_weight=340. if mode=='COST' else 1.,distance_weight=1. if mode=='COST' else .01,seconds=3.,max_evaluations=1000)
        tree,relocation=refine_junctions(tree,root=root,node_candidates=pool,public_validator=valid,private_validator=private,support_cost=price,mode=mode,radius_m=8,max_passes=1,seconds=8.)
        tree,planar2=planarize_public_tree(tree,root,set(ts))
        for n,d in tree.nodes(data=True):d['support_cost_mad']=6000. if n==root else price(shape(d['geometry']))
        treefile=folder/(pm+'-tree.json');dump(treefile,serial(tree));plans=[];ports=sum(v['ports'] for v in ts.values());minimum=math.ceil(ports/288)
        orders=partition_orders(tree,root,ts);selected_orders=[orders[i] for i in sorted({0,min(2,len(orders)-1),len(orders)-1})]
        for order in selected_orders:
            plans+=partition_optical_tree(tree,root,ts,mode=mode,group_counts=tuple(range(minimum,min(6,minimum+2)+1)),group_seconds=.008,order=order)
        assert plans,('NO_FEEDER_PLAN',pm)
        best=min(plans,key=lambda r:r['score']);result=refine_feeder_partition(tree,root,ts,best['groups'],mode=mode,seconds=8.,max_evaluations=160,proposals_per_pass=48,archive_size=3,group_seconds=.01)
        assert result['status']=='PASS'
        alternatives=[dict(mode=mode,groups=best['groups'],group_count=best['group_count'],score=best['score']),*result['archive']]
        dump(folder/(pm+'-plans.json'),alternatives)
        districts.append(dict(pm=pm,root=root,buildings=owned,tree=str(treefile),alternatives=str(folder/(pm+'-plans.json'))))
        dump(folder/(pm+'-audit.json'),dict(feedback=feedback,relocation=relocation,planar=planar2,refinement_trace=result['trace']))
        event(phase='DISTRICT_SCREENED',assignment=assignment_name,mode=mode,pm=pm,buildings=len(owned),ports=ports,physical_m=sum(d['length_m'] for _,_,d in tree.edges(data=True)),plans=len(alternatives))
    dump(folder/'districts.json',districts);event(status='SCREEN_COMPLETE',assignment=assignment_name,mode=mode)

def replay(assignment_name,mode,choice=0):
    folder=OUT/'screens-v2'/(assignment_name+'-'+mode);districts=read(folder/'districts.json');network=dict(metric_crs='EPSG:32629',mode=mode,candidate_id=assignment_name+'-'+mode+'-'+str(choice),districts=[])
    for district in districts:
        tree=load(Path(district['tree']));plans=read(Path(district['alternatives']));plan=plans[min(choice,len(plans)-1)];root=district['root'];buildings=district['buildings'];targets={b['entry_node']:dict(units=b['units'],ports=b['ports']) for b in buildings.values()};merged=nx.Graph();devices={};links=[]
        for i,group in enumerate(plan['groups']):
            local=tree.subgraph(group['tree_nodes']).copy();top=optimize_distribution_tree(local,root,{n:targets[n] for n in group['targets']},mode=mode,seconds=1.,price_supports=mode=='COST',root_outlet_limit=1);assert top['status']=='PASS'
            rename={n:n if n==root or n.startswith('entry:') else 'feeder'+str(i+1)+':'+n for n in local};merged=nx.compose(merged,nx.relabel_nodes(local,rename,copy=True));devices.update({rename[n]:c for n,c in top['devices'].items()})
            links += [dict(**{k:v for k,v in l.items() if k not in ['from_node','to_node','path_nodes']},from_node=rename[l['from_node']],to_node=rename[l['to_node']],path_nodes=[rename[n] for n in l['path_nodes']]) for l in top['links']]
        network['districts'].append(dict(pm_code=district['pm'],root=root,points={n:merged.nodes[n]['geometry'] for n in merged},edges=[dict(from_node=a,to_node=b,**d) for a,b,d in merged.edges(data=True)],topology=dict(status='PASS',devices=devices,links=links),buildings=buildings,straightening=[]))
    return package_network(network)

def package_network(network):
    assignment_name,mode,choice=network['candidate_id'].rsplit('-',2);choice=int(choice)
    dest=OUT/'replays-v2'/network['candidate_id'];dest.mkdir(parents=True,exist_ok=False);dump(dest/'network.json',network)
    seed=read(INP/'transport-seed.json');source=read(INP/'original-records.json');profile=read(INP/'source-profile.json');raw=read(GRAPH/'raw-road-catalog.json')
    p,adapter=adapt_goal_network(seed,source,profile,network);p['cost_policy']=dict(infrastructure_unit_prices_mad=PRICES,contingency_fraction=0,vat_added=False)
    p,q,final=finalize_goal_candidate(p,source,profile,raw);assert final['status']=='PASS'
    p,_=derive_building_addresses(p,profile);p['goal_delivery']=dict(scope='NRO_PM_TO_IMB_FIXED_SOURCE_INDOOR',surface_input='PLAN_CORRECTED_0017_0016_ROOF0_ROAD1',boundary_tolerance_m=0,road_boundary_tolerance_m=1,entry_pose='SOUTERRAIN',greenery_cost_penalty=0,permissions_confirmed=False)
    p['goal_candidate']=dict(mode_generated=mode,algorithm='SHARED_TREE_DEMAND_FEEDBACK_8M_JUNCTION_AND_NONCONTIGUOUS_FEEDERS',assignment=assignment_name,portfolio_choice=choice,manual_exterior_route_seed=False)
    p,indoor=configure_fixed_indoor(p,source,profile,resource_policy=dict(fibres_per_unit=1,reserve_fraction=0,max_parallel_cables=1),mode=mode);q=verify_and_quote(p)
    assert q['households']==1018 and q['pbo_count']==100 and q['pbo_ports']==1272 and indoor['terminal_connections']==51
    cable=sum(r['properties']['LONGUEUR'] for r in p['layers']['CABLE']);inf=sum(r['properties']['LONGUEUR'] for r in p['layers']['INFRASTRUCTURE'])
    account=dict(total_mad=sum(q['cost_components'].values()),cost_components_mad=q['cost_components'],cable_field_m=cable,infra_field_m=inf,joint_field_m=cable+inf,contingency_fraction=0)
    road=road_policy(admit_surfaces(read(INP/'design-surfaces.json'))['roads'],verge_m=1.);cross=audit_road_traversals([transform(TF,shape(r['geometry'])) for r in p['layers']['INFRASTRUCTURE'] if r['properties']['TYPE']=='SOUTERRAIN'],road)
    for name,value in [('design-records',p),('verification',q),('adapter-audit',adapter),('finalization-audit',final),('indoor-audit',indoor),('accounting',account),('crossing-audit',cross)]:dump(dest/(name+'.json'),value)
    assert all(sha(Path(p))==v for p,v in read(OUT/'source-pins.json').items())
    event(status='REPLAY_COMPLETE',candidate=network['candidate_id'],accounting=account,ptech=q['ptech_types'],bpe=q['bpe_count'],crossings={k:v for k,v in cross.items() if k!='events'})

if __name__=='__main__':
    args=sys.argv[1:]
    if args[0]=='prepare':prepare()
    elif args[0]=='screen':screen(args[1],args[2])
    elif args[0]=='replay':replay(args[1],args[2],int(args[3]) if len(args)>3 else 0)
    elif args[0]=='replay_saved':package_network(read(OUT/'replays'/(args[1]+'-'+args[2]+'-'+args[3])/'network.json'))
    else:raise ValueError('PHASE')
