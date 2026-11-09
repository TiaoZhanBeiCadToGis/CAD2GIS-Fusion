"""Proposed service areas from fixed formal ownership and an explicit boundary.

A source boundary can constrain a new design without making its new service
partition an observed asset. No service assignment is inferred from proximity.
"""
from collections import Counter, defaultdict
from copy import deepcopy

from pyproj import CRS, Transformer
from shapely.geometry import MultiPoint, Point, mapping, shape
from shapely.ops import transform, unary_union, voronoi_diagram

from .eight_layer_output import load_schema

BASIS = 'GENERATED_DESIGN_DRAFT'


def _geometry(value):
    return shape(value) if isinstance(value, dict) else value


def _ownership(package):
    layers = package['layers']
    sites = {r['properties']['CODE']: r for r in layers['SITE']}
    pms = {code: r for code, r in sites.items() if r['properties']['TYPE'] in {'PM', 'SRO', 'FDT'}}
    nros = {code: r for code, r in sites.items() if r['properties']['TYPE'] == 'NRO'}
    if not pms or len(nros) != 1:
        raise ValueError('ZONE_SITE_ROOTS_REQUIRED')
    boxes = {r['properties']['CODE']: r for r in layers['BOITE']}
    premises = {r['properties']['CODE']: r for r in layers['IMB']}
    owners = defaultdict(set)
    totals = Counter()
    for rel in package['relationships']['premise_pbo']:
        code, pbo = rel['premise_code'], rel['pbo_code']
        if code not in premises or pbo not in boxes:
            raise ValueError('ZONE_OWNERSHIP_REFERENCE')
        pm = boxes[pbo]['properties'].get('REF_PM')
        if pm not in pms:
            raise ValueError('ZONE_OWNERSHIP_PM_REFERENCE')
        owners[code].add(pm)
        totals[code] += rel['allocated_units']
    if set(owners) != set(premises) or any(len(v) != 1 for v in owners.values()):
        raise ValueError('ZONE_OWNERSHIP_CONFLICT_OR_MISSING')
    if any(totals[c] != r['properties']['NB_LOC_TOT'] for c, r in premises.items()):
        raise ValueError('ZONE_ALLOCATION_CONSERVATION')
    nro = next(iter(nros.values()))
    refs = {r['properties'].get('REF_NRO') for r in [nro, *pms.values()]}
    plates = {r['properties'].get('REF_PLAQUE') for r in [nro, *pms.values()]}
    if len(refs) != 1 or None in refs or len(plates) != 1 or None in plates:
        raise ValueError('ZONE_SOURCE_NETWORK_IDENTITY_CONFLICT')
    return pms, nro, premises, {c: next(iter(v)) for c, v in owners.items()}


def _projectors(package, boundary, boundary_crs, metric_crs):
    source = CRS.from_user_input(package['crs'])
    bound = CRS.from_user_input(boundary_crs)
    if metric_crs is None:
        if bound.is_projected:
            metric_crs = bound
        else:
            to_geo = Transformer.from_crs(bound, 'EPSG:4326', always_xy=True)
            lon, lat = to_geo.transform(boundary.centroid.x, boundary.centroid.y)
            metric_crs = f'EPSG:{(32600 if lat >= 0 else 32700) + min(60, max(1, int((lon + 180) // 6) + 1))}'
    metric = CRS.from_user_input(metric_crs)
    if not metric.is_projected:
        raise ValueError('ZONE_METRIC_CRS_REQUIRED')
    def projector(a, b):
        return Transformer.from_crs(a, b, always_xy=True).transform
    return metric, projector(bound, metric), projector(source, metric), projector(metric, source)


