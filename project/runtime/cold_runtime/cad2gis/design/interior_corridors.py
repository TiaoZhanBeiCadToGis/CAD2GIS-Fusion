"""Bounded central shared-corridor proposals inside admitted free ground.

Axes are candidate geometry, not an asserted access right or an optimal tree.
A closed courtyard gets an internal spine but never an invented roof passage.
"""
import math
import time
from shapely.geometry import Point,LineString
from shapely.ops import unary_union,nearest_points
from .access_catalog import _lines


def within_free_ground(line,free,*,expanded=None):
    """Use the same micrometer tolerance as existing surface-route checks.

    Projected-coordinate clipping can leave subnanometer endpoint slivers;
    they must not erase an otherwise valid corridor. This does not admit a
    measurable crossing through a roof, pavement or excluded resource.
    """
    return (free.buffer(1e-6) if expanded is None else expanded).covers(line)


def propose_interior_spines(*,free,boundaries,max_link_m,regions=(),protected_points=(),deadline_at=None):
    def tick():
        if deadline_at is not None and time.monotonic()>=deadline_at:raise TimeoutError('INTERIOR_CORRIDOR_DEADLINE')
    tick()
    if (free.is_empty or not free.is_valid or free.geom_type not in {'Polygon','MultiPolygon'}
        or type(max_link_m) not in (int,float) or not math.isfinite(max_link_m) or max_link_m<=0):
        raise ValueError('INTERIOR_CORRIDOR_INPUT')
    protected=list(protected_points);border=unary_union(boundaries);expanded=free.buffer(1e-6)
    def parts(g):return list(g.geoms) if hasattr(g,'geoms') else [g]
    def canonical(line):
        xy=tuple(line.coords);return LineString(min(xy,tuple(reversed(xy))))
    def permitted(line):
        return (line.length>1e-6 and within_free_ground(line,free,expanded=expanded)
            and not any(line.distance(p)<1e-7 for p in protected))
    pool={}
    # Include complete free components as well as independently interpreted
    # open strips; a large surrounding component must not hide a narrow yard.
    for raw in [free,*regions]:
        tick()
        for region in parts(raw.intersection(free)):
            if region.geom_type=='Polygon' and region.area>=4.:
                normalized=region.normalize();pool[normalized.wkb_hex]=normalized
    selected=sorted(pool.values(),key=lambda g:(-g.area,g.wkb_hex))[:24]
    spines=[]
    for region in selected:
        tick();xy=list(region.minimum_rotated_rectangle.exterior.coords)[:4]
        if len(xy)!=4:continue
        mids=[Point((xy[i][0]+xy[(i+1)%4][0])/2,(xy[i][1]+xy[(i+1)%4][1])/2) for i in range(4)]
        axes=[LineString([mids[i],mids[i+2]]) for i in (0,1)]
        for axis in sorted(axes,key=lambda g:(-g.length,canonical(g).wkb_hex)):
            for segment in _lines(axis.intersection(region)):
                if segment.length>=4. and permitted(segment):spines.append(canonical(segment))
    spines=sorted({g.wkb_hex:g for g in spines}.values(),key=lambda g:(-g.length,g.wkb_hex))[:64]
    connectors=[]
    if not border.is_empty:
        for line in spines:
            tick()
            for ratio in (0.,.5,1.):
                a=line.interpolate(ratio,normalized=True);b=nearest_points(a,border)[1]
                link=LineString([a,b])
                if link.length<=max_link_m and permitted(link):connectors.append(canonical(link))
    tick()
    lines=sorted((canonical(g) for g in _lines(unary_union([*spines,*connectors])) if permitted(g)),key=lambda g:g.wkb_hex)
    return dict(lines=lines,spines=spines,region_count=len(selected),
        permission_confirmed=False,construction_grade=False,method='FREE_REGION_PRINCIPAL_AXES_AND_CLEAR_STUBS_V1')
