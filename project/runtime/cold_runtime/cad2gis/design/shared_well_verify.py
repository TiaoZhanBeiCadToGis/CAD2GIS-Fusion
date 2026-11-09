"""Independent saved-record checks for bounded shared-well proposals.

No consolidation or routing producer is imported. A generic chamber allowance
does not certify chamber dimensions, mounting capacity or installation rights.
"""
from collections import Counter,defaultdict
from collections.abc import Mapping
import hashlib,json,math

from shapely.affinity import translate
from shapely.geometry import Point,LineString,mapping,shape
from shapely.ops import unary_union,transform
from pyproj import Transformer

TOL=1e-4


def _fail(reason):raise ValueError('SHARED_WELL_VERIFY_'+reason)


def _number(value,reason,zero=False):
    try:
        if isinstance(value,bool):_fail(reason)
        result=float(value)
    except (TypeError,ValueError,OverflowError):_fail(reason)
    if not math.isfinite(result) or (result<0 if zero else result<=0):_fail(reason)
    return result


def _same(value,expected,reason,tolerance=TOL):
    if abs(_number(value,reason,True)-expected)>tolerance:_fail(reason)


def _g(value,kind=None):
    if isinstance(value,Mapping):value=shape(value.get('geometry',value))
    if value is None or value.is_empty or not value.is_valid or (kind and value.geom_type!=kind):_fail('INVALID_GEOMETRY')
    if kind=='LineString' and (value.length<=0 or not value.is_simple):_fail('INVALID_LINE')
    return value


def _serial(value):
    if hasattr(value,'geom_type'):return mapping(value)
    if isinstance(value,Mapping):return {k:_serial(v) for k,v in value.items()}
    if isinstance(value,(tuple,list)):return [_serial(v) for v in value]
    return value


