"""Portable Plan research solver with explicitly labelled controlled experiments.

All request paths resolve against the request directory. Fresh requests rebuild
from fixed source facts. Controlled phases declare reused graphs or revalidated
incumbents in their manifest and retain the applicable current constraint gates.
"""
from shared_entry_policy import shared_entry_enabled, validate_frozen_shared_entry_option, apply_shared_entry_policy, public_policy_allowed
from entry_quota import maximum_shared_entries, portfolio_variant, entry_can_be_selected, physical_entry_counts, counted_entry
from pathlib import Path
from datetime import datetime, timezone
import hashlib, json, os, shutil, subprocess, sys, time, importlib.util,csv,uuid

sys.stdout.reconfigure(encoding='utf8')
SUPPORT = ('fresh_solve.py','experiment.py','shared_boundary_portals.py','well_review_compat.py','constraint_gate.py','audit_constraints.py','source_accounting.py')

def read(path): return json.loads(Path(path).read_text('utf8'))
def dump(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),'utf8')
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def resolve(request,path):return (request.parent / path).resolve()
def stop_process_tree(child):
    # Windows virtualenv launchers spawn a second interpreter process. Killing
    # only the launcher would leave expensive geometry work running past timeout.
    if os.name=='nt':
        subprocess.run(['taskkill','/PID',str(child.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=False)
    else:
        import signal
        try:os.killpg(child.pid,signal.SIGKILL)
        except ProcessLookupError:pass
    if child.poll() is None:child.kill()
    child.wait()
def config(request):
    request=Path(request).resolve();r=read(request)
    for k in ('engine_root','input_directory','output_directory','contract_path','support_directory','surface_directory','surface_admission_file','incumbent_directory'):
        if k in r:r[k]=resolve(request,r[k])
    r.setdefault('variant',portfolio_variant(request_entry_limit(r)))
    return r


def request_entry_limit(request=None,out=None):
    request=request or {};contexts=[request]
    path=request.get('contract_path')
    if path and Path(path).is_file():contexts.append(read(path))
    surface=Path(out)/'inputs/design-surfaces.json' if out else (Path(request['surface_directory'])/'design-surfaces.json' if request.get('surface_directory') else None)
    if surface and surface.is_file():contexts.append(read(surface))
    return maximum_shared_entries(*contexts)


def requested_variant(request):
    return request.get('variant',portfolio_variant(request_entry_limit(request,request.get('output_directory'))))


def install_admitted_surface(r,inputs):
    surface_path=r['surface_directory']/'design-surfaces.json';admission_path=r.get('surface_admission_file',r['surface_directory']/'admission.json')
    surfaces=read(surface_path);admission=read(admission_path)
    validate_frozen_shared_entry_option(r,surfaces,project_id='Plan')
    if surfaces.get('surface_admission_status')!='ADMITTED_RESEARCH':raise ValueError('NEW_RESEARCH_ADMISSION_REQUIRED')
    if admission.get('status')!='ADMITTED_RESEARCH' or admission.get('blocking_reasons'):raise ValueError('SURFACE_ADMISSION_REJECTED')
    for name,path in [('surface_expected_sha256',surface_path),('admission_expected_sha256',admission_path)]:
        if r.get(name) and sha(path)!=r[name]:raise ValueError('FROZEN_SURFACE_DIGEST_CHANGED:'+name)
    explicit_unknown=admission.get('unknown_ground',[])
    if explicit_unknown and admission.get('crs')!=surfaces['crs']:raise ValueError('EXPLICIT_UNKNOWN_CRS_MISMATCH')
    shutil.copy2(surface_path,inputs/'design-surfaces.json')
    surfaces.setdefault('routing_policy',{})['maximum_shared_boundary_entries_per_group']=maximum_shared_entries(surfaces,{'maximum_shared_boundary_entries_per_group':request_entry_limit(r)})
    surfaces=apply_shared_entry_policy(surfaces,project_id='Plan')
    dump(inputs/'design-surfaces.json',surfaces)
    if explicit_unknown:
        shutil.copy2(surface_path,inputs/'design-surfaces-source.json')
        surfaces['layers']['unknown_ground']=explicit_unknown;dump(inputs/'design-surfaces.json',surfaces)
    receipt=dict(status=admission['status'],surface_source_sha256=sha(surface_path),admission_source_sha256=sha(admission_path),explicit_unknown_count=len(explicit_unknown),unknown_exclusions_added_to_private_entry_policy=True,field_verified=False,HUMAN_REVIEWED=False)
    dump(inputs/'surface-admission-receipt.json',receipt);return receipt


def surface_fixed_sections_match(previous,current):
    def identity_and_geometry(rows,core):
        if isinstance(rows,dict):rows=rows.get('features',[])
        keys=('id','CODE','owners','group_id','authorization','geometry_role','shared_wall_geometry','physical_entry_id') if core else ('CODE',)
        return {row['properties'].get('id',row['properties'].get('CODE')):dict(geometry=row['geometry'],identity={key:row['properties'].get(key) for key in keys}) for row in (rows or [])}
    result={}
    for name in set(previous['layers'])|set(current['layers']):
        if name=='routing_surface_candidates':continue
        a=previous['layers'].get(name);b=current['layers'].get(name)
        if name in {'shared_boundary_corridors','shared_boundary_source_roofs'}:
            result[name+'_identity_and_geometry']=identity_and_geometry(a,name=='shared_boundary_corridors')==identity_and_geometry(b,name=='shared_boundary_corridors')
        else:result[name]=a==b
    result['routing_policy']=previous['routing_policy']==current['routing_policy'];return result

def initialize(r):
    out=r['output_directory'];out.mkdir(parents=True,exist_ok=True)
    if (out/'cold-start-inputs.json').exists():raise ValueError('INITIALIZED_INPUTS_ALREADY_FROZEN')
    snapshot=out/'snapshot';snapshot.mkdir(exist_ok=True)
    for n in SUPPORT:shutil.copy2(r['support_directory']/n,snapshot/n)
    shutil.copy2(Path(__file__).with_name('entry_quota.py'),snapshot/'entry_quota.py')
    shutil.copy2(Path(__file__).with_name('shared_entry_policy.py'),snapshot/'shared_entry_policy.py')
    shutil.copy2(Path(__file__).with_name('manual_graph_constraints.py'),snapshot/'manual_graph_constraints.py')
    patch_fresh_snapshot(snapshot)
    patch_portal_audit_snapshot(snapshot)
    templates=snapshot/'templates';templates.mkdir(exist_ok=True)
    for n in ('build_graph.py','experiment.py'):shutil.copy2(r['engine_root']/'runtime_templates'/n,templates/n)
    patch_routing_scope_template(templates/'experiment.py')
    # Generic geometry dispatch: newly admitted ownership envelopes may be multipolygons.
    p=templates/'build_graph.py';s=p.read_text('utf8')
    a="    for g in policy['buildings'].values():\n        for a,b in zip(g.exterior.coords,list(g.exterior.coords)[1:]):\n            length=math.dist(a,b)\n            if length>4:bearings.append((math.atan2(b[1]-a[1],b[0]-a[0])%(math.pi/2),length))"
    b="    for owner_geometry in policy['buildings'].values():\n        for g in (owner_geometry.geoms if hasattr(owner_geometry,'geoms') else [owner_geometry]):\n            for a,b in zip(g.exterior.coords,list(g.exterior.coords)[1:]):\n                length=math.dist(a,b)\n                if length>4:bearings.append((math.atan2(b[1]-a[1],b[0]-a[0])%(math.pi/2),length))"
    if s.count(a)!=1:raise ValueError('BUILD_GRAPH_TEMPLATE_INTERFACE_CHANGED')
    # Sampling only: simplify candidate-node rings, while every node/edge is
    # still tested against the unchanged exact admitted public surface.
    s=s.replace(a,b).replace('free.simplify(.1)','free.simplify(.5)').replace('shell=g.buffer(.3,join_style=2).simplify(.08)','shell=g.buffer(.3,join_style=2).simplify(.25)')
    p.write_text(s,'utf8')
    patch_manual_graph_template(p)
    patch_policy_snapshot(snapshot)
    if r.get('source_portal_bugfix'):
        shutil.copy2(Path(__file__).with_name('portal_entry_admission.py'),snapshot/'portal_entry_admission.py')
        patch_owned_portal_audit(snapshot)
        patch_ordinary_entry_sampling(templates/'build_graph.py')
        patch_visible_site_access(templates/'build_graph.py')
    inp=out/'inputs';inp.mkdir(exist_ok=True)
    for n in ('buildings.json','original-records.json','source-profile.json'):
        shutil.copy2(r['input_directory']/n,inp/n)
    buildings=read(inp/'buildings.json')
    for b in buildings.values():
        for key in ('pm','pm_code','ownership','assigned_pm'):b.pop(key,None)
    dump(inp/'buildings.json',buildings)
    install_admitted_surface(r,inp);surfaces=read(inp/'design-surfaces.json')
    from shapely.geometry import shape,mapping
    from shapely.ops import unary_union
    roofs={x['properties']['CODE']:shape(x['geometry']) for x in surfaces['layers']['buildings']}
    groups=[]
    for key,first,last in (('G1',1,17),('G2',18,32),('G3',33,51)):
        members=[f'JAD-MAR-BAT-{i:04d}' for i in range(first,last+1)]
        groups.append(dict(id=key,members=members,geometry=mapping(unary_union([roofs[c] for c in members])),membership_basis='USER_CONFIRMED',geometry_basis='CURRENT_RESEARCH_OWNERSHIP_ENVELOPES'))
    dump(out/'groups.json',groups);dump(inp/'groups.json',groups)
    dump(inp/'raw-road-catalog.json',{'access_evidence':{'__surface__':{}},'points':{}})
    dump(out/'cold-start-inputs.json',dict(source_fact_files={n:sha(inp/n) for n in ('design-surfaces.json','buildings.json','original-records.json','source-profile.json')},no_previous_outdoor_geometry=True,no_previous_public_graph=True,no_previous_pm_ownership=True,no_previous_selected_portals=True,no_previous_bootstrap_package=True,no_previous_candidate_network=True,constraint_contract_sha256=sha(r['contract_path']),surface_status='ADMITTED_RESEARCH',official_acceptance=False))
    dump(snapshot/'snapshot-manifest.json',{str(p.relative_to(snapshot)):sha(p) for p in snapshot.rglob('*.py')})

def patch_fresh_snapshot(snapshot):
    p=snapshot/'fresh_solve.py';s=p.read_text('utf8')
    needle="    eligible=[n for n in graph if n not in sites.values() and all(n in d for d in distances)]\n    selected=min(eligible,"
    replacement="""    eligible=[n for n in graph if n not in sites.values() and all(n in d for d in distances)]
    if not eligible:
        dump(DEST/'disconnected-graph-checkpoint.json',dict(nodes={n:graph.nodes[n] for n in graph},edges=[dict(from_node=a,to_node=b,**v) for a,b,v in graph.edges(data=True)]))
        dump(DEST/'disconnected-site-contacts.json',dict(sites=sites,contacts=contacts,components=[dict(size=len(c),sites=[code for code,node in sites.items() if node in c]) for c in nx.connected_components(graph)]))
        raise ValueError('FIXED_SITES_DISCONNECTED_IN_NEW_VISIBILITY_GRAPH')
    selected=min(eligible,"""
    if needle in s:s=s.replace(needle,replacement)
    needle="    for gate in gates:\n        names=[];edges=[]"
    replacement="    gates=merge_explicit_corridors(gates,read(OUT/'inputs/design-surfaces.json'),policy)\n    for gate in gates:\n        if gate.get('registry_eligible') is False:\n            gate['graph_usable']=False;continue\n        names=[];edges=[]"
    if needle in s:s=s.replace(needle,replacement)
    p.write_text(s,'utf8')

def merge_explicit_corridors(gates,record,policy):
    """Keep declared source cores visible; never invent missing public leads."""
    from shapely.geometry import shape,LineString,Point
    from shapely.ops import unary_union
    from cad2gis.design.reviewed_surface_routing import road_policy,road_route_allowed
    collection=record.get('layers',{}).get('shared_boundary_corridors',[])
    features=collection.get('features',[]) if isinstance(collection,dict) else collection
    source_collection=record.get('layers',{}).get('shared_boundary_source_roofs',[])
    source_features=source_collection.get('features',[]) if isinstance(source_collection,dict) else source_collection
    source_roofs={f.get('properties',{}).get('CODE'):shape(f['geometry']) for f in source_features}
    road=road_policy(policy['roads'],verge_m=1.) if features else None
    if not shared_entry_enabled(record,project_id='Plan'):
        for gate in gates:
            gate.update(registry_eligible=False,graph_usable=False)
            gate.setdefault('registry_rejection_reasons',[]).append('SHARED_BOUNDARY_ENTRY_DISABLED')
    for index,feature in enumerate(features):
        attrs=feature.get('properties',{});line=shape(feature['geometry']);core=shape(attrs.get('shared_wall_geometry',feature['geometry']));owners=attrs.get('owners',[]);group=attrs.get('group_id');reasons=[]
        if not shared_entry_enabled(record,project_id='Plan'):reasons.append('SHARED_BOUNDARY_ENTRY_DISABLED')
        if attrs.get('authorization')!='USER_CONFIRMED_SHARED_BOUNDARY_ENTRY':reasons.append('EXPLICIT_SHARED_ENTRY_AUTHORIZATION_REQUIRED')
        if attrs.get('geometry_role')!='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE':reasons.append('SOURCE_SHARED_CORE_ROLE_REQUIRED')
        if line.geom_type!='LineString' or core.geom_type!='LineString' or line.length<.3:reasons.append('VALID_SOURCE_CORE_LINE_REQUIRED')
        numbers={'G1':(1,17),'G2':(18,32),'G3':(33,51)}
        eligible_owners={f'JAD-MAR-BAT-{n:04d}' for n in range(numbers.get(group,(0,-1))[0],numbers.get(group,(0,-1))[1]+1)}
        if len(owners)!=2 or len(set(owners))!=2 or not set(owners)<=eligible_owners:reasons.append('CONFIRMED_GROUP_AND_TWO_OWNERS_REQUIRED')
        refs=attrs.get('source_refs',[])
        if not refs or any(not isinstance(ref,dict) or not ref.get('path') or len(ref.get('sha256',ref.get('analysis_sha256','')))!=64 for ref in refs):reasons.append('TRACEABLE_HASHED_SOURCE_REQUIRED')
        if not set(owners)<=set(source_roofs):reasons.append('COMPLETE_SOURCE_ROOF_BOUNDARIES_REQUIRED')
        elif any(core.difference(source_roofs[owner].boundary.buffer(.003)).length>.01 for owner in owners):reasons.append('CORE_NOT_ON_BOTH_SOURCE_BOUNDARIES')
        if line.geom_type=='LineString' and not line.is_empty:
            gaps=[Point(xy).distance(policy['public_allowed']) for xy in (line.coords[0],line.coords[-1])]
            if any(gap>.002 for gap in gaps):reasons.append('SOURCE_CORE_ENDPOINT_NOT_ON_ADMITTED_PUBLIC_GROUND')
            foreign=unary_union([g for code,g in policy['buildings'].items() if code not in owners]+policy['other_buildings'])
            if line.intersection(foreign.buffer(-.001)).length>.003:reasons.append('THIRD_BUILDING_STATIC_OR_UNKNOWN_INTERSECTION')
            if not policy['scope'].buffer(.003).covers(line):reasons.append('SOURCE_CORE_OUTSIDE_RESEARCH_SCOPE')
            if not road_route_allowed(line,road):reasons.append('SOURCE_CORE_ROAD_POLICY_FAILURE')
        else:gaps=[]
        gate=dict(id=str(attrs.get('id',attrs.get('CODE',f'{group}:SOURCE{index+1:03d}'))),group_id=group,owners=owners,coordinates=list(line.coords) if line.geom_type=='LineString' else [],shared_wall_coordinates=list(core.coords) if core.geom_type=='LineString' else [],length_m=line.length,source='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE',source_refs=refs,status='PROPOSED_NEW_DUCT_ENTRY',registry_eligible=not reasons,registry_rejection_reasons=reasons,source_core_endpoint_public_gaps_m=gaps,construction_permission_confirmed=False,field_verified=False,requires_review=True)
        duplicates=[i for i,g in enumerate(gates) if set(g.get('owners',[]))==set(owners) and core.geom_type=='LineString' and LineString(g.get('shared_wall_coordinates',g['coordinates'])).hausdorff_distance(core)<.01]
        for i in reversed(duplicates):gates.pop(i)
        gates.append(gate)
    return gates

def patch_policy_snapshot(snapshot):
    # Preserve research admission and all exclusions; never promote review status.
    p=Path(snapshot)/'experiment.py';s=p.read_text('utf8')
    a="    p['public_allowed']=numerical_public_ground(p['buildings'],candidates,p['scope'],other_roofs=p['other_buildings'])"
    b="""    explicit_unknown=[shape(row['geometry']) for row in record['layers'].get('unknown_ground',[])]
    p['other_buildings']+=explicit_unknown
    p['deep_buildings']=unary_union([p['deep_buildings'],*explicit_unknown])
    p['public_allowed']=candidates.intersection(p['scope']).difference(unary_union([*p['buildings'].values(),*p['other_buildings']]))"""
    if s.count(a)!=1:raise ValueError('NORMALIZED_POLICY_INTERFACE_CHANGED')
    p.write_text(s.replace(a,b),'utf8')

def patch_portal_audit_snapshot(snapshot):
    p=Path(snapshot)/'shared_boundary_portals.py';s=p.read_text('utf8')
    needle="    for p in portals:\n        center=LineString(p.get('shared_wall_coordinates',p['coordinates']))"
    replacement="""    for p in portals:
        # Unadmitted source cores remain evidence. Their portions already on
        # admitted public ground are openings, not a granted wall crossing.
        # Any non-public wall use is still rejected by outside_allowed.
        if p.get('registry_eligible') is False and not p.get('graph_usable'):
            continue
        center=LineString(p.get('shared_wall_coordinates',p['coordinates']))"""
    if s.count(needle)==1:s=s.replace(needle,replacement)
    elif replacement not in s:raise ValueError('PORTAL_AUDIT_INTERFACE_CHANGED')
    needle="    return {'status':'PASS' if all(n<=maximum_per_group for n in counts.values()) else 'FAIL',"
    replacement="    return {'reference_only_core_count':sum(p.get('registry_eligible') is False and not p.get('graph_usable') for p in portals),'reference_only_core_basis':'UNADMITTED_REFERENCE;PUBLIC_OPENINGS_NOT_WALL_ENTRIES;NONPUBLIC_GEOMETRY_REMAINS_HARD_GATED','status':'PASS' if all(n<=maximum_per_group for n in counts.values()) else 'FAIL',"
    if needle in s:s=s.replace(needle,replacement)
    p.write_text(s,'utf8')

def patch_routing_scope_template(path):
    p=Path(path);s=p.read_text('utf8')
    old=["scope=transform(TF,shape(seed['service_zone_design']['boundary_geometry'])).buffer(.0005)","scope=transform(TF,shape(read(INP/'schema-bootstrap.json')['service_zone_design']['boundary_geometry'])).buffer(.0005)"]
    replacement="scope=admit_surfaces(read(INP/'design-surfaces.json'))['scope'].buffer(.0005)"
    for text in old:
        if s.count(text)!=1:raise ValueError('ROUTING_AOI_TEMPLATE_INTERFACE_CHANGED')
        s=s.replace(text,replacement)
    s=s.replace("surface_input='PLAN_CORRECTED_0017_0016_ROOF0_ROAD1'","surface_input='FRESH_MULTISOURCE_CONSERVATIVE_RESEARCH'")
    p.write_text(s,'utf8')

def check_service_boundaries(package,original):
    """Routing AOI never replaces source service geography or terminal ownership."""
    from shapely.geometry import shape
    from shapely.ops import unary_union,transform
    from pyproj import Transformer
    pt=Transformer.from_crs(package['crs'],32629,always_xy=True).transform
    st=Transformer.from_crs(original['crs'],32629,always_xy=True).transform
    source=unary_union([transform(st,shape(row['geometry'])) for row in original['layers']['ZNRO']])
    emitted=unary_union([transform(pt,shape(row['geometry'])) for row in package['layers']['ZNRO']])
    if source.symmetric_difference(emitted).area>max(1e-7,source.area*1e-9):raise ValueError('ROUTING_AOI_MUST_NOT_REPLACE_SOURCE_ZNRO')
    zones={row['properties']['REF_SRO']:transform(pt,shape(row['geometry'])) for row in package['layers']['ZPM']}
    if unary_union(list(zones.values())).symmetric_difference(source).area>max(1e-7,source.area*1e-9):raise ValueError('ZPM_MOSAIC_MUST_RETAIN_SOURCE_SERVICE_BOUNDARY')
    for row in package['layers']['BOITE']:
        if row['properties']['TYPE']!='PBO':continue
        pm=row['properties'].get('REF_PM');point=transform(pt,shape(row['geometry']))
        if pm not in zones or not zones[pm].buffer(.003).covers(point):raise ValueError('FIXED_PBO_SERVICE_ZONE_OR_PM_MISMATCH:'+row['properties']['CODE'])
    return dict(status='PASS',source_znro_unchanged=True,source_znro_area_m2=source.area,routing_aoi_is_not_service_boundary=True,fixed_pbo_pm_membership_checked=True)

def install_service_scope_compatibility(fresh):
    original_harness=fresh.harness
    def harness(variant):
        h,folder,selected=original_harness(variant)
        from well_review_compat import load_compat_module
        final=load_compat_module('goal_finalize.py','cad2gis.design._research_routing_aoi_finalize',[("    for layer in ['BOITE','CABLE']:","    for layer in ['BOITE']:",1)])
        native=final.finalize_goal_candidate
        def finalize(package,original,profile,raw):
            p,q,audit=native(package,original,profile,raw)
            audit['service_boundary_contract']=check_service_boundaries(p,original)
            return p,q,audit
        h.finalize_goal_candidate=finalize
        return h,folder,selected
    fresh.harness=harness;fresh.e.harness=harness

def memoize_current_well_parent(module):
    """Reuse pure lookups only while the exact parent objects are unchanged."""
    counters=dict(validation_calls=0,validation_hits=0,route_calls=0,route_hits=0,support_calls=0,support_hits=0)
    validation=[];routes=[];supports=[]
    native_validation=module.validate_field_convergence;native_routes=module._routes;native_support=module._support
    def validate(package):
        counters['validation_calls']+=1
        for parent,result in validation:
            if parent is package:counters['validation_hits']+=1;return result
        result=native_validation(package);validation.append((package,result));return result
    def route(package,physical):
        counters['route_calls']+=1
        for parent,parent_physical,result in routes:
            if parent is package and parent_physical is physical:counters['route_hits']+=1;return result
        result=native_routes(package,physical);routes.append((package,physical,result));return result
    def support(point,points):
        counters['support_calls']+=1
        entry=next((entry for entry in supports if entry[0] is points),None)
        if entry is None:entry=(points,{});supports.append(entry)
        key=point.wkb
        if key in entry[1]:counters['support_hits']+=1;return entry[1][key]
        result=native_support(point,points);entry[1][key]=result;return result
    module.validate_field_convergence=validate;module._routes=route;module._support=support
    return counters

def install_bounded_well_review(r):
    import well_review_compat as compatibility
    native_load=compatibility.load_compat_module;native_review=compatibility.review;stats=[]
    def load(filename,name,replacements):
        module=native_load(filename,name,replacements)
        if filename=='shared_well_optimization.py':stats.append(memoize_current_well_parent(module))
        return module
    compatibility.load_compat_module=load
    def review(folder,seconds=60,maxpairs=30):
        budget=r.get('well_review_seconds',180.)
        if type(budget) not in (int,float) or not 0<budget<=200:raise ValueError('WELL_REVIEW_STAGE_BUDGET')
        folder=Path(folder)
        transactions=folder/'well-transactions'
        if transactions.exists():
            history=folder/'well-review-history'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S');history.mkdir(parents=True,exist_ok=True)
            transactions.rename(history/'well-transactions')
            for name in ('well-review-ledger.json','constraint-well-review.json','constraint-audit.json','design-records.json'):
                if (folder/name).exists():shutil.copy2(folder/name,history/name)
        result=native_review(folder,seconds=budget,maxpairs=256)
        ledger=read(folder/'well-review-ledger.json');ledger['pure_parent_lookup_cache']=stats;dump(folder/'well-review-ledger.json',ledger)
        return result
    compatibility.review=review

def solver_proof(out,dest,mode,r):
    """Bind current nine-category and well decisions to the selected bytes."""
    from constraint_gate import proof_matches,can_select
    out=Path(out);dest=Path(dest);package=read(dest/'design-records.json')
    audit=read(dest/'constraint-audit.json');well=read(dest/'constraint-well-review.json');digest=sha(r['contract_path'])
    if not audit.get('eligible_for_selection') or not can_select(audit.get('categories',{})) or not proof_matches(audit,package,digest):
        raise ValueError('CURRENT_NINE_CATEGORY_PROOF_REQUIRED:'+mode)
    if not well.get('completed') or not proof_matches(well,package,digest):
        raise ValueError('CURRENT_COMPLETED_WELL_REVIEW_REQUIRED:'+mode)
    if package.get('publication_status')!='PROVISIONAL':raise ValueError('PROVISIONAL_RESEARCH_STATUS_REQUIRED:'+mode)
    manual_candidate_audit(out,dest)
    evidence=('design-records.json','verification.json','accounting.json','constraint-audit.json','constraint-well-review.json','well-review-ledger.json','network.json')
    if (dest/'manual-graph-constraint-audit.json').exists():evidence+=('manual-graph-constraint-audit.json',)
    missing=[name for name in evidence if not (dest/name).is_file()]
    if missing:raise ValueError('CURRENT_SOLVER_EVIDENCE_MISSING:'+','.join(missing))
    inputs={p.name:sha(p) for p in (out/'inputs').glob('*.json')}
    proof=dict(status='PASS',mode=mode,generated_mode=package['goal_candidate']['mode_generated'],current_design_sha256=audit['current_design_sha256'],constraint_contract_sha256=digest,files_sha256={name:sha(dest/name) for name in evidence},source_input_pins=inputs,categories=audit['categories'],fixed_source_geometry_preserved=all(x['source']==x['retained'] for x in audit['details']['fixed_geometry'].values()),old_selected_routes_used=False,unknown_ground_subtracted=True,price_free_selection=mode=='LENGTH',permissions_confirmed=False,field_verified=False,HUMAN_REVIEWED=False,official_acceptance=False,global_optimum_claimed=False,native_export_verified=False,stage_timings_file='../../stage-timings.json')
    if (out/'controlled-experiment.json').exists():
        proof.update(experiment_kind=read(out/'controlled-experiment.json')['experiment_kind'],controlled_graph_changed_for_portal_bugfix=read(out/'controlled-experiment.json').get('controlled_graph_changed_for_portal_bugfix',False),old_selected_routes_used=True,incumbent_retained=True,controlled_manifest_sha256=sha(out/'controlled-experiment.json'))
    dump(dest/'solver-proof.json',proof);return proof

def choose_portfolio(fresh,out,request=None):
    fresh.e.choose()
    path=Path(out)/'selected-portfolios.json';portfolios=read(path)
    if 'TWO' not in portfolios and 'ONE' in portfolios:
        portfolios['TWO']=dict(portfolios['ONE'],selection_note='BOUNDED_SEARCH_RETAINED_AT_MOST_ONE_ENTRY_PER_GROUP_WITHIN_TWO_ENTRY_LIMIT')
    maximum=request_entry_limit(request,out);primary=portfolio_variant(maximum)
    if primary not in portfolios:
        portfolios[primary]=dict(portfolios.get('TWO',portfolios['ONE']),selection_note='BOUNDED_SEARCH_RETAINED_FEWER_ENTRIES_WITHIN_CONFIGURED_LIMIT')
    for key,row in portfolios.items():row['is_primary']=key==primary
    dump(path,portfolios)

def expand_candidate_assignments(assignments,specs):
    """Copy only capacity-valid, uniquely owned building assignments."""
    from copy import deepcopy
    result=deepcopy(assignments)
    for alias,spec in specs.items():
        if not alias.replace('_','').isalnum() or alias in assignments:raise ValueError('CANDIDATE_ALIAS_CONFLICT:'+alias)
        if spec['tree_strategy'] not in {'ROOT','NEAREST','COST_SHARE','LENGTH_SHARE','COST_INCREMENTAL'}:raise ValueError('TREE_STRATEGY')
        source=assignments[spec['assignment']]
        if not source['ownership'] or any(v<=0 or v>1024 for v in source['ports'].values()):raise ValueError('CANDIDATE_PM_CAPACITY')
        result[alias]=deepcopy(source)
    return result


def build_candidate_tree(public,root,options,*,strategy,mode=None):
    requested=strategy
    if mode=='LENGTH' and strategy.startswith('COST'):
        from cad2gis.design.actual_entry_routing import build_shared_tree
        tree=build_shared_tree(public,root,options,guide='LENGTH_SHARE');tree.graph.update(requested_tree_strategy=requested,effective_tree_strategy='LENGTH_SHARE',price_free_generation=True);return tree
    if strategy in {'ROOT','NEAREST'}:
        from cad2gis.design.roadside_consolidation import build_side_steiner
        return build_side_steiner(public,root,options,host_strategy=strategy)
    if strategy in {'COST_SHARE','LENGTH_SHARE'}:
        from cad2gis.design.actual_entry_routing import build_shared_tree
        return build_shared_tree(public,root,options,guide=strategy)
    raise ValueError('TREE_STRATEGY:'+strategy)


def build_incremental_shared_tree(public,root,options,*,paid_public_edges=(),paid_public_geometry=None,detour_limit=1.5):
    """Choose route/entry by incremental current-run civil, including overlaps.

    Required transport/earlier PM civil and this tree's new corridors are reused
    geometrically. Visibility edges can overlap without sharing graph endpoints.
    Full tariff quotation still bills the complete physical network exactly once.
    """
    import heapq,math,networkx as nx
    from copy import deepcopy
    from shapely.geometry import shape,Point,mapping
    from shapely.ops import unary_union
    from shapely.strtree import STRtree
    if public.is_directed() or public.is_multigraph() or not 1<=detour_limit<=2:raise ValueError('INCREMENTAL_SHARED_ROUTE_INPUT')
    paid={tuple(sorted(edge)) for edge in paid_public_edges};keys=[];lines=[];lengths=[];edge_index={}
    for a,b,data in public.edges(data=True):
        key=tuple(sorted((a,b)));edge_index[key]=len(keys);keys.append(key);lines.append(shape(data['geometry']));lengths.append(data['length_m'])
    index=STRtree(lines);unpaid=list(lengths);segments=[]
    if paid_public_geometry is not None and not paid_public_geometry.is_empty:segments.append(paid_public_geometry)
    segments += [lines[edge_index[key]] for key in paid if key in edge_index]
    initial=unary_union(segments)
    def add_paid(new):
        if not new:return
        segments.extend(new);recent=unary_union(new).buffer(.0002);coverage=unary_union(segments).buffer(.0001)
        for item in index.query(recent,predicate='intersects'):
            i=int(item);covered=lines[i].intersection(coverage).length
            # A point crossing is not civil reuse. Precision matches final noding.
            if covered>.01:unpaid[i]=max(0.,lengths[i]-min(lengths[i],covered))
    if segments:
        initial_segments=list(segments);segments=[];add_paid(initial_segments)
    distance=nx.single_source_dijkstra_path_length(public,root,weight='length_m')
    baseline={c:min(distance.get(row['node'],math.inf)+row['length_m'] for row in rows) for c,rows in options.items()}
    tree=nx.Graph();tree.add_node(root,**deepcopy(public.nodes[root]));used={root}
    for owner in sorted(options,key=lambda c:(baseline[c],c)):
        own_distance=nx.single_source_dijkstra_path_length(tree,root,weight='length_m')
        labels={};records={};queue=[];serial=0;winner=None
        limit=detour_limit*baseline[owner];wanted={}
        for row in options[owner]:wanted.setdefault(row['node'],[]).append(row)
        def offer(node,value,length,previous):
            nonlocal serial
            active=labels.setdefault(node,[])
            if any(records[i][1]<=value+1e-8 and records[i][2]<=length+1e-8 for i in active):return
            active[:]=[i for i in active if not (value<=records[i][1]+1e-8 and length<=records[i][2]+1e-8)]
            serial+=1;records[serial]=(node,value,length,previous);active.append(serial)
            # Keep both cost and physical-distance extremes. A single cheapest
            # label can consume the detour budget before reaching the entry.
            if len(active)>8:
                keep=set(sorted(active,key=lambda i:records[i][1])[:4]+sorted(active,key=lambda i:records[i][2])[:4]);active[:]=[i for i in active if i in keep]
            if serial in active:heapq.heappush(queue,(value,serial))
        for node in used:offer(node,28.*own_distance[node],own_distance[node],None)
        while queue:
            value,identifier=heapq.heappop(queue);node,_,travel,previous=records[identifier]
            if identifier not in labels[node]:continue
            if winner is not None and value>winner[0]:break
            for row in wanted.get(node,[]):
                if travel+row['length_m']<=limit:
                    candidate=(value+368.*row['length_m'],row['node'],identifier,row)
                    if winner is None or candidate[:3]<winner[:3]:winner=candidate
            for neighbor,edge in public[node].items():
                if neighbor in used:continue
                length=travel+edge['length_m']
                if length>limit:continue
                i=edge_index[tuple(sorted((node,neighbor)))];candidate=value+28.*edge['length_m']+340.*unpaid[i]
                offer(neighbor,candidate,length,identifier)
        if winner is None:raise ValueError('INCREMENTAL_SHARED_DETOUR_BOUND:'+owner)
        entry=winner[3];identifier=winner[2];route=[]
        while identifier is not None:
            node,_,_,identifier=records[identifier];route.append(node)
        route.reverse();added=[]
        for a,b in zip(route,route[1:]):
            tree.add_node(a,**deepcopy(public.nodes[a]));tree.add_node(b,**deepcopy(public.nodes[b]));tree.add_edge(a,b,**deepcopy(public[a][b]));added.append(shape(public[a][b]['geometry']))
        add_paid(added);used.update(route);target='entry:'+owner;line=shape(entry['geometry'])
        tree.add_node(target,geometry=mapping(Point(line.coords[-1])),private_building=owner)
        tree.add_edge(entry['node'],target,geometry=deepcopy(entry['geometry']),length_m=entry['length_m'],private_building=owner)
    if not nx.is_tree(tree) or any(tree.degree('entry:'+c)!=1 for c in options):raise ValueError('INCREMENTAL_SHARED_PRIVATE_TRANSIT')
    physical=unary_union([shape(d['geometry']) for a,b,d in tree.edges(data=True) if not d.get('private_building')])
    tree.graph.update(initial_paid_civil_m=initial.length,incremental_public_civil_proxy_m=physical.difference(initial.buffer(.0001)).length if not initial.is_empty else physical.length,full_tariffs_unchanged=True,old_route_geometry_read=False)
    return tree


def feasible_feeder_counts(counts,*,outlet_limit=6,total_port_limit=6,upstream_count=1):
    return tuple(k for k in counts if 0<k<=min(outlet_limit,total_port_limit-upstream_count))


def shared_physical_stage_metrics(tree,*,paid_geometry,support_cost):
    """Physical monetary surrogate; complete optical/resource quote is separate."""
    import math
    from shapely.geometry import shape
    from shapely.ops import unary_union
    from cad2gis.design.full_service_geometry import canonical_line_union
    lines=[shape(d['geometry']) for a,b,d in tree.edges(data=True)]
    physical=canonical_line_union(lines);paid=paid_geometry
    combined=unary_union([physical,paid]);overlap=physical.length+paid.length-combined.length
    branch=math.fsum(support_cost(shape(d['geometry'])) for n,d in tree.nodes(data=True) if tree.degree(n)>=3 and not d.get('private_building'))
    edge_m=math.fsum(d['length_m'] for a,b,d in tree.edges(data=True))
    return dict(unique_civil_m=combined.length,distribution_unique_m=physical.length,paid_overlap_m=overlap,physical_edge_m=edge_m,branch_support_proxy_mad=branch,proxy_mad=340.*combined.length+28.*edge_m+branch)


def guard_shared_physical_stage(before,candidate,*,paid_geometry,support_cost):
    a=shared_physical_stage_metrics(before,paid_geometry=paid_geometry,support_cost=support_cost)
    b=shared_physical_stage_metrics(candidate,paid_geometry=paid_geometry,support_cost=support_cost)
    accepted=b['proxy_mad']<=a['proxy_mad']+1e-5
    return (candidate if accepted else before),dict(before=a,candidate=b,accepted=accepted,surrogate_is_complete_quote=False,complete_quote_and_current_constraints_required=True)


def partition_signature(plan):
    return tuple(sorted(tuple(sorted(g['targets'])) for g in plan['groups']))


def archive_choice_vectors(plans,limit=4):
    """Keep initial plus archived combinations; proxy scores are not quotes."""
    if not 1<=limit<=8:raise ValueError('ARCHIVE_REPLAY_LIMIT')
    keys=sorted(plans);base={k:0 for k in keys};vectors=[base]
    distinct={k:[] for k in keys}
    for key in keys:
        seen=set()
        for index,plan in enumerate(plans[key]):
            signature=partition_signature(plan)
            if signature not in seen:distinct[key].append(index);seen.add(signature)
    for key in keys:
        initial_count=len(plans[key][0]['groups'])
        diverse=[i for i in distinct[key][1:] if len(plans[key][i]['groups'])!=initial_count]
        same=[i for i in distinct[key][1:] if len(plans[key][i]['groups'])==initial_count]
        distinct[key]=[0,*diverse,*same]
    maximum=max((len(v) for v in distinct.values()),default=1)
    # First cover whole-network alternatives and feeder counts, then coordinate
    # changes. A small budget must not be consumed by repeated first-rank swaps.
    for rank in range(1,maximum):
        vectors.append({k:distinct[k][min(rank,len(distinct[k])-1)] for k in keys})
    for rank in range(1,maximum):
        for key in keys:
            if len(distinct[key])>rank:vectors.append(dict(base,**{key:distinct[key][rank]}))
    output=[]
    for vector in vectors:
        if vector not in output:output.append(vector)
    return output[:limit]


def select_nonregressing(rows,incumbent,mode):
    candidates=[incumbent,*[r for r in rows if r['mode']==mode]]
    if mode=='COST':return min(candidates,key=lambda r:(r['total_mad'],r['length_objective_m'],r['candidate']))
    if mode=='LENGTH':return min(candidates,key=lambda r:(r['length_objective_m'],r.get('cable_field_m',0),r['candidate']))
    raise ValueError('COST_OR_LENGTH_MODE_REQUIRED')


def filter_candidate_evidence(candidates,validate):
    kept=[];rejected=[]
    for candidate in candidates:
        try:kept.append((candidate,validate(candidate)))
        except ValueError as exc:rejected.append(dict(candidate,reason=str(exc)))
    return kept,rejected


def attach_admitted_portals(graph,points,gates):
    from shapely.geometry import shape,Point,mapping
    from shapely.ops import substring
    options={}
    for gate in gates:
        if not gate.get('registry_eligible') or not gate.get('graph_usable'):continue
        core=shape(gate['core_geometry']);hosts={0.:gate['nodes'][0],1.:gate['nodes'][1]}
        hosts.update({float(h['fraction']):h['node'] for h in gate['terminal_hosts']})
        for fraction,node in hosts.items():
            point=core.interpolate(fraction,normalized=True);points[node]=point
            graph.add_node(node,geometry=mapping(point),support_cost_mad=100.,portal_id=gate['id'],authorized_linear_core=True)
        ordered=sorted(hosts.items())
        for (a,u),(b,v) in zip(ordered,ordered[1:]):
            line=substring(core,a*core.length,b*core.length)
            if line.length>.001:graph.add_edge(u,v,geometry=mapping(line),length_m=line.length,source_id='USER_ALLOWED_SHARED_BOUNDARY_ENTRY',portal_id=gate['id'],portal_group=gate['group_id'])
        for end in gate['public_end_leads']:
            for lead in end['graph_leads']:
                graph.add_edge(end['node'],lead['node'],geometry=lead['geometry'],length_m=lead['length_m'],source_id='ADMITTED_PUBLIC_MAIN_GRAPH_LEAD')
        for host in gate['terminal_hosts']:
            for entry in host['entries']:
                options.setdefault(entry['owner'],[]).append(dict(node=host['node'],geometry=entry['geometry'],length_m=entry['length_m'],owned_roof_indices=entry.get('owned_roof_indices',[]),portal_id=gate['id'],portal_group=gate['group_id'],requires_selected_portal=True))
    return options


def merge_contiguous_source_cores(features,*,core_validator=None):
    """Join exact touching pieces of one authorized two-owner passage only."""
    from copy import deepcopy
    import networkx as nx,re
    from shapely.geometry import shape,mapping
    from shapely.ops import unary_union,linemerge
    groups={};result=[]
    for index,feature in enumerate(features):
        value=deepcopy(feature);p=value['properties'];identifier=p.get('id',p.get('CODE'));p['source_segment_ids']=[identifier]
        refs=p.get('source_refs',[]);safe=p.get('authorization')=='USER_CONFIRMED_SHARED_BOUNDARY_ENTRY' and p.get('geometry_role')=='SOURCE_CONFIRMED_SHARED_BOUNDARY_CENTERLINE' and len(set(p.get('owners',[])))==2 and refs and all(isinstance(ref,dict) and ref.get('path') and re.fullmatch(r'[0-9a-fA-F]{64}',ref.get('sha256',ref.get('analysis_sha256',''))) for ref in refs)
        if not safe or core_validator is not None and not core_validator(value):result.append(value);continue
        key=(p['group_id'],tuple(sorted(p['owners'])),p.get('physical_entry_id'));groups.setdefault(key,[]).append(value)
    for rows in groups.values():
        graph=nx.Graph();graph.add_nodes_from(range(len(rows)));lines=[shape(row['properties'].get('shared_wall_geometry',row['geometry'])) for row in rows]
        for i,a in enumerate(lines):
            for j in range(i+1,len(lines)):
                if a.intersects(lines[j]):graph.add_edge(i,j)
        for component in nx.connected_components(graph):
            members=sorted(component,key=lambda i:rows[i]['properties'].get('id',rows[i]['properties'].get('CODE')));merged=unary_union([lines[i] for i in members]);merged=merged if merged.geom_type=='LineString' else linemerge(merged)
            if merged.geom_type!='LineString':result.extend(rows[i] for i in members);continue
            value=deepcopy(rows[members[0]]);p=value['properties'];p['source_segment_ids']=[rows[i]['properties'].get('id',rows[i]['properties'].get('CODE')) for i in members];p['physical_entry_id']=p.get('physical_entry_id',p.get('id',p.get('CODE')));p['source_segment_geometries']=[mapping(lines[i]) for i in members];p['shared_wall_geometry']=mapping(merged);value['geometry']=mapping(merged)
            p['source_refs']=list({json.dumps(ref,sort_keys=True):ref for i in members for ref in rows[i]['properties']['source_refs']}.values());result.append(value)
    return sorted(result,key=lambda row:row['properties'].get('id',row['properties'].get('CODE')))


def audit_physical_shared_entries(lines,portals,*,maximum_per_group=3,epsilon_m=.002):
    from shapely.geometry import LineString,shape
    from shapely.ops import unary_union
    if type(maximum_per_group) is not int or maximum_per_group<0 or not 0<epsilon_m<=.003:raise ValueError('PORTAL_COUNT_POLICY')
    physical=unary_union(lines);groups=sorted({p['group_id'] for p in portals});identities={group:set() for group in groups};used=[];internal=[]
    for portal in portals:
        if portal.get('registry_eligible') is False or portal.get('graph_usable') is False:continue
        center=shape(portal['quota_geometry']) if portal.get('quota_geometry') else LineString(portal.get('shared_wall_coordinates',portal['coordinates']))
        if center.is_empty:continue
        overlap=physical.intersection(center.buffer(epsilon_m)).length
        if overlap<=min(.05,center.length*.25):continue
        row=dict(id=portal['id'],group_id=portal['group_id'],physical_entry_id=portal.get('physical_entry_id',portal['id']),overlap_m=overlap)
        if portal.get('quota_role') in {'INTERNAL_SHARED_BOUNDARY','VISIBLE_PUBLIC_OPENING'}:internal.append(row);continue
        identities[portal['group_id']].add(row['physical_entry_id']);used.append(row)
    counts={group:len(keys) for group,keys in identities.items()}
    return dict(status='PASS' if all(n<=maximum_per_group for n in counts.values()) else 'FAIL',counts=counts,used=used,internal_or_open_used=internal,counted_physical_entry_ids={group:sorted(keys) for group,keys in identities.items()},maximum_per_group=maximum_per_group,count_basis='DISTINCT_EXTERNAL_PHYSICAL_SHARED_ENTRIES;INTERNAL_SEGMENTS_AND_OPEN_GROUND_EXCLUDED',construction_permission_confirmed=False)


def straighten_public_tree_chains(tree,*,public_validator,candidate_guard=None):
    from copy import deepcopy
    import networkx as nx
    from shapely.geometry import shape,Point,LineString,mapping
    if not nx.is_tree(tree):raise ValueError('PUBLIC_STRAIGHT_TREE_INPUT')
    result=deepcopy(tree);private_ends={n for a,b,d in tree.edges(data=True) if d.get('private_building') for n in (a,b)};protected=private_ends|{n for n in tree if tree.degree(n)!=2 or str(n).startswith(('site:','entry:'))};visited=set();trace=[]
    for start in sorted(protected):
        for neighbor in sorted(tree.neighbors(start)):
            if tree[start][neighbor].get('private_building') or frozenset((start,neighbor)) in visited:continue
            chain=[start,neighbor];visited.add(frozenset(chain))
            while chain[-1] not in protected:
                chain.append(next(n for n in tree.neighbors(chain[-1]) if n!=chain[-2]));visited.add(frozenset(chain[-2:]))
            xy=[]
            for a,b in zip(chain,chain[1:]):
                coords=list(shape(tree[a][b]['geometry']).coords)
                if Point(coords[-1]).distance(shape(tree.nodes[a]['geometry']))<Point(coords[0]).distance(shape(tree.nodes[a]['geometry'])):coords.reverse()
                xy.extend(coords if not xy else coords[1:])
            before=LineString(xy);direct=LineString([xy[0],xy[-1]])
            if before.length-direct.length<=1e-5 or direct.length<=.001 or not public_validator(direct):continue
            candidate=deepcopy(result);candidate.remove_nodes_from(chain[1:-1]);candidate.remove_edges_from(zip(chain,chain[1:]));candidate.add_edge(chain[0],chain[-1],geometry=mapping(direct),length_m=direct.length,source_id='ADMITTED_DIRECT_PUBLIC_CHAIN')
            accepted=True;guard=None
            if candidate_guard is not None:
                chosen,guard=candidate_guard(result,candidate);accepted=chosen is candidate
            if accepted:result=candidate
            trace.append(dict(from_node=chain[0],to_node=chain[-1],before_m=before.length,direct_m=direct.length,accepted=accepted,guard=guard))
    if not nx.is_tree(result) or any(result.nodes[n]!=tree.nodes[n] for n in protected):raise ValueError('PUBLIC_STRAIGHT_FIXED_ANCHOR_CHANGED')
    return result,trace


def public_line_is_admitted(line,policy,road):
    from shapely.ops import unary_union
    from cad2gis.design.reviewed_surface_routing import road_route_allowed
    from manual_graph_constraints import manual_allowed
    if policy.get('_manual_graph_constraints') and not manual_allowed(line,policy['_manual_graph_constraints']):return False
    if not public_policy_allowed(line,policy):return False
    if road.get('verge_m')!=1.:raise ValueError('ROAD_ONE_METRE_POLICY_REQUIRED')
    interiors=policy.get('_individual_research_interiors')
    if interiors is None:interiors=unary_union([g.buffer(-.002) for g in policy['buildings'].values()])
    unknown=policy.get('_native_unknown_union')
    if unknown is None:unknown=unary_union(policy['other_buildings'])
    source=policy.get('_source_roof_interiors')
    return line.length>.001 and policy['scope'].buffer(.001).covers(line) and policy['public_allowed'].buffer(.001).covers(line) and line.intersection(interiors).length<=.005 and line.intersection(unknown).length<=.001 and (source is None or line.intersection(source).length<=.005) and road_route_allowed(line,road)


def patch_manual_graph_template(path):
    path=Path(path);source=path.read_text('utf8')
    if 'MANUAL_GRAPH_CONSTRAINTS_V1' in source:return
    marker='    names=list(points);'
    if source.count(marker)!=1:raise ValueError('MANUAL_GRAPH_VISIBILITY_INTERFACE')
    injection="    # MANUAL_GRAPH_CONSTRAINTS_V1\n    from manual_graph_constraints import bind_manual_policy,inject_manual_vertices,attach_manual_candidates,filter_manual_graph\n    bind_manual_policy(policy,record)\n    manual_ledger=inject_manual_vertices(points,policy,road,road_route_allowed)\n"
    source=source.replace(marker,injection+marker)
    marker='    tf=Transformer.from_crs('
    if source.count(marker)!=1:raise ValueError('MANUAL_GRAPH_ROOT_INTERFACE')
    source=source.replace(marker,"    manual_ledger.update(attach_manual_candidates(graph,points,policy,road,road_route_allowed,support_cost=lambda p:100. if min(p.distance(g) for g in policy['buildings'].values())<=1.5 else 6000.))\n    manual_ledger.update(filter_manual_graph(graph,record))\n    dump(DEST/'manual-graph-constraint-ledger.json',manual_ledger)\n"+marker)
    path.write_text(source,'utf8')


def manual_candidate_audit(out,folder):
    from manual_graph_constraints import require_manual_package
    out=Path(out);folder=Path(folder);path=out/'inputs/design-surfaces.json'
    if not path.exists():return dict(status='NOT_CONFIGURED')
    record=read(path)
    if not record.get('manual_revision') and shared_entry_enabled(record,project_id='Plan'):return dict(status='NOT_CONFIGURED')
    network=read(folder/'network.json') if (folder/'network.json').exists() else {}
    selected_edges=[edge for district in network.get('districts',[]) for edge in district.get('edges',[])]
    audit=require_manual_package(read(folder/'design-records.json'),record,selected_edges=selected_edges,automatic_portals=read(out/'all-portals.json') if (out/'all-portals.json').exists() else ())
    dump(folder/'manual-graph-constraint-audit.json',audit);return audit


def install_manual_plan_runtime(fresh,record,out):
    from manual_graph_constraints import filter_manual_graph
    native=fresh.add_portals
    def add_portals(graph,points,policy,road):
        result=native(graph,points,policy,road)
        dump(Path(out)/'manual-portal-block-filter.json',filter_manual_graph(graph,record))
        return result
    fresh.add_portals=add_portals


def add_visible_site_access(graph,root,roots,policy,road):
    from shapely.geometry import mapping
    added=0
    for distance,node,line in roots:
        if graph.has_edge(root,node) or not public_line_is_admitted(line,policy,road):continue
        graph.add_edge(root,node,length_m=line.length,geometry=mapping(line),source_id='FIXED_SOURCE_SITE_VISIBLE_ACCESS');added+=1
    return dict(added=added,root=root,source_point_moved=False,private_or_unknown_ground_added=False)


def patch_visible_site_access(path):
    path=Path(path);text=path.read_text('utf8');marker="        sites[code]=root_name;contacts[code]=";old="        from plan_solver import add_visible_site_access\n        add_visible_site_access(graph,root_name,roots,policy,road)\n";patch="        from plan_solver import add_visible_site_access\n        site_policy=dict(policy);site_policy['_source_roof_interiors']=unary_union([shape(f['geometry']).buffer(-.002) for f in record['layers'].get('shared_boundary_source_roofs',[])])\n        add_visible_site_access(graph,root_name,roots,site_policy,road)\n"
    if patch in text:return
    text=text.replace(old,'')
    if text.count(marker)!=1:raise ValueError('VISIBLE_SITE_ACCESS_INTERFACE')
    path.write_text(text.replace(marker,patch+marker),'utf8')


def complete_public_portal_component_leads(gate,policy,*,graph_points,main_nodes,road_route_allowed,road):
    """Node an already admitted exact core into public islands, anchored to main."""
    from copy import deepcopy
    from shapely.geometry import Point,LineString,shape,mapping
    from shapely.ops import unary_union
    from shapely.prepared import prep
    value=deepcopy(gate)
    if not value.get('registry_eligible') or not value.get('graph_usable'):return value
    if road.get('verge_m')!=1.:raise ValueError('ROAD_ONE_METRE_POLICY_REQUIRED')
    core=shape(value['core_geometry']);public=policy['public_allowed'];prepared=prep(public.buffer(.002))
    unknown=unary_union(policy['other_buildings']);interiors=unary_union([g.buffer(-.002) for g in policy['buildings'].values()])
    def valid(end,node,line):
        start=Point(core.coords[0 if end==0 else -1])
        return node in graph_points and start.distance(public)<=.002 and Point(line.coords[0]).distance(start)<.001 and Point(line.coords[-1]).distance(graph_points[node])<.001 and .01<line.length<=15. and prepared.covers(line) and line.intersection(unknown).length<=.001 and line.intersection(interiors).length<=.005 and road_route_allowed(line,road)
    anchor=any(lead['node'] in main_nodes and valid(end['end'],lead['node'],shape(lead['geometry'])) for end in value['public_end_leads'] for lead in end['graph_leads'])
    if not anchor:
        value.update(graph_usable=False,registry_eligible=False)
        value.setdefault('registry_rejection_reasons',[]).append('INDEPENDENT_PUBLIC_MAIN_ANCHOR_REQUIRED')
        return value
    additions=[]
    for end,xy in enumerate((core.coords[0],core.coords[-1])):
        point=Point(xy)
        if point.distance(public)>.002:continue
        existing=next((row for row in value['public_end_leads'] if row['end']==end),None)
        remaining=4-sum(lead['node'] not in main_nodes for lead in existing['graph_leads']) if existing else 4
        if remaining<=0:continue
        leads=[];known={row['node'] for row in existing['graph_leads']} if existing else set()
        nearest=sorted((point.distance(p),str(node),node) for node,p in graph_points.items() if node not in main_nodes and node not in known)
        for distance,_,node in nearest:
            if distance>15.:break
            if distance<=.01:continue
            line=LineString([point,graph_points[node]])
            if valid(end,node,line):leads.append(dict(node=node,length_m=line.length,geometry=mapping(line),verified_public_component_extension=True))
            if len(leads)>=remaining:break
        if leads:
            if existing:existing['graph_leads'].extend(leads)
            else:value['public_end_leads'].append(dict(end=end,node=value['nodes'][end],coordinates=list(xy),graph_leads=leads))
            additions.extend(dict(end=end,**lead) for lead in leads)
    value['public_component_lead_completion']=dict(main_anchor_independently_verified=True,added_leads=additions,public_component_leads=[dict(end=end['end'],**lead) for end in value['public_end_leads'] for lead in end['graph_leads'] if lead['node'] not in main_nodes],public_polygon_changed=False,core_buffer_ground_created=False)
    return value


def patch_ordinary_entry_sampling(path):
    path=Path(path);source=path.read_text('utf8');before="if n in graph and n not in sites.values()";after=before+" and not str(n).startswith('portal:')"
    if after in source:return
    if source.count(before)!=1:raise ValueError('ORDINARY_ENTRY_SAMPLING_INTERFACE')
    path.write_text(source.replace(before,after),'utf8')


def merge_portal_entry_options(ordinary,extra):
    result={code:[row for row in rows if not str(row['node']).startswith('portal:')] for code,rows in ordinary.items()}
    for owner,rows in extra.items():result[owner].extend(rows)
    return result


def filter_portfolio_entry_options(options,portfolios,variant):
    selected=set(portfolios[variant]['portals'])
    return {code:[row for row in rows if not row.get('requires_selected_portal') or row.get('portal_id') in selected] for code,rows in options.items()}


def selected_core_policy(policy,gates):
    from shapely.geometry import LineString
    from shapely.ops import unary_union
    from shapely.prepared import prep
    value=dict(policy);cores=unary_union([LineString(g['coordinates']) for g in gates if shared_entry_enabled(policy) and g.get('registry_eligible') and g.get('graph_usable')])
    base=policy.get('_portal_base_public',policy['public_allowed'])
    value.update(_portal_base_public=base,_authorized_portal_cores=cores,public_allowed=base.union(cores),_entry_cache={})
    value['_prepared_allowed']=prep(value['public_allowed'].buffer(.002))
    return value


def portal_owned_entry_line(start,target,owner,policy,native):
    line=native(start,target,owner,policy)
    from manual_graph_constraints import manual_allowed
    if line is not None and policy.get('_manual_graph_constraints') and not manual_allowed(line,policy['_manual_graph_constraints']):return None
    if line is None or '_authorized_portal_cores' not in policy:return line
    from shapely.ops import unary_union
    # Additional core-host candidates must not use unclassified space as a lead.
    if start.distance(policy['_authorized_portal_cores'])<.003:
        allowed=unary_union([policy['buildings'][owner],policy['_portal_base_public'],policy['_authorized_portal_cores']]).buffer(.002)
        foreign=unary_union([g.buffer(-.002) for code,g in policy['buildings'].items() if code!=owner]+policy['other_buildings'])
        if line.difference(allowed).length>.005 or line.intersection(foreign).length>.005 or line.intersection(unary_union(policy['other_buildings'])).length>.001:return None
    return line


def portal_subset_graph(graph,selected):
    value=graph.copy()
    value.remove_edges_from([(a,b) for a,b,d in value.edges(data=True) if d.get('portal_id') and d['portal_id'] not in selected])
    return value


def build_source_portals(graph,points,policy,road,out):
    import networkx as nx
    from shapely.geometry import shape,mapping
    from portal_entry_admission import admit_source_portal
    from cad2gis.design.reviewed_surface_routing import entry_line,road_route_allowed
    record=read(out/'inputs/design-surfaces.json');buildings=read(out/'inputs/buildings.json')
    collection=record['layers'].get('shared_boundary_corridors',[]);features=collection.get('features',[]) if isinstance(collection,dict) else collection
    collection=record['layers'].get('shared_boundary_source_roofs',[]);roofs=collection.get('features',[]) if isinstance(collection,dict) else collection
    source_roofs={f['properties']['CODE']:shape(f['geometry']) for f in roofs};groups={g['id']:set(g['members']) for g in read(out/'groups.json')}
    site=next(n for n in graph if str(n).startswith('site:'));main=set(nx.node_connected_component(graph,site));base_points=dict(points);gates=[]
    from shapely.ops import unary_union
    source_inside=unary_union([g.buffer(-.002) for g in source_roofs.values()]);research_inside=unary_union([g.buffer(-.002) for g in policy['buildings'].values()]);unknown=unary_union(policy['other_buildings'])
    def merge_safe(feature):
        p=feature['properties'];core=shape(p.get('shared_wall_geometry',feature['geometry']));owners=p.get('owners',[])
        return core.geom_type=='LineString' and set(owners)<=set(source_roofs) and core.equals(shape(feature['geometry'])) and all(core.difference(source_roofs[owner].boundary.buffer(.003)).length<=.01 for owner in owners) and core.intersection(source_inside).length<=.005 and core.intersection(research_inside).length<=.005 and core.intersection(unknown).length<=.001 and policy['scope'].buffer(.003).covers(core) and road_route_allowed(core,road)
    source_segment_count=len(features);features=merge_contiguous_source_cores(features,core_validator=merge_safe)
    for feature in features:
        gate=admit_source_portal(feature,policy,source_roofs=source_roofs,group_members=groups,buildings=buildings,graph_points=base_points,main_nodes=main,entry_line=entry_line,road_route_allowed=road_route_allowed,road=road)
        from manual_graph_constraints import manual_portal_evidence_current
        if not manual_portal_evidence_current(feature['properties'].get('owners',[]),policy,source_roofs):
            gate.update(registry_eligible=False,graph_usable=False)
            gate.setdefault('registry_rejection_reasons',[]).append('MANUAL_BUILDING_CHANGED_FRESH_SOURCE_PORTAL_EVIDENCE_REQUIRED')
        gate['source_segment_ids']=feature['properties']['source_segment_ids'];gate['source_segment_geometries']=feature['properties'].get('source_segment_geometries',[feature['geometry']])
        gate=complete_public_portal_component_leads(gate,policy,graph_points=base_points,main_nodes=main,road_route_allowed=road_route_allowed,road=road)
        # Quota counts use the non-public exact core, so open ground is free.
        gate['quota_geometry']=mapping(shape(gate['core_geometry']).difference(policy['public_allowed']))
        if shape(gate['quota_geometry']).is_empty:gate['quota_role']='VISIBLE_PUBLIC_OPENING'
        gates.append(gate)
    extra=attach_admitted_portals(graph,points,gates)
    dump(out/'all-portals.json',gates);dump(out/'portal-entry-options.json',extra)
    print(json.dumps(dict(phase='AUTHORIZED_SOURCE_PORTALS',source_segment_count=source_segment_count,total=len(gates),usable=sum(g['graph_usable'] for g in gates),public_distribution_proofs=sum(g.get('public_distribution_proof',{}).get('uses_authorized_nonpublic_core',False) for g in gates),owned_entry_options=sum(map(len,extra.values())),main_nodes=len(main))),flush=True)


def terminal_entry_portfolio(gates,options,buildings,maximum_per_group=3):
    best={code:min(row['length_m'] for row in rows if not row.get('requires_selected_portal')) for code,rows in options.items()}
    selected=[];trace=[]
    while True:
        pool=[]
        for gate in gates:
            if not gate.get('graph_usable') or gate['id'] in selected:continue
            if not entry_can_be_selected(gate,gates,selected,maximum_per_group):continue
            values={}
            for host in gate['terminal_hosts']:
                if not host['uses_authorized_core']:continue
                for entry in host['entries']:values[entry['owner']]=min(values.get(entry['owner'],float('inf')),entry['length_m'])
            gain=sum(max(0.,best[c]-length)*buildings[c]['units'] for c,length in values.items())
            pool.append((-gain,gate['id'],values))
        if not pool:break
        negative,key,values=min(pool,key=lambda row:(row[0],row[1]))
        if negative>=-1e-6:break
        selected.append(key);trace.append(dict(portal=key,weighted_private_lead_gain=-negative))
        for code,length in values.items():best[code]=min(best[code],length)
    return dict(portals=selected,private_lead_surrogate=sum(best[c]*buildings[c]['units'] for c in best),trace=trace,surrogate_is_complete_quote=False,selection_basis='DIVERSE_OWNED_TERMINAL_HOSTS_RETAINED_FOR_FULL_OBJECTIVE_REPLAY')


def reachable_entry_distance_surrogate(distances,options,buildings):
    import math
    unreachable=0;connected=0.
    for code,rows in options.items():
        distance=min((d.get(row['node'],math.inf)+row['length_m'] for d in distances for row in rows),default=math.inf)
        if math.isfinite(distance):connected+=distance*buildings[code]['units']
        else:unreachable+=buildings[code]['units']
    return unreachable,connected


def activation_entry_portfolio(graph,gates,options,buildings,root,*,two_portals=(),maximum_per_group=3,required_roots=()):
    """A connectivity-diverse candidate alongside the configured primary cap.

    Each group's first gate maximizes newly reachable ordinary public graph
    nodes, then entry alternatives, against the same no-core base graph. Node
    counts are sampling counts, not inferred square metres or monetary value.
    """
    import networkx as nx
    from collections import Counter
    if graph.is_directed() or graph.is_multigraph() or type(maximum_per_group) is not int or maximum_per_group<1:raise ValueError('ACTIVATION_PORTFOLIO_INPUT')
    started=time.perf_counter();legal={g['id']:g for g in gates if g.get('registry_eligible') and g.get('graph_usable')}
    base=portal_subset_graph(graph,set())
    public_nodes={n for n,d in graph.nodes(data=True) if not str(n).startswith(('portal:','site:')) and not d.get('authorized_linear_core') and not d.get('private_building')}
    public_components=[];component_by_node={}
    for component in sorted(nx.connected_components(base),key=lambda nodes:min(map(str,nodes))):
        ordinary=component&public_nodes
        if not ordinary:continue
        identifier='PUBLIC_COMPONENT_'+str(len(public_components)+1)
        public_components.append(dict(id=identifier,public_node_count=len(ordinary),representative_node=min(map(str,ordinary))))
        component_by_node.update({n:identifier for n in ordinary})
    def reachable(selected):
        if root not in graph:return set()
        view=nx.subgraph_view(graph,filter_edge=lambda a,b:not graph[a][b].get('portal_id') or graph[a][b]['portal_id'] in selected)
        return set(nx.node_connected_component(view,root))
    def entries(nodes,selected):
        return {(code,index) for code in buildings for index,row in enumerate(options.get(code,[])) if row['node'] in nodes and (not row.get('requires_selected_portal') or row.get('portal_id') in selected)}
    base_nodes=reachable(set());base_entries=entries(base_nodes,set());base_buildings={code for code,index in base_entries}
    candidates=[]
    for key,gate in sorted(legal.items()):
        nodes=reachable({key});available=entries(nodes,{key});new_public=(nodes-base_nodes)&public_nodes;new_entries=available-base_entries;new_buildings={code for code,index in available}-base_buildings
        candidates.append(dict(portal=key,group_id=gate['group_id'],physical_entry_id=gate.get('physical_entry_id',key),new_public_node_count=len(new_public),new_public_component_ids=sorted({component_by_node[n] for n in new_public}),new_reachable_entry_option_count=len(new_entries),new_reachable_buildings=sorted(new_buildings),new_reachable_demand_units=sum(buildings[c]['units'] for c in new_buildings)))
    selected=[];first={};counts=Counter();physical=set();trace=[]
    def add(key,basis):
        gate=legal.get(key)
        if gate is None:return
        identity=(gate['group_id'],gate.get('physical_entry_id',key))
        if not entry_can_be_selected(gate,list(legal.values()),selected,maximum_per_group):return
        selected.append(key)
        if counted_entry(gate) and identity not in physical:physical.add(identity);counts[gate['group_id']]+=1
        trace.append(dict(portal=key,group_id=gate['group_id'],basis=basis))
    for group in sorted({g['group_id'] for g in legal.values()}):
        pool=[row for row in candidates if row['group_id']==group]
        best=min(pool,key=lambda row:(-row['new_public_node_count'],-row['new_reachable_entry_option_count'],-row['new_reachable_demand_units'],row['portal']))
        if best['new_public_node_count'] or best['new_reachable_entry_option_count']:
            add(best['portal'],'GROUP_FIRST_SINGLE_GATE_ACTIVATION');first[group]=best['portal']
    for key in two_portals:add(key,'TWO_DISTANCE_DIVERSITY_SUPPLEMENT')
    nodes=reachable(set(selected));available=entries(nodes,set(selected));served={code for code,index in available};missing=sorted(set(buildings)-served);roots=list(dict.fromkeys([root,*required_roots]));disconnected=[node for node in roots if node not in nodes];reasons=[]
    if root not in graph:reasons.append('ROOT_NOT_IN_FROZEN_GRAPH')
    if disconnected:reasons.append('REQUIRED_SITE_ROOT_DISCONNECTED')
    if missing:reasons.append('DEMAND_UNREACHABLE')
    new_public=(nodes-base_nodes)&public_nodes
    return dict(portals=selected,available=not reasons,status='AVAILABLE' if not reasons else 'UNAVAILABLE',is_primary=False,primary_variant=portfolio_variant(maximum_per_group),unavailable_reasons=reasons,selection_basis='PER_GROUP_PUBLIC_COMPONENT_ACTIVATION_THEN_CONFIGURED_CAP_DIVERSITY',gain_order=['NEW_PUBLIC_GRAPH_NODES','NEW_REACHABLE_ENTRY_OPTIONS','NEW_REACHABLE_DEMAND_UNITS'],public_node_counts_are_not_area=True,maximum_entries_per_group=maximum_per_group,quota_counts=dict(sorted(counts.items())),first_per_group=first,trace=trace,root=root,required_roots=roots,disconnected_roots=disconnected,base_root_reachable_node_count=len(base_nodes),base_reachable_public_node_count=len(base_nodes&public_nodes),base_reachable_entry_option_count=len(base_entries),base_unreachable_buildings=sorted(set(buildings)-base_buildings),base_public_components=public_components,single_gate_evaluations=candidates,new_public_component_count=len({component_by_node[n] for n in new_public}),new_public_node_count=len(new_public),reachable_building_count=len(served),total_building_count=len(buildings),reachable_entry_option_count=len(available),unreachable_buildings=missing,unreachable_demand_units=sum(buildings[c]['units'] for c in missing),surrogate_is_complete_quote=False,full_objective_required_before_selection=True,elapsed_seconds=time.perf_counter()-started)


def choose_source_portfolios(fresh,out,request=None):
    import math,networkx as nx
    graph=fresh.e.load(out/'graph-all.json');gates=[g for g in read(out/'all-portals.json') if g.get('graph_usable')];options=read(out/'entry-options.json');buildings=read(out/'inputs/buildings.json')
    roots=[n for code,n in read(out/'graph-01/site-contacts.json')['sites'].items() if code!='JAD-MAR1076'];evaluations=0
    def score(selected):
        nonlocal evaluations
        candidate=portal_subset_graph(graph,set(selected));dist=[nx.single_source_dijkstra_path_length(candidate,n,weight='length_m') for n in roots]
        eligible={code:[r for r in rows if not r.get('requires_selected_portal') or r.get('portal_id') in selected] for code,rows in options.items()}
        value=reachable_entry_distance_surrogate(dist,eligible,buildings)
        evaluations+=1;return value
    maximum=request_entry_limit(request,out);primary=portfolio_variant(maximum)
    selected=[];value=score(selected);portfolios={};started=time.monotonic()
    for quota in range(1,maximum+1):
        while time.monotonic()-started<65:
            pool=[]
            for gate in gates:
                if not entry_can_be_selected(gate,gates,selected,quota):continue
                pool.append((score([*selected,gate['id']]),gate['id']))
            if not pool:break
            new,key=min(pool)
            if new[0]>value[0] or new[0]==value[0] and new[1]>=value[1]-1e-5:break
            selected.append(key);value=new
        portfolios[portfolio_variant(quota)]=dict(portals=list(selected),unreachable_demand_units=value[0],distance_load_surrogate=value[1] if value[0]==0 else None,connected_distance_load_surrogate=value[1],surrogate_is_complete_quote=False,maximum_entries_per_group=quota,is_primary=quota==maximum,quota_counts=physical_entry_counts(gates,selected))
    portfolios['TERMINAL']=terminal_entry_portfolio(gates,options,buildings,maximum_per_group=maximum)
    contacts=read(out/'graph-01/site-contacts.json')['sites'];source_sites=read(out/'inputs/original-records.json')['layers']['SITE']
    nro=next((row.get('properties',row)['CODE'] for row in source_sites if row.get('properties',row).get('TYPE')=='NRO'),None)
    portfolios['ACTIVATION']=activation_entry_portfolio(graph,gates,options,buildings,contacts.get(nro),two_portals=portfolios[primary]['portals'],maximum_per_group=maximum,required_roots=contacts.values())
    portfolios['ACTIVATION']['primary_variant']=primary
    dump(out/'selected-portfolios.json',portfolios);dump(out/'portal-selection-search.json',dict(evaluations=evaluations,elapsed_seconds=time.monotonic()-started,selected=portfolios,maximum_per_group=maximum,primary_variant=primary,activation_single_gate_evaluations=len(portfolios['ACTIVATION']['single_gate_evaluations'])))


def patch_owned_portal_audit(snapshot):
    p=snapshot/'audit_constraints.py';s=p.read_text('utf8')
    needle="    buildings_in=read(inputs/'buildings.json');policy['fixed_entry_points']="
    repl="    from plan_solver import selected_core_policy,portal_owned_entry_line\n    policy=selected_core_policy(policy,chosen)\n"+needle
    if repl not in s:
        if s.count(needle)!=1:raise ValueError('PORTAL_PRIVATE_AUDIT_INTERFACE')
        s=s.replace(needle,repl).replace('accepted=entry_line(start,target,owner,policy)','accepted=portal_owned_entry_line(start,target,owner,policy,entry_line)').replace("if layer=='CABLE':public_cable.append(public)","if layer=='CABLE':public_cable.append(line)")
        p.write_text(s,'utf8')
    p=snapshot/'experiment.py';s=p.read_text('utf8').replace("audit=audit_portals(public,read(OUT/'all-portals.json'))","audit=audit_portals([final_underground],read(OUT/'all-portals.json'))").replace("audit=audit_portals(public,read(OUT/'all-portals.json'),maximum_per_group=","audit=audit_portals([final_underground],read(OUT/'all-portals.json'),maximum_per_group=");p.write_text(s,'utf8')
    p=snapshot/'shared_boundary_portals.py';s=p.read_text('utf8').replace('from shapely.geometry import LineString, Point','from shapely.geometry import LineString, Point, shape')
    s=s.replace("center=LineString(p.get('shared_wall_coordinates',p['coordinates']))","center=shape(p['quota_geometry']) if p.get('quota_geometry') else LineString(p.get('shared_wall_coordinates',p['coordinates']))")
    quota_import='from plan_solver import audit_physical_shared_entries as audit_portals'
    if quota_import not in s:s+='\n'+quota_import+'\n'
    p.write_text(s,'utf8')


def portal_initialize(r):
    source=r['incumbent_directory'];out=r['output_directory']
    if (out/'inputs').exists():raise ValueError('PORTAL_OUTPUT_ALREADY_INITIALIZED')
    for folder in ('inputs','snapshot'):shutil.copytree(source/folder,out/folder)
    changed_surface='surface_directory' in r
    if changed_surface:
        previous=read(source/'inputs/design-surfaces.json');install_admitted_surface(r,out/'inputs');current=read(out/'inputs/design-surfaces.json')
        unchanged=surface_fixed_sections_match(previous,current)
        if not all(unchanged.values()):raise ValueError('ONLY_REVIEWED_PUBLIC_GROUND_MAY_CHANGE:'+str(unchanged))
        dump(out/'surface-change-verification.json',dict(previous_surface_sha256=sha(source/'inputs/design-surfaces.json'),current_surface_sha256=sha(out/'inputs/design-surfaces.json'),unchanged_sections=unchanged,source_registry_provenance_refreshed={name:previous['layers'].get(name)!=current['layers'].get(name) for name in ('shared_boundary_corridors','shared_boundary_source_roofs')},fixed_source_files_unchanged={name:sha(source/'inputs'/name)==sha(out/'inputs'/name) for name in ('buildings.json','original-records.json','source-profile.json')}))
    shutil.copy2(source/'groups.json',out/'groups.json')
    shutil.copy2(Path(__file__).with_name('portal_entry_admission.py'),out/'snapshot/portal_entry_admission.py')
    shutil.copy2(Path(__file__).with_name('manual_graph_constraints.py'),out/'snapshot/manual_graph_constraints.py')
    shutil.copy2(Path(__file__).with_name('entry_quota.py'),out/'snapshot/entry_quota.py')
    shutil.copy2(Path(__file__).with_name('shared_entry_policy.py'),out/'snapshot/shared_entry_policy.py')
    patch_owned_portal_audit(out/'snapshot')
    patch_ordinary_entry_sampling(out/'snapshot/templates/build_graph.py')
    patch_visible_site_access(out/'snapshot/templates/build_graph.py')
    patch_manual_graph_template(out/'snapshot/templates/build_graph.py')
    incumbent={}
    for mode,row in read(source/'research-solve-result.json')['selected'].items():
        relative=Path('FALLBACK/replays-v2')/row['candidate'];shutil.copytree(source/'delivery'/mode,out/relative)
        incumbent[mode]=dict(row,folder=str(relative),variant='FALLBACK')
    facts={p.name:sha(p) for p in (out/'inputs').glob('*.json')}
    kind='REVIEWED_COURTYARD_GROUND_NEW_GRAPH_WITH_PREVIOUS_STRICT_FALLBACK' if changed_surface else 'PORTAL_GATE_BUGFIX_NEW_GRAPH_WITH_V5_FALLBACK'
    dump(out/'controlled-experiment.json',dict(experiment_kind=kind,controlled_graph_changed_for_portal_bugfix=True,source_directory=str(source),source_fact_sha256=facts,constraint_contract_sha256=sha(r['contract_path']),incumbent_candidates=incumbent,public_surface_polygon_changed=changed_surface,core_buffer_ground_created=False,portal_module_sha256=sha(out/'snapshot/portal_entry_admission.py')))
    dump(out/'cold-start-inputs.json',dict(experiment_kind=kind,controlled_graph_changed_for_portal_bugfix=True,fresh_imagery_claimed=False,public_graph_will_be_rebuilt=True,previous_routes_retained_only_as_revalidated_fallback=True,source_fact_files=facts))
    dump(out/'snapshot/snapshot-manifest.json',{str(p.relative_to(out/'snapshot')):sha(p) for p in (out/'snapshot').rglob('*.py')})


def prepare_source_portfolio(fresh,r,variant):
    import networkx as nx
    out=r['output_directory']
    if read(out/'selected-portfolios.json')[variant].get('available') is False:raise ValueError('PORTFOLIO_UNAVAILABLE:'+variant)
    h,folder,selected=fresh.harness(variant);ids={g['id'] for g in selected}
    graph=portal_subset_graph(fresh.e.load(out/'graph-all.json'),ids);contacts=read(out/'graph-01/site-contacts.json')
    graph=graph.subgraph(nx.node_connected_component(graph,contacts['sites']['JAD-MAR1076'])).copy()
    dump(folder/'graph/public-graph.json',fresh.e.serial(graph));dump(folder/'graph/site-contacts.json',contacts)
    options={code:[row for row in rows if row['node'] in graph and (not row.get('requires_selected_portal') or row.get('portal_id') in ids)] for code,rows in read(out/'entry-options.json').items()}
    if not all(options.values()):raise ValueError('MISSING_OWNED_PORTAL_OR_PUBLIC_ENTRY')
    dump(folder/'graph/entry-options.json',options)
    h.prepare();fresh.e.add_group_assignment(variant)
    dump(folder/'source-pins.json',{str(p):sha(p) for p in (folder/'inputs').glob('*.json')})


def install_owned_portal_routing(fresh,r):
    if not r.get('source_portal_bugfix'):return
    out=r['output_directory'];fresh.add_portals=lambda graph,points,policy,road:build_source_portals(graph,points,policy,road,out)
    fresh.e.choose=lambda:choose_source_portfolios(fresh,out,r)
    original=fresh.harness
    def harness(variant):
        h,folder,selected=original(variant);native_entry=h.entry_line
        h.admit_surfaces=lambda record:selected_core_policy(fresh.e.normalized_policy(record),selected)
        h.entry_line=lambda start,target,owner,policy:portal_owned_entry_line(start,target,owner,policy,native_entry)
        return h,folder,selected
    fresh.harness=harness;fresh.e.harness=harness


def controlled_initialize(r):
    """Clone frozen graph and seed into a new explicitly controlled experiment."""
    source=r['incumbent_directory'];out=r['output_directory']
    if (out/'controlled-experiment.json').exists() or (out/'inputs').exists():raise ValueError('CONTROLLED_OUTPUT_ALREADY_INITIALIZED')
    if source.resolve()==out.resolve():raise ValueError('INCUMBENT_MUST_REMAIN_READ_ONLY')
    variant=requested_variant(r)
    folders=('inputs','snapshot','graph-01',variant+'/inputs',variant+'/graph',variant+'/prepared')
    files=('graph-all.json','entry-options.json','all-portals.json','groups.json','selected-portfolios.json')
    for name in folders:shutil.copytree(source/name,out/name)
    for name in files:shutil.copy2(source/name,out/name)
    pins={str(p.relative_to(source)):sha(p) for name in ('inputs','graph-01',variant+'/graph',variant+'/prepared') for p in (source/name).rglob('*.json')}
    pins.update({name:sha(source/name) for name in files});pins['constraint_contract']=sha(r['contract_path'])
    source_pins={str(p):sha(p) for p in (out/variant/'inputs').glob('*.json')};dump(out/variant/'source-pins.json',source_pins)
    specs=r.get('candidate_specs',{})
    assignments=read(out/variant/'prepared/assignments.json');dump(out/variant/'prepared/assignments.json',expand_candidate_assignments(assignments,specs))
    for mode in ('COST','LENGTH'):
        row=read(source/'research-solve-result.json')['selected'][mode]
        relative=Path(row['folder']);shutil.copytree(source/relative,out/relative)
    dump(out/'controlled-experiment.json',dict(experiment_kind='SAME_FROZEN_GRAPH_ALGORITHM_ABLATION_NOT_FRESH_REBUILD',source_directory=str(source),source_sha256=pins,source_input_and_graph_hashes_unchanged=True,incumbent_candidates={m:read(source/'research-solve-result.json')['selected'][m] for m in ('COST','LENGTH')},candidate_specs=specs,old_selected_routes_used_as_incumbents=True,graph_rebuilt=False,surface_constraints_relaxed=False,contract_sha256=sha(r['contract_path'])))
    dump(out/'cold-start-inputs.json',dict(experiment_kind='CONTROLLED_ABLATION_NOT_COLD_START',fresh_graph_claimed=False,previous_incumbent_retained=True,controlled_manifest='controlled-experiment.json'))


def install_candidate_search(fresh,r,assignment,mode=None):
    spec=r.get('candidate_specs',{}).get(assignment)
    if not spec:return
    original=fresh.harness
    def harness(variant):
        h,folder,selected=original(variant)
        calls=[]
        h.candidate_search_calls=calls
        paid_geometry=None
        stage_context={};stage_enabled=mode!='LENGTH' and (spec.get('stage_trace',False) or spec.get('stage_guard',False))
        def support_price(point):
            policy=stage_context['policy'];road=stage_context['road']
            if road['core'].covers(point):return 6000.
            roofs=list(policy['buildings'].values());ds=sorted((point.distance(g),i) for i,g in enumerate(roofs))
            if ds[0][0]>1.5 or len(ds)>1 and ds[1][0]-ds[0][0]<=.1:return 6000.
            return 150. if roofs[ds[0][1]].covers(point) else 100.
        def build(public,root,options,**kw):
            nonlocal paid_geometry
            started=time.perf_counter()
            if spec['tree_strategy']=='COST_INCREMENTAL' and mode!='LENGTH':
                from shapely.geometry import shape
                from shapely.ops import unary_union
                import networkx as nx
                if paid_geometry is None:
                    contacts=read(folder/'graph/site-contacts.json');junction=contacts['transport_junction']['node'];edges=set()
                    for site in contacts['sites'].values():
                        path=nx.shortest_path(public,site,junction,weight='length_m')
                        edges.update(tuple(sorted((a,b))) for a,b in zip(path,path[1:]))
                    paid_geometry=unary_union([shape(public[a][b]['geometry']) for a,b in edges])
                tree=build_incremental_shared_tree(public,root,options,paid_public_geometry=paid_geometry)
                if stage_enabled:
                    policy=h.admit_surfaces(read(folder/'inputs/design-surfaces.json'))
                    record=read(folder/'inputs/design-surfaces.json');policy['_individual_research_interiors']=unary_union([g.buffer(-.002) for g in policy['buildings'].values()]);policy['_native_unknown_union']=unary_union(policy['other_buildings']);policy['_source_roof_interiors']=unary_union([shape(f['geometry']).buffer(-.002) for f in record['layers'].get('shared_boundary_source_roofs',[])])
                    stage_context.update(root=root,paid=paid_geometry,index=0,planar_count=0,policy=policy,road=h.road_policy(policy['roads'],verge_m=1.),rows=[])
                    stage_folder=folder/'physical-stages'/assignment/root.replace(':','_');stage_context['folder']=stage_folder
                    dump(stage_folder/'00-initial-tree.json',h.serial(tree))
                    dump(stage_folder/'initial-metrics.json',shared_physical_stage_metrics(tree,paid_geometry=paid_geometry,support_cost=support_price))
                else:paid_geometry=unary_union([paid_geometry,*[shape(d['geometry']) for a,b,d in tree.edges(data=True) if not d.get('private_building')]])
            else:tree=build_candidate_tree(public,root,options,strategy=spec['tree_strategy'],mode=mode)
            calls.append(dict(call='build_candidate_tree',strategy=spec['tree_strategy'],root=root,buildings=len(options),entry_options=sum(map(len,options.values())),elapsed_seconds=time.perf_counter()-started,geometry_metadata=dict(tree.graph)))
            return tree
        h.build_side_steiner=build
        native_refine=h.refine_junctions
        def refine(*args,**kw):
            seconds=spec.get('junction_seconds',8.)
            if not 0<seconds<=30:raise ValueError('JUNCTION_STAGE_BUDGET')
            kw['seconds']=seconds
            started=time.perf_counter();tree,audit=native_refine(*args,**kw)
            calls.append(dict(call='refine_junctions',budget_seconds=seconds,elapsed_seconds=time.perf_counter()-started,audit=audit))
            return tree,audit
        h.refine_junctions=refine
        native_regularize=h.regularize_tree
        def regularize(tree,*args,**kw):
            if not stage_context or not spec.get('direct_public_chains',True):return native_regularize(tree,*args,**kw)
            def guard(before,candidate):return guard_shared_physical_stage(before,candidate,paid_geometry=stage_context['paid'],support_cost=support_price)
            direct,trace=straighten_public_tree_chains(tree,public_validator=lambda line:public_line_is_admitted(line,stage_context['policy'],stage_context['road']),candidate_guard=guard)
            candidate,audit=native_regularize(direct,*args,**kw);selected=candidate;decision=None
            if spec.get('stage_guard',False):selected,decision=guard(direct,candidate)
            calls.append(dict(call='direct_public_chain_candidates',trace=trace,native_vs_direct_guard=decision,private_hosts_or_source_points_moved=False))
            return selected,audit
        h.regularize_tree=regularize
        if stage_enabled:
            from copy import deepcopy
            def wrap_physical_stage(name,native):
                def stage(*args,**kw):
                    nonlocal paid_geometry
                    from shapely.geometry import shape
                    from shapely.ops import unary_union
                    before=deepcopy(args[0]);started=time.perf_counter();candidate,audit=native(*args,**kw)
                    selected,decision=guard_shared_physical_stage(before,candidate,paid_geometry=stage_context['paid'],support_cost=support_price)
                    enabled=spec.get('stage_guard',False) and name!='planarize_public_tree'
                    if not enabled:selected=candidate
                    stage_context['index']+=1;number=stage_context['index'];stem=f'{number:02d}-{name}'
                    row=dict(stage=name,guard_enabled=enabled,selected_candidate=(not enabled or decision['accepted']),**decision,elapsed_seconds=time.perf_counter()-started)
                    stage_context['rows'].append(row);dest=stage_context['folder']
                    dump(dest/(stem+'-candidate.json'),h.serial(candidate));dump(dest/(stem+'-selected.json'),h.serial(selected));dump(dest/'stage-ledger.json',stage_context['rows'])
                    if name=='planarize_public_tree':
                        stage_context['planar_count']+=1
                        if stage_context['planar_count']==2:
                            paid_geometry=unary_union([stage_context['paid'],*[shape(d['geometry']) for a,b,d in selected.edges(data=True) if not d.get('private_building')]])
                    return selected,audit
                return stage
            for name in ('regularize_tree','planarize_public_tree','demand_feedback_tree','refine_junctions'):
                setattr(h,name,wrap_physical_stage(name,getattr(h,name)))
        native_partition=h.partition_optical_tree
        h.bounded_partition_plans={}
        def partition(*args,**kw):
            profile=read(folder/'inputs/source-profile.json')
            kw['group_counts']=feasible_feeder_counts(kw['group_counts'],outlet_limit=profile.get('pm_distribution_outlet_limit',5))
            plans=native_partition(*args,**kw)
            h.bounded_partition_plans.setdefault(args[1],[]).extend(plans)
            return plans
        h.partition_optical_tree=partition
        return h,folder,selected
    fresh.harness=harness;fresh.e.harness=harness


def repartition_candidate(fresh,r,mode,assignment):
    """Reuse exact screened geometry and search only capacity-feasible feeders."""
    import math
    out=r['output_directory'];spec=r['candidate_specs'][assignment]
    path=out/requested_variant(r)/'prepared/assignments.json';assignments=read(path)
    if assignment not in assignments:dump(path,expand_candidate_assignments(assignments,{assignment:spec}))
    h,folder,_=fresh.harness(requested_variant(r));source=folder/'screens-v2'/(spec['source_screen']+'-'+mode)
    dest=folder/'screens-v2'/(assignment+'-'+mode);dest.mkdir(parents=True,exist_ok=False)
    districts=read(source/'districts.json');output=[]
    for district in districts:
        tree=h.load(Path(district['tree']));root=district['root'];owned=district['buildings']
        targets={b['entry_node']:dict(units=b['units'],ports=b['ports']) for b in owned.values()}
        minimum=math.ceil(sum(t['ports'] for t in targets.values())/288);plans=[]
        orders=h.partition_orders(tree,root,targets)
        for index in sorted({0,min(2,len(orders)-1),len(orders)-1}):
            plans+=h.partition_optical_tree(tree,root,targets,mode=mode,group_counts=tuple(range(minimum,min(6,minimum+2)+1)),group_seconds=.008,order=orders[index])
        if not plans:raise ValueError('NO_CAPACITY_FEASIBLE_PARTITION')
        best=min(plans,key=lambda p:p['score']);refined=h.refine_feeder_partition(tree,root,targets,best['groups'],mode=mode,seconds=8.,max_evaluations=160,proposals_per_pass=48,archive_size=3,group_seconds=.01)
        # Preserve every distinct bounded initial/archived partition. Full quote
        # replay, not the incomparable proxy score, decides between them.
        choices=[];seen=set()
        for plan in [best,*refined['archive'],*plans]:
            signature=partition_signature(plan)
            if signature in seen:continue
            seen.add(signature);choices.append(plan)
        prefix=dest/district['pm'];treefile=prefix.with_name(prefix.name+'-tree.json');planfile=prefix.with_name(prefix.name+'-plans.json')
        shutil.copy2(Path(district['tree']),treefile);dump(planfile,choices)
        audit=read(source/(district['pm']+'-audit.json'));audit.update(repartition_only=True,source_tree_sha256=sha(treefile),root_incoming_port_reserved=True,refinement_trace=refined['trace'],retained_distinct_plans=len(choices))
        dump(dest/(district['pm']+'-audit.json'),audit)
        output.append(dict(district,tree=str(treefile),alternatives=str(planfile)))
    dump(dest/'districts.json',output)
    dump(dest/'candidate-search.json',dict(assignment=assignment,mode=mode,spec=spec,source_screen=str(source),physical_geometry_recomputed=False,full_objective_required_before_selection=True))


def replay_archive(fresh,r,mode,assignment):
    """Quote bounded diverse archives; require a separate current well review."""
    out=r['output_directory'];variant=requested_variant(r);h,folder,_=fresh.harness(variant)
    districts=read(folder/'screens-v2'/(assignment+'-'+mode)/'districts.json')
    plans={d['pm']:read(Path(d['alternatives'])) for d in districts}
    vectors=archive_choice_vectors(plans,limit=r.get('archive_replay_limit',3));ledger=[]
    native_read=h.read
    from audit_constraints import audit
    for index,vector in enumerate(vectors):
        def reading(path):
            for district in districts:
                if Path(path)==Path(district['alternatives']):
                    chosen=plans[district['pm']][vector[district['pm']]]
                    return [chosen]*(index+1)
            return native_read(path)
        h.read=reading
        dest=folder/'replays-v2'/(assignment+'-'+mode+'-'+str(index))
        try:
            h.replay(assignment,mode,index);fresh.e.audit_replay(variant,mode,str(index),assignment)
            q=read(dest/'verification.json');a=read(dest/'accounting.json');proof=audit(dest)
            failed={k:v for k,v in proof['categories'].items() if k!='8' and v not in ('PASS','PASS_WITH_DISCLOSED_GAPS')}
            if failed:raise ValueError('ARCHIVE_HARD_CONSTRAINT:'+str(failed))
            row=dict(candidate=dest.name,mode=mode,folder=str(dest.relative_to(out)),choice_vector=vector,status='QUOTE_HARD_CONSTRAINT_PASS',**a,length_objective_m=q['cable_m']+q['civil_unique_m'])
        except Exception as exc:row=dict(candidate=dest.name,mode=mode,choice_vector=vector,status='REJECTED',reason=str(exc))
        ledger.append(row);dump(folder/'screens-v2'/(assignment+'-'+mode)/'archive-replay-ledger.json',ledger)
        print(json.dumps(dict(phase='ARCHIVE_FULL_QUOTE',**row),ensure_ascii=False),flush=True)
    h.read=native_read
    viable=[row for row in ledger if row['status']=='QUOTE_HARD_CONSTRAINT_PASS']
    if not viable:raise ValueError('NO_FEASIBLE_ARCHIVE_QUOTES')
    key=(lambda x:(x['total_mad'],x['length_objective_m'],x['candidate'])) if mode=='COST' else (lambda x:(x['length_objective_m'],x['cable_field_m'],x['candidate']))
    selected=min(viable,key=key)
    selected=dict(selected,well_review_pending=True,eligible_for_delivery=False)
    dump(folder/'screens-v2'/(assignment+'-'+mode)/'archive-selected.json',selected)
    return selected


def review_archive(fresh,r,mode,assignment):
    folder=r['output_directory']/requested_variant(r)/'screens-v2'/(assignment+'-'+mode)
    selected=read(folder/'archive-selected.json')
    fresh.finish_review(requested_variant(r),mode,selected['candidate'].rsplit('-',1)[1],assignment)
    selected.update(well_review_pending=False,eligible_for_delivery=True)
    dump(folder/'archive-selected.json',selected)
    return selected



def preflight(r):
    """Expose fixed-terminal conflicts without relaxing the surface contract."""
    from shapely.geometry import shape, mapping, LineString
    from shapely.ops import unary_union, nearest_points, transform
    from pyproj import Transformer
    out=r['output_directory'];surfaces=read(out/'inputs/design-surfaces.json');buildings=read(out/'inputs/buildings.json')
    roofs={f['properties']['CODE']:shape(f['geometry']) for f in surfaces['layers']['buildings']}
    public=unary_union([shape(f['geometry']) for f in surfaces['layers']['routing_surface_candidates']])
    obstacles=[(f['properties']['CODE'],shape(f['geometry'])) for f in surfaces['layers']['obstacles_static']]
    exceptions=surfaces.get('routing_policy',{}).get('fixed_entry_endpoint_exceptions',[]);rows=[];blocking=[]
    for code,b in buildings.items():
        target=shape(b['slots'][0]['geometry']);near=nearest_points(target,public)[1];line=LineString([near,target]);conflicts=[]
        for foreign,g in roofs.items():
            if foreign==code or not g.contains(target):continue
            depth=target.distance(g.boundary)
            exempt=any(x.get('authorization')=='USER_CONFIRMED' and x.get('owner')==code and x.get('foreign_building')==foreign and target.distance(shape(x['target']))<.001 and depth<=x['max_depth_m'] for x in exceptions)
            item=dict(foreign_building=foreign,depth_m=depth,point_specific_exception=exempt);conflicts.append(item)
            if not exempt and depth>.003:blocking.append(dict(building=code,reason='FIXED_FIRST_PBO_INSIDE_FOREIGN_OWNERSHIP_ENVELOPE',**item,target=mapping(target)))
        static=[key for key,g in obstacles if g.contains(target)]
        if static:blocking.append(dict(building=code,reason='FIXED_FIRST_PBO_INSIDE_STATIC_EXCLUSION',exclusions=static,target=mapping(target)))
        gap=line.difference(public.union(roofs[code]))
        rows.append(dict(building=code,target=mapping(target),target_in_own=roofs[code].covers(target),foreign_conflicts=conflicts,static_exclusions=static,nearest_public_distance_m=near.distance(target),nearest_straight_lead=mapping(line),unannotated_lead_m=gap.length,unannotated_geometry=mapping(gap),width_m=None,route_admitted=False))
    source=read(out/'inputs/original-records.json');tf=Transformer.from_crs(source['crs'],surfaces['crs'],always_xy=True).transform;sites=[]
    for site in source['layers']['SITE']:
        point=transform(tf,shape(site['geometry']));near=nearest_points(point,public)[1];owned=[code for code,g in roofs.items() if g.buffer(.002).covers(point)]
        item=dict(site=site['CODE'],type=site['TYPE'],point=mapping(point),distance_to_public_m=point.distance(public),owned_envelopes=owned,nearest_unadmitted_leg=mapping(LineString([point,near])),width_m=None)
        sites.append(item)
        if item['distance_to_public_m']>.003 and not owned:blocking.append(dict(reason='FIXED_SITE_OUTSIDE_ADMITTED_SURFACE_WITHOUT_OWNED_ENVELOPE',**item))
    result=dict(status='BLOCKED' if blocking else 'TERMINAL_PREFLIGHT_NO_CONTAINMENT_BLOCKERS',blocking=blocking,site_reviews=sites,terminal_reviews=rows,unannotated_short_line_count=sum(x['unannotated_lead_m']>.01 for x in rows),unannotated_widths_verified=False,nearest_line_is_not_an_admitted_route=True,fixed_assets_moved=False,official_acceptance=False)
    dump(out/'terminal-preflight.json',result)
    print(json.dumps(dict(status=result['status'],blocking=blocking,unannotated_short_line_count=result['unannotated_short_line_count']),ensure_ascii=False),flush=True)
    return result

def worker(phase,r,args):
    out=r['output_directory'];snapshot=out/'snapshot';variant=requested_variant(r)
    os.environ.update(FIBERWEAVE_PROJECT_ROOT=str(out.parent),FIBERWEAVE_SOLVER_INPUTS=str(out/'inputs'),FIBERWEAVE_SOLVER_OUTPUT=str(out),FIBERWEAVE_SOLVER_ENGINE=str(r['engine_root']),FIBERWEAVE_SOLVER_TEMPLATES=str(snapshot/'templates'),FIBERWEAVE_SOLVER_CONTRACT=str(r['contract_path']))
    os.environ['FIBERWEAVE_SHARED_ENTRY_LIMIT']=str(request_entry_limit(r,out))
    sys.path[:0]=[str(snapshot),str(r['engine_root'])]
    from manual_graph_constraints import install_manual_hooks
    from cad2gis.design import reviewed_surface_routing as reviewed
    manual_record=read(out/'inputs/design-surfaces.json')
    validate_frozen_shared_entry_option(r,manual_record,project_id='Plan')
    install_manual_hooks(reviewed,manual_record)
    spec=importlib.util.spec_from_file_location('fresh_multisource_plan',snapshot/'fresh_solve.py');fresh=importlib.util.module_from_spec(spec);spec.loader.exec_module(fresh)
    fresh.merge_explicit_corridors=merge_explicit_corridors
    install_bounded_well_review(r)
    install_service_scope_compatibility(fresh)
    install_owned_portal_routing(fresh,r)
    install_manual_plan_runtime(fresh,manual_record,out)
    install_candidate_search(fresh,r,args[1] if len(args)>1 else 'GROUP0',args[0] if args else None)
    if phase in {'prepare','screen','replay','deliver'}:
        if preflight(r)['blocking']:raise ValueError('RESEARCH_TERMINAL_GEOMETRY_BLOCKED')
    if phase=='preflight':
        result=preflight(r)
        if result['blocking']:raise ValueError('RESEARCH_TERMINAL_GEOMETRY_BLOCKED')
    elif phase=='graph':
        fresh.graph()
        if r.get('source_portal_bugfix'):
            path=out/'entry-options.json';options=read(path)
            options=merge_portal_entry_options(options,read(out/'portal-entry-options.json'))
            dump(path,options);dump(out/'graph-01/entry-options.json',options)
    elif phase=='choose':choose_portfolio(fresh,out,r)
    elif phase=='prepare':
        prepare_source_portfolio(fresh,r,variant) if r.get('source_portal_bugfix') else fresh.prepare(variant)
        if r.get('source_portal_bugfix'):
            for option_path in (out/variant/'prepared/entry-options.json',out/variant/'graph/entry-options.json'):
                options=read(option_path)
                dump(option_path,filter_portfolio_entry_options(options,read(out/'selected-portfolios.json'),variant))
        if r.get('candidate_specs'):
            path=out/variant/'prepared/assignments.json'
            dump(path,expand_candidate_assignments(read(path),r['candidate_specs']))
    elif phase=='repartition':repartition_candidate(fresh,r,args[0],args[1])
    elif phase=='portfolio_review':review_archive(fresh,r,args[0],args[1] if len(args)>1 else 'GROUP0')
    elif phase=='portfolio':replay_archive(fresh,r,args[0],args[1] if len(args)>1 else 'GROUP0')
    elif phase=='trace':
        import inspect
        assignment=args[1];h,folder,_=fresh.harness(variant);source=inspect.getsource(h.screen);marker="        treefile=folder/(pm+'-tree.json')"
        if source.count(marker)!=1:raise ValueError('PHYSICAL_STAGE_TRACE_INTERFACE')
        source=source.split(marker)[0]+"        event(phase='PHYSICAL_STAGES_TRACED',pm=pm)\n"
        exec(compile(source,'<physical-stage-trace>','exec'),h.__dict__);h.screen(assignment,args[0])
    elif phase=='screen':
        assignment=args[1] if len(args)>1 else 'GROUP0'
        h,folder,_=fresh.harness(variant);h.screen(assignment,args[0])
        if hasattr(h,'candidate_search_calls'):
            for district in read(folder/'screens-v2'/(assignment+'-'+args[0])/'districts.json'):
                path=Path(district['alternatives']);plans=read(path);seen={partition_signature(plan) for plan in plans}
                for plan in h.bounded_partition_plans.get(district['root'],[]):
                    signature=partition_signature(plan)
                    if signature not in seen:plans.append(plan);seen.add(signature)
                dump(path,plans)
            dump(folder/'screens-v2'/(assignment+'-'+args[0])/'candidate-search.json',dict(assignment=assignment,mode=args[0],spec=r['candidate_specs'][assignment],calls=h.candidate_search_calls,physical_strategy_is_screening_proxy=True,full_objective_required_before_selection=True))
    elif phase=='replay':fresh.replay(variant,args[0],args[2] if len(args)>2 else '0',args[1] if len(args)>1 else 'GROUP0')
    elif phase=='review':fresh.finish_review(variant,args[0],args[2] if len(args)>2 else '0',args[1] if len(args)>1 else 'GROUP0')
    elif phase=='audit':
        from audit_constraints import audit
        for mode in ('COST','LENGTH'):
            print(json.dumps(audit(out/variant/'replays-v2'/('GROUP0-'+mode+'-0')),ensure_ascii=False),flush=True)
    elif phase=='deliver':
        from audit_constraints import require_eligible
        from constraint_gate import select_length
        from source_accounting import manual_statistics
        ledger=[]
        candidates=[dict(candidate=folder.name,folder=str(folder.relative_to(out))) for folder in out.glob('*/replays-v2/*') if (folder/'constraint-well-review.json').exists()]
        def current_candidate_evidence(row):
            manual_candidate_audit(out,out/row['folder'])
            return require_eligible(out/row['folder'])
        eligible,rejected=filter_candidate_evidence(candidates,current_candidate_evidence)
        dump(out/'delivery-rejected-candidates.json',rejected)
        for candidate,proof in eligible:
            folder=out/candidate['folder'];a=read(folder/'accounting.json');q=read(folder/'verification.json');p=read(folder/'design-records.json')
            ledger.append(dict(folder=str(folder.relative_to(out)),variant=folder.parents[1].name,candidate=folder.name,mode=p['goal_candidate']['mode_generated'],**a,length_objective_m=q['cable_m']+q['civil_unique_m'],gate_counts={g:proof['details']['geometry']['entrance']['counts'].get(g,0) for g in ('G1','G2','G3')}))
        if not {x['mode'] for x in ledger}>={'COST','LENGTH'}:raise ValueError('BOTH_CURRENT_FEASIBLE_MODES_REQUIRED')
        selected={'COST':min((x for x in ledger if x['mode']=='COST'),key=lambda x:(x['total_mad'],x['length_objective_m'],x['candidate'])),'LENGTH':select_length(ledger)}
        if (out/'controlled-experiment.json').exists():
            incumbent=read(out/'controlled-experiment.json')['incumbent_candidates']
            selected={mode:select_nonregressing(ledger,next((row for row in ledger if row['folder']==incumbent[mode]['folder']),selected[mode]),mode) for mode in ('COST','LENGTH')}
        for mode,row in selected.items():
            dest=out/'delivery'/mode;dest.mkdir(parents=True,exist_ok=True)
            for path in (out/row['folder']).glob('*.json'):shutil.copy2(path,dest/path.name)
            dump(dest/'delivery-summary.json',row)
            solver_proof(out,dest,mode,r)
        summary=dict(status='SOLVED_RESEARCH_PENDING_NATIVE_EXPORT',selected=selected,valid_candidates=ledger,manual=manual_statistics(read(out/'inputs/original-records.json')),contingency_fraction=0,vat_added=False,price_used_for_length_selection=False,global_optimum_claimed=False,official_acceptance=False,current_surface_sha256=sha(out/'inputs/design-surfaces.json'))
        if (out/'controlled-experiment.json').exists():summary.update(experiment_kind=read(out/'controlled-experiment.json')['experiment_kind'],controlled_graph_changed_for_portal_bugfix=read(out/'controlled-experiment.json').get('controlled_graph_changed_for_portal_bugfix',False),incumbent_preserved=True,controlled_manifest='controlled-experiment.json')
        dump(out/'research-solve-result.json',summary);print(json.dumps(summary,ensure_ascii=False),flush=True)
    else:raise ValueError('UNKNOWN_PHASE:'+phase)

def run(phase,request,args):
    r=config(request);out=r['output_directory'];out.mkdir(parents=True,exist_ok=True)
    label='-'.join([phase,*args]);logs=out/'logs';logs.mkdir(exist_ok=True)
    log=logs/(label+'-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'.log')
    runner_digest=sha(Path(__file__))
    start=time.perf_counter();utc=datetime.now(timezone.utc).isoformat();limit=r.get('timeouts',{}).get(phase,{'controlled_init':100,'portal_init':100,'portfolio':240,'portfolio_review':240,'repartition':240,'init':60,'graph':300,'choose':100,'prepare':100,'screen':200,'replay':280,'review':240,'audit':100}.get(phase,100))
    with log.open('w',encoding='utf8') as f:
        child=subprocess.Popen([sys.executable,'-u',str(Path(__file__).resolve()),'_worker',phase,str(Path(request).resolve()),*args],stdout=f,stderr=subprocess.STDOUT,start_new_session=os.name!='nt')
        try:code=child.wait(timeout=limit);status='PASS' if code==0 else 'FAILED'
        except subprocess.TimeoutExpired:stop_process_tree(child);code=-1;status='TIMEOUT'
    result=dict(phase=phase,arguments=args,status=status,started_utc=utc,finished_utc=datetime.now(timezone.utc).isoformat(),perf_seconds=time.perf_counter()-start,timeout_seconds=limit,exit_code=code,log=str(log.relative_to(out)),runner_sha256=runner_digest)
    dump(log.with_suffix('.json'),result);compile_timings(out);print(json.dumps(result,ensure_ascii=False),flush=True)
    print('\n'.join(log.read_text('utf8').splitlines()[-12:]),flush=True)
    return 0 if code==0 else 1

def compile_timings(out):
    out=Path(out);rows=[]
    for path in (out/'logs').glob('*.json'):
        row=read(path)
        if 'perf_seconds' in row:rows.append(dict(row,elapsed_seconds=row['perf_seconds'],clock='time.perf_counter'))
    rows.sort(key=lambda row:row['started_utc'])
    temporary=out/('stage-timings.'+uuid.uuid4().hex+'.tmp');dump(temporary,rows);os.replace(temporary,out/'stage-timings.json')
    temporary=out/('stage-timings.'+uuid.uuid4().hex+'.csv.tmp')
    with temporary.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=('phase','arguments','status','started_utc','finished_utc','elapsed_seconds','timeout_seconds','exit_code','log'),extrasaction='ignore');writer.writeheader();writer.writerows(rows)
    os.replace(temporary,out/'stage-timings.csv')
    return rows

def parse_cli(arguments):
    if len(arguments)<2:raise ValueError('USAGE: phase request.json [COST|LENGTH] [GROUPn] [choice]')
    phase,request,*args=arguments
    if phase not in {'controlled_init','portal_init','portfolio','portfolio_review','repartition','init','preflight','graph','choose','prepare','screen','trace','replay','review','audit','deliver'}:raise ValueError('UNKNOWN_PHASE:'+phase)
    if phase in {'screen','trace','replay','review','portfolio','portfolio_review','repartition'}:
        if not args or args[0] not in {'COST','LENGTH'}:raise ValueError('COST_OR_LENGTH_MODE_REQUIRED')
    elif args:raise ValueError('UNEXPECTED_PHASE_ARGUMENTS:'+phase)
    return phase,request,args

if __name__=='__main__':
    a=sys.argv[1:]
    if a[0]=='_worker':
        phase=a[1];r=config(a[2]);initialize(r) if phase=='init' else controlled_initialize(r) if phase=='controlled_init' else portal_initialize(r) if phase=='portal_init' else worker(phase,r,a[3:])
    else:raise SystemExit(run(*parse_cli(a)))
