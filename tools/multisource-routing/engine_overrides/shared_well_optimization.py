"""Bounded joint well/pipe choices with a retained, priced baseline.

This is exhaustive only over the declared finite anchored partition pool.
Local line regularization is a separate bounded heuristic. Neither stage is a
continuous-space optimum or a confirmed installation/capacity specification.
"""
from collections import Counter,defaultdict
from copy import deepcopy
from itertools import product
import math
import time

import networkx as nx
from pyproj import Transformer
from shapely.affinity import translate
from shapely.errors import ShapelyError
from shapely.geometry import Point,LineString,mapping,shape,GeometryCollection
from shapely.ops import transform,unary_union,substring
from shapely.strtree import STRtree

from .construction_alignment import regularize_line,bend_count
from .design_field_convergence import enrich_design_fields,validate_field_convergence
from .design_service_zones import validate_service_zones
from .boite_support_semantics import validate_boite_support_semantics
from .template_design_identity import remap_design_references
from ..scene.models import fingerprint

TOL=1e-4
PRICES={1:16.,12:22.,24:28.,48:40.,72:52.,144:88.,288:160.}
POINT_PRICES={'CHAMBRE':6000.,'IMMEUBLE':150.,'ANCRAGE FACADE':100.}


def _g(value):return shape(value) if isinstance(value,dict) else value


def immutable_indoor_sidecar(package,metric):
    """A projection of verified fixed routes, never extra physical facilities."""
    if not package.get('fixed_indoor_contract'):return None
    from .fixed_indoor_contract import validate_fixed_indoor_contract
    checked=validate_fixed_indoor_contract(package)
    members=set(checked['minimum_fibres']);carriers={r['carrier_code']for r in package['fixed_indoor_contract']['links']}
    index={layer:{r['properties']['CODE']:r for r in package['layers'][layer]}for layer in('PTECH','IMB','BOITE','CABLE','INFRASTRUCTURE')}
    models={(r['layer'],r['code']):r['model_id']for r in package['relationships']['model_codes']}
    paths=package['association_expectations']['cable_paths']
    if any(code not in members and carriers.intersection(keys)for code,keys in paths.items()):raise ValueError('SHARED_WELL_FIXED_CARRIER_HAS_UNDECLARED_CABLE')
    project=Transformer.from_crs(package['crs'],metric,always_xy=True).transform
    links=[];protected=set()
    for code in sorted(carriers):
        row=index['INFRASTRUCTURE'][code];p=row['properties'];ends=[]
        declared=next(r for r in package['fixed_indoor_contract']['links']if r['carrier_code']==code)
        expected_a=index['BOITE'][declared['from_code']]['properties']['CODE_PTC']
        expected_b=declared['to_code']if declared['to_code']in checked['terminal_imb_codes']else index['BOITE'][declared['to_code']]['properties']['CODE_PTC']
        if (p['ORIGINE'],p['EXTREMITE'])!=(expected_a,expected_b):raise ValueError('SHARED_WELL_FIXED_CARRIER_TYPED_ENDPOINT')
        for endpoint in(p['ORIGINE'],p['EXTREMITE']):
            if endpoint in index['PTECH']:
                key=models['PTECH',endpoint];protected.add(key);ends.append(key)
            elif endpoint in checked['terminal_imb_codes']and('IMB',endpoint)in models:
                ends.append(('IMB',models['IMB',endpoint]))
            else:raise ValueError('SHARED_WELL_UNKNOWN_FIXED_TYPED_ENDPOINT')
        line=transform(project,_g(row['geometry']))
        links.append(dict(link_id=models['INFRASTRUCTURE',code],from_id=ends[0],to_id=ends[1],geometry=mapping(line),
            length_m=line.length,installation_mode=p['TYPE'],source_carriers=[dict(parent_code=code)]))
    return dict(version='1',cables={code:deepcopy(index['CABLE'][code])for code in sorted(members)},
        infrastructure={code:deepcopy(index['INFRASTRUCTURE'][code])for code in sorted(carriers)},
        paths={code:deepcopy(paths[code])for code in sorted(members)},
        relations=[deepcopy(r)for r in package['relationships']['cable_infrastructure']if r['cable_code']in members],
        links=links,protected_point_ids=sorted(protected),source_contract_digest=fingerprint(dict(
            contract=package['fixed_indoor_contract'],inventory=package['fixed_indoor_source_inventory'])),
        actual_ptech_only=True,additional_physical_facilities=0)


def _validated_indoor_sidecar(package,physical):
    sidecar=physical.get('fixed_indoor_sidecar')
    if sidecar is None:return None
    expected=immutable_indoor_sidecar(package,physical['metric_crs'])
    if expected is None or fingerprint(sidecar)!=fingerprint(expected):raise ValueError('SHARED_WELL_FIXED_INDOOR_SIDECAR_CHANGED')
    return sidecar


