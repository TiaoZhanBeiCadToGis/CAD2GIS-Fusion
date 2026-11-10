"""Generated closed service perimeters, separate from observed source zones.

The four Morocco references use single, hole-free polygons. Their boundary
style is a reference, not copied geometry or a source of missing attributes.
Interior open land can belong to a service perimeter; it grants no route,
construction, land-ownership or additional customer-service permission.
"""
from collections import defaultdict,OrderedDict
from copy import deepcopy

from pyproj import Transformer
from shapely import concave_hull,segmentize,make_valid
from shapely.errors import ShapelyError
from shapely.geometry import GeometryCollection,Polygon,Point,mapping,shape
from shapely.ops import transform,unary_union

from .design_metric_context import metric_crs as current_metric_crs
from .eight_layer_output import load_schema
from .owned_asset_service_zones import (_freeze as _owned_freeze,_derive as _owned_derive,
    _digest,_covers_with_identity,_same_geometry,IDENTITY_M)
from .generic_service_zones import _area_parts

POLICY='CONTIGUOUS_CLOSED_REGION'
RATIOS=(0.,.05,.1,.2,.35,.5,.75,1.)
SIMPLIFY_METRES=(0.,.25,1.,2.)
_EXPECTED=OrderedDict()


def _fail(code,detail=''):raise ValueError('CONTIGUOUS_ZONE_'+code+(':'+str(detail)if detail else''))


def _props(row):return row.get('properties',row)


def _snapshot(package,buildings_rows,*,source_zpm=None,**kwargs):
    frozen=_owned_freeze(package,buildings_rows,**kwargs)
    supplied=source_zpm is not None or 'source_zpm'in package['design_scope']
    frozen.update(source_zpm=deepcopy(source_zpm if source_zpm is not None else package['design_scope'].get('source_zpm',[])),
        source_zpm_inventory_provided=supplied,policy=POLICY)
    return frozen


def _assets(package,frozen):
    # Source comparison stays exact even when the delivered ZNRO is a new plan.
    if _digest(package['design_scope']['source_znro'])!=_digest(frozen['source_znro']):_fail('SOURCE_ZNRO_CHANGED')
    facts=deepcopy(package);facts['layers']['ZNRO']=deepcopy(frozen['source_znro'])
    _,audit=_owned_derive(facts,frozen)
    tf=Transformer.from_crs(package['crs'],frozen['metric_crs'],always_xy=True).transform
    surface_tf=Transformer.from_crs(frozen['surface_crs'],frozen['metric_crs'],always_xy=True).transform
    indexes={layer:{_props(row)['CODE']:row for row in rows}for layer,rows in package['layers'].items()}
    footprints={_props(row).get('source_imb',_props(row).get('CODE')):transform(surface_tf,shape(row['geometry']))for row in frozen['buildings_rows']}
    assets=[];by_pm=defaultdict(list);foreign=defaultdict(list)
    for item in audit['owned_assets']:
        geometry=footprints[item['code']]if item['layer']=='BUILDING'else transform(tf,shape(indexes[item['layer']][item['code']]['geometry']))
        value=dict(item,geometry=geometry);assets.append(value)
        for pm in item['pm_codes']:by_pm[pm].append(value)
    for pm in by_pm:
        foreign[pm]=[value['geometry']for value in assets if value['layer']=='BUILDING'and pm not in value['pm_codes']]
    return assets,by_pm,foreign,audit,indexes,tf


def _foreign_area(geometry,foreign):
    if not foreign:return 0.
    return geometry.intersection(unary_union(foreign).buffer(-IDENTITY_M,join_style=2)).area


def _closed(geometry):
    return geometry.geom_type=='Polygon'and not geometry.is_empty and geometry.is_valid and len(geometry.interiors)==0


