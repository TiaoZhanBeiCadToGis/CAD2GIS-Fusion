"""Bounded whole-service portfolio over independently verified exterior routes.

Riser layouts and product costs are declared research scenarios. Source records
are never modified, and selection is not a global routing optimum claim.
"""
from .design_metric_context import metric_crs
from collections import Counter, defaultdict
from copy import deepcopy
import math

import networkx as nx
from pyproj import Transformer
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import transform, unary_union

from .full_service_plan import box_combinations, capacity_check
from .eight_layer_output import validate_package
from .design_field_convergence import enrich_design_fields, validate_field_convergence
from .design_service_zones import build_service_zones, validate_service_zones
from .boite_support_semantics import validate_boite_support_semantics
from .full_service_geometry import node_underground
from .installation_pricing import quote_infrastructure

CABLE_PRICES = {1:16., 12:22., 24:28., 48:40., 72:52., 144:88., 288:160.}
PBO_PRICES = {12:290., 24:580.}
PM_SPECS = [(256,35000.), (512,50000.), (1024,80000.)]


def bpe_capacity(downstream_units, current_capacity, *, transport=False):
    # PM split ratios disconnect transport core demand from downstream users.
    return current_capacity if transport else max(144,144*math.ceil(downstream_units/144))


def _index(package, layer): return {r['properties']['CODE']:r for r in package['layers'][layer]}


def _graph(package):
    g=nx.DiGraph();g.add_nodes_from([*_index(package,'SITE'),*_index(package,'BOITE')])
    for c,r in _index(package,'CABLE').items():g.add_edge(r['properties']['ORIGINE'],r['properties']['EXTREMITE'],code=c)
    if not nx.is_directed_acyclic_graph(g) or any(g.in_degree(n)>1 for n in g):raise ValueError('SERVICE_NOT_TREE')
    return g


def _set_row(row, **values): row['properties'].update(values)


