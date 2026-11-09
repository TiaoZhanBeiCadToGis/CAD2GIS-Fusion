"""Proposed access facilities, distinguished from route bends and crossings.

These are explicit research construction assumptions, never observed assets.
BOITE equipment remains a separate mounted entity. Geometry-only events do not
establish an inspection facility or an optical splice.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import math

from shapely.affinity import translate
from shapely.geometry import LineString, Point, shape
from shapely.strtree import STRtree


TOL = 1e-4
_BUILDING = 'EVIDENCED_BUILDING_ENTRY'
_DEVICE = 'EVIDENCED_DEVICE_MOUNT_ACCESS'
_PULL = 'DECLARED_PULLING_ACCESS'
_BRANCH = 'DECLARED_CIVIL_BRANCH_INSPECTION_ACCESS'


def _g(value):
    return shape(value) if isinstance(value,dict) else value


def _fail(reason):
    raise ValueError('CONSTRUCTIBLE_' + reason)


def _incidence(links):
    result=defaultdict(list)
    for row in links:
        result[row['from_id']].append(row); result[row['to_id']].append(row)
    return result


def _source_ends(catalog,keys):
    values=[Point(xy) for key in keys for xy in
            (_g(catalog.geometries[key]).coords[0],_g(catalog.geometries[key]).coords[-1])]
    return values,STRtree(values)


def _has_source_endpoint(point, ends, tree):
    return any(point.distance(ends[int(i)])<=TOL for i in tree.query(point.buffer(TOL)))


def _linear_parent_overlap(route,carrier):
    """Collinear segment provenance; buffered crossing contact is insufficient."""
    x,y=carrier.bounds[:2];a=translate(route,-x,-y);b=translate(carrier,-x,-y)
    if a.intersection(b).length>1e-6:return True
    epsilon=1e-5
    if (a.length>1e-6 and b.buffer(epsilon).covers(a)) or (b.length>1e-6 and a.buffer(epsilon).covers(b)):
        return True
    aa=list(a.coords);bb=list(b.coords)
    for p,q in zip(aa,aa[1:]):
        dx,dy=q[0]-p[0],q[1]-p[1];length=math.hypot(dx,dy)
        if length<=1e-6:continue
        direction=math.atan2(dy,dx);ux,uy=dx/length,dy/length
        for r,s in zip(bb,bb[1:]):
            other=math.hypot(s[0]-r[0],s[1]-r[1])
            if other<=1e-6:continue
            angular=abs(math.sin(math.atan2(s[1]-r[1],s[0]-r[0])-direction))
            if angular>min(1e-3,epsilon/min(length,other)):continue
            if max(abs((v[0]-p[0])*uy-(v[1]-p[1])*ux) for v in (r,s))>epsilon:continue
            projections=[(v[0]-p[0])*ux+(v[1]-p[1])*uy for v in (r,s)]
            if min(length,max(projections))-max(0.,min(projections))>1e-6:return True
    return False


def _matching(rows):
    """Unique continuation pairing evidenced by a common source carrier."""
    answers=[]
    def visit(remaining,pairs):
        if len(answers)>1:return
        if not remaining:answers.append(pairs);return
        first=remaining[0]
        for index in range(1,len(remaining)):
            other=remaining[index]
            if set(first['source_carriers']) & set(other['source_carriers']):
                visit(remaining[1:index]+remaining[index+1:],pairs+[(first,other)])
    if len(rows)%2==0:visit(list(rows),[])
    return answers[0] if len(answers)==1 else None


def _join(first,second,at):
    left=list(_g(first['geometry']).coords);right=list(_g(second['geometry']).coords)
    if first['from_id']==at:left.reverse()
    if second['to_id']==at:right.reverse()
    geometry=LineString(left+right[1:])
    if not geometry.is_valid or not geometry.is_simple:_fail('AMBIGUOUS_CROSSING_PATH')
    parents=sorted(set(first['source_carriers'])|set(second['source_carriers']))
    old_ids=sorted(first.get('contracted_parent_link_ids',[first['link_id']])+
                   second.get('contracted_parent_link_ids',[second['link_id']]))
    return dict(link_id='constructible-link:'+'+'.join(old_ids),
        from_id=first['to_id'] if first['from_id']==at else first['from_id'],
        to_id=second['from_id'] if second['to_id']==at else second['to_id'],
        geometry=geometry,length_m=geometry.length,source_carriers=parents,
        contracted_parent_link_ids=old_ids)


def design_constructible_network(catalog,selected_carriers,*,building_nodes=(),device_nodes=(),
        max_span_m=100.,chamber_each=6000.,building_entry_each=150.,civil_per_m=340.,
        allow_civil_branch_access=True,prior_physical=None):
    """Design facility entities using mount, entry and declared access needs.

    Mid-carrier crossings are contracted through unique source continuations.
    A selected *topological* civil branch may receive proposed inspection access
    only under the caller's declared branch policy. Unexplained terminals and
    ambiguous crossings fail for review instead of silently creating a well.
    """
    from .technical_point_design import design_technical_network
    keys=sorted(set(selected_carriers));buildings=set(building_nodes);devices=set(device_nodes)
    # 181 disables the old producer's bend-placement predicate. It is used only
    # as a geometry/noding primitive; no G54 or G55 behavior is modified.
    result=design_technical_network(catalog,keys,building_nodes=buildings,device_nodes=devices,
        max_span_m=max_span_m,turn_degrees=181.,chamber_each=chamber_each,
        building_entry_each=building_entry_each,civil_per_m=civil_per_m)
    points=result['points'];links=result['links'];ends,tree=_source_ends(catalog,keys)
    removed_lineage=[]
    for row in links:
        actual=[]
        for carrier in row['source_carriers']:
            if _linear_parent_overlap(_g(row['geometry']),_g(catalog.geometries[carrier])):actual.append(carrier)
            else:removed_lineage.append(dict(link_id=row['link_id'],source_carrier=carrier,
                reason='POINT_CONTACT_OR_NONCOLLINEAR_BUFFER_INTERSECTION'))
        if not actual:_fail('NO_LINEAR_SOURCE_LINEAGE:'+row['link_id'])
        row['source_carriers']=actual
    building_points=[_g(catalog.points[n]) for n in buildings]
    device_points=[_g(catalog.points[n]) for n in devices]
    crossing_audit=[];fragment_audit=[];span_crossings=set()
    for key in list(points):
        point=_g(points[key]['geometry']);rows=_incidence(links)[key]
        known=any(point.distance(p)<=TOL for p in building_points+device_points)
        if known or len(rows)<2:continue
        if len(rows)==2:
            pairs=[(rows[0],rows[1])]
        elif _has_source_endpoint(point,ends,tree):continue
        else:pairs=_matching(rows)
        if pairs is None:_fail('AMBIGUOUS_CROSSING_REQUIRES_ACCESS_PLAN')
        if any(a['length_m']+b['length_m']>max_span_m+TOL for a,b in pairs):
            span_crossings.add(key);continue
        replacement=[_join(a,b,key) for a,b in pairs]
        retired={r['link_id'] for r in rows}
        links=[r for r in links if r['link_id'] not in retired]+replacement
        target=fragment_audit if len(rows)==2 else crossing_audit
        target.append(dict(point_id=key,geometry=deepcopy(points[key]['geometry']),
            reason='ROUTE_FRAGMENT_WITHOUT_FACILITY_REQUIREMENT' if len(rows)==2 else 'GEOMETRIC_CROSSING_WITHOUT_FACILITY_REQUIREMENT',
            replaced_link_ids=sorted(retired),source_continuations=[r['source_carriers'] for r in replacement]))
        points.pop(key)
    incidence=_incidence(links)
    for key,row in points.items():
        point=_g(row['geometry']);why=[]
        if any(point.distance(p)<=TOL for p in building_points):why.append(_BUILDING)
        if any(point.distance(p)<=TOL for p in device_points):why.append(_DEVICE)
        if 'PULLING_SPAN' in row.get('reasons',[]) or key in span_crossings:why.append(_PULL)
        if not why and len(incidence[key])>2 and _has_source_endpoint(point,ends,tree):
            if not allow_civil_branch_access:_fail('CIVIL_BRANCH_REQUIRES_REVIEWED_ACCESS_PLAN')
            why.append(_BRANCH)
        if not why:_fail('UNEXPLAINED_FACILITY:'+key)
        row.update(placement_justifications=why,status='EN PROJET',installation_confirmed=False,
            facility_basis='PROPOSED_ACCESS_FACILITY',placement_basis='DECLARED_RESEARCH_CONSTRUCTION_ACCESS',
            construction_grade=False)
        row['reasons']=[r for r in row.get('reasons',[]) if r!='SHARP_TURN']
    result['links']=links
    aliases=result.get('numerical_consolidation',{}).get('aliases',{})
    retired_aliases={key:value for key,value in aliases.items() if value not in points}
    if 'numerical_consolidation' in result:
        result['numerical_consolidation']['aliases']={key:value for key,value in aliases.items() if value in points}
    result['counts']=dict(Counter(p['type'] for p in points.values()))
    result['cost']['technical_points']=sum(p['unit_cost'] for p in points.values())
    result['policy'].update(turn_degrees=70.,turn_rule_enabled=False,noautomatic_bend_points=True,
        noautomatic_crossing_facilities=True,allow_civil_branch_access=bool(allow_civil_branch_access),
        civil_branch_access_basis='DECLARED_RESEARCH_INSPECTION_ACCESS' if allow_civil_branch_access else 'REVIEW_REQUIRED',
        inactive_legacy_turn_degrees=70.)
    removed=[]
    if prior_physical is not None:
        for key,row in prior_physical['points'].items():
            if 'SHARP_TURN' not in row.get('reasons',[]):continue
            if not any(_g(row['geometry']).distance(_g(p['geometry']))<=TOL for p in points.values()):
                removed.append(dict(point_id=key,geometry=deepcopy(row['geometry']),
                    reason='BEND_GEOMETRY_IS_NOT_A_FACILITY',previous_type=row['type']))
    result['removed_point_audit']=dict(geometry_only_bends=removed,geometry_only_crossings=crossing_audit,
        nonfacility_fragment_nodes=fragment_audit,retired_primitive_point_aliases=retired_aliases,
        rejected_buffer_only_source_lineage=removed_lineage)
    result['facility_design']=dict(basis='DECLARED_RESEARCH_ACCESS_DESIGN_NOT_EXISTING_ASSETS',
        noautomatic_bend_points=True,noautomatic_crossing_facilities=True,
        justification_counts=dict(Counter(j for p in points.values() for j in p['placement_justifications'])),
        boite_is_separate_mounted_asset=True,construction_grade=False,global_minimum_claimed=False)
    if getattr(catalog,'metric_crs',None) is not None:result['metric_crs']=catalog.metric_crs
    approved_policy=dict(max_span_m=max_span_m,turn_degrees=70.,chamber_each=chamber_each,
                         building_entry_each=building_entry_each,civil_per_m=civil_per_m)
    verify_constructible_network(result,catalog,keys,building_nodes=buildings,device_nodes=devices,
                                 expected_policy=approved_policy)
    return result


def verify_constructible_network(physical,catalog,selected_carriers,*,building_nodes=(),device_nodes=(),
                                 expected_policy=None):
    """Independent saved-record geometry/cost and entity-justification replay.

    Does not call the producer. The shared independent G54 replay verifies raw
    source coverage, link paths, counts, unit prices and whole civil quantities.
    This additional pass rejects facilities explained only by a bend/crossing.
    """
    from .technical_point_verify import verify_physical_design
    keys=sorted(set(selected_carriers));policy=physical.get('policy',{})
    if (policy.get('noautomatic_bend_points') is not True or policy.get('turn_rule_enabled') is not False
            or policy.get('noautomatic_crossing_facilities') is not True):_fail('PLACEMENT_POLICY')
    buildings=[_g(catalog.points[n]) for n in building_nodes]
    devices=[_g(catalog.points[n]) for n in device_nodes]
    audit=verify_physical_design(physical,catalog.geometries,selected_carriers=keys,
        building_points=buildings,device_points=devices,
        expected_policy=expected_policy if expected_policy is not None else
            dict(max_span_m=100.,turn_degrees=70.,chamber_each=6000.,building_entry_each=150.,civil_per_m=340.))
    ends,tree=_source_ends(catalog,keys);incidence=_incidence(physical['links'])
    allowed={_BUILDING,_DEVICE,_PULL,_BRANCH};counts=Counter()
    for key,row in physical['points'].items():
        point=_g(row['geometry']);why=row.get('placement_justifications',[])
        if not why or not set(why)<=allowed:_fail('FACILITY_JUSTIFICATION')
        if (row.get('installation_confirmed') is not False or row.get('facility_basis')!='PROPOSED_ACCESS_FACILITY'
                or row.get('placement_basis')!='DECLARED_RESEARCH_CONSTRUCTION_ACCESS'):
            _fail('FACILITY_SOURCE_CLAIM')
        if _BUILDING in why and not any(point.distance(p)<=TOL for p in buildings):_fail('BUILDING_EVIDENCE')
        if _DEVICE in why and not any(point.distance(p)<=TOL for p in devices):_fail('DEVICE_EVIDENCE')
        if _BRANCH in why and (policy.get('allow_civil_branch_access') is not True or len(incidence[key])<=2
                or not _has_source_endpoint(point,ends,tree)):_fail('BRANCH_ACCESS_EVIDENCE')
        if _PULL in why:
            rows=incidence[key]
            necessary=any(a['length_m']+b['length_m']>policy['max_span_m']-TOL
                and (len(rows)==2 or set(a['source_carriers'])&set(b['source_carriers']))
                for i,a in enumerate(rows) for b in rows[i+1:])
            if not necessary:_fail('UNNECESSARY_PULLING_FACILITY')
        if 'SHARP_TURN' in row.get('reasons',[]):_fail('BEND_GENERATED_FACILITY')
        counts.update(why)
    audit.update(verifier='INDEPENDENT_CONSTRUCTIBLE_FACILITY_REPLAY_V1',
        placement_justification_counts=dict(counts),boite_is_separate_mounted_asset=True,
        automatic_bend_facilities=False,automatic_geometric_crossing_facilities=False,
        construction_grade=False,global_minimum_claimed=False)
    return audit
