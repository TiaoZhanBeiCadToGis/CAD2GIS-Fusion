"""Validated manual research revisions. No inference, graph or solve runs here.

Surface snapshots and ADD/BLOCK lines are versioned separately from prepared
inputs. ADD is only a graph proposal; exact solver checks and quota selection
remain mandatory. BLOCK forbids exact intersection without inventing a buffer.
"""
from shared_entry_policy import shared_entry_enabled, shared_entry_constraints, public_shared_entry_allowed, apply_shared_entry_policy, validate_frozen_shared_entry_option
from entry_quota import maximum_shared_entries, portfolio_variant, entry_can_be_selected, physical_entry_counts, counted_entry
from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import shutil
import sys

from pyproj import CRS as ProjectionCRS, Transformer
from pyproj.exceptions import ProjError
from shapely.geometry import GeometryCollection, LineString, Point, mapping, shape
from shapely.ops import transform, unary_union
from shapely.strtree import STRtree

CRS = 'EPSG:32629'
EPS = .001
FLAGS = dict(field_verified=False, ground_wall_verified=False, requires_review=True,
             construction_permission_confirmed=False, access_permission_confirmed=False)
MECHANICAL_RECHECK_REASONS = {
    'OWNERSHIP_ENVELOPE_NOT_ADMITTED', 'OWNERSHIP_FIXED_POINT_INCONSISTENT',
    'FIXED_ENDPOINT_FOREIGN_DEPTH_REVIEW_REQUIRED', 'FIXED_PBO_FOREIGN_FACE_REVIEW_REQUIRED',
    'FACADE_FIT_TOPOLOGY_REVIEW_REQUIRED',
    'DRAFT_IMB_NOT_COVERED', 'DRAFT_FIXED_PBO_FOREIGN_FACE_REVIEW',
}
# These evidence gaps may be replaced by an explicit, recorded choice to use
# non-surveyed manual research geometry. This is deliberately not a prefix rule:
# permissions, missing source facts and unknown blocks must remain blocking.
MANUAL_RESEARCH_GEOMETRY_REASONS = {
    'DRAFT_REQUIRES_USER_BOUNDARY_ACCEPTANCE',
    'IMB_GROUND_BASELINE_REVIEW_REQUIRED',
    'NEW_FACADE_OUTER_JOINT_IMAGE_REVIEW_REQUIRED',
    'PLAN_0008_0009_NEW_GROUND_FRONTAGE_OUTER_JOINT_REVIEW_REQUIRED',
}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _hash(value):
    return sha256(_json(value).encode('utf8')).hexdigest()


def _digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')


def _props(feature):
    return feature.get('properties', {})


def _code(feature, fallback=''):
    return str(_props(feature).get('CODE', fallback))


def _union(features):
    return unary_union([shape(f['geometry']) for f in features])


def _crs_name(value):
    if isinstance(value, dict): value = value.get('properties', {}).get('name')
    return ProjectionCRS.from_user_input(value).to_string()


def _same_crs(a, b):
    try:
        return ProjectionCRS.from_user_input(_crs_name(a)) == ProjectionCRS.from_user_input(_crs_name(b))
    except (ValueError, TypeError, ProjError):
        return False


def _analysis_crs(surface, metric_crs=None, analysis_crs=None):
    supplied = [value for value in (metric_crs, analysis_crs) if value is not None]
    if len(supplied) == 2 and not _same_crs(supplied[0], supplied[1]):
        raise ValueError('MANUAL_ANALYSIS_CRS_CONFLICT')
    value = supplied[0] if supplied else surface.get('metric_crs') or surface.get('analysis_crs') or surface.get('crs') or CRS
    projection = ProjectionCRS.from_user_input(_crs_name(value))
    if (not projection.is_projected or len(projection.axis_info) < 2 or
            any(not math.isfinite(axis.unit_conversion_factor) or abs(axis.unit_conversion_factor-1.) > 1e-9
                for axis in projection.axis_info)):
        raise ValueError('MANUAL_ANALYSIS_CRS_REQUIRES_PROJECTED_METRES')
    return projection.to_string()


def _fc(features, crs=CRS):
    if isinstance(crs, dict): crs = crs.get('properties', {}).get('name')
    return dict(type='FeatureCollection', crs=dict(type='name', properties=dict(name=crs)), features=features)


def _feature(code, geometry, **props):
    return dict(type='Feature', geometry=mapping(geometry), properties=dict(CODE=code, **props))


def _unknown(surface, admission):
    rows = []
    for container in (surface, admission, surface.get('layers', {}), admission.get('layers', {})):
        for key in ('unknown_ground', 'unconfirmed_ground'):
            rows.extend(container.get(key, []))
    return _union(rows)


def _snapshot(surface):
    layers = surface['layers']
    features = []
    for key in ('buildings', 'obstacles_static'):
        for index, item in enumerate(layers.get(key, [])):
            code = _code(item, f'OTHER_ROOF:{index}')
            features.append(_feature(code, shape(item['geometry']), review_class='BUILDING', action='REPLACE',
                owner_code=code if key == 'buildings' else '',
                subtype='OWNED_BUILDING' if key == 'buildings' else 'OTHER_ROOF', group_id='', note=''))
    roads = layers.get('roads', []) + layers.get('nonmotor_roads_reference', [])
    for index, item in enumerate(roads):
        motor = item in layers.get('roads', [])
        features.append(_feature(_code(item, f'ROAD:{index}'), shape(item['geometry']), review_class='ROAD',
            action='REPLACE', owner_code='', subtype='MOTOR' if motor else 'NONMOTOR', group_id='', note=''))
    public = _union(layers.get('routing_surface_candidates', []))
    open_ground = public.difference(_union(roads)).difference(_union(layers.get('buildings', []) + layers.get('obstacles_static', [])))
    if not open_ground.is_empty:
        features.append(_feature('OPEN_GROUND:0', open_ground, review_class='OPEN_GROUND', action='REPLACE',
                                 owner_code='', subtype='', group_id='', note=''))
    return _fc(features, _analysis_crs(surface))


