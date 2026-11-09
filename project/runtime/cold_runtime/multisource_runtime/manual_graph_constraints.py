"""Exact manual graph constraints shared by portable Plan and EJA solvers.

ADD proposes candidates only. No drawn line authorizes building/road traversal.
BLOCK forbids exact intersection, including touching, without a width buffer.
"""
from entry_quota import active_shared_entries, maximum_shared_entries, portfolio_variant, entry_can_be_selected, physical_entry_counts, counted_entry
from shared_entry_policy import shared_entry_constraints, public_shared_entry_allowed
from copy import deepcopy
from shapely.geometry import shape,Point,LineString,mapping
from shapely.ops import unary_union,transform
from pyproj import CRS,Transformer


def constraints_from_record(record):
    revision=record.get('manual_revision',{})
    add=deepcopy(revision.get('passage_add_candidates',[]));blocks=deepcopy(revision.get('passage_blocks',[]))
    try:
        if (add or blocks)and not record.get('crs'):raise ValueError('CRS_REQUIRED')
        metric=CRS.from_user_input(record.get('crs','EPSG:32629'))
        if not metric.is_projected or len(metric.axis_info)<2 or any(abs(a.unit_conversion_factor-1.)>1e-9 for a in metric.axis_info[:2]):raise ValueError('PROJECTED_METRES_REQUIRED')
    except (ValueError,TypeError):raise ValueError('MANUAL_PASSAGE_METRIC_CRS_REQUIRED')
    for action,rows in [('ADD',add),('BLOCK',blocks)]:
        for f in rows:
            g=shape(f['geometry'])
            if g.geom_type!='LineString' or not g.is_simple or g.is_empty or g.length<=0 or f['properties'].get('action')!=action:raise ValueError('INVALID_MANUAL_PASSAGE_'+action)
    return dict(revision_id=revision.get('revision_id'),metric_crs=metric.to_string(),adds=add,blocks=blocks,block_geometry=unary_union([shape(f['geometry']) for f in blocks]),
        shared_entry=shared_entry_constraints(record),
        changed_building_codes=revision.get('ledger',{}).get('changed_building_codes',[]),requires_fresh_source_portal_admission=revision.get('ledger',{}).get('shared_core_revalidation_required',False))


def manual_allowed(geometry,constraints):
    if not constraints['blocks']:return True
    return not geometry.intersects(constraints['block_geometry'])


def public_manual_allowed(geometry,constraints):
    return manual_allowed(geometry,constraints) and public_shared_entry_allowed(geometry,constraints['shared_entry'])


def filter_manual_graph(graph,record):
    constraints=constraints_from_record(record)
    rejected=[(a,b) for a,b,d in graph.edges(data=True) if not manual_allowed(shape(d['geometry']),constraints)
              or not d.get('private_building') and not public_manual_allowed(shape(d['geometry']),constraints)]
    graph.remove_edges_from(rejected)
    return dict(rejected_edges=len(rejected),revision_id=constraints['revision_id'],buffer_added_m=0)


def manual_portal_evidence_current(owners,policy,source_roofs):
    changed=set(policy.get('_manual_graph_constraints',{}).get('changed_building_codes',[]))
    return all(owner not in changed or owner in source_roofs and source_roofs[owner].equals(policy['buildings'][owner]) for owner in owners)


def bind_manual_policy(policy,record):
    policy['_manual_graph_constraints']=constraints_from_record(record)
    policy['_shared_entry_constraints']=policy['_manual_graph_constraints']['shared_entry']
    policy['allow_shared_boundary_entry']=policy['_shared_entry_constraints']['allow_shared_boundary_entry']
    policy['maximum_shared_boundary_entries_per_group']=active_shared_entries(record)
    return policy


def install_manual_hooks(reviewed,record):
    """Install once per worker, before engine modules bind imported predicates."""
    c=constraints_from_record(record)
    natives=getattr(reviewed,'_manual_native_hooks',None)
    if natives is None:
        natives={name:getattr(reviewed,name) for name in ('admit_surfaces','road_policy','road_route_allowed','entry_line')};reviewed._manual_native_hooks=natives
    def admit(record,**kwargs):
        policy=natives['admit_surfaces'](record,**kwargs)
        policy['_manual_graph_constraints']=constraints_from_record(record) if record.get('manual_revision') else c
        policy['_shared_entry_constraints']=policy['_manual_graph_constraints']['shared_entry']
        policy['allow_shared_boundary_entry']=policy['_shared_entry_constraints']['allow_shared_boundary_entry']
        policy['maximum_shared_boundary_entries_per_group']=active_shared_entries(record)
        return policy
    def road_policy(*args,**kwargs):
        road=natives['road_policy'](*args,**kwargs);road['_manual_graph_constraints']=c;return road
    def road_allowed(line,road,*args,**kwargs):
        return manual_allowed(line,road.get('_manual_graph_constraints',c)) and natives['road_route_allowed'](line,road,*args,**kwargs)
    def entry(start,target,owner,policy,*args,**kwargs):
        constraints=policy.get('_manual_graph_constraints',c)
        if not manual_allowed(start,constraints) or not manual_allowed(target,constraints):return None
        line=natives['entry_line'](start,target,owner,policy,*args,**kwargs)
        return line if line is not None and manual_allowed(line,constraints) else None
    reviewed.admit_surfaces=admit;reviewed.road_policy=road_policy;reviewed.road_route_allowed=road_allowed;reviewed.entry_line=entry
    return c