def _support(point,points):
    rows=sorted((point.distance(_g(row['geometry'])),key) for key,row in points.items())
    if not rows or rows[0][0]>TOL or (len(rows)>1 and abs(rows[1][0]-rows[0][0])<1e-8):
        raise ValueError('SHARED_WELL_DEVICE_SUPPORT')
    return rows[0][1]


def _routes(package,physical):
    support_geometries=None
    def _support(point,points):
        nonlocal support_geometries
        if support_geometries is None:
            support_geometries={key:_g(row['geometry'])for key,row in points.items()}
        rows=sorted((point.distance(geometry),key)for key,geometry in support_geometries.items())
        if not rows or rows[0][0]>TOL or (len(rows)>1 and abs(rows[1][0]-rows[0][0])<1e-8):
            raise ValueError('SHARED_WELL_DEVICE_SUPPORT')
        return rows[0][1]
    sidecar=_validated_indoor_sidecar(package,physical)
    models={(r['layer'],r['code']):r['model_id'] for r in package['relationships']['model_codes']}
    grouped=defaultdict(list)
    for row in package['relationships']['cable_infrastructure']:grouped[row['cable_code']].append(row)
    project=Transformer.from_crs(package['crs'],physical['metric_crs'],always_xy=True).transform
    devices={r['properties']['CODE']:r for layer in ('SITE','BOITE') for r in package['layers'][layer]}
    result={}
    for row in package['layers']['CABLE']:
        if sidecar is not None and row['properties']['CODE']in sidecar['cables']:
            props=row['properties'];result[props['CODE']]=dict(keys=[],start=None,end=None,
                capacity=props['CAPACITE'],old_length=props['LONGUEUR'],immutable_indoor=True)
            continue
        p=row['properties'];code=p['CODE']
        if row['geometry'] is None:raise ValueError('SHARED_WELL_SCOPE_REQUIRES_MEASURED_EXTERNAL_CABLES')
        keys=[models['INFRASTRUCTURE',r['infrastructure_code']] for r in sorted(grouped[code],key=lambda r:r['order'])]
        if not keys:raise ValueError('SHARED_WELL_PARENT_CABLE_PATH')
        result[code]=dict(keys=keys,start=_support(transform(project,_g(devices[p['ORIGINE']]['geometry'])),physical['points']),
            end=_support(transform(project,_g(devices[p['EXTREMITE']]['geometry'])),physical['points']),
            capacity=p['CAPACITE'],old_length=p['LONGUEUR'])
    return result


def _route_line(route,links,aliases,link_aliases):
    cursor=aliases[route['start']];coords=[]
    for old in route['keys']:
        key=link_aliases[old]
        if key is None:continue
        row=links[key];xy=list(_g(row['geometry']).coords)
        if row['from_id']==cursor:cursor=row['to_id']
        elif row['to_id']==cursor:cursor=row['from_id'];xy.reverse()
        else:raise ValueError('SHARED_WELL_OPTICAL_PATH_INCIDENCE')
        if coords and Point(coords[-1]).distance(Point(xy[0]))>TOL:raise ValueError('SHARED_WELL_OPTICAL_PATH_GAP')
        coords.extend(xy if not coords else xy[1:])
    if not coords or cursor!=aliases[route['end']]:raise ValueError('SHARED_WELL_ZERO_OPTICAL_PATH_REQUIRES_REVIEW')
    line=LineString(coords)
    if line.length<=TOL or not line.is_simple:raise ValueError('SHARED_WELL_ZERO_OR_LOOPING_OPTICAL_PATH')
    return line


def _partitions(items):
    if not items:yield [];return
    first,*rest=items
    for groups in _partitions(rest):
        yield [[first]]+[list(g) for g in groups]
        for index in range(len(groups)):
            answer=[list(g) for g in groups];answer[index]=[first]+answer[index];yield answer


def _safe_geometry(line,allowed,roofs,*,before=None):
    if line.is_empty or not line.is_valid or not line.is_simple:return False
    origin=allowed.bounds[:2]
    if not translate(allowed,-origin[0],-origin[1]).buffer(TOL).covers(translate(line,-origin[0],-origin[1])):return False
    new_part=line.difference(before.buffer(TOL)) if before is not None else line
    return all(new_part.intersection(roof.buffer(-TOL)).is_empty for roof in roofs if line.envelope.intersects(roof.envelope))


