"""Bounded fresh NRO-to-PM optical stars on an existing admitted public graph.

This module proposes geometry, never source capacity, equipment, catalogue
models or a formal quote. Shared construction is physical linework; each
optical connection still starts at its explicitly assigned fixed NRO.
"""
from collections import OrderedDict,Counter,defaultdict
from copy import deepcopy
import hashlib
import importlib
import itertools
import json
import math
from pathlib import Path
import time

import networkx as nx
import numpy as np
from pyproj import CRS,Transformer
from shapely.geometry import Point,LineString,mapping,shape
from shapely.ops import transform,unary_union
from shapely.prepared import prep

IDENTITY_M=1e-7
_CONTEXTS=OrderedDict()


def _fail(code,detail=''):raise ValueError('UPSTREAM_'+code+(':'+str(detail)if detail else''))


def _hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8')).hexdigest()


def _props(row):return row.get('properties',row)


def _lines(geometry):
    if geometry.geom_type=='LineString':return [geometry]if geometry.length else[]
    return [line for child in getattr(geometry,'geoms',[])for line in _lines(child)]


def _metric(value):
    crs=CRS.from_user_input(value)
    if not crs.is_projected or len(crs.axis_info)<2 or any(abs(a.unit_conversion_factor-1)>1e-12 for a in crs.axis_info[:2]):_fail('PROJECTED_METRES_REQUIRED')
    return crs.to_string()


def _sites(package,project,request,pm_to_nro=None):
    metric=_metric(project.get('metric_crs',request.get('metric_crs')))
    tf=Transformer.from_crs(package['crs'],metric,always_xy=True).transform
    sites={}
    for row in package['layers']['SITE']:
        p=_props(row);code=p.get('CODE')
        if not isinstance(code,str)or not code or code in sites:_fail('DUPLICATE_SITE')
        point=transform(tf,shape(row['geometry']))
        if point.geom_type!='Point'or point.is_empty or not point.is_valid or not all(math.isfinite(v)for v in point.coords[0]):_fail('FIXED_SITE_GEOMETRY',code)
        sites[code]=dict(point=point,properties=p)
    nros={c:r for c,r in sites.items()if r['properties'].get('TYPE')=='NRO'}
    pms={c:r for c,r in sites.items()if r['properties'].get('TYPE')=='PM'}
    if not nros or not pms:_fail('FIXED_NRO_AND_PM_REQUIRED')
    assignment=pm_to_nro
    if assignment is None:assignment=request.get('pm_nro_assignments',project.get('settings',{}).get('pm_nro_assignments'))
    if assignment is None:assignment=request.get('upstream_pm_to_nro',project.get('settings',{}).get('upstream_pm_to_nro'))
    if assignment is None:
        if len(nros)==1:assignment={pm:next(iter(nros))for pm in pms}
        else:
            assignment={pm:r['properties'].get('REF_NRO')for pm,r in pms.items()}
            if any(code not in nros for code in assignment.values()):_fail('EXPLICIT_PM_NRO_ASSIGNMENT_REQUIRED')
    if not isinstance(assignment,dict)or set(assignment)!=set(pms)or any(value not in nros for value in assignment.values()):_fail('EXPLICIT_PM_NRO_ASSIGNMENT_REQUIRED')
    return metric,nros,pms,dict(assignment)


def _context(request,public_graph,record,policy,road):
    if all(value is not None for value in (public_graph,record,policy,road)):
        return public_graph,record,dict(policy),road
    import eja_solver as solver
    solver.verify_pins(request)
    path=Path(request['output_directory'])/'graph/public-graph.json'
    # Pinned inputs are checked each call. The immutable graph is only parsed
    # once per file version; current external portal evidence is checked below.
    key=(str(path.resolve()),path.stat().st_mtime_ns,path.stat().st_size,_hash(solver.input_pins(request)))
    if key not in _CONTEXTS:
        _,_,_,current_record,current_policy,current_road=solver.context(request)
        _CONTEXTS[key]=(solver.load_graph(path),current_record,current_policy,current_road)
        if len(_CONTEXTS)>2:_CONTEXTS.popitem(last=False)
    graph,current_record,current_policy,current_road=_CONTEXTS[key]
    local=dict(current_policy)
    if local.get('_project_portal_gates'):
        from generic_portal_routing import restore_project_portals
        local=restore_project_portals(local,current_record,local['_project_portal_gates'],
            groups=request.get('generic_portal_groups',request.get('generic_group_entry_groups',[])))
    return public_graph if public_graph is not None else graph,record if record is not None else current_record,policy if policy is not None else local,road if road is not None else current_road


