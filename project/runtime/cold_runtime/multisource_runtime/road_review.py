"""OSM existence/location review with image-bounded, non-surveyed road areas.

OSM lines are never buffered into a width. Legacy image carriageways survive
model negatives. Generic access corridors remain explicitly named caution
guards, while only a hash-checked paired-image review can add carriageway area.
"""
from copy import deepcopy
from pathlib import Path
import importlib.util
import json

from shapely.geometry import GeometryCollection, mapping, shape
from shapely.ops import unary_union

MOTOR_HIGHWAYS = {'residential', 'service', 'unclassified', 'primary', 'secondary',
                  'tertiary', 'primary_link', 'secondary_link', 'tertiary_link',
                  'living_street', 'trunk', 'trunk_link', 'motorway', 'motorway_link'}


def _areas(geometry):
    if geometry.geom_type in {'Polygon', 'MultiPolygon'}:
        return geometry
    return unary_union([_areas(g) for g in getattr(geometry, 'geoms', ()) if g.area > 0])


def _tags(feature):
    attrs = deepcopy(feature.get('properties', {}))
    for key in ('tags_json', 'osm_tags'):
        value = attrs.get(key)
        if value:
            attrs.update(json.loads(value) if isinstance(value, str) else value)
    return attrs


def _osm_id(feature):
    attrs = _tags(feature)
    return str(attrs.get('osm_id', attrs.get('id', attrs.get('CODE', feature.get('id', '')))))


def _feature(code, geometry, refs, **properties):
    return dict(type='Feature', geometry=mapping(geometry), properties=dict(
        CODE=code, source_refs=deepcopy(refs), geometry_role='ROAD_AREA',
        review_status='ACCEPTED_RESEARCH', ground_reference_status='INTERPRETED_NOT_SURVEYED',
        requires_review=True, HUMAN_REVIEWED=False, human_reviewed=False, field_verified=False,
        ground_wall_verified=False, height_m=None, width_surveyed=False,
        centerline_buffer_used=False, access_permission_confirmed=False,
        construction_permission_confirmed=False, **properties))


def classify_legacy_roads(latest):
    if 'carriageways' in latest:
        return 'EXPLICIT_IMAGE_CARRIAGEWAY'
    features = latest.get('layers', {}).get('roads', [])
    classes = {_tags(f).get('surface_class', _tags(f).get('class_name')) for f in features}
    if classes and classes <= {'VEHICLE_CARRIAGEWAY_IMAGE_INTERPRETATION', 'VEHICLE_CARRIAGEWAY', 'CARRIAGEWAY'}:
        return 'EXPLICIT_IMAGE_CARRIAGEWAY'
    return 'ACCESS_CORRIDOR_NOT_CARRIAGEWAY'


