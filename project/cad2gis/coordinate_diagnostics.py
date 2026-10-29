"""Read source coordinate declarations and schematic evidence, without relocating CAD.

Magnitude, a place name, an insertion point and a cable quantity are never a CRS.
Only used drawing occurrences are inspected; unused block definitions are excluded.
"""
from collections import Counter, defaultdict
import math
import re


SCHEMA = 'fiberweave-coordinate-evidence-1'
_LEGEND = re.compile(r'图例|legend|symbol.?sample', re.I)
_LOCAL = re.compile(r'(?:坐标系(?:统)?\s*(?:为|是|采用|[:：])?\s*独立坐标系(?:统)?|采用(?:独立|本地|工程)坐标系|local\s+(?:engineering\s+)?coordinate\s+system)', re.I)
_EXTERNAL = re.compile(r'(?:坐标系|coordinate\s+system).{0,50}(?:CGCS\s*2000|国家大地|北京\s*54|西安\s*80|WGS\s*84|EPSG\s*[:：]?\s*\d+)', re.I)
_TOTAL = re.compile(r'(?:布放|敷设|光缆)[^\n。]{0,40}?([0-9]+(?:\.[0-9]+)?)\s*(km|千米|米|m)(?![A-Za-z])', re.I)
_AXIS = re.compile(r'^\s*([XY])\s*[=：:]\s*(-?\d+(?:\.\d+)?)\s*$', re.I)
_NUMBER = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*$')


def _ref(entity, layout, chain):
    handle = str(entity.dxf.get('handle', '')).upper()
    return dict(handle=handle, layout=layout, insert_chain=list(chain),
                occurrence_id='/'.join((layout, *chain, handle)))


def _drawing_rows(doc):
    """Sparse occurrence scan: text and straight two-point geometry only."""
    from ezdxf.math import Matrix44

    def visit(entity, layout, chain=(), names=(), matrix=None, inherited='0'):
        matrix = matrix if matrix is not None else Matrix44()
        kind = entity.dxftype()
        layer = entity.dxf.get('layer', '0')
        effective = inherited if layer == '0' else layer
        if _LEGEND.search(effective) or any(_LEGEND.search(name) for name in names):
            return
        ref = _ref(entity, layout, chain)
        base = dict(source_ref=ref, layer=effective, type=kind)
        def point(value):
            p = matrix.transform(value)
            return [float(p.x), float(p.y)]
        if kind in ('TEXT', 'MTEXT', 'ATTRIB'):
            value = entity.plain_text() if kind == 'MTEXT' else entity.dxf.get('text', '')
            if value.strip():
                height = entity.dxf.get('char_height', 1) if kind == 'MTEXT' else entity.dxf.get('height', 1)
                origin, up = point((0, 0, 0)), point((0, float(height), 0))
                yield dict(base, text=value.strip(), point=point(entity.dxf.insert),
                           text_height=max(math.dist(origin, up), 1e-6))
        elif kind in ('LINE', 'LWPOLYLINE'):
            if kind == 'LINE':
                points = [point(entity.dxf.start), point(entity.dxf.end)]
            elif not entity.closed and len(entity) == 2:
                raw = list(entity.get_points('xyb'))
                if any(abs(p[2]) > 1e-12 for p in raw):
                    return
                points = [point((p[0], p[1], 0)) for p in raw]
            else:
                return
            if math.dist(*points) > 1e-8:
                yield dict(base, points=points)
        elif kind == 'INSERT':
            name = entity.dxf.name
            if _LEGEND.search(name):
                return
            block = doc.blocks.get(name)
            if block is None or name in names or len(names) >= 24 or block.block.dxf.flags & 12:
                return
            # Attached attributes already live in their parent's coordinate frame.
            for attribute in entity.attribs:
                yield from visit(attribute, layout, chain, names, matrix, effective)
            child_matrix = entity.matrix44() @ matrix
            for child in block:
                yield from visit(child, layout, (*chain, ref['handle']), (*names, name), child_matrix, effective)

    for layout in doc.layouts:
        for entity in layout:
            yield from visit(entity, layout.name)


