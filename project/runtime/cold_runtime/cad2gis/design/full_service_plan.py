"""Source-based building groups and explicit full-port design checks.

An IMB reference anchors a riser component; it is not an exhaustive PBO list.
Workbook 7.1/7.2 are distinct from occupied-household conservation.
"""
from collections import Counter
from itertools import combinations_with_replacement

import networkx as nx


def audit_building_groups(buildings, boxes, cables):
    pbo = {r['CODE']: r for r in boxes if r['TYPE'] == 'PBO'}
    graph = nx.Graph(); graph.add_nodes_from(pbo)
    risers = [r for r in cables if r.get('MODE_POSE') == 'COLONNE MONTANTE']
    graph.add_edges_from((r['ORIGINE'], r['EXTREMITE']) for r in risers)
    groups = []; errors = []; claimed = set()
    for component in sorted(nx.connected_components(graph), key=lambda c: sorted(c)):
        owners = [b for b in buildings if b.get('BPE_CODE') in component]
        # Some source drawings terminate the explicit indoor chain at the IMB.
        # That node is service evidence, not another PBO or an ambiguous owner.
        permitted = set(pbo) | ({owners[0]['CODE']} if len(owners)==1 else set())
        if len(owners) != 1 or not component <= permitted:
            errors.append(dict(reason='NON_UNIQUE_BUILDING_COMPONENT', nodes=sorted(component),
                               owners=[b['CODE'] for b in owners])); continue
        building = owners[0]; claimed.add(building['CODE']); anchor = building['BPE_CODE']
        members=component & set(pbo)
        local = [r for r in risers if r['ORIGINE'] in members and r['EXTREMITE'] in members]
        terminals=[r['CODE'] for r in risers if r['ORIGINE'] in component and r['EXTREMITE'] in component
                   and building['CODE'] in (r['ORIGINE'],r['EXTREMITE'])]
        allocated = sum(int(pbo[c]['NB_LOGEMEN']) for c in members)
        direction = 'UPSTREAM_REFERENCE' if any(r['ORIGINE'] == anchor for r in local) else 'DOWNSTREAM_REFERENCE' if local else 'SINGLE'
        exterior = [r for r in cables if r.get('MODE_POSE') != 'COLONNE MONTANTE' and r['EXTREMITE'] in component]
        if allocated != int(building['NB_LOC_TOT']):
            errors.append(dict(reason='BUILDING_HOUSEHOLD_MISMATCH', building=building['CODE']))
        groups.append(dict(imb_code=building['CODE'], demand=int(building['NB_LOC_TOT']),
            anchor_pbo=anchor, anchor_direction=direction, pbo_codes=sorted(members),
            pbo_count=len(members), allocated_units=allocated,
            pbo_ports=sum(int(pbo[c]['CAPACITE']) for c in members),
            riser_cables=[r['CODE'] for r in local], exterior_incoming_cables=[r['CODE'] for r in exterior],
            terminal_service_cables=terminals,
            pbo_records=[{k: v for k, v in pbo[c].items() if k != 'geometry'} for c in sorted(members)]))
    for b in buildings:
        if b['CODE'] not in claimed: errors.append(dict(reason='BUILDING_UNRESOLVED', building=b['CODE']))
    violations = [dict(pbo_code=k, capacity=int(r['CAPACITE']),
        households=int(r.get('NB_LOGEMEN', 0)), required_fibres=int(r.get('NB_FIBRE_U', r.get('NB_LOGEMEN', 0))))
        for k, r in pbo.items() if int(r.get('NB_FIBRE_U', r.get('NB_LOGEMEN', 0))) > int(r['CAPACITE'])]
    return dict(status='PASS' if not errors else 'UNRESOLVED', buildings=sorted(groups, key=lambda r: r['imb_code']),
        building_count=len(buildings), pbo_count=len(pbo), total_units=sum(int(b['NB_LOC_TOT']) for b in buildings),
        riser_count=len(risers), anchor_roles=dict(Counter(r['anchor_direction'] for r in groups)),
        capacity_7_1_violations=violations, association_errors=errors)


def box_combinations(demand, capacities=(12, 24), max_boxes=4):
    """All nonredundant capacity multisets, not a predetermined box count."""
    if type(demand) is not int or demand <= 0: raise ValueError('FULL_SERVICE_DEMAND')
    return [combo for n in range(1, max_boxes + 1) for combo in combinations_with_replacement(sorted(capacities), n)
            if sum(combo) >= demand and sum(combo) - min(combo) < demand]


