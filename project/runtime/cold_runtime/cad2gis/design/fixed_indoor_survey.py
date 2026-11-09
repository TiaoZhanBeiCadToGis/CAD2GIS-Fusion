"""Configure fibres on source-fixed indoor routes, with no indoor point/route design."""
from .design_metric_context import metric_crs
from collections import Counter
from copy import deepcopy
import math
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform,unary_union
from .eight_layer_output import load_schema
from .design_field_convergence import enrich_design_fields
from .fixed_indoor_contract import choose_cable_bundle,validate_fixed_indoor_contract,normalize_imb_reference_codes,indoor_required_fibres
from .full_service_candidates import CABLE_PRICES,verify_and_quote
from cad2gis.scene.models import fingerprint


def derive_source_terminal_inputs(source,pbo_owners):
    """Configure missing terminal cable inputs on uniquely owned source INF.

    An internal SYSTEM-FROM-INF key identifies a new resource proposal; it is
    never represented as an original surveyed cable. No new route is drawn.
    """
    out=deepcopy(source)
    def props(row):return row.get('properties',row)
    layers=out['layers'];imbs={props(r)['CODE']:r for r in layers['IMB']}
    boxes={props(r)['CODE']:r for r in layers['BOITE'] if props(r).get('TYPE')=='PBO'}
    terminals={props(r).get('EXTREMITE'):props(r).get('CODE_INFRA') for r in layers['CABLE']
        if props(r).get('EXTREMITE') in imbs}
    project=Transformer.from_crs(out['crs'],metric_crs(),always_xy=True).transform
    derived=[];used={props(r)['CODE'] for rows in layers.values() for r in rows}
    for row in layers['INFRASTRUCTURE']:
        inf=props(row);target=inf.get('EXTREMITE')
        if target not in imbs or inf.get('TYPE') not in {'IMMEUBLE','COLONNE MONTANTE','FACADE'}:continue
        if target in terminals:
            if terminals[target]!=inf['CODE']:raise ValueError('SOURCE_TERMINAL_MULTIPLE_CARRIERS:'+target)
            continue
        candidates=[c for c,b in boxes.items() if props(b).get('CODE_PTC')==inf.get('ORIGINE') and pbo_owners.get(c)==target]
        if len(candidates)!=1:raise ValueError('SOURCE_TERMINAL_SUPPORT_OWNERSHIP:'+inf['CODE'])
        start=candidates[0];line=transform(project,shape(row['geometry']))
        a=transform(project,shape(boxes[start]['geometry']));b=transform(project,shape(imbs[target]['geometry']))
        from shapely.geometry import Point
        reversed_order=line.geom_type=='LineString' and Point(line.coords[-1]).distance(a)<=.001 and Point(line.coords[0]).distance(b)<=.001
        if line.geom_type!='LineString' or not line.is_simple or not (reversed_order or Point(line.coords[0]).distance(a)<=.001 and Point(line.coords[-1]).distance(b)<=.001):
            raise ValueError('SOURCE_TERMINAL_ENDPOINT_GEOMETRY:'+inf['CODE'])
        cable_geometry=deepcopy(row['geometry'])
        if reversed_order:cable_geometry['coordinates']=type(cable_geometry['coordinates'])(reversed(cable_geometry['coordinates']))
        key='SYSTEM-FROM-INF:'+inf['CODE']
        if key in used:raise ValueError('SOURCE_TERMINAL_PROPOSAL_ID_COLLISION')
        used.add(key);layers['CABLE'].append(dict(CODE=key,ORIGINE=start,EXTREMITE=target,
            CODE_INFRA=inf['CODE'],MODE_POSE=inf['TYPE'],geometry=cable_geometry,
            _geometry_basis='SOURCE_INFRASTRUCTURE_RESOURCE_DESIGN'))
        terminals[target]=inf['CODE'];derived.append(dict(proposal_id=key,source_infrastructure_code=inf['CODE'],
            from_source_pbo=start,to_source_imb=target,original_source_cable_code=None,geometry_basis='SOURCE_INFRASTRUCTURE_RESOURCE_DESIGN',
            carrier_vertex_order_reversed_for_cable=reversed_order))
    return out,dict(derived_terminal_cables=len(derived),proposals=derived,source_mutated=False,new_route_geometry_designed=False)


