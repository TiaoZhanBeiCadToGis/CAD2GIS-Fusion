"""Bounded Plan group gateway experiments; pinned algorithms remain read-only."""
from entry_quota import active_shared_entries, portfolio_variant, entry_can_be_selected, physical_entry_counts
from pathlib import Path
from copy import deepcopy
import sys,json,math,time,shutil,hashlib,importlib.util,os
import networkx as nx
from shapely.geometry import Point,LineString,shape,mapping
from shapely.ops import unary_union
from shapely.prepared import prep

ROOT=Path(os.environ.get('FIBERWEAVE_PROJECT_ROOT','D:/挑战杯/2026年挑战杯/CAD2GIS'))
BASE=ROOT/'project/data/output/local_confidential/plugin_demo_analysis/g77_plan_roof0_road1_20261105'
OUT=ROOT/'outputs/plan-shared-boundary-optimization-v2-20261105'
WORK=Path(os.environ.get('FIBERWEAVE_SOLVER_ENGINE',str(ROOT/'.worktrees/g0-contracts-20261014/project')))
sys.path.insert(0,str(WORK));sys.stdout.reconfigure(encoding='utf8')
from cad2gis.design.reviewed_surface_routing import admit_surfaces,entry_line,road_policy,road_route_allowed
from shared_boundary_portals import extract_portals,audit_portals,validate_centerline,numerical_public_ground

def read(p):return json.loads(Path(p).read_text(encoding='utf8'))
def dump(p,v):Path(p).write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def load(p):
 r=read(p);g=nx.Graph();g.add_nodes_from(r['nodes'].items())
 for e in r['edges']:g.add_edge(e['from_node'],e['to_node'],**{k:v for k,v in e.items() if k not in ('from_node','to_node')})
 return g
def serial(g):return {'nodes':dict(g.nodes(data=True)),'edges':[dict(from_node=a,to_node=b,**d) for a,b,d in g.edges(data=True)]}
def event(**v):print(json.dumps(v,ensure_ascii=False),flush=True)

def normalized_policy(record):
    p=admit_surfaces(record)
    p['maximum_shared_boundary_entries_per_group']=active_shared_entries(record)
    candidates=unary_union([shape(r['geometry']) for r in record['layers']['routing_surface_candidates']])
    p['public_allowed']=numerical_public_ground(p['buildings'],candidates,p['scope'],other_roofs=p['other_buildings'])
    p['_prepared_allowed']=prep(p['public_allowed'].buffer(.002))
    return p

def build():
 if (OUT/'graph-all.json').exists():raise ValueError('EXISTING_EXPERIMENT_RETAINED')
 OUT.mkdir(parents=True,exist_ok=True)
 policy=normalized_policy(read(BASE/'inputs/design-surfaces.json'));road=road_policy(policy['roads'],verge_m=1.)
 groups=read(ROOT/'outputs/plan-group-entry-intake-20261105/候选组团与约束.json')['groups']
 graph=load(BASE/'graph-01/all-graph-checkpoint.json')
 allowed=prep(policy['public_allowed'].buffer(.002))
 rejected=[(a,b) for a,b,d in graph.edges(data=True) if not allowed.covers(shape(d['geometry']))]
 graph.remove_edges_from(rejected)
 points={n:shape(d['geometry']) for n,d in graph.nodes(data=True)}
 event(phase='REJECT_NUMERICAL_CRACK_EDGES',count=len(rejected))
 gates=[]
 for group in groups:gates+=extract_portals({c:policy['buildings'][c] for c in group['members']},policy['public_allowed'],group_id=group['id'])
 for gate in gates:
  line=LineString(gate['coordinates']);names=[];usable=True;connections=[]
  for end,xy in enumerate((gate['coordinates'][0],gate['coordinates'][-1])):
   pt=Point(xy);found=[]
   for distance,n in sorted((pt.distance(p),n) for n,p in points.items()):
    if distance>15:break
    conn=LineString([xy,points[n]])
    if distance>.01 and policy['public_allowed'].buffer(.002).covers(conn) and road_route_allowed(conn,road):found.append((distance,n,conn))
    if len(found)>=4:break
   if not found:usable=False;break
   node='portal:'+gate['id']+':'+str(end);names.append(node)
   connections.extend((node,n,distance,mapping(conn)) for distance,n,conn in found)
  if not usable:gate['graph_usable']=False;continue
  gate.update(graph_usable=True,nodes=names)
  for end,n in enumerate(names):graph.add_node(n,geometry=mapping(Point(gate['coordinates'][0 if end==0 else -1])),support_cost_mad=100.)
  for a,b,length,geom in connections:graph.add_edge(a,b,length_m=length,geometry=geom,source_id='NORMAL_GROUND_GATE_CONNECTOR',portal_connector=gate['id'])
  graph.add_edge(*names,length_m=line.length,geometry=mapping(line),source_id='PROPOSED_SHARED_BOUNDARY_ENTRY',portal_id=gate['id'],portal_group=gate['group_id'])
  event(phase='PORTAL_READY',id=gate['id'],length=gate['length_m'])
 buildings=read(BASE/'inputs/buildings.json');policy['fixed_entry_points']={c:[shape(s['geometry']) for s in b['slots']] for c,b in buildings.items()}
 contacts=read(BASE/'graph-01/site-contacts.json');root=contacts['sites']['JAD-MAR1076'];graph=graph.subgraph(nx.node_connected_component(graph,root)).copy()
 points={n:shape(d['geometry']) for n,d in graph.nodes(data=True)};options={}
 for code,b in buildings.items():
  target=shape(b['slots'][0]['geometry']);choices=[]
  for distance,n in sorted((p.distance(target),n) for n,p in points.items() if not n.startswith('site:')):
   if distance>65:break
   line=entry_line(points[n],target,code,policy)
   if line is None or line.intersection(road['_audit_core']).length>.01:continue
   choices.append(dict(node=n,geometry=mapping(line),length_m=line.length,owned_roof_indices=b['owned_roof_indices']))
   if len(choices)>=32:break
  assert choices,code
  options[code]=choices
 dump(OUT/'graph-all.json',serial(graph));dump(OUT/'entry-options.json',options);dump(OUT/'all-portals.json',gates);dump(OUT/'groups.json',groups)
 dump(OUT/'pinned-sources.json',{str(p):sha(p) for p in [BASE/'inputs/design-surfaces.json',BASE/'graph-01/all-graph-checkpoint.json',BASE/'experiment.py',BASE/'delivery/COST/design-records.json',BASE/'delivery/LENGTH/design-records.json']})
 event(status='GRAPH_READY',nodes=len(graph),edges=graph.number_of_edges(),gates=sum(g.get('graph_usable',False) for g in gates),buildings=len(options))

