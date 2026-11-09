"""User-authorized three-class research partition using cached OSM road proxies.

Widths are configurable research assumptions, never measured curbs. Accepted
building/other-roof and fixed/indoor geometry is preserved. No solver runs here.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

# Standalone portable CLI also supports Python's isolated (-I) mode.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from shared_entry_policy import shared_entry_enabled, apply_shared_entry_policy

from pyproj import Transformer
from shapely.geometry import GeometryCollection, LineString, Point, mapping, shape
from shapely.ops import transform, unary_union

DEFAULT_WIDTHS_M = {
    'motorway': 7., 'trunk': 7., 'primary': 6.5, 'secondary': 6., 'tertiary': 5.5,
    'motorway_link': 4., 'trunk_link': 4., 'primary_link': 4., 'secondary_link': 4.,
    'tertiary_link': 4., 'unclassified': 4.5, 'residential': 4.5,
    'living_street': 3.5, 'service': 3., 'parking_aisle': 2.5, 'driveway': 2.5,
    'track': 2.5, 'pedestrian': 2., 'footway': 1.5, 'path': 1.5,
    'cycleway': 2., 'steps': 1.5, 'bridleway': 2.,
}
NONMOTOR = {'pedestrian', 'footway', 'path', 'cycleway', 'steps', 'bridleway'}
FLAGS = dict(HUMAN_REVIEWED=False, human_reviewed=False, field_verified=False,
             ground_wall_verified=False, width_surveyed=False, requires_review=True,
             construction_permission_confirmed=False, access_permission_confirmed=False)


def _union(features):
    return unary_union([shape(f['geometry']) for f in features])


def _area(g):
    if g.geom_type in {'Polygon', 'MultiPolygon'}:
        return g
    return unary_union([_area(part) for part in getattr(g, 'geoms', ()) if part.area > 0])


def _feature(code, geometry, refs, **attributes):
    return dict(type='Feature', geometry=mapping(geometry), properties=dict(
        CODE=code, source_refs=deepcopy(refs), authorization='USER_ACCEPTED_THREE_CLASS_RESEARCH',
        review_status='ACCEPTED_RESEARCH', ground_reference_status='INTERPRETED_NOT_SURVEYED',
        **FLAGS, **attributes))


def _axis_topology(geometries):
    """Node existing OSM axes only; dangling ends are retained, never bridged."""
    def lines(g):
        if g.geom_type == 'LineString' and not g.is_empty:
            return [g]
        return [line for part in getattr(g, 'geoms', ()) for line in lines(part)]
    edges = lines(unary_union(geometries))
    adjacency, degrees = {}, {}
    for edge in edges:
        a, b = [tuple(round(v, 7) for v in point) for point in (edge.coords[0], edge.coords[-1])]
        adjacency.setdefault(a, set()).add(b)
        adjacency.setdefault(b, set()).add(a)
        degrees[a] = degrees.get(a, 0) + 1
        degrees[b] = degrees.get(b, 0) + 1
    remaining, count = set(adjacency), 0
    while remaining:
        count += 1
        stack = [remaining.pop()]
        while stack:
            for node in adjacency[stack.pop()]:
                if node in remaining:
                    remaining.remove(node)
                    stack.append(node)
    return dict(noded_axis_edge_count=len(edges), road_axis_graph_components=count,
                dangling_end_count=sum(value == 1 for value in degrees.values()),
                junction_count=sum(value > 2 for value in degrees.values()),
                dangling_ends_automatically_extended=False, axis_graph_is_routing_graph=False)


def _tags(feature):
    result = deepcopy(feature.get('properties', {}))
    for key in ('tags_json', 'osm_tags'):
        value = result.get(key)
        if value:
            result.update(json.loads(value) if isinstance(value, str) else value)
    return result


def _number(value, *, width=False):
    if value is None:
        return None
    text = str(value).strip().lower()
    # Semicolon/range tags describe varying widths: use the explicit maximum.
    numbers = [float(v) for v in re.findall(r'\d+(?:\.\d+)?', text)]
    if not numbers:
        return None
    number = max(numbers)
    if width and ('ft' in text or "'" in text):
        number *= .3048
    return number if 0 < number <= (60 if width else 12) else None


def _settings(config):
    result = dict(margin_each_side_m=.25, lane_width_m=3.25,
                  class_widths_m=deepcopy(DEFAULT_WIDTHS_M))
    config = config or {}
    result['class_widths_m'].update(config.get('class_widths_m', {}))
    for key in ('margin_each_side_m', 'lane_width_m'):
        if key in config:
            result[key] = float(config[key])
    if not 0 <= result['margin_each_side_m'] <= 2 or not 1 <= result['lane_width_m'] <= 5:
        raise ValueError('BOUNDED_EXPLICIT_RESEARCH_WIDTH_SETTINGS_REQUIRED')
    if any(not 0 < float(v) <= 60 for v in result['class_widths_m'].values()):
        raise ValueError('POSITIVE_BOUNDED_ROAD_CLASS_WIDTH_REQUIRED')
    return result


def _width(tags, settings):
    value = _number(tags.get('width'), width=True)
    if value:
        return value, 'OSM_WIDTH_TAG'
    lanes = _number(tags.get('lanes'))
    if lanes:
        return lanes * settings['lane_width_m'], 'OSM_LANES_RESEARCH_LANE_WIDTH'
    key = tags.get('service') if tags.get('service') in {'parking_aisle', 'driveway'} else tags['highway']
    return float(settings['class_widths_m'][key]), 'CONFIGURABLE_HIGHWAY_CLASS_DEFAULT'


def rebuild_three_class_surfaces(design_surfaces, admission, osm_roads, *, config=None,
                                 source_refs=None, accepted_research_assumptions=False):
    """Return copied solver/admission, three visible class layers and a ledger.

    OSM geometries must already use EPSG:32629. Engine ``roads`` contains motor
    proxies; all OSM road/path subtypes appear in ``class_layers['roads']``.
    Public candidates include motor roads for the existing crossing predicate.
    Unknown masks are explicitly retired to evidence under this user policy.
    """
    if accepted_research_assumptions is not True:
        raise ValueError('EXPLICIT_THREE_CLASS_RESEARCH_AUTHORIZATION_REQUIRED')
    if design_surfaces.get('crs') != 'EPSG:32629':
        raise ValueError('THREE_CLASS_INPUT_MUST_BE_EPSG_32629')
    settings, refs = _settings(config), deepcopy(source_refs or [])
    solver, admitted = deepcopy(design_surfaces), deepcopy(admission)
    layers = solver['layers']
    scope = _union(layers['design_scope'])
    if scope.is_empty or not scope.is_valid:
        raise ValueError('VALID_RESEARCH_SCOPE_REQUIRED')
    buildings = _union(layers.get('buildings', []) + layers.get('obstacles_static', []))
    old_roads = _union(layers.get('roads', []))
    old_public = _union(layers.get('routing_surface_candidates', []))
    all_roads, motor_roads, nonmotor_roads, rows, unsupported = [], [], [], [], []
    axis_parts = []
    for index, feature in enumerate(osm_roads):
        tags = _tags(feature)
        highway = tags.get('highway') or tags.get('area:highway')
        code = str(tags.get('osm_id', tags.get('CODE', feature.get('id', index))))
        if highway not in settings['class_widths_m']:
            unsupported.append(dict(CODE=tags.get('CODE', code), osm_id=code, highway=highway,
                                    reason='NOT_AN_OSM_ROAD_OR_PATH_NO_PARKING_AREA_PROMOTION'))
            continue
        tags['highway'] = highway
        geometry = shape(feature['geometry'])
        if not geometry.is_valid or geometry.is_empty:
            raise ValueError('VALID_OSM_ROAD_GEOMETRY_REQUIRED:' + code)
        base_width, width_basis = _width(tags, settings)
        total_width = base_width + 2 * settings['margin_each_side_m']
        if geometry.geom_type in {'LineString', 'MultiLineString'}:
            proxy = geometry.buffer(total_width / 2, cap_style=1, join_style=1, quad_segs=8)
            derivation = 'USER_AUTHORIZED_OSM_CENTERLINE_RESEARCH_WIDTH_PROXY'
        elif geometry.geom_type in {'Polygon', 'MultiPolygon'} and (tags.get('area') == 'yes' or tags.get('area:highway')):
            proxy = geometry.buffer(settings['margin_each_side_m'], join_style=1, quad_segs=8)
            derivation = 'OSM_EXPLICIT_HIGHWAY_AREA_WITH_RESEARCH_MARGIN'
        else:
            unsupported.append(dict(CODE=tags.get('CODE', code), osm_id=code, highway=highway,
                                    reason='ROAD_LINE_OR_EXPLICIT_HIGHWAY_AREA_REQUIRED'))
            continue
        requested = _area(proxy.intersection(scope))
        if requested.is_empty:
            continue
        accepted = _area(requested.difference(buildings))
        motor = highway not in NONMOTOR
        axis_in_scope = geometry.intersection(scope) if geometry.geom_type.endswith('LineString') else GeometryCollection()
        unblocked_axis = axis_in_scope.difference(buildings)
        missing_axis = unblocked_axis.difference(accepted.buffer(1e-7)).length
        if missing_axis > 1e-5:
            raise ValueError('OSM_UNBLOCKED_AXIS_LOST_FROM_ROAD_PROXY:' + code)
        if not unblocked_axis.is_empty:
            axis_parts.append(unblocked_axis)
        row = dict(osm_id=code, highway=highway, service=tags.get('service'), osm_tags=tags,
                   geometry_type=geometry.geom_type, base_width_m=base_width,
                   margin_each_side_m=settings['margin_each_side_m'], proxy_total_width_m=total_width,
                   width_basis=width_basis, width_surveyed=False, motor_vehicle_guard=motor,
                   derivation=derivation, requested_area_m2=requested.area, accepted_area_m2=accepted.area,
                   building_clipped_area_m2=requested.intersection(buildings).area,
                   axis_length_in_scope_m=axis_in_scope.length,
                   axis_blocked_by_building_m=axis_in_scope.intersection(buildings).length,
                   unblocked_axis_missing_m=missing_axis,
                   round_caps_and_junctions=True, status='ACCEPTED_RESEARCH' if not accepted.is_empty else 'BLOCKED_BY_ACTUAL_BUILDING')
        rows.append(row)
        if accepted.is_empty:
            continue
        result = _feature('OSM-RESEARCH:' + code, accepted, refs,
                          geometry_role='ROAD_AREA', road_surface_class='OSM_WIDTH_RESEARCH_PROXY_NOT_MEASURED',
                          highway=highway, service=tags.get('service'), osm_id=code, osm_tags=tags,
                          base_width_m=base_width, proxy_total_width_m=total_width,
                          width_basis=width_basis, motor_vehicle_guard=motor, derivation=derivation,
                          centerline_buffer_used=geometry.geom_type in {'LineString', 'MultiLineString'})
        all_roads.append(result)
        (motor_roads if motor else nonmotor_roads).append(deepcopy(result))
    road_union = _union(all_roads)
    building_class = _area(buildings.intersection(scope))
    open_ground = _area(scope.difference(buildings.union(road_union)))
    public = _area(scope.difference(buildings))
    class_layers = dict(buildings=[_feature('THREE_CLASS_BUILDINGS', building_class, refs, visible_class='BUILDINGS')],
                        roads=deepcopy(all_roads),
                        open_ground=[_feature('THREE_CLASS_OPEN_GROUND', open_ground, refs, visible_class='OPEN_GROUND')])
    partition = unary_union([building_class, road_union, open_ground])
    checks = dict(scope_partition_symmetric_difference_m2=partition.symmetric_difference(scope).area,
                  building_road_overlap_m2=building_class.intersection(road_union).area,
                  building_open_overlap_m2=building_class.intersection(open_ground).area,
                  road_open_overlap_m2=road_union.intersection(open_ground).area)
    if any(value > 1e-6 for value in checks.values()):
        raise ValueError('THREE_CLASS_PARTITION_FAILED:' + json.dumps(checks))
    unknown_evidence = deepcopy(admitted.get('unknown_ground', layers.get('unknown_ground', [])))
    aliases = {}
    for label, container, key in [
        ('solver.unknown_ground', solver, 'unknown_ground'),
        ('solver.unconfirmed_ground', solver, 'unconfirmed_ground'),
        ('solver.layers.unconfirmed_ground', layers, 'unconfirmed_ground'),
        ('solver.layers.unresolved_ground_conflicts', layers, 'unresolved_ground_conflicts'),
        ('admission.unconfirmed_ground', admitted, 'unconfirmed_ground'),
        ('admission.layers.unconfirmed_ground', admitted.get('layers', {}), 'unconfirmed_ground')]:
        if key in container:
            if container[key]:
                aliases[label] = deepcopy(container[key])
                unknown_evidence.extend(deepcopy(container[key]))
            container[key] = []
    unknown_ids = {f.get('properties', {}).get('CODE') for f in unknown_evidence}
    parent_reviews = deepcopy(admitted.get('fixed_asset_reviews', []))
    evidence = dict(unknown_ground_evidence=unknown_evidence,
                    legacy_road_envelope_evidence=deepcopy(layers.get('roads', [])),
                    parent_unknown_resolution=deepcopy(solver.get('unknown_resolution')),
                    parent_fixed_asset_reviews=parent_reviews,
                    parent_pending=deepcopy(admitted.get('pending', [])))
    if aliases:
        evidence['legacy_unknown_alias_evidence'] = aliases
    layers['roads'] = motor_roads
    layers['nonmotor_roads_reference'] = nonmotor_roads
    layers['unknown_ground'] = []
    layers['routing_surface_candidates'] = [_feature('THREE_CLASS_RESEARCH_PUBLIC', public, refs,
        geometry_role='RESEARCH_ROUTING_SURFACE', other_land_open_authorization='USER_EXPLICIT_THREE_CLASS_POLICY')]
    # Legacy access/reference polygons are evidence, not a fourth active class.
    layers.pop('non_carriageway_access_corridors', None)
    solver['routing_policy']['unconfirmed_ground'] = 'USER_ACCEPTED_THREE_CLASS_RESEARCH_OTHER_LAND_OPEN'
    solver['unknown_resolution'] = dict(policy='USER_ACCEPTED_THREE_CLASS_RESEARCH_COMPLEMENT',
                                         active_unknown_area_m2=0, evidence_unknown_area_m2=_union(unknown_evidence).area)
    if solver.get('road_review'):
        solver['road_review']['superseded_by'] = 'THREE_CLASS_OSM_RESEARCH_PROXY'
    inherited_blocks = [reason for reason in admitted.get('blocking_reasons', [])
                        if 'UNKNOWN_GROUND' not in str(reason) and 'UNCONFIRMED_GROUND' not in str(reason)]
    status = 'BLOCKED' if inherited_blocks or (admitted.get('status') == 'BLOCKED' and not admitted.get('blocking_reasons')) else 'ADMITTED_RESEARCH'
    solver['surface_admission_status'] = status
    solver['schema'] = 'cad2gis.three_class_research_solver_surfaces.v1'
    solver['research_limitations'] = list(dict.fromkeys(solver.get('research_limitations', []) + [
        'OSM_PROXY_WIDTHS_ARE_RESEARCH_ASSUMPTIONS_NOT_MEASURED_CURBS',
        'OTHER_NON_BUILDING_LAND_IS_OPEN_BY_USER_RESEARCH_ASSUMPTION']))
    report = dict(schema='cad2gis.three_class_osm_research_review.v1', status=status, **FLAGS,
                  policy='USER_ACCEPTED_THREE_CLASS_RESEARCH', width_config=settings,
                  centerline_width_is_research_proxy_not_measurement=True,
                  road_presence_and_connectivity_source='OSM_CACHED_WAY_GEOMETRY',
                  building_owner_count=len(layers.get('buildings', [])),
                  other_roof_count=len(layers.get('obstacles_static', [])),
                  building_and_fixed_source_geometry_changed=False,
                  osm_feature_count=len(osm_roads), adopted_road_count=len(all_roads),
                  motor_guard_count=len(motor_roads), nonmotor_road_count=len(nonmotor_roads),
                  roads=rows, unsupported_osm_features=unsupported,
                  old_road_area_m2=old_roads.area, road_class_area_m2=road_union.area,
                  motor_guard_area_m2=_union(motor_roads).area,
                  old_road_removed_m2=old_roads.difference(_union(motor_roads)).area,
                  new_road_added_m2=_union(motor_roads).difference(old_roads).area,
                  scope_area_m2=scope.area, building_class_area_m2=building_class.area,
                  open_ground_area_m2=open_ground.area, public_area_m2=public.area,
                  added_public_area_m2=public.difference(old_public).area,
                  retired_unknown_area_m2=_union(unknown_evidence).area,
                  unblocked_axis_missing_total_m=sum(row['unblocked_axis_missing_m'] for row in rows),
                  osm_axis_topology=_axis_topology(axis_parts),
                  inherited_unrelated_blocking_reasons=inherited_blocks,
                  partition_checks=checks, fresh_surface_admission_required=True, fresh_graph_required=True,
                  graph_generated=False, optimizer_executed=False)
    solver['three_class_review'] = dict(report=deepcopy(report), **evidence)
    admitted['layers'] = deepcopy(layers)
    admitted['unknown_ground'] = []
    admitted['blocking_reasons'] = inherited_blocks
    admitted['pending'] = [entry for entry in admitted.get('pending', []) if entry.get('feature_id') not in unknown_ids]
    admitted['status'] = status
    admitted['three_class_review'] = deepcopy(report)
    admitted['unknown_resolution'] = deepcopy(solver['unknown_resolution'])
    for review in admitted.get('fixed_asset_reviews', []):
        if not review.get('analysis_geometry'):
            continue
        point = shape(review['analysis_geometry'])
        review.update(inside_unknown_ground=False, on_admitted_surface=public.covers(point),
                      intersects_avoidance=buildings.intersects(point))
        review['status'] = 'FIXED_TERMINAL_ENTRY_REVIEW_REQUIRED' if not public.covers(point) else 'ON_ADMITTED_RESEARCH_SURFACE'
    admitted['design_surfaces'] = deepcopy(solver)
    record = dict(schema='cad2gis.three_class_research_admission_record.v1', crs=solver['crs'],
                  project_id=admitted.get('project_id'), layers=dict(
        design_scope=deepcopy(layers['design_scope']),
        building_ownership_envelopes=deepcopy(layers.get('buildings', [])),
        building_ground_research=deepcopy(layers.get('obstacles_static', [])),
        roads_ground_research=deepcopy(motor_roads), unknown_ground=[],
        routing_surface_candidates=deepcopy(layers['routing_surface_candidates'])))
    return dict(design_surfaces=solver, admission=admitted, class_layers=class_layers,
                admission_record=record, report=report)


def admit_three_class_result(result, *, project_id):
    """Run the existing source-aware admission contract on the new record."""
    here = Path(__file__).resolve()
    for runtime in (here.parents[1], here.parents[2] / 'project'):
        if (runtime / 'cad2gis/design/multisource_surface_contract.py').is_file():
            sys.path.insert(0, str(runtime))
            break
    from cad2gis.design.multisource_surface_contract import build_surface_admission
    result = deepcopy(result)
    solver, previous, report = result['design_surfaces'], result['admission'], result['report']
    fresh = build_surface_admission(result['admission_record'], project_id=project_id,
        fixed_assets=previous.get('fixed_assets', []), accepted_research_assumptions=True)
    inherited = report['inherited_unrelated_blocking_reasons']
    if previous.get('status') == 'BLOCKED' and not inherited:
        inherited = ['INHERITED_UNEXPLAINED_ADMISSION_BLOCK']
    fresh['blocking_reasons'] = list(dict.fromkeys(fresh['blocking_reasons'] + inherited))
    if fresh['blocking_reasons']:
        fresh['status'] = 'BLOCKED'
    report.update(status=fresh['status'], fresh_surface_admission_status=fresh['status'],
                  fresh_surface_admission_required=False, fresh_surface_admission_pending_count=len(fresh['pending']))
    extras = {key: deepcopy(value) for key, value in solver['layers'].items() if key not in fresh['layers']}
    if fresh['status']=='BLOCKED':
        # Rejected ownership is still visible for engineering correction.  It
        # never becomes graph-eligible merely by surviving in the preview.
        report['preview_rejected_buildings_retained']=True
    else:
        solver['layers'] = {**deepcopy(fresh['layers']), **extras}
    solver['surface_admission_status'] = fresh['status']
    solver['three_class_review']['report'] = deepcopy(report)
    fresh['three_class_review'] = deepcopy(report)
    fresh['unknown_resolution'] = deepcopy(solver['unknown_resolution'])
    for key in ('boundary_regularization_receipt', 'research_assumptions'):
        if key in previous:
            fresh[key] = deepcopy(previous[key])
    fresh['design_surfaces'] = deepcopy(solver)
    result['admission'] = fresh
    return result


def apply_request(request):
    shared_entry_enabled(request,project_id=request.get('project_id'))  # strict bool before I/O
    baseline, output = Path(request['baseline_directory']).resolve(), Path(request['output_directory']).resolve()
    if output == baseline or output.is_relative_to(baseline):
        raise ValueError('NEW_OUTPUT_DIRECTORY_REQUIRED')
    read = lambda path: json.loads(Path(path).read_text(encoding='utf8'))
    design_path, admission_path, osm_path = baseline / 'design-surfaces.json', baseline / 'admission.json', Path(request['osm_roads_file']).resolve()
    refs = []
    for path, key in [(design_path, 'baseline_design_sha256'), (admission_path, 'baseline_admission_sha256'), (osm_path, 'osm_sha256')]:
        digest = sha256(path.read_bytes()).hexdigest()
        if request.get(key) and request[key] != digest:
            raise ValueError('THREE_CLASS_SOURCE_HASH_MISMATCH:' + str(path))
        refs.append(dict(path=str(path), sha256=digest, provider='OpenStreetMap' if path == osm_path else 'PREPARED_ACCEPTED_BUILDING_SOURCE',
                         role='THREE_CLASS_RESEARCH_SOURCE'))
    osm = read(osm_path)
    crs = osm.get('crs', 'EPSG:4326')
    if isinstance(crs, dict):
        crs = crs['properties']['name']
    features = deepcopy(osm['features'])
    if crs != 'EPSG:32629':
        convert = Transformer.from_crs(crs, 32629, always_xy=True).transform
        for feature in features:
            feature['geometry'] = mapping(transform(convert, shape(feature['geometry'])))
    baseline_design,baseline_admission=read(design_path),read(admission_path)
    project_id=request.get('project_id',baseline_admission.get('project_id','RESEARCH'))
    enabled=shared_entry_enabled(request,project_id=project_id)
    baseline_design.setdefault('routing_policy',{})['allow_shared_boundary_entry']=enabled
    baseline_design=apply_shared_entry_policy(baseline_design,project_id=project_id)
    result = rebuild_three_class_surfaces(baseline_design, baseline_admission, features,
        config=request.get('config'), source_refs=refs,
        accepted_research_assumptions=request.get('accepted_research_assumptions'))
    result = admit_three_class_result(result, project_id=project_id)
    result['design_surfaces']=apply_shared_entry_policy(result['design_surfaces'],project_id=project_id)
    result['admission_record'].setdefault('routing_policy',{})['allow_shared_boundary_entry']=enabled
    result['admission_record']=apply_shared_entry_policy(result['admission_record'],project_id=project_id)
    result['admission']['routing_policy']=deepcopy(result['design_surfaces']['routing_policy'])
    result['report']['allow_shared_boundary_entry']=enabled
    result['design_surfaces']['three_class_review']['report']['allow_shared_boundary_entry']=enabled
    result['admission']['three_class_review']['allow_shared_boundary_entry']=enabled
    result['admission']['design_surfaces']=deepcopy(result['design_surfaces'])
    output.mkdir(parents=True, exist_ok=True)
    values = {'design-surfaces.json': result['design_surfaces'], 'admission.json': result['admission'],
              'three-class-review.json': result['report'], 'three-class-request.json': request,
              'three-class-admission-record.json': result['admission_record']}
    for key, features in result['class_layers'].items():
        values['three_class_' + key + '.geojson'] = dict(type='FeatureCollection',
            crs=dict(type='name', properties=dict(name='EPSG:32629')), features=features)
    for name, value in values.items():
        (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')
    return result['report']


if __name__ == '__main__':
    result = apply_request(json.loads(Path(sys.argv[1]).read_text(encoding='utf8')))
    print(json.dumps(result, ensure_ascii=True))
    raise SystemExit(0 if result['status'] == 'ADMITTED_RESEARCH' else 2)
