"""An explicit, auditable priority ladder; numerical hints never declare CRS."""
import math
import re
import xml.etree.ElementTree as ET
from pyproj import CRS

PRIORITIES = [
    'EXPLICIT_EPSG_OR_SOURCE_EPSG',
    'SOURCE_BOUND_CONTROL_TRANSFORM',
    'NAMED_STREET_BLOCK_LOCATION',
    'COORDINATE_MAGNITUDE_HINT_ONLY',
]


def _epsg(value):
    crs = CRS.from_epsg(int(value))
    if not (crs.is_projected or crs.is_geographic):
        raise ValueError(f'EPSG:{value} 不是水平地理/投影坐标系')
    return int(value)


def embedded_epsg(definition):
    """Read the CRS root, not the first nested datum/ellipsoid EPSG number."""
    text=str(definition or '').strip()
    if not text:return None
    if text.startswith(('PROJCS[','GEOGCS[','PROJCRS[','GEOGCRS[','BOUNDCRS[','COMPOUNDCRS[')):
        try:
            crs=CRS.from_wkt(text)
            if crs.is_bound:crs=crs.source_crs
            return _epsg(crs.to_epsg()) if crs.to_epsg() else None
        except (ValueError,TypeError):return None
    try:
        root=ET.fromstring(text)
        tag=lambda e:e.tag.rsplit('}',1)[-1]
        systems=[e for e in root.iter() if tag(e) in ('ProjectedCoordinateSystem','GeographicCoordinateSystem')]
        projected=[e for e in systems if tag(e)=='ProjectedCoordinateSystem']
        preferred=projected or systems
        ids={e.attrib.get('id') for e in preferred}
        values=[]
        for alias in root.iter():
            if tag(alias)!='Alias':continue
            namespace=next((c.text or '' for c in alias if tag(c)=='Namespace'),'')
            obj=next((c.text or '' for c in alias if tag(c)=='ObjectId'),'')
            if namespace.strip().upper() not in ('EPSG','EPSG CODE'):continue
            if obj and ids and obj not in ids:continue
            value=alias.attrib.get('id','')
            if value.isdigit():
                try:
                    code=_epsg(value);crs=CRS.from_epsg(code)
                    if projected and not crs.is_projected:continue
                    values.append(code)
                except ValueError:pass
        if len(set(values))==1:return values[0]
        if values:return None
    except ET.ParseError:pass
    codes=[]
    for value in re.findall(r'EPSG[^0-9]{0,30}([1-9][0-9]{3,6})',text,flags=re.I):
        try:codes.append(_epsg(value))
        except ValueError:pass
    return codes[0] if len(set(codes))==1 else None


def resolve_source_crs(detection, *, configured=None, explicit=False, auto_embedded=True):
    """Choose declarations before lower-tier context, keeping conflicts visible.

    EPSG identifies the reference system. GEODATA's local-grid transform is
    retained separately; choosing its EPSG does not discard origin/rotation.
    """
    detection = detection or {}
    embedded = detection.get('embedded_geodata') or {}
    evidence = detection.get('coordinate_evidence') or {}
    candidates = []
    if auto_embedded and embedded.get('epsg'):
        candidates.append(dict(epsg=_epsg(embedded['epsg']), authority='SOURCE_GEODATA_EPSG'))
    text_codes = sorted({code for row in evidence.get('declared_external_crs', [])
                         for code in row.get('epsg_candidates', [])})
    for code in text_codes:
        candidates.append(dict(epsg=_epsg(code), authority='SOURCE_TEXT_EPSG'))
    # Generic/profile defaults never outrank a source declaration. An explicit
    # operator EPSG is authoritative, but conflicting authorities must stop.
    if configured is not None and (explicit or not candidates):
        candidates.insert(0,dict(epsg=_epsg(configured), authority='EXPLICIT_EPSG' if explicit else 'PROJECT_CONFIG_EPSG'))
    unique = {r['epsg'] for r in candidates}
    result = dict(schema_version='fiberweave-crs-priority-1', priorities=PRIORITIES,
        candidates=candidates, selected_epsg=None, status='LOCAL_COORDINATES',
        location_context_can_override_epsg=False, magnitude_can_select_epsg=False,
        requires_local_grid_transform=bool(embedded.get('requires_local_grid_transform')))
    if len(unique)>1:
        raise ValueError('源 EPSG 声明冲突：'+', '.join(f"{r['authority']}=EPSG:{r['epsg']}" for r in candidates))
    if evidence.get('declared_local_crs') and text_codes:
        raise ValueError('源图同时声明独立坐标系和 EPSG，必须先分清声明所属图幅')
    if unique:
        result.update(selected_epsg=next(iter(unique)), status='EPSG_SELECTED',
                      authority=next((r['authority'] for r in candidates if r['authority'].startswith('SOURCE_')), candidates[0]['authority']))
    if result['requires_local_grid_transform'] and result['selected_epsg']:
        values = [embedded.get(k) for k in ('design_point','reference_point','north_direction')]
        if any(v is None or len(v)<2 for v in values):
            raise ValueError('GEODATA 本地网格参数不完整，EPSG 不能代替原点和北向')
        scale = embedded.get('horizontal_unit_scale')
        if (not all(math.isfinite(float(x)) for v in values for x in v[:2])
            or math.hypot(*values[2][:2])==0 or scale is None
            or not math.isfinite(float(scale)) or float(scale)<=0):
            raise ValueError('GEODATA 本地网格参数无效')
    return result
