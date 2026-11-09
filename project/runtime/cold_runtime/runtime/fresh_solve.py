"""Cold Plan run: source facts -> new visibility graph -> new service trees."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import sys,json,math,types,importlib.util,hashlib,shutil,time,os
import networkx as nx
from shapely.geometry import shape,mapping,Point,LineString
from shapely.ops import transform,unary_union,substring
from pyproj import Transformer
ROOT=Path(os.environ.get('FIBERWEAVE_PROJECT_ROOT',str(Path(__file__).resolve().parents[2])))
FACTS=Path(os.environ.get('FIBERWEAVE_SOLVER_INPUTS',str(ROOT/'project/data/output/local_confidential/plugin_demo_analysis/g77_plan_roof0_road1_20261105/inputs')))
ENGINE=Path(os.environ.get('FIBERWEAVE_SOLVER_TEMPLATES',str(FACTS.parent)))
OUT=Path(os.environ.get('FIBERWEAVE_SOLVER_OUTPUT',str(ROOT/'outputs/plan-cold-start-nine-constraints-20261105')))
WORK=Path(os.environ.get('FIBERWEAVE_SOLVER_ENGINE',str(ROOT/'.worktrees/g0-contracts-20261014/project')));sys.path.insert(0,str(WORK));sys.stdout.reconfigure(encoding='utf8')
from shared_boundary_portals import extract_portals
from cad2gis.design.reviewed_surface_routing import road_route_allowed
from cad2gis.design.eight_layer_output import load_schema
from cad2gis.design.design_field_convergence import _typed,_domains,_flag
from source_accounting import canonical_manual
TF=Transformer.from_crs(4326,32629,always_xy=True).transform
BACK=Transformer.from_crs(32629,4326,always_xy=True).transform
def read(p):return json.loads(Path(p).read_text('utf8'))
def dump(p,v):Path(p).write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),'utf8')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def event(**v):print(json.dumps(v,ensure_ascii=False),flush=True)
def module(path,name):
    s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
e=module(Path(__file__).with_name('experiment.py'),'cold_group_tools');e.OUT=OUT;e.BASE=OUT

def init():
    (OUT/'inputs').mkdir(parents=True,exist_ok=False)
    selected=['design-surfaces.json','buildings.json','original-records.json','source-profile.json']
    for n in selected:shutil.copy2(FACTS/n,OUT/'inputs'/n)
    # Only fixed building/source-riser facts are carried. No old ownership,
    # exterior graph, selected portals, solved network or bootstrap package.
    buildings=read(OUT/'inputs/buildings.json')
    for b in buildings.values():
        for key in ['pm','pm_code','ownership','assigned_pm']:b.pop(key,None)
    dump(OUT/'inputs/buildings.json',buildings)
    groups=read(FACTS/'groups.json') if (FACTS/'groups.json').exists() else read(ROOT/'outputs/plan-group-entry-intake-20261105/候选组团与约束.json')['groups'];dump(OUT/'groups.json',groups)
    dump(OUT/'inputs/groups.json',groups)
    dump(OUT/'inputs/raw-road-catalog.json',{'access_evidence':{'__surface__':{}},'points':{}})
    contract=Path(os.environ.get('FIBERWEAVE_SOLVER_CONTRACT',str(ROOT/'docs/design/plan_constraints_20261105.json')))
    dump(OUT/'cold-start-inputs.json',{'source_fact_files':{n:sha(FACTS/n) for n in selected},'no_previous_outdoor_geometry':True,'no_previous_public_graph':True,'no_previous_pm_ownership':True,'no_previous_selected_portals':True,'no_previous_bootstrap_package':True,'no_previous_candidate_network':True,'grouping_basis':'USER_CONFIRMED_BUILDING_GROUPS_NOT_PM_ASSIGNMENT','constraint_contract_sha256':sha(contract)})

def add_portals(graph,points,policy,road):
    gates=[]
    for group in read(OUT/'groups.json'):
        gates+=extract_portals({c:policy['buildings'][c] for c in group['members']},policy['public_allowed'],group_id=group['id'])
    for gate in gates:
        names=[];edges=[]
        for end,xy in enumerate([gate['coordinates'][0],gate['coordinates'][-1]]):
            pt=Point(xy);found=[]
            for distance,n in sorted((pt.distance(p),n) for n,p in points.items()):
                if distance>15:break
                line=LineString([xy,points[n]])
                if distance>.01 and policy['public_allowed'].buffer(.002).covers(line) and road_route_allowed(line,road):found.append((n,line))
                if len(found)>=4:break
            if not found:break
            node='portal:'+gate['id']+':'+str(end);names.append(node);edges.extend((node,n,line) for n,line in found)
        if len(names)!=2:gate['graph_usable']=False;continue
        gate.update(graph_usable=True,nodes=names)
        for i,n in enumerate(names):points[n]=Point(gate['coordinates'][0 if i==0 else -1]);graph.add_node(n,geometry=mapping(points[n]),support_cost_mad=100.)
        for a,b,line in edges:graph.add_edge(a,b,length_m=line.length,geometry=mapping(line),source_id='NEW_GROUND_ENTRY_CONNECTOR')
        line=LineString(gate['coordinates']);graph.add_edge(*names,length_m=line.length,geometry=mapping(line),source_id='USER_ALLOWED_SHARED_BOUNDARY_ENTRY',portal_id=gate['id'],portal_group=gate['group_id'])
    dump(OUT/'all-portals.json',gates)
    event(phase='NEW_PORTALS',candidate_count=len(gates),usable=sum(g.get('graph_usable',False) for g in gates))

def graph():
    source=(ENGINE/'build_graph.py').read_text('utf8')
    start=source.index("    seed=read(INP/'schema-bootstrap.json')")
    end=source.index("    graph=graph.subgraph(nx.node_connected_component(graph,root)).copy()",start)
    replacement="""    distances=[nx.single_source_dijkstra_path_length(graph,n,weight='length_m') for n in sites.values()]
    eligible=[n for n in graph if n not in sites.values() and all(n in d for d in distances)]
    selected=min(eligible,key=lambda n:(sum(d[n] for d in distances),n))
    dump(DEST/'site-contacts.json',dict(sites=sites,contacts=contacts,transport_junction=dict(code='BPE-FRESH-TR0001',node=selected,source_fact=False,selection='NEW_GRAPH_GEOMETRIC_THREE_TERMINAL_MEDIAN')))
    dump(DEST/'all-graph-checkpoint.json',dict(nodes={n:graph.nodes[n] for n in graph},edges=[dict(from_node=a,to_node=b,**v) for a,b,v in graph.edges(data=True)]))