def choose():
 graph=load(OUT/'graph-all.json');options=read(OUT/'entry-options.json');gates=[g for g in read(OUT/'all-portals.json') if g.get('graph_usable')]
 contacts=read(BASE/'graph-01/site-contacts.json');roots=[n for c,n in contacts['sites'].items() if c!='JAD-MAR1076']
 original=graph.copy();original.remove_edges_from([(a,b) for a,b,d in graph.edges(data=True) if d.get('portal_id')])
 buildings=read(BASE/'inputs/buildings.json');by_id={g['id']:g for g in gates};start=time.monotonic();evaluations=0
 def make(selected):
  g=original.copy()
  for key in selected:
   p=by_id[key];a,b=p['nodes'];g.add_edge(a,b,**deepcopy(graph[a][b]))
  return g
 def score(selected):
  nonlocal evaluations
  g=make(selected);dist=[nx.single_source_dijkstra_path_length(g,r,weight='length_m') for r in roots];value=0
  for c,rs in options.items():
   v=min((d.get(r['node'],math.inf)+r['length_m'] for d in dist for r in rs),default=math.inf)
   if not math.isfinite(v):return math.inf
   value+=v*buildings[c]['units']
  evaluations+=1;return value
 maximum=active_shared_entries(read(BASE/'inputs/design-surfaces.json'));selections={};selected=[];value=score(selected)
 for quota in range(1,maximum+1):
  while True:
   counts={group:sum(by_id[k]['group_id']==group for k in selected) for group in ('G1','G2','G3')};pool=[]
   for g in gates:
    if not entry_can_be_selected(g,gates,selected,quota):continue
    v=score(selected+[g['id']]);pool.append((v,g['id']))
    if time.monotonic()-start>65:break
   if not pool:break
   v,key=min(pool)
   if v>=value-1e-5:break
   selected.append(key);value=v;event(phase='GREEDY_GATE',quota=quota,selected=selected,surrogate=value)
   if time.monotonic()-start>65:break
  selections[portfolio_variant(quota)]={'portals':list(selected),'distance_load_surrogate':value,'surrogate_is_complete_quote':False,'maximum_entries_per_group':quota,'is_primary':quota==maximum,'quota_counts':physical_entry_counts(gates,selected)}
 assert selections
 dump(OUT/'selected-portfolios.json',selections)
 event(status='PORTFOLIOS_READY',portfolios=selections,evaluations=evaluations,seconds=time.monotonic()-start)