def _new_contacts(candidate,parent):
    """Reject introduced intersections without a declared shared endpoint."""
    current=candidate['links'];before={r['link_id']:r for r in parent['links']}
    if parent.get('fixed_indoor_sidecar')is not None:
        if fingerprint(candidate.get('fixed_indoor_sidecar'))!=fingerprint(parent['fixed_indoor_sidecar']):return False
        current=[*current,*parent['fixed_indoor_sidecar']['links']]
        before.update({r['link_id']:r for r in parent['fixed_indoor_sidecar']['links']})
    changed={k for k,row in before.items() if any(r['link_id']==k and r['geometry']!=row['geometry'] for r in current)}
    for i,a in enumerate(current):
        for b in current[i+1:]:
            if a['link_id'] not in changed and b['link_id'] not in changed:continue
            intersection=_g(a['geometry']).intersection(_g(b['geometry']))
            if intersection.is_empty:continue
            allowed=_g(before[a['link_id']]['geometry']).intersection(_g(before[b['link_id']]['geometry']))
            shared=set((a['from_id'],a['to_id']))&set((b['from_id'],b['to_id']))
            contacts=[_g(candidate['points'][k]['geometry']) for k in shared]
            if not allowed.is_empty:contacts.append(allowed)
            if not contacts or not unary_union(contacts).buffer(TOL).covers(intersection):return False
    return True


def _local_pipe(old,start,end,moved_start,moved_end,allowed,roofs,maxspan):
    """Finite entrance connectors retain the distant source entry tails."""
    original=_g(old['geometry']);length=original.length
    offsets=sorted({.5,1.,2.,4.,min(4.,length/3.)})
    starts=[0.]+[d for d in offsets if d<length-TOL] if moved_start else [0.]
    ends=[0.]+[d for d in offsets if d<length-TOL] if moved_end else [0.]
    options=[]
    for left,right in product(starts,ends):
        if left+right>=length-TOL:continue
        xy=list(substring(original,left,length-right).coords)
        if moved_start:xy=[start]+(xy if left>0 else xy[1:])
        if moved_end:xy=(xy if right>0 else xy[:-1])+[end]
        xy=[value for index,value in enumerate(xy) if index==0 or value!=xy[index-1]]
        if len(xy)<2:continue
        line=LineString(xy)
        if not line.is_simple or not line.is_valid or line.length>maxspan+TOL:continue
        chords=[]
        if moved_start:chords.append(LineString(xy[:2]))
        if moved_end:chords.append(LineString(xy[-2:]))
        if all(_safe_geometry(chord,allowed,roofs,before=original) for chord in chords):
            options.append((line.length,len(xy),line.wkb_hex,line,left,right))
    if not options:raise ValueError('SHARED_WELL_UNSAFE_LOCAL_CHORD:'+old['link_id'])
    _,_,_,line,left,right=min(options)
    return line,dict(start_cutback_m=left,end_cutback_m=right,
        proposal_pool_size=len(starts)*len(ends),feasible_local_options=len(options),
        distant_parent_entry_tail_preserved=True)


def _quote(candidate,parent,routes,fixed_costs):
    meta=candidate['shared_well_optimization'];links={r['link_id']:r for r in candidate['links']};changed=set(meta['changed_links']);cable=0.;length=0.
    for route in routes.values():
        affected=any(meta['link_aliases'][key] is None or key in changed for key in route['keys'])
        measured=_route_line(route,links,meta['point_aliases'],meta['link_aliases']).length if affected else route['old_length']
        length+=measured;cable+=measured*PRICES[route['capacity']]
    point_cost=sum(POINT_PRICES[row['type']] for row in candidate['points'].values())
    civil=unary_union([_g(r['geometry']) for r in candidate['links']]).length
    components=dict(civil=civil*340.,ptech=point_cost,cable=cable,**fixed_costs)
    return dict(cost_components=components,total_mad_ht=1.1*sum(components.values()),
        line_excluding_pm_mad_ht=1.1*sum(v for k,v in components.items() if k!='pm'),
        cable_m=length,civil_m=civil,length_objective_m=length+civil,point_count=len(candidate['points']),
        chamber_count=sum(row['type']=='CHAMBRE' for row in candidate['points'].values()))


def objective_key(quote, mode):
    """Length ranking never reads prices; exact ties retain enumeration order."""
    if mode == 'LENGTH':
        return quote['length_objective_m'], quote['point_count']
    if mode == 'COST':
        return quote['total_mad_ht'], quote['length_objective_m'], quote['point_count']
    raise ValueError('SHARED_WELL_OBJECTIVE_MODE')


