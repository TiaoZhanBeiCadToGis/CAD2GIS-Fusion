"""Assemble independently interpreted PLAN surfaces from georeferenced imagery.

The acquisition manifest and raw public tiles are external to generation. Only
the v2 allowlisted geometry/provenance records cross the cold-worker boundary.
No manual design CABLE/BOITE/PTECH or earlier smart solution is opened here.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from pyproj import Transformer
from shapely.geometry import Polygon, box, mapping, shape
from shapely.ops import transform
from PIL import Image, ImageStat

WORK=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(WORK))
from cad2gis.design.surface_inputs import prepare_surface_input


def assemble(base_path,source_dir,output_dir,rules_path,prices_path):
    source=Path(source_dir);out=Path(output_dir);out.mkdir(parents=True,exist_ok=False)
    read=lambda p:json.loads(Path(p).read_text(encoding='utf8'))
    base=read(base_path);meta=read(source/'imagery-z18-acquisition.json')
    image=source/'world-imagery-z18.jpg'
    digest=hashlib.sha256(image.read_bytes()).hexdigest()
    if meta.get('sha256')!=digest:raise ValueError('IMAGE_DIGEST_MISMATCH')
    im=Image.open(image);im.verify();im=Image.open(image)
    if list(im.size)!=meta['size'] or max(ImageStat.Stat(im).stddev)<12:
        raise ValueError('REJECT_PLACEHOLDER_OR_BAD_IMAGE')
    e=meta['extent3857'];w,h=meta['size']
    to_source=Transformer.from_crs(3857,base['crs'],always_xy=True)
    def pixel(x,y):
        return to_source.transform(e[0]+x/w*(e[2]-e[0]),e[3]-y/h*(e[3]-e[1]))
    # Roof/ground interpretation only, from public imagery without telecom
    # overlays. The shadowed inner strip is a candidate courtyard, not a
    # surveyed public right of way. Ground height/entrance remain unconfirmed.
    context_id='96139ef9-205d-5f87-ae75-83426af3be3f'
    original=next(r for r in base['context'] if r['id']==context_id)
    inner_pixels=[(710,570),(879,383),(895,378),(921,397),
                  (743,589),(730,594)]
    outer=shape(original['geometry'])
    hole=Polygon([pixel(x,y) for x,y in inner_pixels])
    if not outer.contains(hole):raise ValueError('INTERPRETED_COURTYARD_OUTSIDE_SOURCE_ENVELOPE')
    roof=Polygon(outer.exterior.coords,holes=[list(hole.exterior.coords)])
    area=transform(to_source.transform,box(e[0]+3,e[1]+3,e[2]-3,e[3]-3))
    # QGIS-ready JSON arrays, with original context retained without mutation.
    geo=lambda g:json.loads(json.dumps(mapping(g)))
    surfaces=[dict(id='public-imagery-review-area',kind='REVIEW_AREA',geometry=geo(area),
        source_digest=digest,evidence='PUBLIC_IMAGERY_INTERPRETATION',confirmed=False,replaces_context_ids=[]),
        dict(id='left-residential-roof-and-courtyard',kind='ROOF',geometry=geo(roof),
        source_digest=digest,evidence='PUBLIC_IMAGERY_INTERPRETATION',confirmed=False,replaces_context_ids=[context_id]),
        dict(id='left-interpreted-courtyard-ground',kind='GROUND_CANDIDATE',geometry=geo(hole),
        source_digest=digest,evidence='PUBLIC_IMAGERY_INTERPRETATION',confirmed=False,replaces_context_ids=[])]
    value=prepare_surface_input(base,surfaces)
    rules=deepcopy(read(rules_path))
    rules['surface']=dict(road_widths={'residential':8.,'service':5.,'tertiary':12.,
        'secondary':16.,'primary':20.,'track':5.,'path':2.,'footway':2.},
        verge_m=1.,max_link_m=35.,crossing_spacing_m=35.,crossing_penalty_m=30.)
    audit=dict(mode='INDEPENDENT_PUBLIC_SURFACE_INTERPRETATION',source_base_input=str(Path(base_path).resolve()),
        base_input_digest=base['input_digest'],input_digest=value.input_digest,
        source_image=str(image.resolve()),source_image_digest=digest,source_metadata=meta,
        imagery_quality='VISUALLY_INSPECTED_REAL_Z18_IMAGE_Z19_PLACEHOLDERS_REJECTED',
        annotation=dict(roof_envelope_source_context=context_id,courtyard_pixels=inner_pixels,
            authority='RESEARCH_INTERPRETATION',image_date='UNCONFIRMED',
            pending=['SHADOWED_GROUND_VS_CANOPY_HEIGHT','COURTYARD_ENTRANCE_AND_RIGHT_OF_WAY',
                'ROOF_EDGE_ALIGNMENT','ROAD_EDGE_WIDTH_AND_VERGE','UNDERGROUND_UTILITIES']),
        policy_authority='RESEARCH_ASSUMPTION_NOT_ENGINEERING_STANDARD',
        crossing_penalty='30 equivalent civil metres for search, not a quoted work price',
        other_buildings='ORIGINAL_OSM_OUTLINES_RETAINED_WITH_NO_UNSUPPORTED_DETAIL_UPGRADE',
        manual_design_or_historical_candidates_read=False,full_inventory=len(value.premises),units=value.total_units)
    for name,r in [('input.json',value.to_record()),('rules.json',rules),('prices.json',read(prices_path)),('source-audit.json',audit)]:
        (out/name).write_text(json.dumps(r,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    return audit


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ['base','sources','output','rules','prices']:p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args();r=assemble(a.base,a.sources,a.output,a.rules,a.prices)
    print(json.dumps({k:r[k] for k in ['input_digest','full_inventory','units']},ensure_ascii=False))