def _component(geometry,required,project=None):
    if geometry.geom_type=='Polygon':return geometry,dict(excluded_unserved_fragments=0,excluded_unserved_area_m2=0.)
    parts=_area_parts(geometry);possible=[]
    for part in parts:
        metric=transform(project,part)if project else part
        if not metric.is_valid:metric=unary_union(_area_parts(make_valid(metric)))
        if all(_covers_with_identity(metric,item['geometry'])for item in required):possible.append((metric.area,part))
    if not possible:raise ValueError('NO_SINGLE_COMPONENT_COVERS_COMPLETE_ASSETS')
    _,chosen=max(possible,key=lambda row:row[0])
    excluded=[part for part in parts if part is not chosen]
    return chosen,dict(excluded_unserved_fragments=len(excluded),excluded_unserved_area_m2=sum((transform(project,p)if project else p).area for p in excluded))


def _metric_region(geometry,required):
    fixed=not geometry.is_valid
    if fixed:geometry=unary_union(_area_parts(make_valid(geometry)))
    geometry,fragments=_component(geometry,required)
    filled=sum(Polygon(ring).area for ring in geometry.interiors)
    geometry=Polygon(geometry.exterior)
    return geometry,dict(metric_check_normalized=fixed,metric_generated_holes_filled_m2=filled,**fragments)


def _canonical_region(geometry,metric,source_crs,required):
    back=Transformer.from_crs(metric,source_crs,always_xy=True).transform
    project=Transformer.from_crs(source_crs,metric,always_xy=True).transform
    source=transform(back,geometry);source_fixed=not source.is_valid
    if source_fixed:source=unary_union(_area_parts(make_valid(source)))
    source,source_fragments=_component(source,required,project)
    source_holes=sum(Polygon(ring).area for ring in source.interiors)
    source=Polygon(source.exterior)
    checked,metric_info=_metric_region(transform(project,source),required)
    if not _closed(source)or not _closed(checked):raise ValueError('CANONICAL_REGION_NOT_SINGLE_HOLE_FREE_POLYGON')
    # Only this new administrative candidate changes. It is accepted below
    # only after complete raw-asset, foreign-face and hierarchy revalidation.
    return source,checked,dict(rule='CANONICAL_NEW_ADMINISTRATIVE_REGION_ALL_AREA_PARTS',
        source_crs_normalized=source_fixed,source_generated_holes_filled_coordinate_area=source_holes,
        source_fragment_selection=source_fragments,**metric_info,
        boundary_change_m=geometry.hausdorff_distance(checked),area_change_m2=checked.area-geometry.area,
        source_assets_modified=False,routing_assets_modified=False)


