"""Formal priced NRO-to-PM parallel bundles; no source or route permission edits."""
from collections import Counter
from copy import deepcopy
from functools import reduce
from math import gcd,ceil,isfinite
import hashlib
import json

from pyproj import CRS,Transformer
from shapely.geometry import Point,LineString,mapping,shape
from shapely.ops import transform,unary_union,substring

FORMAT='fiberweave.generated-upstream.v1'
TRANSPORT_CAPACITIES=frozenset((12,24,48,72,144,288))
PENDING=('nro_hardware','pm_incoming_ports','nro_expansion_equipment_and_cost')


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8')).hexdigest()


def _prices(catalog):
    values={int(k):v for k,v in catalog.get('cable',{}).items()if str(k)!='1'}
    if not values or set(values)-TRANSPORT_CAPACITIES or any(type(v)not in(int,float)or not isfinite(v)or v<=0 for v in values.values()):
        raise ValueError('UPSTREAM_CABLE_CATALOG')
    return values


def bundle_options(demand,catalog,*,maximum_options=8):
    """Finite nonredundant catalogue multisets, retaining both objective winners."""
    if type(demand)is not int or demand<=0:raise ValueError('UPSTREAM_DEMAND')
    prices=_prices(catalog);caps=sorted(prices);unit=reduce(gcd,caps)
    stop=ceil(demand/unit)+max(caps)//unit
    # For each total/count retain its cheapest actual multiset. All objective
    # minima survive this dominance rule; no imaginary high-capacity product.
    states={(0,0):((),)}
    for total in range(stop):
        for (known,count),variants in list(states.items()):
            if known!=total:continue
            for combo in variants:
                for cap in caps:
                    target=total+cap//unit
                    if target>=stop:continue
                    candidate=tuple(sorted((*combo,cap)));key=(target,count+1)
                    alternatives={*states.get(key,()),candidate}
                    cheapest=min(alternatives,key=lambda c:(sum(prices[v]for v in c),c))
                    deterministic=min(alternatives)
                    states[key]=tuple(sorted({cheapest,deterministic}))
    choices=[]
    for (total,count),variants in states.items():
        for combo in variants:
            if not combo or total*unit<demand or total*unit-min(combo)>=demand:continue
            choices.append(dict(capacities=list(combo),total_capacity=total*unit,cable_count=count,
                required_fibres=demand,unit_price_per_m=sum(prices[c]for c in combo),currency=catalog['currency']))
    if not choices:raise ValueError('UPSTREAM_CABLE_CATALOG_INSUFFICIENT')
    by_cost=sorted(choices,key=lambda r:(r['unit_price_per_m'],r['cable_count'],r['total_capacity'],r['capacities']))
    by_length=sorted(choices,key=lambda r:(r['cable_count'],r['total_capacity'],r['capacities']))
    result=[];seen=set()
    for row in [by_cost[0],by_length[0],*by_cost,*by_length]:
        key=tuple(row['capacities'])
        if key not in seen:result.append(row);seen.add(key)
        if len(result)>=maximum_options:break
    return result


def pm_upstream_requirements(package):
    pms={r['properties']['CODE']for r in package['layers']['SITE']if r['properties']['TYPE']=='PM'}
    result=dict.fromkeys(sorted(pms),0)
    for row in package['layers']['BOITE']:
        p=row['properties']
        if p['TYPE']!='PBO':continue
        if p.get('REF_PM')not in pms or type(p.get('CAPACITE'))is not int or p['CAPACITE']<=0:raise ValueError('UPSTREAM_PBO_OWNERSHIP_OR_CAPACITY')
        result[p['REF_PM']]+=p['CAPACITE']
    if not result or any(v<=0 for v in result.values()):raise ValueError('UPSTREAM_PM_DEMAND')
    return result


def _index(package):return {layer:{r['properties']['CODE']:r for r in rows}for layer,rows in package['layers'].items()}


def _cable_without_carrier(row):
    value=deepcopy(row);value['properties'].pop('CODE_INFRA',None);return value


def _zone_nonzone_digest(package):
    return _digest(dict(layers={key:rows for key,rows in package['layers'].items()if key not in ('ZPM','ZNRO')},
        relationships=package['relationships'],association_expectations=package['association_expectations']))


