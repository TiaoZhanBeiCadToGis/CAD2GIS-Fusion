"""Worker-only connection of fresh, authorized, exact shared-boundary cores.

Call attach_project_portals after the ordinary root public component exists,
before private-entry sampling. Merge returned entry_options only for those
owners and retain requires_selected_portal. Ordinary entry sampling must exclude
portal:* nodes. After graph/tree selection, screen and replay must call
selected_portal_policy(..., tree=tree) so unselected cores cannot authorize routes.

No default project/config is read. Explicit source_refs are checked against
their actual bytes, or record.inline_sources canonical payloads. The only old
Plan import is lazy inside this background-worker operation: plan_solver's
known import-time stdout UTF8 reconfiguration is the worker's existing encoding.
Its project/config, patch, solving and main entry points are never called.
"""
from collections import Counter, OrderedDict
from copy import deepcopy
import hashlib
import json
import math
from itertools import combinations
from functools import lru_cache
from pathlib import Path
import re

import networkx as nx
from pyproj import CRS
from shapely.geometry import GeometryCollection, LineString, Point, mapping, shape
from shapely.ops import unary_union, substring
from shapely.prepared import prep
from shapely.strtree import STRtree

from entry_quota import maximum_shared_entries, physical_entry_counts
from manual_graph_constraints import manual_allowed, manual_portal_evidence_current, constraints_from_record
from portal_entry_admission import admit_source_portal
from shared_entry_policy import shared_entry_enabled

QUOTA = 'maximum_shared_boundary_entries_per_group'
CORE_ALIGNMENT_EPSILON_M = 1e-7  # identity check only; never a public buffer
_GROUND_GUARDS = OrderedDict()


def _ground_guard(base,epsilon_m=.001):
    # Immutable geometry identity avoids hashing a full project polygon at
    # every graph edge. Retaining the object prevents identity reuse.
    key=(id(base),epsilon_m)
    if key not in _GROUND_GUARDS:
        ground=base.buffer(epsilon_m)if epsilon_m else base;_GROUND_GUARDS[key]=(base,ground,prep(ground))
        if len(_GROUND_GUARDS)>8:_GROUND_GUARDS.popitem(last=False)
    _GROUND_GUARDS.move_to_end(key)
    return _GROUND_GUARDS[key][1:]


def _lines(geometry):
    if geometry.geom_type=='LineString':return [geometry]
    return [line for part in getattr(geometry,'geoms',[])for line in _lines(part)]


def _intervals(a,b,cores):
    """Source-supported intervals along one query segment, in metres."""
    dx=b[0]-a[0];dy=b[1]-a[1];length=math.hypot(dx,dy)
    if not length:return []
    values=[]
    for core in cores:
        for c,d in zip(core.coords,list(core.coords)[1:]):
            cx=d[0]-c[0];cy=d[1]-c[1];size=math.hypot(cx,cy)
            if not size or abs(dx*cx+dy*cy)<(1-1e-12)*length*size:continue
            # A crossing point or a nearby parallel route is not a shared core.
            if any(abs((p[0]-c[0])*cy-(p[1]-c[1])*cx)/size>CORE_ALIGNMENT_EPSILON_M for p in (a,b)):continue
            start=((c[0]-a[0])*dx+(c[1]-a[1])*dy)/length
            end=((d[0]-a[0])*dx+(d[1]-a[1])*dy)/length
            left=max(0.,min(start,end));right=min(length,max(start,end))
            if right>left:values.append((left,right))
    result=[]
    for left,right in sorted(values):
        if result and left<=result[-1][1]+CORE_ALIGNMENT_EPSILON_M:result[-1]=(result[-1][0],max(right,result[-1][1]))
        else:result.append((left,right))
    return result


def _aligned_overlap(geometry,core):
    return math.fsum(right-left for line in _lines(geometry)for a,b in zip(line.coords,list(line.coords)[1:])
        for left,right in _intervals(a,b,_lines(core)))


def core_line_allowed(line,base,gates,*,ordinary_numeric_epsilon_m=.001):
    """Validate ground plus freshly admitted linear identities without widening cores.

    Ordinary ground retains its existing 1 mm numeric guard. Only parallel,
    source-supported core portions within 1e-7 m roundoff qualify beyond it.
    Caller must separately enforce current road/manual/unknown predicates and
    use gates returned by fresh admission or restore_project_portals.
    """
    if line.geom_type!='LineString'or line.is_empty or not line.is_valid:return False
    if type(ordinary_numeric_epsilon_m)not in(int,float)or not 0<=ordinary_numeric_epsilon_m<=.001:raise ValueError('PUBLIC_NUMERIC_GUARD_MUST_NOT_EXPAND')
    ground,prepared=_ground_guard(base,ordinary_numeric_epsilon_m)
    if prepared.covers(line):return True
    cores=[shape(g['core_geometry'])for g in gates if g.get('registry_eligible')and g.get('graph_usable')]
    for part in _lines(line.difference(ground)):
        for a,b in zip(part.coords,list(part.coords)[1:]):
            length=math.dist(a,b);intervals=_intervals(a,b,cores)
            if length and (not intervals or intervals[0][0]>CORE_ALIGNMENT_EPSILON_M or intervals[-1][1]<length-CORE_ALIGNMENT_EPSILON_M
                or any(y[0]-x[1]>CORE_ALIGNMENT_EPSILON_M for x,y in zip(intervals,intervals[1:]))):return False
    return True