def harness(variant):
 spec=importlib.util.spec_from_file_location('pinned_g77',BASE/'experiment.py');h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
 target=OUT/variant;inp=target/'inputs';gf=target/'graph';inp.mkdir(parents=True,exist_ok=True);gf.mkdir(exist_ok=True)
 for name in ['design-surfaces.json','buildings.json','original-records.json','schema-bootstrap.json','source-profile.json']:
  path=inp/name
  if not path.exists():shutil.copy2(BASE/'inputs'/name,path)
 portals=read(OUT/'selected-portfolios.json')[variant]['portals'];selected=[g for g in read(OUT/'all-portals.json') if g['id'] in portals]
 base_policy=normalized_policy(read(inp/'design-surfaces.json'))
 def augmented(record):
  p=normalized_policy(record);p['public_allowed']=p['public_allowed'].union(unary_union([LineString(g['coordinates']) for g in selected]));return p
 old_read=h.read
 def redirected(path):
  path=Path(path)
  if path.name=='raw-road-catalog.json' and not path.exists():return old_read(BASE/'graph-01/raw-road-catalog.json')
  return old_read(path)
 h.OUT=target;h.INP=inp;h.GRAPH=gf;h.admit_surfaces=augmented;h.read=redirected
 return h,target,selected

def prepare(variant):
 h,target,selected=harness(variant)
 graph=load(OUT/'graph-all.json');selected_ids={g['id'] for g in selected}
 graph.remove_edges_from([(a,b) for a,b,d in graph.edges(data=True) if d.get('portal_id') and d['portal_id'] not in selected_ids])
 for g in read(OUT/'all-portals.json'):
  if g.get('graph_usable') and g['id'] not in selected_ids:graph.remove_nodes_from([n for n in g['nodes'] if n in graph])
 contacts=read(BASE/'graph-01/site-contacts.json');root=contacts['sites']['JAD-MAR1076'];graph=graph.subgraph(nx.node_connected_component(graph,root)).copy()
 dump(target/'graph/public-graph.json',serial(graph));dump(target/'graph/site-contacts.json',contacts)
 options={c:[r for r in rows if r['node'] in graph] for c,rows in read(OUT/'entry-options.json').items()};assert all(options.values())
 dump(target/'graph/entry-options.json',options)
 h.prepare();add_group_assignment(variant)
 dump(target/'source-pins.json',{str(p):sha(p) for p in (target/'inputs').glob('*.json')})
 dump(target/'selected-portals.json',selected)
 event(status='PREPARED_PORTFOLIO',variant=variant,portals=[g['id'] for g in selected])

def add_group_assignment(variant):
 from itertools import product
 target=OUT/variant;graph=load(target/'prepared/public-graph.json');options=read(target/'prepared/entry-options.json');buildings=read(target/'inputs/buildings.json')
 roots=read(target/'graph/site-contacts.json')['sites'];pms=sorted(c for c in roots if c!='JAD-MAR1076');dist={pm:nx.single_source_dijkstra_path_length(graph,roots[pm],weight='length_m') for pm in pms}
 groups=read(OUT/'groups.json');pool=[]
 for choices in product(pms,repeat=len(groups)):
  ownership={c:pm for group,pm in zip(groups,choices) for c in group['members']}
  ports={pm:sum(buildings[c]['ports'] for c,p in ownership.items() if p==pm) for pm in pms}
  if any(v<=0 or v>1024 for v in ports.values()):continue
  value=sum(buildings[c]['units']*min(dist[pm].get(r['node'],math.inf)+r['length_m'] for r in options[c]) for c,pm in ownership.items())
  if math.isfinite(value):pool.append((value,choices,ownership,ports))
 assert pool,'NO_GROUP_COHERENT_CAPACITY_ASSIGNMENT'
 assignments=read(target/'prepared/assignments.json')
 for i,(score,choices,ownership,ports) in enumerate(sorted(pool)[:2]):
  assignments['GROUP'+str(i)]={'ownership':ownership,'ports':ports,'group_to_pm':dict(zip([g['id'] for g in groups],choices)),'surrogate':score}
 dump(target/'prepared/assignments.json',assignments)
 event(phase='GROUP_COHERENT_ASSIGNMENTS',variants={k:{'ports':v['ports'],'groups':v.get('group_to_pm')} for k,v in assignments.items() if k.startswith('GROUP')})

def screen(variant,mode,assignment='CURRENT'):
 h,target,selected=harness(variant);h.screen(assignment,mode)

