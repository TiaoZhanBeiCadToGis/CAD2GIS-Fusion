"""Read-only checks of formal optical roles, independent of route producers.

``relationships.service_roles`` rows name ``boite_code``, ``role``,
``confirmation_status`` and optional owning ``premise_code``. Source-confirmed
roles and ``role_status=DECLARED_NEW_DESIGN`` constrain topology independently
of installation permission. Confirmed
PRIVATE_TERMINAL roles constrain exterior transit; SHARED_PBO and CUSTOMER_DROP
roles admit downstream service. A PBO label or physical well degree alone never
establishes a private terminal. Coordinates never create optical adjacency.
"""
from collections import defaultdict

from shapely.geometry import Point, shape


def _geometry(row):
    value = row.get('geometry')
    return shape(value) if isinstance(value, dict) else value


def verify_source_roles(package, *, tolerance=1e-4):
    """Return PASS/REVIEW/FAIL with errors and issues; never modify the package.

    Tolerance uses package CRS units. Geometry offsets and natural IMB interior
    contacts require review, not endpoint reassignment or a universal rejection.
    Unmeasured indoor continuations are accepted only with same-building owner
    evidence and an explicit indoor cable role.
    """
    layers = package.get('layers', {})
    relationships = package.get('relationships', {})
    devices = {r['properties']['CODE']: r for layer in ('SITE', 'BOITE')
               for r in layers.get(layer, [])}
    from .fixed_indoor_contract import validate_fixed_indoor_contract
    indoor_contract=validate_fixed_indoor_contract(package)
    allowed_imb=set(indoor_contract['terminal_imb_codes'])
    devices.update({r['properties']['CODE']:r for r in layers.get('IMB',[]) if r['properties']['CODE'] in allowed_imb})
    boxes = {r['properties']['CODE']: r for r in layers.get('BOITE', [])}
    owners = defaultdict(set)
    for row in relationships.get('premise_pbo', []):
        if row.get('premise_code') and row.get('pbo_code'):
            owners[row['pbo_code']].add(row['premise_code'])
    for c in allowed_imb:owners[c].add(c)
    roles = defaultdict(list)
    for row in relationships.get('service_roles', []):
        roles[row.get('boite_code')].append(row)
        if row.get('premise_code'):
            owners[row.get('boite_code')].add(row['premise_code'])
    errors, issues, outgoing = [], [], defaultdict(list)
    cables = layers.get('CABLE', [])
    for row in cables:
        props = row['properties']
        code = props['CODE']
        start, end = props.get('ORIGINE'), props.get('EXTREMITE')
        for field, endpoint in (('ORIGINE', start), ('EXTREMITE', end)):
            if endpoint not in devices:
                errors.append(dict(code='CABLE_ENDPOINT_NOT_SITE_BOITE', cable_code=code,
                                   field=field, endpoint_code=endpoint))
        if start in devices and end in devices:
            outgoing[start].append(row)
        geometry = _geometry(row)
        if geometry is None or geometry.is_empty or geometry.geom_type != 'LineString':
            continue
        for endpoint, xy in ((start, geometry.coords[0]), (end, geometry.coords[-1])):
            device_geometry = _geometry(devices[endpoint]) if endpoint in devices else None
            if device_geometry is not None and Point(xy).distance(device_geometry) > tolerance:
                issues.append(dict(code='CABLE_ENDPOINT_GEOMETRY_OFFSET', cable_code=code,
                                   endpoint_code=endpoint))
        for premise in layers.get('IMB', []):
            point = _geometry(premise)
            if point is None or point.is_empty or point.geom_type != 'Point':
                continue
            if (point.distance(geometry) <= tolerance and
                    min(point.distance(Point(geometry.coords[0])),
                        point.distance(Point(geometry.coords[-1]))) > tolerance):
                issues.append(dict(code='IMB_CABLE_INTERIOR_CONTACT', cable_code=code,
                                   premise_code=premise['properties']['CODE']))
    for code, row in boxes.items():
        if row['properties'].get('TYPE') != 'PBO' or not outgoing[code]:
            continue
        confirmed = {r.get('role') for r in roles[code]
                     if (r.get('confirmation_status') == 'CONFIRMED' or
                         r.get('role_status', r.get('confirmation_status')) == 'DECLARED_NEW_DESIGN')}
        if len(confirmed) > 1:
            issues.append(dict(code='PBO_ROLE_EVIDENCE_CONFLICT', boite_code=code))
            continue
        role = next(iter(confirmed), None)
        if role in {'SHARED_PBO', 'CUSTOMER_DROP'}:
            continue
        if role != 'PRIVATE_TERMINAL':
            issues.append(dict(code='PBO_TRANSIT_ROLE_UNCONFIRMED', boite_code=code))
            continue
        if len(owners[code]) != 1:
            issues.append(dict(code='PRIVATE_PBO_OWNER_UNCONFIRMED', boite_code=code))
            continue
        owner = next(iter(owners[code]))
        queue = [(r, False) for r in outgoing[code]]
        seen = set()
        for cable, exterior_before in queue:
            props = cable['properties']
            target = props['EXTREMITE']
            indoor = (props.get('TYPE_CABLE') == 'VERTICALITE' or
                      props.get('MODE_POSE') in {'COLONNE MONTANTE', 'COL_MONTANTE'})
            exterior = exterior_before or not indoor
            key = props['CODE'], exterior
            if key in seen:
                continue
            seen.add(key)
            if exterior and owners[target] - {owner}:
                errors.append(dict(code='PRIVATE_PBO_EXTERNAL_TRANSIT', boite_code=code,
                                   cable_code=props['CODE'], target_code=target,
                                   premise_code=owner, target_premise_codes=sorted(owners[target])))
            elif not indoor or not owners[target] or owners[target] != {owner}:
                issues.append(dict(code='PRIVATE_PBO_CONTINUATION_REQUIRES_REVIEW',
                                   boite_code=code, cable_code=props['CODE'], target_code=target))
            queue.extend((r, exterior) for r in outgoing[target])
    return dict(status='FAIL' if errors else 'REVIEW' if issues else 'PASS',
                errors=errors, issues=issues,
                fixed_site_codes=sorted(r['properties']['CODE'] for r in layers.get('SITE', [])
                                        if r['properties'].get('TYPE') in {'PM', 'NRO'}),
                optical_endpoint_layers=['SITE', 'BOITE']+(['IMB'] if allowed_imb else []),
                terminal_imb_endpoint_count=len(allowed_imb),
                imb_coordinates_are_route_anchors=False,
                physical_ptech_degree_is_optical_degree=False)
