"""Freeze a new data-driven FTTH project without project-specific scripts."""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import html
import importlib.util
import json
import math
import os
from pathlib import Path
import re
from uuid import uuid4

from pyproj import CRS, Transformer
from shapely.geometry import Point, mapping, shape
from shapely.ops import transform, unary_union

LAYERS=('SITE','BOITE','PTECH','IMB','CABLE','INFRASTRUCTURE','ZPM','ZNRO')
FORMAT='fiberweave.multisource-survey.v1'
SERVICE_ZONE_POLICIES=('OWNED_ASSET_FOOTPRINT','CONTIGUOUS_CLOSED_REGION')


def service_zone_policy(settings):
    value=settings.get('service_zone_policy','OWNED_ASSET_FOOTPRINT')
    if value not in SERVICE_ZONE_POLICIES:raise ValueError('SERVICE_ZONE_POLICY_INVALID')
    return value

DEFAULT_PRICES=dict(currency='MAD',basis='REVIEWED_RESEARCH_ASSUMPTIONS_NOT_LOCAL_MARKET_QUOTE',
    infrastructure={'SOUTERRAIN':340.,'COLONNE MONTANTE':50.,'IMMEUBLE':50.,'FACADE':50.},
    cable={'1':16.,'12':22.,'24':28.,'48':40.,'72':52.,'144':88.,'288':160.},
    pbo={'12':290.,'24':580.},ptech={'CHAMBRE':6000.,'IMMEUBLE':150.,'ANCRAGE FACADE':100.},
    pm=[[256,35000.],[512,50000.],[1024,80000.],[2048,160000.]],bpe_per_144=650.)
# These are the installation strategies implemented by the current design
# engine. An imported aerial asset cannot become an underground proposal just
# because the current solver has no aerial strategy. Missing attributes remain
# pending; populated unsupported modes require an explicit engineering decision.
SOURCE_INSTALLATION_MODES={
    'CABLE':('MODE_POSE',frozenset(DEFAULT_PRICES['infrastructure'])),
    'INFRASTRUCTURE':('TYPE',frozenset(DEFAULT_PRICES['infrastructure'])),
    'BOITE':('MODE_POSE',frozenset({'BATIMENT','CHAMBRE','IMMEUBLE','FACADE',
                                  'ANCRAGE FACADE','COLONNE MONTANTE','SOUTERRAIN'}))}


def read(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def write(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),'utf8');os.replace(temp,path)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def schema_from_runtime(runtime):
    path=Path(runtime)/'cad2gis/design/eight_layer_output.py'
    spec=importlib.util.spec_from_file_location('_generic_official_schema',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module.load_schema()


def features(value):
    return value.get('features',[]) if isinstance(value,dict) else value or []


def _number(value,kind):
    if value is None or (isinstance(value,str) and value.strip().upper() in {'','NULL','NONE','NA','N/A'}):return None
    if kind=='Text':return str(value)
    if isinstance(value,bool):return int(value)
    number=float(value)
    if not math.isfinite(number) or kind=='Integer' and not number.is_integer():raise ValueError('NONINTEGER_OR_NONFINITE_VALUE')
    return int(number) if kind=='Integer' else number


def _prices(settings):
    value=settings.get('price_catalog',{})
    if isinstance(value,str):value=read(value) if value.strip() else {}
    if not isinstance(value,dict):raise ValueError('PRICE_CATALOG_MUST_BE_OBJECT')
    setting_currency=settings.get('currency')
    catalog_currency=value.get('currency')
    currency=str(setting_currency if setting_currency is not None else
                 catalog_currency if catalog_currency is not None else 'MAD').strip().upper()
    if not re.fullmatch(r'[A-Z]{3,8}',currency):raise ValueError('PRICE_CURRENCY_CODE')
    if (setting_currency is not None and catalog_currency is not None and
        str(setting_currency).strip().upper()!=str(catalog_currency).strip().upper()):
        raise ValueError('PRICE_CURRENCY_CONFLICT')
    groups=('infrastructure','cable','pbo','ptech')
    if currency!='MAD':
        missing=[group for group in groups if not isinstance(value.get(group),dict) or
                 not set(DEFAULT_PRICES[group]).issubset(value[group])]
        missing.extend(key for key in ('pm','bpe_per_144') if key not in value)
        if missing:raise ValueError('PRICE_CATALOG_COMPLETE_FOR_CURRENCY:'+currency+':'+','.join(missing))
        # No MAD numerical component is inherited into another currency.
        result=deepcopy(value)
        result.setdefault('basis','USER_SUPPLIED_COMPLETE_CATALOGUE_PENDING_LOCAL_PRICE_REVIEW')
    else:result=deepcopy(DEFAULT_PRICES)
    for key,items in value.items():
        if isinstance(items,dict) and isinstance(result.get(key),dict):result[key].update(items)
        else:result[key]=deepcopy(items)
    result['currency']=currency
    for group in groups:
        if not isinstance(result.get(group),dict) or not result[group] or any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in result[group].values()):
            raise ValueError('PRICE_CATALOG_POSITIVE:'+group)
    if not isinstance(result.get('pm'),list) or not result['pm'] or any(
        not isinstance(row,(list,tuple)) or len(row)!=2 or type(row[0])is not int or row[0]<=0 or
        type(row[1])not in(int,float)or not math.isfinite(row[1])or row[1]<=0 for row in result['pm']):
        raise ValueError('PRICE_PM_CATALOG')
    bpe=result.get('bpe_per_144')
    if type(bpe)not in(int,float)or not math.isfinite(bpe)or bpe<=0:raise ValueError('PRICE_CATALOG_POSITIVE:bpe_per_144')
    return result