def capacity_check(nodes, edges):
    """Replay occupied demand on each link and full ports at PM outlets.

    Workbook 7.2 specifies PM-origin total capacity. It does not require every
    intermediate branch to reserve every unused terminal port.
    """
    graph = nx.DiGraph(); graph.add_nodes_from(nodes)
    errors = []; grouped={}; effective=[]
    for edge in edges:
        minimum=edge.get('minimum_required_fibres',0)
        if type(minimum) is not int or minimum<0:errors.append(dict(reason='CABLE_MINIMUM_FIBRES',code=edge['code']))
        group=edge.get('parallel_group')
        if group:
            if group in grouped:
                item=grouped[group]
                if (item['origin'],item['end'])!=(edge['origin'],edge['end']):errors.append(dict(reason='PARALLEL_GROUP_ENDPOINT',code=edge['code']))
                item['capacity']+=edge['capacity'];item['minimum_required_fibres']+=minimum
                item['code']=group
            else:
                item=dict(edge,minimum_required_fibres=minimum);grouped[group]=item;effective.append(item)
        else:effective.append(dict(edge,minimum_required_fibres=minimum))
    edges=effective
    for e in edges:
        if e['origin'] not in nodes or e['end'] not in nodes or e['origin'] == e['end']:
            errors.append(dict(reason='CABLE_ENDPOINT', code=e['code']))
        if graph.has_edge(e['origin'], e['end']): errors.append(dict(reason='PARALLEL_OPTICAL_PARENT', code=e['code']))
        graph.add_edge(e['origin'], e['end'])
    if errors or not nx.is_directed_acyclic_graph(graph) or any(graph.in_degree(k) > 1 for k in graph):
        return dict(status='FAIL', errors=errors + [dict(reason='OPTICAL_TREE')], pm=[], required_cores={})
    for k, r in nodes.items():
        if r['kind'] == 'PBO' and (r.get('units', 0) > r['capacity'] or r.get('reserved_fibres', r.get('units', 0)) > r['capacity']):
            errors.append(dict(reason='WORKBOOK_7_1', code=k))
    pms = [k for k, r in nodes.items() if r['kind'] == 'PM']; required = {}; summaries = []
    for e in edges:
        target = e['end']
        # Transport cores have a separately declared splitting policy; workbook
        # 7.2 applies specifically to PM-origin DISTRIBUTION cables.
        if nodes[target]['kind'] == 'PM' or any(nodes[n]['kind'] == 'PM' for n in nx.descendants(graph, target)):
            # A new explicit upstream contract supplies an independently
            # checked conservative minimum; legacy source transport has none.
            minimum=e.get('minimum_required_fibres',0)
            if e.get('upstream_requirement'):
                required[e['code']]=minimum
                if e['capacity']<minimum:errors.append(dict(reason='UPSTREAM_CAPACITY',code=e['code'],required=minimum))
            continue
        downstream = {target} | nx.descendants(graph, target)
        load = sum(nodes[n].get('capacity', 0) if nodes[e['origin']]['kind']=='PM' else nodes[n].get('reserved_fibres', nodes[n].get('units',0))
                   for n in downstream if nodes[n]['kind'] == 'PBO')
        load=max(load,e.get('minimum_required_fibres',0))
        required[e['code']] = load
        if e['capacity'] < load: errors.append(dict(reason='DOWNSTREAM_CAPACITY', code=e['code'], required=load))
    for pm in pms:
        descendants = nx.descendants(graph, pm)
        pbos = [n for n in descendants if nodes[n]['kind'] == 'PBO']
        ports = sum(nodes[n]['capacity'] for n in pbos)
        cores = sum(e['capacity'] for e in edges if e['origin'] == pm and nodes[e['end']]['kind'] != 'PM')
        if ports > cores: errors.append(dict(reason='WORKBOOK_7_2', code=pm))
        if any(nodes[n]['kind'] == 'PBO' and n not in descendants for n in nodes if nodes[n].get('pm') == pm):
            errors.append(dict(reason='PBO_UNREACHABLE', code=pm))
        summaries.append(dict(pm=pm, pbo_count=len(pbos), pbo_ports=ports, outgoing_cores=cores,
                              households=sum(nodes[n].get('units', 0) for n in pbos)))
    owned = set().union(*(nx.descendants(graph, k) for k in pms)) if pms else set()
    if any(r['kind'] == 'PBO' and k not in owned for k, r in nodes.items()): errors.append(dict(reason='UNROOTED_PBO'))
    return dict(status='PASS' if not errors else 'FAIL', errors=errors, pm=summaries, required_cores=required)
