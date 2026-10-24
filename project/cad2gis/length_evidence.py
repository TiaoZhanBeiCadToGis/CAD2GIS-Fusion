"""Keep dimension values, CAD path length and GIS length as separate evidence."""
from collections import Counter
import math
import re

from pyproj import CRS, Transformer
from shapely.geometry import LineString, Point
from shapely.ops import transform, substring

from .source_replay import entity_geometry, source_handles

SCHEMA = 'fiberweave-length-evidence-1'
_METRES = {1: .0254, 2: .3048, 4: .001, 5: .01, 6: 1., 7: 1000.}


def extract_dimensions(doc, *, endpoint_tolerance=0.2):
    """Match only full spans with endpoint AND path evidence, not nearby text.

    Tolerance is explicitly in drawing units. Multiple coincident source lines
    remain candidates; dimensions never overwrite business LONGUEUR fields.
    """
    tolerance = float(endpoint_tolerance)
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError('Finite nonnegative source-unit tolerance required')
    unit_code = int(doc.header.get('$INSUNITS', 0)); factor = _METRES.get(unit_code)
    lines = []
    for entity in doc.modelspace():
        if entity.dxftype() not in ('LINE', 'LWPOLYLINE', 'POLYLINE'):
            continue
        try:
            geom = entity_geometry(entity)
            if geom is not None and geom.geom_type == 'LineString' and geom.length:
                lines.append((entity.dxf.handle, entity.dxf.layer, geom))
        except Exception:
            continue
    dimensions = []
    for space in doc.layouts:
        for entity in space.query('DIMENSION'):
            row = dict(handle=entity.dxf.handle, layout=space.name, layer=entity.dxf.layer,
                       dimtype=entity.dimtype, raw_text=entity.dxf.get('text', ''),
                       dimstyle=entity.dxf.dimstyle, candidates=[], status='UNSUPPORTED_DIMENSION_TYPE')
            dimensions.append(row)
            if entity.dimtype not in (0, 1):
                continue  # Angles/radii/ordinates are not route lengths.
            try:
                p, q = entity.dxf.defpoint2, entity.dxf.defpoint3
                first, last = Point(p.x, p.y), Point(q.x, q.y)
                chord = LineString([first, last])
                if not chord.length:
                    row['status'] = 'DEGENERATE_DIMENSION'; continue
                value = float(entity.get_measurement())
                scale = entity.override().get('dimlfac')
                if scale is None:
                    scale = doc.dimstyles.get(entity.dxf.dimstyle).dxf.get('dimlfac', 1.)
                row.update(measurement_source_units=value, endpoint_chord_source_units=chord.length,
                    endpoints=[[p.x, p.y], [q.x, q.y]], dimlfac=float(scale),
                    display_unrounded_number=value*float(scale),
                    geometric_measurement_m=value*factor if factor is not None else None)
                block = entity.get_geometry_block()
                row['rendered_text'] = [e.plain_text() if e.dxftype()=='MTEXT' else e.dxf.text
                    for e in block if e.dxftype() in ('TEXT', 'MTEXT')] if block else []
                override = str(row['raw_text']).strip()
                row['text_override'] = bool(override and override != '<>')
                row['numeric_override'] = float(override) if re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)', override) else None
                row['override_unit'] = 'UNSPECIFIED' if row['text_override'] else None
                row['status'] = 'PAPERSPACE_EVIDENCE_ONLY' if space.name != 'Model' else 'NO_UNIQUE_SOURCE_PATH'
                if space.name != 'Model':
                    continue
                for handle, layer, geom in lines:
                    if geom.distance(first) > tolerance or geom.distance(last) > tolerance:
                        continue
                    a, b = geom.project(first), geom.project(last)
                    path = substring(geom, min(a,b), max(a,b))
                    if path.geom_type != 'LineString' or path.hausdorff_distance(chord) > tolerance:
                        continue
                    row['candidates'].append(dict(source_handle=handle, source_layer=layer,
                        start_distance=min(a,b), end_distance=max(a,b), path_source_units=path.length,
                        endpoint_error_source_units=max(geom.distance(first),geom.distance(last))))
                row['status'] = 'UNIQUE_SOURCE_PATH' if len(row['candidates'])==1 else 'AMBIGUOUS_SOURCE_PATH' if row['candidates'] else 'UNMATCHED'
            except Exception as error:
                row.update(status='READ_ERROR', error=type(error).__name__+': '+str(error))
    return dict(schema_version=SCHEMA, dimension_count=len(dimensions), dimensions=dimensions,
        insunits=unit_code, source_unit_to_m=factor, endpoint_tolerance_source_units=tolerance,
        status_counts=dict(Counter(r['status'] for r in dimensions)),
        limitations=['rendered_text preserves CAD label text; display_unrounded_number is geometry times DIMLFAC before display rounding.',
                    'Dimension display numbers and text overrides are not surveyed installed cable lengths.',
                    'DIMLFAC is a display multiplier, not proof of source CRS or drawing-unit scale.',
                    'Repeated/coincident routes remain ambiguous; angular, radial and paper dimensions do not supply route length.'])