def _axis_evidence(texts, segments):
    labels = defaultdict(list)
    for row in texts:
        match = _AXIS.fullmatch(row['text'])
        if match:
            key = (row['source_ref']['layout'], row['layer'])
            labels[key].append((match[1].upper(), float(match[2]), row))
    vertices = defaultdict(dict)
    for segment in segments:
        key = (segment['source_ref']['layout'], segment['layer'])
        if key in labels:
            for p in segment['points']:
                vertices[key].setdefault((round(p[0], 2), round(p[1], 2)), segment['source_ref'])
    pairs = []
    for key, rows in labels.items():
        xs = [r for r in rows if r[0] == 'X']
        ys = [r for r in rows if r[0] == 'Y']
        for _, xv, xr in xs:
            candidates = [r for r in ys if math.dist(xr['point'], r[2]['point']) <= 3*max(xr['text_height'], r[2]['text_height'])]
            if len(candidates) != 1:
                continue
            _, yv, yr = candidates[0]
            orders = [(('Y', 'X'), (yv, xv)), (('X', 'Y'), (xv, yv))]
            found = [(order, p, vertices[key].get((round(p[0], 2), round(p[1], 2)))) for order, p in orders]
            found = [item for item in found if item[2]]
            if len(found) == 1:
                order, p, leader = found[0]
                pairs.append(dict(cad_x_label=order[0], cad_y_label=order[1], native_point=list(p),
                                  x_label=xr, y_label=yr, leader_source_ref=leader))
    order_counts = Counter((p['cad_x_label'], p['cad_y_label']) for p in pairs)
    if len(order_counts) == 1 and len(pairs) >= 3:
        order = next(iter(order_counts))
        return dict(status='SOURCE_LABEL_MAPPING_CONFIRMED', cad_x_label=order[0], cad_y_label=order[1],
                    pair_count=len(pairs), pairs=pairs, swap_geometry=False,
                    note='Label naming is verified against source leader endpoints; it does not identify a datum or authorize swapping CAD geometry.')
    return dict(status='CONFLICTING_LABEL_MAPPING' if len(order_counts) > 1 else 'INSUFFICIENT_EVIDENCE',
                pair_count=len(pairs), pairs=pairs, swap_geometry=False)


def _schematic_evidence(texts, segments, totals):
    """Require total closure, >=4 parallel equal spans, >=3 differing labels.

    This detects disagreement with annotated cable quantities; it never assumes
    that a cable quantity is a surveyed horizontal distance. Ambiguous nearby
    numbers, legends, paper layouts and non-closing totals cannot open the gate.
    """
    if not totals:
        return []
    numeric = defaultdict(list)
    for row in texts:
        match = _NUMBER.fullmatch(row['text'])
        if match and float(match[1]) > 0 and row['source_ref']['layout'] == 'Model':
            numeric[(row['source_ref']['layout'], row['layer'])].append((float(match[1]), row))
    output = []
    for (layout, label_layer), numbers in numeric.items():
        if len(numbers) < 4 or len(numbers) > 1000:
            continue
        annotation_sum = sum(value for value, _ in numbers)
        closing = [total for total in totals if total['source_ref']['layout'] == layout
                   and abs(total['length_m'] - annotation_sum) <= max(.01, total['length_m']*.001)]
        if not closing:
            continue
        nearby = []
        for value, label in numbers:
            choices = []
            px, py = label['point']
            for segment in segments:
                if segment['source_ref']['layout'] != layout:
                    continue
                (ax, ay), (bx, by) = segment['points']
                dx, dy = bx-ax, by-ay
                length = math.hypot(dx, dy)
                t = ((px-ax)*dx + (py-ay)*dy)/(length*length)
                if not .15 <= t <= .85:
                    continue
                distance = abs((px-ax)*dy-(py-ay)*dx)/length
                if distance > max(1.5*label['text_height'], .4*length):
                    continue
                score = distance + abs(t-.5)*length*.1
                choices.append((score, segment, length, math.atan2(dy, dx) % math.pi))
            choices.sort(key=lambda item: item[0])
            if not choices or (len(choices)>1 and choices[1][0] <= choices[0][0]*1.25+1e-6):
                continue
            _, segment, length, angle = choices[0]
            nearby.append(dict(value_m=value, label=label, segment=segment, length=length, angle=angle))
        used = Counter(row['segment']['source_ref']['occurrence_id'] for row in nearby)
        groups = defaultdict(list)
        for row in nearby:
            if used[row['segment']['source_ref']['occurrence_id']] != 1:
                continue
            key = (row['segment']['layer'], round(row['length'], 4), round(row['angle'], 5))
            groups[key].append(row)
        for (layer, length, angle), group in groups.items():
            values = [row['value_m'] for row in group]
            if len(group) < 4 or len(set(values)) < 3 or max(values)/min(values) < 1.05:
                continue
            points = [p for row in group for p in row['segment']['points']]
            output.append(dict(status='SOURCE_GEOMETRY_ANNOTATION_CONFLICT', layout=layout,
                scope=dict(kind='SOURCE_SEGMENT_SET',
                           source_handles=[row['segment']['source_ref']['handle'] for row in group],
                           bounds=[min(p[0] for p in points), min(p[1] for p in points),
                                   max(p[0] for p in points), max(p[1] for p in points)]),
                route_layer=layer, label_layer=label_layer, native_span_length=length,
                direction_radians=angle, matched_span_count=len(group),
                annotation_sum_m=annotation_sum, source_total_m=closing[0]['length_m'], total_evidence=closing,
                length_label_range_m=[min(values), max(values)],
                single_affine_matches_annotated_lengths=False,
                pairs=[dict(route_source_ref=row['segment']['source_ref'], native_points=row['segment']['points'],
                            native_length=row['length'], label_evidence=row['label'], annotated_length_m=row['value_m']) for row in group],
                limitation='Equal parallel source vectors remain equal after any single affine transform. Cable quantities may include slack or vertical runs; they are not surveyed horizontal distances. Geographic reconstruction requires independent asset and route evidence.'))
    return output