def build_candidate(parent, original, source_audit, profile, *, box_policy='MIN_PORTS', contract_bpe=True,building_roofs=()):
    p=deepcopy(parent)
    for key in ['field_convergence','quality','scope_projection','identity_normalization','full_service_contract']:
        p.pop(key,None)
    project=Transformer.from_crs(p['crs'],metric_crs(),always_xy=True).transform
    unproject=Transformer.from_crs(metric_crs(),p['crs'],always_xy=True).transform
    boxes=_index(p,'BOITE');premises=_index(p,'IMB');supports=_index(p,'PTECH')
    original_boxes={r['CODE']:r for r in original['layers']['BOITE']}
    original_cables={r['CODE']:r for r in original['layers']['CABLE']}
    original_supports={r['CODE']:r for r in original['layers']['PTECH']}
    paths=deepcopy(p['association_expectations']['cable_paths'])
    entries={r['premise_code']:r['pbo_code'] for r in p['relationships']['premise_pbo']}
    serial={layer:max(int(c.rsplit('-',1)[-1]) for c in _index(p,layer) if c.rsplit('-',1)[-1].isdigit())
            for layer in ['BOITE','CABLE','PTECH','INFRASTRUCTURE']}
    def code(layer,prefix):
        serial[layer]+=1
        if serial[layer]>9999:raise ValueError('FOUR_DIGIT_CODE_SPACE')
        return prefix+f'{serial[layer]:04d}'
    relations=[];choices=[]
    for building in source_audit['buildings']:
        imb=building['imb_code'];units=building['demand'];entry=boxes[entries[imb]];ep=entry['properties'];entry_code=ep['CODE']
        options=box_combinations(units)
        source_records=None
        if box_policy=='SOURCE_TERMINALS':
            local=[original_cables[c] for c in building['riser_cables']]
            starts=set(building['pbo_codes'])-{r['EXTREMITE'] for r in local}
            if len(starts)!=1:raise ValueError('SOURCE_RISER_ROOT_AMBIGUOUS')
            root=next(iter(starts));order=[root]
            while len(order)<len(building['pbo_codes']):
                successors=[r['EXTREMITE'] for r in local if r['ORIGINE']==order[-1]]
                if len(successors)!=1:raise ValueError('SOURCE_RISER_NOT_LINEAR')
                order.append(successors[0])
            source_records=[original_boxes[c] for c in order]
            combo=[min(c for c in PBO_PRICES if c>=int(r['NB_LOGEMEN'])) for r in source_records]
            new_point=shape(source_records[0]['geometry']);new_support=original_supports[source_records[0]['CODE_PTC']]
            old_point=shape(entry['geometry']);support=supports[ep['CODE_PTC']]
            incoming=next(r for r in p['layers']['CABLE'] if r['properties']['CODE']==ep['CABLE_AMONT'])
            xy=list(shape(incoming['geometry']).coords)
            if old_point.distance(new_point)>1e-10:
                xy.append(new_point.coords[0]);incoming['geometry']=mapping(LineString(xy))
                incoming['properties']['LONGUEUR']=transform(project,shape(incoming['geometry'])).length
                incident=[r for r in p['layers']['INFRASTRUCTURE'] if ep['CODE_PTC'] in [r['properties']['ORIGINE'],r['properties']['EXTREMITE']]]
                if len(incident)!=1:raise ValueError('SOURCE_TERMINAL_MOVE_NEEDS_JUNCTION_REVIEW')
                infra=incident[0];xy=list(shape(infra['geometry']).coords)
                xy=xy+[new_point.coords[0]] if infra['properties']['EXTREMITE']==ep['CODE_PTC'] else [new_point.coords[0]]+xy
                infra['geometry']=mapping(LineString(xy));infra['properties']['LONGUEUR']=transform(project,shape(infra['geometry'])).length
            entry['geometry']=mapping(new_point);support['geometry']=mapping(new_point)
            _set_row(support,TYPE=new_support['TYPE'],NATURE=new_support['NATURE'],X=new_point.x,Y=new_point.y,
                     COMMENT='SOURCE_SERVICE_LOCATION;GENERATED_SUPPORT')
        elif box_policy=='MIN_PORTS':combo=min(options,key=lambda c:(sum(c),len(c),c))
        elif box_policy=='ALL12':combo=tuple([12]*math.ceil(units/12))
        elif box_policy=='MANUAL_LAYOUT':
            combo=tuple(min(c for c in PBO_PRICES if c>=int(r['NB_LOGEMEN'])) for r in building['pbo_records'])
        else:raise ValueError('BOX_POLICY')
        if source_records is None:combo=sorted(combo,reverse=True)
        remaining=units;point=transform(project,shape(entry['geometry']))
        farthest=max((transform(project,shape(original_boxes[c]['geometry'])) for c in building['pbo_codes']),key=lambda g:g.distance(point))
        if len(combo)>1 and farthest.distance(point)<.05:raise ValueError('RISER_LOCATION_UNRESOLVED:'+imb)
        # Use the original building's own riser endpoints as plan evidence.
        # The entry connector is a proposal, not a floor-height measurement.
        riser=LineString([point.coords[0],farthest.coords[0]]) if len(combo)>1 else None
        prior=entry;prior_support=ep['CODE_PTC']
        for j,capacity in enumerate(combo):
            allocated=int(source_records[j]['NB_LOGEMEN']) if source_records else min(capacity,remaining-(len(combo)-j-1))
            remaining-=allocated
            if j==0:box=entry
            else:
                where=transform(project,shape(source_records[j]['geometry'])) if source_records else riser.interpolate(j/(len(combo)-1),normalized=True)
                box=deepcopy(entry);bc=code('BOITE','PBO-JAD-MAR-');pt=code('PTECH','UNF-IMM-')
                box['geometry']=mapping(transform(unproject,where));_set_row(box,CODE=bc,CODE_PTC=pt)
                support=deepcopy(supports[ep['CODE_PTC']]);support['geometry']=deepcopy(box['geometry'])
                _set_row(support,CODE=pt,NOM=pt,TYPE='IMMEUBLE',NATURE='PBOI',NB_BOITIERS=1,
                    X=box['geometry']['coordinates'][0],Y=box['geometry']['coordinates'][1],COMMENT='PROPOSED_BUILDING_RISER_SUPPORT;PERMIT_PENDING')
                if source_records:
                    raw_support=original_supports[source_records[j]['CODE_PTC']]
                    _set_row(support,TYPE=raw_support['TYPE'],NATURE=raw_support['NATURE'])
                p['layers']['PTECH'].append(support);supports[pt]=support
                cc=code('CABLE','CDI-JAD-MAR-03-');ic=code('INFRASTRUCTURE','UNF-INF-')
                cable=deepcopy(p['layers']['CABLE'][0]);infra=deepcopy(p['layers']['INFRASTRUCTURE'][0])
                cable['geometry']=mapping(LineString([shape(prior['geometry']).coords[0],shape(box['geometry']).coords[0]]))
                if source_records:
                    source_line=next(r for r in original_cables.values() if r['ORIGINE']==source_records[j-1]['CODE'] and r['EXTREMITE']==source_records[j]['CODE'])
                    xy=list(shape(source_line['geometry']).coords);xy[0]=shape(prior['geometry']).coords[0];xy[-1]=shape(box['geometry']).coords[0]
                    cable['geometry']=mapping(LineString(xy))
                length=transform(project,shape(cable['geometry'])).length
                _set_row(cable,CODE=cc,NOM=cc,ORIGINE=prior['properties']['CODE'],EXTREMITE=bc,CODE_INFRA=ic,
                    CAPACITE=24,MODE_POSE='COLONNE MONTANTE',TYPE_CABLE='VERTICALITE',LONGUEUR=length,
                    REF_PM=ep['REF_PM'],NB_FIBRE_UTIL=0,NB_FIBRE_DISP=24,COMMENT='PROPOSED_RISER_PLAN;VERTICAL_LENGTH_UNKNOWN')
                infra['geometry']=deepcopy(cable['geometry']);_set_row(infra,CODE=ic,NOM=ic,ORIGINE=prior_support,
                    EXTREMITE=pt,COMPOSITION=None,TYPE='COLONNE MONTANTE',TYPE_LOG='VERTICALITE',LONGUEUR=length,
                    COMMENT='PROPOSED_RISER_PLAN;VERTICAL_LENGTH_UNKNOWN')
                p['layers']['CABLE'].append(cable);p['layers']['INFRASTRUCTURE'].append(infra);paths[cc]=[ic]
                _set_row(box,CABLE_AMONT=cc);p['layers']['BOITE'].append(box);boxes[bc]=box
                prior_support=pt
            xy=box['geometry']['coordinates']
            _set_row(box,CAPACITE=capacity,NB_LOGEMENT=allocated,NB_FIBRE_UTIL=allocated,MODE_POSE='IMMEUBLE',
                REF_BPE=f'RESEARCH-PBO{capacity}',X=xy[0],Y=xy[1],COMMENT='FULL_BUILDING_SERVICE;RISER_ACCESS_ASSUMED')
            relations.append(dict(premise_code=imb,pbo_code=box['properties']['CODE'],allocated_units=allocated,
                allocations={'building-unlocated-households':allocated},service_capacity=capacity,reserve=0,
                capacity_basis='WORKBOOK_7_1_PORTS',mounting_confirmed=False))
            if source_records:relations[-1].update(source_pbo_code=source_records[j]['CODE'],source_service_geometry=source_records[j]['geometry'])
            prior=box
        if remaining:raise ValueError('SERVICE_UNALLOCATED')
        _set_row(premises[imb],BPE_CODE=entry_code,COMMENT='ENTRY_PBO_REFERENCE;ALL_PBOS_IN_RELATION_LEDGER')
        choices.append(dict(imb=imb,demand=units,capacities=combo,considered=[list(c) for c in options],
                            installation_scenario='SOURCE_SERVICE_LOCATIONS_PRESERVED' if source_records else 'WHOLE_BUILDING_RISER_ACCESS_NOT_SURVEYED'))
    p['relationships']['premise_pbo']=relations
    p['full_service_contract']=dict(entry_references=entries,box_policy=box_policy,
        scope='PM_TO_PBO_BUILDING_DISTRIBUTION_FULL_DEMAND',reserve_policy='SOURCE_COMPARISON_NO_EXTRA_RESERVE',
        product_capacity_and_riser_access_confirmed=False,vertical_height_estimated=False,
        entry_PBO_may_serve_all_four_storeys_assumption=box_policy!='SOURCE_TERMINALS',
        source_service_locations_preserved=box_policy=='SOURCE_TERMINALS')
    removed=[]
    if contract_bpe:
        while True:
            g=_graph(p);boxes=_index(p,'BOITE');cables=_index(p,'CABLE')
            eligible=[c for c,r in boxes.items() if r['properties']['TYPE']=='BPE' and g.in_degree(c)==1 and g.out_degree(c)==1]
            if not eligible:break
            c=sorted(eligible)[0];a=next(g.predecessors(c));b=next(g.successors(c))
            first=g.edges[a,c]['code'];second=g.edges[c,b]['code'];r=cables[first];s=cables[second]
            xy=list(shape(r['geometry']).coords)+list(shape(s['geometry']).coords)[1:]
            r['geometry']=mapping(LineString(xy));_set_row(r,EXTREMITE=b,LONGUEUR=transform(project,shape(r['geometry'])).length,
                COMMENT='CONTINUOUS_CABLE;TRANSIT_ONLY_BPE_REMOVED')
            paths[first]=paths[first]+paths.pop(second)
            _set_row(r,CODE_INFRA=paths[first][0] if len(paths[first])==1 else None)
            for row in p['layers']['BOITE']:
                if row['properties']['CABLE_AMONT']==second:_set_row(row,CABLE_AMONT=first)
            p['layers']['BOITE']=[r for r in p['layers']['BOITE'] if r['properties']['CODE']!=c]
            p['layers']['CABLE']=[r for r in p['layers']['CABLE'] if r['properties']['CODE']!=second]
            removed.append(c)
    g=_graph(p);boxes=_index(p,'BOITE');sites=_index(p,'SITE');cables=_index(p,'CABLE')
    allnodes={**sites,**boxes};port_total={};unit_total={}
    for n in reversed(list(nx.topological_sort(g))):
        props=allnodes[n]['properties'];port_total[n]=props['CAPACITE'] if props.get('TYPE')=='PBO' else 0
        unit_total[n]=props['NB_LOGEMENT'] if props.get('TYPE')=='PBO' else 0
        for child in g.successors(n):
            port_total[n]+=port_total[child];unit_total[n]+=unit_total[child]
    for code,row in cables.items():
        props=row['properties'];target=props['EXTREMITE'];origin=props['ORIGINE']
        if props['TYPE_CABLE']=='TRANSPORT':continue
        need=port_total[target] if origin in sites and sites[origin]['properties']['TYPE']=='PM' else unit_total[target]
        adequate=[cap for cap in CABLE_PRICES if cap>=need]
        if not adequate:raise ValueError('CABLE_CATALOG_INSUFFICIENT:'+str(need))
        cap=min(adequate);_set_row(row,CAPACITE=cap,NB_FIBRE_UTIL=0,NB_FIBRE_DISP=cap)
    for code,row in boxes.items():
        if row['properties']['TYPE']=='BPE':
            is_transport=any(n in sites and sites[n]['properties']['TYPE']=='PM' for n in nx.descendants(g,code))
            _set_row(row,CAPACITE=bpe_capacity(unit_total[code],row['properties']['CAPACITE'],transport=is_transport))
    pm_selection=[]
    for code,row in sites.items():
        if row['properties']['TYPE']!='PM':continue
        cap,price=next((c,v) for c,v in PM_SPECS if c>=port_total[code])
        pm_selection.append(dict(code=code,households=unit_total[code],pbo_ports=port_total[code],capacity=cap,price=price,
            cabinet_sizing_basis='PBO_TOTAL_PORTS_CONSERVATIVE_RESEARCH_ASSUMPTION'))
        if g.degree(code)>6:raise ValueError('PM_SIX_ATTACHMENTS')
    p['relationships']['cable_infrastructure']=[dict(cable_code=c,infrastructure_code=k,order=j)
        for c,keys in paths.items() for j,k in enumerate(keys)]
    p['association_expectations']=dict(cable_paths=paths,premise_pbo=deepcopy(relations))
    geometry_audit=node_underground(p,building_roofs=building_roofs)
    paths=p['association_expectations']['cable_paths']
    p['relationships']['cable_infrastructure']=[dict(cable_code=c,infrastructure_code=k,order=j)
        for c,keys in paths.items() for j,k in enumerate(keys)]
    p['relationships']['model_codes']=[dict(layer=layer,code=r['properties']['CODE'],model_id='G58:'+r['properties']['CODE'])
        for layer,rows in p['layers'].items() for r in rows]
    p['relationships']['boite_support']=[dict(boite_code=c,ptech_code=r['properties']['CODE_PTC'],
        basis='GENERATED_DESIGN',installation_confirmed=False) for c,r in boxes.items()]
    mounts=Counter(r['properties']['CODE_PTC'] for r in boxes.values())
    for row in p['layers']['PTECH']:_set_row(row,NB_BOITIERS=mounts[row['properties']['CODE']])
    # Generated roles must be rebuilt, not copied from a removed device.
    for layer,field in [('BOITE','TYPE_STRUCTURE'),('CABLE','TYPE_CABLE'),('INFRASTRUCTURE','TYPE_LOG')]:
        for row in p['layers'][layer]:row['properties'][field]=None
    for row in p['layers']['BOITE']:row['properties']['REF_PM']=None
    for row in p['layers']['CABLE']:row['properties']['REF_PM']=None
    old={(e['layer'],e['code'],e['field']):e for e in parent['field_evidence']}
    p['field_evidence']=[]
    for layer,rows in p['layers'].items():
        for r in rows:
            for field,value in r['properties'].items():
                prior=old.get((layer,r['properties']['CODE'],field))
                e=deepcopy(prior) if prior and prior['value']==value else dict(layer=layer,code=r['properties']['CODE'],field=field,
                    value=value,basis='GENERATED_DESIGN' if value is not None else 'MISSING',rule_id='FULL_SERVICE_CAPACITY_PORTFOLIO',
                    source_refs=['WORKBOOK:7.1','WORKBOOK:7.2','ORIGINAL_BUILDING_COMPONENT_AUDIT'],confidence=.7 if value is not None else 0,
                    scope='GENERATED_DESIGN',review_status='UNCONFIRMED_DESIGN')
                p['field_evidence'].append(e)
    # Regenerate role ownership before rebuilding zone seeds for the new boxes.
    p=enrich_design_fields(p,profile)
    oldzone=deepcopy(parent['service_zone_design']);p['layers']['ZPM']=[];p['layers']['ZNRO']=[]
    p.pop('service_zone_design',None);p.pop('field_convergence',None);p.pop('quality',None)
    p,zone_audit=build_service_zones(p,oldzone['boundary_geometry'],boundary_crs=oldzone['boundary_crs'],
        boundary_basis=oldzone['boundary_basis'],source_refs=oldzone['source_refs'],metric_crs=metric_crs())
    # Zone pass emits its own evidence; re-enrich using the source profile.
    p=enrich_design_fields(p,profile)
    p['full_service_contract'].update(pm_selection=pm_selection,removed_transit_bpe=removed,
        original_source_scope_unchanged=True,global_optimum_claimed=False)
    pd=p['physical_design'];pd['parent_proof_scope']='G57_EXTERIOR_PARENT_ONLY;NEW_TERMINALS_REPLAY_REQUIRED'
    pd['counts']=dict(Counter(r['properties']['TYPE'] for r in p['layers']['PTECH']))
    pd['civil_m']=unary_union([transform(project,shape(r['geometry'])) for r in p['layers']['INFRASTRUCTURE']]).length
    pd['cost']=dict(civil_base=pd['civil_m']*340.,technical_points=sum({'CHAMBRE':6000.,'IMMEUBLE':150.,'ANCRAGE FACADE':100.}[k]*v for k,v in pd['counts'].items()),chamber_amortization=0.)
    return p,dict(building_choices=choices,removed_transit_bpe=removed,zone_audit=zone_audit,geometry_audit=geometry_audit)