def inject_manual_vertices(points,policy,road,road_allowed):
    constraints=policy.get('_manual_graph_constraints',constraints_from_record({}));rows=[];accepted=[]
    for f in constraints['adds']:
        line=shape(f['geometry']);props=f['properties'];code=props['CODE'];reason=None
        if not manual_allowed(line,constraints):reason='ADD_CONFLICTS_WITH_BLOCK'
        elif not public_shared_entry_allowed(line,constraints['shared_entry']):reason='SHARED_BOUNDARY_ENTRY_DISABLED'
        elif not policy['scope'].covers(line):reason='ADD_OUTSIDE_SCOPE'
        elif not policy['public_allowed'].covers(line):reason='FRESH_SOURCE_PORTAL_ADMISSION_REQUIRED' if props.get('manual_shared_boundary_candidates') else 'ADD_OUTSIDE_EXACT_PUBLIC_GROUND'
        elif road.get('core') is not None and any(road['core'].contains(Point(xy)) for xy in line.coords):reason='ADD_VERTEX_INSIDE_ROAD_CORE'
        elif not road_allowed(line,road):reason='ADD_ROAD_POLICY_FAILURE'
        if reason:rows.append(dict(code=code,status='REJECTED',reason=reason));continue
        names=[]
        for i,xy in enumerate(line.coords):
            name=f'manual:{code}:{i}';points[name]=Point(xy);names.append(name)
        accepted.append(dict(feature=f,nodes=names));rows.append(dict(code=code,status='CANDIDATE',candidate_only=True,selected=False,vertices=len(names)))
    policy['_manual_admitted_adds']=accepted
    ledger=dict(revision_id=constraints['revision_id'],accepted=len(accepted),rejected=len(rows)-len(accepted),rows=rows,block_count=len(constraints['blocks']),buffer_added_m=0)
    policy['_manual_graph_ledger']=ledger
    return ledger


def attach_manual_candidates(graph,points,policy,road,road_allowed,*,support_cost=None):
    constraints=policy.get('_manual_graph_constraints',constraints_from_record({}));added=0
    for row in policy.get('_manual_admitted_adds',[]):
        f=row['feature'];names=row['nodes']
        for name in names:
            if name not in graph:graph.add_node(name,geometry=mapping(points[name]),support_cost_mad=support_cost(points[name]) if support_cost else 6000.)
        for a,b in zip(names,names[1:]):
            line=LineString([points[a],points[b]])
            if line.length<=0 or not public_manual_allowed(line,constraints) or not policy['public_allowed'].covers(line) or not road_allowed(line,road):continue
            graph.add_edge(a,b,geometry=mapping(line),length_m=line.length,source_id='USER_MANUAL_ADD_CANDIDATE',manual_candidate_id=f['properties']['CODE'],manual_shared_boundary_candidates=deepcopy(f['properties'].get('manual_shared_boundary_candidates',[])),candidate_only=True,selected=False)
            added+=1
    return dict(candidate_segments_added=added,forced_selected_segments=0)


def require_manual_quota(selected_edges,maximum_per_group=3):
    groups={}
    for item in selected_edges:
        data=item[2] if isinstance(item,tuple) and len(item)==3 else item;data=data.get('properties',data)
        if data.get('quota_role') in {'INTERNAL_SHARED_BOUNDARY','VISIBLE_PUBLIC_OPENING'}:continue
        entries=list(data.get('manual_shared_boundary_candidates',[]))
        if data.get('portal_group') and data.get('portal_id'):entries.append(dict(group_id=data['portal_group'],physical_entry_id=data['portal_id']))
        for entry in entries:
            if entry.get('quota_role') in {'INTERNAL_SHARED_BOUNDARY','VISIBLE_PUBLIC_OPENING'}:continue
            groups.setdefault(entry['group_id'],set()).add(entry['physical_entry_id'])
    counts={g:len(ids) for g,ids in groups.items()}
    if any(n>maximum_per_group for n in counts.values()):raise ValueError('MANUAL_SHARED_ENTRY_QUOTA:'+str(counts))
    return dict(status='PASS',counts=counts,maximum_per_group=maximum_per_group)