def _enclose(required,foreign,*,metric,source_crs,margin,cap=None,reference_shapes=()):
    """Prefer simple broad outer edges; every candidate has full asset checks."""
    raw=GeometryCollection([item['geometry']for item in required]);foreign_mask=unary_union(foreign)
    complete_cover=unary_union([item['geometry'].buffer(margin,join_style=2)for item in required])
    valid=[];rejected=[]
    families=[('SOURCE_REFERENCE',-1.,geometry)for geometry in reference_shapes]+[('CONCAVE_OUTER',ratio,None)for ratio in RATIOS]
    for family,ratio,reference in families:
        try:hull=reference if reference is not None else raw.convex_hull if ratio==1. else concave_hull(raw,ratio=ratio,allow_holes=False)
        except ShapelyError as error:
            rejected.append(dict(ratio=ratio,reason='CONCAVE_TRIANGULATION_NUMERIC',detail=str(error)));continue
        if hull.geom_type!='Polygon':continue
        envelope=unary_union([hull.buffer(margin,join_style=2),complete_cover])
        if envelope.geom_type=='Polygon':envelope=Polygon(envelope.exterior)
        if cap is not None:envelope=envelope.intersection(cap)
        if not foreign_mask.is_empty:envelope=envelope.difference(foreign_mask)
        try:envelope,fragment_info=_component(envelope,required)
        except ValueError:
            rejected.append(dict(ratio=ratio,reason='MULTIPLE_COMPONENTS_REQUIRED_BY_ASSETS'));continue
        for tolerance in SIMPLIFY_METRES:
            geometry=envelope.simplify(tolerance,preserve_topology=True)
            if not _closed(geometry):
                rejected.append(dict(ratio=ratio,simplify_m=tolerance,reason='NOT_ONE_HOLE_FREE_POLYGON',type=geometry.geom_type));continue
            missing=[item['layer']+':'+item['code']for item in required if not _covers_with_identity(geometry,item['geometry'])]
            if missing:
                rejected.append(dict(ratio=ratio,simplify_m=tolerance,reason='FULL_ASSET_COVERAGE',assets=missing[:8]));continue
            if _foreign_area(geometry,foreign)>1e-8:
                rejected.append(dict(ratio=ratio,simplify_m=tolerance,reason='FOREIGN_BUILDING'));continue
            corners=len(geometry.exterior.coords)
            for spacing in (None,5.,1.):
                try:
                    planned=geometry if spacing is None else segmentize(geometry,spacing)
                    source,checked,normalization=_canonical_region(planned,metric,source_crs,required)
                    missing_after=[item['layer']+':'+item['code']for item in required if not _covers_with_identity(checked,item['geometry'])]
                    if missing_after:
                        rejected.append(dict(ratio=ratio,simplify_m=tolerance,spacing_m=spacing,reason='POST_CRS_FULL_ASSET_COVERAGE',assets=missing_after[:8]));continue
                    foreign_area=_foreign_area(checked,foreign)
                    if foreign_area>1e-8:
                        rejected.append(dict(ratio=ratio,simplify_m=tolerance,spacing_m=spacing,reason='POST_CRS_FOREIGN_BUILDING',area_m2=foreign_area));continue
                    normalization.update(metric_fragment_selection=fragment_info)
                    valid.append((corners,checked.area,ratio,tolerance,spacing,source,checked,normalization,family));break
                except (ValueError,ShapelyError)as error:rejected.append(dict(ratio=ratio,simplify_m=tolerance,reason=str(error)))
    if not valid:
        _fail('REGION_TOPOLOGY_CONFLICT',str(dict(required_asset_count=len(required),
            required_assets=[item['layer']+':'+item['code']for item in required][:16],
            foreign_building_count=len(foreign),trials=rejected[-12:],is_route_or_capacity_failure=False,
            bounded_region_search_only=True,global_impossibility_claimed=False)))
    best=min(valid,key=lambda row:(row[0],row[1],row[2],row[3],row[4]or 0))
    corners,area,ratio,tolerance,spacing,source,checked,normalization,family=best
    return source,checked,dict(ratio=ratio,simplify_m=tolerance,corner_count=corners,stored_vertices=len(source.exterior.coords),
        family=family,source_reference_is_only_a_generated_candidate=family=='SOURCE_REFERENCE',
        area_m2=area,metric_densification_m=spacing,normalization=normalization,
        selection_basis='FEWEST_OUTER_CORNERS_THEN_AREA_AMONG_COMPLETE_EXCLUSIVE_SINGLE_POLYGONS',
        feasible_candidates=len(valid),rejected_trial_count=len(rejected),rejected_trials=rejected[:8])


