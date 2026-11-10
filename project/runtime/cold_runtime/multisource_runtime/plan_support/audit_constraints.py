"""Revalidate final Plan records against all nine categories. Never reroute."""
from entry_quota import active_shared_entries
from pathlib import Path
import json,sys,hashlib,importlib.util,os
from collections import defaultdict
from copy import deepcopy
import networkx as nx
from shapely.geometry import shape,Point,LineString
from shapely.ops import transform,unary_union
from pyproj import Transformer
from constraint_gate import bind_proof,proof_matches,can_select

ROOT=Path(os.environ.get('FIBERWEAVE_PROJECT_ROOT',str(Path(__file__).resolve().parents[2])))
BASE=ROOT/'project/data/output/local_confidential/plugin_demo_analysis/g77_plan_roof0_road1_20261105'
TRIAL=ROOT/'outputs/plan-shared-boundary-optimization-v2-20261105'
CONTRACT=Path(os.environ.get('FIBERWEAVE_SOLVER_CONTRACT',str(ROOT/'docs/design/plan_constraints_20261105.json')))
sys.path.insert(0,os.environ.get('FIBERWEAVE_SOLVER_ENGINE',str(ROOT/'.worktrees/g0-contracts-20261014/project')))
from cad2gis.design.full_service_candidates import verify_and_quote
from cad2gis.design.service_roles import verify_source_roles
from cad2gis.design.reviewed_surface_routing import entry_line,road_policy,road_route_allowed
from cad2gis.design.roadside_consolidation import audit_road_traversals
from shared_boundary_portals import audit_portals

def read(p):return json.loads(Path(p).read_text('utf8'))
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def dump(p,v):Path(p).write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),'utf8')
TF=Transformer.from_crs(4326,32629,always_xy=True).transform

def fixed_geometry(p,source):
    result={}
    for layer in ['SITE','IMB','BOITE','CABLE','INFRASTRUCTURE']:
        a=source['layers'][layer];b=p['layers'][layer]
        field='MODE_POSE' if layer=='CABLE' else 'TYPE'
        if layer=='BOITE':a=[r for r in a if r['TYPE']=='PBO'];b=[r for r in b if r['properties']['TYPE']=='PBO']
        if layer in ['CABLE','INFRASTRUCTURE']:
            a=[r for r in a if r.get(field)=='COLONNE MONTANTE'];b=[r for r in b if r['properties'].get(field)=='COLONNE MONTANTE']
        graph=nx.Graph();left=[('a',i) for i in range(len(a))];graph.add_nodes_from(left)
        aa=[transform(TF,shape(r['geometry'])) for r in a];bb=[transform(TF,shape(r['geometry'])) for r in b]
        for i,x in enumerate(aa):
            for j,y in enumerate(bb):
                if x.hausdorff_distance(y)<.003:graph.add_edge(('a',i),('b',j))
        matching=nx.bipartite.maximum_matching(graph,top_nodes=left)
        result[layer]={'source':len(a),'retained':sum(x in matching for x in left)}
    return result

