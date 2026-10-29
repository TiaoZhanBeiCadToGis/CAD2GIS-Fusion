"""Resolve an offset device through its labelled information frame and leader.

No search radius or country convention establishes a mount. The source frame
must contain the exact asset code, its leader must touch that frame, and the
other endpoint must touch one source pole on one optical source walk.
"""
import json
from collections import defaultdict

from shapely.geometry import Point, MultiPoint

from .field_evidence import FieldEvidence, attach_field_evidence
from .optical_source_grammar import ANNOTATION_LAYER, OPTICAL_LAYER, SUPPORT_LAYER


def bind_info_leader_contacts(features, primitives, annotations, tolerance=1e-6):
    frames = []
    for item in primitives:
        bounds = (item.block_attrs or {}).get('symbol_bounds')
        vertices = (item.block_attrs or {}).get('symbol_contact_vertices', [])
        if item.entity_type == 'INSERT' and ANNOTATION_LAYER.fullmatch(item.layer or '') and bounds and len(bounds) == 4 and vertices:
            hull = MultiPoint(vertices).convex_hull
            if hull.geom_type == 'Polygon':
                frames.append((item, hull))
    leaders = [p for p in primitives if ANNOTATION_LAYER.fullmatch(p.layer or '')
               and p.geometry_type_name == 'LineString' and not p.geometry.is_ring]
    poles = [p for p in primitives if p.entity_type == 'INSERT' and p.geometry_type_name == 'Point'
             and SUPPORT_LAYER.fullmatch(p.layer or '')]
    routes = [p for p in primitives if OPTICAL_LAYER.fullmatch(p.layer or '') and p.geometry_type_name == 'LineString']
    delivered_poles = {f.handle: f for f in features if f.standard_code == '4104011'}
    devices = defaultdict(list)
    for feature in features:
        if feature.standard_code == '4103011' and feature.fixed_props.get('CODE'):
            devices[str(feature.fixed_props['CODE'])].append(feature)
    candidates = defaultdict(list)
    for frame, footprint in frames:
        owned = [(str(a.text_content or '').strip(), a) for a in annotations
                 if a.geometry is not None and a.geometry.geom_type == 'Point'
                 and a.layer == frame.layer and footprint.covers(a.geometry)]
        attributes = {k: str(v).strip() for k,v in (frame.block_attrs or {}).items() if k.startswith('att_')}
        codes = {text for text, _ in owned if text in devices} | {v for v in attributes.values() if v in devices}
        if len(codes) != 1:
            continue
        code = next(iter(codes))
        if len(devices[code]) != 1:
            continue
        for leader in leaders:
            if leader.layer != frame.layer:
                continue
            ends = [Point(leader.geometry.coords[i]) for i in (0, -1)]
            for index, endpoint in enumerate(ends):
                # Only the annotation-frame end permits a scale-relative
                # drafting gap (0.5% of the frame short side). The physical
                # pole and optical walk must still coincide to numerical eps.
                bounds = footprint.minimum_rotated_rectangle.exterior.coords
                side = min(Point(a).distance(Point(b)) for a,b in zip(bounds,list(bounds)[1:]))
                frame_tolerance = max(tolerance, side * .005)
                frame_gap = endpoint.distance(footprint.boundary)
                if frame_gap > frame_tolerance:
                    continue
                target = ends[1-index]
                supports = [p for p in poles if p.handle in delivered_poles and p.geometry.distance(target) <= tolerance]
                walks = [p for p in routes if p.geometry.distance(target) <= tolerance]
                if len(supports) != 1 or len(walks) != 1:
                    continue
                candidates[code].append(dict(frame_handle=frame.handle, leader_handle=leader.handle,
                    text_handles=sorted(a.handle for text, a in owned if text == code),
                    frame_attributes={k:v for k,v in attributes.items() if v == code},
                    frame_gap_native=frame_gap, frame_tolerance_native=frame_tolerance,
                    pole_handle=supports[0].handle, cable_handle=walks[0].handle,
                    coordinate=list(target.coords)[0]))
    report = dict(rule='LABELLED_INFO_FRAME_LEADER_EXACT_POLE_AND_CABLE_V1', resolved=[], ambiguous=[])
    for code, options in candidates.items():
        if len({(r['pole_handle'], r['cable_handle']) for r in options}) != 1:
            report['ambiguous'].append(dict(code=code, candidates=options))
            continue
        device = devices[code][0];row = options[0];props = device.fixed_props
        pole = delivered_poles[row['pole_handle']]
        target = Point(row['coordinate'])
        # Do not overwrite a contradictory, independently established mount.
        existing = props.get('CODE_PTC')
        if existing and existing != pole.fixed_props.get('CODE'):
            report['ambiguous'].append(dict(code=code, existing_support=existing, candidates=options))
            continue
        evidence = dict(row, rule=report['rule'], previous_point_wkt=device.geometry.wkt,
                        displacement_native=device.geometry.distance(target), engineering_approval=False)
        props.update(INFO_LEADER_CONTACT_JSON=json.dumps(evidence),
            ORIGINAL_DEVICE_POINT_WKT=device.geometry.wkt, CONNECTED_CABLE_HANDLE=row['cable_handle'],
            TOPOLOGY_STATUS='ON_OPTICAL_CABLE', TOPOLOGY_EVIDENCE=report['rule'],
            SUPPORT_CANDIDATE_HANDLE=row['pole_handle'], SUPPORT_LINK_STATUS='SOURCE_INFO_LEADER_CONFIRMED',
            SUPPORT_LINK_EVIDENCE=report['rule'])
        if pole.fixed_props.get('CODE'):
            props['CODE_PTC'] = pole.fixed_props['CODE']
            attach_field_evidence(device, FieldEvidence(field='CODE_PTC', value=props['CODE_PTC'],
                evidence_level='TOPOLOGY_STRICT', source_type='SOURCE_GEOMETRY', rule_id=report['rule'],
                source_refs=tuple([row['frame_handle'], row['leader_handle'], row['pole_handle'], *row['text_handles']]),
                confidence=1.0, scope='OBJECT'))
        device.geometry = target
        report['resolved'].append(dict(device_handle=device.handle, code=code, **evidence))
    return report