def _domains(package,by_pm,frozen,indexes):
    nros={code:row for code,row in indexes['SITE'].items()if _props(row).get('TYPE')=='NRO'}
    explicit={}
    for group in package.get('planned_upstream_contract',{}).get('parallel_groups',{}).values():
        pm,nro=group['pm_code'],group['nro_code']
        if pm not in by_pm or nro not in nros or pm in explicit and explicit[pm]!=nro:_fail('NRO_DOMAIN_ASSIGNMENT_REQUIRED',pm)
        explicit[pm]=nro
    labels={_props(row).get('REF_NRO')or _props(row).get('CODE')for row in frozen['source_znro']}
    labels.discard(None);labels.discard('')
    assignment={};domain={}
    for pm in sorted(by_pm):
        reference=_props(indexes['SITE'][pm]).get('REF_NRO')
        if pm in explicit:key=explicit[pm];basis='EXPLICIT_PLANNED_UPSTREAM_BINDING'
        elif len(nros)==1:key=next(iter(nros));basis='SINGLE_FIXED_NRO_SITE'
        elif nros:
            matches=[code for code,row in nros.items()if reference is not None and reference in (code,_props(row).get('REF_NRO'))]
            if len(matches)!=1:_fail('NRO_DOMAIN_ASSIGNMENT_REQUIRED',pm)
            key=matches[0];basis='EXPLICIT_PM_NRO_REFERENCE'
        elif reference is not None:key=reference;basis='EXPLICIT_PM_NRO_DOMAIN_WITHOUT_STATION_LOCATION'
        elif len(labels)==1:key=next(iter(labels));basis='SINGLE_EXPLICIT_SOURCE_ZNRO_DOMAIN_WITHOUT_STATION_LOCATION'
        elif labels:_fail('NRO_DOMAIN_ASSIGNMENT_REQUIRED',pm)
        else:continue  # No NRO/site/domain is invented for a new greenfield input.
        assignment[pm]=key
        if key not in domain:domain[key]=dict(key=key,pms=[],nro_site_code=key if key in nros else None,
            ref_nro=(_props(nros[key]).get('REF_NRO')or key)if key in nros else key,binding_basis=[])
        domain[key]['pms'].append(pm);domain[key]['binding_basis'].append(basis)
    return assignment,domain


