"""Independent geometry and quantity replay for a proposed façade scenario.

No producer code is imported. Roof geometry establishes a route constraint;
it does not establish permission, structural capacity, or installation status.
"""
from collections import Counter, defaultdict
from collections.abc import Mapping
import math

from shapely.affinity import translate
from shapely.geometry import Point, shape
from shapely.ops import unary_union


_TOL = 1e-4
_FIXED_POINT_TOL = 1e-7
_TYPES = {'CHAMBRE', 'IMMEUBLE', 'ANCRAGE FACADE'}
_MODES = {'SOUTERRAIN', 'FACADE', 'COLONNE MONTANTE'}


def _fail(reason):
    raise ValueError('FACADE_VERIFY_' + reason)


def _positive(value, name, *, zero=False):
    try:
        if isinstance(value, bool): _fail(name)
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        _fail(name)
    if not math.isfinite(number) or (number < 0 if zero else number <= 0): _fail(name)
    return number


def _same(actual, expected, name, tolerance=_TOL):
    if abs(_positive(actual, name, zero=True)-expected)>tolerance: _fail(name)


def _geometry(value, kind):
    if isinstance(value, Mapping) and 'geometry' in value:
        value=value['geometry']
    try:
        g=shape(value) if isinstance(value, Mapping) else value
        if g.geom_type != kind or g.is_empty or not g.is_valid: _fail('INVALID_'+kind.upper())
        if kind!='Polygon' and not all(math.isfinite(v) for xy in g.coords for v in xy): _fail('NONFINITE_GEOMETRY')
        if kind=='LineString' and (g.length<=0 or not g.is_simple): _fail('INVALID_ROUTE')
    except (AttributeError, KeyError, TypeError):
        _fail('INVALID_'+kind.upper())
    return g


def _covers(cover, geometry, tolerance=_TOL):
    x,y=cover.bounds[:2]
    return translate(cover,-x,-y).buffer(tolerance).covers(translate(geometry,-x,-y))


def _crosses_roof_interior(line, roof):
    x,y=roof.bounds[:2]
    interior=translate(roof,-x,-y).buffer(-_TOL)
    return not interior.is_empty and translate(line,-x,-y).intersection(interior).length>_TOL


def _link_index(physical):
    rows={}
    for row in physical.get('links',[]):
        identifier=row.get('link_id')
        if not identifier or identifier in rows: _fail('DUPLICATE_LINK_ID')
        rows[identifier]=row
    return rows