def create_project(request, runtime_root):
    """Persist a ready project or an honest blocked draft, never mutate input."""
    raw=deepcopy(request);issues=[];warnings=[];schema=schema_from_runtime(runtime_root)
    project_id=str(request.get('project_id') or 'PROJECT_'+uuid4().hex[:12])
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}',project_id):issues.append('PROJECT_ID_INVALID')
    directory=Path(request['output_directory']).expanduser().resolve()
    if (directory/'project.json').exists():directory=directory/'revisions'/datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    directory.mkdir(parents=True,exist_ok=True);data=directory/'data';data.mkdir(exist_ok=True)
    settings=deepcopy(request.get('settings',{}))
    settings.setdefault('service_zone_policy','CONTIGUOUS_CLOSED_REGION')
    try:service_zone_policy(settings)
    except ValueError as error:issues.append(str(error))
    upstream_policy=settings.setdefault('source_upstream_policy','STRICT_VERIFIED')
    if not isinstance(upstream_policy,str) or upstream_policy not in {'STRICT_VERIFIED','PRESERVE_PENDING_CONTEXT'}:
        issues.append('SOURCE_UPSTREAM_POLICY_INVALID')
    if settings.get('confirmed_inputs') is not True:issues.append('INPUT_REVIEW_CONFIRMATION_REQUIRED')
    try:source_crs=CRS.from_user_input(request.get('crs'))
    except Exception:issues.append('SOURCE_CRS_REQUIRED');source_crs=CRS.from_epsg(4326)
    to_wgs=Transformer.from_crs(source_crs,4326,always_xy=True).transform
    aliases=read(Path(runtime_root)/'config/field_truncation_aliases.json')
    aliases.update(NB_LOC_TOTAL='NB_LOC_TOT')
    original=dict(crs='EPSG:4326',layers={k:[]for k in LAYERS},
                  relationships=deepcopy(request.get('relationships',{})))
    coordinate_evidence=[]
    raw_layers=request.get('layers',{})
    for layer in LAYERS:
        for index,feature in enumerate(features(raw_layers.get(layer,[]))):
            values=feature.get('properties',feature);normalized={}
            for key,value in values.items():
                canonical=aliases.get(key,key)
                if canonical in schema[layer]:
                    if canonical in normalized and normalized[canonical] not in (None,value):issues.append('FIELD_ALIAS_CONFLICT:'+layer+':'+canonical)
                    normalized[canonical]=value
            props={}
            for field,meta in schema[layer].items():
                try:props[field]=_number(normalized.get(field),meta['type'])
                except (ValueError,TypeError):props[field]=None;issues.append('FIELD_VALUE:'+layer+':'+str(index)+':'+field)
            code=props.get('CODE')
            if not isinstance(code,str) or not code.strip():issues.append('SOURCE_CODE_REQUIRED:'+layer+':'+str(index))
            if layer=='SITE' and props.get('TYPE') in {'FDT','SRO'}:props['TYPE']='PM'
            if layer=='BOITE' and props.get('TYPE') in {'FAT','PBOI','PBOE'}:props['TYPE']='PBO'
            if layer in SOURCE_INSTALLATION_MODES:
                mode_field,supported=SOURCE_INSTALLATION_MODES[layer]
                mode=props.get(mode_field)
                if mode is None:
                    warnings.append('SOURCE_INSTALLATION_MODE_PENDING:'+layer+':'+str(code)+':'+mode_field)
                elif str(mode).strip().upper() not in supported:
                    issues.append('SOURCE_INSTALLATION_MODE_UNSUPPORTED:'+layer+':'+str(code)+':'+mode_field+':'+str(mode))
                elif mode!=str(mode).strip().upper():
                    canonical=str(mode).strip().upper();props[mode_field]=canonical
                    coordinate_evidence.append(dict(layer=layer,code=code,field=mode_field,value=canonical,
                        basis='SOURCE_ENUM_NORMALIZATION',rule_id='SUPPORTED_INSTALLATION_CANONICAL_FORM',
                        source_refs=['GENERIC_PROJECT_INPUT:'+project_id,'SOURCE_OBJECT:'+layer+':'+str(code)],
                        source_value=mode,confidence=1.,scope='OBJECT',review_status='DETERMINISTIC_TEXT_NORMALIZATION'))
            try:
                geometry=shape(feature['geometry'])
                if geometry.is_empty or not geometry.is_valid:raise ValueError('INVALID')
                expected='Point' if layer in LAYERS[:4]else 'LineString' if layer in LAYERS[4:6]else 'Polygon'
                if geometry.geom_type!=expected:raise ValueError('GEOMETRY_TYPE')
                geometry=transform(to_wgs,geometry)
                if geometry.geom_type=='Point':
                    for field,value in zip(('X','Y'),geometry.coords[0][:2]):
                        if field not in schema[layer]:continue
                        source_value=props.get(field);props[field]=value
                        coordinate_evidence.append(dict(layer=layer,code=code,field=field,value=value,
                            basis='DERIVED_WGS84_COORDINATE',rule_id='SOURCE_POINT_REPROJECTED_TO_WGS84',
                            source_refs=['GENERIC_PROJECT_INPUT:'+project_id,'SOURCE_OBJECT:'+layer+':'+str(code)],
                            source_crs=source_crs.to_string(),source_value=source_value,confidence=1.,
                            scope='OBJECT',review_status='DERIVED_FROM_FIXED_SOURCE_GEOMETRY'))
                original['layers'][layer].append(dict(type='Feature',geometry=mapping(geometry),properties=props))
            except Exception as error:issues.append('SOURCE_GEOMETRY:'+layer+':'+str(code)+':'+str(error))
        codes=[f['properties']['CODE'] for f in original['layers'][layer]]
        if len(set(codes))!=len(codes):issues.append('SOURCE_DUPLICATE_CODE:'+layer)
    evidence={}
    source_index={(layer,f['properties']['CODE']):f for layer,rows in original['layers'].items()for f in rows}
    for incoming in request.get('field_evidence',[]):
        if not isinstance(incoming,dict):continue
        layer=incoming.get('layer');code=incoming.get('code');field=aliases.get(incoming.get('field'),incoming.get('field'))
        row=source_index.get((layer,code))
        if row is None or field not in schema[layer]:continue
        try:value=_number(incoming.get('value'),schema[layer][field]['type'])
        except (ValueError,TypeError):continue
        if value!=row['properties'][field]:continue
        event=deepcopy(incoming);event.update(field=field,value=value)
        if value!=incoming.get('value'):event['raw_value']=incoming.get('value')
        evidence[layer,code,field]=event
    for event in coordinate_evidence:evidence[event['layer'],event['code'],event['field']]=event
    for (layer,code),row in source_index.items():
        for field,value in row['properties'].items():
            if value is None or (layer,code,field)in evidence:continue
            evidence[layer,code,field]=dict(layer=layer,code=code,field=field,value=value,
                basis='SOURCE_IMPORTED_ATTRIBUTE',rule_id='EXPLICIT_STANDARD_GIS_INPUT',
                source_refs=['GENERIC_PROJECT_INPUT:'+project_id,'SOURCE_OBJECT:'+layer+':'+str(code)],
                confidence=1.,scope='OBJECT',review_status='IMPORTED_NOT_FIELD_VERIFIED')
    original['field_evidence']=list(evidence.values())
    for layer in ['SITE','BOITE','IMB']:
        if not original['layers'][layer]:issues.append('SOURCE_LAYER_REQUIRED:'+layer)
    sites={f['properties']['CODE']:f for f in original['layers']['SITE']}
    imbs={f['properties']['CODE']:f for f in original['layers']['IMB']}
    boxes={f['properties']['CODE']:f for f in original['layers']['BOITE'] if f['properties']['TYPE']=='PBO'}
    pms={code:f for code,f in sites.items()if f['properties']['TYPE']=='PM'}
    if not pms:issues.append('PM_SOURCE_REQUIRED')
    if not boxes:issues.append('PBO_SOURCE_REQUIRED')
    for code,row in imbs.items():
        units=row['properties']['NB_LOC_TOT']
        if type(units)is not int or units<=0:issues.append('IMB_DEMAND_REQUIRED:'+str(code))
    try:
        metric=CRS.from_user_input(request['metric_crs'])if request.get('metric_crs')else None
        if metric is None:
            points=unary_union([shape(f['geometry'])for f in original['layers']['SITE']])
            if points.is_empty:raise ValueError('NO_POSITION')
            lon,lat=points.centroid.coords[0];metric=CRS.from_epsg((32600 if lat>=0 else 32700)+min(60,max(1,int((lon+180)//6)+1)))
        if not metric.is_projected or any(abs(a.unit_conversion_factor-1.)>1e-9 for a in metric.axis_info[:2]):raise ValueError('PROJECTED_METRES_REQUIRED')
    except Exception as error:issues.append('METRIC_CRS:'+str(error));metric=CRS.from_epsg(32629)
    metric_name=metric.to_string();project=Transformer.from_crs(4326,metric,always_xy=True).transform
    surface_request=request.get('surfaces',{});surface_crs=surface_request.get('crs',source_crs.to_string())
    try:surface_project=Transformer.from_crs(surface_crs,metric,always_xy=True).transform
    except Exception:issues.append('SURFACE_CRS_REQUIRED');surface_project=lambda x,y:(x,y)
    surface_layers={}
    for name in ['buildings','roads','design_scope','unknown_ground','obstacles_static','routing_surface_candidates','passage_add_candidates','passage_blocks','shared_boundary_source_roofs','shared_boundary_corridors']:
        surface_layers[name]=[]
        for f in features(surface_request.get('layers',{}).get(name,[])):
            try:
                geometry=transform(surface_project,shape(f['geometry']))
                if geometry.is_empty or not geometry.is_valid:raise ValueError('INVALID')
                if name in {'passage_add_candidates','passage_blocks','shared_boundary_corridors'}:
                    if geometry.geom_type!='LineString' or not geometry.is_simple:raise ValueError('SIMPLE_LINE_REQUIRED')
                elif geometry.geom_type not in {'Polygon','MultiPolygon'}:raise ValueError('POLYGON_REQUIRED')
                row=deepcopy(f);row['geometry']=mapping(geometry);row.setdefault('properties',{});surface_layers[name].append(row)
            except Exception as error:issues.append('SURFACE_GEOMETRY:'+name+':'+str(error))
    if not surface_layers['buildings']:issues.append('BUILDING_FOOTPRINTS_REQUIRED')
    if not surface_layers['design_scope']:issues.append('DESIGN_SCOPE_REQUIRED')
    if not surface_layers['roads'] and settings.get('no_roads_confirmed') is not True:issues.append('NO_ROADS_DECLARATION_REQUIRED')
    faces={}
    for row in surface_layers['buildings']:
        code=row['properties'].get('CODE')
        if code not in imbs:
            contained=[c for c,f in imbs.items()if shape(row['geometry']).covers(transform(project,shape(f['geometry'])))]
            if len(contained)==1:code=contained[0];row['properties']['CODE']=code;row['properties']['identity_basis']='UNIQUE_SOURCE_IMB_CONTAINMENT'
            else:issues.append('BUILDING_IMB_IDENTITY:'+str(code));continue
        if code in faces:issues.append('BUILDING_DUPLICATE_OWNER:'+str(code))
        faces[code]=shape(row['geometry'])
    if set(faces)!=set(imbs):issues.append('BUILDING_IMB_COVERAGE:'+str(sorted(set(imbs)-set(faces))))
    items=list(faces.items())
    for i,(code,face)in enumerate(items):
        for other,geometry in items[i+1:]:
            if face.intersection(geometry).area>1e-8:issues.append('BUILDING_OVERLAP:'+code+':'+other)
    scope=unary_union([shape(f['geometry'])for f in surface_layers['design_scope']])
    unknown=unary_union([shape(f['geometry'])for f in surface_layers['unknown_ground']])
    if not scope.is_empty and scope.geom_type!='Polygon':issues.append('DESIGN_SCOPE_SINGLE_CONTIGUOUS_POLYGON_REQUIRED')
    for layer,rows in [('SITE',sites),('IMB',imbs),('PBO',boxes)]:
        for code,feature in rows.items():
            point=transform(project,shape(feature['geometry']))
            if not scope.is_empty and not scope.buffer(.001).covers(point):issues.append('FIXED_POINT_OUTSIDE_SCOPE:'+layer+':'+code)
            if unknown.covers(point):issues.append('FIXED_POINT_IN_UNKNOWN_GROUND:'+layer+':'+code)
    by_imb=defaultdict(list);used=Counter();assignments={}
    bindings=deepcopy(request.get('service_bindings',[]))
    if not bindings:
        for code,row in imbs.items():
            box=row['properties'].get('BPE_CODE')
            if box in boxes:bindings.append(dict(imb_code=code,pbo_code=box,is_entry=True,basis='EXPLICIT_SOURCE_IMB_BPE_CODE'))
    for binding in bindings:
        imb=binding.get('imb_code',binding.get('premise_code'));box=binding.get('pbo_code')
        if imb not in imbs or box not in boxes:issues.append('SERVICE_REFERENCE:'+str((imb,box)));continue
        pm=binding.get('pm_code')or boxes[box]['properties'].get('REF_PM')
        if not pm and len(pms)==1:pm=next(iter(pms))
        if pm not in pms:issues.append('PM_ASSIGNMENT_REQUIRED:'+str(imb))
        if imb in assignments and assignments[imb]!=pm:issues.append('PM_ASSIGNMENT_CONFLICT:'+str(imb))
        assignments[imb]=pm;binding.update(imb_code=imb,pbo_code=box,pm_code=pm)
        by_imb[imb].append(binding);used[box]+=1
    for code in boxes:
        if not used[code]:issues.append('PBO_UNASSIGNED:'+code)
        elif used[code]>1:issues.append('SHARED_SERVICE_BOX_REQUIRES_HOMEPASS_CONTRACT:'+code)
    for code in imbs:
        if not by_imb[code]:issues.append('IMB_SERVICE_BINDING_REQUIRED:'+code)
    for code in pms:
        if code not in set(assignments.values()):issues.append('PM_WITHOUT_ASSIGNED_DEMAND:'+code)
    from generic_upstream_contract import resolve_upstream_plan
    try:resolve_upstream_plan(dict(settings=settings,original=original,root_assignments=assignments))
    except (ValueError,TypeError,KeyError)as error:issues.append(str(error))
    try:prices=_prices(settings)
    except (ValueError,TypeError)as error:issues.append(str(error));prices=deepcopy(DEFAULT_PRICES)
    models={}
    for code,rels in by_imb.items():
        units=imbs[code]['properties']['NB_LOC_TOT']
        if type(units)is not int or units<=0:continue
        entries=[r for r in rels if r.get('is_entry')is True]
        if not entries:
            anchor=imbs[code]['properties'].get('BPE_CODE');entries=[r for r in rels if r['pbo_code']==anchor]
        if not entries and len(rels)==1:entries=rels[:]
        if len(entries)!=1:issues.append('ENTRY_PBO_SELECTION_REQUIRED:'+code);continue
        ordered=[entries[0],*[r for r in rels if r is not entries[0]]]
        explicit=[r.get('allocated_units')for r in ordered]
        if any(v is not None and (type(v)is not int or v<=0)for v in explicit):
            issues.append('DEMAND_ALLOCATION_POSITIVE_INTEGER:'+code);continue
        missing=[i for i,v in enumerate(explicit)if v is None]
        remainder=units-sum(v for v in explicit if v is not None)
        if remainder<len(missing) or not missing and remainder!=0:
            issues.append('DEMAND_ALLOCATION_INCOMPLETE:'+code);continue
        allocation=explicit[:]
        for order,index in enumerate(missing):
            allocation[index]=remainder//len(missing)+(order<remainder%len(missing))
        if sum(allocation)!=units or any(v<=0 for v in allocation):issues.append('DEMAND_ALLOCATION_INCOMPLETE:'+code);continue
        slots=[]
        for row,demand in zip(ordered,allocation):
            source=boxes[row['pbo_code']];catalog=sorted(int(k)for k in prices['pbo'])
            capacity=next((c for c in catalog if c>=demand),None)
            if capacity is None:issues.append('PBO_CATALOG_CAPACITY:'+row['pbo_code']);continue
            slots.append(dict(source_pbo_codes=[row['pbo_code']],units=demand,capacity=capacity,
                              geometry=mapping(transform(project,shape(source['geometry'])))))
        if len(slots)!=len(ordered):continue
        models[code]=dict(entry_node='entry:'+code,units=units,ports=sum(s['capacity']for s in slots),slots=slots,
            source_pbo_codes=[r['pbo_code']for r in ordered],riser_geometries=[],pm_code=assignments.get(code),
            owned_roof_indices=[list(faces).index(code)]if code in faces else [],
            layout_kind='EXPLICIT_SOURCE_RELATIONSHIPS_SYSTEM_RESOURCE_DESIGN',whole_building_riser_assumption=False)
    hard=unary_union([*faces.values(),*[shape(r['geometry'])for r in surface_layers['obstacles_static']]])
    free=scope.difference(hard).difference(unknown)
    declared_candidates=surface_layers['routing_surface_candidates']
    if features(surface_request.get('layers',{}).get('routing_surface_candidates',[])):
        # A frozen or reviewed candidate set is an upper bound, not permission
        # to reopen the rest of the planning scope as traversable ground.
        declared=unary_union([shape(row['geometry'])for row in declared_candidates])
        free=free.intersection(declared)
        if len(declared_candidates)==1:
            candidate=deepcopy(declared_candidates[0])
        else:
            candidate=dict(properties=dict(CODE='DECLARED_ROUTING_CANDIDATES',
                basis='UNION_OF_EXPLICIT_SOURCE_ROUTING_CANDIDATES'))
        candidate['geometry']=mapping(free)
        candidate.setdefault('properties',{}).update(
            clipping_basis='EXPLICIT_CANDIDATES_INTERSECT_SCOPE_MINUS_BUILDINGS_OBSTACLES_AND_UNKNOWNS',
            source_candidate_metadata=[{key:deepcopy(value)for key,value in row.items()if key!='geometry'}
                for row in declared_candidates],source_candidate_crs=surface_crs)
    else:
        candidate=dict(geometry=mapping(free),properties=dict(CODE='DECLARED_OTHER_TRAVERSABLE_GROUND',
            basis='USER_REVIEWED_INPUT_SCOPE_MINUS_BUILDINGS_AND_UNKNOWNS'))
    surface_layers['routing_surface_candidates']=[candidate]
    shared_limit=settings.get('maximum_shared_boundary_entries_per_group',2)
    if type(shared_limit)is not int or shared_limit<0:
        issues.append('SHARED_BOUNDARY_ENTRY_LIMIT_NONNEGATIVE_INTEGER_REQUIRED');shared_limit=2
    # Current engineering policy permits at most two non-opening entrances.
    # Legacy three-entry metadata stays in the source request, not permissions.
    shared_limit=min(2,shared_limit)
    surface=dict(crs=metric_name,analysis_crs=metric_name,layers=surface_layers,routing_policy=dict(allow_shared_boundary_entry=settings.get('allow_shared_boundary_entry',False),
        maximum_shared_boundary_entries_per_group=shared_limit,
        building_boundary_tolerance_m=0,ground_boundary_tolerance_m=0,road_boundary_band_m=1.),
        research_limitations=['INPUT_BUILDING_GROUND_FOOTPRINTS_REQUIRE_FIELD_REVIEW','NO_ACTUAL_HEIGHT_INFERRED'],
        three_class_review=dict(status='IMPORTED_REVIEWED_THREE_CLASS_INPUT',actual_field_survey_claimed=False))
    # Explicit linear permissions are re-admitted by the worker. Preserve the
    # original evidence, never manufacture a seam from nearby building faces.
    for key in ['source_ref_base_directory','inline_sources']:
        if key in surface_request:surface[key]=deepcopy(surface_request[key])
    groups=deepcopy(request.get('groups',[]))
    for group in groups:
        members=group.get('buildings',[])
        if not members or any(c not in imbs for c in members):issues.append('GROUP_BUILDING_REFERENCE:'+str(group.get('id')))
        if group.get('region')or group.get('unrestricted_openings'):
            try:
                group_frame=group.get('geometry_crs',surface_crs)
                group_transform=Transformer.from_crs(group_frame,metric,always_xy=True).transform
                if group.get('region'):
                    region=transform(group_transform,shape(group['region']))
                    if region.is_empty or not region.is_valid or region.geom_type!='Polygon':raise ValueError('VALID_GROUP_POLYGON_REQUIRED')
                    group['region']=mapping(region)
                openings=[transform(group_transform,shape(g))for g in group.get('unrestricted_openings',[])]
                if any(g.is_empty or not g.is_valid or g.geom_type not in {'LineString','Polygon'}for g in openings):raise ValueError('VALID_GROUP_OPENING_REQUIRED')
                if 'unrestricted_openings'in group:group['unrestricted_openings']=[mapping(g)for g in openings]
                group['geometry_crs']=metric_name
            except (ValueError,TypeError,KeyError)as error:issues.append('GROUP_GEOMETRY:'+str(group.get('id'))+':'+str(error))
    if any(group.get('entry_count_scope')=='SHARED_NONOPENING'for group in groups)and not issues:
        from generic_group_constraints import derive_visible_openings
        try:groups=derive_visible_openings(surface_layers['buildings'],groups,free)
        except (ValueError,TypeError,KeyError)as error:issues.append('GROUP_VISIBLE_OPENING_DERIVATION:'+str(error))
    inventory=dict(site=len(sites),imb=len(imbs),pbo=len(boxes),households=sum((f['properties']['NB_LOC_TOT']or 0)for f in imbs.values()),
                   pm=len(pms),counts={k:len(v)for k,v in original['layers'].items()})
    issues=list(dict.fromkeys(issues))
    project=dict(format='fiberweave.generic-design-input.v1',project_id=project_id,name=request.get('name',project_id),metric_crs=metric_name,
        original=original,buildings=models,root_assignments=assignments,surfaces=surface,service_bindings=bindings,groups=groups,
        settings=settings,price_catalog=prices,inventory=inventory,blocking_issues=issues,warnings=warnings,
        source_observations_modified=False,automatic_business_assignment_from_nearest=False)
    write(data/'source-request.json',raw);write(data/'project-input.json',project)
    hashes={p.relative_to(data).as_posix():sha(p)for p in data.rglob('*')if p.is_file()}
    manifest=dict(format=FORMAT,solver_kind='GENERIC',project_id=project_id,name=request.get('name',project_id),
        data_directory='data',input_request='data/source-request.json',
        project_data_sha256=hashes,config=dict(generic_input='project-input.json',metric_crs=metric_name,
        surface_model='IMPORTED',allow_shared_boundary_entry=settings.get('allow_shared_boundary_entry',False),
        source_upstream_policy=upstream_policy,plan_nro_upstream=settings.get('plan_nro_upstream',False),
        service_zone_policy=settings['service_zone_policy']))
    write(directory/'project.json',manifest)
    report=directory/'输入核验.html'
    report.write_text('<!doctype html><meta charset="utf-8"><style>body{font:17px/1.8 Microsoft YaHei;margin:35px}li{margin:7px}</style><h1>'+html.escape(str(request.get('name',project_id)))+' 输入核验</h1><p>'+html.escape(str(inventory))+'</p><p>坐标系：'+html.escape(metric_name)+'</p><h2>'+('待补充输入'if issues else '输入已就绪')+'</h2><ul>'+''.join('<li>'+html.escape(str(i))+'</li>'for i in issues)+'</ul><p>需求、归属及固定位置取自导入记录或工程人员明确确认。生成路径及概算均为研究设计候选，未确认高度、材料和许可保持待核。</p>','utf8')
    result=dict(status='BLOCKED'if issues else 'READY',manifest_path=str(directory/'project.json'),input_path=str(data/'project-input.json'),
                report_path=str(report),inventory=inventory,blocking_issues=issues,warnings=warnings,project_id=project_id)
    write(directory/'import-result.json',result)
    return result