def audit(folder):
    folder=Path(folder);p=read(folder/'design-records.json')
    trial=next(parent for parent in [folder,*folder.parents] if (parent/'all-portals.json').exists())
    inputs=trial/'inputs' if (trial/'inputs/original-records.json').exists() else BASE/'inputs'
    source=read(inputs/'original-records.json')
    contract=read(CONTRACT);digest=sha(CONTRACT);categories={};details={}
    fixed=fixed_geometry(p,source);details['fixed_geometry']=fixed
    categories['1']='PASS' if all(x['source']==x['retained'] for x in fixed.values()) else 'FAIL'
    fresh=deepcopy(p)
    try:
        q=verify_and_quote(fresh);details['fresh_verification']=q
    except (ValueError,KeyError,AssertionError) as e:
        details['fresh_verification']={'status':'FAIL','reason':str(e)}
        q=None
    roles=verify_source_roles(p,tolerance=1e-8);details['fresh_roles']=roles
    directed=nx.DiGraph();directed.add_edges_from((r['properties']['ORIGINE'],r['properties']['EXTREMITE']) for r in p['layers']['CABLE'])
    nro=[r['properties']['CODE'] for r in p['layers']['SITE'] if r['properties']['TYPE']=='NRO']
    reachable=set().union(*({n}|nx.descendants(directed,n) for n in nro))
    boxes=[r['properties']['CODE'] for r in p['layers']['BOITE'] if r['properties']['TYPE']=='PBO']
    absent=sorted(set(boxes)-reachable);details['unreachable_pbo']=absent
    categories['2']='PASS' if not roles['errors'] and not absent and nx.is_directed_acyclic_graph(directed) else 'FAIL'
    rels=defaultdict(list)
    for r in p['relationships']['premise_pbo']:rels[r['premise_code']].append(r)
    buildings={r['properties']['CODE']:r['properties'] for r in p['layers']['IMB']}
    ownership={c:sorted({r['pm_code'] for r in rows}) if rows and 'pm_code' in rows[0] else sorted({next(b['properties']['REF_PM'] for b in p['layers']['BOITE'] if b['properties']['CODE']==r['pbo_code']) for r in rows}) for c,rows in rels.items()}
    complete=set(rels)==set(buildings) and all(len(v)==1 for v in ownership.values()) and q is not None and q['households']==1018 and q['pbo_count']==100
    details['building_pm_ownership']=ownership
    categories['3']='PASS' if complete else 'FAIL'
    profile=read(inputs/'source-profile.json');pm_limit=profile.get('pm_distribution_outlet_limit',5)
    branch=[]
    for r in p['layers']['SITE']+p['layers']['BOITE']:
        c=r['properties']['CODE'];kind=r['properties']['TYPE'];out=directed.out_degree(c) if c in directed else 0
        if kind=='PM':limit=pm_limit
        elif kind=='BPE':limit=5
        else:continue
        incoming=directed.in_degree(c) if c in directed else 0
        branch.append(dict(code=c,type=kind,outgoing=out,limit=limit,incoming=incoming,total_ports_used=out+incoming,total_port_limit=6))
    details['branch_limits']=branch
    categories['4']='PASS' if q and q['capacity_checks']['status']=='PASS' and all(r['outgoing']<=r['limit'] and r['total_ports_used']<=r['total_port_limit'] for r in branch) else 'FAIL'
    # Import only definitions; do not run the experiment or mutate its inputs.
    spec=importlib.util.spec_from_file_location('group_experiment',Path(__file__).with_name('experiment.py'));exp=importlib.util.module_from_spec(spec);spec.loader.exec_module(exp)
    policy=exp.normalized_policy(read(inputs/'design-surfaces.json'));road=road_policy(policy['roads'],verge_m=contract['geometry']['road_boundary_tolerance_m'])
    gates=read(trial/'all-portals.json');selected=p['group_entry_design']['selected'];chosen=[g for g in gates if g['id'] in selected]
    allowance=unary_union([LineString(g['coordinates']).buffer(.003) for g in chosen])
    allowed=policy['public_allowed'].buffer(.003).union(allowance)
    buildings_in=read(inputs/'buildings.json');policy['fixed_entry_points']={c:[shape(b['slots'][0]['geometry'])] for c,b in buildings_in.items()}
    net=read(folder/'network.json');private=[];private_errors=[]
    for d in net['districts']:
        for e in d['edges']:
            owner=e.get('private_building')
            if not owner:continue
            line=shape(e['geometry']);target=shape(buildings_in[owner]['slots'][0]['geometry'])
            start=max([Point(line.coords[0]),Point(line.coords[-1])],key=lambda v:v.distance(target))
            accepted=entry_line(start,target,owner,policy)
            if accepted is None or accepted.hausdorff_distance(line)>.003 or line.intersection(road['_audit_core']).length>.01:private_errors.append(owner)
            private.append(line)
    exempt=unary_union(private).buffer(.003);outside={};road_errors=[];public_cable=[]
    for layer,field in [('CABLE','MODE_POSE'),('INFRASTRUCTURE','TYPE')]:
        errors=[]
        for r in p['layers'][layer]:
            if r['properties'][field]!='SOUTERRAIN':continue
            line=transform(TF,shape(r['geometry']));public=line.difference(exempt)
            gap=public.difference(allowed).length
            if gap>.02 or not policy['scope'].buffer(.003).covers(line):errors.append(dict(code=r['properties']['CODE'],outside_allowed_m=gap))
            if not public.is_empty and not road_route_allowed(public,road):road_errors.append(dict(layer=layer,code=r['properties']['CODE']))
            if layer=='CABLE':public_cable.append(public)
        outside[layer]=errors
    entrance=audit_portals(public_cable,gates,maximum_per_group=active_shared_entries(contract,read(inputs/'design-surfaces.json')))
    details['geometry']={'outside_allowed':outside,'private_errors':private_errors,'private_entries':len(private),'entrance':entrance,'shared_boundary_authorization':contract['geometry']['shared_boundary_centerline_authorization']}
    categories['5']='PASS' if len(private)==51 and not private_errors and not any(outside.values()) and entrance['status']=='PASS' else 'FAIL'
    crossing=audit_road_traversals([transform(TF,shape(r['geometry'])) for r in p['layers']['INFRASTRUCTURE'] if r['properties']['TYPE']=='SOUTERRAIN'],road)
    details['roads']={'errors':road_errors,'crossings':crossing,'building_tolerance_m':0,'road_boundary_tolerance_m':1}
    categories['6']='PASS' if not road_errors and crossing['non_normal_events']==0 else 'FAIL'
    incompatible=[];infra={r['properties']['CODE']:r['properties'] for r in p['layers']['INFRASTRUCTURE']}
    for r in p['layers']['CABLE']:
        cp=r['properties'];codes=p['association_expectations']['cable_paths'][cp['CODE']]
        for c in codes:
            if cp['MODE_POSE']!=infra[c]['TYPE']:incompatible.append([cp['CODE'],c])
    details['carrier_modes_incompatible']=incompatible
    categories['7']='PASS' if q and not incompatible else 'FAIL'
    chambers=[(r['properties']['CODE'],transform(TF,shape(r['geometry']))) for r in p['layers']['PTECH'] if r['properties']['TYPE']=='CHAMBRE']
    pairs=[]
    for i,(a,x) in enumerate(chambers):
        for b,y in chambers[i+1:]:
            distance=x.distance(y)
            if distance<=contract['technical_points']['review_radius_m']:
                pairs.append(dict(ptech_codes=[a,b],distance_m=distance,priority=distance<=contract['technical_points']['priority_radius_m']))
    pairs.sort(key=lambda r:(not r['priority'],r['distance_m'],r['ptech_codes']))
    oldproof=p.get('goal_well_review',{})
    currentproof=read(folder/'constraint-well-review.json') if (folder/'constraint-well-review.json').exists() else {}
    validproof=proof_matches(currentproof,p,digest)
    details['well_review']={'current_pairs':pairs,'priority_pairs':sum(r['priority'] for r in pairs),'inherited_pass_ignored':not proof_matches(oldproof,p,digest),'old_mode':oldproof.get('mode'),'old_remaining_pairs':oldproof.get('remaining_pair_count'),'fresh_pair_review_bound_to_current_package':validproof}
    spans=[r['properties']['CODE'] for r in p['layers']['INFRASTRUCTURE'] if r['properties']['TYPE']=='SOUTERRAIN' and r['properties']['LONGUEUR']>100.001]
    details['pulling_span_violations']=spans
    categories['8']='FAIL' if spans else ('PASS' if not pairs or validproof and currentproof.get('completed') else 'REVIEW_REQUIRED')
    schema_count=sum(len(x) for x in p['schema'].values())
    details['fields']={'business_field_count':schema_count,'missing_required':q['mandatory_missing_count'] if q else None,'old_selection_metadata_ignored':p.get('goal_selection_provenance')}
    categories['9']=('PASS_WITH_DISCLOSED_GAPS' if q['mandatory_missing_count'] else 'PASS') if q and len(p['layers'])==8 and schema_count==141 else 'FAIL'
    result=bind_proof({'version':1,'status':'ELIGIBLE_RESEARCH_CANDIDATE' if can_select(categories) else 'NOT_FULLY_VALIDATED','eligible_for_selection':can_select(categories),'categories':categories,'details':details,'official_acceptance':False},p,digest)
    dump(folder/'constraint-audit.json',result)
    return result

def require_eligible(folder):
    result=audit(folder)
    if not result['eligible_for_selection']:raise ValueError('PLAN_FULL_CONSTRAINT_GATE:'+json.dumps(result['categories']))
    return result

if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf8');a=audit(Path(sys.argv[1]));print(json.dumps({'status':a['status'],'categories':a['categories'],'pairs':len(a['details']['well_review']['current_pairs'])},ensure_ascii=False))