def require_manual_package(package,record,*,selected_edges=(),automatic_portals=()):
    import hashlib,json
    c=constraints_from_record(record);project=Transformer.from_crs(package['crs'],c['metric_crs'],always_xy=True).transform
    lines=[];failures=[]
    for layer in ('CABLE','INFRASTRUCTURE'):
        for row in package['layers'].get(layer,[]):
            line=transform(project,shape(row['geometry']));lines.append(line)
            if not manual_allowed(line,c):failures.append(dict(layer=layer,code=row.get('properties',{}).get('CODE')))
    if failures:raise ValueError('MANUAL_BLOCK_INTERSECTION:'+str(failures))
    selected_edges=list(selected_edges)
    for item in selected_edges:
        data=item[2] if isinstance(item,tuple) and len(item)==3 else item
        if data.get('geometry') and not data.get('private_building') and not public_shared_entry_allowed(shape(data['geometry']),c['shared_entry']):
            raise ValueError('SHARED_BOUNDARY_ENTRY_DISABLED:FINAL_PUBLIC_EDGE')
    private=[shape(data['geometry']) for item in selected_edges
             for data in [item[2] if isinstance(item,tuple) and len(item)==3 else item]
             if data.get('private_building')]
    def fixed_lines(value):
        if isinstance(value,dict):
            if value.get('geometry',{}).get('type') in {'LineString','MultiLineString'}:private.append(shape(value['geometry']))
            else:
                for child in value.values():fixed_lines(child)
        elif isinstance(value,list):
            for child in value:fixed_lines(child)
    fixed_lines(record.get('private_fixed_indoor_evidence',[]))
    # The millimetre guard only reconciles round-trip CRS arithmetic on known
    # private lines; it neither opens public ground nor creates a corridor.
    private_mask=unary_union(private).buffer(.001)
    public_lines=[line.difference(private_mask) for line in lines]
    if any(not public_shared_entry_allowed(line,c['shared_entry']) for line in public_lines):
        raise ValueError('SHARED_BOUNDARY_ENTRY_DISABLED:FINAL_PUBLIC_GEOMETRY')
    union=unary_union(lines);selected=list(selected_edges)
    for f in c['adds']:
        entries=[]
        for entry in f['properties'].get('manual_shared_boundary_candidates',[]):
            core=entry.get('exact_shared_boundary')
            if core and union.intersection(shape(core)).length>.001:
                entry=deepcopy(entry)
                for gate in automatic_portals:
                    geometry=gate.get('quota_geometry') or gate.get('core_geometry')
                    if gate['group_id']==entry['group_id'] and geometry and shape(core).equals(shape(geometry)):
                        entry['physical_entry_id']=gate.get('physical_entry_id',gate['id']);break
                entries.append(entry)
        if entries:selected.append(dict(manual_shared_boundary_candidates=entries))
    for gate in automatic_portals:
        if gate.get('registry_eligible') is False or gate.get('graph_usable') is False:continue
        if gate.get('quota_role') in {'INTERNAL_SHARED_BOUNDARY','VISIBLE_PUBLIC_OPENING'}:continue
        geometry=gate.get('quota_geometry') or gate.get('core_geometry') or dict(type='LineString',coordinates=gate['coordinates'])
        core=shape(geometry)
        if union.intersection(core).length>.001:selected.append(dict(portal_group=gate['group_id'],portal_id=gate.get('physical_entry_id',gate['id'])))
    quota=require_manual_quota(selected,maximum_per_group=active_shared_entries(record,default=2 if str(record.get('project_id','')).upper().startswith('EJA') else 3))
    digest=lambda value:hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf8')).hexdigest()
    route_geometry={layer:[row['geometry'] for row in package['layers'].get(layer,[])] for layer in ('CABLE','INFRASTRUCTURE')}
    from pathlib import Path
    return dict(status='PASS',revision_id=c['revision_id'],manual_constraint_sha256=digest(record.get('manual_revision',{})),checked_route_geometry_sha256=digest(route_geometry),validator_module_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),block_count=len(c['blocks']),checked_lines=len(lines),shared_entry_quota=quota,allow_shared_boundary_entry=c['shared_entry']['allow_shared_boundary_entry'],buffer_added_m=0)