def optimize_shared_wells(parent_physical,parent_package,*,roofs,pavement,allowed_context=None,
        mode='COST',max_distance_m=8.,priority_distance_m=5.,max_route_offset_m=.5,
        fixed_costs=None,max_enumerations=20000,straighten=True,review_groups=None,deadline_at=None):
    """Select a nonworse feasible finite partition, then bounded safe chords.

    ``review_groups`` limits partitioning to explicit disjoint chamber pairs;
    None preserves the normal component pool and [] retains the baseline.
    ``deadline_at`` optionally bounds enumeration and straightening boundaries.
    """
    started=time.monotonic()
    if mode not in {'COST','LENGTH'} or not 0<priority_distance_m<=max_distance_m<=8.:
        raise ValueError('SHARED_WELL_DECLARED_REVIEW_BOUND')
    validate_field_convergence(parent_package)
    points=parent_physical['points'];oldlinks={r['link_id']:r for r in parent_physical['links']};routes=_routes(parent_package,parent_physical)
    metric=parent_physical['metric_crs'];project=Transformer.from_crs(parent_package['crs'],metric,always_xy=True).transform
    protected={_support(transform(project,_g(r['geometry'])),points) for r in parent_package['layers']['SITE']}
    protected|={_support(transform(project,_g(r['geometry'])),points) for r in parent_package['layers']['BOITE'] if r['properties']['TYPE']=='PBO'}
    if parent_physical.get('fixed_indoor_sidecar')is not None:
        sidecar=_validated_indoor_sidecar(parent_package,parent_physical)
        protected.update(sidecar['protected_point_ids'])
    bpes={_support(transform(project,_g(r['geometry'])),points) for r in parent_package['layers']['BOITE'] if r['properties']['TYPE']=='BPE'}
    chamber={k for k,row in points.items() if row['type']=='CHAMBRE'};near=nx.Graph();near.add_nodes_from(chamber);pairs=[]
    for i,a in enumerate(sorted(chamber)):
        for b in sorted(chamber)[i+1:]:
            distance=_g(points[a]['geometry']).distance(_g(points[b]['geometry']))
            if distance<=max_distance_m:near.add_edge(a,b);pairs.append(dict(a=a,b=b,distance_m=distance,priority=distance<=priority_distance_m))
    components=sorted((sorted(c) for c in nx.connected_components(near) if len(c)>1),key=lambda c:(min(_g(points[a]['geometry']).distance(_g(points[b]['geometry'])) for i,a in enumerate(c) for b in c[i+1:]),c))
    if review_groups is not None:
        scoped=[];seen=set()
        for group in review_groups:
            if isinstance(group,(str,bytes)):raise ValueError('SHARED_WELL_REVIEW_GROUP_PAIR')
            group=list(group)
            if len(group)!=2 or len(set(group))!=2 or not set(group)<=chamber or seen&set(group):
                raise ValueError('SHARED_WELL_REVIEW_GROUP_PAIR')
            if _g(points[group[0]]['geometry']).distance(_g(points[group[1]]['geometry']))>max_distance_m:
                raise ValueError('SHARED_WELL_REVIEW_GROUP_DISTANCE')
            seen.update(group);scoped.append(sorted(group))
        components=sorted(scoped)
    physical_graph=nx.Graph();physical_graph.add_nodes_from(points)
    physical_graph.add_edges_from((r['from_id'],r['to_id']) for r in oldlinks.values() if r['length_m']<=max_distance_m+TOL)
    roof_values=[_g(g) for g in (roofs.values() if isinstance(roofs,dict) else roofs)]
    source_union=unary_union([_g(r['geometry']) for r in oldlinks.values()])
    allowed=_g(allowed_context) if allowed_context is not None else source_union.buffer(max_route_offset_m)
    if pavement is not None:allowed=allowed.union(_g(pavement))
    choices=[]
    for component in components:
        options=[]
        if len(component)>8:options=[[]]
        else:
            for partition in _partitions(component):
                anchor_lists=[];valid=True
                for group in partition:
                    if len(group)==1:anchor_lists.append([group[0]]);continue
                    if not nx.is_connected(physical_graph.subgraph(group)):valid=False;break
                    if max(_g(points[a]['geometry']).distance(_g(points[b]['geometry'])) for a in group for b in group)>max_distance_m+TOL:valid=False;break
                    fixed=set(group)&protected
                    if len(fixed)>1:valid=False;break
                    # A planned BPE may move. It ranks first only when the
                    # actual objective ties; it does not restrict the pool.
                    anchors=sorted(fixed or set(group),key=lambda key:(key not in bpes,key))
                    if not fixed:
                        # Bounded physical junction candidates, witnessed by a
                        # common existing vertex of two external approaches.
                        vertices=defaultdict(list)
                        for link in oldlinks.values():
                            if (link['from_id'] in group)+(link['to_id'] in group)!=1:continue
                            for xy in _g(link['geometry']).coords:
                                if all(Point(xy).distance(_g(points[k]['geometry']))<=max_distance_m for k in group):
                                    vertices[(round(xy[0],7),round(xy[1],7))].append((link['link_id'],tuple(xy)))
                        for values in vertices.values():
                            xy=values[0][1];point=Point(xy)
                            if len({value[0] for value in values})<2 or any(point.distance(_g(points[k]['geometry']))<=TOL for k in group):continue
                            if not _safe_geometry(point,allowed,roof_values):continue
                            anchors.append(dict(id=anchors[0],geometry=mapping(point),basis='EXISTING_PARENT_PIPE_VERTEX',source_link_ids=sorted({v[0] for v in values})))
                    anchor_lists.append(anchors)
                if valid:
                    for anchors in product(*anchor_lists):options.append([(group,anchor) for group,anchor in zip(partition,anchors) if len(group)>1])
        choices.append(options)
    def construct(groups):
        aliases={k:k for k in points};clusters=[];anchor_geometries={}
        for group,anchor in groups:
            proposal=anchor if isinstance(anchor,dict) else None
            anchor=proposal['id'] if proposal else anchor
            for key in group:aliases[key]=anchor
            cluster=dict(member_ids=sorted(group),anchor_id=anchor,
                diameter_m=max(_g(points[a]['geometry']).distance(_g(points[b]['geometry'])) for a in group for b in group),
                internal_retired_link_ids=[])
            if proposal:
                anchor_geometries[anchor]=proposal['geometry'];cluster.update(anchor_before_geometry=deepcopy(points[anchor]['geometry']),
                    anchor_after_geometry=deepcopy(proposal['geometry']),anchor_candidate_basis=proposal['basis'],anchor_source_link_ids=proposal['source_link_ids'])
                cluster['point_location_source']=[dict(parent_link_id=link_id,
                    source_carriers=deepcopy(oldlinks[link_id].get('source_carriers',[])),
                    vertex_indices=[index for index,xy in enumerate(_g(oldlinks[link_id]['geometry']).coords)
                        if Point(xy).distance(_g(proposal['geometry']))<=TOL],
                    provenance_scope='DERIVED_PARENT_INFRASTRUCTURE_VERTEX_WITH_SOURCE_CARRIER_LINEAGE')
                    for link_id in proposal['source_link_ids']]
            clusters.append(cluster)
        output=deepcopy(parent_physical);output['points']={k:deepcopy(row) for k,row in points.items() if aliases[k]==k}
        for anchor,geometry in anchor_geometries.items():output['points'][anchor]['geometry']=deepcopy(geometry)
        links=[];link_aliases={};retired=[];changes={}
        for key,old in oldlinks.items():
            a,b=aliases[old['from_id']],aliases[old['to_id']]
            if a==b:
                if old['length_m']>max_distance_m+TOL:raise ValueError('SHARED_WELL_LONG_INTERNAL_PIPE_REQUIRES_REVIEW')
                link_aliases[key]=None;retired.append(deepcopy(old));continue
            row=deepcopy(old);xy=list(_g(old['geometry']).coords)
            moved_a=a!=old['from_id'] or a in anchor_geometries;moved_b=b!=old['to_id'] or b in anchor_geometries
            if moved_a:xy[0]=_g(output['points'][a]['geometry']).coords[0]
            if moved_b:xy[-1]=_g(output['points'][b]['geometry']).coords[0]
            xy=[value for index,value in enumerate(xy) if index==0 or value!=xy[index-1]]
            if len(xy)<2:raise ValueError('SHARED_WELL_COLLAPSED_EXTERNAL_LINK:'+key)
            line=LineString(xy)
            if line.length>parent_physical['policy']['max_span_m']+TOL:raise ValueError('SHARED_WELL_MAX_SPAN')
            if moved_a or moved_b:
                line,connector=_local_pipe(old,_g(output['points'][a]['geometry']).coords[0],_g(output['points'][b]['geometry']).coords[0],moved_a,moved_b,allowed,roof_values,parent_physical['policy']['max_span_m'])
                row.update(from_id=a,to_id=b,geometry=mapping(line),length_m=line.length,shared_well_parent_link_ids=[key])
                changes[key]=dict(before_geometry=deepcopy(old['geometry']),after_geometry=mapping(line),old_from_id=old['from_id'],old_to_id=old['to_id'],from_id=a,to_id=b,local_connector=connector)
            links.append(row);link_aliases[key]=key
        output['links']=links
        for cluster in clusters:cluster['internal_retired_link_ids']=[r['link_id'] for r in retired if r['from_id'] in cluster['member_ids'] and r['to_id'] in cluster['member_ids']]
        pipe_union=unary_union([_g(r['geometry']) for r in links])
        if abs(sum(r['length_m'] for r in links)-pipe_union.length)>TOL:raise ValueError('SHARED_WELL_UNNODED_PIPE_OVERLAP')
        output.update(counts=dict(Counter(r['type'] for r in output['points'].values())),civil_m=pipe_union.length,
            permission_confirmed=False,construction_grade=False,optical_splices_created=False)
        output['cost'].update(civil_base=340.*pipe_union.length,technical_points=sum(POINT_PRICES[r['type']] for r in output['points'].values()),chamber_amortization=0.)
        output['shared_well_optimization']=dict(point_aliases=aliases,link_aliases=link_aliases,clusters=clusters,
            retired_points={k:deepcopy(points[k]) for k in points if aliases[k]!=k},retired_internal_links=retired,
            changed_links=changes,parent_digest=fingerprint(parent_physical),mode=mode,
            max_distance_m=max_distance_m,max_route_offset_m=max_route_offset_m,protected_point_ids=sorted(protected),
            optical_splices_created=False,capacity_and_maintenance_specification_confirmed=False,
            multiple_boxes_per_well_permitted=True,installation_permission_confirmed=False)
        # Price evaluation also checks every surviving ordered optical path.
        quote=_quote(output,parent_physical,routes,fixed_costs or {})
        return output,quote
    baseline,baseline_quote=construct([])
    def objective(q):
        return objective_key(q,mode)
    best,best_quote=baseline,baseline_quote;rejected=Counter();evaluated=0;feasible=0;exhausted=True;choice_ledger=[]
    pool_count=math.prod(len(c) for c in choices) if choices else 1
    for combination in product(*choices) if choices else [()]:
        if deadline_at is not None and time.monotonic()>=deadline_at:raise TimeoutError('SHARED_WELL_REVIEW_DEADLINE')
        if evaluated>=max_enumerations:exhausted=False;break
        evaluated+=1;groups=[g for option in combination for g in option]
        choice=dict(groups=[dict(member_ids=sorted(group),anchor_id=anchor['id'] if isinstance(anchor,dict) else anchor,
            anchor_geometry=anchor['geometry'] if isinstance(anchor,dict) else None) for group,anchor in groups])
        try:
            trial,q=construct(groups)
            if not _new_contacts(trial,parent_physical):raise ValueError('SHARED_WELL_NEW_UNNODED_CONTACT')
            feasible+=1
            choice.update(status='FEASIBLE',quote=q)
            if objective(q)<objective(best_quote):best,best_quote=trial,q
        except (ValueError,ShapelyError) as error:
            reason='SHARED_WELL_GEOMETRY_REJECTED' if isinstance(error,ShapelyError) else str(error).split(':')[0]
            rejected[reason]+=1;choice.update(status='REJECTED',reason=reason+':'+str(error))
        choice_ledger.append(choice)
    partition_quote=deepcopy(best_quote)
    stage=dict(attempted=0,accepted=[],separate_bounded_heuristic=True)
    if straighten:
        # Reuse the existing ordered-visibility algorithm only on local altered
        # approaches. Fixed endpoints and contact checks prevent hidden topology.
        for key in sorted(best['shared_well_optimization']['changed_links']):
            if deadline_at is not None and time.monotonic()>=deadline_at:raise TimeoutError('SHARED_WELL_REVIEW_DEADLINE')
            index=next(i for i,r in enumerate(best['links']) if r['link_id']==key);original=_g(best['links'][index]['geometry'])
            free=allowed.difference(unary_union([r.buffer(-TOL) for r in roof_values]))
            for proposal in regularize_line(original,free,penalties=(0.,2.),max_vertices=64):
                if deadline_at is not None and time.monotonic()>=deadline_at:raise TimeoutError('SHARED_WELL_REVIEW_DEADLINE')
                if proposal.equals_exact(original,1e-8):continue
                stage['attempted']+=1
                if proposal.length>original.length+TOL or not _safe_geometry(proposal,allowed,roof_values,before=_g(oldlinks[key]['geometry'])):continue
                trial=deepcopy(best);row=trial['links'][index];row.update(geometry=mapping(proposal),length_m=proposal.length)
                trial['shared_well_optimization']['changed_links'][key]['after_geometry']=mapping(proposal)
                union=unary_union([_g(r['geometry']) for r in trial['links']])
                if abs(sum(r['length_m'] for r in trial['links'])-union.length)>TOL or not _new_contacts(trial,parent_physical):continue
                trial['civil_m']=union.length;trial['cost']['civil_base']=union.length*340.
                q=_quote(trial,parent_physical,routes,fixed_costs or {})
                if objective(q)<=objective(best_quote) and (proposal.length<original.length-1e-6 or bend_count(proposal)<bend_count(original)):
                    stage['accepted'].append(dict(link_id=key,before_geometry=mapping(original),after_geometry=mapping(proposal),before_m=original.length,after_m=proposal.length,bends_before=bend_count(original),bends_after=bend_count(proposal)))
                    best,best_quote=trial,q;original=proposal
    audit=dict(status='PASS',mode=mode,baseline_quote=baseline_quote,selected_quote=best_quote,
        chamber_pairs=pairs,close_components=components,component_option_counts=[len(c) for c in choices],
        finite_pool_size=pool_count,evaluated_candidates=evaluated,feasible_candidates=feasible,
        candidate_choice_ledger=choice_ledger,partition_stage_best_quote=partition_quote,
        rejected_candidates=dict(rejected),enumeration_exhausted=exhausted,
        finite_pool_partition_optimum_claimed=exhausted,global_continuous_optimum_claimed=False,
        stage_heuristic=stage,elapsed_seconds=time.monotonic()-started,
        basic_maintenance_review=dict(box_counts_and_incident_directions_checked=True,
            exact_chamber_specification_and_field_feasibility_confirmed=False),
        immutable_cost_components=deepcopy(fixed_costs or {}))
    best['shared_well_optimization'].update(enumeration=deepcopy(audit),stage_heuristic=stage)
    return best,audit


