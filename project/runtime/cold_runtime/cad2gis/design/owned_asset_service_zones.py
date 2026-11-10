"""Cartographic service outlines from complete explicitly owned design assets.

These polygons are neither routing surfaces nor administrative land assignments.
Shared physical support can occur in several outlines without assigning demand
twice. Frozen buildings and full lines, rather than proximity samples, define
the envelope; unrelated project land is intentionally left unassigned.
"""
from collections import Counter,defaultdict
from copy import deepcopy
import hashlib
import json
import math

from pyproj import CRS,Transformer
from shapely import make_valid
from shapely.affinity import translate
from shapely.geometry import Polygon,mapping,shape
from shapely.ops import transform,unary_union

from .design_metric_context import metric_crs as current_metric_crs
from .eight_layer_output import load_schema
from .generic_service_zones import _facts,_index,_boundary,_source_zones,_area_parts

POLICY='OWNED_ASSET_FOOTPRINT'
MARGIN_BASIS='DECLARED_METRIC_CARTOGRAPHIC_ASSET_OUTER_ENVELOPE_NOT_ROUTING_OR_CONSTRUCTION_BOUNDARY'
IDENTITY_M=1e-7


def _fail(code,detail=''):
    raise ValueError('OWNED_ZONE_'+code+(':'+str(detail)if detail else''))


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf8')).hexdigest()


def _metric(value):
    crs=CRS.from_user_input(value)
    if not crs.is_projected or len(crs.axis_info)<2 or any(abs(axis.unit_conversion_factor-1)>1e-12 for axis in crs.axis_info[:2]):
        _fail('PROJECTED_METRES_REQUIRED')
    return crs.to_string()


def _geometry(row,project,kinds,detail):
    try:
        geometry=shape(row['geometry'])
        if geometry.geom_type not in kinds or geometry.is_empty or not geometry.is_valid or not all(math.isfinite(v)for v in geometry.bounds):
            _fail('ASSET_GEOMETRY',detail)
        result=transform(project,geometry)
        if result.is_empty or not result.is_valid or not all(math.isfinite(v)for v in result.bounds):_fail('ASSET_GEOMETRY',detail)
        return result
    except (KeyError,TypeError,AttributeError):_fail('ASSET_GEOMETRY',detail)


def _same_geometry(a,b):
    return a.equals(b)or(a.hausdorff_distance(b)<=IDENTITY_M and a.symmetric_difference(b).area<=max(1e-8,b.length*IDENTITY_M))


def _covers_with_identity(area,geometry):
    if area.covers(geometry):return True
    # A local frame avoids GEOS tiny-buffer loss of distant islands at UTM
    # coordinates. This 0.1 micrometre limit is CRS identity, never a route gate.
    origin=area.representative_point();offset=dict(xoff=-origin.x,yoff=-origin.y)
    return translate(area,**offset).buffer(IDENTITY_M).covers(translate(geometry,**offset))


def _planned_geometry(geometry,metric_crs,source_crs):
    """Canonicalize only a newly generated display polygon after CRS writing."""
    unproject=Transformer.from_crs(metric_crs,source_crs,always_xy=True).transform
    project=Transformer.from_crs(source_crs,metric_crs,always_xy=True).transform
    source=transform(unproject,geometry);source_repaired=not source.is_valid
    if source_repaired:source=unary_union(_area_parts(make_valid(source)))
    checked=transform(project,source);metric_repaired=not checked.is_valid
    if metric_repaired:checked=unary_union(_area_parts(make_valid(checked)))
    if any(g.is_empty or not g.is_valid or g.geom_type not in {'Polygon','MultiPolygon'}for g in (source,checked)):
        _fail('INVALID_PLANNED_GEOMETRY')
    if not _same_geometry(checked,geometry):_fail('PLANNED_NORMALIZATION_IDENTITY')
    return source,checked,dict(source_crs_normalized=source_repaired,metric_check_normalized=metric_repaired,
        rule='MAKE_VALID_PLANNED_DISPLAY_AREAS_ONLY_AFTER_CRS_ROUNDTRIP',all_area_parts_retained=True,
        zero_area_fragments_used_as_region=False,source_assets_modified=False,routing_assets_modified=False,
        identity_limit_m=IDENTITY_M)