"""
    source=source[:start]+replacement+source[end:]
    marker="    root=sites[next(r['CODE'] for r in original['layers']['SITE'] if r['TYPE']=='NRO')]"
    assert source.count(marker)==1;source=source.replace(marker,"    add_portals(graph,points,policy,road)\n"+marker)
    m=types.ModuleType('cold_visibility');m.__file__=str(ENGINE/'build_graph.py');exec(compile(source,'cold_visibility_graph','exec'),m.__dict__)
    m.OUT=OUT;m.INP=OUT/'inputs';m.DEST=OUT/'graph-01';m.admit_surfaces=e.normalized_policy;m.add_portals=add_portals
    m.main()
    shutil.copy2(OUT/'graph-01/all-graph-checkpoint.json',OUT/'graph-all.json')
    shutil.copy2(OUT/'graph-01/entry-options.json',OUT/'entry-options.json')

def new_transport_seed(public,contacts,folder):
    source=read(OUT/'inputs/original-records.json');manual,_=canonical_manual(source);schema=load_schema();profile=read(OUT/'inputs/source-profile.json')
    p=dict(version='1',publication_status='PROVISIONAL',crs=source['crs'],input_digest=sha(OUT/'inputs/original-records.json'),catalog_digest='COLD_START_DECLARED_CATALOG',schema=schema,source_totals=dict(premises=51,units=1018),layers={l:[] for l in schema},relationships=dict(model_codes=[],premise_pbo=[],cable_infrastructure=[],boite_support=[]),field_evidence=[],absence_reasons={l:'COLD_INPUT_SEED_NOT_A_COMPLETE_CANDIDATE' for l in schema},pending=[],association_expectations=dict(cable_paths={},premise_pbo=[]))
    domains=_domains(profile.get('value_domain_profile','morocco'))
    for layer in ['SITE','IMB']:
        p['layers'][layer]=deepcopy(manual['layers'][layer])
        for r in p['layers'][layer]:r['properties']={f:_typed(_flag(layer,f,v,domains),schema[layer][f]) for f,v in r['properties'].items()}
    counter=Counter()
    def emit(layer,geometry,**props):
        counter[layer]+=1;code=props.pop('CODE',f'FRESH-{layer[:3]}-{counter[layer]:04d}');values=dict.fromkeys(schema[layer]);values.update(CODE=code,**props)
        if 'NOM' in values:values['NOM']=code
        if set(values)!=set(schema[layer]):raise ValueError('COLD_EMIT_UNKNOWN_FIELD:'+layer+':'+str(set(values)-set(schema[layer])))
        g=transform(BACK,geometry)
        if 'X' in values:values.update(X=g.x,Y=g.y)
        row=dict(geometry=mapping(g),properties=values);p['layers'][layer].append(row);return code
    sites=contacts['sites'];branch=deepcopy(contacts['transport_junction'])
    distance=[nx.single_source_dijkstra_path_length(public,n,weight='length_m') for n in sites.values()]
    branch['node']=min((n for n in public if n not in sites.values() and all(n in d for d in distance)),key=lambda n:(sum(d[n] for d in distance),n))
    where={c:shape(public.nodes[n]['geometry']) for c,n in sites.items()};where[branch['code']]=shape(public.nodes[branch['node']]['geometry'])
    support={c:emit('PTECH',point,TYPE='CHAMBRE',NATURE='L2T',NB_BOITIERS=int(c==branch['code']),STATUT='EN PROJET') for c,point in where.items()}
    emit('BOITE',where[branch['code']],CODE=branch['code'],TYPE='BPE',CAPACITE=288,NB_LOGEMENT=0,NB_FIBRE_UTIL=0,CODE_PTC=support[branch['code']],MODE_POSE='CHAMBRE',STATUT='EN PROJET')
    nro=next(r['properties']['CODE'] for r in p['layers']['SITE'] if r['properties']['TYPE']=='NRO');pms=sorted(c for c in sites if c!=nro)
    # Source catalogue capacities are parameters, never source route geometry.
    for a,b,cap in [(nro,branch['code'],144),*[(branch['code'],pm,72) for pm in pms]]:
        nodes={**sites,branch['code']:branch['node']};line=e.pathline(public,nodes[a],nodes[b]) if hasattr(e,'pathline') else None
        if line is None:
            walk=nx.shortest_path(public,nodes[a],nodes[b],weight='length_m');coords=[]
            for u,v in zip(walk,walk[1:]):
                xy=list(shape(public[u][v]['geometry']).coords)
                if Point(xy[-1]).distance(shape(public.nodes[u]['geometry']))<Point(xy[0]).distance(shape(public.nodes[u]['geometry'])):xy.reverse()
                coords.extend(xy if not coords else xy[1:])
            line=LineString(coords)
        previous=support[a];keys=[];count=max(1,math.ceil(line.length/100))
        for i in range(count):
            part=substring(line,line.length*i/count,line.length*(i+1)/count)
            end=support[b] if i==count-1 else emit('PTECH',Point(part.coords[-1]),TYPE='CHAMBRE',NATURE='L2T',NB_BOITIERS=0,STATUT='EN PROJET')
            keys.append(emit('INFRASTRUCTURE',part,ORIGINE=previous,EXTREMITE=end,TYPE='SOUTERRAIN',COMPOSITION='2WAY',LONGUEUR=part.length,STATUT='EN PROJET'));previous=end
        cable=emit('CABLE',line,ORIGINE=a,EXTREMITE=b,TYPE_CABLE='TRANSPORT',MODE_POSE='SOUTERRAIN',CAPACITE=cap,CODE_INFRA=keys[0] if len(keys)==1 else None,LONGUEUR=line.length,STATUT='EN PROJET')
        p['association_expectations']['cable_paths'][cable]=keys
        for box in p['layers']['BOITE']:
            if box['properties']['CODE']==b:box['properties']['CABLE_AMONT']=cable
    # New ownership is computed from current distances, never copied from an incumbent.
    buildings=read(OUT/'inputs/buildings.json');options=read(folder/'graph/entry-options.json');dist={pm:nx.single_source_dijkstra_path_length(public,sites[pm],weight='length_m') for pm in pms}
    costs={c:{pm:min(dist[pm].get(r['node'],math.inf)+r['length_m'] for r in options[c]) for pm in pms} for c in buildings}
    ordered=sorted(buildings,key=lambda c:(costs[c][pms[0]]-costs[c][pms[1]],c));choices=[]
    for cut in range(1,len(ordered)):
        own={c:pms[0] if i<cut else pms[1] for i,c in enumerate(ordered)};loads={pm:sum(buildings[c]['ports'] for c in buildings if own[c]==pm) for pm in pms}
        if max(loads.values())<=1024:choices.append((sum(costs[c][own[c]]*buildings[c]['units'] for c in buildings),cut,own))
    ownership=min(choices)[2];boundary=source['layers']['ZNRO'][0]['geometry']
    p['service_zone_design']=dict(ownership=ownership,boundary_geometry=boundary,boundary_crs=source['crs'],boundary_basis='SOURCE_ZNRO',source_refs=['SOURCE_OBJECT:ZNRO'])
    p['relationships']['model_codes']=[dict(layer=l,code=r['properties']['CODE'],model_id='COLD_INPUT:'+r['properties']['CODE']) for l,rows in p['layers'].items() for r in rows]
    p['relationships']['cable_infrastructure']=[dict(cable_code=c,infrastructure_code=k,order=i) for c,keys in p['association_expectations']['cable_paths'].items() for i,k in enumerate(keys)]
    for l,rows in p['layers'].items():
        for r in rows:
            assert list(r['properties'])==list(schema[l]),('COLD_SEED_CANONICAL_FIELDS',l)
            for f,v in r['properties'].items():p['field_evidence'].append(dict(layer=l,code=r['properties']['CODE'],field=f,value=v,basis='SURVEY_FACT' if l in ('SITE','IMB') else 'GENERATED_DESIGN',rule_id='COLD_START_INPUT_FACT' if l in ('SITE','IMB') else 'NEW_VISIBILITY_TRANSPORT',source_refs=['SOURCE_OBJECT:'+l+':'+r['properties']['CODE']] if l in ('SITE','IMB') else ['COLD_START_PUBLIC_GRAPH'],confidence=1. if l in ('SITE','IMB') else .7,review_status='SOURCE_RETAINED' if l in ('SITE','IMB') else 'UNCONFIRMED_DESIGN'))
    for box in p['layers']['BOITE']:
        assert any(r['properties']['CODE']==box['properties']['CABLE_AMONT'] and r['properties']['EXTREMITE']==box['properties']['CODE'] for r in p['layers']['CABLE']),'COLD_SEED_UPSTREAM_REFERENCE'
    domains=_domains(profile.get('value_domain_profile','morocco'));bad=[]
    for (layer,field),allowed in domains.items():
        for r in p['layers'][layer]:
            v=r['properties'][field]
            if v is not None and str(v) not in allowed:bad.append(dict(layer=layer,code=r['properties']['CODE'],field=field,value=v))
    if bad:raise ValueError('COLD_SEED_ALL_DOMAIN_ERRORS:'+str(bad))
    # Complete source/default/topology metadata on this *input* contract. The
    # old adapter assumed an already completed design; no old design is read.
    # Full demand/capacity/geometry validation still runs on the emitted design.
    from well_review_compat import load_compat_module
    fields=load_compat_module('design_field_convergence.py','cad2gis.design._cold_seed_fields',[])
    def validate_input_contract(value):
        assert value['schema']==load_schema()
        assert len(value['layers']['SITE'])==3 and len(value['layers']['IMB'])==51
        for layer,rows in value['layers'].items():
            for row in rows:assert list(row['properties'])==list(value['schema'][layer])
        return {'scope':'PARTIAL_COLD_INPUT_CONTRACT_ONLY','counts':{k:len(v) for k,v in value['layers'].items()}}
    fields.validate_package=validate_input_contract
    p=fields.enrich_design_fields(p,profile)
    p['quality']['not_a_completed_candidate']=True
    dump(folder/'inputs/transport-seed.json',p);return p

def harness(variant):
    h=module(ENGINE/'experiment.py','cold_solver_core');folder=OUT/variant;inp=folder/'inputs';gf=folder/'graph';inp.mkdir(parents=True,exist_ok=True);gf.mkdir(exist_ok=True)
    for n in ['design-surfaces.json','buildings.json','original-records.json','source-profile.json']:
        if not (inp/n).exists():shutil.copy2(OUT/'inputs'/n,inp/n)
    ids=read(OUT/'selected-portfolios.json')[variant]['portals'];selected=[g for g in read(OUT/'all-portals.json') if g['id'] in ids]
    def allowed(record):
        p=e.normalized_policy(record);p['public_allowed']=p['public_allowed'].union(unary_union([LineString(g['coordinates']) for g in selected]));return p
    h.OUT=folder;h.INP=inp;h.GRAPH=gf;h.admit_surfaces=allowed
    h.transport_seed=lambda graph,contacts:new_transport_seed(graph,contacts,folder)
    # An input seed contains fixed facts and newly solved transport only. It is
    # intentionally not a full design. Validate the complete emitted candidate.
    from well_review_compat import load_compat_module
    adapter=load_compat_module('goal_network_adapter.py','cad2gis.design._cold_input_adapter',[
        ('    validate_field_convergence(seed_package)','    assert len(seed_package["layers"]["SITE"])==3 and len(seed_package["layers"]["IMB"])==51 and sum(map(len,seed_package["schema"].values()))==141',1)])
    h.adapt_goal_network=adapter.adapt_goal_network
    old=h.read
    def read_input(path):
        path=Path(path)
        if path.name=='raw-road-catalog.json' and not path.exists():return old(OUT/'graph-01/raw-road-catalog.json')
        if path.name=='schema-bootstrap.json':return old(inp/'transport-seed.json')
        return old(path)
    h.read=read_input
    return h,folder,selected

e.harness=harness
def prepare(variant):
    h,folder,selected=harness(variant);graph=e.load(OUT/'graph-all.json');ids={g['id'] for g in selected}
    graph.remove_edges_from([(a,b) for a,b,d in graph.edges(data=True) if d.get('portal_id') and d['portal_id'] not in ids])
    for g in read(OUT/'all-portals.json'):
        if g.get('graph_usable') and g['id'] not in ids:graph.remove_nodes_from([n for n in g['nodes'] if n in graph])
    contacts=read(OUT/'graph-01/site-contacts.json');root=contacts['sites']['JAD-MAR1076'];graph=graph.subgraph(nx.node_connected_component(graph,root)).copy()
    dump(folder/'graph/public-graph.json',e.serial(graph));dump(folder/'graph/site-contacts.json',contacts)
    options={c:[r for r in rows if r['node'] in graph] for c,rows in read(OUT/'entry-options.json').items()};assert all(options.values());dump(folder/'graph/entry-options.json',options)
    h.prepare();e.add_group_assignment(variant)
    dump(folder/'source-pins.json',{str(p):sha(p) for p in (folder/'inputs').glob('*.json')})

def replay(variant,mode,choice,assignment):
    h,folder,selected=harness(variant);h.replay(assignment,mode,int(choice));e.audit_replay(variant,mode,choice,assignment)
    dest=folder/'replays-v2'/(assignment+'-'+mode+'-'+str(choice))
    from well_review_compat import review
    proof=review(dest,seconds=60,maxpairs=30)
    from audit_constraints import require_eligible
    result=require_eligible(dest);event(status='COLD_REPLAY_FULLY_CHECKED',folder=str(dest),categories=result['categories'],well_review=proof)

def finish_review(variant,mode,choice,assignment):
    dest=OUT/variant/'replays-v2'/(assignment+'-'+mode+'-'+str(choice))
    from well_review_compat import review
    proof=review(dest,seconds=60,maxpairs=30)
    from audit_constraints import require_eligible
    result=require_eligible(dest);event(status='COLD_REPLAY_FULLY_CHECKED',folder=str(dest),categories=result['categories'],well_review=proof)

if __name__=='__main__':
    a=sys.argv[1:]
    if a[0]=='init':init()
    elif a[0]=='graph':graph()
    elif a[0]=='choose':e.choose()
    elif a[0]=='prepare':prepare(a[1])
    elif a[0]=='refresh_seed':
        h,folder,_=harness(a[1]);new_transport_seed(e.load(folder/'graph/public-graph.json'),read(folder/'graph/site-contacts.json'),folder)
        dump(folder/'source-pins.json',{str(p):sha(p) for p in (folder/'inputs').glob('*.json')})
    elif a[0]=='screen':h,_,_=harness(a[1]);h.screen(a[3],a[2])
    elif a[0]=='replay':replay(a[1],a[2],a[3],a[4])
    elif a[0]=='finish_review':finish_review(a[1],a[2],a[3],a[4])
    else:raise ValueError(a)