def load_upstream_context(request):
    """Return cached immutable graph and freshly revalidated portal policy.

    Worker callers can pass this tuple to generation and final physical audit,
    avoiding a second independent ``eja_solver.context`` parse per combination.
    """
    return _context(request,None,None,None,None)


def _guard(record,policy,road,courtyard_contracts=()):
    from manual_graph_constraints import constraints_from_record,manual_allowed
    from generic_portal_routing import core_line_allowed
    from shared_entry_policy import public_policy_allowed
    from courtyard_entry_routing import line_allowed
    constraints=constraints_from_record(record)
    reviewed=importlib.import_module('cad2gis.design.reviewed_surface_routing')
    base=policy.get('_portal_base_public',policy['public_allowed'])
    gates=[g for g in policy.get('_project_portal_gates',[])if g.get('registry_eligible')and g.get('graph_usable')]
    interiors=unary_union([*policy.get('buildings',{}).values(),*policy.get('other_buildings',[])]).buffer(-IDENTITY_M,join_style=2)
    unknown=[]
    for key in ('unknown_ground','unconfirmed_ground'):
        rows=record.get('layers',{}).get(key,[]);rows=rows.get('features',[])if isinstance(rows,dict)else rows
        unknown.extend(shape(row['geometry'])for row in rows)
    uncertain=unary_union(unknown)
    def reason(line):
        if line.geom_type!='LineString'or line.is_empty or not line.is_valid or not line.is_simple or line.length<=0:return'GEOMETRY'
        if not manual_allowed(line,constraints):return'MANUAL_BLOCK'
        if not policy['scope'].covers(line):return'OUTSIDE_SCOPE'
        if not uncertain.is_empty and line.intersection(uncertain).length>0:return'UNKNOWN_GROUND'
        if not interiors.is_empty and line.intersection(interiors).length>0:return'BUILDING_INTERIOR'
        if not core_line_allowed(line,base,gates,ordinary_numeric_epsilon_m=0.):return'OUTSIDE_ADMITTED_PUBLIC_GROUND'
        if not public_policy_allowed(line,policy):return'SHARED_BOUNDARY_DISABLED'
        if not reviewed.road_route_allowed(line,road):return'ROAD_CONSTRAINT'
        if any(not line_allowed(line,contract)for contract in courtyard_contracts):return'COURTYARD_CONSTRAINT'
        return None
    return reason,constraints


def _downstream(package,metric,rows=None):
    tf=Transformer.from_crs(package['crs'],metric,always_xy=True).transform
    excluded=(package.get('source_upstream_context')or{}).get('excluded_design_codes',{}).get('INFRASTRUCTURE',[])
    planned={code for group in package.get('planned_upstream_contract',{}).get('parallel_groups',{}).values()for code in group['cable_codes']}
    transport={_props(row)['CODE']for row in package['layers'].get('CABLE',[])if _props(row).get('TYPE_CABLE')=='TRANSPORT'and _props(row)['CODE']not in planned}
    paths=package.get('association_expectations',{}).get('cable_paths',{})
    only_transport={carrier for code in transport for carrier in paths.get(code,[])}
    active={carrier for code,values in paths.items()if code not in transport for carrier in values}
    result={}
    for row in package['layers'].get('INFRASTRUCTURE',[])if rows is None else rows:
        p=_props(row);code=p.get('CODE')
        if p.get('TYPE')!='SOUTERRAIN'or code in excluded or code in only_transport-active:continue
        line=transform(tf,shape(row['geometry']))
        if line.geom_type=='LineString'and line.is_valid and not line.is_empty:result[code]=line
    return result


