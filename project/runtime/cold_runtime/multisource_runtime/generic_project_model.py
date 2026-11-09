"""Turn a reviewed generic import into the same engine inputs used by presets."""
from collections import defaultdict
from copy import deepcopy
import hashlib
import importlib
import json
from pathlib import Path
import sys

import networkx as nx
from pyproj import Transformer
from shapely.geometry import LineString,Point,mapping,shape
from shapely.ops import transform,unary_union

from generic_indoor_design import prepare_indoor_inputs
from generic_project_import import LAYERS,read,write,schema_from_runtime
from generic_source_contract import freeze_input_contract,validate_input_contract
from generic_source_context import build_source_context,validate_source_context,source_context_metadata,source_upstream_policy


def activate(runtime,metric):
    runtime=Path(runtime).resolve();sys.dont_write_bytecode=True
    sys.path.insert(0,str(runtime))
    from cad2gis.design.design_metric_context import set_metric_crs
    set_metric_crs(metric)


def _indoor_paths(planning,models,metric):
    project=Transformer.from_crs(planning['crs'],metric,always_xy=True).transform
    graph=nx.DiGraph()
    for row in planning['layers']['CABLE']:
        p=row.get('properties',row)
        if p.get('MODE_POSE') not in {'COLONNE MONTANTE','IMMEUBLE','FACADE'}:continue
        if graph.has_edge(p['ORIGINE'],p['EXTREMITE']):raise ValueError('OWNED_PBO_ROUTE_NOT_UNIQUE:'+p['ORIGINE']+':'+p['EXTREMITE'])
        graph.add_edge(p['ORIGINE'],p['EXTREMITE'],geometry=transform(project,shape(row['geometry'])))
    result=deepcopy(models)
    for code,building in result.items():
        owned=[slot['source_pbo_codes'][0]for slot in building['slots']]
        subgraph=graph.subgraph(owned).copy();subgraph.add_nodes_from(owned)
        if (not owned or not nx.is_arborescence(subgraph)or subgraph.in_degree(owned[0])!=0 or
            nx.descendants(subgraph,owned[0])!=set(owned[1:])):
            raise ValueError('OWNED_PBO_ROOTED_TREE_REQUIRED:'+code)
        indices={pbo:index for index,pbo in enumerate(owned)};edges=[]
        for start,end in sorted(subgraph.edges(),key=lambda edge:(indices[edge[0]],indices[edge[1]])):
            line=subgraph[start][end]['geometry']
            if line.geom_type!='LineString'or not line.is_simple or not line.is_valid:
                raise ValueError('OWNED_PBO_TREE_GEOMETRY:'+code)
            edges.append(dict(from_slot=indices[start],to_slot=indices[end],geometry=mapping(line)))
        building['private_riser_edges']=edges
        # Explicit source branches must never be replaced by synthetic paths
        # between consecutive slots. Legacy callers can still supply a chain.
        building['riser_geometries']=[]
    return result


