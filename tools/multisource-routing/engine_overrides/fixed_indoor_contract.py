"""Explicit fixed-source indoor routes; never an unrestricted IMB endpoint gate."""
from collections import defaultdict
from copy import deepcopy
from itertools import combinations_with_replacement
import math
import networkx as nx
from shapely.geometry import shape
from cad2gis.scene.models import fingerprint


def normalize_imb_reference_codes(package,*,width,namespace):
    """Reversible IDs for endpoints whose source IMB code exceeds field width."""
    out=deepcopy(package);prefix='IMB-'+namespace+'-';aliases={}
    if type(width) is not int or len(prefix.encode('utf-8'))+4>width:raise ValueError('INDOOR_ALIAS_NAMESPACE')
    used={r['properties']['CODE'] for rows in out['layers'].values() for r in rows}
    for row in sorted(out['layers'].get('IMB',[]),key=lambda r:r['properties']['CODE']):
        old=row['properties']['CODE']
        if len(old.encode('utf-8'))<=width:continue
        token=old.rsplit('-',1)[-1];number=int(token) if token.isdigit() and 0<int(token)<=9999 else 1
        while prefix+f'{number:04d}' in used:
            number+=1
            if number>9999:raise ValueError('INDOOR_ALIAS_CODE_SPACE')
        new=prefix+f'{number:04d}';used.add(new);aliases[old]=new;row['properties']['CODE']=new
    if not aliases:return out,aliases
    for layer in ['CABLE','INFRASTRUCTURE']:
        for row in out['layers'].get(layer,[]):
            for f in ['ORIGINE','EXTREMITE']:
                value=row['properties'].get(f)
                if value in aliases:row['properties'][f]=aliases[value]
    rels=out.get('relationships',{})
    for name in ['premise_pbo','service_roles']:
        for row in rels.get(name,[]):
            if row.get('premise_code') in aliases:row['premise_code']=aliases[row['premise_code']]
    for row in rels.get('model_codes',[]):
        if row.get('layer')=='IMB' and row.get('code') in aliases:row['code']=aliases[row['code']]
    for row in out.get('field_evidence',[]):
        if row.get('layer')=='IMB' and row.get('code') in aliases:
            row['code']=aliases[row['code']]
            if row['field']=='CODE':row['value']=aliases.get(row['value'],row['value'])
    if 'premise_pbo' in out.get('association_expectations',{}):out['association_expectations']['premise_pbo']=deepcopy(rels.get('premise_pbo',[]))
    contract=out.get('full_service_contract',{})
    if 'entry_references' in contract:contract['entry_references']={aliases.get(k,k):v for k,v in contract['entry_references'].items()}
    zones=out.get('service_zone_design',{})
    if 'ownership' in zones:zones['ownership']={aliases.get(k,k):v for k,v in zones['ownership'].items()}
    for row in out.get('service_roles',{}).get('buildings',[]):
        if row.get('imb_code') in aliases:row['imb_code']=aliases[row['imb_code']]
    out['source_imb_code_aliases']=dict(source_to_design=aliases,geometry_changed=False,reason='OFFICIAL_ENDPOINT_FIELD_WIDTH')
    return out,aliases


def choose_cable_bundle(required_fibres,prices,*,max_cables=1,mode='COST'):
    if (type(required_fibres) is not int or required_fibres<1 or type(max_cables) is not int
            or not 1<=max_cables<=8 or mode not in {'COST','LENGTH'} or not prices
            or any(type(c) is not int or c<1 or not isinstance(p,(int,float)) or not math.isfinite(p) or p<=0 for c,p in prices.items())):
        raise ValueError('INDOOR_RESOURCE_POLICY')
    feasible=(combo for n in range(1,max_cables+1)
              for combo in combinations_with_replacement(sorted(prices),n) if sum(combo)>=required_fibres)
    rank=(lambda c:(sum(prices[v] for v in c),len(c),sum(c),c)) if mode=='COST' else (lambda c:(len(c),sum(c),c))
    try:return min(feasible,key=rank)
    except ValueError:raise ValueError('INDOOR_CARRIER_CAPACITY_INSUFFICIENT') from None


def indoor_required_fibres(package,owner,target,policy):
    """Size generic private tree links for all downstream reserved PBO ports.

    The terminal IMB connection carries its declared demand envelope. Legacy
    fixed-indoor callers retain their whole-building demand policy unchanged.
    """
    use_ports=policy.get('use_downstream_ports',False)
    if type(use_ports)is not bool:raise ValueError('INDOOR_RESOURCE_POLICY')
    imbs={r['properties']['CODE']:r for r in package['layers']['IMB']}
    demand=imbs[owner]['properties']['NB_LOC_TOT']
    if use_ports and target!=owner:
        owned={r['pbo_code']for r in package['relationships']['premise_pbo']if r['premise_code']==owner}
        entry=package['full_service_contract']['entry_references'].get(owner)
        graph=nx.DiGraph();graph.add_nodes_from(owned)
        for cable in package['layers']['CABLE']:
            p=cable['properties'];a,b=p['ORIGINE'],p['EXTREMITE']
            if a in owned and b in owned:graph.add_edge(a,b)
        if (target not in owned or entry not in owned or not nx.is_arborescence(graph)or
            graph.in_degree(entry)!=0):raise ValueError('INDOOR_PRIVATE_PBO_ROOTED_TREE')
        boxes={r['properties']['CODE']:r for r in package['layers']['BOITE']}
        capacities=[boxes[code]['properties']['CAPACITE']for code in {target}|nx.descendants(graph,target)]
        if any(type(cap)is not int or cap<=0 for cap in capacities):raise ValueError('INDOOR_PBO_PORT_CAPACITY')
        demand=sum(capacities)
    return math.ceil(demand*policy['fibres_per_unit']*(1+policy['reserve_fraction']))