def audit_upstream_candidate(candidate,package,project,request,*,record,policy,road,downstream_infrastructure=None,
        courtyard_contracts=(),pm_to_nro=None):
    """Recheck the actual proposed lines and the combined downstream entry use."""
    metric,nros,pms,assignment=_sites(package,project,request,pm_to_nro)
    if CRS.from_user_input(record['crs'])!=CRS.from_user_input(metric)or CRS.from_user_input(policy['crs'])!=CRS.from_user_input(metric):_fail('CONTEXT_METRIC_CHANGED')
    paths=candidate.get('pm_paths',{})
    if set(paths)!=set(pms):_fail('COMPLETE_PM_COVERAGE')
    reason,_=_guard(record,dict(policy),road,courtyard_contracts);lines=[]
    for pm,path in paths.items():
        if path.get('nro_code')!=assignment[pm]or path.get('pm_code',pm)!=pm:_fail('EXPLICIT_PM_NRO_ASSIGNMENT_CHANGED',pm)
        line=shape(path['geometry']);source=nros[assignment[pm]]['point'];target=pms[pm]['point']
        if line.geom_type!='LineString'or line.is_empty or Point(line.coords[0]).distance(source)>IDENTITY_M or Point(line.coords[-1]).distance(target)>IDENTITY_M:_fail('FIXED_ENDPOINT_CHANGED',pm)
        for other,site in pms.items():
            if other!=pm and line.distance(site['point'])<=IDENTITY_M and IDENTITY_M<line.project(site['point'])<line.length-IDENTITY_M:_fail('PM_TRANSIT',pm+':'+other)
        failure=reason(line)
        if failure:_fail(failure,pm)
        lines.append(line)
    segments=candidate.get('physical_segments',[])
    if segments:
        if len({segment['id']for segment in segments})!=len(segments):_fail('PHYSICAL_EDGE_ID_DUPLICATE')
        index={s['id']:s for s in segments}
        for segment in segments:
            line=shape(segment['geometry']);failure=reason(line)
            if failure:_fail(failure,segment['id'])
            expected={pm for pm,path in paths.items()if line.difference(shape(path['geometry'])).length<=1e-9}
            if not expected or set(segment['owners'])!=expected:_fail('PHYSICAL_EDGE_OWNERSHIP',segment['id'])
        for pm,path in paths.items():
            ids=path.get('edge_ids',[])
            directions=path.get('edge_directions',[])
            if not ids or len(set(ids))!=len(ids)or any(key not in index for key in ids)or len(directions)!=len(ids)or any(value not in(-1,1)for value in directions):_fail('PHYSICAL_PATH_REFERENCE',pm)
            point=nros[assignment[pm]]['point']
            for key,direction in zip(ids,directions):
                coordinates=list(shape(index[key]['geometry']).coords)
                if direction<0:coordinates.reverse()
                if point.distance(Point(coordinates[0]))>IDENTITY_M:_fail('PHYSICAL_PATH_ORDER',pm)
                point=Point(coordinates[-1])
            if point.distance(pms[pm]['point'])>IDENTITY_M:_fail('PHYSICAL_PATH_ORDER',pm)
            union=unary_union([shape(index[key]['geometry'])for key in ids])
            if shape(path['geometry']).difference(union).length>1e-7 or union.difference(shape(path['geometry'])).length>1e-7:_fail('PHYSICAL_PATH_COVERAGE',pm)
    down=_downstream(package,metric,downstream_infrastructure)
    combined=[*down.values(),*lines]
    selected=nx.Graph()
    for i,line in enumerate(combined):selected.add_edge(2*i,2*i+1,geometry=mapping(line))
    local=dict(policy)
    if local.get('_project_portal_gates'):
        from generic_portal_routing import selected_portal_policy
        local=selected_portal_policy(local,local['_project_portal_gates'],tree=selected)
    groups=request.get('generic_group_entry_contracts')
    if groups is None:
        from generic_group_constraints import contract
        groups=contract(project.get('surfaces',{}).get('layers',{}).get('buildings',record['layers'].get('buildings',[])),project.get('groups',[]))
    from generic_group_constraints import audit as group_audit
    counted=group_audit(combined,groups)
    if counted['status']!='PASS':_fail('GROUP_ENTRY_LIMIT',str(counted))
    from manual_graph_constraints import require_manual_quota
    selected_gates=set(local.get('_selected_project_portal_ids',[]))
    gate_evidence=[dict(portal_group=g['group_id'],portal_id=g.get('physical_entry_id',g['id']),quota_role=g.get('quota_role'))
        for g in local.get('_project_portal_gates',[])if g['id']in selected_gates]
    manual=require_manual_quota(gate_evidence,maximum_per_group=min(2,request.get('maximum_shared_boundary_entries_per_group',2)))
    from courtyard_entry_routing import audit_entries
    court_audits=[audit_entries(combined,contract)for contract in courtyard_contracts]
    if any(value['status']!='PASS'for value in court_audits):_fail('COURTYARD_ENTRY_LIMIT')
    crossings=importlib.import_module('cad2gis.design.roadside_consolidation').audit_road_traversals(combined,road)
    if request.get('full_crossing_limit')is not None and crossings['full_crossings']>request['full_crossing_limit']:_fail('FULL_CROSSING_LIMIT')
    return dict(status='PASS',metric_crs=metric,complete_pm_coverage=True,optical_topology='EXPLICIT_NRO_TO_EACH_PM_STAR',
        pm_transit_used=False,source_fixed_points_moved=False,public_geometry_tolerance_m=0.,
        building_boundary_roundtrip_identity_m=IDENTITY_M,group_entries=counted,manual_quota=manual,
        selected_project_portal_ids=local.get('_selected_project_portal_ids',[]),courtyard_contracts_checked=len(court_audits),
        courtyard_audits=court_audits,road_crossings=crossings,downstream_public_infrastructure_in_combined_audit=len(down),
        original_upstream_used_as_permission=False,source_capacity_assumed=False)