def _finalize_zone_transaction(package,callback,engine):
    nonzone=_zone_nonzone_digest(package);source_znro=_digest(package.get('design_scope',{}).get('source_znro',[]))
    before_contract=_digest(package['planned_upstream_contract']);before_znro=_digest(package['layers']['ZNRO'])
    output,audit=callback(package)
    if _zone_nonzone_digest(output)!=nonzone:raise ValueError('UPSTREAM_ZONE_CALLBACK_NON_ZONE_CHANGED')
    if _digest(output.get('design_scope',{}).get('source_znro',[]))!=source_znro:raise ValueError('UPSTREAM_SOURCE_ZNRO_CHANGED')
    if _digest(output.get('planned_upstream_contract'))!=before_contract:raise ValueError('UPSTREAM_ZONE_CALLBACK_CONTRACT_CHANGED')
    changed_znro=_digest(output['layers']['ZNRO'])!=before_znro
    closed=output.get('service_zone_design',{}).get('policy')=='CONTIGUOUS_CLOSED_REGION'
    if (changed_znro or closed) and (not closed or
            output.get('service_zone_update_transaction',{}).get('allowed_changed_layers')!=['ZPM','ZNRO']):
        raise ValueError('UPSTREAM_FORMAL_ZONE_UPDATE_NOT_DECLARED')
    checked=engine('design_service_zones').validate_service_zones(output)
    if checked.get('status')!='PASS':raise ValueError('UPSTREAM_FINAL_ZONE_NOT_VALID')
    if changed_znro:
        contract=output['planned_upstream_contract']
        contract['protected_existing_rows']['ZNRO']={row['properties']['CODE']:_digest(row)for row in output['layers']['ZNRO']}
        contract['formal_zone_update_transaction']=dict(allowed_changed_layers=['ZPM','ZNRO'],strict_zone_validation='PASS',
            six_non_zone_layers_relationships_associations_sha256=nonzone,source_znro_sha256=source_znro,
            previous_formal_znro_sha256=before_znro,current_formal_znro_sha256=_digest(output['layers']['ZNRO']))
    return output,audit


def _split_pull_spans(package,metric,max_span):
    project=Transformer.from_crs(package['crs'],metric,always_xy=True).transform
    back=Transformer.from_crs(metric,package['crs'],always_xy=True).transform
    old=_index(package);replacements={};rows=[];created=[]
    def support(point):
        for row in package['layers']['PTECH']:
            if point.distance(transform(project,shape(row['geometry'])))<=1e-7:return row['properties']['CODE']
        code='UP-CHA-'+_digest(mapping(point))[:12].upper();geo=transform(back,point)
        props=dict.fromkeys(package['schema']['PTECH']);props.update(CODE=code,NOM=code,TYPE='CHAMBRE',NB_BOITIERS=0,
            STATUT='EN PROJET',X=geo.x,Y=geo.y,COMMENT='PROPOSED_UPSTREAM_PULL;NO_OPTICAL_SPLICE')
        package['layers']['PTECH'].append(dict(geometry=mapping(geo),properties=props));created.append(code)
        return code
    for row in package['layers']['INFRASTRUCTURE']:
        p=row['properties'];line=transform(project,shape(row['geometry']))
        if p['TYPE']!='SOUTERRAIN'or line.length<=max_span+1e-7:rows.append(row);continue
        count=ceil((line.length-1e-7)/max_span);codes=[]
        points=[p['ORIGINE'],*(support(line.interpolate(line.length*i/count))for i in range(1,count)),p['EXTREMITE']]
        point_index={r['properties']['CODE']:r for r in package['layers']['PTECH']}
        for i in range(count):
            piece=substring(line,line.length*i/count,line.length*(i+1)/count);geo=transform(back,piece);xy=list(geo.coords)
            xy[0]=tuple(shape(point_index[points[i]]['geometry']).coords[0]);xy[-1]=tuple(shape(point_index[points[i+1]]['geometry']).coords[0]);geo=LineString(xy)
            code='UP-SPN-'+_digest([p['CODE'],i])[:12].upper();codes.append(code)
            new=deepcopy(row);new['geometry']=mapping(geo);new['properties'].update(CODE=code,NOM=code,
                ORIGINE=points[i],EXTREMITE=points[i+1],LONGUEUR=transform(project,geo).length)
            rows.append(new)
        replacements[p['CODE']]=codes
    for cable in package['layers']['CABLE']:
        code=cable['properties']['CODE'];keys=[];current=Point(transform(project,shape(cable['geometry'])).coords[0])
        for key in package['association_expectations']['cable_paths'][code]:
            line=transform(project,shape(old['INFRASTRUCTURE'][key]['geometry']))
            reverse=current.distance(Point(line.coords[-1]))<current.distance(Point(line.coords[0]))
            keys.extend(reversed(replacements[key])if reverse and key in replacements else replacements.get(key,[key]))
            current=Point(line.coords[0]if reverse else line.coords[-1])
        package['association_expectations']['cable_paths'][code]=keys
        cable['properties']['CODE_INFRA']=keys[0]if len(keys)==1 else None
    package['layers']['INFRASTRUCTURE']=rows
    return dict(max_pull_span_m=max_span,added_pull_chambers=created,split_carriers=replacements,optical_splices_created=False)