def _freeze(package,buildings_rows,*,surface_crs,boundary_geometry,boundary_crs,source_refs,margin_m,metric_crs,input_buildings,fixed_source_identity):
    if type(margin_m)not in (int,float)or not math.isfinite(margin_m)or margin_m<=0:_fail('MARGIN_POSITIVE')
    if not source_refs or not surface_crs or not boundary_crs:_fail('FROZEN_INPUT_REQUIRED')
    if not isinstance(buildings_rows,list)or not isinstance(input_buildings,dict)or not input_buildings:_fail('BUILDING_COVERAGE')
    return dict(buildings_rows=deepcopy(buildings_rows),surface_crs=CRS.from_user_input(surface_crs).to_string(),
        boundary_geometry=mapping(_boundary(boundary_geometry)),boundary_crs=CRS.from_user_input(boundary_crs).to_string(),
        source_refs=list(deepcopy(source_refs)),margin_m=margin_m,metric_crs=_metric(metric_crs),
        input_buildings=deepcopy(input_buildings),fixed_source_identity=deepcopy(fixed_source_identity or {}),
        source_znro=deepcopy(package['design_scope']['source_znro']))


def _derive(package,frozen):
    schema=load_schema();pms,premises,boxes,ownership=_facts(package)
    _source_zones(package,schema,rebuilding=True)
    if package['design_scope']['source_znro']!=frozen['source_znro']:_fail('SOURCE_ZNRO_CHANGED')
    metric=frozen['metric_crs'];tf=lambda source:Transformer.from_crs(source,metric,always_xy=True).transform
    project=tf(package['crs']);surface_project=tf(frozen['surface_crs'])
    parent=transform(tf(frozen['boundary_crs']),_boundary(frozen['boundary_geometry']))
    scope=package['design_scope']
    if scope.get('boundary_geometry')is not None:
        declared=transform(tf(scope.get('boundary_crs',package['crs'])),_boundary(scope['boundary_geometry']))
        if not _same_geometry(parent,declared):_fail('EXPLICIT_BOUNDARY_CHANGED')
    indexes={layer:_index(package,layer)for layer in ('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE')}
    context=package.get('source_upstream_context')or{}
    if context.get('excluded_from_design_estimate')is True:
        for layer,codes in context.get('excluded_design_codes',{}).items():
            if layer in indexes and set(codes)&set(indexes[layer]):_fail('CONTEXT_ASSET_IN_BUSINESS',layer)
    models=frozen['input_buildings'];aliases=package.get('source_imb_code_aliases',{}).get('source_to_design',{})
    if not isinstance(aliases,dict)or set(aliases)-set(models)or len(set(aliases.values()))!=len(aliases):_fail('SOURCE_IMB_BINDING')
    delivered={source:aliases.get(source,source)for source in models}
    if set(delivered.values())!=set(premises)or len(set(delivered.values()))!=len(models):_fail('BUILDING_COVERAGE')
    expected_pbos={};building_rows={}
    for row in frozen['buildings_rows']:
        props=row.get('properties',row);source=props.get('source_imb',props.get('CODE'))
        if source not in models or source in building_rows:_fail('BUILDING_COVERAGE',source)
        building_rows[source]=row
    if set(building_rows)!=set(models):_fail('BUILDING_COVERAGE')
    for source,model in models.items():
        code=delivered[source];pm=ownership[code]
        if model.get('pm_code')!=pm:_fail('FROZEN_OWNERSHIP_CHANGED',source)
        if type(model.get('units'))is not int or model['units']!=premises[code]['properties']['NB_LOC_TOT']:_fail('DEMAND_CONSERVATION',source)
        source_pbos=model.get('source_pbo_codes')
        if not isinstance(source_pbos,list)or not source_pbos:_fail('SOURCE_PBO_BINDING',source)
        for pbo in source_pbos:
            if pbo in expected_pbos:_fail('SOURCE_PBO_BINDING',pbo)
            expected_pbos[pbo]=(code,pm)
    explicit_identity=frozen['fixed_source_identity'].get('pbo_source_to_delivery',{})
    inverse_identity={value:key for key,value in explicit_identity.items()}
    if len(inverse_identity)!=len(explicit_identity):_fail('SOURCE_PBO_BINDING')
    seen_pbos=set()
    for rel in package['relationships']['premise_pbo']:
        pbo=rel['pbo_code'];source=rel.get('source_pbo_code',inverse_identity.get(pbo,pbo))
        if source not in expected_pbos or source in seen_pbos or expected_pbos[source]!=(rel['premise_code'],ownership[rel['premise_code']]):
            _fail('SOURCE_PBO_BINDING',pbo)
        if source in explicit_identity and explicit_identity[source]!=pbo:_fail('SOURCE_PBO_BINDING',pbo)
        seen_pbos.add(source)
    if seen_pbos!=set(expected_pbos):_fail('SOURCE_PBO_BINDING')
    if {rel['pbo_code']for rel in package['relationships']['premise_pbo']}!={code for code,row in boxes.items()if row['properties'].get('TYPE')=='PBO'}:
        _fail('SOURCE_PBO_BINDING')
    assets=[];owners={layer:defaultdict(set)for layer in indexes};excluded=[]
    def add(layer,code,geometry,pm_codes,role):
        if not pm_codes or not set(pm_codes)<=set(pms):_fail('ASSET_OWNER_REQUIRED',layer+':'+code)
        if not _covers_with_identity(parent,geometry):_fail('ASSET_OUTSIDE_BOUNDARY',layer+':'+code)
        assets.append(dict(layer=layer,code=code,pm_codes=sorted(pm_codes),geometry=geometry,role=role))
    for source,row in building_rows.items():
        pm=ownership[delivered[source]]
        add('BUILDING',source,_geometry(row,surface_project,{'Polygon','MultiPolygon'},source),{pm},'FULL_FROZEN_BUILDING')
    for code,row in premises.items():
        owners['IMB'][code].add(ownership[code])
        add('IMB',code,_geometry(row,project,{'Point'},code),{ownership[code]},'FORMALLY_OWNED_PREMISE')
    for code,row in indexes['SITE'].items():
        if code not in pms:excluded.append(dict(layer='SITE',code=code,reason='NOT_A_DISTRIBUTION_PM'));continue
        owners['SITE'][code].add(code)
        add('SITE',code,_geometry(row,project,{'Point'},code),{code},'DISTRIBUTION_PM')
    for code,row in boxes.items():
        if row['properties'].get('TYPE_STRUCTURE')=='TRANSPORT':continue
        pm=row['properties'].get('REF_PM')
        if pm is not None:
            if pm not in pms:_fail('BOX_OWNER_REFERENCE',code)
            owners['BOITE'][code].add(pm)
    path_map=package.get('association_expectations',{}).get('cable_paths',{})
    links=package.get('relationships',{}).get('cable_infrastructure',[])
    transport_infra=set();transport_supports=set()
    for code,row in indexes['CABLE'].items():
        p=row['properties'];transport=p.get('TYPE_CABLE')=='TRANSPORT'
        linked=[link['infrastructure_code']for link in sorted((r for r in links if r.get('cable_code')==code),key=lambda r:r.get('order',0))]
        declared=path_map.get(code)
        carriers=declared if declared is not None else linked
        if transport:
            transport_infra.update(carriers or []);excluded.append(dict(layer='CABLE',code=code,reason='UPSTREAM_TRANSPORT'));continue
        pm=p.get('REF_PM')
        if pm not in pms:_fail('CABLE_OWNER_REFERENCE',code)
        if not carriers:_fail('CARRIER_PATH_REQUIRED',code)
        if not isinstance(carriers,list)or len(set(carriers))!=len(carriers)or any(c not in indexes['INFRASTRUCTURE']for c in carriers):_fail('CARRIER_REFERENCE',code)
        if declared is not None and linked and declared!=linked:_fail('CARRIER_RELATIONSHIP_CONFLICT',code)
        if p.get('CODE_INFRA')is not None and p['CODE_INFRA']not in carriers:_fail('CARRIER_RELATIONSHIP_CONFLICT',code)
        owners['CABLE'][code].add(pm)
        for carrier in carriers:owners['INFRASTRUCTURE'][carrier].add(pm)
        for field in ('ORIGINE','EXTREMITE'):
            endpoint=p.get(field)
            if endpoint in boxes:
                if boxes[endpoint]['properties'].get('TYPE_STRUCTURE')=='TRANSPORT':_fail('TRANSPORT_ASSET_USED_BY_DOWNSTREAM',endpoint)
                owners['BOITE'][endpoint].add(pm)
            elif endpoint in premises:
                if ownership[endpoint]!=pm:_fail('CABLE_ENDPOINT_OWNERSHIP',code)
            elif endpoint in pms:
                if endpoint!=pm:_fail('CABLE_ENDPOINT_OWNERSHIP',code)
            else:_fail('CABLE_ENDPOINT_REFERENCE',code)
        add('CABLE',code,_geometry(row,project,{'LineString'},code),{pm},'WHOLE_OPTICAL_ROUTE')
    for link in links:
        if link.get('cable_code')not in indexes['CABLE']:_fail('CARRIER_REFERENCE',link.get('cable_code'))
    for code,row in indexes['INFRASTRUCTURE'].items():
        p=row['properties'];pm_codes=owners['INFRASTRUCTURE'][code]
        if not pm_codes:
            if code not in transport_infra:_fail('INFRASTRUCTURE_OWNER_REQUIRED',code)
            excluded.append(dict(layer='INFRASTRUCTURE',code=code,reason='UPSTREAM_TRANSPORT'))
        else:add('INFRASTRUCTURE',code,_geometry(row,project,{'LineString'},code),pm_codes,'WHOLE_EXPLICIT_CARRIER')
        for field in ('ORIGINE','EXTREMITE'):
            endpoint=p.get(field)
            if not pm_codes:
                if endpoint in indexes['PTECH']:transport_supports.add(endpoint)
                continue
            if endpoint in indexes['PTECH']:owners['PTECH'][endpoint].update(pm_codes)
            elif endpoint in premises:
                if not pm_codes<={ownership[endpoint]}:_fail('CARRIER_ENDPOINT_OWNERSHIP',code)
            elif endpoint in pms:
                if not pm_codes<={endpoint}:_fail('CARRIER_ENDPOINT_OWNERSHIP',code)
            elif endpoint in boxes:
                if boxes[endpoint]['properties'].get('TYPE_STRUCTURE')=='TRANSPORT':_fail('TRANSPORT_ASSET_USED_BY_DOWNSTREAM',endpoint)
                owners['BOITE'][endpoint].update(pm_codes)
            else:_fail('SUPPORT_REFERENCE',code+':'+str(endpoint))
    for code,row in boxes.items():
        p=row['properties'];pm_codes=owners['BOITE'][code]
        if p.get('TYPE_STRUCTURE')=='TRANSPORT':
            support=p.get('CODE_PTC')
            if support in indexes['PTECH']:transport_supports.add(support)
            excluded.append(dict(layer='BOITE',code=code,reason='UPSTREAM_TRANSPORT'));continue
        if not pm_codes:_fail('BOX_OWNER_REQUIRED',code)
        if p.get('TYPE')=='PBO'and pm_codes!={ownership[next(r['premise_code']for r in package['relationships']['premise_pbo']if r['pbo_code']==code)]}:
            _fail('SOURCE_PBO_BINDING',code)
        support=p.get('CODE_PTC')
        if support not in indexes['PTECH']:_fail('SUPPORT_REFERENCE',code)
        owners['PTECH'][support].update(pm_codes)
        add('BOITE',code,_geometry(row,project,{'Point'},code),pm_codes,'OWNED_OPTICAL_BOX')
    for code,row in indexes['PTECH'].items():
        pm_codes=owners['PTECH'][code]
        if not pm_codes:
            if code not in transport_supports:_fail('SUPPORT_OWNER_REQUIRED',code)
            excluded.append(dict(layer='PTECH',code=code,reason='UPSTREAM_TRANSPORT'));continue
        add('PTECH',code,_geometry(row,project,{'Point'},code),pm_codes,'EXPLICIT_PHYSICAL_SUPPORT')
    parts=defaultdict(list);margin=frozen['margin_m']
    origin=parent.centroid;local_offset=dict(xoff=-origin.x,yoff=-origin.y)
    world_offset=dict(xoff=origin.x,yoff=origin.y);local_parent=translate(parent,**local_offset)
    for asset in assets:
        geometry=translate(asset['geometry'],**local_offset)
        envelope=geometry.buffer(margin)
        if asset['layer']=='BUILDING':
            polygons=[geometry]if geometry.geom_type=='Polygon'else list(geometry.geoms)
            holes=unary_union([Polygon(ring)for polygon in polygons for ring in polygon.interiors])
            # Display margin expands outer edges; source courtyard holes do not
            # shrink. An actual separate source part inside a hole stays owned.
            if not holes.is_empty:envelope=envelope.difference(holes.difference(geometry))
        if not local_parent.covers(envelope):envelope=unary_union(_area_parts(envelope.intersection(local_parent)))
        for pm in asset['pm_codes']:parts[pm].append(envelope)
        asset['envelope']=translate(envelope,**world_offset)
    zones={};foreign_clipped={}
    for pm in sorted(pms):
        geometry=unary_union(parts[pm])
        foreign=unary_union([translate(a['geometry'],**local_offset)for a in assets if a['layer']=='BUILDING'and pm not in a['pm_codes']])
        if geometry.intersection(foreign).area:
            clipped=unary_union(_area_parts(geometry.difference(foreign)))
            foreign_clipped[pm]=max(0.,geometry.area-clipped.area);geometry=clipped
        else:foreign_clipped[pm]=0.
        zones[pm]=translate(geometry,**world_offset)
    if any(g.geom_type not in {'Polygon','MultiPolygon'}or g.is_empty or not g.is_valid for g in zones.values()):_fail('INVALID_GEOMETRY')
    for asset in assets:
        for pm in asset['pm_codes']:
            if not _covers_with_identity(zones[pm],asset['geometry']):
                _fail('ASSET_COVERAGE',asset['code'])
    shared=[{key:deepcopy(a[key])for key in ('layer','code','pm_codes')}for a in assets if len(a['pm_codes'])>1]
    overlaps=[]
    for i,pm in enumerate(sorted(zones)):
        for other in sorted(zones)[i+1:]:
            overlap=unary_union(_area_parts(zones[pm].intersection(zones[other])))
            shared_envelope=unary_union([a['envelope']for a in assets if {pm,other}<=set(a['pm_codes'])])
            building_a=unary_union([a['geometry']for a in assets if a['layer']=='BUILDING'and pm in a['pm_codes']])
            building_b=unary_union([a['geometry']for a in assets if a['layer']=='BUILDING'and other in a['pm_codes']])
            if building_a.intersection(building_b).area>1e-8:_fail('BUILDING_OWNERSHIP_OVERLAP',pm+':'+other)
            shared_area=overlap.intersection(shared_envelope).area if not overlap.is_empty and not shared_envelope.is_empty else 0.
            overlaps.append(dict(pm_codes=[pm,other],total_overlap_area_m2=overlap.area,
                shared_asset_overlap_area_m2=shared_area,cartographic_margin_overlap_area_m2=max(0.,overlap.area-shared_area)))
    counts=Counter()
    for code,pm in ownership.items():counts[pm]+=premises[code]['properties']['NB_LOC_TOT']
    outline_union=unary_union(list(zones.values()))
    details=dict(policy=POLICY,basis=POLICY,status='PASS',metric_crs=metric,ownership=ownership,
        assigned_units=dict(sorted(counts.items())),owned_assets=[{key:deepcopy(a[key])for key in ('layer','code','pm_codes','role')}for a in assets],
        shared_assets=shared,overlaps=overlaps,excluded_assets=excluded,margin_m=margin,margin_basis=MARGIN_BASIS,
        boundary_basis='EXPLICIT_RESEARCH_SCOPE_CLIPS_CARTOGRAPHIC_MARGIN_ONLY',
        boundary_geometry=deepcopy(frozen['boundary_geometry']),boundary_crs=frozen['boundary_crs'],source_refs=deepcopy(frozen['source_refs']),
        full_project_scope_covered=_same_geometry(outline_union,parent),unassigned_area_m2=parent.difference(outline_union).area,
        project_scope_area_m2=parent.area,outline_union_area_m2=outline_union.area,
        unrelated_ground_assignment_required=False,overlap_implies_duplicate_service_ownership=False,
        foreign_building_margin_clipped=any(area>1e-8 for area in foreign_clipped.values()),foreign_building_margin_clipped_area_m2=foreign_clipped,
        route_permission_created=False,source_znro_preserved=True,nro_site_invented=False,
        building_source_geometry_modified=False,construction_boundary_created=False,building_holes_shrunk_by_margin=False,
        geometry_identity_m=IDENTITY_M,one_record_per_pm=True,disconnected_parts={pm:len(g.geoms)for pm,g in zones.items()if g.geom_type=='MultiPolygon'})
    return zones,details