def audit_upstream_physical_package(package,project,request,*,record,policy,road,courtyard_contracts=(),pm_to_nro=None):
    """Check actual formal cables/carriers after noding, never just route intent."""
    contract=package.get('planned_upstream_contract',{});groups=contract.get('parallel_groups')
    if not isinstance(groups,dict)or not groups:_fail('PLANNED_CONTRACT_REQUIRED')
    metric=_metric(project.get('metric_crs',request.get('metric_crs')))
    tf=Transformer.from_crs(package['crs'],metric,always_xy=True).transform
    indexes={layer:{_props(row)['CODE']:row for row in package['layers'][layer]}for layer in ('CABLE','INFRASTRUCTURE')}
    paths={};used=set()
    for group in groups.values():
        pm,nro=group['pm_code'],group['nro_code'];codes=group['cable_codes']
        if pm in paths or not codes or any(code not in indexes['CABLE']for code in codes):_fail('PLANNED_PM_COVERAGE')
        first=indexes['CABLE'][codes[0]]
        for code in codes:
            row=indexes['CABLE'][code];p=_props(row)
            if p.get('TYPE_CABLE')!='TRANSPORT'or p.get('MODE_POSE')!='SOUTERRAIN'or p.get('ORIGINE')!=nro or p.get('EXTREMITE')!=pm:_fail('OPTICAL_RECORD',code)
            if _hash(row['geometry'])!=_hash(first['geometry']):_fail('PARALLEL_GEOMETRY_CHANGED',code)
        paths[pm]=dict(nro_code=nro,pm_code=pm,geometry=mapping(transform(tf,shape(first['geometry']))))
        used.update(group['infrastructure_codes'])
    reason,_=_guard(record,dict(policy),road,courtyard_contracts)
    for code in used:
        if code not in indexes['INFRASTRUCTURE']:_fail('ACTUAL_CARRIER_REFERENCE',code)
        row=indexes['INFRASTRUCTURE'][code]
        if _props(row).get('TYPE')!='SOUTERRAIN':_fail('ACTUAL_CARRIER_MODE',code)
        failure=reason(transform(tf,shape(row['geometry'])))
        if failure:_fail(failure,'ACTUAL_INFRASTRUCTURE:'+code)
    checked=audit_upstream_candidate(dict(pm_paths=paths),package,project,request,record=record,policy=policy,road=road,
        courtyard_contracts=courtyard_contracts,pm_to_nro=pm_to_nro)
    checked.update(actual_formal_upstream_carriers_checked=sorted(used),validation_stage='AFTER_FORMAL_PHYSICAL_NODING',
        original_route_audit_not_reused_as_actual_carrier_proof=True)
    return checked


