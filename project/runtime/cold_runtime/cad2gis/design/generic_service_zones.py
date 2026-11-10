"""Planned project distribution mosaics from explicit service ownership.

ZNRO is imported source evidence, never a parent polygon manufactured from the
planning scope. Voronoi proximity partitions land only; it never assigns users.
"""
from collections import Counter, defaultdict
from copy import deepcopy
import math

from pyproj import Transformer
from shapely.geometry import MultiPoint, Point, mapping, shape
from shapely.ops import transform, unary_union, voronoi_diagram

from .design_metric_context import metric_crs as context_metric_crs, using_metric_crs
from .eight_layer_output import load_schema

BASIS = 'GENERATED_PLANNED_SERVICE_ZONES_NOT_OBSERVED'


def _index(package, layer):
    result = {}
    for row in package['layers'][layer]:
        code = row['properties'].get('CODE')
        if not isinstance(code, str) or not code.strip() or code in result:
            raise ValueError('PROJECT_ZONE_DUPLICATE_OR_EMPTY_CODE:' + layer)
        result[code] = row
    return result


def _facts(package):
    sites = _index(package, 'SITE')
    pms = {c: r for c, r in sites.items() if r['properties'].get('TYPE') == 'PM'}
    if not pms:
        raise ValueError('PROJECT_ZONE_PM_REQUIRED')
    premises, boxes = _index(package, 'IMB'), _index(package, 'BOITE')
    owners = defaultdict(set)
    totals = Counter()
    seen = set()
    for rel in package['relationships']['premise_pbo']:
        code, pbo = rel['premise_code'], rel['pbo_code']
        if code not in premises or pbo not in boxes or boxes[pbo]['properties'].get('TYPE') != 'PBO':
            raise ValueError('PROJECT_ZONE_OWNERSHIP_REFERENCE')
        if (code, pbo) in seen:
            raise ValueError('PROJECT_ZONE_DUPLICATE_SERVICE_BINDING')
        seen.add((code, pbo))
        pm = boxes[pbo]['properties'].get('REF_PM')
        if pm not in pms or (rel.get('pm_code') is not None and rel['pm_code'] != pm):
            raise ValueError('PROJECT_ZONE_OWNERSHIP_PM_REFERENCE')
        units = rel.get('allocated_units')
        if type(units) is not int or units < 0:
            raise ValueError('PROJECT_ZONE_ALLOCATION_CONSERVATION')
        owners[code].add(pm)
        totals[code] += units
    if set(owners) != set(premises) or any(len(v) != 1 for v in owners.values()):
        raise ValueError('PROJECT_ZONE_OWNERSHIP_CONFLICT_OR_MISSING')
    if any(type(r['properties'].get('NB_LOC_TOT')) is not int or r['properties']['NB_LOC_TOT'] < 0 or
           totals[c] != r['properties']['NB_LOC_TOT'] for c, r in premises.items()):
        raise ValueError('PROJECT_ZONE_ALLOCATION_CONSERVATION')
    ownership = {c: next(iter(v)) for c, v in owners.items()}
    for code, row in premises.items():
        if row['properties'].get('REF_PM') not in (None, ownership[code]):
            raise ValueError('PROJECT_ZONE_OWNERSHIP_PM_REFERENCE:' + code)
    return pms, premises, boxes, ownership


def _geometry(value):
    return shape(value) if isinstance(value, dict) else value


def _boundary(value):
    geometry = _geometry(value)
    if geometry is None or geometry.geom_type not in {'Polygon','MultiPolygon'} or geometry.is_empty or not geometry.is_valid:
        raise ValueError('PROJECT_ZONE_BOUNDARY_VALID_POLYGON_REQUIRED')
    return geometry


def _project(source_crs):
    return Transformer.from_crs(source_crs, context_metric_crs(), always_xy=True).transform


def _area_parts(geometry):
    """Keep every clipped area; discard only zero-area boundary remnants."""
    if geometry.geom_type=='Polygon':return [geometry]if not geometry.is_empty else[]
    if geometry.geom_type in {'MultiPolygon','GeometryCollection'}:
        return [part for child in geometry.geoms for part in _area_parts(child)]
    return []