def _editing_source(baseline, request, main=None):
    main = _read(baseline/'design-surfaces.json') if main is None else main
    analysis_crs = _analysis_crs(main, request.get('metric_crs'), request.get('analysis_crs'))
    if not _same_crs(main.get('crs'), analysis_crs):
        raise ValueError('BASE_SURFACE_CRS_MUST_MATCH_PROJECT_ANALYSIS_CRS')
    path = request.get('pending_preview_file')
    if not path:
        if request.get('pending_preview_sha256'):
            raise ValueError('PENDING_PREVIEW_FILE_REQUIRED_WITH_HASH')
        return main, None
    path = Path(path).resolve()
    data = path.read_bytes()
    digest = sha256(data).hexdigest()
    if request.get('pending_preview_sha256') != digest:
        raise ValueError('PENDING_PREVIEW_HASH_MISMATCH')
    preview = json.loads(data.decode('utf-8-sig'))
    if not _same_crs(preview.get('crs'), analysis_crs) or {_code(f) for f in preview['layers']['buildings']} != {_code(f) for f in main['layers']['buildings']}:
        raise ValueError('PENDING_PREVIEW_BUILDING_ID_OR_CRS_MISMATCH')
    if not _union(preview['layers']['design_scope']).equals(_union(main['layers']['design_scope'])):
        raise ValueError('PENDING_PREVIEW_STUDY_SCOPE_MISMATCH')
    if preview.get('private_fixed_indoor_evidence') != main.get('private_fixed_indoor_evidence'):
        raise ValueError('PENDING_PREVIEW_CANNOT_REPLACE_IMMUTABLE_INDOOR_FACTS')
    pin = dict(path=str(path), sha256=digest, preview_is_not_admitted=True)
    if path.is_relative_to(baseline):
        pin['relative_path'] = str(path.relative_to(baseline))
    return preview, pin


def export_review_snapshot(input_directory, *, pending_preview_file=None, pending_preview_sha256=None,
                           metric_crs=None, analysis_crs=None):
    """Return current admitted classes; never fill legacy active unknown."""
    source, _ = _editing_source(Path(input_directory).resolve(),
        dict(pending_preview_file=pending_preview_file, pending_preview_sha256=pending_preview_sha256,
             metric_crs=metric_crs, analysis_crs=analysis_crs))
    return _snapshot(source)


def manual_edge_allowed(line, block_features):
    line = shape(line) if isinstance(line, dict) else line
    return all(not line.intersects(shape(f['geometry'])) for f in block_features)


def audit_manual_gate_quota(selected_edges, *, maximum_per_group=3):
    groups = {}
    for item in selected_edges:
        data = item[2] if isinstance(item, tuple) and len(item) == 3 else item
        data = data.get('properties', data)
        if data.get('quota_role') in {'INTERNAL_SHARED_BOUNDARY', 'VISIBLE_PUBLIC_OPENING'}:
            continue
        records = data.get('manual_shared_boundary_candidates', [])
        if data.get('portal_group') and data.get('portal_id'):
            records = records + [dict(group_id=data['portal_group'], physical_entry_id=data['portal_id'])]
        for entry in records:
            if entry.get('quota_role') in {'INTERNAL_SHARED_BOUNDARY', 'VISIBLE_PUBLIC_OPENING'}:
                continue
            groups.setdefault(entry['group_id'], set()).add(entry['physical_entry_id'])
    counts = {group: len(entries) for group, entries in sorted(groups.items())}
    return dict(valid=all(count <= maximum_per_group for count in counts.values()),
                counts=counts, maximum_per_group=maximum_per_group,
                exceeded_groups=[group for group, count in counts.items() if count > maximum_per_group])


def _road_check(line, roads):
    """Current engine short-normal rule: 1m verge,75deg,1mm numeric audit."""
    core = roads.buffer(-1.)
    if core.is_empty or not core.intersects(line):
        return True
    segments = []
    for polygon in getattr(roads, 'geoms', [roads]):
        for ring in (polygon.exterior, *polygon.interiors):
            for a, b in zip(ring.coords, list(ring.coords)[1:]):
                segment = LineString([a, b])
                if segment.length > 2:
                    segments.append(segment)
    if not segments:
        return False
    tree = STRtree(segments)
    inside = line.intersection(core.buffer(-EPS))
    for part in getattr(inside, 'geoms', [inside]):
        if part.geom_type != 'LineString' or part.length < .01:
            continue
        mid = part.interpolate(.5, normalized=True)
        a, b = segments[tree.nearest(mid)].coords
        dx, dy = b[0]-a[0], b[1]-a[1]
        norm = math.hypot(dx, dy)
        dx, dy = dx/norm, dy/norm
        for a, b in zip(part.coords, list(part.coords)[1:]):
            vx, vy = b[0]-a[0], b[1]-a[1]
            length = math.hypot(vx, vy)
            if length > 1e-8 and abs((vx*dx+vy*dy)/length) > math.cos(math.radians(75))+1e-8:
                return False
        normal = LineString([(mid.x-dy*100, mid.y+dx*100), (mid.x+dy*100, mid.y-dx*100)]).intersection(core)
        spans = [g.length for g in getattr(normal, 'geoms', [normal]) if g.geom_type == 'LineString' and g.distance(mid) < EPS]
        if not spans or part.length > max(spans)/math.sin(math.radians(75))+.05:
            return False
    return not any(core.contains(Point(line.coords[index])) for index in (0, -1))


def _fresh(record, assets, project_id):
    here = Path(__file__).resolve()
    for runtime in (here.parents[1], here.parents[2] / 'project'):
        if (runtime / 'cad2gis/design/multisource_surface_contract.py').is_file():
            sys.path.insert(0, str(runtime))
            break
    from cad2gis.design.multisource_surface_contract import build_surface_admission
    return build_surface_admission(record, project_id=project_id, fixed_assets=assets, accepted_research_assumptions=True)