def configure_fixed_indoor(package,source,profile,*,resource_policy,mode='COST'):
    if package.get('fixed_indoor_contract'):raise ValueError('INDOOR_ALREADY_CONFIGURED')
    factor=resource_policy.get('fibres_per_unit');reserve=resource_policy.get('reserve_fraction');limit=resource_policy.get('max_parallel_cables')
    if (type(factor) is not int or factor<1 or type(reserve) not in (int,float)
            or not math.isfinite(reserve) or not 0<=reserve<=1 or type(limit) is not int or not 1<=limit<=8):
        raise ValueError('INDOOR_RESOURCE_POLICY')
    verify_and_quote(package)
    schema=load_schema()
    width=min(schema[l][f]['width'] for l in ['CABLE','INFRASTRUCTURE'] for f in ['ORIGINE','EXTREMITE'])
    out,imb_aliases=normalize_imb_reference_codes(package,width=width,namespace=profile.get('design_code_namespace','DESIGN'))
    out.pop('field_convergence',None);out.pop('quality',None)
    def props(row):return row.get('properties',row)
    imbs={r['properties']['CODE']:r for r in out['layers']['IMB']}
    boxes={r['properties']['CODE']:r for r in out['layers']['BOITE']}
    bindings={r['source_pbo_code']:(r['pbo_code'],r['premise_code']) for r in out['relationships']['premise_pbo'] if r.get('source_pbo_code')}
    if len(bindings)!=sum(r['properties']['TYPE']=='PBO' for r in out['layers']['BOITE']):raise ValueError('INDOOR_SOURCE_PBO_BINDING')
    reverse_aliases={v:k for k,v in imb_aliases.items()}
    inputs,terminal_derivation=derive_source_terminal_inputs(source,{k:reverse_aliases.get(v[1],v[1]) for k,v in bindings.items()})
    originals={l:{props(r)['CODE']:r for r in rows} for l,rows in inputs['layers'].items()}
    project=Transformer.from_crs(out['crs'],metric_crs(),always_xy=True).transform
    if source.get('crs',out['crs'])!=out['crs']:raise ValueError('INDOOR_SOURCE_CRS_REQUIRES_EXPLICIT_TRANSFORM')
    used={r['properties']['CODE'] for rows in out['layers'].values() for r in rows};serial=Counter()
    if (out.get('source_upstream_context') or {}).get('excluded_from_design_estimate') is True:
        used.update(props(row)['CODE'] for rows in source['layers'].values() for row in rows)
        used.update(identifier for codes in out['source_upstream_context'].get('excluded_design_codes',{}).values() for identifier in codes)
    def code(prefix):
        while True:
            serial[prefix]+=1
            if serial[prefix]>9999:raise ValueError('INDOOR_CODE_SPACE')
            key=prefix+f'{serial[prefix]:04d}'
            if key not in used:used.add(key);return key
    def emit(layer,key,geometry,**values):
        p=dict.fromkeys(schema[layer]);p.update(CODE=key,**values)
        row=dict(properties=p,geometry=deepcopy(geometry));out['layers'][layer].append(row);return row
    paths=out['association_expectations']['cable_paths'];links=[];terminal_count=0;new_sources={};derived_models={};proposed_models={}
    for source_code,record in sorted(originals.get('CABLE',{}).items()):
        s=props(record);a,b=s.get('ORIGINE'),s.get('EXTREMITE')
        if a not in bindings or s.get('MODE_POSE') not in {'IMMEUBLE','COLONNE MONTANTE','FACADE'}:continue
        start,owner=bindings[a];target=imb_aliases.get(b,b);terminal=target in imbs
        if terminal:
            if target!=owner:raise ValueError('INDOOR_FOREIGN_SOURCE_TERMINAL')
            end=target;terminal_count+=1
        elif b in bindings:
            end,other=bindings[b]
            if owner!=other:raise ValueError('INDOOR_FOREIGN_SOURCE_PBO')
        else:raise ValueError('INDOOR_SOURCE_TARGET_UNKNOWN')
        source_carrier=originals.get('INFRASTRUCTURE',{}).get(s.get('CODE_INFRA'))
        if source_carrier is None:raise ValueError('INDOOR_SOURCE_CARRIER_UNKNOWN')
        inf=props(source_carrier);geom=record['geometry'];carrier_geom=source_carrier['geometry']
        # Generic projects reserve the complete downstream PBO port envelope.
        # Existing preset callers retain their whole-building demand policy.
        required=indoor_required_fibres(out,owner,end,resource_policy)
        bundle=choose_cable_bundle(required,CABLE_PRICES,max_cables=limit,mode=mode)
        existing=[r for r in out['layers']['CABLE'] if (r['properties']['ORIGINE'],r['properties']['EXTREMITE'])==(start,end)]
        if not terminal and len(existing)!=1:raise ValueError('INDOOR_FIXED_CHAIN_NOT_UNIQUE')
        if terminal and existing:raise ValueError('INDOOR_TERMINAL_ALREADY_PRESENT')
        if existing:
            primary=existing[0];oldpaths=paths[primary['properties']['CODE']]
            if len(oldpaths)!=1:raise ValueError('INDOOR_FIXED_CARRIER_NOT_UNIQUE')
            carrier=next(r for r in out['layers']['INFRASTRUCTURE'] if r['properties']['CODE']==oldpaths[0])
        else:
            carrier=emit('INFRASTRUCTURE',code('UNF-INF-'),carrier_geom)
            namespace=profile.get('design_code_namespace','DESIGN')
            primary=emit('CABLE',code('CRA-'+namespace+'-05-'),geom)
        ip=carrier['properties'];ic=ip['CODE'];carrier['geometry']=deepcopy(carrier_geom)
        proposed=s.get('_geometry_basis')=='SYSTEM_PROPOSED_INDOOR_PLAN_2D'
        ip.update(NOM=ic,ORIGINE=boxes[start]['properties']['CODE_PTC'],
            EXTREMITE=end if terminal else boxes[end]['properties']['CODE_PTC'],
            TYPE=inf['TYPE'],TYPE_LOG=None,LONGUEUR=transform(project,shape(carrier_geom)).length,
            COMMENT='SYSTEM_PROPOSED_INDOOR_PLAN_2D;RESOURCE_CONFIGURED'if proposed else 'SOURCE_FIXED_INDOOR_CARRIER;RESOURCE_CONFIGURED',STATUT='EN PROJET')
        members=[]
        for j,cap in enumerate(bundle):
            row=primary if j==0 else emit('CABLE',code('CRA-'+profile.get('design_code_namespace','DESIGN')+'-05-'),geom)
            cp=row['properties'];cc=cp['CODE'];row['geometry']=deepcopy(geom)
            cp.update(NOM=cc,ORIGINE=start,EXTREMITE=end,MODE_POSE=s['MODE_POSE'],CODE_INFRA=ic,
                TYPE_CABLE=None,REF_PM=None,CAPACITE=cap,NB_FIBRE_UTIL=0,NB_FIBRE_DISP=cap,
                LONGUEUR=transform(project,shape(geom)).length,STATUT='EN PROJET',
                COMMENT='SYSTEM_PROPOSED_INDOOR_PLAN_2D;NO_HEIGHT_INFERRED'if proposed else 'SOURCE_FIXED_INDOOR_ROUTE;PLANNED_FIBRE_ENVELOPE')
            paths[cc]=[ic];members.append(cc)
        links.append(dict(group_id='SOURCE_ROUTE:'+source_code,premise_code=owner,from_code=start,to_code=end,
            carrier_code=ic,member_codes=members,source_cable_code=source_code,source_carrier_code=inf['CODE'],
            source_cable_geometry=deepcopy(geom),source_carrier_geometry=deepcopy(carrier_geom),
            source_mode_pose=s['MODE_POSE'],source_carrier_type=inf['TYPE'],
            geometry_basis=s.get('_geometry_basis','SOURCE_CABLE_AND_INFRASTRUCTURE'),
            original_source_cable_code=None if s.get('_geometry_basis') else source_code,
            required_fibres=required,max_parallel_cables=limit,source_geometry_moved=False))
        new_sources['INFRASTRUCTURE',ic]=inf['CODE']
        if proposed:proposed_models['INFRASTRUCTURE',ic]=inf['CODE']
        for c in members:
            new_sources['CABLE',c]=source_code
            if s.get('_geometry_basis'):derived_models['CABLE',c]=inf['CODE']
            if proposed:proposed_models['CABLE',c]=source_code
    if terminal_count!=len(imbs):raise ValueError('INDOOR_TERMINAL_COVERAGE')
    out['fixed_indoor_contract']=dict(version='1',links=links,resource_policy=deepcopy(resource_policy),
        fibre_envelope_policy='DOWNSTREAM_PBO_PORTS_INCLUDING_SELF_AND_TERMINAL_DEMAND'if resource_policy.get('use_downstream_ports')else 'WHOLE_BUILDING_CONSERVATIVE_NOT_ADDITIONAL_LOAD',
        source_geometry_preserved=True,indoor_geometry_design_enabled=False,mode=mode)
    inventory={r['source_cable_code']:{k:deepcopy(v) for k,v in r.items()
               if k not in ['required_fibres','max_parallel_cables','group_id','member_codes','source_geometry_moved']} for r in links}
    out['fixed_indoor_source_inventory']=dict(routes=inventory,source_input_digest=fingerprint(source),
        digest=fingerprint(dict(routes=inventory,resource_policy=resource_policy)))
    out['relationships']['cable_infrastructure']=[dict(cable_code=c,infrastructure_code=k,order=j) for c,keys in paths.items() for j,k in enumerate(keys)]
    existing_models={(r['layer'],r['code']):deepcopy(r) for r in out['relationships'].get('model_codes',[])}
    models=[]
    for l,rows in out['layers'].items():
        for r in rows:
            key=l,r['properties']['CODE'];row=existing_models.get(key,dict(layer=l,code=key[1],model_id='SURVEY_INPUT:'+new_sources.get(key,key[1])))
            if key in new_sources:row.update(source_code=new_sources[key],geometry_origin='SOURCE_SURVEY_MIGRATED',resource_origin='SYSTEM_CONFIGURED')
            if key in derived_models:
                row.update(model_id='DESIGN_FROM_INFRA:'+derived_models[key],source_code=derived_models[key],source_layer='INFRASTRUCTURE',
                    geometry_origin='SOURCE_INFRASTRUCTURE_MIGRATED',resource_origin='SYSTEM_CONFIGURED',object_origin='SYSTEM_GENERATED',
                    geometry_basis='SOURCE_INFRASTRUCTURE_RESOURCE_DESIGN',original_source_cable_code=None)
            if key in proposed_models:
                row.update(model_id='DESIGN_PROPOSAL:'+proposed_models[key],source_code=None,proposal_input_code=proposed_models[key],
                    geometry_origin='SYSTEM_PROPOSED_INDOOR_PLAN_2D',object_origin='SYSTEM_GENERATED',
                    geometry_basis='SYSTEM_PROPOSED_INDOOR_PLAN_2D',original_source_cable_code=None)
            models.append(row)
    out['relationships']['model_codes']=models
    out['full_service_contract']['scope']='PM_TO_IMB_WITH_FIXED_SOURCE_INDOOR_NETWORK'
    out['full_service_contract']['entry_PBO_may_serve_all_four_storeys_assumption']=False
    if 'goal_delivery' in out:
        out['goal_delivery']['scope']='PM_TO_IMB_WITH_FIXED_SOURCE_INDOOR_NETWORK'
        out['goal_delivery'].pop('excluded_indoor_customer_traces',None)
        out['goal_delivery']['full_fixed_indoor_connections_configured']=True
    # Preserve old evidence where values match. All new resource fields have
    # explicit design provenance; fixed geometry provenance is in the contract.
    old={(e['layer'],e['code'],e['field']):e for e in out['field_evidence']};out['field_evidence']=[]
    for l,rows in out['layers'].items():
        for r in rows:
            for f,v in r['properties'].items():
                before=old.get((l,r['properties']['CODE'],f))
                out['field_evidence'].append(deepcopy(before) if before and before['value']==v else dict(layer=l,code=r['properties']['CODE'],field=f,value=v,
                    basis='GENERATED_DESIGN' if v is not None else 'MISSING',rule_id='FIXED_INDOOR_RESOURCE_CONFIGURATION',
                    source_refs=['FIXED_SOURCE_INDOOR_CONTRACT'],confidence=.7 if v is not None else 0,scope='GENERATED_DESIGN',review_status='DECLARED_COMPETITION_RESOURCE_POLICY'))
    out['physical_design']['civil_m']=unary_union([transform(project,shape(r['geometry'])) for r in out['layers']['INFRASTRUCTURE']]).length
    out['physical_design']['counts']=dict(Counter(r['properties']['TYPE'] for r in out['layers']['PTECH']))
    out=enrich_design_fields(out,profile)
    contract=validate_fixed_indoor_contract(out);quote=verify_and_quote(out)
    return out,dict(status='PASS',terminal_connections=terminal_count,fixed_route_segments=len(links),
        configured_cable_objects=sum(len(r['member_codes']) for r in links),source_positions_changed=False,
        source_cable_route_segments=sum(r['geometry_basis']=='SOURCE_CABLE_AND_INFRASTRUCTURE' for r in links),
        source_infrastructure_derived_routes=terminal_derivation,
        source_route_geometry_changed=False,aggregate_imb_demand_counted_twice=False,
        contract=contract,imb_code_aliases=imb_aliases,verification=quote)
