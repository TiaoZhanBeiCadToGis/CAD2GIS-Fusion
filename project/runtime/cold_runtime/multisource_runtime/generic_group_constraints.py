"""Project-declared entry limits over counting boundaries, never permissions."""
from shapely.geometry import Point,LineString,shape,mapping
from shapely.ops import unary_union
from shapely.errors import ShapelyError
from copy import deepcopy
import hashlib
import json
import math

EPS=.001


def contract(building_rows,groups):
    from courtyard_entry_routing import group_regions
    result=[]
    for group in group_regions(building_rows,deepcopy(groups)):
        maximum=group.get('maximum_entries',2)
        if type(maximum)is not int or maximum<1:raise ValueError('GROUP_ENTRY_LIMIT_POSITIVE_INTEGER')
        openings=group.get('unrestricted_openings',[])
        for geometry in openings:
            g=shape(geometry)
            if g.is_empty or not g.is_valid or g.geom_type not in {'LineString','Polygon'}:raise ValueError('GROUP_OPENING_GEOMETRY')
        result.append(dict(group,maximum_entries=maximum,unrestricted_openings=openings))
    return result


def district_group_constraints(building_rows,groups,owned_codes):
    """Keep full project counting regions for groups touched by this district.

    A physical group can contain buildings owned by several PMs. Its boundary,
    members, openings and entry quota are project assets; a district subset
    never gets a smaller region or an independent copy of the global quota.
    The final union must still be audited once against the project contract.
    """
    owned=set(owned_codes)
    relevant=[group for group in groups if owned.intersection(group.get('buildings',[]))]
    return contract(building_rows,relevant)


def local_strategy_groups(groups,owned_codes):
    """Return complete local groups eligible for a root's single-entry search."""
    owned=set(owned_codes)
    return deepcopy([group for group in groups if group.get('buildings')and
                     set(group['buildings']).issubset(owned)])


def derive_visible_openings(building_rows,groups,public_ground,counting_inset_m=.002):
    """Derive counting exemptions only for explicitly requested shared scope.

    Inputs must share the project's projected metre frame. The existing public
    polygon is never enlarged or replaced. A conservative inset is used only
    to recognize positive boundary linework on already admitted public ground;
    a point contact or a building-face/shared-seam endpoint grants no opening.
    Other scopes and their explicit opening contracts are copied unchanged.
    """
    output=deepcopy(groups)
    selected=[index for index,group in enumerate(output)if group.get('entry_count_scope')=='SHARED_NONOPENING']
    if not selected:return output
    if (type(counting_inset_m)not in(int,float)or not math.isfinite(counting_inset_m)or
        counting_inset_m<=EPS):raise ValueError('VISIBLE_OPENING_COUNTING_INSET_MUST_EXCEED_AUDIT_EPS')
    try:
        public=shape(public_ground.get('geometry',public_ground))if isinstance(public_ground,dict)else public_ground
        if public is None or public.is_empty or not public.is_valid or public.geom_type not in{'Polygon','MultiPolygon'}:
            raise ValueError('polygon required')
    except (ValueError,TypeError,AttributeError,ShapelyError)as error:
        raise ValueError('VISIBLE_OPENING_PUBLIC_POLYGON_REQUIRED')from error
    def geometry_hash(geometry):
        value=json.dumps(mapping(geometry),sort_keys=True,separators=(',',':'),allow_nan=False)
        return hashlib.sha256(value.encode('utf8')).hexdigest()
    def positive_lines(geometry):
        if geometry.is_empty:return []
        if geometry.geom_type in{'LineString','LinearRing'}:
            if geometry.length<=0:return []
            line=LineString(geometry.coords)
            if line.is_simple:return [line]
            # Keep every positive part without inventing a chord or dropping a
            # self-contact. Individual adjacent segments are always simple.
            return [LineString([a,b])for a,b in zip(line.coords,list(line.coords)[1:])if a!=b]
        return [line for part in getattr(geometry,'geoms',[])for line in positive_lines(part)]
    public_hash=geometry_hash(public);inset=public.buffer(-counting_inset_m)
    selected_contracts=contract(building_rows,[output[index]for index in selected])
    for index,counting in zip(selected,selected_contracts):
        if counting['maximum_entries']>2:raise ValueError('VISIBLE_OPENING_SHARED_NONOPENING_MAXIMUM_TWO')
        region=shape(counting['region']);parts=positive_lines(region.boundary.intersection(inset))
        output[index].update(maximum_entries=counting['maximum_entries'],
            unrestricted_openings=[mapping(line)for line in parts],
            unrestricted_openings_basis='DERIVED_COUNTING_EXEMPTION_ON_ALREADY_ADMITTED_PUBLIC_GROUND',
            unrestricted_openings_derivation=dict(counting_inset_m=float(counting_inset_m),
                counting_exemption_tolerance_m=EPS,physical_ground_unchanged=True,
                public_surface_or_core_modified=False,permission_surface_expanded=False,
                public_ground_geometry_sha256=public_hash,group_region_geometry_sha256=geometry_hash(region),
                region_basis=counting['region_basis'],positive_linestring_only=True,point_contacts_excluded=True))
    return output


def audit(geometries,groups):
    from courtyard_entry_routing import _points
    lines=unary_union([shape(g)if isinstance(g,dict)else g for g in geometries]);rows=[]
    for group in groups:
        region=shape(group['region']);openings=unary_union([shape(g)for g in group.get('unrestricted_openings',[])])
        contacts=[];exempt=[]
        for point in _points(lines.intersection(region.boundary)):
            local=lines.intersection(point.buffer(EPS*4))
            if local.intersection(region.buffer(-EPS)).is_empty or local.difference(region.buffer(EPS)).is_empty:continue
            target=exempt if openings.distance(point)<=EPS else contacts
            if all(point.distance(old)>EPS*2 for old in target):target.append(point)
        rows.append(dict(id=group['id'],entry_count=len(contacts),maximum_entries=group['maximum_entries'],
            unrestricted_opening_contacts=len(exempt),status='PASS'if len(contacts)<=group['maximum_entries']else 'FAIL',
            counting_boundary_basis=group['region_basis']))
    return dict(status='PASS'if all(row['status']=='PASS'for row in rows)else 'FAIL',groups=rows,
        optical_duplicates_deduplicated=True,counting_boundary_is_not_building=True)
