"""Explain location/orientation from drawing evidence without promoting guesses."""
import math


def location_evidence(doc, detection):
    from .drawing_address import extract_drawing_address
    rows = []
    for layout in doc.layouts:
        for entity in layout:
            items = list(entity.attribs) if entity.dxftype() == 'INSERT' else [entity]
            for item in items:
                kind = item.dxftype()
                if kind not in {'TEXT', 'MTEXT', 'ATTRIB'}:
                    continue
                value = item.plain_text() if kind == 'MTEXT' else item.dxf.get('text', '')
                rows.append({'text': value, 'source_ref': f'DWG_TEXT:{item.dxf.handle}',
                             'context': 'TITLE' if layout.name != 'Model' else 'DWG_ANNOTATION',
                             'layer': item.dxf.get('layer', ''), 'layout': layout.name})
    place = extract_drawing_address(rows)
    label = place.get('address') or place.get('city') or place.get('municipality')
    refs = sorted(set(place['source_refs'] + place.get('municipality_source_refs', [])))
    region = {'status': 'source_text' if label else 'conflict' if place['conflicts'] else 'unknown',
              'label': label or ('地区线索冲突' if place['conflicts'] else '未找到明确地区标注'),
              'source_refs': refs, 'conflicts': place['conflicts']}
    embedded = detection.get('embedded_geodata') or {}
    north = embedded.get('north_direction')
    orientation = {'status': 'unknown', 'label': '未找到明确北向声明', 'source_refs': []}
    if north and len(north) >= 2 and all(math.isfinite(v) for v in north[:2]) and math.hypot(*north[:2]) > 0:
        angle = round(math.degrees(math.atan2(north[0], north[1])) % 360, 3)
        orientation = {'status': 'declared', 'label': f'北向相对图纸 +Y 轴顺时针 {angle:g}°',
                       'clockwise_from_y_degrees': angle, 'vector': north[:2],
                       'source_refs': ['DXF_GEODATA:north_direction']}
    anchor = None
    point = embedded.get('reference_point')
    if embedded.get('epsg') and point:
        try:
            from pyproj import Transformer
            lon, lat = Transformer.from_crs(embedded['epsg'], 4326, always_xy=True).transform(*point[:2], errcheck=True)
            if math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90:
                anchor = {'status': 'declared_reference', 'longitude': round(lon, 7), 'latitude': round(lat, 7),
                          'source_refs': ['DXF_GEODATA:reference_point', 'DXF_GEODATA:coordinate_system_definition']}
        except Exception:
            pass
    return {'region': region, 'orientation': orientation, 'anchor': anchor,
            'coordinate_note': detection.get('note', ''),
            'scope': '图纸地区与方位证据；参考点不等于逐对象实测坐标。'}