def build_owned_asset_service_zones(package,buildings_rows,*,surface_crs,boundary_geometry,boundary_crs,source_refs,
        margin_m=1.,metric_crs=None,input_buildings=None,fixed_source_identity=None):
    """Return copied design plus its exact owned-asset cartographic envelope."""
    if package['layers']['ZPM']and package.get('service_zone_design',{}).get('basis')not in {POLICY,'GENERATED_PLANNED_SERVICE_ZONES_NOT_OBSERVED'}:
        _fail('EXISTING_ZPM_REQUIRES_EXPLICIT_REVIEW')
    frozen=_freeze(package,buildings_rows,surface_crs=surface_crs,boundary_geometry=boundary_geometry,boundary_crs=boundary_crs,
        source_refs=source_refs,margin_m=margin_m,metric_crs=metric_crs or current_metric_crs(),
        input_buildings=input_buildings if input_buildings is not None else package.get('_input_buildings'),
        fixed_source_identity=fixed_source_identity if fixed_source_identity is not None else package.get('fixed_source_identity'))
    zones,audit=_derive(package,frozen);out=deepcopy(package);schema=load_schema()
    sites=_index(package,'SITE');out['layers']['ZPM']=[]
    out['layers']['ZNRO']=deepcopy(frozen['source_znro'])
    out['field_evidence']=[e for e in out.get('field_evidence',[])if e.get('layer')!='ZPM']
    normalizations=[]
    for pm,geometry in zones.items():
        display,_,normalization=_planned_geometry(geometry,frozen['metric_crs'],package['crs'])
        normalizations.append(dict(pm_code=pm,**normalization))
        props=dict.fromkeys(schema['ZPM']);source=sites[pm]['properties']
        props.update(CODE=pm,REF_SRO=pm,REF_NRO=source.get('REF_NRO'),REF_PLAQUE=source.get('REF_PLAQUE'),
            NB_PRISES=audit['assigned_units'][pm],STATUT='EN PROJET',COMMENT=POLICY)
        out['layers']['ZPM'].append(dict(properties=props,geometry=mapping(display)))
        for field,value in props.items():
            if value is not None:out['field_evidence'].append(dict(layer='ZPM',code=pm,field=field,value=value,basis='GENERATED_DESIGN',
                rule_id=POLICY,source_refs=deepcopy(frozen['source_refs']),confidence=1.,scope='OBJECT',review_status=POLICY))
    out.setdefault('absence_reasons',{}).pop('ZPM',None)
    if out['layers']['ZNRO']:out['absence_reasons'].pop('ZNRO',None)
    else:out['absence_reasons']['ZNRO']='NO_SOURCE_ZNRO_PROVIDED;PROJECT_DISTRIBUTION_SCOPE_ONLY'
    audit.update(frozen_inputs=frozen,frozen_inputs_sha256=_digest(frozen),planned_geometry_normalization=normalizations)
    out['service_zone_design']=audit
    validate_owned_asset_service_zones(out)
    return out,deepcopy(audit)