def _derive_uncached(package,frozen):
    assets,by_pm,foreign,ownership,indexes,tf=_assets(package,frozen)
    assignment,domains=_domains(package,by_pm,frozen,indexes)
    to_metric=Transformer.from_crs(frozen['boundary_crs'],frozen['metric_crs'],always_xy=True).transform
    boundary=transform(to_metric,shape(frozen['boundary_geometry']))
    # This is a service/admin perimeter, not a candidate-ground permission mask.
    cap=Polygon(boundary.exterior)if boundary.geom_type=='Polygon'else boundary.convex_hull
    zpm={};zpm_metric={};choices={}
    source_project=Transformer.from_crs(package['crs'],frozen['metric_crs'],always_xy=True).transform
    for pm,required in sorted(by_pm.items()):
        references=[transform(source_project,shape(row['geometry']))for row in frozen['source_zpm']
            if _props(row).get('REF_SRO')==pm or _props(row).get('REF_SRO')is None and _props(row).get('CODE')==pm]
        source,checked,choice=_enclose(required,foreign[pm],metric=frozen['metric_crs'],source_crs=package['crs'],margin=frozen['margin_m'],reference_shapes=references)
        zpm[pm]=source;zpm_metric[pm]=checked;choices[pm]=choice
    parent_assets=defaultdict(list)
    for key,domain in domains.items():
        for pm in domain['pms']:parent_assets[key].append(dict(layer='ZPM',code=pm,geometry=zpm_metric[pm]))
        if domain['nro_site_code']is not None:
            parent_assets[key].append(dict(layer='SITE',code=domain['nro_site_code'],geometry=transform(tf,shape(indexes['SITE'][domain['nro_site_code']]['geometry']))))
    paths=package.get('association_expectations',{}).get('cable_paths',{})
    links=package.get('relationships',{}).get('cable_infrastructure',[])
    upstream_sets=defaultdict(set)
    for code,row in indexes['CABLE'].items():
        p=_props(row)
        if p.get('TYPE_CABLE')!='TRANSPORT':continue
        pm=p.get('EXTREMITE')if p.get('EXTREMITE')in assignment else p.get('REF_PM')
        if pm in assignment:key=assignment[pm]
        elif p.get('ORIGINE')in domains:key=p['ORIGINE']
        else:
            matched=[key for key,d in domains.items()if p.get('REF_NRO')is not None and p['REF_NRO']in (key,d['ref_nro'])]
            if len(matched)==1:key=matched[0]
            elif len(domains)==1:key=next(iter(domains))
            else:_fail('UPSTREAM_DOMAIN_REFERENCE',code)
        if p.get('ORIGINE')in indexes['SITE']and _props(indexes['SITE'][p['ORIGINE']]).get('TYPE')=='NRO'and p['ORIGINE']!=domains[key]['nro_site_code']:
            _fail('UPSTREAM_DOMAIN_REFERENCE',code)
        parent_assets[key].append(dict(layer='CABLE',code=code,geometry=transform(tf,shape(row['geometry']))));upstream_sets[key].add(('CABLE',code))
        carriers=paths.get(code)
        if carriers is None:carriers=[r['infrastructure_code']for r in sorted((r for r in links if r.get('cable_code')==code),key=lambda r:r.get('order',0))]or([p['CODE_INFRA']]if p.get('CODE_INFRA')else [])
        if not carriers:_fail('PARENT_CARRIER_REFERENCE',code)
        for carrier in carriers:
            if carrier not in indexes['INFRASTRUCTURE']:_fail('PARENT_CARRIER_REFERENCE',carrier)
            inf=indexes['INFRASTRUCTURE'][carrier]
            if ('INFRASTRUCTURE',carrier)not in upstream_sets[key]:
                parent_assets[key].append(dict(layer='INFRASTRUCTURE',code=carrier,geometry=transform(tf,shape(inf['geometry']))));upstream_sets[key].add(('INFRASTRUCTURE',carrier))
            for field in ('ORIGINE','EXTREMITE'):
                support=_props(inf).get(field)
                if support in indexes['PTECH']:
                    if ('PTECH',support)not in upstream_sets[key]:parent_assets[key].append(dict(layer='PTECH',code=support,geometry=transform(tf,shape(indexes['PTECH'][support]['geometry']))));upstream_sets[key].add(('PTECH',support))
                elif support not in indexes['SITE']and support not in indexes['IMB']:_fail('PARENT_SUPPORT_REFERENCE',support)
        for endpoint in (p.get('ORIGINE'),p.get('EXTREMITE')):
            if endpoint in indexes['BOITE']and ('BOITE',endpoint)not in upstream_sets[key]:
                parent_assets[key].append(dict(layer='BOITE',code=endpoint,geometry=transform(tf,shape(indexes['BOITE'][endpoint]['geometry']))));upstream_sets[key].add(('BOITE',endpoint))
    znro={};znro_metric={};parent_choices={}
    for key,required in sorted(parent_assets.items()):
        source,checked,choice=_enclose(required,[],metric=frozen['metric_crs'],source_crs=package['crs'],margin=frozen['margin_m'])
        znro[key]=source;znro_metric[key]=checked;parent_choices[key]=choice
    overlap=[]
    for i,pm in enumerate(sorted(zpm_metric)):
        for other in sorted(zpm_metric)[i+1:]:overlap.append(dict(pm_codes=[pm,other],administrative_overlap_area_m2=zpm_metric[pm].intersection(zpm_metric[other]).area,
            shared_asset_codes=[dict(layer=a['layer'],code=a['code'])for a in assets if {pm,other}<=set(a['pm_codes'])],duplicate_demand_assigned=False))
    audit=dict(status='PASS',policy=POLICY,basis=POLICY,metric_crs=frozen['metric_crs'],margin_m=frozen['margin_m'],
        boundary_geometry=deepcopy(frozen['boundary_geometry']),boundary_crs=frozen['boundary_crs'],source_refs=deepcopy(frozen['source_refs']),
        ownership=ownership['ownership'],assigned_units=ownership['assigned_units'],owned_assets=ownership['owned_assets'],shared_assets=ownership['shared_assets'],
        pm_nro_domain_assignment=assignment,generated_parent_domains=[dict(domain_key=key,nro_site_code=d['nro_site_code'],nro_site_available=d['nro_site_code']is not None,
            pms=d['pms'],binding_basis=d['binding_basis'],upstream_geometry_count=len(upstream_sets[key]),
            area_outside_research_scope_m2=znro_metric[key].difference(boundary).area)for key,d in sorted(domains.items())],
        zpm_construction=choices,znro_construction=parent_choices,administrative_overlaps=overlap,
        zpm_area_outside_exact_research_scope_m2={pm:g.difference(boundary).area for pm,g in zpm_metric.items()},
        new_regions_are_generated_not_source_observations=True,route_permission_created=False,physical_assets_modified=False,
        interior_open_land_may_be_enclosed=True,unserved_peripheral_land_need_not_be_covered=True,
        requires_full_project_mosaic=False,single_polygon_per_region=True,interior_holes_allowed=False,
        source_zone_reference=dict(crs=package['crs'],ZPM=deepcopy(frozen['source_zpm']),ZNRO=deepcopy(frozen['source_znro'])),
        source_zpm_inventory_provided=frozen['source_zpm_inventory_provided'],source_znro_preserved_in_design_scope=True,
        style_basis='FOUR_MOROCCO_TEMPLATES_SINGLE_CLOSED_POLYGONS_WITHOUT_HOLES_NOT_COPIED_BOUNDARIES',
        field_values_or_geometry_copied_from_reference_templates=False)
    return zpm,znro,zpm_metric,znro_metric,assets,parent_assets,domains,audit