def _physical_transaction(out,before,contract,engine,*,building_roofs=()):
    """One physical carrier per shared trench, while optical lines stay fixed."""
    old=_index(before);new_cables=set(contract['generated_codes']['CABLE'])
    saved={r['properties']['CODE']:(deepcopy(r['geometry']),r['properties']['LONGUEUR'])for r in out['layers']['CABLE']}
    source_mapping=_digest(out.get('source_infrastructure_carrier_mapping'))
    # Generated cables have not yet acquired converged business roles. This
    # keeps the legacy physical normalizer from labelling proposals as survey.
    for row in out['layers']['CABLE']:
        if row['properties']['CODE']in new_cables:row['properties']['TYPE_CABLE']=None
    audit=engine('full_service_geometry').node_underground(out,building_roofs=building_roofs)
    span=out.get('physical_design',{}).get('policy',{}).get('max_pull_span_m',out.get('physical_design',{}).get('policy',{}).get('max_span_m',100.))
    if type(span)not in(int,float)or not isfinite(span)or span<=0:raise ValueError('UPSTREAM_PULL_SPAN_POLICY')
    contract['max_pull_span_m']=span
    audit['pull_span_review']=_split_pull_spans(out,contract['metric_crs'],span)
    if _digest(out.get('source_infrastructure_carrier_mapping'))!=source_mapping:raise ValueError('UPSTREAM_SOURCE_MAPPING_WOULD_CHANGE')
    for row in out['layers']['CABLE']:
        geometry,length=saved[row['properties']['CODE']];row['geometry']=geometry;row['properties']['LONGUEUR']=length
    index=_index(out)
    for layer in ('SITE','BOITE','IMB','ZNRO','PTECH'):
        for code,row in old[layer].items():
            if code not in index[layer]or _digest(row)!=_digest(index[layer][code]):raise ValueError('UPSTREAM_FIXED_ASSET_CHANGED:'+layer+':'+code)
    for code,row in old['CABLE'].items():
        if _digest(_cable_without_carrier(row))!=_digest(_cable_without_carrier(index['CABLE'][code])):raise ValueError('UPSTREAM_DOWNSTREAM_CABLE_CHANGED:'+code)
    for link in before.get('fixed_indoor_contract',{}).get('links',[]):
        for layer,codes in (('INFRASTRUCTURE',[link['carrier_code']]),('CABLE',link['member_codes'])):
            for code in codes:
                if code not in index[layer]or _digest(index[layer][code])!=_digest(old[layer][code]):raise ValueError('UPSTREAM_FIXED_INDOOR_CHANGED:'+code)
    paths=out['association_expectations']['cable_paths']
    out['relationships']['cable_infrastructure']=[dict(cable_code=code,infrastructure_code=infra,order=i)for code,keys in paths.items()for i,infra in enumerate(keys)]
    known={(r['layer'],r['code'])for r in out['relationships']['model_codes']}
    out['relationships']['model_codes']=[r for r in out['relationships']['model_codes']if r['code']in index.get(r['layer'],{})]
    for layer in ('PTECH','INFRASTRUCTURE'):
        for code in index[layer]:
            if (layer,code)not in known:out['relationships']['model_codes'].append(dict(layer=layer,code=code,model_id='GENERATED_PHYSICAL_RENODE:'+code))
    for layer in ('PTECH','INFRASTRUCTURE'):
        contract['generated_codes'][layer]=sorted(set(index[layer])-set(old[layer]))
    contract['protected_existing_rows']={layer:{code:_digest(index[layer][code])for code in rows if code in index[layer]}
        for layer,rows in old.items()if layer!='ZPM'}
    contract['protected_cable_paths']={code:deepcopy(paths[code])for code in old['CABLE']}
    contract['protected_original_cables']={code:_digest(_cable_without_carrier(row))for code,row in old['CABLE'].items()}
    for group in contract['parallel_groups'].values():group['infrastructure_codes']=deepcopy(paths[group['cable_codes'][0]])
    project=Transformer.from_crs(before['crs'],contract['metric_crs'],always_xy=True).transform
    carrier_mapping={}
    for code,row in old['INFRASTRUCTURE'].items():
        if row['properties']['TYPE']!='SOUTERRAIN':continue
        line=transform(project,shape(row['geometry']));replacements=[]
        for key,new in index['INFRASTRUCTURE'].items():
            if new['properties']['TYPE']!='SOUTERRAIN':continue
            g=transform(project,shape(new['geometry']))
            if line.buffer(.0001).covers(g)and line.intersection(g.buffer(.0001)).length>.0001:replacements.append(key)
        cover=unary_union([transform(project,shape(index['INFRASTRUCTURE'][key]['geometry']))for key in replacements])
        if not replacements or not cover.buffer(.0001).covers(line)or not line.buffer(.0001).covers(cover):raise ValueError('UPSTREAM_DOWNSTREAM_CARRIER_COVERAGE:'+code)
        carrier_mapping[code]=dict(replacement_codes=replacements,basis='GENERATED_DOWNSTREAM_CARRIER_RENODED_NOT_SOURCE',geometry_preserved_as_union=True)
    contract['physical_update_transaction']=dict(old_cable_geometry_and_length_unchanged=True,fixed_site_box_premise_indoor_unchanged=True,
        carrier_mapping=carrier_mapping,physical_audit=audit,source_observation_claimed=False)


