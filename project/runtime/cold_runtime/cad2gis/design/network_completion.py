"""Research completion on an immutable source network, not a cold redesign.

Only source-owned device/cable contacts create optical connectivity. New aerial
access is provisional: a point/line GIS alone cannot prove installation rights,
clearances, obstacles or pole loading. Baseline deployment/fibre fields survive.
"""
from copy import deepcopy
from collections import defaultdict
import math
import networkx as nx
from pyproj import CRS,Transformer
from shapely.geometry import shape,mapping,Point,LineString
from shapely.ops import transform,substring,unary_union
from cad2gis.scene.models import fingerprint
from .eight_layer_output import load_schema
from .existing_network_intake import assert_existing_assets_preserved


def _metric(baseline):
    crs=CRS.from_user_input(baseline['design_input']['crs'])
    if crs.is_geographic:
        p=shape(baseline['design_input']['known_sites'][0]['geometry'])
        metric=CRS.from_epsg((32600 if p.y>=0 else 32700)+int((p.x+180)//6)+1)
    else:
        if not crs.axis_info or any(abs(a.unit_conversion_factor-1)>1e-9 for a in crs.axis_info[:2]):
            raise ValueError('COMPLETION_METRE_CRS_REQUIRED')
        metric=crs
    forward=Transformer.from_crs(crs,metric,always_xy=True)
    reverse=Transformer.from_crs(metric,crs,always_xy=True)
    return metric.to_string(),lambda g:transform(forward.transform,g),lambda g:transform(reverse.transform,g)


def prepare_completion_demands(baseline,*,minimum_units):
    if type(minimum_units) is not int or minimum_units<1:raise ValueError('COMPLETION_RESEARCH_DEMAND_POLICY_REQUIRED')
    rows=deepcopy(baseline['design_input']['premises']);evidence=[]
    for row in rows:
        props=row['properties']
        def fill(field,value,rule,basis='USER_AUTHORIZED_RESEARCH_ASSUMPTION'):
            if props.get(field) not in (None,'','NA','NR'):return
            old=props.get(field);props[field]=value
            evidence.append(dict(id=row['id'],layer='IMB',field=field,old_value=old,value=value,rule_id=rule,basis=basis,review_status='PROPOSED_NOT_SURVEYED'))
        if not row.get('code'):
            fill('CODE','IMB-DES-'+row['id'].replace('-','')[:16].upper(),'GENERATED_DESIGN_CODE_BOUND_TO_EXISTING_UUID','GENERATED_DESIGN')
            row['code']=props['CODE']
        if row['units'] is None:
            fill('NB_LOC_TOT',minimum_units,'MINIMUM_SERVICE_DEMAND_SCENARIO_NOT_BUILDING_HOUSEHOLD_COUNT')
            row['units']=minimum_units
        fill('STATUT','EN PROJET','PLANNED_SERVICE_NOT_INSTALLED')
        if props.get('TYPE_CLIENT') in (None,'','NA','NR') and props.get('TYPE_BATIMENT')=='IMMEUBLE':
            fill('TYPE_CLIENT','RESIDENTIEL','RESEARCH_RESIDENTIAL_BUILDING_SERVICE')
        if props.get('NB_LOC_RES') in (None,'','NA','NR') and props.get('NB_LOC_PRO') in (None,'','NA','NR'):
            if props.get('TYPE_CLIENT')=='RESIDENTIEL':
                fill('NB_LOC_RES',row['units'],'SERVICE_DEMAND_SCENARIO_SPLIT');fill('NB_LOC_PRO',0,'SERVICE_DEMAND_SCENARIO_SPLIT')
            elif props.get('TYPE_CLIENT') in {'ADMINISTRATION','PROFESSIONNEL','ENTREPRISE','OPERATEUR'}:
                fill('NB_LOC_PRO',row['units'],'SERVICE_DEMAND_SCENARIO_SPLIT');fill('NB_LOC_RES',0,'SERVICE_DEMAND_SCENARIO_SPLIT')
        row['status']='READY_RESEARCH' if row.get('geometry') and row['units']>0 else row['status']
    return dict(premises=rows,field_evidence=evidence,source_baseline_unchanged=True,minimum_service_units=minimum_units,all_assumptions_remain_separate_from_source=True)


def build_existing_topology(baseline,*,contact_tolerance_m=.02):
    if not math.isfinite(contact_tolerance_m) or not 0<=contact_tolerance_m<=.05:raise ValueError('COMPLETION_CONTACT_TOLERANCE')
    metric,to_metric,to_source=_metric(baseline);assets=baseline['design_input']['network_assets']
    devices={a['properties']['CODE']:a for a in assets if a['object_type'] in {'SITE','BOITE'} and a['properties'].get('CODE') and a.get('geometry')}
    points={c:to_metric(shape(a['geometry'])) for c,a in devices.items()};roots={c for c,a in devices.items() if a['object_type']=='SITE'}
    cables={a['properties']['CODE']:a for a in assets if a['object_type']=='CABLE' and a['properties'].get('CODE') and a.get('geometry')}
    graph=nx.Graph();graph.add_nodes_from(devices);accepted=[];pending=[]
    for code,asset in cables.items():
        p=asset['properties'];line=to_metric(shape(asset['geometry']));origin=p.get('ORIGINE');end=p.get('EXTREMITE')
        if line.geom_type!='LineString' or origin not in devices or end not in devices:
            pending.append(dict(cable_code=code,reason='SOURCE_CABLE_GEOMETRY_OR_ENDPOINT_NOT_ADMITTED'));continue
        if Point(line.coords[-1]).distance(points[origin])<Point(line.coords[0]).distance(points[origin]):line=LineString(list(line.coords)[::-1])
        contacts=[(0.,origin),(line.length,end)]
        for device,a in devices.items():
            if device in {origin,end} or a['object_type']!='BOITE' or a['properties'].get('CABLE_AMONT')!=code:continue
            distance=points[device].distance(line)
            if distance<=contact_tolerance_m:
                contacts.append((line.project(points[device]),device));accepted.append(dict(device_code=device,cable_code=code,distance_m=distance,rule='OWNED_UPSTREAM_CABLE_EXACT_OR_CALIBRATED_CONTACT',source_asset_id=asset['id']))
            else:pending.append(dict(device_code=device,cable_code=code,distance_m=distance,reason='OWNED_CABLE_CONTACT_OUTSIDE_TOLERANCE'))
        contacts.sort()
        for (s,a),(t,b) in zip(contacts,contacts[1:]):
            piece=substring(line,s,t);length=piece.length
            if graph.has_edge(a,b):
                # Parallel source links are retained as evidence; use the shortest
                # representative for research routing without deleting any asset.
                if graph[a][b]['length_m']<=length:continue
            graph.add_edge(a,b,length_m=length,geometry=piece,cable_code=code,source_asset_id=asset['id'])
    device_roots={c:sorted(roots&nx.node_connected_component(graph,c)) for c in devices}
    return dict(graph=graph,points=points,devices=devices,cables=cables,device_roots=device_roots,accepted_owned_contacts=accepted,pending=pending,metric_crs=metric,to_metric=to_metric,to_source=to_source,source_assets_not_split_or_moved=True)


def _path_coordinates(topology,path):
    coords=[];graph=topology['graph'];points=topology['points']
    for a,b in zip(path,path[1:]):
        geo=graph[a][b]['geometry']
        if geo.geom_type!='LineString':continue
        segment=list(geo.coords)
        if Point(segment[-1]).distance(points[a])<Point(segment[0]).distance(points[a]):segment.reverse()
        for c in segment:
            if not coords or c!=coords[-1]:coords.append(c)
    return coords


def _physical_routing_topology(topology,baseline,contact_tolerance_m):
    """Physical support sharing is separate from optical device connectivity.

    Only existing devices/PTECH contacts join carrier lines. An arbitrary line
    crossing is never noded into an optical or physical junction.
    """
    result=dict(topology);graph=topology['graph'].copy();points=dict(topology['points'])
    assets=baseline['design_input']['network_assets'];to_metric=topology['to_metric']
    for asset in assets:
        if asset['object_type']=='PTECH' and asset.get('geometry'):
            points['PTECH:'+asset['id']]=to_metric(shape(asset['geometry']))
    contact_points=dict(points)
    graph.add_nodes_from(points)
    for asset in assets:
        if not asset.get('geometry') or not (asset['object_type']=='CABLE' or asset['object_type']=='INFRASTRUCTURE' and asset['properties'].get('TYPE')=='AERIEN'):continue
        line=to_metric(shape(asset['geometry']))
        if line.geom_type!='LineString':continue
        contacts=[(line.project(point),node) for node,point in contact_points.items() if point.distance(line)<=contact_tolerance_m]
        for index,pos in [(0,0.),(1,line.length)]:
            if not any(abs(s-pos)<=contact_tolerance_m for s,_ in contacts):
                key='PHYSICAL:'+asset['id']+':'+str(index);points[key]=line.interpolate(pos);graph.add_node(key);contacts.append((pos,key))
        contacts.sort()
        route_code=asset['properties'].get('CODE') or asset['id']
        if asset['object_type']=='INFRASTRUCTURE':route_code='INF:'+route_code
        for (s,a),(t,b) in zip(contacts,contacts[1:]):
            piece=substring(line,s,t)
            if graph.has_edge(a,b) and graph[a][b]['length_m']<=piece.length:continue
            graph.add_edge(a,b,length_m=piece.length,geometry=piece,cable_code=route_code,source_asset_id=asset['id'],physical_support_only=True)
    result.update(graph=graph,points=points)
    return result


def _access_options(topology,box,point,max_span):
    graph=topology['graph'];start=topology['points'][box];options=[]
    direct=LineString([start,point])
    if direct.length<=max_span:options.append(dict(route=direct,new_corridor=direct,source_cables=[],basis='PROVISIONAL_DIRECT_AERIAL_SPAN'))
    distances,paths=nx.single_source_dijkstra(graph,box,weight='length_m')
    candidates=[]
    for a,b,edge in graph.edges(data=True):
        if a not in distances or b not in distances or edge['geometry'].geom_type!='LineString':continue
        line=edge['geometry'];q=line.interpolate(line.project(point));span=q.distance(point)
        if span<=max_span:candidates.append((span,a,b,edge,q))
    candidates.sort(key=lambda r:(r[0],r[1],r[2]))
    for span,a,b,edge,q in candidates[:6]:
        line=edge['geometry'];pos=line.project(q)
        a_pos=line.project(topology['points'][a]);b_pos=line.project(topology['points'][b])
        via=min([a,b],key=lambda n:distances[n]+abs(pos-(a_pos if n==a else b_pos)))
        path=paths[via];coords=_path_coordinates(topology,path)
        part=substring(line,a_pos if via==a else b_pos,pos)
        tail=list(part.coords) if part.geom_type=='LineString' else [part.coords[0]]
        coords=[tuple(start.coords[0]),*coords,*tail,tuple(point.coords[0])]
        coords=[c for i,c in enumerate(coords) if i==0 or c!=coords[i-1]]
        if len(coords)<2:continue
        options.append(dict(route=LineString(coords),new_corridor=LineString([q,point]),source_cables=sorted({graph[x][y]['cable_code'] for x,y in zip(path,path[1:])}|{edge['cable_code']}),basis='PROVISIONAL_AERIAL_ACCESS_USING_PLANNED_SOURCE_CORRIDOR'))
    return options


def solve_completion(baseline,*,minimum_units,contact_tolerance_m=.02,max_aerial_span_m=80.,cable_weight=16.,new_corridor_weight=40.,allow_simulated_supports=False,new_pole_weight=500.):
    if max_aerial_span_m<=0 or cable_weight<=0 or new_corridor_weight<0 or not math.isfinite(new_pole_weight) or new_pole_weight<0:raise ValueError('COMPLETION_RESEARCH_PARAMETERS')
    before=fingerprint(baseline);demand=prepare_completion_demands(baseline,minimum_units=minimum_units);topology=build_existing_topology(baseline,contact_tolerance_m=contact_tolerance_m)
    physical=_physical_routing_topology(topology,baseline,contact_tolerance_m)
    services=[];options={};box_loads=defaultdict(int)
    for premise in demand['premises']:
        box=premise['properties'].get('BPE_CODE');row=dict(premise_id=premise['id'],premise_code=premise['code'],box_code=box,units=premise['units'],root_codes=topology['device_roots'].get(box,[]))
        if box not in topology['devices'] or not row['root_codes']:row['status']='SOURCE_SERVICE_OR_ROOT_UNRESOLVED'
        elif len(row['root_codes'])!=1:row['status']='AMBIGUOUS_SOURCE_ROOTS'
        elif not premise['geometry'] or premise['units'] is None:row['status']='DEMAND_OR_LOCATION_UNCONFIRMED'
        else:
            box_loads[box]+=premise['units'];point=topology['to_metric'](shape(premise['geometry']));distance=point.distance(topology['points'][box])
            if distance<=contact_tolerance_m:row['status']='COLOCATED_ENTRY_INDOOR_LENGTH_UNMEASURED'
            elif premise['properties'].get('RACCORDEMENT')!='AERIEN':row['status']='ACCESS_MODE_UNCONFIRMED'
            else:
                candidates=_access_options(physical,box,point,max_aerial_span_m)
                row['status']='PROVISIONAL_AERIAL_ACCESS_PLANNED' if candidates else 'NO_RESEARCH_SPAN_WITHIN_LIMIT'
                if not candidates and allow_simulated_supports:
                    # Explicit proposal, never an inferred surveyed pole. Keep
                    # the source FAT assignment and immutable optical root.
                    route=LineString([topology['points'][box],point])
                    segments=math.ceil(route.length/max_aerial_span_m)
                    supports=[route.interpolate(i/segments,normalized=True) for i in range(1,segments)]
                    candidates=[dict(route=route,new_corridor=route,source_cables=[],basis='SIMULATED_NEW_POLE_CHAIN_EXISTING_BOX_TO_PREMISE',support_points=supports,max_span_m=route.length/segments)]
                    row['status']='SIMULATED_AERIAL_SUPPORT_EXTENSION_PLANNED'
                if candidates:options[premise['id']]=candidates
        services.append(row)
    capacity_rows=[]
    for box,load in sorted(box_loads.items()):
        cap=topology['devices'][box]['properties'].get('CAPACITE');capacity_rows.append(dict(box_code=box,planned_service_units=load,source_capacity=cap,service_port_capacity_check='PASS_RESEARCH_INTERPRETATION' if cap is not None and load<=cap else 'OVER_CAPACITY' if cap is not None else 'CAPACITY_UNCONFIRMED',capacity_semantics='TERMINAL_OUTPUT_PORTS_RESEARCH_NOT_SOURCE_EQUIPMENT_AUDIT'))
    schema=load_schema();premise_index={p['id']:p for p in demand['premises']};service_index={s['premise_id']:s for s in services};schemes={}
    for mode in ['LENGTH','COST']:
        selected={};union=LineString();optical_m=0.;cables=[];carriers=[];poles=[];new_spans=[]
        for key in sorted(options):
            candidates=options[key]
            chosen=min(candidates,key=lambda c:(c['route'].length if mode=='LENGTH' else cable_weight*c['route'].length+new_corridor_weight*c['new_corridor'].difference(union).length+new_pole_weight*len(c.get('support_points',[])),c['route'].length,c['basis']))
            selected[key]=chosen;union=unary_union([union,chosen['new_corridor']]);optical_m+=chosen['route'].length
            premise=premise_index[key];service=service_index[key];box=service['box_code'];props=dict.fromkeys(schema['CABLE']);code='RAC-DES-'+key.replace('-','')[:16].upper();carrier_code='INF-DES-'+key.replace('-','')[:16].upper();capacity=max(1,premise['units'])
            props.update(CODE=code,NOM=code,ORIGINE=box,EXTREMITE=premise['code'],REF_PM=service['root_codes'][0],TYPE_CABLE='RACCORDEMENT',MODE_POSE='AERIEN',CAPACITE=capacity,NB_FIBRE_UTIL=0,NB_FIBRE_DISP=capacity,STATUT='EN PROJET',TYPE_PROP='CONSTRUCTION',LONGUEUR=chosen['route'].length,COMMENT='RESEARCH_DRAFT;AERIAL_SPAN_CLEARANCE_PERMIT_AND_POLE_LOADING_UNCONFIRMED')
            cable=dict(id='completion:cable:'+key,geometry=mapping(topology['to_source'](chosen['route'])),properties=props,premise_id=key,source_carrier_codes=chosen['source_cables'],planned_reserved_cores=premise['units'],route_basis=chosen['basis']);cables.append(cable)
            if chosen.get('support_points'):
                new_spans.append(chosen['max_span_m'])
                for index,point in enumerate(chosen['support_points'],1):
                    pp=dict.fromkeys(schema['PTECH']);pole_code='PTC-DES-'+key.replace('-','')[:12].upper()+'-'+str(index)
                    pp.update(CODE=pole_code,NOM=pole_code,TYPE='POTEAU',STATUT='EN PROJET',COMMENT='USER_AUTHORIZED_SIMULATED_SUPPORT;LOCATION_LOADING_HEIGHT_RIGHTS_NOT_SURVEYED')
                    poles.append(dict(id='completion:pole:'+key+':'+str(index),geometry=mapping(topology['to_source'](point)),properties=pp,premise_id=key,chain_order=index))
            if chosen['new_corridor'].length>contact_tolerance_m:
                ip=dict.fromkeys(schema['INFRASTRUCTURE']);ip.update(CODE=carrier_code,NOM=carrier_code,TYPE='AERIEN',TYPE_LOG='RACCORDEMENT',STATUT='EN PROJET',LONGUEUR=chosen['new_corridor'].length,COMMENT='NEW_ACCESS_SPAN_RESEARCH;NO_INSTALLED_RESOURCE_OR_POLE_LOAD_CLAIM')
                carriers.append(dict(id='completion:carrier:'+key,geometry=mapping(topology['to_source'](chosen['new_corridor'])),properties=ip,premise_id=key))
        schemes[mode]=dict(proposed_cables=cables,proposed_infrastructure=carriers,proposed_ptech=poles,support_checks=dict(simulated_poles=len(poles),max_new_span_m=max(new_spans,default=0.),span_limit_m=max_aerial_span_m,all_simulated_spans_within_limit=all(s<=max_aerial_span_m for s in new_spans),endpoint_mount_assumption='EXISTING_BOX_SUPPORT_AND_CUSTOMER_FACADE_REQUIRE_FIELD_REVIEW'),service_cable_m=optical_m,new_access_corridor_m=union.length,weighted_objective=cable_weight*optical_m+new_corridor_weight*union.length+new_pole_weight*len(poles),objective_units='NORMALIZED_RESEARCH_OBJECTIVE_NOT_LOCAL_PROCUREMENT_COST',new_cables=len(cables),new_spans=len(carriers),selection='SHORTEST_FROM_DECLARED_CANDIDATES' if mode=='LENGTH' else 'BOUNDED_GREEDY_INCREMENTAL_UNION_COST',global_optimum_claimed=False)
    if schemes['COST']['weighted_objective']>schemes['LENGTH']['weighted_objective']+1e-8:
        schemes['COST']=deepcopy(schemes['LENGTH'])
        schemes['COST']['selection']='RETAIN_LENGTH_INCUMBENT_NO_WEIGHTED_OBJECTIVE_REGRESSION'
    # One declared research splitter input per served terminal. This is planned
    # reservation accounting, never a change to deployed NB_FIBRE_UTIL/DISP.
    feeder_loads=defaultdict(int)
    for box,units in box_loads.items():
        roots=topology['device_roots'][box]
        if len(roots)!=1:continue
        path=nx.shortest_path(topology['graph'],roots[0],box,weight='length_m')
        for cable in {topology['graph'][a][b]['cable_code'] for a,b in zip(path,path[1:])}:
            feeder_loads[cable]+=1
    feeders=[]
    for code,asset in topology['cables'].items():
        cap=asset['properties'].get('CAPACITE');reserved=feeder_loads[code]
        feeders.append(dict(cable_code=code,planned_splitter_input_cores=reserved,source_capacity=cap,capacity_check='PASS_RESEARCH_INTERPRETATION' if cap is not None and reserved<=cap else 'OVER_CAPACITY' if cap is not None else 'CAPACITY_UNCONFIRMED'))
    verification=assert_existing_assets_preserved(baseline,baseline['design_input']['network_assets']);assert fingerprint(baseline)==before
    return dict(version='EXISTING-NETWORK-COMPLETION-RESEARCH-1',mode='NETWORK_COMPLETION',metric_crs=topology['metric_crs'],source_pins=deepcopy(baseline['source_pins']),source_digest=fingerprint(baseline),research_policy=dict(allow_simulated_supports=allow_simulated_supports,new_pole_weight=new_pole_weight,minimum_unknown_service_units=minimum_units,max_new_aerial_span_m=max_aerial_span_m,cable_weight=cable_weight,new_corridor_weight=new_corridor_weight,span_limit_not_a_regulatory_standard=True,source_planned_corridor_cost_counted_in_fixed_baseline_not_claimed_free_installed=True),premises=demand['premises'],field_evidence=demand['field_evidence'],services=services,schemes=schemes,topology=dict(accepted_owned_contacts=topology['accepted_owned_contacts'],pending=topology['pending'],device_roots=topology['device_roots'],source_assets_not_split_or_moved=True),capacity=dict(terminals=capacity_rows,feeders=feeders,demand_is_research_scenario=bool(any(e['field']=='NB_LOC_TOT' for e in demand['field_evidence'])),splitter_policy='ONE_RESEARCH_SPLITTER_INPUT_PER_SERVED_TERMINAL',source_splitter_hardware_and_full_optical_budget_not_verified=True),verification=dict(**verification,existing_assets_unchanged=True),baseline_deployed_usage_changed=False,approval='PROVISIONAL_RESEARCH_REQUIRES_FIELD_ROUTE_AND_EQUIPMENT_REVIEW')
