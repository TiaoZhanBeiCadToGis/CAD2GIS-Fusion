"""Independent replay of a user-authorized building-mount cost scenario.

Roof containment establishes geometric context, never a surveyed installation,
building service assignment, product specification, permission, or global bound.
The producer is deliberately not imported by this verifier.
"""
from collections import Counter
from collections.abc import Mapping
import hashlib
import json
import math

from shapely.geometry import mapping, shape


TOL = 1e-4


def _fail(reason):
    raise ValueError('BUILDING_SUPPORT_VERIFY_' + reason)


def _number(value, reason, *, zero=False):
    try:
        if isinstance(value,bool):_fail(reason)
        result=float(value)
    except (TypeError,ValueError,OverflowError):_fail(reason)
    if not math.isfinite(result) or (result<0 if zero else result<=0):_fail(reason)
    return result


def _same(value, expected, reason, tolerance=1e-8):
    if abs(_number(value,reason,zero=True)-expected)>tolerance:_fail(reason)


def _g(value, kind=None):
    if isinstance(value,Mapping):value=shape(value.get('geometry',value))
    try:
        if value.is_empty or not value.is_valid or (kind is not None and value.geom_type!=kind):
            _fail('INVALID_GEOMETRY')
    except AttributeError:_fail('INVALID_GEOMETRY')
    return value


def _serial(value):
    if hasattr(value,'geom_type'):return mapping(value)
    if isinstance(value,Mapping):return {key:_serial(item) for key,item in value.items()}
    if isinstance(value,(list,tuple)):return [_serial(item) for item in value]
    return value