def bootstrap(original,buildings,scope,schema,profile,runtime,source_refs,*,source_context=None):
    """Structural adapter input. Empty optical routes are never delivered."""
    activate(runtime,profile['metric_crs'])
    policy=source_upstream_policy(profile.get('source_upstream_policy','STRICT_VERIFIED'))
    if source_context is None and any(r['properties'].get('TYPE_CABLE')=='TRANSPORT'for r in original['layers']['CABLE']):
        source_context=build_source_context(original,profile['metric_crs'],policy,
            active_pbo_codes=[p for b in buildings.values()for p in b['source_pbo_codes']])
    if source_context is not None:validate_source_context(source_context,original,policy=policy)
    excluded=source_context['excluded_design_codes']if source_context is not None else {}
    model={slot['source_pbo_codes'][0]:(code,slot)for code,b in buildings.items()for slot in b['slots']}
    layers={key:[]for key in LAYERS}
    for layer in ['SITE','PTECH','IMB']:
        layers[layer]=[deepcopy(row)for row in original['layers'][layer]if row['properties']['CODE']not in excluded.get(layer,[])]
    refs=[];entries={}
    for code,building in buildings.items():entries[code]=building['slots'][0]['source_pbo_codes'][0]
    for row in original['layers']['BOITE']:
        p=row['properties'];code=p['CODE']
        if code not in model:continue
        imb,slot=model[code];feature=deepcopy(row)
        feature['properties'].update(TYPE='PBO',CAPACITE=slot['capacity'],NB_LOGEMENT=slot['units'],REF_PM=None,TYPE_STRUCTURE=None)
        layers['BOITE'].append(feature)
        refs.append(dict(premise_code=imb,pbo_code=code,allocated_units=slot['units'],
            allocations={'explicit-building-demand':slot['units']},service_capacity=slot['capacity'],reserve=0))
    for row in layers['IMB']:row['properties']['BPE_CODE']=entries[row['properties']['CODE']]
    # Retain observed upstream transport; a greenfield distribution search
    # must not silently erase a supplied NRO--PM connection.
    cable_paths={};source_index={key:{r['properties']['CODE']:r for r in original['layers'][key]}for key in LAYERS}
    links=original.get('relationships',{}).get('cable_infrastructure',[])
    for row in original['layers']['CABLE']:
        p=row['properties']
        if p.get('TYPE_CABLE')!='TRANSPORT':continue
        if p['CODE']in excluded.get('CABLE',[]):continue
        code=p['CODE'];relations=sorted([r for r in links if r.get('cable_code')==code],key=lambda r:r.get('order',0))
        carriers=[r['infrastructure_code']for r in relations]or([p['CODE_INFRA']]if p.get('CODE_INFRA')else [])
        if not carriers or any(c not in source_index['INFRASTRUCTURE']for c in carriers):
            raise ValueError('SOURCE_TRANSPORT_EXPLICIT_CARRIER_PATH_REQUIRED:'+code)
        if any(p.get(field)not in(source_index['SITE']|source_index['BOITE'])for field in ['ORIGINE','EXTREMITE']):
            raise ValueError('SOURCE_TRANSPORT_ENDPOINT_REFERENCE_REQUIRED:'+code)
        layers['CABLE'].append(deepcopy(row));cable_paths[code]=carriers
        for carrier in carriers:
            infra=source_index['INFRASTRUCTURE'][carrier]
            if infra not in layers['INFRASTRUCTURE']:layers['INFRASTRUCTURE'].append(deepcopy(infra))
            if any(infra['properties'].get(f)not in source_index['PTECH']for f in ['ORIGINE','EXTREMITE']):
                raise ValueError('SOURCE_TRANSPORT_TECHNICAL_ENDPOINT_REQUIRED:'+carrier)
        for endpoint in [p['ORIGINE'],p['EXTREMITE']]:
            if endpoint in source_index['BOITE'] and source_index['BOITE'][endpoint]not in layers['BOITE']:
                layers['BOITE'].append(deepcopy(source_index['BOITE'][endpoint]))
    package=dict(version='1',publication_status='SCHEMA_BOOTSTRAP_NOT_A_ROUTING_CANDIDATE',crs=original['crs'],
        project_crs=profile['metric_crs'],metric_crs=profile['metric_crs'],schema=deepcopy(schema),
        source_totals=dict(premises=len(buildings),units=sum(b['units']for b in buildings.values())),layers=layers,
        field_evidence=[deepcopy(event)for event in original.get('field_evidence',[])
            if event.get('code')in {r['properties']['CODE']for r in layers.get(event.get('layer'),[])}],
        pending=[],physical_design={},absence_reasons={key:'NO_SOURCE_ASSET_IN_SCHEMA_BOOTSTRAP'for key in LAYERS if not layers[key]},
        relationships=dict(model_codes=[dict(layer=key,code=row['properties']['CODE'],model_id='INPUT:'+key+':'+row['properties']['CODE'])for key,rows in layers.items()for row in rows],
            premise_pbo=refs,cable_infrastructure=[dict(cable_code=c,infrastructure_code=k,order=j)for c,values in cable_paths.items()for j,k in enumerate(values)],boite_support=[]),
        association_expectations=dict(cable_paths=cable_paths,premise_pbo=deepcopy(refs)),
        full_service_contract=dict(entry_references=entries,scope='STRUCTURAL_BOOTSTRAP_ONLY'),
        design_scope=dict(kind='PROJECT_DISTRIBUTION',source_znro=deepcopy(original['layers']['ZNRO']),source_refs=source_refs),
        service_zone_design=dict(boundary_geometry=mapping(scope),boundary_crs=profile['metric_crs'],
                                 boundary_basis='USER_DECLARED_PLANNED_SERVICE_SCOPE',source_refs=source_refs))
    if profile.get('price_catalog'):
        from generic_engine_config import configure_catalogue
        package['cost_policy']=configure_catalogue(profile['price_catalog'])['cost_policy']
    package.update(input_contract_kind='FIXED_ASSETS_WITHOUT_EXISTING_NETWORK',
        _input_buildings=deepcopy(buildings),_input_source_contract=freeze_input_contract(original,buildings,profile['metric_crs']))
    if source_context is not None:package['source_upstream_context']=source_context_metadata(source_context)
    return package