def audit_replay(variant,mode,choice,assignment):
 h,target,selected=harness(variant)
 folder=target/'replays-v2'/(assignment+'-'+mode+'-'+str(choice));package=read(folder/'design-records.json');network=read(folder/'network.json')
 from pyproj import Transformer
 from shapely.ops import transform
 tf=Transformer.from_crs(package['crs'],32629,always_xy=True).transform
 private=unary_union([shape(e['geometry']) for d in network['districts'] for e in d['edges'] if e.get('private_building')]).buffer(.003)
 final_underground=unary_union([transform(tf,shape(r['geometry'])) for r in package['layers']['CABLE'] if r['properties']['MODE_POSE']=='SOUTERRAIN'])
 public=[final_underground.difference(private)]
 audit=audit_portals(public,read(OUT/'all-portals.json'),maximum_per_group=active_shared_entries(read(target/'inputs/design-surfaces.json')));assert audit['status']=='PASS',audit
 allowed=normalized_policy(read(target/'inputs/design-surfaces.json'))['public_allowed'].buffer(.003)
 allowed=allowed.union(unary_union([LineString(g['coordinates']).buffer(.003) for g in selected]))
 unauthorized=unary_union(public).difference(allowed).length
 audit['final_public_unauthorized_length_m']=unauthorized
 audit['audit_scope']='FINAL_SOUTERRAIN_CABLE_GEOMETRY;ALL_PM_AND_TRANSPORT;OWNED_PRIVATE_LEAVES_REMOVED'
 assert unauthorized<.02,('UNAUTHORIZED_FINAL_ROUTE',unauthorized)
 unexpected=[g['id'] for g in audit['used'] if g['id'] not in {s['id'] for s in selected}]
 audit['unexpected_shared_entries']=unexpected;assert not unexpected,unexpected
 package['group_entry_design']={'rule':'CONFIGURED_MAXIMUM_EXTERNAL_SHARED_BOUNDARY_ENTRIES_PER_GROUP;VISIBLE_OPENINGS_UNCOUNTED','maximum_entries_per_group':audit['maximum_per_group'],'selected':[g['id'] for g in selected],'audit':audit,'source_status':'PROPOSED_NEW_DESIGN;NO_CONSTRUCTION_PERMISSION_CLAIM'}
 package['goal_candidate']['algorithm']='GROUP_SHARED_BOUNDARY_GATEWAYS_PLUS_CAPACITY_SAFE_JOINT_TREE'
 inherited={k:package.pop(k) for k in ('goal_well_review','goal_selection_provenance') if k in package}
 dump(folder/'historical-metadata-not-current-evidence.json',inherited)
 package['goal_selection_provenance']={'mode':mode,'candidate_id':assignment+'-'+mode+'-'+str(choice),'scope':'CURRENT_GROUP_PORTFOLIO_REPLAY','historical_proofs_not_reused':True,'price_used_for_length_selection':False}
 dump(folder/'design-records.json',package);dump(folder/'group-entry-audit.json',audit)
 event(status='GROUP_REPLAY_VERIFIED',variant=variant,mode=mode,choice=choice,gate_counts=audit['counts'],accounting=read(folder/'accounting.json'))

def replay(variant,mode,choice,assignment='CURRENT'):
 h,target,selected=harness(variant);h.replay(assignment,mode,int(choice));audit_replay(variant,mode,choice,assignment)
 from audit_constraints import require_eligible
 require_eligible(target/'replays-v2'/(assignment+'-'+mode+'-'+str(choice)))

def warm_portfolio():
 gates=read(OUT/'all-portals.json');network=read(BASE/'delivery/COST/network.json')
 lines=[shape(e['geometry']) for d in network['districts'] for e in d['edges'] if not e.get('private_building')]
 audit=audit_portals(lines,gates);assert audit['status']=='PASS'
 choices=read(OUT/'selected-portfolios.json');choices['WARM']={'portals':[r['id'] for r in audit['used']],'source':'G77_CURRENT_COST_FEASIBLE_WARM_START','surrogate_is_complete_quote':False}
 dump(OUT/'selected-portfolios.json',choices)
 event(status='WARM_PORTFOLIO',portals=choices['WARM']['portals'])

def warm_replay(mode):
 h,target,selected=harness('WARM');network=read(BASE/'delivery'/mode/'network.json');network['candidate_id']='WARM-'+mode+'-0'
 h.package_network(network);audit_replay('WARM',mode,'0','WARM')

if __name__=='__main__':
 args=sys.argv[1:]
 if args[0]=='build':build()
 elif args[0]=='choose':choose()
 elif args[0]=='prepare':prepare(args[1])
 elif args[0]=='group_assign':add_group_assignment(args[1])
 elif args[0]=='warm_portfolio':warm_portfolio()
 elif args[0]=='warm_replay':warm_replay(args[1])
 elif args[0]=='screen':screen(args[1],args[2],args[3] if len(args)>3 else 'CURRENT')
 elif args[0]=='replay':replay(args[1],args[2],args[3] if len(args)>3 else '0',args[4] if len(args)>4 else 'CURRENT')
 else:raise ValueError('PHASE')