def validate_owned_asset_service_zones(package,buildings_rows=None,*,surface_crs=None,boundary_geometry=None,boundary_crs=None,
        source_refs=None,margin_m=None,metric_crs=None,input_buildings=None,fixed_source_identity=None):
    """Recompute all owners and full envelopes; optional external facts bind them.

    The quote's no-argument validation uses the recorded frozen design input.
    Project replay should also pass its independently pinned external inputs.
    """
    audit=package.get('service_zone_design',{})
    if audit.get('policy')!=POLICY or audit.get('basis')!=POLICY:_fail('POLICY_REQUIRED')
    frozen=audit.get('frozen_inputs')
    if not isinstance(frozen,dict)or _digest(frozen)!=audit.get('frozen_inputs_sha256'):_fail('FROZEN_INPUT_CHANGED')
    explicit=dict(buildings_rows=buildings_rows,surface_crs=surface_crs,boundary_geometry=boundary_geometry,boundary_crs=boundary_crs,
        source_refs=source_refs,margin_m=margin_m,metric_crs=metric_crs,input_buildings=input_buildings,fixed_source_identity=fixed_source_identity)
    if any(value is not None for value in explicit.values()):
        expected=dict(frozen)
        expected.update({key:value for key,value in explicit.items()if value is not None})
        rebound=_freeze(package,**{key:expected[key]for key in explicit})
        if _digest(rebound)!=_digest(frozen):_fail('FROZEN_INPUT_CHANGED')
    if package.get('_input_buildings')is not None and _digest(package['_input_buildings'])!=_digest(frozen['input_buildings']):_fail('FROZEN_INPUT_CHANGED')
    zones,expected_audit=_derive(package,frozen);schema=load_schema();rows=package['layers']['ZPM']
    if len(rows)!=len(zones):_fail('CARDINALITY')
    actual={};to_metric=Transformer.from_crs(package['crs'],frozen['metric_crs'],always_xy=True).transform
    sites=_index(package,'SITE');normalizations={}
    for row in rows:
        p=row['properties'];pm=p.get('REF_SRO')
        if list(p)!=list(schema['ZPM']):_fail('CANONICAL_FIELDS')
        if pm not in zones or pm in actual or p.get('CODE')!=pm:_fail('PM_REFERENCE')
        if p.get('NB_PRISES')!=expected_audit['assigned_units'][pm]:_fail('DEMAND_CONSERVATION')
        if any(p.get(key)!=sites[pm]['properties'].get(key)for key in ('REF_NRO','REF_PLAQUE')):_fail('NETWORK_REFERENCE')
        source=shape(row['geometry'])
        if source.is_empty or not source.is_valid or source.geom_type not in {'Polygon','MultiPolygon'}:_fail('INVALID_PLANNED_GEOMETRY')
        geometry=transform(to_metric,source)
        if not geometry.is_valid:geometry=unary_union(_area_parts(make_valid(geometry)))
        _,expected,normalization=_planned_geometry(zones[pm],frozen['metric_crs'],package['crs'])
        normalizations[pm]=dict(pm_code=pm,**normalization)
        if not _same_geometry(geometry,expected):_fail('ENVELOPE_CHANGED',pm)
        actual[pm]=geometry
    indexes={layer:_index(package,layer)for layer in ('SITE','IMB','BOITE','PTECH','CABLE','INFRASTRUCTURE')}
    buildings={row.get('properties',row).get('source_imb',row.get('properties',row).get('CODE')):row for row in frozen['buildings_rows']}
    surface_project=Transformer.from_crs(frozen['surface_crs'],frozen['metric_crs'],always_xy=True).transform
    for asset in expected_audit['owned_assets']:
        layer,code=asset['layer'],asset['code']
        original=buildings[code]if layer=='BUILDING'else indexes[layer][code]
        geometry=transform(surface_project if layer=='BUILDING'else to_metric,shape(original['geometry']))
        for pm in asset['pm_codes']:
            if not _covers_with_identity(actual[pm],geometry):_fail('ASSET_COVERAGE',layer+':'+code)
    _source_zones(package,schema)
    if _digest(audit.get('planned_geometry_normalization'))!=_digest([normalizations[pm]for pm in sorted(normalizations)]):_fail('AUDIT_CHANGED')
    if any(_digest(audit.get(key))!=_digest(value)for key,value in expected_audit.items()):_fail('AUDIT_CHANGED')
    return dict(status='PASS',policy=POLICY,checks=['FORMAL_UNIQUE_OWNERSHIP','DEMAND_CONSERVATION','FULL_FROZEN_BUILDINGS',
        'WHOLE_CABLE_AND_CARRIER_GEOMETRY','EXPLICIT_SHARED_SUPPORT','EXACT_OWNED_ASSET_ENVELOPE','SOURCE_ZNRO_PRESERVED',
        'UNRELATED_GROUND_MAY_REMAIN_UNASSIGNED','NOT_ROUTING_PERMISSION'])