def _checked_evidence(patch, geometry, cache):
    path = Path(__file__).with_name('research_ground_review.py')
    spec = importlib.util.spec_from_file_location('road_image_boundary_evidence', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.evidence_for(patch, geometry, cache)


def review_road_areas(*, legacy_geometry, legacy_classification, primary_candidates,
                      osm_roads, scope, exclusions, refs, review=None):
    """Return actual road/caution features, separate access references and ledger.

    Inputs are metric, unchanged Shapely/GeoJSON objects. Explicit additions
    require two hashed image sources and a named motor OSM reference. A median
    relation is allowed through a separately image-reviewed region, never by
    treating an OSM centerline buffer as measured carriageway width.
    """
    legacy = _areas(legacy_geometry.intersection(scope).difference(exclusions))
    osm = {_osm_id(f): f for f in osm_roads}
    motor = {code: f for code, f in osm.items() if _tags(f).get('highway') in MOTOR_HIGHWAYS}
    output, access, patch_rows, cache = [], [], [], {}
    explicit_legacy = legacy_classification == 'EXPLICIT_IMAGE_CARRIAGEWAY'
    if not legacy.is_empty:
        output.append(_feature('SUPPORTED_INTERPRETED_CARRIAGEWAY' if explicit_legacy else 'LEGACY_CAUTION_ROAD_ENVELOPE', legacy, refs,
            road_surface_class='LEGACY_IMAGE_CARRIAGEWAY_NOT_SURVEYED' if explicit_legacy else 'CAUTION_ROAD_ENVELOPE_NOT_MEASURED',
            carriageway_confirmed=False, legacy_interpretation_is_carriageway=explicit_legacy,
            geometry_basis='EXPLICIT_LEGACY_IMAGE_CURB' if explicit_legacy else 'LEGACY_ACCESS_CORRIDOR_CAUTION_GUARD',
            model_negative_does_not_erase_legacy=True))
        if not explicit_legacy:
            access.append(_feature('LEGACY_NON_CARRIAGEWAY_ACCESS_REFERENCE', legacy, refs,
                road_surface_class='ACCESS_CORRIDOR_REFERENCE_NOT_CARRIAGEWAY',
                geometry_basis='LEGACY_STREET_ACCESS_CORRIDOR', carriageway_confirmed=False))
    candidate_rows = []
    matched_primary = []
    for i, candidate in enumerate(primary_candidates):
        geometry = _areas(shape(candidate['geometry']).intersection(scope).difference(exclusions))
        ids = sorted(code for code, f in motor.items() if geometry.intersects(shape(f['geometry'])))
        candidate_rows.append(dict(candidate_id=candidate.get('properties', {}).get('CODE', str(i)),
                                   matched_motor_osm_ids=ids, candidate_area_m2=geometry.area,
                                   outside_legacy_area_m2=geometry.difference(legacy).area,
                                   automatic_carriageway_adoption=False,
                                   status='IMAGE_CANDIDATE_OSM_LOCATED_REQUIRES_BOUNDARY_REVIEW' if ids else 'NO_MOTOR_OSM_ASSOCIATION'))
        if ids and not geometry.is_empty:
            matched_primary.append((geometry, candidate, ids))
    if review and review.get('patches') and review.get('accepted_research_assumptions') is not True:
        raise ValueError('EXPLICIT_RESEARCH_ROAD_REVIEW_AUTHORIZATION_REQUIRED')
    median_regions = []
    for patch in (review or {}).get('patches', []):
        if patch.get('operation') != 'ADD_CARRIAGEWAY':
            raise ValueError('SUPPORTED_ROAD_REVIEW_OPERATION_REQUIRED')
        if patch.get('centerline_buffer_used') is not False or patch.get('width_surveyed') is not False:
            raise ValueError('EXPLICIT_IMAGE_BOUNDARY_NOT_CENTERLINE_BUFFER_REQUIRED')
        if not patch.get('id') or not patch.get('rationale') or not patch.get('uncertainties'):
            raise ValueError('NAMED_ROAD_REVIEW_WITH_UNCERTAINTY_REQUIRED')
        requested = shape(patch['geometry'])
        if requested.is_empty or not requested.is_valid or requested.geom_type not in {'Polygon', 'MultiPolygon'}:
            raise ValueError('VALID_REVIEWED_ROAD_POLYGON_REQUIRED')
        ids = [str(code) for code in patch.get('osm_reference_ids', [])]
        if not ids or any(code not in motor for code in ids):
            raise ValueError('MOTOR_OSM_REFERENCE_REQUIRED')
        axis = unary_union([shape(motor[code]['geometry']) for code in ids])
        evidence_geometry = requested
        if not requested.intersects(axis):
            if patch.get('osm_relationship') != 'AXIS_IN_MEDIAN_BETWEEN_VISIBLE_CARRIAGEWAYS' or not patch.get('reference_review_region'):
                raise ValueError('REVIEWED_ROAD_OSM_LOCATION_RELATION_REQUIRED')
            evidence_geometry = shape(patch['reference_review_region'])
            if not evidence_geometry.is_valid or not evidence_geometry.covers(requested) or not evidence_geometry.intersects(axis):
                raise ValueError('MEDIAN_REVIEW_REGION_MUST_COVER_ROAD_AND_OSM_AXIS')
            median_regions.append((ids, evidence_geometry))
        evidence = _checked_evidence(patch, evidence_geometry, cache)
        accepted = _areas(requested.intersection(scope).difference(exclusions))
        row = dict(id=patch['id'], operation=patch['operation'], osm_reference_ids=ids,
                   requested_area_m2=requested.area, accepted_area_m2=accepted.area,
                   clipped_exclusion_or_scope_area_m2=requested.area-accepted.area,
                   centerline_buffer_used=False, width_surveyed=False,
                   rationale=patch['rationale'], uncertainties=deepcopy(patch['uncertainties']),
                   evidence=evidence, status='ACCEPTED_RESEARCH' if not accepted.is_empty else 'NO_AREA_AFTER_HARD_EXCLUSIONS')
        patch_rows.append(row)
        if accepted.is_empty:
            continue
        evidence_refs = []
        for item in evidence:
            evidence_refs.extend([dict(path=item['crop_path'], sha256=item['crop_sha256'], provider='PAIRED_ROAD_REVIEW_CROP'),
                                  dict(path=item['crop_index_path'], sha256=item['crop_index_sha256'], provider='ROAD_REVIEW_GEOGRAPHIC_INDEX')])
            evidence_refs.extend(dict(path=source['raster_path'], sha256=source['raster_sha256'], provider=provider,
                                      role='ROAD_IMAGE_BOUNDARY_EVIDENCE') for provider, source in item['sources'].items())
        output.append(_feature(patch['id'], accepted, refs+evidence_refs,
            road_surface_class='PROVISIONAL_IMAGE_CARRIAGEWAY_NOT_SURVEYED', carriageway_confirmed=False,
            geometry_basis='EXPLICIT_OSM_PAIRED_IMAGE_REVIEW_POLYGON',
            osm_reference_ids=ids, road_review_evidence=evidence,
            rationale=patch['rationale'], uncertainties=deepcopy(patch['uncertainties'])))
    # Without any bounded legacy guard, a located image mask can supply only an
    # explicitly named caution envelope. It is never labelled a measured road.
    if not output:
        for i, (geometry, candidate, ids) in enumerate(matched_primary):
            output.append(_feature(f'OSM_IMAGE_CAUTION:{i}', geometry,
                refs+candidate.get('properties', {}).get('source_refs', []),
                road_surface_class='CAUTION_ROAD_ENVELOPE_NOT_MEASURED', carriageway_confirmed=False,
                geometry_basis='OSM_LOCATED_PRIMARY_IMAGE_MASK_CAUTION_ONLY', osm_reference_ids=ids))
    final = unary_union([shape(f['geometry']) for f in output])
    osm_rows, pending = [], []
    for code, f in osm.items():
        line = shape(f['geometry']).intersection(scope)
        if line.is_empty:
            continue
        is_motor = code in motor
        justified = final
        for ids, region in median_regions:
            if code in ids:
                justified = justified.union(region)
        missing = line.difference(justified.buffer(.002)).length
        if is_motor and missing > .01:
            pending.append(code)
        osm_rows.append(dict(osm_id=code, highway=_tags(f).get('highway'),
                             existence_location_fact=True, is_motor_reference=is_motor,
                             axis_length_in_scope_m=line.length,
                             outside_current_guard_or_reviewed_median_m=missing,
                             status='ROAD_EXISTS_BOUNDARY_REVIEW_PENDING' if is_motor and missing>.01 else
                                    'RESEARCH_ROAD_GUARD_PRESENT' if is_motor else 'NON_MOTOR_REFERENCE_NOT_CARRIAGEWAY'))
    in_scope_motor = any(row['is_motor_reference'] for row in osm_rows)
    report = dict(schema='cad2gis.osm_imagery_road_review.v1',
                  status='CONSERVATIVE_RESEARCH_ROAD_REVIEW', requires_review=True,
                  HUMAN_REVIEWED=False, field_verified=False, width_surveyed=False,
                  osm_presence_location_used=True, osm_is_not_width_or_curb_measurement=True,
                  centerline_buffer_used=False, legacy_classification=legacy_classification,
                  model_negative_does_not_erase_legacy=True,
                  routing_guard_retained=not legacy.is_empty, routing_guard_ready=not final.is_empty or not in_scope_motor,
                  no_bounded_road_geometry_evidence=bool(in_scope_motor and final.is_empty),
                  legacy_guard_area_m2=legacy.area, reviewed_or_caution_guard_area_m2=final.area,
                  new_reviewed_road_area_m2=final.difference(legacy).area,
                  pending_osm_road_ids=sorted(pending), osm_location_reviews=osm_rows,
                  primary_candidate_reviews=candidate_rows, reviewed_patches=patch_rows)
    return dict(roads=output, non_carriageway_access_corridors=access, report=report)