def build_service_zones(package, boundary, *, boundary_crs, boundary_basis,
                        source_refs=(), metric_crs=None, route_spacing=10., allow_multipart=False):
    """Return a copied package and audit, without changing formal assignments.

    ``boundary_basis`` and ``source_refs`` identify an explicitly selected source
    or reviewed planning boundary. Existing observed zones are never overwritten.
    Disconnected mosaics raise by default: enabling ``allow_multipart`` returns
    their honest geometry with an explicit GIS schema compatibility finding.
    """
    if package.get('design_scope', {}).get('kind') == 'PROJECT_DISTRIBUTION':
        from .generic_service_zones import build_generic_service_zones
        return build_generic_service_zones(package, boundary, boundary_crs=boundary_crs,
            boundary_basis=boundary_basis, source_refs=source_refs, metric_crs=metric_crs,
            route_spacing=route_spacing, allow_multipart=allow_multipart)
    if not boundary_basis or not source_refs:
        raise ValueError('ZONE_BOUNDARY_EVIDENCE_REQUIRED')
    if package['layers']['ZPM'] or package['layers']['ZNRO']:
        raise ValueError('ZONE_EXISTING_ZONES_REQUIRE_EXPLICIT_REVIEW')
    if package.get('design_scope',{}).get('kind')=='PM_BOUNDARY':
        from .pm_boundary_scope import build_pm_boundary_zones
        return build_pm_boundary_zones(package,boundary,boundary_crs=boundary_crs,boundary_basis=boundary_basis,
            source_refs=source_refs,metric_crs=metric_crs)
    boundary = _geometry(boundary)
    if boundary is None or boundary.geom_type != 'Polygon' or not boundary.is_valid or boundary.is_empty:
        raise ValueError('ZONE_BOUNDARY_VALID_POLYGON_REQUIRED')
    if route_spacing <= 0:
        raise ValueError('ZONE_ROUTE_SPACING_POSITIVE')
    pms, nro, premises, ownership = _ownership(package)
    metric, project_boundary, project, unproject = _projectors(package, boundary, boundary_crs, metric_crs)
    parent = transform(project_boundary, boundary)
    required = [(code, pm, transform(project, shape(premises[code]['geometry']))) for code, pm in sorted(ownership.items())]
    required += [(pm, pm, transform(project, shape(row['geometry']))) for pm, row in sorted(pms.items())]
    seeds = defaultdict(set)
    for code, pm, point in required:
        if not parent.covers(point):
            raise ValueError('ZONE_OWNED_POINT_OUTSIDE_BOUNDARY:' + code)
        seeds[(point.x, point.y)].add(pm)
    if any(len(v) != 1 for v in seeds.values()):
        raise ValueError('ZONE_COINCIDENT_OWNERSHIP_CONFLICT')
    mandatory = set(seeds)
    optional = defaultdict(set)
    excluded_transport=[]
    for layer in ('BOITE', 'CABLE'):
        for row in package['layers'][layer]:
            # Upstream transport may cross another PM's territory. It does
            # not describe that downstream PM's distribution service area.
            props=row['properties']
            if (layer=='CABLE' and props.get('TYPE_CABLE')=='TRANSPORT'
                    or layer=='BOITE' and props.get('TYPE_STRUCTURE')=='TRANSPORT'):
                excluded_transport.append(dict(layer=layer,code=props['CODE']))
                continue
            pm = row['properties'].get('REF_PM')
            if pm not in pms or row['geometry'] is None:
                continue
            g = transform(project, shape(row['geometry']))
            points = [g] if layer == 'BOITE' else [Point(xy) for xy in g.coords]
            if layer == 'CABLE':
                points += [g.interpolate(i * route_spacing) for i in range(1, int(g.length / route_spacing) + 1)]
            for point in points:
                if parent.covers(point):
                    optional[(point.x, point.y)].add(pm)
    conflicts = []
    for xy, owners in sorted(optional.items()):
        if xy in mandatory:
            if owners != seeds[xy]: conflicts.append(dict(point=list(xy), owners=sorted(owners | seeds[xy]), reason='MANDATORY_OWNERSHIP_RETAINED'))
        elif len(owners) == 1:
            seeds[xy] = owners
        else:
            conflicts.append(dict(point=list(xy), owners=sorted(owners), reason='SHARED_ROUTE_SEED_EXCLUDED'))
    points = [Point(xy) for xy in sorted(seeds)]
    pieces = defaultdict(list)
    if len(pms) == 1:
        pieces[next(iter(pms))].append(parent)
    else:
        cells = voronoi_diagram(MultiPoint(points), envelope=parent.envelope, edges=False)
        for cell in cells.geoms:
            owned = set().union(*(seeds[(point.x, point.y)] for point in points if cell.covers(point)))
            if len(owned) != 1:
                raise ValueError('ZONE_VORONOI_SEED_AMBIGUITY')
            clipped = cell.intersection(parent)
            if clipped.area:
                pieces[next(iter(owned))].append(clipped)
    zones = {pm: unary_union(pieces[pm]) for pm in sorted(pms)}
    disconnected = {pm: len(g.geoms) for pm, g in zones.items() if g.geom_type == 'MultiPolygon'}
    if disconnected and not allow_multipart:
        raise ValueError('ZONE_MULTIPOLYGON_SUPPORT_REQUIRED:' + str(disconnected))
    out = deepcopy(package)
    schema = load_schema()
    counts = Counter()
    for code, pm in ownership.items(): counts[pm] += premises[code]['properties']['NB_LOC_TOT']
    nro_props = nro['properties']
    common = dict(REF_NRO=nro_props['REF_NRO'], REF_PLAQUE=nro_props['REF_PLAQUE'],
                  STATUT='EN PROJET', COMMENT=BASIS)
    def emit(layer, code, geometry, values):
        props = dict.fromkeys(schema[layer]); props.update(common, CODE=code, **values)
        out['layers'][layer].append(dict(properties=props, geometry=mapping(transform(unproject, geometry))))
        for field, value in props.items():
            if value is not None:
                out.setdefault('field_evidence', []).append(dict(layer=layer, code=code, field=field, value=value,
                    basis='GENERATED_DESIGN', rule_id='FORMAL_OWNERSHIP_SERVICE_ZONE_MOSAIC',
                    source_refs=list(source_refs), confidence=1., scope='OBJECT', review_status=BASIS))
        out.get('absence_reasons', {}).pop(layer, None)
    for pm, geometry in zones.items():
        emit('ZPM', pm, geometry, dict(REF_SRO=pm, NB_PRISES=counts[pm]))
    emit('ZNRO', nro_props['CODE'], parent, dict(NB_PRISES=sum(counts.values())))
    audit = dict(basis=BASIS, boundary_basis=boundary_basis, boundary_crs=str(boundary_crs),
                 metric_crs=metric.to_string(), boundary_geometry=mapping(boundary), source_refs=list(source_refs),
                 ownership=ownership, assigned_units=dict(sorted(counts.items())),
                 seed_count=len(seeds), seed_conflicts=conflicts, disconnected_parts=disconnected,
                 excluded_transport_seed_objects=excluded_transport,
                 schema_compatibility='REQUIRES_GIS_MULTIPOLYGON_SUPPORT' if disconnected else 'POLYGON',
                 parent_nro_code=nro_props['CODE'], network_ref_nro=nro_props['REF_NRO'])
    out['service_zone_design'] = audit
    audit.update(validate_service_zones(out))
    if disconnected: audit['status'] = 'REQUIRES_GIS_MULTIPOLYGON_SUPPORT'
    return out, deepcopy(audit)