def package_from_shared_wells(parent,parent_physical,candidate,profile):
    """One new protected-field transaction; original solver proof is provenance."""
    validate_field_convergence(parent);meta=candidate['shared_well_optimization'];aliases=meta['point_aliases'];link_alias=meta['link_aliases']
    sidecar=_validated_indoor_sidecar(parent,parent_physical)
    if sidecar is not None:
        if fingerprint(candidate.get('fixed_indoor_sidecar'))!=fingerprint(sidecar):raise ValueError('SHARED_WELL_FIXED_INDOOR_SIDECAR_CHANGED')
        for key in sidecar['protected_point_ids']:
            if aliases.get(key)!=key or key not in candidate['points']or candidate['points'][key]!=parent_physical['points'][key]:
                raise ValueError('SHARED_WELL_FIXED_INDOOR_SUPPORT_CHANGED')
    models={(r['layer'],r['model_id']):r['code'] for r in parent['relationships']['model_codes']}
    point_codes={k:models['PTECH',k] for k in parent_physical['points']};link_codes={r['link_id']:models['INFRASTRUCTURE',r['link_id']] for r in parent_physical['links']}
    retired_points={k for k,v in aliases.items() if k!=v};retired_links={k for k,v in link_alias.items() if v is None}
    p=deepcopy(parent);p.pop('field_convergence');p.pop('quality',None);p.pop('identity_normalization',None)
    p['layers']['PTECH']=[r for r in p['layers']['PTECH'] if r['properties']['CODE'] not in {point_codes[k] for k in retired_points}]
    p['layers']['INFRASTRUCTURE']=[r for r in p['layers']['INFRASTRUCTURE'] if r['properties']['CODE'] not in {link_codes[k] for k in retired_links}]
    p['relationships']['model_codes']=[r for r in p['relationships']['model_codes'] if not (r['layer']=='PTECH' and r['model_id'] in retired_points) and not (r['layer']=='INFRASTRUCTURE' and r['model_id'] in retired_links)]
    code_map={point_codes[k]:point_codes[v] for k,v in aliases.items() if k!=v};p=remap_design_references(p,code_map)
    project=Transformer.from_crs(p['crs'],parent_physical['metric_crs'],always_xy=True).transform;back=Transformer.from_crs(parent_physical['metric_crs'],p['crs'],always_xy=True).transform
    box_moves=[]
    for row in p['layers']['BOITE']:
        old=next(r for r in parent['layers']['BOITE'] if r['properties']['CODE']==row['properties']['CODE'])
        key=_support(transform(project,_g(old['geometry'])),parent_physical['points'])
        if aliases[key]!=key or candidate['points'][aliases[key]]['geometry']!=parent_physical['points'][key]['geometry']:
            if row['properties']['TYPE']!='BPE':raise ValueError('SHARED_WELL_NON_BPE_DEVICE_MOVED')
            g=transform(back,_g(candidate['points'][aliases[key]]['geometry']));row['geometry']=mapping(g);row['properties'].update(X=g.x,Y=g.y)
            box_moves.append(dict(boite_code=row['properties']['CODE'],before_geometry=deepcopy(old['geometry']),after_geometry=deepcopy(row['geometry'])))
    mounted=Counter(row['properties']['CODE_PTC'] for row in p['layers']['BOITE'])
    for row in p['layers']['PTECH']:
        code=row['properties']['CODE'];row['properties']['NB_BOITIERS']=mounted[code]
        key=next(k for k,v in point_codes.items() if v==code)
        if candidate['points'][key]['geometry']!=parent_physical['points'][key]['geometry']:
            point=transform(back,_g(candidate['points'][key]['geometry']));row['geometry']=mapping(point);row['properties'].update(X=point.x,Y=point.y)
    by_inf={r['properties']['CODE']:r for r in p['layers']['INFRASTRUCTURE']};newlinks={r['link_id']:r for r in candidate['links']}
    for key,link in newlinks.items():
        row=by_inf[link_codes[key]];row['geometry']=mapping(transform(back,_g(link['geometry'])))
        row['properties'].update(LONGUEUR=link['length_m'],ORIGINE=point_codes[link['from_id']],EXTREMITE=point_codes[link['to_id']])
    routes=_routes(parent,parent_physical);devices={r['properties']['CODE']:r for layer in ('SITE','BOITE') for r in p['layers'][layer]}
    old_rels=defaultdict(list)
    for row in parent['relationships']['cable_infrastructure']:old_rels[row['cable_code']].append(row)
    p['relationships']['cable_infrastructure']=[];p['relationships'].pop('cable_installation_segments',None);cable_geometry_changes=[]
    if sidecar is not None:
        fixed_segments=[deepcopy(r)for r in parent['relationships'].get('cable_installation_segments',[])if r['cable_code']in sidecar['cables']]
        if fixed_segments:p['relationships']['cable_installation_segments']=fixed_segments
    for row in p['layers']['CABLE']:
        if sidecar is not None and row['properties']['CODE']in sidecar['cables']:
            p['relationships']['cable_infrastructure'].extend(deepcopy(old_rels[row['properties']['CODE']]))
            continue
        props=row['properties'];code=props['CODE'];route=routes[code]
        affected=any(link_alias[k] is None or k in meta['changed_links'] for k in route['keys'])
        if affected:
            line=_route_line(route,newlinks,aliases,link_alias);output=transform(back,line);xy=list(output.coords)
            xy[0]=_g(devices[props['ORIGINE']]['geometry']).coords[0];xy[-1]=_g(devices[props['EXTREMITE']]['geometry']).coords[0]
            cable_geometry_changes.append(dict(cable_code=code,before_geometry=deepcopy(row['geometry']),after_geometry=mapping(LineString(xy))))
            row['geometry']=mapping(LineString(xy));props['LONGUEUR']=line.length
        keys=[k for k in route['keys'] if link_alias[k] is not None];codes=[link_codes[k] for k in keys]
        props['CODE_INFRA']=codes[0] if len(codes)==1 else None;p['association_expectations']['cable_paths'][code]=codes
        retained=[r for r in sorted(old_rels[code],key=lambda r:r['order']) if r['infrastructure_code'] not in {link_codes[k] for k in retired_links}]
        for order,rel in enumerate(retained):
            item=deepcopy(rel);item.update(order=order,physical_source_scope='SHARED_WELL_PARENT_LINEAGE_NOT_UNCHANGED_SOURCE_GEOMETRY');p['relationships']['cable_infrastructure'].append(item)
    evidence={(e['layer'],e['code'],e['field']):e for e in parent['field_evidence']};p['field_evidence']=[];digest=fingerprint(candidate)
    for layer,rows in p['layers'].items():
        for row in rows:
            for field,value in row['properties'].items():
                old=evidence.get((layer,row['properties']['CODE'],field))
                if old is not None and old['value']==value:p['field_evidence'].append(deepcopy(old))
                else:p['field_evidence'].append(dict(layer=layer,code=row['properties']['CODE'],field=field,value=value,
                    basis='MISSING' if value is None else 'GENERATED_DESIGN',rule_id='DECLARED_SHARED_WELL_AND_PIPE_OPTIMIZATION',source_refs=['SHARED_WELL:'+digest],
                    confidence=.5 if value is not None else 0.,scope='OBJECT',review_status='UNCONFIRMED_INSTALLATION_PROPOSAL'))
    p.setdefault('physical_design',{}).update(counts=deepcopy(candidate['counts']),cost=deepcopy(candidate['cost']),civil_m=candidate['civil_m'],metric_crs=candidate['metric_crs'],shared_well_optimization=deepcopy(meta),old_geometry_proof_applicable=False)
    p['shared_well_optimization']=dict(parent_package_digest=fingerprint(parent),candidate_digest=digest,box_moves=box_moves,cable_geometry_changes=cable_geometry_changes,automatic_optical_splices_created=False,independent_shared_well_proof_required=True)
    p=enrich_design_fields(p,profile)
    for layer in ('SITE','IMB','ZPM','ZNRO'):
        if p['layers'][layer]!=parent['layers'][layer]:raise ValueError('SHARED_WELL_FIXED_SOURCE_CHANGED')
    oldc={r['properties']['CODE']:r for r in parent['layers']['CABLE']}
    for row in p['layers']['CABLE']:
        if any(value!=oldc[row['properties']['CODE']]['properties'][field] for field,value in row['properties'].items() if field not in {'LONGUEUR','CODE_INFRA'}):raise ValueError('SHARED_WELL_OPTICAL_METADATA_CHANGED')
    validate_field_convergence(p);validate_service_zones(p);support=validate_boite_support_semantics(p)
    return p,dict(status='PASS',code_map=code_map,retired_point_codes=[point_codes[k] for k in sorted(retired_points)],retired_infrastructure_codes=[link_codes[k] for k in sorted(retired_links)],
        box_moves=box_moves,cable_geometry_changes=cable_geometry_changes,boite_support=support,automatic_optical_splices_created=False,old_geometry_proof_applicable=False)