def diagnose_coordinate_evidence(doc, *, primitives=None):
    """Return provenance-rich diagnostics; never set an EPSG or mutate geometry.

    ``primitives`` is accepted for callers that already parsed geometry, but
    declarations and occurrence ownership deliberately come from the DXF doc.
    """
    del primitives
    texts, segments = [], []
    for row in _drawing_rows(doc):
        (texts if 'text' in row else segments).append(row)
    local, external, units, totals = [], [], [], []
    for row in texts:
        value = row['text']
        if _LOCAL.search(value) and not re.search(r'不采用|不是|并非|非独立', value):
            local.append(row)
        if _EXTERNAL.search(value):
            external.append(dict(row, epsg_candidates=sorted(set(int(v) for v in re.findall(r'EPSG\s*[:：]?\s*(\d{4,6})', value, re.I)))))
        if re.search(r'除管径以\s*mm\s*计外其余均以\s*m\s*计', value, re.I):
            units.append(dict(row, linear_unit='m', exceptions=['pipe_diameter:mm']))
        for match in _TOTAL.finditer(value):
            amount = float(match[1]) * (1000 if match[2].lower() in ('km', '千米') else 1)
            if amount > 0:
                totals.append(dict(row, length_m=amount, matched_text=match[0]))
    axes = _axis_evidence(texts, segments)
    schematic = _schematic_evidence(texts, segments, totals)
    status, registration = 'NO_INTRINSIC_REFERENCE', 'CONTROL_POINT_REGISTRATION'
    reasons = []
    if local:
        status = 'SOURCE_DECLARED_LOCAL'
        reasons.append('SOURCE_DECLARES_INDEPENDENT_COORDINATE_SYSTEM')
    if axes['status'] == 'SOURCE_LABEL_MAPPING_CONFIRMED':
        reasons.append('SURVEY_LABEL_AXES_ARE_NOT_A_GEOGRAPHIC_CRS')
    if schematic:
        status, registration = 'SCHEMATIC_LENGTH_CONFLICT', 'SURVEYED_ASSET_AND_ROUTE_RECONSTRUCTION'
        reasons.append('PARALLEL_EQUAL_DRAWN_SPANS_HAVE_DIFFERENT_ANNOTATED_LENGTHS')
    external_codes = {code for row in external for code in row['epsg_candidates']}
    if (local and external) or len(external_codes) > 1:
        status, registration = 'CONFLICTING_SOURCE_DECLARATIONS', 'SCOPE_DRAWING_REGIONS_FIRST'
        reasons.append('CONFLICTING_CRS_DECLARATIONS_REQUIRE_REGION_SCOPING')
    return dict(schema_version=SCHEMA, status=status, declared_local_crs=local,
                declared_external_crs=external, unit_evidence=units,
                survey_axis_evidence=axes, schematic_length_evidence=schematic,
                source_length_totals=totals, blocking_reasons=reasons,
                registration_mode=registration, automatic_georeference_allowed=False,
                source_geometry_preserved=True, drawing_wide_metric_rejection=False,
                thresholds=dict(minimum_equal_parallel_spans=4, minimum_distinct_lengths=3,
                                minimum_length_ratio=1.05, total_closure_relative_tolerance=.001,
                                minimum_axis_pairs=3),
                limitations=['No city name, coordinate magnitude or source quantity establishes a datum.',
                             'Absent diagnostics do not certify that drawing geometry is metric.',
                             'Declarations remain drawing evidence; conflicting sheets must be scoped before transformation.'])