def _source_zones(package, schema, *, rebuilding=False):
    scope = package['design_scope']
    if 'source_znro' not in scope or not isinstance(scope['source_znro'], list):
        raise ValueError('PROJECT_ZONE_SOURCE_ZNRO_INVENTORY_REQUIRED')
    imported = scope['source_znro']
    current = package['layers']['ZNRO']
    if current != imported and not (rebuilding and current == []):
        raise ValueError('PROJECT_ZONE_SOURCE_ZNRO_CHANGED')
    codes = set()
    for row in imported:
        props = row['properties']
        if list(props) != list(schema['ZNRO']):
            raise ValueError('PROJECT_ZONE_CANONICAL_FIELDS:ZNRO')
        code = props.get('CODE')
        if not isinstance(code, str) or not code.strip() or code in codes:
            raise ValueError('PROJECT_ZONE_DUPLICATE_OR_EMPTY_CODE:ZNRO')
        codes.add(code)
        geometry = shape(row['geometry'])
        if geometry.geom_type not in {'Polygon','MultiPolygon'} or not geometry.is_valid or geometry.is_empty:
            raise ValueError('PROJECT_ZONE_INVALID_GEOMETRY:SOURCE_ZNRO')
    return imported


def _seeds(package, parent, project, pms, premises, boxes, ownership, spacing):
    required = [(c, c, r) for c, r in sorted(pms.items())]
    required += [(c, ownership[c], r) for c, r in sorted(premises.items())]
    excluded = []
    for code, row in sorted(boxes.items()):
        props = row['properties']
        if props.get('TYPE_STRUCTURE') == 'TRANSPORT':
            excluded.append(dict(layer='BOITE', code=code))
            continue
        pm = props.get('REF_PM')
        if pm not in pms:
            raise ValueError('PROJECT_ZONE_OWNERSHIP_PM_REFERENCE:' + code)
        required.append((code, pm, row))
    seeds = defaultdict(set)
    mandatory = []
    for code, pm, row in required:
        point = transform(project, shape(row['geometry']))
        if point.geom_type != 'Point' or not point.is_valid or point.is_empty:
            raise ValueError('PROJECT_ZONE_OWNED_POINT_GEOMETRY:' + code)
        if not parent.buffer(.001).covers(point):
            raise ValueError('PROJECT_ZONE_OWNED_POINT_OUTSIDE_BOUNDARY:' + code)
        seeds[(point.x, point.y)].add(pm)
        mandatory.append((code, pm, point))
    if any(len(v) != 1 for v in seeds.values()):
        raise ValueError('PROJECT_ZONE_COINCIDENT_OWNERSHIP_CONFLICT')
    optional = defaultdict(set)
    for code, row in sorted(_index(package, 'CABLE').items()):
        props = row['properties']
        if props.get('TYPE_CABLE') == 'TRANSPORT':
            excluded.append(dict(layer='CABLE', code=code))
            continue
        pm = props.get('REF_PM')
        if pm not in pms:
            raise ValueError('PROJECT_ZONE_CABLE_PM_REFERENCE:' + code)
        if row['geometry'] is None:
            continue  # No route evidence supplies no spatial seeds.
        line = transform(project, shape(row['geometry']))
        if line.geom_type != 'LineString' or line.is_empty or not line.is_valid:
            raise ValueError('PROJECT_ZONE_CABLE_GEOMETRY:' + code)
        if not parent.buffer(.001).covers(line):
            raise ValueError('PROJECT_ZONE_CABLE_OUTSIDE_BOUNDARY:' + code)
        points = [Point(xy) for xy in line.coords]
        points += [line.interpolate(i*spacing) for i in range(1, int(line.length/spacing)+1)]
        for point in points:
            optional[(point.x, point.y)].add(pm)
    conflicts = []
    for xy, owners in sorted(optional.items()):
        if xy in seeds:
            if owners != seeds[xy]:
                conflicts.append(dict(point=list(xy), owners=sorted(owners | seeds[xy]), reason='MANDATORY_OWNERSHIP_RETAINED'))
        elif len(owners) == 1:
            seeds[xy] = owners
        else:
            conflicts.append(dict(point=list(xy), owners=sorted(owners), reason='SHARED_ROUTE_SEED_EXCLUDED'))
    return seeds, mandatory, conflicts, excluded