def verify_facade_network(candidate, parent, roofs, *, immutable_point_ids=(),
                          protected_chamber_ids=(), max_wall_offset_m=.6,
                          max_detour_ratio=1.15, max_entry_m=30., facade_each=100., facade_per_m=340.,
                          chamber_each=6000., building_entry_each=150., civil_per_m=340.):
    """Return independently recomputed audit or raise ``FACADE_VERIFY_*``.

    ``roofs`` maps immutable roof IDs to metric Polygon/GeoJSON geometries (or
    descriptors with ``geometry``). Anchors and façade links must declare
    ``facade_roof_id``; source point/link IDs and carrier lineage remain intact.
    Permission and construction status must remain explicitly unconfirmed.
    """
    offset=_positive(max_wall_offset_m,'WALL_OFFSET')
    detour=_positive(max_detour_ratio,'DETOUR_RATIO')
    entry_limit=_positive(max_entry_m,'ENTRY_LENGTH_LIMIT')
    if detour<1: _fail('DETOUR_RATIO')
    price={'CHAMBRE':_positive(chamber_each,'CHAMBER_PRICE'),
           'IMMEUBLE':_positive(building_entry_each,'BUILDING_PRICE'),
           'ANCRAGE FACADE':_positive(facade_each,'FACADE_PRICE')}
    civil_price=_positive(civil_per_m,'CIVIL_PRICE'); facade_price=_positive(facade_per_m,'FACADE_ROUTE_PRICE')
    if candidate.get('metric_crs')!=parent.get('metric_crs') or not candidate.get('metric_crs'):
        _fail('METRIC_CRS')
    if candidate.get('optical_splices_created') is not False: _fail('OPTICAL_SPLICE')
    if candidate.get('construction_grade') is not False: _fail('CONSTRUCTION_CLAIM')
    if candidate.get('permission_confirmed') is not False: _fail('PERMISSION_CLAIM')
    roof_index={key:_geometry(value,'Polygon') for key,value in roofs.items()}
    points=candidate.get('points',{}); old_points=parent.get('points',{})
    links=_link_index(candidate); old_links=_link_index(parent)
    if not points or set(points)!=set(old_points): _fail('POINT_IDENTITY')
    if not links or set(links)!=set(old_links): _fail('LINK_IDENTITY')
    immutable=set(immutable_point_ids); protected=set(protected_chamber_ids)
    if not (immutable|protected)<=set(points): _fail('PROTECTED_REFERENCE')
    positions={}; converted=[]; counts=Counter(); points_cost=0.; ownership={}
    for key,row in points.items():
        old=old_points[key]; point=_geometry(row.get('geometry'),'Point'); before=_geometry(old.get('geometry'),'Point')
        kind=row.get('type'); previous=old.get('type')
        if kind not in _TYPES or previous not in _TYPES: _fail('POINT_TYPE')
        distance=point.distance(before)
        if kind!=previous:
            if previous!='CHAMBRE' or kind!='ANCRAGE FACADE': _fail('UNSUPPORTED_TYPE_CHANGE')
            if key in immutable or key in protected:
                _fail('PROTECTED_CHAMBER_CONVERSION')
            if distance>offset+_TOL: _fail('POINT_MOVEMENT')
            converted.append(key)
        elif distance>_FIXED_POINT_TOL:
            _fail('UNCHANGED_POINT_MOVED')
        if (previous=='IMMEUBLE' or key in immutable or key in protected) and distance>_FIXED_POINT_TOL:
            _fail('IMMUTABLE_POINT_MOVED')
        if kind=='ANCRAGE FACADE':
            roof_id=row.get('facade_roof_id')
            if roof_id not in roof_index: _fail('ANCHOR_ROOF_OWNERSHIP')
            exterior=roof_index[roof_id].exterior
            if point.distance(exterior)>_TOL or before.distance(exterior)>offset+_TOL: _fail('ANCHOR_OFF_WALL')
            ownership[key]=roof_id
        _same(row.get('unit_cost'),price[kind],'POINT_UNIT_COST',1e-8)
        positions[key]=point; counts[kind]+=1; points_cost+=price[kind]
    if candidate.get('counts')!=dict(counts): _fail('COUNTS')
    geometries=[]; by_mode=defaultdict(list); incident=defaultdict(Counter); changed=[]; declared_length=0.
    for key,row in links.items():
        old=old_links[key]; line=_geometry(row.get('geometry'),'LineString'); before=_geometry(old.get('geometry'),'LineString')
        if (row.get('from_id'),row.get('to_id'))!=(old.get('from_id'),old.get('to_id')):
            _fail('LINK_ENDPOINT_IDENTITY')
        if row.get('source_carriers')!=old.get('source_carriers'): _fail('SOURCE_CARRIER_IDENTITY')
        for field,xy in (('from_id',line.coords[0]),('to_id',line.coords[-1])):
            endpoint=row[field]
            if endpoint not in positions or positions[endpoint].distance(Point(xy))>_TOL: _fail('LINK_ENDPOINT_GEOMETRY')
        mode=row.get('mode','SOUTERRAIN'); previous_mode=old.get('mode','SOUTERRAIN')
        if mode not in _MODES: _fail('LINK_MODE')
        _same(row.get('length_m'),line.length,'LINK_LENGTH')
        if line.length>before.length*detour+_TOL: _fail('LINK_DETOUR')
        altered=not line.equals_exact(before,_FIXED_POINT_TOL) or mode!=previous_mode
        if altered:
            if not {row['from_id'],row['to_id']} & set(converted): _fail('UNCONTROLLED_ROUTE_CHANGE')
            changed.append(key)
        if mode=='FACADE':
            roof_id=row.get('facade_roof_id')
            if roof_id not in roof_index: _fail('LINK_ROOF_OWNERSHIP')
            if not _covers(roof_index[roof_id].exterior,line): _fail('ROUTE_OFF_ROOF_EXTERIOR')
            for endpoint in (row['from_id'],row['to_id']):
                if points[endpoint]['type']=='CHAMBRE': _fail('FACADE_CHAMBER_ENDPOINT')
                if points[endpoint]['type']=='ANCRAGE FACADE' and ownership[endpoint]!=roof_id:
                    _fail('LINK_ANCHOR_ROOF_MISMATCH')
        elif mode=='COLONNE MONTANTE' and altered:
            roof_id=row.get('facade_roof_id')
            if roof_id not in roof_index or not _covers(roof_index[roof_id],line):
                _fail('ENTRY_ROOF_COVERAGE')
            endpoints=(row['from_id'],row['to_id'])
            anchors=[n for n in endpoints if points[n]['type']=='ANCRAGE FACADE']
            buildings=[n for n in endpoints if points[n]['type']=='IMMEUBLE']
            if len(anchors)!=1 or len(buildings)!=1 or ownership[anchors[0]]!=roof_id:
                _fail('ENTRY_ANCHOR_BUILDING_OWNERSHIP')
            if old_points[buildings[0]]['type']!='IMMEUBLE' or line.length>entry_limit+_TOL:
                _fail('ENTRY_BUILDING_OR_LENGTH')
            if previous_mode not in {'SOUTERRAIN','COLONNE MONTANTE'}:
                _fail('UNSUPPORTED_ENTRY_MODE_CHANGE')
            if not _covers(before,line,offset+_TOL) or not _covers(line,before,offset+_TOL):
                _fail('ENTRY_CORRIDOR_CHANGE')
            if any(Point(xy).distance(line)>_TOL for xy in list(before.coords)[1:-1]):
                _fail('ENTRY_INTERIOR_CHANGED')
        elif altered:
            if mode!=previous_mode: _fail('UNSUPPORTED_MODE_CHANGE')
            if not _covers(before,line,offset+_TOL) or not _covers(line,before,offset+_TOL): _fail('GROUND_CORRIDOR_CHANGE')
            if any(Point(xy).distance(line)>_TOL for xy in list(before.coords)[1:-1]): _fail('GROUND_INTERIOR_CHANGED')
            if any(_crosses_roof_interior(line,roof) for roof in roof_index.values()):
                _fail('GROUND_ROUTE_CROSSES_ROOF')
        for endpoint in (row['from_id'],row['to_id']): incident[endpoint][mode]+=1
        geometries.append(line); by_mode[mode].append(line); declared_length+=line.length
    for key in ownership:
        if incident[key]['FACADE']<1 or incident[key]['SOUTERRAIN']>1: _fail('ANCHOR_INCIDENT_MODES')
    network=unary_union(geometries)
    if abs(declared_length-network.length)>_TOL: _fail('DUPLICATE_CIVIL_GEOMETRY')
    _same(candidate.get('civil_m'),network.length,'CIVIL_QUANTITY')
    lengths={mode:unary_union(rows).length for mode,rows in by_mode.items()}
    if abs(sum(lengths.values())-network.length)>_TOL: _fail('CONFLICTING_INSTALLATION_MODES')
    civil_cost=sum(length*(facade_price if mode=='FACADE' else civil_price) for mode,length in lengths.items())
    costs=dict(civil_base=civil_cost,technical_points=points_cost,chamber_amortization=0.)
    for key,value in costs.items():
        _same(candidate.get('cost',{}).get(key),value,'COST_'+key.upper(),.01 if key=='civil_base' else _TOL)
    policy=candidate.get('policy',{})
    expected=dict(chamber_each=chamber_each,building_entry_each=building_entry_each,civil_per_m=civil_per_m,
                  facade_each=facade_each,facade_per_m=facade_per_m)
    for key,value in expected.items():
        if key in policy: _same(policy[key],value,'POLICY_'+key.upper(),1e-8)
    return dict(status='PASS',verifier='INDEPENDENT_FACADE_RECORD_REPLAY_V1',counts=dict(counts),
        cost=costs,civil_m=network.length,length_m_by_mode=lengths,converted_points=sorted(converted),
        changed_links=sorted(changed),anchor_roof_ownership=ownership,
        bounds=dict(max_wall_offset_m=offset,max_detour_ratio=detour,max_entry_m=entry_limit,geometry_tolerance_m=_TOL),
        permission_confirmed=False,construction_grade=False,optical_splices_created=False,
        checks=['SOURCE_IDENTITIES','IMMUTABLE_AND_PROTECTED_POINTS','ROOF_EXTERIOR_GEOMETRY',
                'ANCHOR_INCIDENT_MODES','OWNED_ROOF_BUILDING_ENTRIES','ENDPOINT_CONTINUITY','BOUNDED_DETOURS','COUNTS_AND_COST'])
