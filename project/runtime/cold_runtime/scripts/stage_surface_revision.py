"""Stage independent imagery interpretation without reading any design answer."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from shapely.geometry import Polygon,mapping,shape
from shapely.ops import transform,unary_union
from pyproj import Transformer
from cad2gis.design.independent_runs import read,dump,sha
from cad2gis.scene.models import fingerprint
from cad2gis.design.mode_inputs import validate_design_input


def stage(base,interpretation,imagery_meta,output):
    base,interpretation,imagery_meta=Path(base),Path(interpretation),Path(imagery_meta)
    value=validate_design_input(read(base)).to_record();spec=read(interpretation);meta=read(imagery_meta)
    if value['version']!='2' or value['crs']!='EPSG:4326':raise ValueError('SURFACE_REVISION_V2_GEOGRAPHIC_REQUIRED')
    if set(spec)!={'source_image_sha256','pixel_uncertainty','openings','road_polygons','road_review_margin_px'}:raise ValueError('SURFACE_REVISION_FIELDS')
    if spec['source_image_sha256']!=meta['sha256']:raise ValueError('SURFACE_REVISION_IMAGE_BINDING')
    if type(spec['pixel_uncertainty']) not in (int,float) or spec['pixel_uncertainty']<=0:raise ValueError('SURFACE_REVISION_PRECISION')
    w,h=meta['size'];e=meta['extent3857'];to_geo=Transformer.from_crs(3857,value['crs'],always_xy=True)
    def pixel_to_geo(x,y):return to_geo.transform(e[0]+x/w*(e[2]-e[0]),e[3]-y/h*(e[3]-e[1]))
    def record(key,kind,g,ids=()):return dict(id=key,kind=kind,geometry=json.loads(json.dumps(mapping(g))),source_digest=meta['sha256'],
        evidence='PUBLIC_IMAGERY_INTERPRETATION',confirmed=False,replaces_context_ids=list(ids))
    originals={r['id']:r for r in value['context'] if r['role']=='buildings'}
    bound={k for r in value['surfaces'] for k in r['replaces_context_ids']};changes=[]
    for i,row in enumerate(spec['openings']):
        if set(row)!={'context_id','pixel_polygons'} or row['context_id'] in bound:raise ValueError('SURFACE_REVISION_REPLACEMENT')
        key=row['context_id'];old=shape(originals[key]['geometry'])
        opening=unary_union([transform(pixel_to_geo,Polygon(coords)) for coords in row['pixel_polygons']])
        roof=old.difference(opening)
        if roof.is_empty or not roof.is_valid or not opening.is_valid:raise ValueError('SURFACE_REVISION_ROOF')
        value['surfaces'] += [record('image-roof-revision-'+str(i),'ROOF',roof,[key]),record('image-open-ground-'+str(i),'GROUND_CANDIDATE',opening)]
        bound.add(key);changes.append(dict(context_id=key,area_removed_degree2=old.difference(roof).area))
    if spec['road_polygons']:
        roads=unary_union([Polygon(coords) for coords in spec['road_polygons']])
        margin=spec['road_review_margin_px']
        if type(margin) not in (int,float) or not 0<margin<=20:raise ValueError('SURFACE_REVISION_ROAD_MARGIN')
        value['surfaces'] += [record('image-road-review','ROAD_REVIEW_AREA',transform(pixel_to_geo,roads.buffer(margin))),
            record('image-road-candidate','ROAD_CANDIDATE',transform(pixel_to_geo,roads))]
    value['pending']=sorted(set(value['pending']+['IMAGERY_ROAD_SURFACES_AND_OPENINGS_ARE_UNCONFIRMED_CANDIDATES',
        'COARSE_ENVELOPES_HAVE_PENDING_BUILDING_PASSAGE_ALTERNATIVES_NOT_FREE_GROUND',
        'IMAGE_DATE_AND_FIELD_ALIGNMENT_UNCONFIRMED']))
    value.pop('input_digest');value['input_digest']=fingerprint(value)
    value=validate_design_input(value).to_record()
    output=Path(output);output.mkdir(parents=True,exist_ok=False);dump(output/'input.json',value)
    for name in ('rules.json','prices.json'):shutil.copy2(base.parent/name,output/name)
    rules=read(output/'rules.json');rules['surface'].update(coarse_passage_m=20.,coarse_passage_count=4)
    dump(output/'rules.json',rules)
    dump(output/'interpretation-audit.json',dict(source_image_sha256=meta['sha256'],interpretation_sha256=sha(interpretation),
        base_input_sha256=sha(base),manual_or_historical_routes_read=False,changes=changes,
        pixel_uncertainty=spec['pixel_uncertainty'],survey_grade=False,source_image_date='UNCONFIRMED'))
    print(dict(status='STAGED_UNCONFIRMED_SURFACE_REVISION',all_premises=len(value['premises']),all_units=value['total_units'],changes=changes),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('base','interpretation','imagery-meta','output'):p.add_argument('--'+key,type=Path,required=True)
    a=p.parse_args();stage(a.base,a.interpretation,a.imagery_meta,a.output)