def prepare_project_model(project,runtime):
    if project.get('blocking_issues'):raise ValueError('PROJECT_INPUT_BLOCKED:'+str(project['blocking_issues']))
    metric=project['metric_crs'];original=deepcopy(project['original']);original['metric_crs']=metric
    activate(runtime,metric)
    planning,audit=prepare_indoor_inputs(original,project['buildings'],project['surfaces'],
        allow_generated=project['settings'].get('allow_generated_indoor_plan',False))
    models=_indoor_paths(planning,project['buildings'],metric)
    contract=freeze_input_contract(original,models,metric)
    schema=schema_from_runtime(runtime)
    scope=unary_union([shape(row['geometry'])for row in project['surfaces']['layers']['design_scope']])
    name=project['project_id'];namespace='P'+hashlib.sha256(name.encode()).hexdigest()[:6].upper()
    profile=dict(version='1',design_code_namespace=namespace,metric_crs=metric,value_domain_profile='morocco',
        planned_status='EN PROJET',project_values={},source_properties={},source_pins={},
        pm_specs=project['price_catalog']['pm'],price_catalog=project['price_catalog'],pbo_capacity_catalog=sorted(int(k)for k in project['price_catalog']['pbo']),
        project_source_refs=['GENERIC_PROJECT_INPUT:'+name],
        assumptions=['PRICES_ARE_DECLARED_RESEARCH_CATALOGUE','NO_ACTUAL_HEIGHT_INFERRED','UNKNOWN_ATTRIBUTES_REMAIN_PENDING'],
        construction_support_policy=dict(new_bpe_closed_housing_assumed=True))
    profile['source_upstream_policy']=source_upstream_policy(project['settings'].get('source_upstream_policy','STRICT_VERIFIED'))
    context=(build_source_context(original,metric,profile['source_upstream_policy'],
        active_pbo_codes=[p for b in models.values()for p in b['source_pbo_codes']])
        if any(r['properties'].get('TYPE_CABLE')=='TRANSPORT'for r in original['layers']['CABLE'])else None)
    seed=bootstrap(original,models,scope,schema,profile,runtime,['GENERIC_PROJECT_INPUT:'+name],source_context=context)
    return dict(original=original,buildings=models,contract=contract,planning=planning,indoor_audit=audit,
                profile=profile,seed=seed,scope=scope,source_context=context)


def subset_for_root(model,project,root,runtime):
    codes={c for c,b in model['buildings'].items()if b['pm_code']==root}
    if not codes:raise ValueError('ROOT_WITHOUT_ASSIGNED_DEMAND:'+root)
    pbo_codes={slot['source_pbo_codes'][0]for c in codes for slot in model['buildings'][c]['slots']}
    source=deepcopy(model['original'])
    for layer in ['SITE','BOITE','IMB']:
        source['layers'][layer]=[row for row in source['layers'][layer]if
            (row['properties']['CODE']==root if layer=='SITE' else row['properties']['CODE']in(pbo_codes if layer=='BOITE'else codes))]
    # Raw exterior lines are not seeds. Source-fixed indoor inputs are carried
    # independently and reconfigured after the new public design is solved.
    permitted=pbo_codes|codes
    for layer in ['CABLE','INFRASTRUCTURE']:
        source['layers'][layer]=[row for row in source['layers'][layer]if row['properties'].get('MODE_POSE',row['properties'].get('TYPE'))in
            {'COLONNE MONTANTE','IMMEUBLE','FACADE'} and row['properties'].get('ORIGINE')in permitted and row['properties'].get('EXTREMITE')in permitted]
    buildings={c:deepcopy(model['buildings'][c])for c in sorted(codes)}
    planning=deepcopy(model['planning']);planning['layers']['SITE']=deepcopy(source['layers']['SITE']);planning['layers']['IMB']=deepcopy(source['layers']['IMB'])
    planning['layers']['BOITE']=[row for row in planning['layers']['BOITE']if row['properties']['CODE']in pbo_codes]
    allowed={row['properties']['CODE']for key in ['SITE','IMB','BOITE','PTECH']for row in planning['layers'][key]}
    for layer in ['CABLE','INFRASTRUCTURE']:
        planning['layers'][layer]=[row for row in planning['layers'][layer]if row['properties'].get('ORIGINE')in allowed and row['properties'].get('EXTREMITE')in allowed]
    surface=deepcopy(project['surfaces']);layers=surface['layers']
    foreign=[row for row in layers['buildings']if row['properties']['CODE']not in codes]
    layers['buildings']=[row for row in layers['buildings']if row['properties']['CODE']in codes]
    layers['obstacles_static'].extend(foreign)
    contract=freeze_input_contract(source,buildings,project['metric_crs'])
    seed=bootstrap(source,buildings,model['scope'],model['seed']['schema'],model['profile'],runtime,['GENERIC_PROJECT_ROOT:'+root])
    return dict(original=source,buildings=buildings,planning=planning,surfaces=surface,contract=contract,seed=seed,
                profile=deepcopy(model['profile']),indoor_audit=deepcopy(model['indoor_audit']))


def write_solver_inputs(folder,model):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    items={'original-records':model['original'],'buildings':model['buildings'],'source-contract':model['contract'],
           'schema-bootstrap':model['seed'],'source-profile':model['profile'],'indoor-planning-inputs':model['planning'],
           'indoor-planning-audit':model['indoor_audit'],'manual-building-audit':dict(status='EXPLICIT_IMPORTED_BINDINGS'),
           'system-pbo-allocation':[dict(imb=c,source_pbo=s['source_pbo_codes'][0],allocated_units=s['units'],capacity=s['capacity'])for c,b in model['buildings'].items()for s in b['slots']]}
    if 'surfaces'in model:items['design-surfaces']=model['surfaces']
    if model.get('source_context')is not None:items['source-upstream-context']=model['source_context']
    for name,value in items.items():write(folder/(name+'.json'),value)