def _physical(paths,downstream):
    raw=[]
    for path in paths.values():
        coords=list(shape(path['geometry']).coords)
        raw.extend(LineString([a,b])for a,b in zip(coords,coords[1:])if a!=b)
    noded=unary_union(raw);graph=nx.Graph()
    for part in _lines(noded):
        for a,b in zip(part.coords,list(part.coords)[1:]):
            a,b=tuple(a),tuple(b)
            if a==b:continue
            line=LineString([a,b]);owners=tuple(sorted(pm for pm,path in paths.items()if line.difference(shape(path['geometry'])).length<=1e-9))
            if not owners:_fail('PHYSICAL_NODING_OWNER')
            reuse=tuple(sorted(code for code,existing in downstream.items()if line.difference(existing).length<=1e-9))
            graph.add_edge(a,b,owners=owners,reuse=reuse)
    fixed={tuple(shape(path['geometry']).coords[i])for path in paths.values()for i in (0,-1)}
    breaks={node for node in graph if node in fixed or graph.degree(node)!=2 or
        len({(d['owners'],d['reuse'])for _,_,d in graph.edges(node,data=True)})!=1}
    seen=set();segments=[]
    for start in sorted(breaks):
        for following in sorted(graph[start]):
            edge=frozenset((start,following))
            if edge in seen:continue
            coordinates=[start,following];seen.add(edge);previous=start;current=following;data=graph[start][following]
            while current not in breaks:
                nxt=next(node for node in graph[current]if node!=previous);seen.add(frozenset((current,nxt)))
                coordinates.append(nxt);previous,current=current,nxt
            if coordinates[-1]<coordinates[0]:coordinates.reverse()
            identifier='UPEDGE-'+_hash(coordinates)[:20]
            segments.append(dict(id=identifier,u='UPNODE-'+_hash(coordinates[0])[:20],v='UPNODE-'+_hash(coordinates[-1])[:20],
                geometry=mapping(LineString(coordinates)),owners=list(data['owners']),mode='SOUTERRAIN',
                reuse_existing_downstream_carrier_codes=list(data['reuse'])))
    if len(seen)!=graph.number_of_edges():_fail('PHYSICAL_CYCLE_WITHOUT_TERMINAL')
    for pm,path in paths.items():
        line=shape(path['geometry']);members=[]
        for segment in segments:
            if pm not in segment['owners']:continue
            geometry=shape(segment['geometry']);a=line.project(Point(geometry.coords[0]));b=line.project(Point(geometry.coords[-1]))
            members.append((min(a,b),segment['id'],1 if a<=b else-1))
        members.sort();path['edge_ids']=[row[1]for row in members];path['edge_directions']=[row[2]for row in members]
    return sorted(segments,key=lambda row:row['id'])


def _simple_subset(line):
    """Remove geometric loops at existing line intersections, adding no route."""
    before=line.length
    if line.is_simple:return line,dict(performed=False,before_length_m=before,after_length_m=before,geometry_added_m=0.)
    graph=nx.Graph();coordinates=list(line.coords)
    noded=unary_union([LineString([a,b])for a,b in zip(coordinates,coordinates[1:])if a!=b])
    for part in _lines(noded):
        for a,b in zip(part.coords,list(part.coords)[1:]):
            if a!=b:graph.add_edge(tuple(a),tuple(b),length_m=math.dist(a,b))
    nodes=nx.shortest_path(graph,tuple(coordinates[0]),tuple(coordinates[-1]),weight='length_m')
    result=LineString(nodes)
    if not result.is_simple or result.length>before+IDENTITY_M or not line.buffer(IDENTITY_M).covers(result):_fail('LOOP_REMOVAL_NOT_A_LINEWORK_SUBSET')
    return result,dict(performed=True,before_length_m=before,after_length_m=result.length,geometry_added_m=0.,noding_identity_m=IDENTITY_M)


