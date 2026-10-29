"""Fast, non-authoritative filename and country/region context for intake.

Filenames describe a project; they are never stable asset identifiers. A country
candidate narrows review vocabulary, but cannot authorize a drawing grammar.
"""
from functools import lru_cache
from pathlib import Path
import hashlib, json, math, re, unicodedata

_COUNTRIES={
    'CHN':r'中国|重庆|武汉|\bCHINA\b',
    'IDN':r'印尼|印度尼西亚|\bINDONESIA\b',
    'MAR':r'摩洛哥|\bMOROCCO\b|\bMAROC\b',
    'CAN':r'加拿大|\bCANADA\b',
}
_PATTERNS={key:re.compile(pattern,re.I) for key,pattern in _COUNTRIES.items()}


def locate_source_area(annotations, *, catalog=None):
    """Resolve named geographic context; never manufacture a CAD transform."""
    if catalog is None:
        path = Path(__file__).resolve().parents[1]/'config/geography/source_places.json'
        catalog = json.loads(path.read_text(encoding='utf8')) if path.exists() else {'places': []}
    texts = [(str(a.handle), str(a.text_content or '')) for a in annotations]
    matches = []
    for place in catalog.get('places', []):
        patterns = place.get('required_text_patterns') or []
        refs = [[{'handle': h, 'text': t} for h,t in texts
                 if re.search(pattern, re.sub(r'\s+', '', unicodedata.normalize('NFKC', t)))] for pattern in patterns]
        if len(patterns) >= 2 and all(refs):
            matches.append({**place, 'source_evidence': refs})
    return {'status': 'AREA_IDENTIFIED' if len(matches)==1 else 'AREA_AMBIGUOUS' if matches else 'NO_AREA_MATCH',
            'matches': matches, 'scope': matches[0].get('scope', 'ADMINISTRATIVE_AREA') if len(matches)==1 else 'UNRESOLVED',
            'asset_transform_applied': False, 'source_epsg_inferred': False}


def filename_evidence(path):
    name=Path(path).name
    stem=' '.join(unicodedata.normalize('NFKC',Path(name).stem).split())
    sheet=re.search(r'(?<!\w)([A-Z]{1,5}[-_]\d{1,4})(?!\w)',stem,re.I)
    role=('subfeeder_candidate' if re.search(r'(?:^|[ _-])SF$',stem,re.I)
          else 'overall_plan' if '总平面' in stem else 'detail_plan' if '分平面' in stem else None)
    return {'filename':name,'project_label_candidate':stem,'sheet_id_candidate':sheet[1] if sheet else None,
            'drawing_role_candidate':role,'country_candidates':[k for k,p in _PATTERNS.items() if p.search(stem)],
            'source_ref':'SOURCE_FILENAME','authority':'CONTEXT_ONLY','engineering_approval':False,
            'naming_policy':'Use filename for project/display context; asset identity remains source hash + entity lineage. Never infer an official asset code or capacity from this label.'}


@lru_cache(maxsize=1)
def _boundaries():
    from shapely.geometry import shape
    from shapely.strtree import STRtree
    path=Path(__file__).resolve().parents[1]/'config/geography/ne_110m_admin_0_countries.geojson'
    if not path.exists():return None
    data=path.read_bytes();features=json.loads(data)['features']
    geometries=[shape(f['geometry']) for f in features]
    return STRtree(geometries),features,hashlib.sha256(data).hexdigest()


def source_context(path, detection, *, boundaries=None):
    filename=filename_evidence(path);embedded=detection.get('embedded_geodata') or {}
    country={'status':'UNKNOWN','candidates':[],'point':None,'profile_autoload':False,
             'authority':'COARSE_GEOGRAPHIC_CONTEXT_ONLY'}
    epsg=embedded.get('epsg');point=None;basis=None
    if epsg and embedded.get('coordinate_type')==1:
        point=embedded.get('reference_point');basis='GEODATA_REFERENCE_POINT'
        centre=detection.get('center');design=embedded.get('design_point');north=embedded.get('north_direction')
        if centre and design and north and point and math.hypot(*north[:2])>0:
            nx,ny=north[:2];mag=math.hypot(nx,ny);scale=embedded.get('horizontal_unit_scale') or 1
            dx,dy=centre[0]-design[0],centre[1]-design[1]
            point=[point[0]+scale*(ny*dx-nx*dy)/mag,point[1]+scale*(nx*dx+ny*dy)/mag]
            basis='DECLARED_GEODATA_TRANSFORMED_EXTENT_CENTRE'
    elif epsg and embedded.get('coordinate_type') in (2,3):
        point=detection.get('center');basis='DECLARED_CRS_DRAWING_EXTENT_CENTRE'
    if point and len(point)>=2 and all(math.isfinite(float(x)) for x in point[:2]):
        try:
            from pyproj import Transformer,CRS
            from shapely.geometry import Point
            crs=CRS.from_user_input(epsg)
            lon,lat=Transformer.from_crs(crs,4326,always_xy=True).transform(*point[:2],errcheck=True)
            area=crs.area_of_use
            inside=area is None or (area.south<=lat<=area.north and
                (area.west<=lon<=area.east if area.west<=area.east else lon>=area.west or lon<=area.east))
            if not inside or not (-180<=lon<=180 and -90<=lat<=90):raise ValueError('Outside declared CRS domain')
            country['point']={'longitude':lon,'latitude':lat,'basis':basis}
            bundle=boundaries if boundaries is not None else _boundaries()
            if bundle:
                tree,features,digest=bundle;p=Point(lon,lat)
                matches=[features[int(i)]['properties'] for i in tree.query(p,predicate='intersects')]
                country['candidates']=[{'code':m.get('ADM0_A3'),'name':m.get('ADMIN')} for m in matches]
                country['boundary_sha256']=digest
                country['status']='CANDIDATE' if len(matches)==1 else 'AMBIGUOUS' if matches else 'UNRESOLVED_COAST_OR_OFFSHORE'
                country['boundary_scale']='Natural Earth 1:110m; coarse coast/border geometry, no jurisdiction authority'
            else:country['status']='BOUNDARY_DATA_UNAVAILABLE'
        except (ValueError,RuntimeError,TypeError,OverflowError) as exc:
            country['status']='INVALID_DECLARED_LOCATION';country['reason']=str(exc)
    explicit=set(filename['country_candidates']);spatial={c['code'] for c in country['candidates']}
    if explicit and spatial and explicit.isdisjoint(spatial):country['status']='FILENAME_COORDINATE_CONFLICT'
    return {'filename':filename,'country_region':country,
            'profile_policy':'core -> evidenced drawing family/operator dialect -> source-bound facts -> delivery schema; country is a candidate only'}
