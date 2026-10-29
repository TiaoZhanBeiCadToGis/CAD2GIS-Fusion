"""Recover source XREF coordinate frames as separate geographic hypotheses."""
from functools import lru_cache
import math
from pyproj import CRS, Transformer


def reference_frames(doc):
    frames=[]
    for entity in doc.modelspace().query('INSERT'):
        block=doc.blocks.get(entity.dxf.name)
        if block is None or not block.block.is_xref:continue
        try:
            matrix=entity.matrix44();inverse=matrix.copy();inverse.inverse()
            origin=inverse.transform((0,0,0));x=inverse.transform((1,0,0));y=inverse.transform((0,1,0))
            affine=[x.x-origin.x,y.x-origin.x,x.y-origin.y,y.y-origin.y,origin.x,origin.y]
            if not all(math.isfinite(v) for v in affine):continue
            frames.append(dict(handle=entity.dxf.handle,block=entity.dxf.name,
                reference_path=str(block.block.dxf.xref_path),
                content_present=bool(len(block)),cad_to_reference_matrix=affine,
                authority='SOURCE_XREF_INSERT_TRANSFORM',source_epsg=None))
        except (ValueError,ZeroDivisionError,AttributeError):continue
    return frames


@lru_cache(maxsize=1)
def _catalog():
    from pyproj.database import query_crs_info
    return tuple((int(r.code),r.name) for r in query_crs_info(auth_name='EPSG')
        if r.name.startswith(('CGCS2000 /','Xian 1980 /','Beijing 1954 /'))
        and 'Gauss-Kruger CM ' in r.name)


@lru_cache(maxsize=128)
def _transform(epsg):return Transformer.from_crs(epsg,4326,always_xy=True)


def locate_reference_grids(features, frames, area, *, source_epsg=None):
    result=dict(schema_version='fiberweave-reference-grid-1',status='NO_CANDIDATE',candidates=[],
                formal_geometry_modified=False,source_epsg_inferred=False)
    if source_epsg:
        result['status']='SOURCE_EPSG_TAKES_PRIORITY';return result
    if area.get('status')!='AREA_IDENTIFIED' or not frames:return result
    place=area['matches'][0];west,south,east,north=place['bbox_wgs84']
    geometries=[f.geometry for f in features if f.geometry is not None and not f.geometry.is_empty]
    if not geometries:return result
    bounds=[g.bounds for g in geometries]
    x=(min(b[0] for b in bounds)+max(b[2] for b in bounds))/2
    y=(min(b[1] for b in bounds)+max(b[3] for b in bounds))/2
    for frame in frames:
        a,b,d,e,ox,oy=frame['cad_to_reference_matrix'];px=a*x+b*y+ox;py=d*x+e*y+oy
        if not (100000<px<900000 and 0<py<10000000):continue
        for epsg,name in _catalog():
            lon,lat=_transform(epsg).transform(px,py)
            if west<=lon<=east and south<=lat<=north:
                result['candidates'].append(dict(frame=frame,candidate_epsg=epsg,crs_name=name,
                    center_wgs84=[lon,lat],place_id=place['id'],role='MAP_REFERENCE_HYPOTHESIS',
                    datum_confirmed=False))
    if result['candidates']:result['status']='SOURCE_FRAME_LOCATED_IN_NAMED_AREA'
    return result