def _digest(value):
    encoded=json.dumps(_serial(value),sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf8')
    return hashlib.sha256(encoded).hexdigest()


def verify_building_support_context(candidate,parent,roofs,building_points,*,pavement=None,
        protected_point_ids=(),max_offset_m=1.,near_tie_m=.1):
    """Verify fixed-geometry CHAMBRE→IMMEUBLE mounting proposals and cost.

    Roof IDs map to metric polygons; building IDs map to fixed metric IMB points.
    An owned roof must actually cover at least one supplied IMB point. Its owner
    list is context evidence only and never changes formal service allocation.
    """
    offset=_number(max_offset_m,'OFFSET');tie=_number(near_tie_m,'NEAR_TIE',zero=True)
    for flag in ('permission_confirmed','construction_grade','optical_splices_created'):
        if candidate.get(flag) is not False:_fail('UNCONFIRMED_'+flag.upper())
    if candidate.get('global_minimum_claimed',False) is not False:_fail('MINIMUM_CLAIM')
    if candidate.get('metric_crs')!=parent.get('metric_crs') or not candidate.get('metric_crs'):_fail('METRIC_CRS')
    before=parent.get('points',{});points=candidate.get('points',{})
    if not points or set(points)!=set(before):_fail('POINT_IDENTITIES')
    if _digest(candidate.get('links'))!=_digest(parent.get('links')):_fail('LINK_OR_GEOMETRY_CHANGE')
    protected=set(protected_point_ids)
    if not protected<=set(points):_fail('PROTECTED_REFERENCE')
    building_index={key:_g(value,'Point') for key,value in building_points.items()}
    roofs_index={key:_g(value,'Polygon') for key,value in roofs.items()}
    ownership={key:sorted(code for code,point in building_index.items() if roof.covers(point))
               for key,roof in roofs_index.items()}
    owned={key:roof for key,roof in roofs_index.items() if ownership[key]}
    road=_g(pavement) if pavement is not None else None
    converted=[];verified=[];counts=Counter();old_cost=0.;new_cost=0.
    for key,row in points.items():
        old=before[key];point=_g(row.get('geometry'),'Point');original=_g(old.get('geometry'),'Point')
        if not point.equals_exact(original,0.):_fail('POINT_MOVED')
        previous,kind=old.get('type'),row.get('type')
        if kind!=previous:
            if previous!='CHAMBRE' or kind!='IMMEUBLE':_fail('UNSUPPORTED_TYPE_CHANGE')
            reasons=set(old.get('reasons',[]));justifications=set(old.get('placement_justifications',[]))
            if (key in protected or reasons & {'ROAD_CROSS','PULLING_SPAN'} or
                    'DECLARED_PULLING_ACCESS' in justifications):_fail('PROTECTED_FACILITY')
            if road is not None and road.distance(point)<=TOL:_fail('PAVEMENT_OR_ROAD_BOUNDARY')
            nearest=sorted((point.distance(roof),str(roof_id),roof_id) for roof_id,roof in owned.items())
            if not nearest or nearest[0][0]>offset+TOL:_fail('NO_OWNED_BUILDING_CONTEXT')
            if len(nearest)>1 and nearest[1][0]-nearest[0][0]<=tie+TOL:_fail('AMBIGUOUS_NEAREST_BUILDING')
            distance,_,roof_id=nearest[0];roof=owned[roof_id];context=row.get('building_context',{})
            if context.get('roof_id')!=roof_id or context.get('owner_imb_codes')!=ownership[roof_id]:
                _fail('ROOF_OWNERSHIP_BINDING')
            _same(context.get('distance_to_roof_m'),distance,'CONTEXT_DISTANCE',TOL)
            expected='INSIDE_OWNED_BUILDING' if roof.covers(point) else 'NEAR_OWNED_BUILDING_ENTRANCE_PROXY'
            if context.get('point_context')!=expected:_fail('POINT_CONTEXT')
            if (context.get('basis')!='USER_AUTHORIZED_BUILDING_MOUNT_SCENARIO' or
                    context.get('ground_to_building_transition_feasible')!='ASSUMED' or
                    context.get('small_mount_price_basis')!='150MAD_RESEARCH_ALLOWANCE_NOT_CERTIFIED_INSTALLATION' or
                    context.get('installation_confirmed') is not False or
                    context.get('permission_confirmed') is not False):_fail('UNSUPPORTED_INSTALLATION_CLAIM')
            converted.append(key)
            verified.append(dict(point_id=key,roof_id=roof_id,owner_imb_codes=ownership[roof_id],
                distance_to_roof_m=distance,point_context=expected))
        elif _digest(row)!=_digest(old):
            _fail('UNCHANGED_FACILITY_MUTATION')
        rates={'CHAMBRE':6000.,'IMMEUBLE':150.,'ANCRAGE FACADE':100.}
        # Other unchanged source types are not globally forbidden. Their frozen
        # parent unit cost is preserved rather than inventing a new tariff.
        prior_rate=rates.get(previous,_number(old.get('unit_cost'),'PARENT_UNIT_COST'))
        current_rate=rates.get(kind,prior_rate)
        _same(old.get('unit_cost'),prior_rate,'PARENT_UNIT_COST')
        _same(row.get('unit_cost'),current_rate,'PROPOSED_UNIT_COST')
        old_cost+=prior_rate;new_cost+=current_rate;counts[kind]+=1
    if candidate.get('counts')!=dict(counts):_fail('COUNTS')
    context_audit=candidate.get('building_support_context',{})
    if sorted(context_audit.get('converted_point_ids',[]))!=sorted(converted):_fail('CONVERSION_LEDGER')
    if context_audit.get('global_minimum_claimed',False) is not False:_fail('MINIMUM_CLAIM')
    _same(parent.get('cost',{}).get('technical_points'),old_cost,'PARENT_POINT_COST',TOL)
    _same(candidate.get('cost',{}).get('technical_points'),new_cost,'PROPOSED_POINT_COST',TOL)
    old_other={k:v for k,v in parent.get('cost',{}).items() if k!='technical_points'}
    new_other={k:v for k,v in candidate.get('cost',{}).items() if k!='technical_points'}
    if old_other!=new_other:_fail('NON_POINT_COST_CHANGED')
    _same(candidate.get('civil_m'),_number(parent.get('civil_m'),'PARENT_CIVIL'),'CIVIL_QUANTITY',TOL)
    for field,rate in [('civil_per_m',340.),('chamber_each',6000.),('building_entry_each',150.)]:
        _same(candidate.get('policy',{}).get(field),rate,'POLICY_'+field.upper())
    return dict(status='PASS',verifier='INDEPENDENT_BUILDING_SUPPORT_CONTEXT_REPLAY_V1',
        counts=dict(counts),converted_point_ids=sorted(converted),converted_count=len(converted),
        verified_contexts=verified,technical_points_cost_mad=new_cost,
        technical_points_saving_mad=old_cost-new_cost,geometry_and_link_incidence_unchanged=True,
        formal_building_service_assignment_inferred=False,roof_owner_lists_are_context_only=True,
        building_to_ground_transition_feasible='USER_AUTHORIZED_SIMULATION_ASSUMPTION',
        permission_confirmed=False,construction_grade=False,optical_splices_created=False,
        global_minimum_claimed=False,
        bounds=dict(max_offset_m=offset,near_tie_m=tie,pavement_exclusion_tolerance_m=TOL),
        protected_point_ids=sorted(protected),source_fingerprints=dict(parent=_digest(parent),
            roofs=_digest(roofs),building_points=_digest(building_points),pavement=_digest(pavement),
            candidate=_digest(candidate)))