def feature_lengths(features, dimensions, *, source_crs, target_crs):
    """Join only explicit CAD provenance and complete dimension spans.

    One source line may produce many business cables; its dimension total is
    never copied to every child. A span must be contained by that child's full
    geometry, and overlapping spans are not added twice.
    """
    source = CRS.from_user_input(source_crs) if source_crs else None
    target = CRS.from_user_input(target_crs) if target_crs else None
    to_source = Transformer.from_crs(target, source, always_xy=True) if source and target else None
    to_geo = Transformer.from_crs(target, 4326, always_xy=True) if target else None
    geod = CRS.from_epsg(4326).get_geod()
    result = []
    for feature in features:
        geom = feature.geometry
        if geom is None or geom.geom_type not in ('LineString', 'MultiLineString'):
            continue
        props = {**(getattr(feature, 'fixed_props', {}) or {}), 'HANDLE':feature.handle}
        refs = set(source_handles(props))
        geodesic, geodesic_status = None, 'UNKNOWN_CRS'
        if to_geo:
            try:
                geographic=transform(to_geo.transform,geom)
                bounds=geographic.bounds
                if not all(math.isfinite(v) for v in bounds) or bounds[1]<-90 or bounds[3]>90:
                    raise ValueError('Coordinates outside geographic domain')
                measured=abs(geod.geometry_length(geographic))
                if not math.isfinite(measured):raise ValueError('Nonfinite length')
                geodesic,geodesic_status=measured,'CALCULATED_WGS84_ELLIPSOID'
            except Exception:
                geodesic_status='UNAVAILABLE_INVALID_GEOGRAPHIC_COORDINATES'
        row = dict(handle=feature.handle, source_handles=sorted(refs),
                   gis_geometry_length=geom.length if math.isfinite(geom.length) else None, gis_crs=target.to_string() if target else None,
                   gis_coordinate_unit=target.axis_info[0].unit_name if target else 'UNKNOWN',
                   geodesic_m=geodesic, geodesic_status=geodesic_status,
                   dimensions=[], annotated_total=None, annotation_status='NO_UNIQUE_FULL_SPANS')
        result.append(row)
        if to_source is None:
            row['annotation_status']='UNKNOWN_CRS'; continue
        raw = transform(to_source.transform, geom)
        if raw.is_empty or not raw.is_valid or not math.isfinite(raw.length):
            row['annotation_status']='INVALID_SOURCE_TRANSFORM';continue
        row['source_geometry_length'] = raw.length
        row['source_crs'] = source.to_string()
        tolerance = dimensions['endpoint_tolerance_source_units']
        spans = []
        for dim in dimensions['dimensions']:
            if dim['status'] != 'UNIQUE_SOURCE_PATH':
                continue
            candidate = dim['candidates'][0]
            if candidate['source_handle'] not in refs:
                continue
            span = LineString(dim['endpoints'])
            # Directed containment avoids assigning a dimension across two children.
            if not raw.buffer(max(tolerance,1e-9)).covers(span):
                continue
            row['dimensions'].append(dict(dimension_handle=dim['handle'],
                source_handle=candidate['source_handle'],measurement_source_units=dim['measurement_source_units'],
                display_unrounded_number=dim.get('display_unrounded_number',dim.get('displayed_measurement_number')),
                rendered_text=dim.get('rendered_text',[]),raw_text=dim['raw_text'],
                text_override=dim['text_override'],dimlfac=dim['dimlfac']))
            spans.append((span, dim))
        if spans:
            overlap = any(a.intersection(b).length > 1e-8 for i,(a,_) in enumerate(spans) for b,_ in spans[i+1:])
            overridden = any(d['text_override'] or d['dimlfac'] != 1 for _,d in spans)
            row['annotation_status'] = 'OVERLAPPING_SPANS' if overlap else 'DISPLAY_OR_OVERRIDE_REVIEW' if overridden else 'UNIQUE_SPANS_PARTIAL_COVERAGE'
            if not overlap and not overridden:
                row['annotated_total'] = sum(d['measurement_source_units'] for _,d in spans)
                row['annotated_total_unit'] = 'source_drawing_units'
                row['annotated_total_basis'] = 'UNROUNDED_DIMENSION_GEOMETRY_NOT_RENDERED_LABEL_SUM'
                row['coverage_fraction'] = min(1., sum(s.length for s,_ in spans)/raw.length) if raw.length else None
                if row['coverage_fraction'] is not None and row['coverage_fraction'] >= .999:
                    row['annotation_status'] = 'UNIQUE_SPANS_FULL_COVERAGE'
    return dict(schema_version=SCHEMA, features=result, feature_count=len(result),
                status_counts=dict(Counter(r['annotation_status'] for r in result)), business_lengths_modified=False)