def _derive(package,frozen):
    # Cache expectations, never delivered validation or PASS decisions. Every
    # physical attribute, geometry, relationship and frozen source fact binds
    # the key; any new well/cable/assignment/source input forces recomputation.
    # verified_quote is a derived diagnostic, never read by _derive_uncached or
    # its ownership helpers. Updating it cannot change expected construction.
    # Actual delivered regions and every physical/ownership input are still
    # checked by validate_contiguous_service_zones on every cache hit.
    service_contract=package.get('full_service_contract')
    if isinstance(service_contract,dict):service_contract={key:value for key,value in service_contract.items()if key!='verified_quote'}
    payload=dict(physical_layers={key:rows for key,rows in package['layers'].items()if key not in ('ZPM','ZNRO')},
        relationships=package.get('relationships'),associations=package.get('association_expectations'),
        design_scope=package.get('design_scope'),source_context=package.get('source_upstream_context'),
        source_imb_aliases=package.get('source_imb_code_aliases'),input_buildings=package.get('_input_buildings'),
        full_service_contract=service_contract,upstream_contract=package.get('planned_upstream_contract'),frozen_inputs=frozen)
    key=_digest(payload)
    if key in _EXPECTED:
        _EXPECTED.move_to_end(key)
        return deepcopy(_EXPECTED[key])
    result=_derive_uncached(package,frozen)
    _EXPECTED[key]=deepcopy(result)
    if len(_EXPECTED)>8:_EXPECTED.popitem(last=False)
    return result


def _zone_properties(package,frozen,domains,key,layer,units):
    schema=load_schema();props=dict.fromkeys(schema[layer])
    if layer=='ZPM':
        source=next(_props(row)for row in package['layers']['SITE']if _props(row)['CODE']==key)
        domain=next((d for d in domains.values()if key in d['pms']),None)
        props.update(CODE=key,REF_SRO=key,REF_NRO=domain['ref_nro']if domain else source.get('REF_NRO'),REF_PLAQUE=source.get('REF_PLAQUE'))
    else:
        code=str(key)
        if len(code.encode('utf8'))>schema['ZNRO']['CODE']['width']:code='PLAN-NRO-'+_digest(key)[:12].upper()
        domain=domains[key];source=next((_props(row)for row in package['layers']['SITE']if _props(row)['CODE']==domain['nro_site_code']),{})
        props.update(CODE=code,REF_NRO=domain['ref_nro'],REF_PLAQUE=source.get('REF_PLAQUE'))
    props.update(NB_PRISES=units,STATUT='EN PROJET',COMMENT=POLICY)
    return props