def validate_fixed_indoor_contract(package):
    contract=package.get('fixed_indoor_contract')
    result=dict(status='PASS',terminal_cable_codes=[],terminal_imb_codes=[],minimum_fibres={},parallel_groups={})
    if contract is None:return result
    if contract.get('version')!='1' or not isinstance(contract.get('links'),list):raise ValueError('INDOOR_CONTRACT')
    inventory=package.get('fixed_indoor_source_inventory',{})
    expected=inventory.get('routes',{});policy=contract.get('resource_policy',{})
    if (not expected or inventory.get('digest')!=fingerprint(dict(routes=expected,resource_policy=policy))
            or {r.get('source_cable_code') for r in contract['links']}!=set(expected)
            or len(contract['links'])!=len(expected)):
        raise ValueError('INDOOR_SOURCE_INVENTORY_BINDING')
    if (type(policy.get('fibres_per_unit')) is not int or policy['fibres_per_unit']<1
            or type(policy.get('reserve_fraction')) not in (int,float) or not math.isfinite(policy['reserve_fraction'])
            or not 0<=policy['reserve_fraction']<=1 or type(policy.get('max_parallel_cables')) is not int):
        raise ValueError('INDOOR_RESOURCE_POLICY')
    layers=package['layers'];idx={l:{r['properties']['CODE']:r for r in layers.get(l,[])} for l in ['BOITE','IMB','CABLE','INFRASTRUCTURE']}
    owners=defaultdict(set)
    for r in package.get('relationships',{}).get('premise_pbo',[]):owners[r['pbo_code']].add(r['premise_code'])
    seen=set();groups=set();terminals=set();terminal_counts=defaultdict(int)
    for link in contract['links']:
        owner,a,b=link['premise_code'],link['from_code'],link['to_code'];members=link['member_codes'];carrier=link['carrier_code']
        if (owner not in idx['IMB'] or a not in idx['BOITE'] or idx['BOITE'][a]['properties']['TYPE']!='PBO'
                or owners[a]!={owner} or not members or len(members)!=len(set(members))
                or link['group_id'] in groups or type(link['required_fibres']) is not int or link['required_fibres']<1
                or type(link['max_parallel_cables']) is not int or not 1<=len(members)<=link['max_parallel_cables']<=8):
            raise ValueError('INDOOR_ROUTE_OWNERSHIP_OR_RESOURCE')
        groups.add(link['group_id']);terminal=b in idx['IMB']
        source=expected[link['source_cable_code']]
        if any(link.get(k)!=v for k,v in source.items()):raise ValueError('INDOOR_SOURCE_REFERENCE_CHANGED')
        minimum=indoor_required_fibres(package,owner,b,policy)
        if link['required_fibres']!=minimum or link['max_parallel_cables']!=policy['max_parallel_cables']:
            raise ValueError('INDOOR_DEMAND_ENVELOPE_CHANGED')
        if terminal:
            if b!=owner:raise ValueError('INDOOR_FOREIGN_IMB')
            terminals.add(b)
            terminal_counts[b]+=1
        elif b not in idx['BOITE'] or owners[b]!={owner}:raise ValueError('INDOOR_FOREIGN_PBO')
        mode=link['source_mode_pose']
        if mode not in {'IMMEUBLE','COLONNE MONTANTE','FACADE'}:raise ValueError('INDOOR_SOURCE_MODE')
        if carrier not in idx['INFRASTRUCTURE']:raise ValueError('INDOOR_CARRIER_REFERENCE')
        inf=idx['INFRASTRUCTURE'][carrier]
        if (inf['geometry']!=link['source_carrier_geometry'] or inf['properties']['TYPE']!=link['source_carrier_type']):
            raise ValueError('INDOOR_SOURCE_CARRIER_CHANGED')
        required=link['required_fibres'];left=required
        for c in members:
            if c in seen or c not in idx['CABLE']:raise ValueError('INDOOR_MEMBER_REFERENCE')
            seen.add(c);row=idx['CABLE'][c];p=row['properties']
            if p.get('CODE_INFRA')!=carrier or package.get('association_expectations',{}).get('cable_paths',{}).get(c)!=[carrier]:
                raise ValueError('INDOOR_CARRIER_ASSOCIATION_BINDING')
            if ((p['ORIGINE'],p['EXTREMITE'])!=(a,b) or p['MODE_POSE']!=mode
                    or row['geometry']!=link['source_cable_geometry']
                    or not shape(row['geometry']).is_valid):raise ValueError('INDOOR_SOURCE_ROUTE_CHANGED')
            amount=min(left,p['CAPACITE']);left-=amount
            result['minimum_fibres'][c]=amount;result['parallel_groups'][c]=link['group_id']
            if terminal:result['terminal_cable_codes'].append(c)
        if left:raise ValueError('INDOOR_CARRIER_CAPACITY_INSUFFICIENT')
    if any(n!=1 for n in terminal_counts.values()):raise ValueError('INDOOR_TERMINAL_GROUP_CARDINALITY')
    if any(r['properties']['ORIGINE'] in terminals for r in layers.get('CABLE',[])):raise ValueError('INDOOR_IMB_TRANSIT')
    if any(r['properties']['EXTREMITE'] in terminals and r['properties']['CODE'] not in seen for r in layers.get('CABLE',[])):
        raise ValueError('INDOOR_UNDECLARED_IMB_CONNECTION')
    result['terminal_cable_codes'].sort();result['terminal_imb_codes']=sorted(terminals)
    return result