def build_generic_service_zones(package, boundary, *, boundary_crs, boundary_basis,
                                source_refs=(), metric_crs=None, route_spacing=10., allow_multipart=True):
    """Add one Polygon/MultiPolygon ZPM per PM without changing source ZNRO.

    ``allow_multipart`` remains accepted for existing callers; all generic
    designs preserve disconnected areas regardless of the legacy option.
    """
    if not boundary_basis or not source_refs:
        raise ValueError('PROJECT_ZONE_BOUNDARY_EVIDENCE_REQUIRED')
    if type(route_spacing) not in (int, float) or not math.isfinite(route_spacing) or route_spacing <= 0:
        raise ValueError('PROJECT_ZONE_ROUTE_SPACING_POSITIVE')
    if package['layers']['ZPM']:
        raise ValueError('PROJECT_ZONE_EXISTING_ZPM_REQUIRES_EXPLICIT_REVIEW')
    boundary = _boundary(boundary)
    pms, premises, boxes, ownership = _facts(package)
    schema = load_schema()
    imported_zones = _source_zones(package, schema, rebuilding=True)
    with using_metric_crs(metric_crs if metric_crs is not None else context_metric_crs()):
        project = _project(package['crs'])
        parent = transform(_project(boundary_crs), boundary)
        seeds, _, conflicts, excluded = _seeds(package, parent, project, pms, premises, boxes, ownership, route_spacing)
        pieces = defaultdict(list)
        if len(pms) == 1:
            pieces[next(iter(pms))].append(parent)
        else:
            points = [Point(xy) for xy in sorted(seeds)]
            cells = voronoi_diagram(MultiPoint(points), envelope=parent.envelope, edges=False)
            for cell in cells.geoms:
                owners = set().union(*(seeds[(p.x, p.y)] for p in points if cell.covers(p)))
                if len(owners) != 1:
                    raise ValueError('PROJECT_ZONE_VORONOI_SEED_AMBIGUITY')
                clipped = cell.intersection(parent)
                if clipped.area:
                    pieces[next(iter(owners))].extend(_area_parts(clipped))
        zones = {pm: unary_union(pieces[pm]) for pm in sorted(pms)}
        if any(g.geom_type not in {'Polygon','MultiPolygon'} or g.is_empty or not g.is_valid for g in zones.values()):
            raise ValueError('PROJECT_ZONE_INVALID_GEOMETRY')
        disconnected={pm:len(g.geoms)for pm,g in zones.items()if g.geom_type=='MultiPolygon'}
        multipart_present=bool(disconnected)or any(shape(row['geometry']).geom_type=='MultiPolygon'for row in imported_zones)
        out = deepcopy(package)
        counts = Counter()
        for code, pm in ownership.items():
            counts[pm] += premises[code]['properties']['NB_LOC_TOT']
        unproject = Transformer.from_crs(context_metric_crs(), package['crs'], always_xy=True).transform
        for pm, geometry in zones.items():
            source = pms[pm]['properties']
            props = dict.fromkeys(schema['ZPM'])
            props.update(CODE=pm, REF_SRO=pm, REF_NRO=source.get('REF_NRO'), REF_PLAQUE=source.get('REF_PLAQUE'),
                         NB_PRISES=counts[pm], STATUT='EN PROJET', COMMENT=BASIS)
            out['layers']['ZPM'].append(dict(properties=props, geometry=mapping(transform(unproject, geometry))))
            for field, value in props.items():
                if value is not None:
                    out.setdefault('field_evidence', []).append(dict(layer='ZPM', code=pm, field=field, value=value,
                        basis='GENERATED_DESIGN', rule_id=BASIS, source_refs=list(source_refs), confidence=1.,
                        scope='OBJECT', review_status=BASIS))
        out['layers']['ZNRO'] = deepcopy(imported_zones)
        absence = out.setdefault('absence_reasons', {})
        absence.pop('ZPM', None)
        if out['layers']['ZNRO']:
            absence.pop('ZNRO', None)
        else:
            absence['ZNRO'] = 'NO_SOURCE_ZNRO_PROVIDED;PROJECT_DISTRIBUTION_SCOPE_ONLY'
        out['service_zone_design'] = dict(basis=BASIS, scope='PROJECT_DISTRIBUTION', boundary_basis=boundary_basis,
            boundary_geometry=mapping(boundary), boundary_crs=str(boundary_crs), metric_crs=context_metric_crs(),
            source_refs=list(source_refs), ownership=ownership, assigned_units=dict(sorted(counts.items())),
            seed_count=len(seeds), seed_conflicts=conflicts, route_spacing_m=route_spacing,
            excluded_transport_seed_objects=excluded, disconnected_parts=disconnected,
            schema_compatibility='POLYGON_MULTIPOLYGON'if multipart_present else'POLYGON',
            source_znro_preserved=True, nro_site_invented=False)
        out['service_zone_design'].update(validate_generic_service_zones(out))
        return out, deepcopy(out['service_zone_design'])