def build_contiguous_service_zones(package,buildings_rows,*,surface_crs,boundary_geometry,boundary_crs,source_refs,
        margin_m=1.,metric_crs=None,input_buildings=None,fixed_source_identity=None,source_zpm=None):
    """Generate new administrative/service regions without editing source facts."""
    frozen=_snapshot(package,buildings_rows,surface_crs=surface_crs,boundary_geometry=boundary_geometry,boundary_crs=boundary_crs,
        source_refs=source_refs,margin_m=margin_m,metric_crs=metric_crs or current_metric_crs(),
        input_buildings=input_buildings if input_buildings is not None else package.get('_input_buildings'),
        fixed_source_identity=fixed_source_identity,source_zpm=source_zpm)
    zpm,znro,_,_,_,_,domains,audit=_derive(package,frozen);out=deepcopy(package)
    out['layers']['ZPM']=[];out['layers']['ZNRO']=[]
    out['field_evidence']=[event for event in out.get('field_evidence',[])if event.get('layer')not in ('ZPM','ZNRO')]
    for layer,zones in (('ZPM',zpm),('ZNRO',znro)):
        for key,geometry in zones.items():
            units=audit['assigned_units'][key]if layer=='ZPM'else sum(audit['assigned_units'][pm]for pm in domains[key]['pms'])
            props=_zone_properties(package,frozen,domains,key,layer,units)
            out['layers'][layer].append(dict(properties=props,geometry=mapping(geometry)))
            for field,value in props.items():
                if value is not None:out['field_evidence'].append(dict(layer=layer,code=props['CODE'],field=field,value=value,basis='GENERATED_DESIGN',
                    rule_id=POLICY,source_refs=deepcopy(frozen['source_refs']),confidence=1.,scope='OBJECT',review_status='GENERATED_PLANNING_NOT_OBSERVED'))
        if zones:out.setdefault('absence_reasons',{}).pop(layer,None)
        else:out.setdefault('absence_reasons',{})[layer]='NO_EXPLICIT_NRO_DOMAIN_OR_SITE;NOT_INVENTED'
    audit.update(frozen_inputs=frozen,frozen_inputs_sha256=_digest(frozen));out['service_zone_design']=audit
    validate_contiguous_service_zones(out)
    return out,deepcopy(audit)


