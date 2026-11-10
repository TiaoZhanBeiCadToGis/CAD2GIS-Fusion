"""Versioned, provenance-bound ground interpretation, never installed facilities.

Original OSM outlines stay in context. A replacement means a routing hypothesis,
not an edit to the source or a field-confirmed roof/permission statement.
"""
from copy import deepcopy
import re
from typing import Literal
from shapely.geometry import shape
from shapely.ops import unary_union
from .mode_inputs import DesignModeInput, validate_design_input, _check_geometry
from cad2gis.scene.models import fingerprint


class SurfaceDesignInput(DesignModeInput):
    version: Literal['2'] = '2'
    surfaces: list[dict]


def prepare_surface_input(base_input, surfaces):
    base=validate_design_input(base_input)
    if base.version!='1' or base.mode!='FROM_SURVEY':
        raise ValueError('SURFACE_V1_SURVEY_BASE_REQUIRED')
    r=deepcopy(base.to_record());r.pop('input_digest')
    r.update(version='2',surfaces=deepcopy(surfaces))
    r['input_digest']=fingerprint(r)
    return validate_surface_input(r)


def validate_surface_input(value):
    value=SurfaceDesignInput.model_validate(value)
    r=value.to_record(); digest=r.pop('input_digest')
    if fingerprint(r)!=digest:raise ValueError('SURFACE_INPUT_DIGEST')
    base={k:deepcopy(v) for k,v in r.items() if k!='surfaces'}
    base['version']='1';base['input_digest']=fingerprint(base)
    validate_design_input(base)
    if value.mode!='FROM_SURVEY':raise ValueError('SURFACE_SURVEY_MODE_REQUIRED')
    originals={x['id'] for x in value.context if x['role']=='buildings'}
    seen=set(); replaced=set(); areas=0
    fields={'id','kind','geometry','source_digest','evidence','confirmed','replaces_context_ids'}
    for row in value.surfaces:
        human=row.get('evidence')=='HUMAN_REVIEWED_GROUND_HYPOTHESIS'
        axis_fields={'routing_axis'} if 'routing_axis' in row else set()
        if set(row)!=(fields|({'review_digest'} if human else set())|axis_fields):raise ValueError('SURFACE_ALLOWLIST')
        if human and (row['kind'] not in {'ROOF','GROUND_CANDIDATE'} or not isinstance(row['review_digest'],str)
            or re.fullmatch('[a-f0-9]{64}',row['review_digest']) is None):
            raise ValueError('SURFACE_HUMAN_REVIEW_BINDING')
        key=row['id']
        if not isinstance(key,str) or re.fullmatch('[a-zA-Z0-9_-]{1,80}',key) is None or key in seen:
            raise ValueError('SURFACE_ID')
        seen.add(key)
        if row['kind'] not in {'ROOF','REVIEW_AREA','GROUND_CANDIDATE','ROAD_REVIEW_AREA','ROAD_CANDIDATE','UNCERTAIN_AREA'}:raise ValueError('SURFACE_KIND')
        _check_geometry(row['geometry'],kinds={'Polygon','MultiPolygon'})
        if axis_fields:
            if not human or row['kind']!='GROUND_CANDIDATE':raise ValueError('SURFACE_AXIS_REVIEW_BINDING')
            _check_geometry(row['routing_axis'],kinds={'LineString'})
            axis=shape(row['routing_axis'])
            if not axis.is_simple or not shape(row['geometry']).covers(axis):raise ValueError('SURFACE_AXIS_OUTSIDE_GROUND')
        if (row['evidence'] not in {'PUBLIC_IMAGERY_INTERPRETATION','PUBLIC_OPEN_DATA','HUMAN_REVIEWED_GROUND_HYPOTHESIS'} or
            row['confirmed'] is not False or not isinstance(row['source_digest'],str) or
            re.fullmatch('[a-f0-9]{64}',row['source_digest']) is None):
            raise ValueError('SURFACE_UNCONFIRMED_PROVENANCE')
        ids=row['replaces_context_ids']
        if (not isinstance(ids,list) or any(not isinstance(x,str) for x in ids) or
            len(set(ids))!=len(ids) or not set(ids)<=originals or replaced&set(ids) or
            (row['kind'] not in {'ROOF','UNCERTAIN_AREA'} and ids)):
            raise ValueError('SURFACE_REPLACEMENT_BINDING')
        replaced.update(ids);areas+=row['kind']=='REVIEW_AREA'
    if not areas:raise ValueError('SURFACE_REVIEW_AREA_REQUIRED')
    area=unary_union([shape(r['geometry']) for r in value.surfaces if r['kind']=='REVIEW_AREA'])
    ground=unary_union([shape(r['geometry']) for r in value.surfaces if r['kind']=='GROUND_CANDIDATE'])
    road_review=unary_union([shape(r['geometry']) for r in value.surfaces if r['kind']=='ROAD_REVIEW_AREA'])
    road_shapes=unary_union([shape(r['geometry']) for r in value.surfaces if r['kind']=='ROAD_CANDIDATE'])
    if road_review.is_empty!=road_shapes.is_empty or (not road_shapes.is_empty and not road_review.covers(road_shapes)):
        raise ValueError('SURFACE_ROAD_INTERPRETATION_BINDING')
    original={r['id']:shape(r['geometry']) for r in value.context if r['role']=='buildings' and r['geometry']}
    for row in value.surfaces:
        if row['kind']=='REVIEW_AREA':continue
        geometry=shape(row['geometry'])
        if not area.covers(geometry):raise ValueError('SURFACE_REPLACEMENT_OUTSIDE_REVIEW_AREA')
        for key in row['replaces_context_ids']:
            envelope=original[key].intersection(area)
            if envelope.intersection(geometry).area<=0:raise ValueError('SURFACE_REPLACEMENT_DISPLACED')
            # Removing a coarse envelope is allowed only where independent
            # source interpretation explicitly supplies candidate open ground.
            # Missing fine geometry never implies a right to traverse it.
            bounds=envelope.bounds;eps=max(bounds[2]-bounds[0],bounds[3]-bounds[1],1e-12)*1e-8
            if not envelope.difference(geometry).difference(ground).buffer(-eps).is_empty:
                raise ValueError('SURFACE_REPLACEMENT_UNEXPLAINED_RESIDUAL')
    return value