def build_manual_revision(base_surface, base_admission, edits, *, project_id, source_refs,
                          accepted_manual_research_geometry=False, review_note='', metric_crs=None, analysis_crs=None):
    """Validate full snapshots; return no solve documents when invalid."""
    issues = []
    def issue(code, cls, message, geometry=None):
        row = dict(CODE=code, review_class=cls, message=message)
        if geometry:
            row['geometry'] = geometry
        issues.append(row)
    surfaces = edits.get('surfaces', edits) if isinstance(edits, dict) else {}
    passages = edits.get('passages', base_surface.get('manual_revision', {}).get('passage_edits', _fc([], base_surface.get('crs', CRS))))
    choice = dict(accepted_manual_research_geometry=accepted_manual_research_geometry, review_note=review_note)
    revision_id = 'manual-' + _hash(dict(base_surface=base_surface, base_admission=base_admission,
        edits=dict(surfaces=surfaces, passages=passages), project_id=project_id, source_refs=source_refs,
        manual_research_geometry_acceptance=choice))[:20]
    result = dict(status='INVALID_REVISION', revision_id=revision_id, solve_ready=False, issues=issues)
    if type(accepted_manual_research_geometry) is not bool or not isinstance(review_note, str):
        issue('', 'ADMISSION', 'MANUAL_RESEARCH_ACCEPTANCE_REQUIRES_BOOLEAN_AND_TEXT_NOTE')
    elif accepted_manual_research_geometry and not review_note.strip():
        issue('', 'ADMISSION', 'MANUAL_RESEARCH_ACCEPTANCE_REQUIRES_NONEMPTY_REVIEW_NOTE')
    if issues:
        return result
    source_refs = deepcopy(source_refs)
    if accepted_manual_research_geometry and not any(ref.get('provider') == 'USER_ACCEPTED_MANUAL_RESEARCH_GEOMETRY' for ref in source_refs):
        source_refs.append(dict(path='manual-research-geometry-choice.json',
            provider='USER_ACCEPTED_MANUAL_RESEARCH_GEOMETRY', sha256=_hash(choice),
            hash_scope='CANONICAL_JSON_PAYLOAD', inline_payload=deepcopy(choice),
            evidence_role='USER_CHOICE_NOT_A_SURVEY', HUMAN_REVIEWED=False, field_verified=False))
    try:
        target_crs = _analysis_crs(base_surface, metric_crs, analysis_crs)
    except (ValueError, TypeError, ProjError) as error:
        issue('', '', str(error)); return result
    for document in (surfaces, passages):
        crs = document.get('crs')
        if isinstance(crs, dict):
            crs = crs.get('properties', {}).get('name')
        if document.get('type') != 'FeatureCollection' or not crs or not _same_crs(crs, target_crs):
            issue('', '', 'EXPLICIT_EPSG32629_FEATURE_COLLECTION_REQUIRED' if target_crs == CRS else 'EXPLICIT_PROJECT_ANALYSIS_CRS_FEATURE_COLLECTION_REQUIRED')
    if not _same_crs(base_surface.get('crs'), target_crs):
        issue('', '', 'BASE_SURFACE_CRS_MUST_BE_EPSG32629' if target_crs == CRS else 'BASE_SURFACE_CRS_MUST_MATCH_PROJECT_ANALYSIS_CRS')
    if issues:
        return result
    maximum_entries = maximum_shared_entries(base_surface, default=2 if project_id.upper().startswith('EJA') else 3)
    base_layers = base_surface['layers']
    owners = {_code(f): f for f in base_layers.get('buildings', [])}
    other = {_code(f, f'OTHER_ROOF:{i}'): f for i, f in enumerate(base_layers.get('obstacles_static', []))}
    scope = _union(base_layers['design_scope'])
    unknown = _unknown(base_surface, base_admission)
    changed, inherited_multi, seen = [], [], set()
    new_owners, new_other, roads, nonmotor, open_features = {}, {}, [], [], []
    new_groups = {}
    for feature in surfaces.get('features', []):
        props, code = _props(feature), _code(feature)
        cls = props.get('review_class')
        if not code or code in seen:
            issue(code, cls, 'UNIQUE_STABLE_CODE_REQUIRED', feature.get('geometry'))
            continue
        seen.add(code)
        if cls not in {'BUILDING', 'ROAD', 'OPEN_GROUND'} or props.get('action', 'REPLACE') != 'REPLACE':
            issue(code, cls, 'SURFACE_CLASS_AND_REPLACE_ACTION_REQUIRED', feature.get('geometry'))
            continue
        if any(props.get(key) for key in ('field_verified', 'ground_wall_verified', 'width_surveyed', 'fixed_assets_moved', 'source_point_moved')):
            issue(code, cls, 'EDIT_CANNOT_CHANGE_MEASUREMENT_FACTS', feature.get('geometry'))
        try:
            geometry = shape(feature['geometry'])
            if geometry.is_empty or not geometry.is_valid or geometry.geom_type not in {'Polygon', 'MultiPolygon'}:
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            issue(code, cls, 'VALID_NONEMPTY_POLYGON_REQUIRED', feature.get('geometry'))
            continue
        original = owners.get(code) or other.get(code)
        unchanged = original is not None and geometry.equals(shape(original['geometry']))
        if geometry.difference(scope).area > 1e-6 and not (cls == 'BUILDING' and unchanged):
            issue(code, cls, 'SURFACE_OUTSIDE_STUDY_SCOPE', feature['geometry'])
        if cls != 'BUILDING' and geometry.intersection(unknown).area > 1e-6:
            issue(code, cls, 'ACTIVE_UNKNOWN_IS_READONLY_PREPARE_POLICY_REQUIRED', feature['geometry'])
        if cls == 'BUILDING':
            owned = code in owners
            if owned and props.get('owner_code') != code:
                issue(code, cls, 'OWNED_BUILDING_MUST_KEEP_FIXED_IMB_CODE', feature['geometry'])
            if not owned and (props.get('owner_code') or props.get('subtype') != 'OTHER_ROOF'):
                issue(code, cls, 'NONOWNER_BUILDING_REQUIRES_OTHER_ROOF_SUBTYPE', feature['geometry'])
            if not unchanged and geometry.geom_type != 'Polygon':
                issue(code, cls, 'MODIFIED_BUILDING_MUST_BE_SINGLE_CONNECTED_POLYGON', feature['geometry'])
            if owned and unchanged and geometry.geom_type == 'MultiPolygon':
                inherited_multi.append(code)
            template = deepcopy(original) if original else _feature(code, geometry,
                geometry_role='CONSERVATIVE_RESEARCH_AVOIDANCE_ENVELOPE', authorization='USER_ACCEPTED_RESEARCH_ASSUMPTION',
                ground_uncertainty='Manual non-surveyed building interpretation.', reason='Manual other-roof review.',
                review_status='ACCEPTED_RESEARCH', source_refs=[])
            template['geometry'] = mapping(geometry)
            if not unchanged:
                template['properties'].update(manual_revision_id=revision_id, manual_note=props.get('note', ''), **FLAGS)
                template['properties']['source_refs'] = template['properties'].get('source_refs', []) + deepcopy(source_refs)
                changed.append(code)
            if accepted_manual_research_geometry:
                template['properties'].update(manual_research_geometry_acceptance=deepcopy(choice),
                    HUMAN_REVIEWED=False, human_reviewed=False, **FLAGS)
                template['properties']['source_refs'] = template['properties'].get('source_refs', []) + [
                    deepcopy(ref) for ref in source_refs if ref not in template['properties'].get('source_refs', [])]
            (new_owners if owned else new_other)[code] = template
            new_groups[code] = geometry
        else:
            output = _feature(code, geometry, review_status='ACCEPTED_RESEARCH', ground_reference_status='INTERPRETED_NOT_SURVEYED',
                geometry_role='ROAD_AREA' if cls == 'ROAD' else 'RESEARCH_ROUTING_SURFACE', source_refs=deepcopy(source_refs),
                manual_revision_id=revision_id, manual_note=props.get('note', ''), **FLAGS)
            if cls == 'ROAD':
                motor = props.get('subtype', 'MOTOR') != 'NONMOTOR'
                output['properties']['motor_vehicle_guard'] = motor
                (roads if motor else nonmotor).append(output)
            else:
                open_features.append(output)
    for code in set(owners)-set(new_owners):
        issue(code, 'BUILDING', 'MISSING_FIXED_IMB_BUILDING_FROM_FULL_SNAPSHOT')
    for code in set(other)-set(new_other):
        issue(code, 'BUILDING', 'MISSING_EXISTING_OTHER_ROOF_FROM_FULL_SNAPSHOT')
    if issues:
        return result
    owner_geometries = {code: shape(feature['geometry']) for code, feature in new_owners.items()}
    for asset in base_admission.get('fixed_assets', []):
        attrs = asset.get('properties', asset)
        code = attrs.get('CODE')
        crs = asset.get('crs') or target_crs
        point = shape(asset['geometry'])
        if not _same_crs(crs, target_crs):
            point = transform(Transformer.from_crs(_crs_name(crs), target_crs, always_xy=True).transform, point)
        if asset.get('layer', attrs.get('layer')) == 'IMB' and code in owner_geometries and not owner_geometries[code].covers(point):
            issue(code, 'BUILDING', 'FIXED_IMB_NOT_COVERED', mapping(point))
        if attrs.get('TYPE') == 'PBO':
            true_owners = [owner for owner, feature in owners.items() if code in _props(feature).get('source_pbo_codes', [])]
            for owner in owner_geometries:
                if owner in true_owners or not owner_geometries[owner].contains(point):
                    continue
                depth = point.distance(owner_geometries[owner].boundary)
                if true_owners:
                    allowed = 0.
                    for exception in base_surface.get('routing_policy', {}).get('fixed_entry_endpoint_exceptions', []):
                        if (exception.get('authorization') == 'USER_CONFIRMED' and exception.get('owner') in true_owners
                                and exception.get('foreign_building') == owner
                                and exception.get('source_pbo_code', code) == code
                                and exception.get('target') and shape(exception['target']).distance(point) < EPS):
                            allowed = max(allowed, exception.get('max_depth_m', 0.))
                    if depth > allowed+1e-8:
                        issue(owner, 'BUILDING', f'FOREIGN_FIXED_PBO_DEPTH_EXCEEDS_AUTHORIZED:{code};depth={depth:.6f};allowed={allowed:.6f}', mapping(point))
                    continue
                if owner not in changed:
                    continue
                old = shape(owners[owner]['geometry'])
                before = point.distance(old.boundary) if old.contains(point) else 0
                if depth > before+EPS:
                    issue(owner, 'BUILDING', 'FOREIGN_FIXED_PBO_INTRUSION_INCREASE:' + str(code), mapping(point))
    all_buildings = list(new_owners.values()) + list(new_other.values())
    for i, a in enumerate(all_buildings):
        for b in all_buildings[i+1:]:
            ga, gb = shape(a['geometry']), shape(b['geometry'])
            if ga.intersection(gb).area > 1e-6 and ga.buffer(-EPS).intersection(gb.buffer(-EPS)).area > 1e-6:
                issue(_code(a), 'BUILDING', 'BUILDING_OVERLAP:' + _code(b), mapping(ga.intersection(gb)))
    buildings = _union(all_buildings)
    all_roads = _union(roads + nonmotor)
    open_ground = _union(open_features)
    base_reviewed = _union(base_layers.get('buildings', []) + base_layers.get('obstacles_static', []) +
        base_layers.get('roads', []) + base_layers.get('nonmotor_roads_reference', []) +
        base_layers.get('routing_surface_candidates', [])).intersection(scope).difference(unknown.difference(buildings))
    partition = unary_union([buildings.intersection(scope), all_roads, open_ground])
    # Current three-class baselines cover the full scope. Legacy positive-only
    # baselines retain their unreviewed gaps unless an actual manual face adds
    # evidence; EXPORT alone is not a ground-admission operation.
    expected = base_reviewed.union(partition)
    partition_error = partition.symmetric_difference(expected)
    numeric_boundary = unary_union([g.boundary for g in (scope, buildings, all_roads) if not g.is_empty]).buffer(EPS)
    if partition_error.area > 1e-5 and partition_error.difference(numeric_boundary).area > 1e-6:
        issue('', 'SURFACE', 'PARTITION_MUST_COVER_COMPLETE_EDITABLE_STUDY_DOMAIN', mapping(partition_error))
    for name, overlap in [('ROAD_BUILDING', all_roads.intersection(buildings)), ('OPEN_BUILDING', open_ground.intersection(buildings)), ('ROAD_OPEN', all_roads.intersection(open_ground))]:
        if overlap.area > 1e-5 and overlap.difference(numeric_boundary).area > 1e-6:
            issue('', 'SURFACE', 'PARTITION_CLASS_OVERLAP:' + name, mapping(overlap))
    public = unary_union([all_roads, open_ground]).difference(buildings).difference(unknown)
    blocks, candidates, line_seen = [], [], set()
    passage_rows = []
    for feature in passages.get('features', []):
        code, props = _code(feature), _props(feature)
        try:
            line = shape(feature['geometry'])
            if not code or code in line_seen or props.get('review_class') != 'PASSAGE' or props.get('action') not in {'ADD', 'BLOCK'}:
                raise ValueError()
            if line.geom_type != 'LineString' or not line.is_valid or not line.is_simple or line.length <= EPS:
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            issue(code, 'PASSAGE', 'UNIQUE_SIMPLE_PASSAGE_LINE_AND_ADD_BLOCK_ACTION_REQUIRED', feature.get('geometry'))
            continue
        line_seen.add(code)
        if not scope.buffer(EPS).covers(line):
            issue(code, 'PASSAGE', 'PASSAGE_OUTSIDE_STUDY_SCOPE', feature['geometry'])
        editable_keys = {'CODE', 'review_class', 'action', 'owner_code', 'group_id', 'note', 'subtype'}
        output = dict(type='Feature', geometry=deepcopy(feature['geometry']),
                      properties={key: deepcopy(value) for key, value in props.items() if key in editable_keys})
        output['properties'].update(candidate_only=props['action'] == 'ADD', is_constructed=False,
            optimality_claimed=False, manual_revision_id=revision_id, **FLAGS)
        (blocks if props['action'] == 'BLOCK' else candidates).append(output)
    proposed_shared_policy = shared_entry_constraints(dict(project_id=project_id,
        routing_policy=dict(allow_shared_boundary_entry=shared_entry_enabled(base_surface, project_id=project_id)),
        layers=dict(buildings=list(new_owners.values()),obstacles_static=list(new_other.values()))))
    shared = []
    for i, (owner, ga) in enumerate(owner_geometries.items()):
        for other_owner, gb in list(owner_geometries.items())[i+1:]:
            line = ga.boundary.intersection(gb.boundary)
            if line.length > EPS:
                shared.append((owner, other_owner, line))
    for candidate in candidates:
        if not public_shared_entry_allowed(shape(candidate['geometry']),proposed_shared_policy):
            issue(_code(candidate), 'PASSAGE', 'SHARED_BOUNDARY_ENTRY_DISABLED', candidate['geometry'])
        code, line, props = _code(candidate), shape(candidate['geometry']), candidate['properties']
        if any(line.intersection(shape(f['geometry']).buffer(-EPS)).length > EPS for f in all_buildings):
            issue(code, 'PASSAGE', 'ADD_PASSES_BUILDING_INTERIOR', candidate['geometry'])
        gates = []
        covered = GeometryCollection()
        for a, b, shared_line in shared:
            if line.intersection(shared_line).length <= EPS:
                continue
            group = props.get('group_id')
            if not group and project_id.lower().startswith('plan'):
                indices = [int(re.search(r'(\d{4})$', code).group(1)) for code in (a, b) if re.search(r'(\d{4})$', code)]
                groups = ['G1' if n <= 17 else 'G2' if n <= 32 else 'G3' for n in indices]
                if len(groups) == 2 and len(set(groups)) == 1:
                    group = groups[0]
            if group not in {'G1', 'G2', 'G3'}:
                issue(code, 'PASSAGE', 'SHARED_BOUNDARY_GROUP_REQUIRED', candidate['geometry'])
                continue
            gates.append(dict(group_id=group, physical_entry_id='MANUAL_GATE:' + group + ':' + '|'.join(sorted([a, b])),
                              owners=sorted([a, b]), exact_shared_boundary=mapping(shared_line), quota_role='EXTERNAL_SHARED_BOUNDARY'))
            covered = covered.union(shared_line)
        if not public.union(covered).buffer(EPS).covers(line) or line.intersection(unknown).length > EPS:
            issue(code, 'PASSAGE', 'ADD_OUTSIDE_ADMITTED_PUBLIC_OR_EXACT_SHARED_BOUNDARY', candidate['geometry'])
        if not _road_check(line, _union(roads)):
            issue(code, 'PASSAGE', 'ADD_FAILS_EXISTING_1M_SHORT_NORMAL_ROAD_RULE', candidate['geometry'])
        if not manual_edge_allowed(line, blocks):
            issue(code, 'PASSAGE', 'ADD_CONFLICTS_WITH_BLOCK', candidate['geometry'])
        props.update(manual_shared_boundary_candidates=gates, requires_graph_attachment=True,
                     requires_final_quota_audit=bool(gates), endpoint_leads_generated=False)
        quota = audit_manual_gate_quota([props], maximum_per_group=maximum_entries)
        if not quota['valid']:
            issue(code, 'PASSAGE', 'ADD_ITSELF_EXCEEDS_GROUP_ENTRY_QUOTA', candidate['geometry'])
        passage_rows.append(dict(CODE=code, action='ADD', candidate_only=True,
                                  physical_entries=gates, graph_validation_required=True))
    if issues:
        return result
    solver = deepcopy(base_surface)
    solver.setdefault('routing_policy', {})['maximum_shared_boundary_entries_per_group'] = maximum_entries
    solver['routing_policy']['allow_shared_boundary_entry']=shared_entry_enabled(base_surface,project_id=project_id)
    solver['layers'].update(buildings=[new_owners[code] for code in owners], obstacles_static=list(new_other.values()),
        roads=roads, nonmotor_roads_reference=nonmotor,
        routing_surface_candidates=[_feature('MANUAL_REVIEWED_PUBLIC', public, geometry_role='RESEARCH_ROUTING_SURFACE',
            ground_reference_status='INTERPRETED_NOT_SURVEYED', review_status='ACCEPTED_RESEARCH', source_refs=deepcopy(source_refs), **FLAGS)])
    solver=apply_shared_entry_policy(solver,project_id=project_id)
    ledger = dict(revision_id=revision_id, changed_building_codes=sorted(code for code in changed if code in owners),
        changed_other_roof_codes=sorted(code for code in changed if code not in owners),
        unchanged_approved_multipolygon_codes=inherited_multi, immutable_fixed_assets_changed=False,
        immutable_indoor_geometry_changed=False, measurement_facts_changed=False,
        base_surface_canonical_sha256=_hash(base_surface), base_admission_canonical_sha256=_hash(base_admission),
        surface_edits_canonical_sha256=_hash(surfaces), passage_edits_canonical_sha256=_hash(passages),
        source_refs=deepcopy(source_refs), passage_validation=passage_rows,
        all_candidates_if_selected_quota=audit_manual_gate_quota([f['properties'] for f in candidates], maximum_per_group=maximum_entries),
        final_selected_gate_quota_must_be_rechecked=True, shared_core_revalidation_required=bool(changed),
        construction_or_optimality_claimed=False)
    ledger['mechanical_upstream_revalidated'] = sorted(set(base_admission.get('blocking_reasons', [])) & MECHANICAL_RECHECK_REASONS)
    replaced = (set(base_admission.get('blocking_reasons', [])) & MANUAL_RESEARCH_GEOMETRY_REASONS
                if accepted_manual_research_geometry else set())
    ledger['manual_research_geometry_acceptance'] = deepcopy(choice)
    ledger['research_geometry_pending_replaced'] = sorted(replaced)
    ledger['survey_or_field_evidence_created'] = False
    ledger['numeric_boundary_partition_sliver_area_m2'] = partition_error.area
    ledger['numeric_boundary_check_m'] = EPS
    ledger['numeric_check_does_not_buffer_or_move_output_geometry'] = True
    old_snapshot = {_code(feature): feature for feature in _snapshot(base_surface)['features']}
    ledger['surface_changes'] = []
    for feature in surfaces['features']:
        code, geometry = _code(feature), shape(feature['geometry'])
        previous = old_snapshot.get(code)
        before = shape(previous['geometry']) if previous else GeometryCollection()
        ledger['surface_changes'].append(dict(CODE=code, review_class=_props(feature)['review_class'],
            before_geometry_sha256=sha256(before.normalize().wkb).hexdigest(),
            after_geometry_sha256=sha256(geometry.normalize().wkb).hexdigest(),
            before_area_m2=before.area, after_area_m2=geometry.area,
            geometry_changed=not before.equals(geometry), note=_props(feature).get('note', '')))
    ledger['partition_areas_m2'] = dict(base_editable_domain=base_reviewed.area, new_editable_domain=partition.area,
        full_scope=scope.area, unreviewed_scope_retained=scope.difference(partition).area,
        buildings=buildings.intersection(scope).area, roads=all_roads.area, open_ground=open_ground.area)
    record = dict(crs=target_crs, routing_policy=deepcopy(solver['routing_policy']), layers=dict(design_scope=deepcopy(base_layers['design_scope']),
        building_ownership_envelopes=deepcopy(solver['layers']['buildings']),
        building_ground_research=deepcopy(solver['layers']['obstacles_static']), roads_ground_research=deepcopy(roads),
        routing_surface_candidates=deepcopy(solver['layers']['routing_surface_candidates']),
        unknown_ground=deepcopy(base_admission.get('unknown_ground', base_layers.get('unknown_ground', [])))))
    if target_crs != CRS or base_surface.get('metric_crs') or base_surface.get('analysis_crs'):
        record.update(metric_crs=target_crs, analysis_crs=target_crs)
    admission = _fresh(record, deepcopy(base_admission.get('fixed_assets', [])), project_id)
    if base_admission.get('status') == 'BLOCKED' or base_surface.get('surface_admission_status') == 'BLOCKED':
        inherited = [reason for reason in base_admission.get('blocking_reasons', [])
                     if reason not in MECHANICAL_RECHECK_REASONS and reason not in replaced]
        if not base_admission.get('blocking_reasons'):
            inherited = ['UNRESOLVED_UPSTREAM_ADMISSION_BLOCK']
        for reason in inherited:
            issue('', 'ADMISSION', 'UPSTREAM_BLOCK_REQUIRES_FORMAL_REVALIDATION:' + str(reason))
    if admission['status'] != 'ADMITTED_RESEARCH' or admission['pending']:
        for entry in admission['pending']:
            issue(entry.get('feature_id', ''), 'ADMISSION', 'FRESH_ADMISSION:' + ','.join(entry.get('reasons', [])))
        for reason in admission['blocking_reasons']:
            issue('', 'ADMISSION', str(reason))
        return result
    if issues:
        return result
    solver['manual_revision'] = dict(revision_id=revision_id, ledger=ledger, passage_edits=deepcopy(passages),
        passage_add_candidates=candidates, passage_blocks=blocks, graph_validation_required=True,
        manual_research_geometry_acceptance=deepcopy(choice))
    solver['surface_admission_status'] = admission['status']
    admission['routing_policy'] = deepcopy(solver['routing_policy'])
    admission['manual_revision'] = deepcopy(solver['manual_revision'])
    admission['design_surfaces'] = deepcopy(solver)
    result.update(status='VALIDATED_REVISION_AWAITING_PREPARE', design_surfaces=solver, admission=admission,
        admission_record=record, ledger=ledger, passage_candidates=candidates, passage_blocks=blocks,
        edits=dict(surfaces=deepcopy(surfaces), passages=deepcopy(passages)))
    return result