def validate_contiguous_service_zones(package,buildings_rows=None,*,surface_crs=None,boundary_geometry=None,boundary_crs=None,
        source_refs=None,margin_m=None,metric_crs=None,input_buildings=None,fixed_source_identity=None,source_zpm=None):
    """Rebind optional external frozen input and recompute complete ownership."""
    audit=package.get('service_zone_design',{});frozen=audit.get('frozen_inputs')
    if audit.get('policy')!=POLICY or not isinstance(frozen,dict)or _digest(frozen)!=audit.get('frozen_inputs_sha256'):_fail('FROZEN_INPUT_CHANGED')
    if _digest(package['design_scope']['source_znro'])!=_digest(frozen['source_znro']):_fail('SOURCE_ZNRO_CHANGED')
    explicit=dict(buildings_rows=buildings_rows,surface_crs=surface_crs,boundary_geometry=boundary_geometry,boundary_crs=boundary_crs,
        source_refs=source_refs,margin_m=margin_m,metric_crs=metric_crs,input_buildings=input_buildings,fixed_source_identity=fixed_source_identity,source_zpm=source_zpm)
    if any(value is not None for value in explicit.values()):
        expected=dict(frozen);expected.update({key:value for key,value in explicit.items()if value is not None})
        if source_zpm is None and not frozen['source_zpm_inventory_provided']:expected['source_zpm']=None
        rebound=_snapshot(package,**{key:expected[key]for key in explicit})
        if _digest(rebound)!=_digest(frozen):_fail('FROZEN_INPUT_CHANGED')
    if package.get('_input_buildings')is not None and _digest(package['_input_buildings'])!=_digest(frozen['input_buildings']):_fail('FROZEN_INPUT_CHANGED')
    zpm,znro,zm,nm,assets,parent_assets,domains,expected_audit=_derive(package,frozen)
    tf=Transformer.from_crs(package['crs'],frozen['metric_crs'],always_xy=True).transform
    expected_keys={'ZPM':set(zpm),'ZNRO':{_zone_properties(package,frozen,domains,key,'ZNRO',0)['CODE']for key in znro}}
    delivered={};schema=load_schema()
    for layer,regions in (('ZPM',zpm),('ZNRO',znro)):
        index={_props(row)['CODE']:row for row in package['layers'][layer]}
        if len(index)!=len(package['layers'][layer])or set(index)!=expected_keys[layer]:_fail('REGION_CARDINALITY',layer)
        for key,source in regions.items():
            units=expected_audit['assigned_units'][key]if layer=='ZPM'else sum(expected_audit['assigned_units'][pm]for pm in domains[key]['pms'])
            props=_zone_properties(package,frozen,domains,key,layer,units);row=index[props['CODE']];actual=_props(row)
            if list(actual)!=list(schema[layer]):_fail('CANONICAL_FIELDS',layer)
            if actual.get('NB_PRISES')!=units:_fail('DEMAND_CONSERVATION',key)
            if actual.get('STATUT')!='EN PROJET'or actual.get('COMMENT')!=POLICY:_fail('GENERATED_STATUS_REQUIRED',key)
            if any(actual.get(f)!=props.get(f)for f in ('REF_SRO','REF_NRO','REF_PLAQUE')if f in props):_fail('DOMAIN_REFERENCE',key)
            geometry=shape(row['geometry'])
            if not _closed(geometry):_fail('SINGLE_CLOSED_POLYGON',key)
            raw_checked=transform(tf,geometry);raw_expected=transform(tf,source)
            if not raw_checked.is_valid:raw_checked=unary_union(_area_parts(make_valid(raw_checked)))
            if not raw_expected.is_valid:raw_expected=unary_union(_area_parts(make_valid(raw_expected)))
            required=[item for item in assets if key in item['pm_codes']]if layer=='ZPM'else parent_assets[key]
            checked,_=_metric_region(transform(tf,geometry),required)
            delivered[layer,key]=checked
            if layer=='ZPM':
                for item in assets:
                    if key in item['pm_codes']and not _covers_with_identity(checked,item['geometry']):_fail('ASSET_COVERAGE',item['code'])
                foreign=[item['geometry']for item in assets if item['layer']=='BUILDING'and key not in item['pm_codes']]
                if _foreign_area(checked,foreign)>1e-8:_fail('FOREIGN_BUILDING',key)
            else:
                for item in parent_assets[key]:
                    if not _covers_with_identity(checked,item['geometry']):_fail('PARENT_COVERAGE',item['layer']+':'+item['code'])
            if not geometry.equals(source)and not _same_geometry(raw_checked,raw_expected):_fail('GENERATED_ENVELOPE_CHANGED',key)
            if not _same_geometry(checked,zm[key]if layer=='ZPM'else nm[key]):_fail('GENERATED_ENVELOPE_CHANGED',key)
    for key,domain in domains.items():
        for pm in domain['pms']:
            if not _covers_with_identity(delivered['ZNRO',key],delivered['ZPM',pm]):_fail('PARENT_COVERAGE',pm)
    if any(_digest(audit.get(key))!=_digest(value)for key,value in expected_audit.items()):_fail('AUDIT_CHANGED')
    return dict(status='PASS',policy=POLICY,checks=['SINGLE_POLYGON_NO_HOLES','FORMAL_UNIQUE_PM_OWNERSHIP',
        'COMPLETE_OWNED_ASSETS','FOREIGN_BUILDING_EXCLUSION','DEMAND_CONSERVATION','EXPLICIT_NRO_DOMAINS',
        'PARENT_COVERS_ZPM_NRO_AND_UPSTREAM','SOURCE_ZONES_RETAINED_SEPARATELY','NOT_ROUTE_PERMISSION'])