def validate_generic_service_zones(package):
    """Recheck explicit assignment, exact planning-scope mosaic, and source facts."""
    pms, premises, boxes, ownership = _facts(package)
    scope = package['design_scope']
    audit = package.get('service_zone_design', {})
    if audit.get('basis') != BASIS or not audit.get('boundary_basis') or not audit.get('source_refs'):
        raise ValueError('PROJECT_ZONE_BOUNDARY_EVIDENCE_REQUIRED')
    boundary = _boundary(audit['boundary_geometry'])
    schema = load_schema()
    _source_zones(package, schema)
    with using_metric_crs(audit.get('metric_crs', context_metric_crs())):
        project = _project(package['crs'])
        parent = transform(_project(audit['boundary_crs']), boundary)
        tolerance = max(1e-8, parent.area*1e-10)
        if scope.get('boundary_geometry') is not None:
            declared = transform(_project(scope.get('boundary_crs', package['crs'])), _boundary(scope['boundary_geometry']))
            if parent.symmetric_difference(declared).area > tolerance:
                raise ValueError('PROJECT_ZONE_EXPLICIT_BOUNDARY_CHANGED')
        rows = package['layers']['ZPM']
        if len(rows) != len(pms):
            raise ValueError('PROJECT_ZONE_CARDINALITY')
        zones, expected = {}, Counter()
        for row in rows:
            props = row['properties']
            if list(props) != list(schema['ZPM']):
                raise ValueError('PROJECT_ZONE_CANONICAL_FIELDS')
            pm = props.get('REF_SRO')
            if pm not in pms or pm in zones or props.get('CODE') != pm:
                raise ValueError('PROJECT_ZONE_PM_REFERENCE')
            source = pms[pm]['properties']
            if any(props.get(f) != source.get(f) for f in ('REF_NRO', 'REF_PLAQUE')):
                raise ValueError('PROJECT_ZONE_NETWORK_REFERENCE')
            geometry = shape(row['geometry'])
            if geometry.geom_type not in {'Polygon','MultiPolygon'} or geometry.is_empty or not geometry.is_valid:
                raise ValueError('PROJECT_ZONE_INVALID_GEOMETRY')
            zones[pm] = transform(project, geometry)
        for i, pm in enumerate(sorted(zones)):
            for other in sorted(zones)[i+1:]:
                if zones[pm].intersection(zones[other]).area > tolerance:
                    raise ValueError('PROJECT_ZONE_INTERIOR_OVERLAP')
        if unary_union(list(zones.values())).symmetric_difference(parent).area > tolerance:
            raise ValueError('PROJECT_ZONE_SCOPE_COVERAGE')
        _, mandatory, _, _ = _seeds(package, parent, project, pms, premises, boxes, ownership, audit['route_spacing_m'])
        for code, pm, point in mandatory:
            if not zones[pm].buffer(.001).covers(point):
                raise ValueError('PROJECT_ZONE_WRONG_PM_MEMBERSHIP:' + code)
        for code, pm in ownership.items():
            expected[pm] += premises[code]['properties']['NB_LOC_TOT']
        for row in rows:
            if row['properties']['NB_PRISES'] != expected[row['properties']['REF_SRO']]:
                raise ValueError('PROJECT_ZONE_DEMAND_CONSERVATION')
        if audit.get('ownership') != ownership or audit.get('assigned_units') != dict(sorted(expected.items())):
            raise ValueError('PROJECT_ZONE_OWNERSHIP_CHANGED')
    return dict(status='PASS', checks=['FORMAL_OWNERSHIP', 'PM_IMB_AND_BOX_COVERAGE', 'DISJOINT_INTERIORS',
        'EXACT_PLANNING_SCOPE_UNION', 'DEMAND_CONSERVATION', 'SOURCE_ZNRO_PRESERVED', 'NO_INVENTED_NRO'])
