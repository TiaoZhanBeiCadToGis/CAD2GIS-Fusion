"""Source-bound image interpretation; never a source of surveyed precision."""
from copy import deepcopy
import math
import re
import json
from pyproj import CRS, Transformer
from shapely.geometry import box, shape, mapping
from shapely.ops import transform, unary_union
from cad2gis.scene.models import fingerprint
from .mode_inputs import validate_design_input
from .surface_inputs import prepare_surface_input


def stage_ground_interpretation(base, specification, image_meta):
    """Return a v2 input and separate semantic/alignment evidence.

    Roof replacements remove ground only where an explicit independent ground
    polygon explains the residual. Controls measure residuals; no warp is applied.
    """
    value=validate_design_input(base);spec=deepcopy(specification);meta=image_meta
    required={'source_image_sha256','roofs','ground','roads','controls'}
    if not required<=set(spec) or set(spec)-required-{'road_review_pixel_geometry','uncertain','outdoor_corridors'}:
        raise ValueError('GROUND_INTERPRETATION_FIELDS')
    digest=spec['source_image_sha256']
    if not isinstance(digest,str) or re.fullmatch('[a-f0-9]{64}',digest) is None or digest!=meta.get('sha256'):
        raise ValueError('GROUND_SOURCE_IMAGE_BINDING')
    extent=meta.get('extent3857',[]);size=meta.get('size',[])
    finite=lambda v:type(v) in (int,float) and math.isfinite(v)
    if (len(extent)!=4 or not all(finite(x) for x in extent) or extent[0]>=extent[2] or extent[1]>=extent[3]
        or len(size)!=2 or any(type(x) is not int or x<=0 for x in size)):
        raise ValueError('GROUND_IMAGE_EXTENT')
    w,h=size;pixel_area=box(0,0,w,h);to_base=Transformer.from_crs(3857,value.crs,always_xy=True)
    def pixel_to_base(x,y,z=None):
        return to_base.transform(extent[0]+x/w*(extent[2]-extent[0]),extent[3]-y/h*(extent[3]-extent[1]))
    def geometry(raw):
        if not isinstance(raw,dict) or set(raw)!={'type','coordinates'}:raise ValueError('GROUND_PIXEL_GEOMETRY')
        json.dumps(raw,allow_nan=False)
        g=shape(raw)
        if (g.geom_type not in {'Polygon','MultiPolygon'} or g.is_empty or not g.is_valid
            or not all(finite(x) for x in g.bounds) or not pixel_area.covers(g)):
            raise ValueError('GROUND_PIXEL_GEOMETRY')
        return transform(pixel_to_base,g)
    def row(key,kind,g,ids=()):
        return dict(id=key,kind=kind,geometry=json.loads(json.dumps(mapping(g))),source_digest=digest,
                    evidence='PUBLIC_IMAGERY_INTERPRETATION',confirmed=False,replaces_context_ids=list(ids))
    rows=[row('ground-image-review-area','REVIEW_AREA',transform(pixel_to_base,pixel_area))];roles={}
    for r in spec['roofs']:
        if set(r)!={'id','context_ids','pixel_geometry'}:raise ValueError('GROUND_ROOF_FIELDS')
        rows.append(row(r['id'],'ROOF',geometry(r['pixel_geometry']),r['context_ids']))
    for r in spec.get('uncertain',[]):
        if set(r)!={'id','context_ids','pixel_geometry'}:raise ValueError('GROUND_UNCERTAIN_FIELDS')
        rows.append(row(r['id'],'UNCERTAIN_AREA',geometry(r['pixel_geometry']),r['context_ids']))
    for r in spec['ground']:
        if set(r)!={'id','role','pixel_geometry'} or r['role'] not in {'COURTYARD','LANE','OPEN_GROUND','ROAD_VERGE'}:
            raise ValueError('GROUND_SEMANTIC_ROLE')
        rows.append(row(r['id'],'GROUND_CANDIDATE',geometry(r['pixel_geometry'])));roles[r['id']]=r['role']
    corridor_reviews=[]
    source_roofs={r['id']:shape(r['geometry']) for r in rows if r['kind']=='ROOF'}
    roof_reviews={key:set() for key in source_roofs}
    for r in spec.get('outdoor_corridors',[]):
        if (set(r)!={'id','pixel_geometry','review_digest'} or not isinstance(r['review_digest'],str)
            or re.fullmatch('[a-f0-9]{64}',r['review_digest']) is None):
            raise ValueError('GROUND_CORRIDOR_REVIEW_BINDING')
        g=geometry(r['pixel_geometry'])
        if any(g.covers(shape(p['geometry'])) for p in value.premises if p['geometry']):
            raise ValueError('GROUND_CORRIDOR_PREMISE_CONFLICT')
        touched=[]
        for roof in rows:
            if roof['kind']!='ROOF':continue
            original=source_roofs[roof['id']]
            if g.intersection(original).area<=0:continue
            remaining=shape(roof['geometry']).difference(g)
            if remaining.is_empty or remaining.geom_type not in {'Polygon','MultiPolygon'}:
                raise ValueError('GROUND_CORRIDOR_REMOVES_ROOF')
            roof['geometry']=json.loads(json.dumps(mapping(remaining)))
            roof_reviews[roof['id']].add(r['review_digest'])
            digests=sorted(roof_reviews[roof['id']])
            roof.update(evidence='HUMAN_REVIEWED_GROUND_HYPOTHESIS',
                review_digest=digests[0] if len(digests)==1 else fingerprint(digests))
            touched.append(roof['id'])
        if not touched:raise ValueError('GROUND_CORRIDOR_NO_ROOF_CONTACT')
        corridor=row(r['id'],'GROUND_CANDIDATE',g)
        corridor.update(evidence='HUMAN_REVIEWED_GROUND_HYPOTHESIS',review_digest=r['review_digest'])
        rows.append(corridor);roles[r['id']]='OUTDOOR_CORRIDOR_CANDIDATE'
        corridor_reviews.append(dict(id=r['id'],review_digest=r['review_digest'],revised_roofs=touched,
            position_and_width_confirmed=False,permission_confirmed=False))
    road_shapes=[]
    for r in spec['roads']:
        if set(r)!={'id','pixel_geometry'}:raise ValueError('GROUND_ROAD_FIELDS')
        g=geometry(r['pixel_geometry']);road_shapes.append(g)
        rows.append(row(r['id'],'ROAD_CANDIDATE',g))
    if road_shapes:
        if 'road_review_pixel_geometry' not in spec:raise ValueError('GROUND_ROAD_REVIEW_REQUIRED')
        reviewed=geometry(spec['road_review_pixel_geometry'])
        if not reviewed.covers(unary_union(road_shapes)):raise ValueError('GROUND_ROAD_REVIEW_COVERAGE')
        rows.append(row('ground-road-review-area','ROAD_REVIEW_AREA',reviewed))
    elif 'road_review_pixel_geometry' in spec:raise ValueError('GROUND_ROAD_REVIEW_WITHOUT_ROADS')
    raw=value.to_record();raw.pop('input_digest');raw.pop('surfaces',None);raw['version']='1';raw['input_digest']=fingerprint(raw)
    result=prepare_surface_input(raw,rows).to_record()
    result['pending']=sorted(set(result['pending']+['GROUND_GEOMETRY_IMAGE_INTERPRETED_NOT_SURVEYED',
        'GROUND_IMAGE_DATE_AND_ALIGNMENT_NOT_FIELD_CONFIRMED','GROUND_ACCESS_AND_CONSTRUCTION_PERMISSIONS_UNCONFIRMED']))
    result.pop('input_digest');result['input_digest']=fingerprint(result)
    result=validate_design_input(result).to_record()
    metric=CRS.from_user_input(value.crs)
    to_metric=Transformer.from_crs(metric,3857 if not metric.is_projected else metric,always_xy=True)
    controls=[]
    for c in spec['controls']:
        if set(c)!={'image_px','reference_xy'} or any(len(c[k])!=2 or not all(finite(x) for x in c[k]) for k in c):
            raise ValueError('GROUND_CONTROL_POINT')
        if not 0<=c['image_px'][0]<=w or not 0<=c['image_px'][1]<=h:raise ValueError('GROUND_CONTROL_POINT')
        image=to_metric.transform(*pixel_to_base(*c['image_px']));reference=to_metric.transform(*c['reference_xy'])
        controls.append([reference[0]-image[0],reference[1]-image[1]])
    alignment=dict(status='MEASURED_RESIDUALS_ONLY' if controls else 'NOT_MEASURED',control_count=len(controls),
        rmse_m=math.sqrt(sum(x*x+y*y for x,y in controls)/len(controls)) if controls else None,
        suggested_translation_m=[sum(v[i] for v in controls)/len(controls) for i in range(2)] if controls else None,
        residuals_m=controls,metric_crs='EPSG:3857' if not metric.is_projected else metric.to_string(),
        applied_transform=None,earth_distance_precision_confirmed=False)
    audit=dict(source_image_sha256=digest,specification_digest=fingerprint(spec),base_input_digest=value.input_digest,
        manual_design_read=False,survey_grade=False,alignment=alignment,ground_roles=roles,
        roof_groups=len(spec['roofs']),image_date=meta.get('image_date','UNCONFIRMED'),
        uncertain_groups=len(spec.get('uncertain',[])),
        interpretation_status='SOURCE_IMAGE_INTERPRETED_REQUIRES_FIELD_REVIEW')
    if corridor_reviews:audit['outdoor_corridor_reviews']=corridor_reviews
    return result,audit