def _digest(value):return hashlib.sha256(json.dumps(_serial(value),sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def _index(rows,key):
    result={}
    for row in rows:
        value=row.get(key)
        if not value or value in result:_fail('DUPLICATE_ID')
        result[value]=row
    return result


def _buffer(g,distance):
    x,y=g.bounds[:2]
    return translate(translate(g,-x,-y).buffer(distance),x,y)


def verify_shared_wells(candidate,parent,*,roofs,pavement=None,allowed_context=None,
        protected_point_ids=(),max_distance_m=8.,max_route_offset_m=.5):
    radius=_number(max_distance_m,'RADIUS');offset=_number(max_route_offset_m,'ROUTE_OFFSET')
    for key in ('permission_confirmed','construction_grade','optical_splices_created'):
        if candidate.get(key) is not False:_fail('UNCONFIRMED_'+key.upper())
    audit=candidate.get('shared_well_optimization',{})
    if audit.get('global_optimum_claimed',False) is not False or candidate.get('global_optimum_claimed',False) is not False:_fail('GLOBAL_CLAIM')
    if not candidate.get('metric_crs') or candidate.get('metric_crs')!=parent.get('metric_crs'):_fail('METRIC_CRS')
    old=parent['points'];points=candidate['points'];aliases=audit.get('point_aliases',{})
    if set(aliases)!=set(old) or not set(points)<=set(old) or set(aliases.values())!=set(points):_fail('POINT_ALIASES')
    protected=set(protected_point_ids)
    if not protected<=set(old):_fail('PROTECTED_REFERENCE')
    groups=defaultdict(list)
    for key,target in aliases.items():
        if aliases.get(target)!=target:_fail('ALIAS_CHAIN')
        groups[target].append(key)
        if target!=key and (old[key]['type']!='CHAMBRE' or old[target]['type']!='CHAMBRE' or key in protected):_fail('PROTECTED_OR_NONCH_RETIREMENT')
    actual_groups={anchor:set(members) for anchor,members in groups.items() if len(members)>1}
    for anchor,members in actual_groups.items():
        diameter=max(_g(old[a]['geometry'],'Point').distance(_g(old[b]['geometry'],'Point')) for a in members for b in members)
        if diameter>radius+TOL:_fail('CLUSTER_DIAMETER')
    declared={};cluster_records={}
    for row in audit.get('clusters',[]):
        anchor=row.get('anchor_id');members=row.get('member_ids',[])
        if anchor in declared or len(set(members))!=len(members):_fail('CLUSTER_LEDGER')
        declared[anchor]=set(members)
        cluster_records[anchor]=row
        if anchor not in actual_groups or set(members)!=actual_groups[anchor]:_fail('CLUSTER_MEMBERSHIP')
        diameter=max(_g(old[a]['geometry']).distance(_g(old[b]['geometry'])) for a in members for b in members)
        _same(row.get('diameter_m'),diameter,'DECLARED_DIAMETER')
    if declared!=actual_groups:_fail('CLUSTER_LEDGER')
    relocated=[]
    parent_vertices=[Point(xy) for row in parent['links'] for xy in _g(row['geometry'],'LineString').coords]
    for key,row in points.items():
        previous=old[key];point=_g(row['geometry'],'Point');before=_g(previous['geometry'],'Point')
        if row['type']!=previous['type']:_fail('SURVIVOR_MOVED_OR_RETYPED')
        if not point.equals_exact(before,0.):
            record=cluster_records.get(key,{})
            if key in protected or row['type']!='CHAMBRE' or key not in actual_groups:_fail('FIXED_OR_UNRELATED_ANCHOR_MOVE')
            if (record.get('anchor_candidate_basis')!='EXISTING_PARENT_PIPE_VERTEX' or
                    _digest(record.get('anchor_before_geometry'))!=_digest(previous['geometry']) or
                    _digest(record.get('anchor_after_geometry'))!=_digest(row['geometry'])):_fail('ANCHOR_RELOCATION_LEDGER')
            if any(point.distance(_g(old[member]['geometry']))>radius+TOL for member in actual_groups[key]):_fail('ANCHOR_RELOCATION_DISTANCE')
            if not any(point.distance(vertex)<=TOL for vertex in parent_vertices):_fail('ANCHOR_NOT_PARENT_PIPE_VERTEX')
            relocated.append(key)
    retired=set(old)-set(points)
    if set(audit.get('retired_points',{}))!=retired or any(_digest(audit['retired_points'][key])!=_digest(old[key]) for key in retired):_fail('RETIRED_POINT_LEDGER')
    oldlinks=_index(parent['links'],'link_id');links=_index(candidate['links'],'link_id');la=audit.get('link_aliases',{})
    if set(la)!=set(oldlinks) or not set(links)<=set(oldlinks) or {v for v in la.values() if v is not None}!=set(links):_fail('LINK_ALIASES')
    retired_links={key for key,value in la.items() if value is None};parents=defaultdict(list)
    for key,row in oldlinks.items():
        left,right=aliases[row['from_id']],aliases[row['to_id']]
        if la[key] is None:
            if left!=right:_fail('UNRELATED_LINK_RETIREMENT')
        else:
            if left==right:_fail('UNRETIRED_SELF_LINK')
            target=links[la[key]]
            if {left,right}!={target['from_id'],target['to_id']}:_fail('LINK_INCIDENCE')
            parents[la[key]].append(key)
    retired_rows=_index(audit.get('retired_internal_links',[]),'link_id')
    if set(retired_rows)!=retired_links or any(_digest(retired_rows[k])!=_digest(oldlinks[k]) for k in retired_links):_fail('RETIRED_LINK_LEDGER')
    for row in audit.get('clusters',[]):
        members=set(row['member_ids']);expected={k for k in retired_links if oldlinks[k]['from_id'] in members and oldlinks[k]['to_id'] in members}
        if set(row.get('internal_retired_link_ids',[]))!=expected:_fail('CLUSTER_RETIRED_LINKS')
    source_network=unary_union([_g(row['geometry'],'LineString') for row in oldlinks.values()])
    context=_g(allowed_context) if allowed_context is not None else _buffer(source_network,offset)
    if allowed_context is None and pavement is not None:context=context.union(_g(pavement))
    roof_values=roofs.values() if isinstance(roofs,Mapping) else roofs
    interiors=[_buffer(_g(roof,'Polygon'),-TOL) for roof in roof_values]
    if any(not roof.is_empty and roof.covers(_g(points[key]['geometry'])) for key in relocated for roof in interiors):_fail('ANCHOR_ROOF_INTERIOR')
    changed={};geometries={}
    maxspan=_number(parent.get('policy',{}).get('max_span_m',100.),'MAX_SPAN')
    for key,row in links.items():
        line=_g(row['geometry'],'LineString');geometries[key]=line
        _same(row.get('length_m'),line.length,'LINK_LENGTH')
        if line.length>maxspan+TOL:_fail('MAX_SPAN')
        for field,xy in [('from_id',line.coords[0]),('to_id',line.coords[-1])]:
            if row[field] not in points or Point(xy).distance(_g(points[row[field]]['geometry']))>TOL:_fail('LINK_ENDPOINT')
        expected_sources=set().union(*(set(oldlinks[k].get('source_carriers',[])) for k in parents[key]))
        if not expected_sources or set(row.get('source_carriers',[]))!=expected_sources:_fail('SOURCE_LINEAGE')
        modes={oldlinks[k].get('mode','SOUTERRAIN') for k in parents[key]}
        if len(modes)!=1 or row.get('mode','SOUTERRAIN')!=next(iter(modes)):_fail('PIPE_INSTALLATION_MODE')
        if row.get('shared_well_parent_link_ids') is not None and set(row['shared_well_parent_link_ids'])!=set(parents[key]):_fail('PARENT_LINK_LINEAGE')
        prior=unary_union([_g(oldlinks[k]['geometry']) for k in parents[key]])
        original=oldlinks.get(key)
        altered=(len(parents[key])!=1 or _digest(row['geometry'])!=_digest(original['geometry']) or
                 (row['from_id'],row['to_id'])!=(original['from_id'],original['to_id']))
        if altered:
            if key not in audit.get('changed_links',{}):_fail('UNDECLARED_ROUTE_CHANGE')
            record=audit['changed_links'][key]
            if (_digest(record.get('before_geometry'))!=_digest(original['geometry']) or
                    _digest(record.get('after_geometry'))!=_digest(row['geometry']) or
                    any(record.get(k)!=v for k,v in [('old_from_id',original['from_id']),('old_to_id',original['to_id']),('from_id',row['from_id']),('to_id',row['to_id'])])):_fail('CHANGED_ROUTE_LEDGER')
            if not _buffer(context,TOL).covers(line):_fail('ROUTE_OUTSIDE_CONTEXT')
            new_part=line.difference(_buffer(prior,TOL))
            if any(not roof.is_empty and new_part.intersection(roof).length>TOL for roof in interiors):_fail('NEW_ROUTE_ROOF_INTERIOR')
            fixed_ends=all(_g(points[row[field]]['geometry']).equals_exact(_g(old[original[field]]['geometry']),0.)
                           for field in ('from_id','to_id'))
            if fixed_ends and line.length>prior.length+TOL:_fail('UNRELATED_DETOUR')
            changed[key]=prior
    if set(changed)!=set(audit.get('changed_links',{})):_fail('CHANGED_ROUTE_LEDGER')
    for key,prior in changed.items():
        row=links[key];line=geometries[key]
        for other,g in geometries.items():
            if other==key:continue
            contact=line.intersection(g)
            common={row['from_id'],row['to_id']}&{links[other]['from_id'],links[other]['to_id']}
            allowed=[_buffer(_g(points[k]['geometry']),TOL) for k in common]
            old_other=unary_union([_g(oldlinks[k]['geometry']) for k in parents[other]])
            previous_contact=prior.intersection(old_other)
            if not previous_contact.is_empty:allowed.append(_buffer(previous_contact,TOL))
            remaining=contact.difference(unary_union(allowed)) if allowed else contact
            if not remaining.is_empty:_fail('NEW_CONTACT')
    union=unary_union(list(geometries.values()));summed=sum(g.length for g in geometries.values())
    if abs(summed-union.length)>TOL:_fail('DUPLICATE_PIPE_QUANTITY')
    _same(candidate.get('civil_m'),union.length,'CIVIL_QUANTITY')
    counts=dict(Counter(r['type'] for r in points.values()))
    if counts!=candidate.get('counts'):_fail('COUNTS')
    prices={'CHAMBRE':6000.,'IMMEUBLE':150.,'ANCRAGE FACADE':100.};point_cost=0.
    for key,row in points.items():
        rate=prices.get(row['type'],_number(old[key]['unit_cost'],'SOURCE_UNIT_COST'))
        _same(row.get('unit_cost'),rate,'UNIT_COST');point_cost+=rate
    costs=dict(civil_base=340.*union.length,technical_points=point_cost,chamber_amortization=0.)
    for key,value in costs.items():_same(candidate.get('cost',{}).get(key),value,'COST_'+key.upper(),.01 if key=='civil_base' else TOL)
    return dict(status='PASS',verifier='INDEPENDENT_SHARED_WELL_PHYSICAL_REPLAY_V1',counts=counts,
        retired_chambers=len(retired),cluster_count=len(actual_groups),changed_links=sorted(changed),
        relocated_anchors=sorted(relocated),
        civil_m=union.length,cost=costs,geometry_context_offset_m=offset,cluster_diameter_limit_m=radius,
        facility_hardware_capacity_verified=False,permission_confirmed=False,construction_grade=False,
        optical_splices_created=False,global_optimum_claimed=False,finite_scope_only=True,
        source_fingerprints=dict(parent=_digest(parent),candidate=_digest(candidate),roofs=_digest(roofs),
            pavement=_digest(pavement),allowed_context=_digest(allowed_context)))


def _rows(package,layer):
    result={}
    for row in package['layers'].get(layer,[]):
        code=row['properties']['CODE']
        if code in result:_fail('DUPLICATE_BUSINESS_CODE')
        result[code]=row
    return result


def _models(package,layer):
    result={}
    for row in package['relationships']['model_codes']:
        if row['layer']!=layer:continue
        if row['model_id'] in result:_fail('MODEL_IDENTITY')
        result[row['model_id']]=row['code']
    return result


def _metric(row,package,physical):
    g=_g(row['geometry']);source=package.get('crs',physical['metric_crs'])
    if source==physical['metric_crs']:return g
    return transform(Transformer.from_crs(source,physical['metric_crs'],always_xy=True).transform,g)


def _paths(package,infra_models):
    reverse={code:key for key,code in infra_models.items()};grouped=defaultdict(list)
    for row in package['relationships'].get('cable_infrastructure',[]):
        code=row['cable_code'];key=reverse.get(row['infrastructure_code'])
        if key is None or row.get('physical_link_id',key)!=key:_fail('CABLE_INF_MODEL_BINDING')
        grouped[code].append((row['order'],key))
    result={}
    for code,rows in grouped.items():
        rows.sort()
        if [order for order,_ in rows]!=list(range(len(rows))):_fail('CABLE_PATH_ORDER')
        result[code]=[key for _,key in rows]
    return result


def verify_shared_well_package(package,parent_package,physical,parent_physical,ledger,parent_ledger,
                               *,mode=None,cable_rates=None):
    """Check unchanged optical contracts and rebuild all paths from INF aliases.

    A source optical arc that loses its entire physical path is rejected; no
    zero-line or new NULL logical-patch exception is invented by this gate.
    Geometry feasibility is checked separately by ``verify_shared_wells``.
    """
    pa=physical['shared_well_optimization']['point_aliases'];la=physical['shared_well_optimization']['link_aliases']
    oldpoints=_models(parent_package,'PTECH');newpoints=_models(package,'PTECH')
    oldinfra=_models(parent_package,'INFRASTRUCTURE');newinfra=_models(package,'INFRASTRUCTURE')
    if set(oldpoints)!=set(parent_physical['points']) or set(newpoints)!=set(physical['points']):_fail('PACKAGE_POINT_MODELS')
    if set(oldinfra)!={r['link_id'] for r in parent_physical['links']} or set(newinfra)!={r['link_id'] for r in physical['links']}:_fail('PACKAGE_LINK_MODELS')
    links=_index(physical['links'],'link_id');oldlinks=_index(parent_physical['links'],'link_id')
    ptrows=_rows(package,'PTECH');infrows=_rows(package,'INFRASTRUCTURE')
    if set(ptrows)!=set(newpoints.values()) or set(infrows)!=set(newinfra.values()):_fail('PACKAGE_PHYSICAL_CARDINALITY')
    for key,code in newpoints.items():
        row=ptrows[code]
        if row['properties']['TYPE']!=physical['points'][key]['type'] or _metric(row,package,physical).distance(_g(physical['points'][key]['geometry']))>TOL:_fail('PACKAGE_POINT_GEOMETRY')
    for key,code in newinfra.items():
        row=infrows[code];link=links[key];g=_metric(row,package,physical)
        if g.hausdorff_distance(_g(link['geometry']))>TOL or abs(g.length-link['length_m'])>TOL:_fail('PACKAGE_INF_GEOMETRY')
        if (row['properties']['ORIGINE'],row['properties']['EXTREMITE'])!=(newpoints[link['from_id']],newpoints[link['to_id']]):_fail('PACKAGE_INF_ENDPOINTS')
        _same(row['properties']['LONGUEUR'],link['length_m'],'PACKAGE_INF_LENGTH')
    for layer in ('SITE','IMB','ZPM','ZNRO'):
        if package['layers'].get(layer,[])!=parent_package['layers'].get(layer,[]):_fail('FIXED_SOURCE_LAYER_'+layer)
    if package['relationships'].get('premise_pbo')!=parent_package['relationships'].get('premise_pbo'):_fail('FORMAL_IMB_ASSIGNMENT')
    boxes=_rows(package,'BOITE');oldboxes=_rows(parent_package,'BOITE')
    if set(boxes)!=set(oldboxes):_fail('OPTICAL_BOX_IDENTITIES')
    oldpoint_by_code={code:key for key,code in oldpoints.items()}
    for code,row in boxes.items():
        before=oldboxes[code];bp=row['properties'];op=before['properties'];oldpoint=oldpoint_by_code.get(op['CODE_PTC'])
        if oldpoint is None:_fail('SOURCE_BOX_SUPPORT')
        target=pa[oldpoint]
        if bp.get('CODE_PTC')!=newpoints[target] or _metric(row,package,physical).distance(_g(physical['points'][target]['geometry']))>TOL:_fail('CODE_PTC_OR_BOX_GEOMETRY')
        if op['TYPE']=='PBO' and (target!=oldpoint or _metric(row,package,physical).distance(_metric(before,parent_package,parent_physical))>TOL):_fail('FIXED_HANDOFF_PBO')
        allowed={'CODE_PTC','X','Y'}
        if {k:v for k,v in bp.items() if k not in allowed}!={k:v for k,v in op.items() if k not in allowed}:_fail('BOX_SPEC_OR_MODE_CHANGED')
    for row in package['layers'].get('SITE',[]):
        point=_metric(row,parent_package,parent_physical)
        matches=[key for key,r in parent_physical['points'].items() if _g(r['geometry']).distance(point)<=TOL]
        if (len(matches)!=1 or pa[matches[0]]!=matches[0] or
                _g(physical['points'][matches[0]]['geometry']).distance(point)>TOL):_fail('FIXED_SITE_SUPPORT')
    mounts=Counter(row['properties']['CODE_PTC'] for row in boxes.values())
    if any(row['properties'].get('NB_BOITIERS')!=mounts[code] for code,row in ptrows.items()):_fail('MOUNT_COUNTS')
    oldpaths=_paths(parent_package,oldinfra);paths=_paths(package,newinfra)
    cables=_rows(package,'CABLE');oldcables=_rows(parent_package,'CABLE')
    if set(cables)!=set(oldcables):_fail('OPTICAL_CABLE_IDENTITIES')
    if _digest(_index(ledger.get('cables',[]),'cable_code'))!=_digest(_index(parent_ledger.get('cables',[]),'cable_code')):_fail('RESERVED_CORES_CHANGED')
    reservations=_index(ledger.get('cables',[]),'cable_code')
    if set(reservations)!=set(cables):_fail('RESERVATION_COVERAGE')
    devices={**_rows(package,'SITE'),**boxes};rates=cable_rates or {1:16.,12:22.,24:28.,48:40.,72:52.,144:88.,288:160.}
    measured=0.;old_measured=0.;cost=0.;old_cost=0.
    for code,row in cables.items():
        before=oldcables[code];props=row['properties'];op=before['properties']
        if {k:v for k,v in props.items() if k not in {'LONGUEUR','CODE_INFRA'}}!={k:v for k,v in op.items() if k not in {'LONGUEUR','CODE_INFRA'}}:_fail('OPTICAL_TOPOLOGY_OR_CORE_CHANGED')
        original_path=oldpaths.get(code,[]);expected=[]
        for key in original_path:
            value=la[key]
            if value is not None and (not expected or value!=expected[-1]):expected.append(value)
        if not expected:_fail('ZERO_OPTICAL_PATH_REQUIRES_SEPARATE_POLICY')
        if paths.get(code)!=expected:_fail('OPTICAL_PHYSICAL_PATH_CHANGED')
        if row['geometry'] is None or before['geometry'] is None:_fail('UNMEASURED_OR_ZERO_OPTICAL_ROUTE')
        oldline=_metric(before,parent_package,parent_physical);first=oldlinks[original_path[0]]
        start=min((first['from_id'],first['to_id']),key=lambda k:_g(parent_physical['points'][k]['geometry']).distance(Point(oldline.coords[0])))
        cursor=pa[start];coordinates=[]
        for key in expected:
            link=links[key];xy=list(_g(link['geometry']).coords)
            if link['from_id']==cursor:cursor=link['to_id']
            elif link['to_id']==cursor:cursor=link['from_id'];xy.reverse()
            else:_fail('OPTICAL_PATH_INCIDENCE')
            if coordinates and Point(coordinates[-1]).distance(Point(xy[0]))>TOL:_fail('OPTICAL_PATH_GAP')
            coordinates.extend(xy if not coordinates else xy[1:])
        expected_line=LineString(coordinates);actual=_metric(row,package,physical)
        if not actual.is_simple or actual.length<=0 or actual.hausdorff_distance(expected_line)>TOL or abs(actual.length-expected_line.length)>TOL:_fail('OPTICAL_PATH_COVERAGE')
        _same(props.get('LONGUEUR'),expected_line.length,'OPTICAL_LENGTH')
        for field,xy in [('ORIGINE',actual.coords[0]),('EXTREMITE',actual.coords[-1])]:
            if props[field] not in devices or Point(xy).distance(_metric(devices[props[field]],package,physical))>TOL:_fail('OPTICAL_DEVICE_ENDPOINT')
        r=reservations[code]
        if r['cable_capacity_cores']!=props['CAPACITE'] or r['planned_reserved_cores']>props['CAPACITE']:_fail('CORE_CAPACITY')
        rate=rates.get(props['CAPACITE'])
        if rate is None:_fail('CABLE_RATE_UNDECLARED')
        measured+=expected_line.length;old_measured+=oldline.length
        cost+=expected_line.length*rate;old_cost+=oldline.length*rate
    variable=physical['cost']['civil_base']+physical['cost']['technical_points']+cost
    previous=parent_physical['cost']['civil_base']+parent_physical['cost']['technical_points']+old_cost
    selected_mode=mode or physical['shared_well_optimization'].get('mode','COST')
    if selected_mode=='COST' and variable>previous+.01:_fail('WHOLE_NETWORK_COST_INCREASE')
    if selected_mode=='LENGTH' and physical['civil_m']+measured>parent_physical['civil_m']+old_measured+TOL:_fail('WHOLE_NETWORK_LENGTH_INCREASE')
    if selected_mode not in {'COST','LENGTH'}:_fail('OBJECTIVE_MODE')
    if 'field_convergence' in package:
        from .design_field_convergence import validate_field_convergence
        validate_field_convergence(package)
    return dict(status='PASS',scope='FIXED_OPTICAL_CONTRACT_AND_REBUILT_SHARED_PIPE_PATHS',
        cable_count=len(cables),box_count=len(boxes),measured_cable_m=measured,
        variable_cost_delta_mad=variable-previous,measured_cable_delta_m=measured-old_measured,
        reserved_cores_unchanged=True,formal_imb_assignment_unchanged=True,
        fixed_site_and_handoff_pbo_verified=True,automatic_optical_splices_created=False,
        zero_optical_route_policy='REJECTED',global_optimum_claimed=False,
        source_fingerprints=dict(parent_package=_digest(parent_package),package=_digest(package),
            physical=_digest(physical),parent_physical=_digest(parent_physical),ledger=_digest(ledger)))
