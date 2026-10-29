"""Preserve each source cable walk and split only at exact device contacts.

Different source handles and coincident/returning traces are never dissolved.
Ambiguous repeated visits stay as one auditable route, not invented branches.
"""
import copy
import json
from dataclasses import replace

from shapely.geometry import Point, LineString
from shapely import wkt
from shapely.ops import substring

from .field_evidence import FieldEvidence, attach_field_evidence
from .multi_root_cable_delivery import DEVICE_STANDARD_CODES, is_optical_cable


def split_source_walks(features, tolerance=1e-7, source_primitives=()):
    interior_sites = 0
    routes = [f for f in features if is_optical_cable(f) and f.geometry is not None
              and f.geometry.geom_type == 'LineString']
    originals = {p.handle: p.geometry for p in source_primitives
                 if p.geometry_type_name == 'LineString'}
    endpoint_devices = [f for f in features if f.standard_code in DEVICE_STANDARD_CODES
                        and f.geometry is not None and f.geometry.geom_type == 'Point']
    for route in routes:
        original = originals.get(route.handle)
        if original is None:
            continue
        coords = list(original.coords)
        previous = list(route.geometry.coords)
        route.fixed_props['SOURCE_RAW_WKT'] = original.wkt
        route.fixed_props['PRE_SOURCE_WALK_GEOMETRY_WKT'] = route.geometry.wkt
        # A logical endpoint is an auditable connector. Do not replace the
        # original first/last vertex and bend the entire adjacent road span.
        for field, end in (('ORIGINE', 0), ('EXTREMITE', -1)):
            # The previous topology stage can attach an unnamed source device.
            # Its missing official CODE must not undo that geometric attachment.
            owners = [d for d in endpoint_devices
                      if d.geometry.distance(Point(previous[end])) <= tolerance]
            if (route.fixed_props.get(field) or len(owners) == 1) and Point(coords[end]).distance(Point(previous[end])) > tolerance:
                connectors = json.loads(route.fixed_props.get('SOURCE_ENDPOINT_CONNECTORS_JSON', '[]'))
                connectors.append(dict(endpoint=field, source_coordinate=coords[end],
                    logical_coordinate=previous[end], device_handle=owners[0].handle if len(owners) == 1 else None,
                    rule='PRESERVE_PRIOR_TOPOLOGY_ATTACHMENT', engineering_approval=False))
                route.fixed_props['SOURCE_ENDPOINT_CONNECTORS_JSON'] = json.dumps(connectors)
                if end == 0: coords.insert(0, previous[0])
                else: coords.append(previous[-1])
        route.geometry = LineString(coords)
    for site in features:
        props = site.fixed_props
        if site.standard_code != '4102011' or props.get('SITE_SOURCE_PORT_COUNT'):
            continue
        footprint_text = props.get('SOURCE_FOOTPRINT_WKT')
        if not footprint_text:
            continue
        footprint = wkt.loads(footprint_text)
        owned = [r for r in routes if r.geometry.intersects(footprint)]
        if len(owned) != 1:
            continue
        route = owned[0]
        point = route.geometry.interpolate(route.geometry.project(site.geometry))
        if not footprint.covers(point):
            continue
        props.update(ORIGINAL_SITE_POINT_WKT=site.geometry.wkt,
                     TOPOLOGY_EVIDENCE='UNIQUE_OPTICAL_WALK_THROUGH_SOURCE_FDT_FOOTPRINT',
                     TOPOLOGY_STATUS='ON_OPTICAL_CABLE', CONNECTED_CABLE_HANDLES=route.handle,
                     CONNECTED_CABLE_COUNT=1, SITE_SOURCE_PORT_COUNT=1,
                     SITE_SOURCE_PORTS=json.dumps([dict(cable_handle=route.handle, endpoint='INTERIOR', x=point.x, y=point.y)]))
        site.geometry = point
        interior_sites += 1
    devices = [f for f in features if f.standard_code in DEVICE_STANDARD_CODES
               and f.geometry is not None and f.geometry.geom_type == "Point"]
    output = []
    report = dict(source_routes=0, segments=0, exact_device_contacts=0, ambiguous_routes=0,
                  interior_sites_from_footprint=interior_sites)
    for source in features:
        g = source.geometry
        if not is_optical_cable(source) or g is None or g.geom_type != "LineString" or g.length <= tolerance:
            output.append(source)
            continue
        report['source_routes'] += 1
        contacts = []
        ambiguous = False
        for device in devices:
            if device.geometry.distance(g) > tolerance:
                continue
            # Project on every source segment: repeated visits must not be
            # collapsed by LineString.project's first-match convention.
            positions, offset = [], 0.0
            for a, b in zip(g.coords, list(g.coords)[1:]):
                segment = LineString([a, b])
                if segment.length > 0 and segment.distance(device.geometry) <= tolerance:
                    pos = offset + segment.project(device.geometry)
                    if not positions or abs(pos - positions[-1]) > tolerance:
                        positions.append(pos)
                offset += segment.length
            if len(positions) != 1:
                ambiguous = True
                break
            contacts.append((positions[0], device))
        contacts.sort(key=lambda item: (item[0], item[1].handle))
        if any(abs(a[0] - b[0]) <= tolerance for a, b in zip(contacts, contacts[1:])):
            ambiguous = True
        if ambiguous:
            source.fixed_props['SOURCE_WALK_STATUS'] = 'REVIEW_AMBIGUOUS_DEVICE_VISITS'
            report['ambiguous_routes'] += 1
            output.append(source)
            continue
        report['exact_device_contacts'] += len(contacts)
        positions = sorted({0.0, g.length, *(p for p, _ in contacts if tolerance < p < g.length - tolerance)})
        for index, (start, end) in enumerate(zip(positions, positions[1:])):
            props = copy.deepcopy(source.fixed_props)
            # A source route identifier is not an identifier for each derived
            # segment. Keep it as lineage; the shared code gate may later assign
            # a reviewed project code, but never duplicate a nearby house/pole ID.
            if props.get('CODE'):
                props['SOURCE_ROUTE_CODE_CANDIDATE'] = props['CODE']
            for key in ('CODE', 'NOM', 'ORIGINAL_ID', 'DISPLAY_LABEL'):
                props.pop(key, None)
            history = props.get('FIELD_EVIDENCE_JSON')
            if history:
                rows = json.loads(history) if isinstance(history, str) else copy.deepcopy(history)
                for row in rows:
                    if row.get('field') in {'CODE', 'NOM', 'ORIGINAL_ID', 'DISPLAY_LABEL', 'ORIGINE', 'EXTREMITE'}:
                        row['decision_status'] = 'SUPERSEDED'
                props['FIELD_EVIDENCE_JSON'] = json.dumps(rows)
            props.update(SOURCE_CABLE_HANDLE=source.handle,
                         SOURCE_CABLE_HANDLES=json.dumps([source.handle]),
                         SOURCE_WALK_WKT=g.wkt, SOURCE_WALK_START=start, SOURCE_WALK_END=end,
                         ASSEMBLY_RULE_ID='EXACT_SOURCE_WALK_CONTACTS_V1')
            for field in ('ORIGINE', 'EXTREMITE'):
                props.pop(field, None)
            feature = replace(source, handle=f'WALK-{source.handle}-{index + 1:03}',
                              geometry=substring(g, start, end), fixed_props=props, instance_id=None)
            for field, position in (('ORIGINE', start), ('EXTREMITE', end)):
                matches = [device for distance, device in contacts if abs(distance - position) <= tolerance]
                if len(matches) == 1:
                    device = matches[0]
                    value = str(device.fixed_props.get('CODE') or f'HANDLE:{device.handle}')
                    props[field] = value
                    attach_field_evidence(feature, FieldEvidence(field=field, value=value,
                        evidence_level='TOPOLOGY_STRICT', source_type='SOURCE_GEOMETRY',
                        rule_id='EXACT_SOURCE_WALK_CONTACTS_V1',
                        source_refs=(source.handle, device.handle), confidence=1.0, scope='OBJECT'))
            output.append(feature)
            report['segments'] += 1
    features[:] = output
    return report