@lru_cache(maxsize=8)
def _boundary_index(base):
    points=[Point(xy)for part in _lines(base.boundary)for xy in part.coords]
    return points,STRtree(points)


def repair_public_lead(line,base,legal):
    """Keep endpoints fixed; use an existing nearby exact boundary vertex or omit."""
    if .01<line.length<=15. and base.covers(line)and legal(line):return line,dict(status='EXACT_PUBLIC_LEAD')
    outside=line.difference(base);points,index=_boundary_index(base)
    candidates=[]
    for i in index.query(outside,predicate='dwithin',distance=.01):
        point=points[i]
        if point.distance(outside)>=.01:continue
        proposal=LineString([line.coords[0],point.coords[0],line.coords[-1]])
        if .01<proposal.length<=15. and proposal.is_simple and base.covers(proposal)and legal(proposal):
            candidates.append((proposal.length,point.x,point.y,proposal))
    if not candidates:return None,dict(status='OMITTED_NO_EXACT_LEGAL_PUBLIC_LEAD',original_geometry=mapping(line))
    _,x,y,result=min(candidates,key=lambda row:row[:3])
    return result,dict(status='EXACT_BOUNDARY_BEND',original_geometry=mapping(line),
        bend=[x,y],extra_length_m=result.length-line.length,endpoints_moved=False)


def _rows(record, name):
    rows = record.get('layers', {}).get(name, [])
    return rows.get('features', []) if isinstance(rows, dict) else rows