def verify_and_quote(package):
    p=package;quality=validate_package(p);validate_field_convergence(p)
    upstream_metadata={}
    if p.get('planned_upstream_contract') is not None:
        from generic_upstream_package import validate_upstream_package
        upstream=validate_upstream_package(p)
        if upstream['status']!='PASS':raise ValueError('UPSTREAM_CONTRACT_NOT_VERIFIED')
        upstream_metadata=upstream['cable_capacity_metadata']
        catalogue=p['planned_upstream_contract']['catalogue_cable_unit_prices']
        if any(CABLE_PRICES.get(int(cap))!=price for cap,price in catalogue.items()):raise ValueError('UPSTREAM_QUOTE_CATALOG_CHANGED')
    support_audit=validate_boite_support_semantics(p);zone_audit=validate_service_zones(p)
    project=Transformer.from_crs(p['crs'],metric_crs(),always_xy=True).transform
    indexes={layer:_index(p,layer) for layer in p['layers']};g=_graph(p)
    nodes={code:dict(kind=r['properties']['TYPE']) for code,r in indexes['SITE'].items()}
    nodes.update({code:dict(kind=r['properties']['TYPE'],capacity=r['properties']['CAPACITE'],
        units=r['properties']['NB_LOGEMENT'] or 0,reserved_fibres=r['properties']['NB_FIBRE_UTIL'] or 0,
        pm=r['properties']['REF_PM']) for code,r in indexes['BOITE'].items()})
    from .fixed_indoor_contract import validate_fixed_indoor_contract
    indoor_contract=validate_fixed_indoor_contract(p)
    nodes.update({c:dict(kind='IMB',units=0) for c in indoor_contract['terminal_imb_codes']})
    edges=[dict(code=c,origin=r['properties']['ORIGINE'],end=r['properties']['EXTREMITE'],capacity=r['properties']['CAPACITE'])
        for c,r in indexes['CABLE'].items()]
    for edge in edges:
        if edge['code'] in indoor_contract['minimum_fibres']:
            edge['minimum_required_fibres']=indoor_contract['minimum_fibres'][edge['code']]
            edge['parallel_group']=indoor_contract['parallel_groups'][edge['code']]
        if edge['code'] in upstream_metadata:
            if edge['code'] in indoor_contract['minimum_fibres']:raise ValueError('UPSTREAM_INDOOR_PARALLEL_GROUP_CONFLICT')
            edge.update(upstream_metadata[edge['code']])
    capacity=capacity_check(nodes,edges)
    if capacity['status']!='PASS':raise ValueError('FULL_SERVICE_CAPACITY:'+str(capacity['errors'][:3]))
    by_building=defaultdict(list)
    for rel in p['relationships']['premise_pbo']:by_building[rel['premise_code']].append(rel)
    for imb,rels in by_building.items():
        entry=p['full_service_contract']['entry_references'][imb];owned={r['pbo_code'] for r in rels}
        if not owned<={entry}|nx.descendants(g.subgraph(owned),entry):raise ValueError('BUILDING_ENTRY_CHAIN_UNREACHABLE')
        if p['full_service_contract']['source_service_locations_preserved']:
            for rel in rels:
                if transform(project,shape(rel['source_service_geometry'])).distance(transform(project,shape(indexes['BOITE'][rel['pbo_code']]['geometry'])))>1e-4:
                    raise ValueError('SOURCE_SERVICE_LOCATION_CHANGED')
    infra={c:transform(project,shape(r['geometry'])) for c,r in indexes['INFRASTRUCTURE'].items()}
    cable_lengths={};external=0.;indoor=0.;cable_price=0.;max_carrier_error=0.
    for c,r in indexes['CABLE'].items():
        line=transform(project,shape(r['geometry']));length=line.length;cable_lengths[c]=length
        if not line.is_simple:raise ValueError('CABLE_SELF_INTERSECTION:'+c)
        if abs(length-r['properties']['LONGUEUR'])>.001:raise ValueError('CABLE_MEASURED_LENGTH')
        cover=unary_union([infra[k] for k in p['association_expectations']['cable_paths'][c]])
        if not cover.buffer(.001).covers(line) or not line.buffer(.001).covers(cover):raise ValueError('CABLE_CARRIER_COVERAGE:'+c)
        max_carrier_error=max(max_carrier_error,line.hausdorff_distance(cover))
        if r['properties']['MODE_POSE'] in {'COLONNE MONTANTE','IMMEUBLE'}:indoor+=length
        else:external+=length
        cable_price+=length*CABLE_PRICES[r['properties']['CAPACITE']]
    pbo=[r['properties'] for r in indexes['BOITE'].values() if r['properties']['TYPE']=='PBO']
    bpe=[r['properties'] for r in indexes['BOITE'].values() if r['properties']['TYPE']=='BPE']
    point_counts=Counter(r['properties']['TYPE'] for r in indexes['PTECH'].values())
    civil=unary_union(list(infra.values())).length
    infrastructure_quote=quote_infrastructure([(r['properties']['TYPE'],infra[c]) for c,r in indexes['INFRASTRUCTURE'].items()],
        unit_prices=p.get('cost_policy',{}).get('infrastructure_unit_prices_mad'))
    policy=p.get('cost_policy',{})
    support_prices=policy.get('technical_point_unit_prices_mad',{'CHAMBRE':6000.,'IMMEUBLE':150.,'ANCRAGE FACADE':100.})
    components=dict(civil=infrastructure_quote['cost_mad'],ptech=sum(support_prices[k]*v for k,v in point_counts.items()),
        cable=cable_price,boxes=sum(PBO_PRICES[r['CAPACITE']] for r in pbo)+sum(policy.get('bpe_per_144',650.)*r['CAPACITE']/144 for r in bpe),
        pm=sum(r['price'] for r in p['full_service_contract']['pm_selection']))
    if p['physical_design']['counts']!=dict(point_counts) or abs(p['physical_design']['civil_m']-civil)>.001:
        raise ValueError('PHYSICAL_METADATA_STALE')
    return dict(status='PASS',households=sum(r['properties']['NB_LOC_TOT'] for r in indexes['IMB'].values()),
        buildings=len(indexes['IMB']),layer_counts=quality['counts'],pbo_count=len(pbo),bpe_count=len(bpe),
        pbo_capacity_counts=dict(Counter(r['CAPACITE'] for r in pbo)),pbo_ports=sum(r['CAPACITE'] for r in pbo),
        ptech_types=dict(point_counts),cable_m=sum(cable_lengths.values()),exterior_cable_m=external,riser_plan_cable_m=indoor,
        civil_unique_m=civil,length_objective_m=sum(cable_lengths.values())+civil,cost_components=components,
        total_mad_with_10percent=1.1*sum(components.values()),capacity_checks=capacity,
        **({'infrastructure_cost_audit':infrastructure_quote} if p.get('cost_policy',{}).get('infrastructure_unit_prices_mad') is not None else {}),
        mandatory_missing_count=quality['missing_required_count'],quality=quality,supports=support_audit,zones=zone_audit,
        max_carrier_error_m=max_carrier_error,official_acceptance=False,unknown_vertical_length_included=False)