def generate_upstream_routes(package,project,request,*,public_graph=None,record=None,policy=None,road=None,
        downstream_infrastructure=None,courtyard_contracts=(),mode='COST',seconds=30.,max_candidates=8,connector_neighbours=16,pm_to_nro=None):
    """Generate a bounded deduplicated family; formal replay chooses a winner."""
    started=time.monotonic()
    if mode not in {'COST','LENGTH'}or type(seconds)not in(int,float)or not math.isfinite(seconds)or seconds<=0:_fail('MODE_OR_BUDGET')
    if type(max_candidates)is not int or not 1<=max_candidates<=32 or type(connector_neighbours)is not int or not 1<=connector_neighbours<=64:_fail('SEARCH_BOUND')
    metric,nros,pms,assignment=_sites(package,project,request,pm_to_nro)
    original_graph,record,policy,road=_context(request,public_graph,record,policy,road)
    context_finished=time.monotonic()
    if CRS.from_user_input(metric)!=CRS.from_user_input(record['crs']):_fail('CONTEXT_METRIC_CHANGED')
    policy=dict(policy);reason,constraints=_guard(record,policy,road,courtyard_contracts)
    from manual_graph_constraints import manual_allowed
    base=policy.get('_portal_base_public',policy['public_allowed'])
    for code,site in {**nros,**pms}.items():
        if not base.covers(site['point'])or not manual_allowed(site['point'],constraints):_fail('SITE_NOT_ON_ADMITTED_PUBLIC_GROUND',code)
    graph=original_graph.copy();rejections=Counter();rejected=[]
    graph.remove_edges_from([(a,b)for a,b,d in graph.edges(data=True)if d.get('private_building')])
    graph.remove_nodes_from([node for node in graph if str(node).startswith('entry:')])
    points={node:shape(d['geometry'])for node,d in graph.nodes(data=True)}
    xy={tuple(point.coords[0]):node for node,point in points.items()}
    original_nodes=list(points);coordinates=np.asarray([points[node].coords[0]for node in original_nodes],dtype=float)
    if not original_nodes:_fail('PUBLIC_GRAPH_EMPTY')
    def node(point,label):
        key=tuple(point.coords[0])
        if key in xy:return xy[key],False
        identifier='upstream:'+label
        while identifier in graph:identifier+=':NEW'
        graph.add_node(identifier,geometry=mapping(point));points[identifier]=point;xy[key]=identifier
        return identifier,True
    def edge(a,b,line,**data):
        if a==b or line.length<=0:return
        failure=reason(line)
        if failure:rejections[failure]+=1;return
        graph.add_edge(a,b,geometry=mapping(line),length_m=line.length,**data)
    def connect(identifier):
        point=points[identifier];distance=np.sum((coordinates-np.asarray(point.coords[0]))**2,axis=1)
        for i in np.argsort(distance)[:connector_neighbours]:
            target=original_nodes[int(i)]
            if target!=identifier:edge(identifier,target,LineString([point,points[target]]),source_id='FRESH_UPSTREAM_FIXED_CONNECTOR')
    anchors={}
    for code,site in sorted({**nros,**pms}.items()):
        identifier,new=node(site['point'],code);anchors[code]=identifier
        if new:connect(identifier)
    # Fixed sites are never snapped. A direct proposal still passes every gate.
    for pm,nro in assignment.items():edge(anchors[nro],anchors[pm],LineString([nros[nro]['point'],pms[pm]['point']]),source_id='FRESH_UPSTREAM_DIRECT_PROPOSAL')
    downstream=_downstream(package,metric,downstream_infrastructure);legal_down={}
    for code,line in downstream.items():
        failure=reason(line)
        if failure:rejections['DOWNSTREAM_REUSE_'+failure]+=1;continue
        legal_down[code]=line;a,new_a=node(Point(line.coords[0]),'reuse:'+code+':A');b,new_b=node(Point(line.coords[-1]),'reuse:'+code+':B')
        edge(a,b,line,source_id='CURRENT_PLANNED_DOWNSTREAM_CIVIL_CANDIDATE',reuse_carrier_code=code)
        if new_a:connect(a)
        if new_b:connect(b)
    # Avoid repeating whole-graph shortest paths through the same rejected
    # facade/selected-courtyard edges. This only removes edges that the final
    # existing gates would reject; it creates no new permission or geometry.
    if graph.number_of_edges()>5000:
        interiors=unary_union([*policy.get('buildings',{}).values(),*policy.get('other_buildings',[])]).buffer(-IDENTITY_M,join_style=2)
        prepared_interiors=prep(interiors)
        from courtyard_entry_routing import line_allowed
        court_labels=[]
        for contract in courtyard_contracts:
            for group in contract['groups']:
                region=shape(group['region']);inside=prep(region.buffer(-.001));outside=prep(region.buffer(.001))
                court_labels.append({key:(inside.covers(point),not outside.covers(point))for key,point in points.items()})
        invalid=[]
        for a,b,data in graph.edges(data=True):
            line=shape(data['geometry']);data['_up_geometry']=line
            if not interiors.is_empty and prepared_interiors.intersects(line)and line.intersection(interiors).length>0:
                invalid.append((a,b));rejections['BUILDING_INTERIOR']+=1;continue
            crosses=any(labels[a][0]and labels[b][1]or labels[b][0]and labels[a][1]for labels in court_labels)
            if crosses and any(not line_allowed(line,contract)for contract in courtyard_contracts):
                invalid.append((a,b));rejections['COURTYARD_CONSTRAINT']+=1
        graph.remove_edges_from(invalid)
    reuse_union=unary_union(list(legal_down.values()));reuse_prepared=prep(reuse_union)
    preparation_finished=time.monotonic();deadline=started+float(seconds);candidates=[];seen={};attempted=[]
    orders=[tuple(sorted(pms)),tuple(reversed(sorted(pms)))]
    if len(pms)<=4:orders.extend(itertools.islice(itertools.permutations(sorted(pms)),8))
    orders=list(dict.fromkeys(orders))
    strategies=[('DIRECT_SHORTEST',0.,False,orders[0],False),('SHARED_ORDER',.95,True,orders[0],False),
        ('REUSE_WEIGHTED',.95,False,orders[0],True)]
    strategies.extend(('SHARED_ORDER',.95,True,order,False)for order in orders[1:])
    strategies.append(('REUSE_WEIGHTED',.75,False,orders[0],True))
    strategies.extend(('SHARED_REUSE',.95,True,order,True)for order in orders)
    def geometry(data):
        if '_up_geometry'not in data:data['_up_geometry']=shape(data['geometry'])
        return data['_up_geometry']
    def overlap(line,union,prepared):return line.intersection(union).length if not union.is_empty and prepared.intersects(line)else 0.
    def route(pm,discount,selected,use_existing):
        source,target=anchors[assignment[pm]],anchors[pm]
        forbidden={anchors[other]for other in pms if other!=pm}-{source,target}
        view=nx.subgraph_view(graph,filter_node=lambda key:key not in forbidden)
        selected_union=unary_union(selected);selected_prepared=prep(selected_union)
        selected_cache={}
        def weight(a,b,data):
            length=data.get('length_m')
            if type(length)not in(int,float)or not math.isfinite(length)or length<=0:return None
            if not discount or not use_existing and not selected:return float(length)
            line=geometry(data)
            if use_existing and '_up_reuse_m'not in data:data['_up_reuse_m']=overlap(line,reuse_union,reuse_prepared)
            key=frozenset((a,b))
            if key not in selected_cache:selected_cache[key]=overlap(line,selected_union,selected_prepared)
            covered=max(data.get('_up_reuse_m',0.)if use_existing else 0.,selected_cache[key])
            return max(length*.01,length-discount*min(length,covered))
        for _ in range(128):
            if time.monotonic()>deadline:raise TimeoutError('UPSTREAM_SEARCH_DEADLINE')
            nodes=nx.shortest_path(view,source,target,weight=weight,method='dijkstra');invalid=[]
            for a,b in zip(nodes,nodes[1:]):
                data=graph[a][b];line=geometry(data)
                if '_up_allowed'not in data:
                    data['_up_allowed']=reason(line)
                    if min(Point(line.coords[0]).distance(points[a])+Point(line.coords[-1]).distance(points[b]),Point(line.coords[0]).distance(points[b])+Point(line.coords[-1]).distance(points[a]))>2*IDENTITY_M:data['_up_allowed']='GRAPH_EDGE_ENDPOINT_IDENTITY'
                failure=data['_up_allowed']
                if not failure:
                    for other in pms:
                        if other!=pm and line.distance(pms[other]['point'])<=IDENTITY_M and IDENTITY_M<line.project(pms[other]['point'])<line.length-IDENTITY_M:failure='PM_TRANSIT';break
                if failure:invalid.append((a,b));rejections[failure]+=1
            if invalid:graph.remove_edges_from(invalid);continue
            coords=[]
            for a,b in zip(nodes,nodes[1:]):
                line=geometry(graph[a][b]);current=list(line.coords)
                if Point(current[-1]).distance(points[a])<Point(current[0]).distance(points[a]):current.reverse()
                if coords and coords[-1]==current[0]:coords.extend(current[1:])
                else:coords.extend(current)
            if len(coords)<2:_fail('COINCIDENT_NRO_PM',pm)
            line,loop_removal=_simple_subset(LineString(coords));failure=reason(line)
            if failure:_fail(failure,pm)
            return dict(nro_code=assignment[pm],pm_code=pm,geometry=mapping(line),length_m=line.length,
                path_nodes=['UPNODE-'+_hash(xy)[:20]for xy in line.coords],source_graph_path_nodes=[str(n)for n in nodes],loop_removal=loop_removal)
        _fail('INVALID_EDGE_RETRY_BOUND',pm)
    for family,discount,share,order,use_existing in strategies:
        if time.monotonic()>deadline or len(candidates)>=max_candidates:break
        attempted.append(family)
        label=family+'-'+str(len(attempted));selected=[];paths={}
        try:
            for pm in order:
                paths[pm]=route(pm,discount,selected if share else[],use_existing);selected.append(shape(paths[pm]['geometry']))
            fingerprint=_hash({pm:paths[pm]['geometry']for pm in sorted(paths)})
            if fingerprint in seen:seen[fingerprint]['generated_by'].append(label);continue
            candidate=dict(candidate_id='UPSTREAM-'+str(len(candidates)+1).zfill(3),metric_crs=metric,mode=mode,
                strategy=label,generated_by=[label],pm_paths=paths)
            candidate['physical_segments']=_physical(paths,downstream)
            candidate['geometric_audit']=audit_upstream_candidate(candidate,package,project,request,record=record,policy=policy,road=road,
                downstream_infrastructure=downstream_infrastructure,courtyard_contracts=courtyard_contracts,pm_to_nro=assignment)
            union=unary_union(selected);existing=unary_union(list(downstream.values()))
            candidate['screening_proxy']=dict(is_formal_quote=False,optical_route_sum_m=sum(line.length for line in selected),
                physical_unique_m=union.length,new_civil_m=union.difference(existing).length,downstream_overlap_m=union.intersection(existing).length,
                basis='GEOMETRIC_ROUTE_FAMILY_ONLY_REQUIRES_COMPLETE_FORMAL_REPLAY',source_available_capacity_assumed=False)
            candidates.append(candidate);seen[fingerprint]=candidate
        except (ValueError,nx.NetworkXNoPath,nx.NodeNotFound,TimeoutError)as error:
            rejected.append(dict(strategy=label,status='REJECTED',error=str(error)))
    return dict(status='PASS'if candidates else'BLOCKED',candidates=candidates,rejected=rejected,
        audit=dict(elapsed_seconds=time.monotonic()-started,budget_seconds=seconds,attempted_strategy_families=sorted(set(attempted)),
            rejected_geometry_counts=dict(rejections),source_fixed_points_moved=False,source_capacity_assumed=False,
            catalogue_prices_read=False,global_optimum_claimed=False,original_public_graph_modified=False,
            stage_timings_seconds=dict(context_and_sites=context_finished-started,anchor_and_reuse_candidates=preparation_finished-context_finished,
                bounded_strategies=time.monotonic()-preparation_finished),
            legal_downstream_reuse_candidates=len(legal_down),route_permission_created=False,
            deadline_reached=time.monotonic()>deadline,formal_quote_and_whole_project_replay_required=True))