def _canonical(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf8')).hexdigest()


def _source_current(refs, record, cache):
    if not isinstance(refs, list) or not refs:
        return False, 'TRACEABLE_HASHED_SOURCE_REQUIRED'
    for ref in refs:
        if not isinstance(ref, dict): return False, 'TRACEABLE_HASHED_SOURCE_REQUIRED'
        # sha256 pins path bytes; a distinct analysis payload digest cannot
        # replace it. Keep the legacy analysis-only reference fallback.
        expected = ref.get('sha256') or ref.get('analysis_sha256')
        name = ref.get('path')
        if not isinstance(name, str) or not name or not isinstance(expected, str) or not re.fullmatch('[a-fA-F0-9]{64}',expected):
            return False, 'TRACEABLE_HASHED_SOURCE_REQUIRED'
        if name.startswith('inline:'):
            if name not in record.get('inline_sources', {}): return False, 'PORTAL_INLINE_SOURCE_HASH_PAYLOAD_REQUIRED'
            if _canonical(record['inline_sources'][name]) != expected.lower(): return False, 'PORTAL_SOURCE_HASH_CHANGED'
            continue
        path = Path(name).expanduser()
        if not path.is_absolute():
            base = record.get('source_ref_base_directory')
            if not base or not Path(base).is_absolute(): return False, 'PORTAL_SOURCE_HASH_ABSOLUTE_PATH_OR_EXPLICIT_BASE_REQUIRED'
            path = Path(base)/path
        try:
            stat = path.stat(); key = (str(path.resolve()),stat.st_size,stat.st_mtime_ns)
            if key not in cache:
                digest=hashlib.sha256()
                with path.open('rb') as stream:
                    for block in iter(lambda:stream.read(1048576),b''):digest.update(block)
                cache[key]=digest.hexdigest()
            if cache[key] != expected.lower(): return False, 'PORTAL_SOURCE_HASH_CHANGED'
        except OSError:
            return False, 'PORTAL_SOURCE_HASH_FILE_UNAVAILABLE'
    return True, None


def _reject(feature, reason):
    props=deepcopy(feature.get('properties',{}));identifier=str(props.get('id',props.get('CODE','')))
    return dict(id=identifier,group_id=props.get('group_id'),owners=props.get('owners',[]),
        physical_entry_id=props.get('physical_entry_id',identifier),core_geometry=deepcopy(feature.get('geometry')),
        source_refs=deepcopy(props.get('source_refs',[])),registry_eligible=False,graph_usable=False,
        registry_rejection_reasons=[reason],public_end_leads=[],terminal_hosts=[],maximum_entries_per_group=2)


def _group_members(groups):
    if isinstance(groups,dict):
        groups=[dict(id=key,buildings=value) if not isinstance(value,dict) else dict(value,id=key) for key,value in groups.items()]
    result={}
    for group in groups:
        identifier=group['id']
        if identifier in result: raise ValueError('PROJECT_PORTAL_DUPLICATE_GROUP_ID')
        result[identifier]=set(group.get('buildings',group.get('members',[])))
    return result


def _group_definitions(groups):
    """Freeze only the explicit membership/counting region, never permissions."""
    if isinstance(groups,dict):
        groups=[dict(id=key,buildings=value)if not isinstance(value,dict)else dict(value,id=key)for key,value in groups.items()]
    result={}
    for group in groups:
        identifier=group['id']
        if identifier in result:raise ValueError('PROJECT_PORTAL_DUPLICATE_GROUP_ID')
        region=group.get('region')
        if hasattr(region,'geom_type'):region=mapping(region)
        result[identifier]=dict(id=identifier,members=sorted(set(group.get('buildings',group.get('members',[])))),
            region=deepcopy(region))
    return result


def _quota_classification(feature,base,record,definition):
    """Counting line only: this geometry never enters the allowed surface."""
    props=feature.get('properties',{});core=shape(feature['geometry'])
    definition=deepcopy(definition or dict(id=props.get('group_id'),members=[],region=None))
    members=definition['members'];rows=[*_rows(record,'buildings'),*_rows(record,'obstacles_static')]
    by_code={code:[row for row in rows if row.get('properties',{}).get('CODE')==code]for code in members}
    inventory={};invalid=[]
    for code,matches in by_code.items():
        try:
            if len(matches)!=1:raise ValueError('AMBIGUOUS_OR_MISSING_CODE')
            geom=shape(matches[0]['geometry'])
            if geom.is_empty or not geom.is_valid or geom.geom_type not in ('Polygon','MultiPolygon'):raise ValueError('INVALID_BUILDING_GEOMETRY')
            inventory[code]=geom
        except (ValueError,TypeError,KeyError):invalid.append(code)
    complete=bool(members)and not invalid
    region=None;pending=None
    basis='DECLARED_GROUP_REGION_COUNTING_LINE_ONLY'if definition.get('region')is not None else'EXISTING_BUILDING_HULL_COUNTING_LINE_ONLY'
    if not complete:pending='PROJECT_PORTAL_COUNTING_CURRENT_BUILDING_FACTS_INCOMPLETE'
    elif definition.get('region')is not None:
        try:
            region=shape(definition['region'])
            if region.is_empty or not region.is_valid or region.geom_type not in ('Polygon','MultiPolygon'):raise ValueError('INVALID_REGION')
        except (ValueError,TypeError,KeyError):region=None;pending='PROJECT_PORTAL_COUNTING_REGION_INVALID'
    else:region=unary_union([inventory[code]for code in members]).convex_hull
    explicit_external=props.get('quota_role')in ('EXTERNAL_SHARED_BOUNDARY','EXTERNAL')
    visible=core.difference(base).is_empty
    distance=core.distance(region.boundary)if region is not None else None
    contains=region.covers(core)if region is not None else False
    role='EXTERNAL_SHARED_BOUNDARY'
    if not explicit_external:
        if visible:role='VISIBLE_PUBLIC_OPENING'
        elif complete and region is not None and contains and distance>.001:role='INTERNAL_SHARED_BOUNDARY'
    evidence=dict(group_definition=definition,group_definition_sha256=_canonical(definition),basis=basis,
        complete_current_building_facts=complete,missing_or_ambiguous_codes=invalid,
        current_member_geometries_sha256=_canonical({code:mapping(inventory[code].normalize())if code in inventory else None for code in members}),
        region_sha256=_canonical(mapping(region.normalize()))if region is not None else None,
        boundary_distance_m=distance,region_covers_core=contains,source_explicit_external=explicit_external,
        source_core_is_visible_public_opening=visible,pending_reason=pending,
        counting_region_is_routing_permission=False)
    return role,evidence


def _frame(record, policy):
    source=CRS.from_user_input(record['crs']);actual=CRS.from_user_input(policy['crs'])
    if source!=actual or not source.is_projected or len(source.axis_info)<2 or any(abs(a.unit_conversion_factor-1.)>1e-9 for a in source.axis_info[:2]):
        raise ValueError('PROJECT_PORTAL_CURRENT_METRIC_FRAME_REQUIRED')


def _obstacles(record, policy):
    result=list(policy['other_buildings'])
    for name in ('unknown_ground','unconfirmed_ground','obstacles_static'):
        result += [shape(row['geometry'])for row in _rows(record,name)if row.get('geometry')]
        values=record.get(name,[])
        if isinstance(values,dict):values=values.get('features',[])
        result += [shape(row['geometry'])for row in values if row.get('geometry')]
    unknown=policy.get('_unknown_ground')
    if unknown is not None and not unknown.is_empty:result.append(unknown)
    return result


def _plan_helpers():
    # Allowed only in background worker execution, never at module/GUI import.
    from plan_solver import attach_admitted_portals, complete_public_portal_component_leads
    return attach_admitted_portals,complete_public_portal_component_leads


def attach_project_portals(graph, points, policy, road, record, buildings, groups, *, entry_line, road_route_allowed):
    """Mutate graph/points/policy with admitted candidates; source facts stay intact.

    Graph must be an undirected public graph with root. Only owned root-scope
    buildings may acquire terminal hosts. Cross-PM/incomplete-owner cores remain
    explicit pending entries. Candidate graph availability is not selection;
    global per-group physical-entry cap is at most two, rechecked at replay.
    """
    if graph.is_directed() or 'root' not in graph or 'root' not in points:
        raise ValueError('PROJECT_PORTAL_UNDIRECTED_ROOT_GRAPH_REQUIRED')
    _frame(record,policy)
    enabled=shared_entry_enabled(record,project_id=record.get('project_id'))
    if 'allow_shared_boundary_entry' in policy and policy['allow_shared_boundary_entry']!=enabled:
        raise ValueError('PROJECT_PORTAL_FROZEN_SHARED_OPTION_CONFLICT')
    maximum=min(2,maximum_shared_entries(record,policy,default=2))
    base=policy.get('_portal_base_public',policy['public_allowed'])
    # Idempotent worker/context reconstruction removes only this module's own
    # prior candidate nodes, not user/source graph nodes or fixed equipment.
    stale=[node for node,data in graph.nodes(data=True)if data.get('project_portal_owned')]
    graph.remove_nodes_from(stale)
    for node in stale:points.pop(node,None)
    baseline_points={node:point for node,point in points.items()if node in graph}
    main=set(nx.node_connected_component(graph,'root'))
    constraints=policy.get('_manual_graph_constraints') or constraints_from_record(record)
    def checked_road(line, road):
        return manual_allowed(line,constraints) and road_route_allowed(line,road)
    def checked_entry(*args,**kwargs):
        line=entry_line(*args,**kwargs)
        return line if line is not None and manual_allowed(line,constraints) else None
    local=dict(policy,public_allowed=base,other_buildings=_obstacles(record,policy),
        allow_shared_boundary_entry=enabled,_manual_graph_constraints=constraints)
    local[QUOTA]=maximum
    local['_entry_cache']={}
    definitions=_group_definitions(groups)
    members={key:set(value['members'])for key,value in definitions.items()};source_rows=_rows(record,'shared_boundary_source_roofs')
    roof_counts=Counter(row.get('properties',{}).get('CODE')for row in source_rows)
    source_roofs={row['properties']['CODE']:shape(row['geometry'])for row in source_rows}
    roof_features={row['properties']['CODE']:row for row in source_rows}
    features=_rows(record,'shared_boundary_corridors');counts=Counter(str(row.get('properties',{}).get('id',row.get('properties',{}).get('CODE','')))for row in features)
    gates=[];pending=[];cache={};helpers=None
    for feature in features:
        props=feature.get('properties',{});owners=props.get('owners',[]);identifier=str(props.get('id',props.get('CODE','')))
        reason=None
        if not enabled:reason='SHARED_BOUNDARY_ENTRY_DISABLED'
        elif not identifier or counts[identifier]!=1:reason='PROJECT_PORTAL_DUPLICATE_OR_EMPTY_ID'
        elif not set(owners)<=set(buildings) or not set(owners)<=set(policy['buildings']):reason='PROJECT_PORTAL_OWNERS_OUTSIDE_ROOT_SCOPE'
        elif len({buildings[o].get('pm_code')for o in owners if buildings[o].get('pm_code')is not None})>1:reason='PROJECT_PORTAL_CROSS_PM_ROOT_SCOPE_PENDING'
        elif any(roof_counts[o]!=1 for o in owners):reason='COMPLETE_FRESH_SOURCE_ROOF_BOUNDARIES_REQUIRED'
        elif any(not source_roofs[o].equals(policy['buildings'][o])for o in owners):reason='CURRENT_BUILDING_CHANGED_FRESH_SOURCE_PORTAL_EVIDENCE_REQUIRED'
        elif not manual_portal_evidence_current(owners,local,source_roofs):reason='MANUAL_BUILDING_CHANGED_FRESH_SOURCE_PORTAL_EVIDENCE_REQUIRED'
        if reason is None:
            for refs in [props.get('source_refs',[]),*[roof_features[o].get('properties',{}).get('source_refs',[])for o in owners]]:
                valid,reason=_source_current(refs,record,cache)
                if not valid:break
        if reason is not None:
            gate=_reject(feature,reason)
        else:
            gate=admit_source_portal(deepcopy(feature),local,source_roofs=source_roofs,group_members=members,
                buildings=buildings,graph_points=baseline_points,main_nodes=main,entry_line=checked_entry,
                road_route_allowed=checked_road,road=road)
            if gate.get('graph_usable'):
                if helpers is None:helpers=_plan_helpers()
                gate=helpers[1](gate,local,graph_points=baseline_points,main_nodes=main,
                    road_route_allowed=checked_road,road=road)
                lead_audit=[]
                for end in gate['public_end_leads']:
                    kept=[]
                    for lead in end['graph_leads']:
                        repaired,audit=repair_public_lead(shape(lead['geometry']),base,lambda line:checked_road(line,road))
                        if audit['status']!='EXACT_PUBLIC_LEAD':lead_audit.append(dict(end=end['end'],node=lead['node'],**audit))
                        if repaired is not None:kept.append(dict(lead,geometry=mapping(repaired),length_m=repaired.length))
                    end['graph_leads']=kept
                gate['public_end_leads']=[end for end in gate['public_end_leads']if end['graph_leads']]
                gate['exact_public_lead_audit']=lead_audit
                main_ends={end['end']for end in gate['public_end_leads']if any(lead.get('existing_main_anchor')for lead in end['graph_leads'])}
                public_exit=any(end['end']!=main_end for end in gate['public_end_leads']for main_end in main_ends)
                for host in gate['terminal_hosts']:
                    host['uses_authorized_core']=any(substring(shape(gate['core_geometry']),min(host['fraction'],end)*gate['length_m'],
                        max(host['fraction'],end)*gate['length_m']).difference(base).length>.05 for end in main_ends)
                gate['public_distribution_proof'].update(main_anchor_verified=bool(main_ends),distinct_public_endpoints_connected=public_exit,
                    uses_authorized_nonpublic_core=public_exit and shape(gate['core_geometry']).difference(base).length>.05,
                    courtyard_component_connected=public_exit and any(not lead.get('existing_main_anchor',False)for end in gate['public_end_leads']for lead in end['graph_leads']))
                if not main_ends or not(public_exit or any(host['uses_authorized_core']for host in gate['terminal_hosts'])):
                    gate.update(registry_eligible=False,graph_usable=False)
                    gate['registry_rejection_reasons'].append('PROJECT_PORTAL_NO_EXACT_LEGAL_PUBLIC_MAIN_LEAD')
                if not manual_allowed(shape(gate['core_geometry']),constraints):
                    gate.update(registry_eligible=False,graph_usable=False)
                    gate['registry_rejection_reasons'].append('PROJECT_PORTAL_MANUAL_BLOCK_INTERSECTION')
                nodes={*gate['nodes'],*[host['node']for host in gate['terminal_hosts']]}
                if nodes & set(graph):
                    gate.update(registry_eligible=False,graph_usable=False)
                    gate['registry_rejection_reasons'].append('PROJECT_PORTAL_NODE_ID_COLLISION')
        gate['maximum_entries_per_group']=maximum
        if gate.get('graph_usable'):
            gate['quota_geometry']=mapping(shape(gate['core_geometry']).difference(base))
            gate['quota_role'],gate['quota_counting_evidence']=_quota_classification(feature,base,record,definitions.get(gate['group_id']))
            if gate['quota_counting_evidence']['pending_reason']:
                pending.append(dict(portal_id=gate['id'],group_id=gate['group_id'],owners=deepcopy(gate['owners']),
                    reason=gate['quota_counting_evidence']['pending_reason'],quota_role=gate['quota_role'],counting_only=True))
            gate['_project_portal_evidence']=dict(feature_sha256=_canonical(feature),
                routes_sha256=_canonical(_gate_routes(gate)),
                owner_roofs_sha256={owner:_canonical(roof_features[owner])for owner in owners})
        else:
            pending.append(dict(portal_id=gate['id'],group_id=gate.get('group_id'),owners=deepcopy(gate.get('owners',[])),
                reason=';'.join(gate['registry_rejection_reasons'])))
        gates.append(gate)
    eligible=[gate for gate in gates if gate.get('registry_eligible') and gate.get('graph_usable')]
    if eligible:
        if helpers is None:helpers=_plan_helpers()
        options=helpers[0](graph,points,eligible)
    else:options={}
    by_id={gate['id']:gate for gate in eligible}
    for node,data in graph.nodes(data=True):
        if data.get('portal_id') in by_id:data['project_portal_owned']=True
    for a,b,data in graph.edges(data=True):
        gate=by_id.get(data.get('portal_id'))
        if gate:
            data.update(physical_entry_id=gate['physical_entry_id'],portal_group=gate['group_id'],
                quota_role=gate.get('quota_role','EXTERNAL_SHARED_BOUNDARY'),authorized_linear_core=True)
    cores=unary_union([shape(gate['core_geometry'])for gate in eligible])
    policy.update(_portal_base_public=base,_authorized_portal_cores=cores,
        public_allowed=base.union(cores)if eligible else base,_entry_cache={},allow_shared_boundary_entry=enabled)
    policy[QUOTA]=maximum
    policy['_prepared_allowed']=prep(policy['public_allowed'])  # exact union, no buffered public strip
    policy['_project_portal_gates']=deepcopy(gates)
    return dict(gates=gates,entry_options=options,pending=pending,maximum_entries_per_group=maximum,
        admitted_exact_cores=[dict(portal_id=g['id'],geometry=deepcopy(g['core_geometry']))for g in eligible],
        selected_allowed_cores=[],selection_required=True,public_polygon_area_changed=False,
        worker_utf8_plan_helper_import=helpers is not None)


def _gate_routes(gate):
    return {key:gate.get(key)for key in ('id','group_id','owners','physical_entry_id',
        'core_geometry','source_refs','nodes','public_end_leads','terminal_hosts','quota_geometry','quota_role','quota_counting_evidence')}


def restore_project_portals(policy, record, gates, *, groups=None):
    """Revalidate saved candidate evidence without generating or repairing routes.

    Returned policy contains the original public baseline only. Call
    selected_portal_policy with the actual tree before every route audit.
    Changed accepted evidence fails closed; rejected pending entries stay pending.
    """
    _frame(record,policy)
    enabled=shared_entry_enabled(record,project_id=record.get('project_id'))
    if 'allow_shared_boundary_entry' in policy and policy['allow_shared_boundary_entry']!=enabled:
        raise ValueError('PROJECT_PORTAL_FROZEN_SHARED_OPTION_CONFLICT')
    accepted=[g for g in gates if g.get('registry_eligible')and g.get('graph_usable')]
    if accepted and not enabled:raise ValueError('SHARED_BOUNDARY_ENTRY_DISABLED')
    base=policy.get('_portal_base_public',policy['public_allowed'])
    features=_rows(record,'shared_boundary_corridors');roofs=_rows(record,'shared_boundary_source_roofs')
    constraints=constraints_from_record(record);cache={}
    obstacles=unary_union(_obstacles(record,policy))
    source_interiors=unary_union([shape(row['geometry']).buffer(-.002)for row in roofs])
    research_interiors=unary_union([g.buffer(-.002)for g in policy['buildings'].values()])
    definitions=_group_definitions(groups)if groups is not None else None
    if len({g['id']for g in gates})!=len(gates):raise ValueError('PROJECT_PORTAL_DUPLICATE_SAVED_ID')
    for gate in accepted:
        evidence=gate.get('_project_portal_evidence',{})
        matches=[f for f in features if str(f.get('properties',{}).get('id',f.get('properties',{}).get('CODE','')))==gate['id']]
        if len(matches)!=1 or _canonical(matches[0])!=evidence.get('feature_sha256') or _canonical(_gate_routes(gate))!=evidence.get('routes_sha256'):
            raise ValueError('PROJECT_PORTAL_STALE_SAVED_EVIDENCE')
        refs=[gate.get('source_refs',[])]
        for owner in gate['owners']:
            rows=[r for r in roofs if r.get('properties',{}).get('CODE')==owner]
            if len(rows)!=1 or owner not in policy['buildings'] or not shape(rows[0]['geometry']).equals(policy['buildings'][owner]) or _canonical(rows[0])!=evidence.get('owner_roofs_sha256',{}).get(owner):
                raise ValueError('PROJECT_PORTAL_STALE_SOURCE_ROOF_EVIDENCE')
            refs.append(rows[0].get('properties',{}).get('source_refs',[]))
        for source_refs in refs:
            valid,reason=_source_current(source_refs,record,cache)
            if not valid:raise ValueError('PROJECT_PORTAL_'+reason)
        core=shape(gate['core_geometry'])
        if not policy['scope'].buffer(.003).covers(core) or core.intersection(source_interiors).length>.005 or core.intersection(research_interiors).length>.005:
            raise ValueError('PROJECT_PORTAL_STALE_CORE_CONTAINMENT')
        routes=[core,*[shape(lead['geometry'])for end in gate['public_end_leads']for lead in end['graph_leads']],
            *[shape(entry['geometry'])for host in gate['terminal_hosts']for entry in host['entries']]]
        if any(not manual_allowed(line,constraints)or line.intersection(obstacles).length>.001 for line in routes):
            raise ValueError('PROJECT_PORTAL_CURRENT_UNKNOWN_OR_BLOCK_INTERSECTION')
        if any(not base.buffer(.002).covers(shape(lead['geometry']))for end in gate['public_end_leads']for lead in end['graph_leads']):
            raise ValueError('PROJECT_PORTAL_STALE_PUBLIC_LEAD')
        # Saved exemption evidence must still match today's exact baseline.
        if not shape(gate.get('quota_geometry',gate['core_geometry'])).equals(core.difference(base)):
            raise ValueError('PROJECT_PORTAL_STALE_QUOTA_GEOMETRY')
        saved=gate.get('quota_counting_evidence',{})
        definition=definitions.get(gate['group_id'])if definitions is not None else saved.get('group_definition')
        role,counting=_quota_classification(matches[0],base,record,definition)
        if role!=gate.get('quota_role')or _canonical(counting)!=_canonical(saved):
            raise ValueError('PROJECT_PORTAL_STALE_QUOTA_COUNTING_REGION_OR_ROLE')
    maximum=min(2,maximum_shared_entries(record,policy,default=2))
    value=dict(policy,_portal_base_public=base,_authorized_portal_cores=GeometryCollection(),
        public_allowed=base,_entry_cache={},_project_portal_gates=deepcopy(gates),
        _manual_graph_constraints=constraints,allow_shared_boundary_entry=enabled)
    value[QUOTA]=maximum;value['_prepared_allowed']=prep(base)
    value['_selected_project_portal_ids']=[]
    return value


def selected_portal_policy(policy, gates, *, tree=None, selected=None):
    """Return a detached policy containing only actually selected exact cores.

    Explicit edge IDs and exact positive geometry overlap identify selected
    cores even after planarization. Unknown/ineligible explicit IDs or a
    per-group physical count above two fail closed.
    This performs no endpoint/route selection and cannot enlarge a building.
    """
    if tree is not None and selected is not None:raise ValueError('PROJECT_PORTAL_SELECTION_SOURCE_AMBIGUOUS')
    if tree is not None:
        selected={d['portal_id']for _,_,d in tree.edges(data=True)if d.get('portal_id')}
        # Planarization deliberately drops edge metadata. Recover only exact
        # positive line overlap; nearby, crossing or parallel lines do not count.
        linework=unary_union([shape(d['geometry'])for _,_,d in tree.edges(data=True)if d.get('geometry')])
        selected.update(g['id']for g in gates if g.get('registry_eligible')and g.get('graph_usable')
            and _aligned_overlap(linework,shape(g['core_geometry']))>.001)
    selected=set(selected or [])
    known={gate['id']:gate for gate in gates}
    if not selected<=set(known) or any(not known[k].get('registry_eligible')or not known[k].get('graph_usable')for k in selected):
        raise ValueError('PROJECT_PORTAL_UNADMITTED_SELECTION')
    if selected and not shared_entry_enabled(policy):raise ValueError('SHARED_BOUNDARY_ENTRY_DISABLED')
    maximum=min(2,maximum_shared_entries(policy,default=2))
    if any(value>maximum for value in physical_entry_counts(gates,selected).values()):
        raise ValueError('PROJECT_PORTAL_ENTRY_QUOTA_EXCEEDED')
    base=policy.get('_portal_base_public',policy['public_allowed'])
    cores=unary_union([shape(known[k]['core_geometry'])for k in sorted(selected)])
    value=dict(policy,_portal_base_public=base,_authorized_portal_cores=cores,
        public_allowed=base.union(cores)if selected else base,_entry_cache={},_private_allowed_cache={})
    value[QUOTA]=maximum;value['_prepared_allowed']=prep(value['public_allowed'])
    value['_selected_project_portal_ids']=sorted(selected)
    return value


def _portfolio_inventory(gates):
    eligible={}
    for gate in gates:
        if gate['id']in eligible:raise ValueError('PROJECT_PORTAL_DUPLICATE_PORTFOLIO_ID')
        if gate.get('registry_eligible')and gate.get('graph_usable'):eligible[gate['id']]=gate
    internal={key for key,g in eligible.items()if g.get('quota_role')in {'INTERNAL_SHARED_BOUNDARY','VISIBLE_PUBLIC_OPENING'}}
    external={key:g for key,g in eligible.items()if key not in internal}
    return eligible,internal,external


def portal_subsets(gates,maximum=2,maximum_portfolios=32):
    """Bounded, deterministic external-entry candidate portfolios; no solving.

    Invoke only after the unrestricted tree fails its physical-entry quota.
    All internal/public-opening candidates remain available. A chosen physical
    identity includes every source fragment bearing that identity in its group.
    The cap is a search bound and makes no optimality claim.
    """
    if type(maximum)is not int or not 1<=maximum<=2 or type(maximum_portfolios)is not int or not 1<=maximum_portfolios<=32:
        raise ValueError('PROJECT_PORTAL_SUBSET_QUOTA_OR_SEARCH_BOUND_INVALID')
    _,internal,external=_portfolio_inventory(gates)
    groups={}
    for key,gate in external.items():
        groups.setdefault(gate['group_id'],{}).setdefault(gate.get('physical_entry_id',key),[]).append(key)
    ordered=[(group,groups[group],sorted(groups[group],key=str))for group in sorted(groups,key=str)]
    total=math.prod(math.comb(len(identities),min(maximum,len(identities)))for _,_,identities in ordered)
    portfolios=[]
    # Explicit iterator stack stays bounded even with many independent groups;
    # never materialize the combinations/cartesian product of a large project.
    choices=[None]*len(ordered);stack=[];index=0
    if ordered:stack=[iter(combinations(ordered[0][2],min(maximum,len(ordered[0][2]))))]
    else:portfolios=[dict(id='PORTAL_SUBSET_001',allowed_external_ids=[],physical_entry_ids_by_group={})]
    while stack and len(portfolios)<maximum_portfolios:
        try:choices[index]=next(stack[index])
        except StopIteration:stack.pop();index-=1;continue
        if index<len(ordered)-1:
            index+=1;identities=ordered[index][2];stack.append(iter(combinations(identities,min(maximum,len(identities)))));continue
        allowed=sorted([key for (_,identities,_),chosen in zip(ordered,choices)for physical in chosen for key in identities[physical]],key=str)
        portfolios.append(dict(id=f'PORTAL_SUBSET_{len(portfolios)+1:03}',allowed_external_ids=allowed,
            physical_entry_ids_by_group={group:list(chosen)for (group,_,_),chosen in zip(ordered,choices)}))
    return dict(portfolios=portfolios,always_allowed_portal_ids=sorted(internal,key=str),
        audit=dict(total_possible_portfolios=total,generated_portfolios=len(portfolios),maximum_portfolios=maximum_portfolios,
            maximum_external_entries_per_group=maximum,bounded=len(portfolios)<total,optimality_claimed=False,
            selection_basis='DETERMINISTIC_LEXICOGRAPHIC_PHYSICAL_IDENTITIES',
            internal_and_visible_candidates_always_kept=True,solver_invoked=False))


def restrict_portal_graph(graph, options, gates, allowed_external_ids):
    """Return a candidate graph/options without moving or inventing any route.

    Only owned, excluded external portal nodes may be removed. Ordinary and
    source-fixed nodes remain, including disconnected unused ground islands.
    Entry options are restricted to admitted IDs and the genuine root component.
    Missing required entry choices return fatal reasons instead of new routes.
    """
    if graph.is_directed():raise ValueError('PROJECT_PORTAL_UNDIRECTED_PORTFOLIO_GRAPH_REQUIRED')
    eligible,internal,external=_portfolio_inventory(gates);allowed=set(allowed_external_ids)
    if not allowed<=set(external):raise ValueError('PROJECT_PORTAL_UNKNOWN_OR_INELIGIBLE_EXTERNAL_SUBSET')
    selected=internal|allowed;excluded=set(external)-allowed
    reasons=[];removed=[];result=graph.copy()
    for node,data in graph.nodes(data=True):
        if not data.get('project_portal_owned'):continue
        portal=data.get('portal_id')
        if portal not in eligible:
            reasons.append(dict(reason='PROJECT_PORTAL_UNADMITTED_OWNED_NODE',node=node,fatal=True));continue
        if portal not in excluded:continue
        if node=='root'or any(data.get(key)for key in ('source_fixed','fixed_source','is_source_fixed')):
            reasons.append(dict(reason='PROJECT_PORTAL_EXCLUDED_NODE_IS_SOURCE_FIXED',node=node,fatal=True));continue
        removed.append(node)
    result.remove_nodes_from(removed)
    for a,b,data in result.edges(data=True):
        if data.get('portal_id')in excluded:
            reasons.append(dict(reason='PROJECT_PORTAL_EXCLUDED_EDGE_HAS_NO_REMOVABLE_OWNED_NODE',edge=[a,b],fatal=True))
    if 'root'in result:root=set(nx.node_connected_component(result,'root'))
    else:root=set();reasons.append(dict(reason='PROJECT_PORTAL_ROOT_MISSING',fatal=True))
    unreachable=set(result)-root
    if unreachable:reasons.append(dict(reason='PROJECT_PORTAL_DISCONNECTED_PUBLIC_COMPONENTS_RETAINED',
        nodes=len(unreachable),fatal=False))
    filtered={};dropped=0
    for building,rows in options.items():
        kept=[]
        for row in rows:
            portal=row.get('portal_id');needs_portal=bool(row.get('requires_selected_portal')or portal is not None)
            node=row.get('node')
            if node not in root or needs_portal and portal not in selected:
                dropped+=1;continue
            kept.append(deepcopy(row))
        filtered[building]=kept
        if not kept:reasons.append(dict(reason='PROJECT_PORTAL_MISSING_ENTRY',building=building,fatal=True))
    return dict(graph=result,options=filtered,feasible=not any(row['fatal']for row in reasons),reasons=reasons,
        allowed_external_ids=sorted(allowed,key=str),audit=dict(removed_candidate_nodes=sorted(removed,key=str),
            removed_candidate_node_count=len(removed),dropped_entry_options=dropped,
            unreachable_nodes=sorted(unreachable,key=str),root_component_nodes=sorted(root,key=str),
            source_fixed_points_moved=False,ordinary_ground_nodes_removed=False,new_routes_added=False))