def _directory(path, protected):
    output = Path(path).resolve()
    for source in protected:
        source = Path(source).resolve()
        if output == source or output.is_relative_to(source) or source.is_relative_to(output):
            raise ValueError('OUTPUT_MUST_BE_SEPARATE_FROM_PREPARED_OR_REVISION')
    if (output/'design-surfaces.json').exists() or (output/'revision-manifest.json').exists():
        raise ValueError('NEW_REVISION_OUTPUT_DIRECTORY_REQUIRED')
    output.mkdir(parents=True, exist_ok=True)
    return output


def _failed(output, error):
    result = dict(status='INVALID_REVISION', solve_ready=False,
        issues=[dict(CODE='', review_class='', message=str(error))])
    if output is not None:
        _write(output/'revision-proof.json', result)
        result['proof_file'] = str(output/'revision-proof.json')
    return result


def apply_request(request):
    output = None
    try:
        action = request.get('action', 'VALIDATE')
        if action == 'EXPORT':
            baseline = Path(request['input_directory']).resolve()
            validate_frozen_shared_entry_option(request,_read(baseline/'design-surfaces.json'),project_id=request.get('project_id'))
            surface, preview_pin = _editing_source(baseline, request)
            destinations = [Path(request[key]).resolve() for key in ('surface_edits_file', 'passage_edits_file')]
            if any(path.is_relative_to(baseline) for path in destinations):
                raise ValueError('EXPORT_MUST_NOT_WRITE_PREPARED_INPUT')
            for path in destinations:
                path.parent.mkdir(parents=True, exist_ok=True)
            _write(destinations[0], _snapshot(surface))
            _write(destinations[1], surface.get('manual_revision', {}).get('passage_edits', _fc([], _analysis_crs(surface))))
            response = dict(status='EXPORTED', issues=[], surface_edits_file=str(destinations[0]), passage_edits_file=str(destinations[1]))
            if preview_pin:
                response.update(pending_preview_file=preview_pin['path'], pending_preview_sha256=preview_pin['sha256'], preview_is_not_admitted=True)
            return response
        if action == 'APPLY_VALIDATED':
            revision = Path(request['manual_revision_directory']).resolve()
            manifest = _read(revision/'revision-manifest.json')
            baseline = Path(request.get('input_directory', manifest['base_directory'])).resolve()
            output = _directory(request['output_directory'], [revision, baseline])
            required = {'revision-surfaces.json', 'revision-admission.json', 'surface-edits.geojson', 'passage-edits.geojson', 'revision-ledger.json', 'manual-research-geometry-choice.json'}
            if set(manifest['files_sha256']) != required or set(manifest['base_files_sha256']) != {'design-surfaces.json', 'admission.json'}:
                raise ValueError('COMPLETE_REVISION_AND_BASE_PIN_SET_REQUIRED')
            if request.get('project_id', manifest['project_id']) != manifest['project_id']:
                raise ValueError('MANUAL_REVISION_PROJECT_MISMATCH')
            for name, digest in manifest['files_sha256'].items():
                path = (revision/name).resolve()
                if not path.is_relative_to(revision) or _digest(path) != digest:
                    raise ValueError('REVISION_ARTIFACT_HASH_MISMATCH:' + name)
            if _digest(revision/'revision-proof.json') != manifest['proof_sha256']:
                raise ValueError('REVISION_PROOF_HASH_MISMATCH')
            proof = _read(revision/'revision-proof.json')
            payload = {key: value for key, value in manifest.items() if key != 'proof_sha256'}
            if proof.get('manifest_payload_sha256') != _hash(payload) or proof.get('status') != 'VALIDATED_REVISION_AWAITING_PREPARE' or proof.get('revision_id') != manifest['revision_id']:
                raise ValueError('REVISION_MANIFEST_OR_VALIDATED_PROOF_MISMATCH')
            if manifest['validator_module_sha256'] != _digest(__file__):
                raise ValueError('VALIDATOR_VERSION_CHANGED_REVALIDATE_REVISION')
            choice = manifest['manual_research_geometry_acceptance']
            if _read(revision/'manual-research-geometry-choice.json') != choice or proof.get('manual_research_geometry_acceptance') != choice:
                raise ValueError('MANUAL_RESEARCH_CHOICE_PROOF_MISMATCH')
            for key in ('accepted_manual_research_geometry', 'review_note'):
                if key in request and (type(request[key]) is not type(choice[key]) or request[key] != choice[key]):
                    raise ValueError('MANUAL_RESEARCH_CHOICE_CHANGED_REVALIDATE_REVISION')
            for name, digest in manifest['base_files_sha256'].items():
                if _digest(baseline/name) != digest:
                    raise ValueError('BASE_PREPARED_PIN_MISMATCH:' + name)
            validate_frozen_shared_entry_option(request,_read(baseline/'design-surfaces.json'),project_id=manifest['project_id'])
            preview_pin = manifest.get('pending_preview_pin')
            if preview_pin:
                preview_path = baseline/preview_pin['relative_path'] if preview_pin.get('relative_path') else Path(preview_pin['path'])
                _editing_source(baseline, dict(pending_preview_file=str(preview_path), pending_preview_sha256=preview_pin['sha256']))
            edits = dict(surfaces=_read(revision/'surface-edits.geojson'), passages=_read(revision/'passage-edits.geojson'))
            result = build_manual_revision(_read(baseline/'design-surfaces.json'), _read(baseline/'admission.json'), edits,
                project_id=manifest['project_id'], source_refs=manifest['source_refs'],
                metric_crs=request.get('metric_crs'), analysis_crs=request.get('analysis_crs', manifest.get('analysis_crs')), **choice)
            if result['status'] != 'VALIDATED_REVISION_AWAITING_PREPARE' or result['revision_id'] != manifest['revision_id']:
                raise ValueError('REVISION_REVALIDATION_FAILED:' + _json(result['issues']))
            if preview_pin:
                result['ledger']['pending_preview_pin'] = deepcopy(preview_pin)
            reserved = {'design-surfaces.json', 'design-surfaces-review-required.json', 'admission.json', 'record.json', 'prepared-proof.json', 'three-class-admission-record.json'}
            copied = {}
            for path in baseline.iterdir():
                if path.is_file() and path.name not in reserved and not path.name.startswith('three_class_') and path.suffix.lower() in {'.json', '.geojson', '.html', '.csv', '.md'}:
                    if path.resolve().is_relative_to(baseline):
                        shutil.copy2(path, output/path.name)
                        copied[path.name] = _digest(path)
            for name, value in [('design-surfaces.json', result['design_surfaces']), ('admission.json', result['admission']),
                                ('record.json', result['admission_record']), ('manual-revision-ledger.json', result['ledger']),
                                ('manual-passage-candidates.geojson', _fc(result['passage_candidates'], result['design_surfaces']['crs'])),
                                ('manual-blocked-passages.geojson', _fc(result['passage_blocks'], result['design_surfaces']['crs']))]:
                _write(output/name, value)
            proof = dict(status='APPLIED_VALIDATED_REVISION', revision_id=result['revision_id'], solve_ready=False,
                issues=[], manual_revision_directory=str(revision), validated_manifest_sha256=_digest(revision/'revision-manifest.json'),
                base_files_sha256=manifest['base_files_sha256'], copied_auxiliary_evidence=copied,
                fresh_surface_admission=result['admission']['status'], graph_validation_required=True,
                manual_research_geometry_acceptance=deepcopy(choice))
            _write(output/'manual-revision-applied.json', proof)
            return dict(proof, proof_file=str(output/'manual-revision-applied.json'))
        if action != 'VALIDATE':
            raise ValueError('ACTION_MUST_BE_EXPORT_VALIDATE_OR_APPLY_VALIDATED')
        baseline = Path(request['input_directory']).resolve()
        output = _directory(request['output_directory'], [baseline])
        base_surface = _read(baseline/'design-surfaces.json')
        validate_frozen_shared_entry_option(request,base_surface,project_id=request['project_id'])
        _, preview_pin = _editing_source(baseline, request, base_surface)
        surface_path, passage_path = Path(request['surface_edits_file']).resolve(), Path(request['passage_edits_file']).resolve()
        base_files = {name: _digest(baseline/name) for name in ('design-surfaces.json', 'admission.json')}
        edit_documents = dict(surfaces=_read(surface_path), passages=_read(passage_path))
        choice = dict(accepted_manual_research_geometry=request.get('accepted_manual_research_geometry', False),
                      review_note=request.get('review_note', ''))
        choice_path = output/'manual-research-geometry-choice.json'
        choice_path.write_text(_json(choice), encoding='utf8')
        _write(output/'surface-edits.geojson', edit_documents['surfaces'])
        _write(output/'passage-edits.geojson', edit_documents['passages'])
        refs = [dict(path=str(path), provider=provider, sha256=_digest(path)) for path, provider in [
            (baseline/'design-surfaces.json', 'MANUAL_REVISION_BASE'), (baseline/'admission.json', 'MANUAL_REVISION_BASE')]]
        for name, raw, provider in [('surface-edits.geojson', surface_path, 'USER_MANUAL_SURFACE_SNAPSHOT'),
                                    ('passage-edits.geojson', passage_path, 'USER_MANUAL_PASSAGE_SNAPSHOT')]:
            refs.append(dict(path=str(output/name), provider=provider, sha256=_digest(output/name),
                             upstream_path=str(raw), upstream_sha256=_digest(raw)))
        if preview_pin:
            refs.append(dict(path=preview_pin['path'], sha256=preview_pin['sha256'], provider='EXPLICIT_PENDING_PREVIEW_NOT_ADMITTED'))
        if choice['accepted_manual_research_geometry'] is True:
            refs.append(dict(path=str(choice_path), sha256=_digest(choice_path),
                provider='USER_ACCEPTED_MANUAL_RESEARCH_GEOMETRY', evidence_role='USER_CHOICE_NOT_A_SURVEY',
                HUMAN_REVIEWED=False, field_verified=False))
        result = build_manual_revision(base_surface, _read(baseline/'admission.json'),
            edit_documents, project_id=request['project_id'], source_refs=refs,
            metric_crs=request.get('metric_crs'), analysis_crs=request.get('analysis_crs'), **choice)
        proof = {key: result[key] for key in ('status', 'revision_id', 'solve_ready', 'issues')}
        proof['manual_research_geometry_acceptance'] = deepcopy(choice)
        if result['status'] == 'INVALID_REVISION':
            _write(output/'revision-proof.json', proof)
            return dict(proof, proof_file=str(output/'revision-proof.json'))
        if preview_pin:
            result['ledger']['pending_preview_pin'] = deepcopy(preview_pin)
        values = {'revision-surfaces.json': result['design_surfaces'], 'revision-admission.json': result['admission'],
                  'surface-edits.geojson': result['edits']['surfaces'], 'passage-edits.geojson': result['edits']['passages'],
                  'revision-ledger.json': result['ledger']}
        for name, value in values.items():
            _write(output/name, value)
        manifest = dict(schema='cad2gis.manual_surface_revision.v1', revision_id=result['revision_id'], project_id=request['project_id'],
            base_directory=str(baseline), base_files_sha256=base_files, source_refs=refs,
            analysis_crs=result['design_surfaces']['crs'],
            validator_module_sha256=_digest(__file__),
            manual_research_geometry_acceptance=deepcopy(choice),
            files_sha256={name: _digest(output/name) for name in [*values, 'manual-research-geometry-choice.json']})
        if preview_pin:
            manifest['pending_preview_pin'] = deepcopy(preview_pin)
        proof.update(base_files_sha256=base_files, fresh_surface_admission=result['admission']['status'],
                     graph_validation_required=True, manifest_payload_sha256=_hash(manifest))
        _write(output/'revision-proof.json', proof)
        manifest['proof_sha256'] = _digest(output/'revision-proof.json')
        _write(output/'revision-manifest.json', manifest)
        return dict(proof, proof_file=str(output/'revision-proof.json'), manual_revision_directory=str(output))
    except (ValueError, KeyError, OSError, TypeError, ProjError) as error:
        return _failed(output, error)


if __name__ == '__main__':
    result = apply_request(_read(sys.argv[1]))
    print(json.dumps(result, ensure_ascii=True))
    raise SystemExit(2 if result['status'] == 'INVALID_REVISION' else 0)