def validate_service_zones(package):
    """Check formal ownership, coverage, disjointness and parent equality anew."""
    if package.get('service_zone_design',{}).get('policy')=='CONTIGUOUS_CLOSED_REGION':
        from .contiguous_service_zones import validate_contiguous_service_zones
        return validate_contiguous_service_zones(package)
    if package.get('service_zone_design',{}).get('policy')=='OWNED_ASSET_FOOTPRINT':
        from .owned_asset_service_zones import validate_owned_asset_service_zones
        return validate_owned_asset_service_zones(package)
    if package.get('design_scope', {}).get('kind') == 'PROJECT_DISTRIBUTION':
        from .generic_service_zones import validate_generic_service_zones
        return validate_generic_service_zones(package)
    if package.get('design_scope',{}).get('kind')=='PM_BOUNDARY':
        from .pm_boundary_scope import validate_pm_boundary_zones
        return validate_pm_boundary_zones(package)
    pms, nro, premises, ownership = _ownership(package)
    rows = package['layers']['ZPM']
    if len(rows) != len(pms) or len(package['layers']['ZNRO']) != 1:
        raise ValueError('ZONE_CARDINALITY')
    zones = {}
    schema = load_schema()
    for layer in ('ZPM', 'ZNRO'):
        for row in package['layers'][layer]:
            if list(row['properties']) != list(schema[layer]):
                raise ValueError('ZONE_CANONICAL_FIELDS')
            g = shape(row['geometry'])
            if not g.is_valid or g.is_empty or g.geom_type not in {'Polygon', 'MultiPolygon'}:
                raise ValueError('ZONE_INVALID_GEOMETRY')
    parent_row = package['layers']['ZNRO'][0]
    parent = shape(parent_row['geometry'])
    for row in rows:
        p = row['properties']; pm = p['REF_SRO']
        if pm not in pms or pm in zones or p['CODE'] != pm:
            raise ValueError('ZONE_PM_REFERENCE')
        if p['REF_NRO'] != nro['properties']['REF_NRO'] or p['REF_PLAQUE'] != nro['properties']['REF_PLAQUE']:
            raise ValueError('ZONE_NETWORK_REFERENCE')
        zones[pm] = shape(row['geometry'])
    metric, bp, project, _ = _projectors(package, parent, package['crs'], None)
    projected = {pm: transform(project, g) for pm, g in zones.items()}
    parent_metric = transform(bp, parent)
    tolerance = max(1e-8, parent_metric.area * 1e-10)
    for i, pm in enumerate(sorted(projected)):
        for other in sorted(projected)[i+1:]:
            if projected[pm].intersection(projected[other]).area > tolerance:
                raise ValueError('ZONE_INTERIOR_OVERLAP')
    if unary_union(list(projected.values())).symmetric_difference(parent_metric).area > tolerance:
        raise ValueError('ZONE_PARENT_COVERAGE')
    expected = Counter()
    for code, pm in ownership.items():
        if not zones[pm].covers(shape(premises[code]['geometry'])):
            raise ValueError('ZONE_WRONG_PM_MEMBERSHIP:' + code)
        expected[pm] += premises[code]['properties']['NB_LOC_TOT']
    for pm, row in pms.items():
        if not zones[pm].covers(shape(row['geometry'])):
            raise ValueError('ZONE_PM_SITE_COVERAGE:' + pm)
    for row in rows:
        if row['properties']['NB_PRISES'] != expected[row['properties']['REF_SRO']]:
            raise ValueError('ZONE_DEMAND_CONSERVATION')
    props = parent_row['properties']
    if props['CODE'] != nro['properties']['CODE'] or props['REF_NRO'] != nro['properties']['REF_NRO'] or props['NB_PRISES'] != sum(expected.values()):
        raise ValueError('ZONE_PARENT_IDENTITY_OR_DEMAND')
    audit = package.get('service_zone_design')
    if audit:
        selected = transform(bp, transform(Transformer.from_crs(audit['boundary_crs'], package['crs'], always_xy=True).transform, shape(audit['boundary_geometry'])))
        if selected.symmetric_difference(parent_metric).area > tolerance:
            raise ValueError('ZONE_EXPLICIT_BOUNDARY_CHANGED')
        if audit['ownership'] != ownership:
            raise ValueError('ZONE_OWNERSHIP_CHANGED')
    return dict(status='PASS', checks=['FORMAL_OWNERSHIP', 'PM_AND_IMB_COVERAGE', 'DISJOINT_INTERIORS', 'EXACT_PARENT_UNION', 'DEMAND_CONSERVATION'])