def validate_upstream_package(package):
    contract=package.get('planned_upstream_contract')
    if contract is None:return dict(status='NOT_PLANNED',cable_capacity_metadata={})
    if contract.get('format')!=FORMAT:raise ValueError('UPSTREAM_CONTRACT_FORMAT')
    crs=CRS(contract['metric_crs'])
    if not crs.is_projected or any(abs(a.unit_conversion_factor-1)>1e-12 for a in crs.axis_info):raise ValueError('UPSTREAM_METRIC_CRS')
    project=Transformer.from_crs(package['crs'],crs,always_xy=True).transform
    index=_index(package);required=pm_upstream_requirements(package)
    policy=package.get('physical_design',{}).get('policy',{})
    span=policy.get('max_pull_span_m',policy.get('max_span_m',100.))
    if contract.get('max_pull_span_m')!=span:raise ValueError('UPSTREAM_PULL_SPAN_POLICY_CHANGED')
    for row in index['INFRASTRUCTURE'].values():
        if row['properties']['TYPE']=='SOUTERRAIN'and transform(project,shape(row['geometry'])).length>span+1e-7:raise ValueError('UPSTREAM_MAX_PULL_SPAN')
    if contract['requirements']!=required:raise ValueError('UPSTREAM_DEMAND_CHANGED')
    for layer,rows in contract['protected_existing_rows'].items():
        if set(index[layer])!=set(rows)|set(contract['generated_codes'].get(layer,[])):raise ValueError('UPSTREAM_UNTRACKED_ASSET:'+layer)
        for code,digest in rows.items():
            if code not in index[layer]or _digest(index[layer][code])!=digest:raise ValueError('UPSTREAM_PROTECTED_DOWNSTREAM_CHANGED:'+layer+':'+code)
    if _digest(package.get('source_upstream_context'))!=contract['source_context_sha256']:raise ValueError('UPSTREAM_SOURCE_CONTEXT_CHANGED')
    if _digest(package.get('design_scope',{}).get('source_znro',[]))!=contract.get('source_znro_sha256'):raise ValueError('UPSTREAM_SOURCE_ZNRO_CHANGED')
    if package['relationships']['premise_pbo']!=contract['protected_premise_pbo']:raise ValueError('UPSTREAM_DEMAND_RELATION_CHANGED')
    for code,path in contract['protected_cable_paths'].items():
        if package['association_expectations']['cable_paths'].get(code)!=path:raise ValueError('UPSTREAM_OLD_CARRIER_PATH_CHANGED')
    for code,digest in contract.get('protected_original_cables',{}).items():
        if _digest(_cable_without_carrier(index['CABLE'][code]))!=digest:raise ValueError('UPSTREAM_OLD_CABLE_CHANGED')
    seen=set();owners=set();metadata={};prices=contract['catalogue_cable_unit_prices']
    for group_id,group in contract['parallel_groups'].items():
        pm,nro=group['pm_code'],group['nro_code'];codes=group['cable_codes']
        if pm in owners or pm not in required or group['required_fibres']!=required[pm]or not codes:raise ValueError('UPSTREAM_GROUP_MEMBERSHIP')
        owners.add(pm)
        if nro not in index['SITE']or index['SITE'][nro]['properties']['TYPE']!='NRO':raise ValueError('UPSTREAM_NRO_REFERENCE')
        if pm not in index['SITE']or index['SITE'][pm]['properties']['TYPE']!='PM':raise ValueError('UPSTREAM_PM_REFERENCE')
        line=transform(project,shape(group['geometry']))
        if line.geom_type!='LineString'or line.is_empty or not line.is_simple:raise ValueError('UPSTREAM_PATH_GEOMETRY')
        for position,code in ((0,nro),(-1,pm)):
            if Point(line.coords[position]).distance(transform(project,shape(index['SITE'][code]['geometry'])))>1e-7:raise ValueError('UPSTREAM_FIXED_ENDPOINT')
        for code,row in index['SITE'].items():
            if row['properties']['TYPE']=='PM'and code!=pm and line.distance(transform(project,shape(row['geometry'])))<=1e-7:raise ValueError('UPSTREAM_OTHER_PM_TRANSIT')
        path=group['infrastructure_codes'];cover=[]
        if not path or len(path)!=len(set(path)):raise ValueError('UPSTREAM_CARRIER_PATH')
        current=Point(line.coords[0])
        for infra in path:
            if infra not in index['INFRASTRUCTURE']:raise ValueError('UPSTREAM_CARRIER_REFERENCE')
            ir=index['INFRASTRUCTURE'][infra];ip=ir['properties'];ig=transform(project,shape(ir['geometry']))
            if ig.length>contract['max_pull_span_m']+1e-7:raise ValueError('UPSTREAM_MAX_PULL_SPAN')
            if ip['TYPE']!='SOUTERRAIN'or ip['ORIGINE']not in index['PTECH']or ip['EXTREMITE']not in index['PTECH']:raise ValueError('UPSTREAM_CARRIER_ENDPOINT')
            for position,pt in ((0,ip['ORIGINE']),(-1,ip['EXTREMITE'])):
                if Point(ig.coords[position]).distance(transform(project,shape(index['PTECH'][pt]['geometry'])))>1e-7:raise ValueError('UPSTREAM_CARRIER_ENDPOINT_GEOMETRY')
            if current.distance(Point(ig.coords[0]))<=1e-7:current=Point(ig.coords[-1])
            elif current.distance(Point(ig.coords[-1]))<=1e-7:current=Point(ig.coords[0])
            else:raise ValueError('UPSTREAM_CARRIER_ORDER_OR_CONTINUITY')
            cover.append(ig)
        if current.distance(Point(line.coords[-1]))>1e-7:raise ValueError('UPSTREAM_CARRIER_END')
        union=unary_union(cover)
        if not union.buffer(.001).covers(line)or not line.buffer(.001).covers(union):raise ValueError('UPSTREAM_CARRIER_COVERAGE')
        capacities=[];allocation=group['allocated_required_fibres']
        if set(allocation)!=set(codes)or sum(allocation.values())!=required[pm]:raise ValueError('UPSTREAM_ALLOCATION_CONSERVATION')
        for code in codes:
            if code in seen or code not in index['CABLE']:raise ValueError('UPSTREAM_GROUP_MEMBERSHIP')
            seen.add(code);row=index['CABLE'][code];p=row['properties'];cap=p['CAPACITE']
            if cap not in TRANSPORT_CAPACITIES or str(cap)not in prices:raise ValueError('UPSTREAM_CABLE_CATALOG')
            if (p['ORIGINE'],p['EXTREMITE'],p['REF_PM'],p['TYPE_CABLE'],p['MODE_POSE'])!=(nro,pm,pm,'TRANSPORT','SOUTERRAIN'):raise ValueError('UPSTREAM_CABLE_ENDPOINT_OR_ROLE')
            if _digest(row['geometry'])!=_digest(group['geometry']):raise ValueError('UPSTREAM_PARALLEL_PATH_CHANGED')
            if package['association_expectations']['cable_paths'].get(code)!=path:raise ValueError('UPSTREAM_PARALLEL_CARRIER_PATH_CHANGED')
            rel=sorted((r['order'],r['infrastructure_code'])for r in package['relationships']['cable_infrastructure']if r['cable_code']==code)
            if rel!=list(enumerate(path)):raise ValueError('UPSTREAM_PARALLEL_RELATION_CHANGED')
            if p['CODE_INFRA']!=(path[0]if len(path)==1 else None):raise ValueError('UPSTREAM_INFRA_SCALAR')
            if abs(p['LONGUEUR']-line.length)>.001:raise ValueError('UPSTREAM_MEASURED_LENGTH')
            minimum=allocation[code]
            if type(minimum)is not int or not 0<minimum<=cap:raise ValueError('UPSTREAM_CAPACITY')
            capacities.append(cap);metadata[code]=dict(parallel_group=group_id,minimum_required_fibres=minimum,upstream_requirement=True)
        if sum(capacities)<required[pm]or sum(capacities)!=group['total_capacity']:raise ValueError('UPSTREAM_CAPACITY')
    expected={r['properties']['CODE']for r in package['layers']['CABLE']if r['properties']['TYPE_CABLE']=='TRANSPORT'}
    if owners!=set(required)or seen!=expected or seen!=set(contract['generated_codes']['CABLE']):raise ValueError('UPSTREAM_GROUP_MEMBERSHIP')
    used_infra={code for group in contract['parallel_groups'].values()for code in group['infrastructure_codes']}
    all_used={code for path in package['association_expectations']['cable_paths'].values()for code in path}
    if not used_infra<=set(index['INFRASTRUCTURE'])or not set(contract['generated_codes']['INFRASTRUCTURE'])<=all_used:raise ValueError('UPSTREAM_UNUSED_INFRASTRUCTURE')
    if contract.get('nro_hardware_availability_verified')is not False or any(row.get('cost')is not None for row in contract['unknown_nro_items']):raise ValueError('UPSTREAM_UNKNOWN_EQUIPMENT_FALSE_CONFIRMATION')
    return dict(status='PASS',requirements=required,cable_capacity_metadata=metadata,
        parallel_groups=len(owners),conservative_basis='SUM_OWNED_PBO_PORTS_NO_ASSUMED_SPLITTING',nro_hardware_availability_verified=False)


def build_upstream_package(package,route_candidate,price_catalog,*,profile,engine,mode='COST',bundle_choice=None,finalize_package=None,building_roofs=()):
    """Validate old seal, append explicit assets, then issue a complete new seal."""
    if package.get('planned_upstream_contract'):raise ValueError('UPSTREAM_ALREADY_PLANNED')
    convergence=engine('design_field_convergence');convergence.validate_field_convergence(package)
    if any(r['properties']['TYPE_CABLE']=='TRANSPORT'for r in package['layers']['CABLE']):raise ValueError('UPSTREAM_EXISTING_TRANSPORT_MUST_BE_SEPARATE_CONTEXT')
    old_quote=engine('full_service_candidates').verify_and_quote(package)
    out=deepcopy(package);index=_index(out);schema=out['schema'];required=pm_upstream_requirements(out)
    metric=route_candidate['metric_crs'];project=Transformer.from_crs(out['crs'],metric,always_xy=True).transform
    back=Transformer.from_crs(metric,out['crs'],always_xy=True).transform
    if set(route_candidate['pm_paths'])!=set(required):raise ValueError('UPSTREAM_ROUTE_PM_COVERAGE')
    if route_candidate.get('geometric_audit',{}).get('status')!='PASS':raise ValueError('UPSTREAM_ROUTE_NOT_ADMITTED')
    prices=_prices(price_catalog);generated={k:[]for k in ('PTECH','INFRASTRUCTURE','CABLE')}
    contract=dict(format=FORMAT,metric_crs=metric,route_candidate_id=route_candidate['candidate_id'],requirements=required,
        protected_existing_rows={layer:{code:_digest(row)for code,row in rows.items()}for layer,rows in index.items()if layer!='ZPM'},
        protected_premise_pbo=deepcopy(out['relationships']['premise_pbo']),protected_cable_paths=deepcopy(out['association_expectations']['cable_paths']),
        source_context_sha256=_digest(out.get('source_upstream_context')),source_znro_sha256=_digest(out.get('design_scope',{}).get('source_znro',[])),generated_codes=generated,parallel_groups={},
        catalogue_cable_unit_prices={str(k):v for k,v in prices.items()},price_catalog_sha256=_digest(price_catalog),currency=price_catalog['currency'],
        conservative_capacity_basis='SUM_OWNED_PBO_PORTS_NO_ASSUMED_SPLITTING',nro_hardware_availability_verified=False,
        unknown_nro_items=[dict(item=item,status='PENDING_REQUIRED_ENGINEERING_REVIEW',cost=None)for item in PENDING],
        status='GENERATED_PLANNED_UPSTREAM_NOT_OBSERVED',shared_civil_does_not_imply_optical_splicing=True)
    def add(layer,code,geometry,**props):
        if code in index[layer]:raise ValueError('UPSTREAM_CODE_COLLISION')
        values=dict.fromkeys(schema[layer]);values.update(CODE=code,NOM=code,**props)
        row=dict(geometry=mapping(geometry),properties=values);out['layers'][layer].append(row);index[layer][code]=row;generated[layer].append(code)
        out['relationships']['model_codes'].append(dict(layer=layer,code=code,model_id='GENERATED_UPSTREAM:'+code))
        return row
    def point_code(point):
        for code,row in index['PTECH'].items():
            if point.distance(transform(project,shape(row['geometry'])))<=1e-7:return code
        geo=transform(back,point);code='UP-CHA-'+_digest(mapping(point))[:12].upper()
        for row in index['SITE'].values():
            if point.distance(transform(project,shape(row['geometry'])))<=1e-7:geo=shape(row['geometry']);break
        add('PTECH',code,geo,TYPE='CHAMBRE',NB_BOITIERS=0,STATUT='EN PROJET',X=geo.x,Y=geo.y,COMMENT='PROPOSED_UPSTREAM;NO_OPTICAL_SPLICE')
        return code
    segment_codes={}
    for segment in route_candidate['physical_segments']:
        edge_id=segment['id'];line=shape(segment['geometry'])
        if edge_id in segment_codes or line.geom_type!='LineString'or line.is_empty or not line.is_simple or line.length<=0 or segment.get('mode','SOUTERRAIN')!='SOUTERRAIN':raise ValueError('UPSTREAM_PHYSICAL_SEGMENT')
        a,b=point_code(Point(line.coords[0])),point_code(Point(line.coords[-1]));geo=transform(back,line)
        xy=list(geo.coords);xy[0]=tuple(shape(index['PTECH'][a]['geometry']).coords[0]);xy[-1]=tuple(shape(index['PTECH'][b]['geometry']).coords[0]);geo=LineString(xy)
        code='UP-INF-'+_digest([route_candidate['candidate_id'],edge_id])[:12].upper()
        add('INFRASTRUCTURE',code,geo,ORIGINE=a,EXTREMITE=b,TYPE='SOUTERRAIN',TYPE_LOG='TRANSPORT',STATUT='EN PROJET',LONGUEUR=transform(project,geo).length,COMMENT='NEW_UPSTREAM_CIVIL;NO_OPTICAL_SPLICE')
        segment_codes[edge_id]=code
    used=set();bundles={}
    for pm,path in sorted(route_candidate['pm_paths'].items()):
        nro=path.get('nro_code',path.get('ref_nro'));line=shape(path['geometry']);geo=transform(back,line)
        if nro not in index['SITE']or index['SITE'][nro]['properties']['TYPE']!='NRO':raise ValueError('UPSTREAM_NRO_REFERENCE')
        xy=list(geo.coords)
        for position,site in ((0,nro),(-1,pm)):
            if Point(line.coords[position]).distance(transform(project,shape(index['SITE'][site]['geometry'])))>1e-7:raise ValueError('UPSTREAM_FIXED_ENDPOINT')
            xy[position]=tuple(shape(index['SITE'][site]['geometry']).coords[0])
        geo=LineString(xy);length=transform(project,geo).length
        options=bundle_options(required[pm],price_catalog)
        chosen=(bundle_choice or{}).get(pm)
        if chosen is not None:
            chosen=next((row for row in options if row['capacities']==sorted(chosen)),None)
            if chosen is None:raise ValueError('UPSTREAM_BUNDLE_CHOICE')
        else:chosen=min(options,key=(lambda r:(r['cable_count'],r['total_capacity'],r['capacities']))if mode=='LENGTH'else(lambda r:(r['unit_price_per_m'],r['cable_count'])))
        bundles[pm]=deepcopy(chosen);group_id='UP-PAR-'+_digest([route_candidate['candidate_id'],nro,pm])[:12].upper()
        infra=[segment_codes[edge]for edge in path['edge_ids']];used.update(path['edge_ids']);codes=[];allocated={};remaining=required[pm]
        for number,capacity in enumerate(chosen['capacities'],1):
            code='UP-CTR-'+_digest([route_candidate['candidate_id'],nro,pm,number])[:12].upper();codes.append(code)
            allocated[code]=min(capacity,remaining);remaining-=allocated[code]
            add('CABLE',code,geo,REF_NRO=index['SITE'][nro]['properties'].get('REF_NRO'),REF_PM=pm,ORIGINE=nro,EXTREMITE=pm,
                TYPE_CABLE='TRANSPORT',MODE_POSE='SOUTERRAIN',CAPACITE=capacity,CODE_INFRA=infra[0]if len(infra)==1 else None,
                NB_FIBRE_UTIL=0,NB_FIBRE_DISP=capacity,STATUT='EN PROJET',TYPE_PROP='CONSTRUCTION',LONGUEUR=length,
                COMMENT='NEW_UPSTREAM;HARDWARE_PENDING')
            out['association_expectations']['cable_paths'][code]=infra
            out['relationships']['cable_infrastructure'].extend(dict(cable_code=code,infrastructure_code=key,order=j)for j,key in enumerate(infra))
        contract['parallel_groups'][group_id]=dict(nro_code=nro,pm_code=pm,required_fibres=required[pm],total_capacity=chosen['total_capacity'],cable_codes=codes,
            allocated_required_fibres=allocated,infrastructure_codes=infra,geometry=mapping(geo))
    if used!=set(segment_codes):raise ValueError('UPSTREAM_UNUSED_PHYSICAL_SEGMENT')
    _physical_transaction(out,package,contract,engine,building_roofs=building_roofs)
    out['planned_upstream_contract']=contract
    pd=out['physical_design'];pd['counts']=dict(Counter(r['properties']['TYPE']for r in out['layers']['PTECH']))
    pd['civil_m']=unary_union([transform(project,shape(r['geometry']))for r in out['layers']['INFRASTRUCTURE']]).length
    out.pop('field_convergence',None);out.pop('quality',None)
    out=convergence.enrich_design_fields(out,profile);convergence.validate_field_convergence(out)
    finalization=None
    if finalize_package is not None:out,finalization=_finalize_zone_transaction(out,finalize_package,engine)
    elif out.get('service_zone_design',{}).get('policy')in ('OWNED_ASSET_FOOTPRINT','CONTIGUOUS_CLOSED_REGION'):raise ValueError('UPSTREAM_OWNED_ZONES_REBUILD_REQUIRED')
    checked=validate_upstream_package(out);quote=engine('full_service_candidates').verify_and_quote(out)
    audit=dict(status='PASS',route_candidate_id=route_candidate['candidate_id'],bundles=bundles,capacity=checked,
        generated_codes=deepcopy(generated),old_field_seal_validated=True,complete_field_evidence_and_new_seal_validated=True,
        old_downstream_total_cost=sum(old_quote['cost_components'].values()),known_total_cost=sum(quote['cost_components'].values()),
        downstream_cost_components=old_quote['cost_components'],full_known_cost_components=quote['cost_components'],
        added_known_cost_components={k:quote['cost_components'][k]-old_quote['cost_components'][k]for k in quote['cost_components']},
        pending_required_items=list(PENDING),unknown_nro_items=deepcopy(contract['unknown_nro_items']),nro_hardware_availability_verified=False,
        finalization=finalization,global_optimum_claimed=False,original_source_context_changed=False)
    return out,audit
