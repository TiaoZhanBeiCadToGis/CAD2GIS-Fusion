"""Adapt an admitted public route tree and private risers to the 141 fields.

Only optical equipment, physical branches and 100 metre pulling spans create
technical points. Polyline bends remain geometry. Transport is retained from
the seed; household demand never sizes its existing equipment.
"""
from collections import Counter
from copy import deepcopy
import math

import networkx as nx
from pyproj import CRS, Transformer
from shapely.geometry import LineString, Point, mapping, shape
from shapely.ops import substring, transform, unary_union

from cad2gis.scene.models import fingerprint
from .design_field_convergence import enrich_design_fields, validate_field_convergence
from .design_service_zones import build_service_zones
from .eight_layer_output import load_schema
from .full_service_candidates import CABLE_PRICES, PM_SPECS, verify_and_quote


TOLERANCE = 1e-4


def validate_optical_tree(graph,root,*,root_outlet_limit=5):
    if type(root_outlet_limit) is not int or not 1<=root_outlet_limit<=6:raise ValueError('GOAL_PM_OUTLET_LIMIT')
    if (not nx.is_arborescence(graph) or graph.in_degree(root)!=0
            or any(graph.out_degree(n)>(root_outlet_limit if n==root else 5) for n in graph)):
        raise ValueError('GOAL_OPTICAL_TREE_OR_SIX_ATTACHMENT_LIMIT')


def _index(package, layer):
    return {r['properties']['CODE']: r for r in package['layers'][layer]}


def validate_fixed_building_metadata(package, source_buildings, profile):
    """Keep source facts fixed, allowing only evidenced official binary encoding.

    A source ``0`` and domain ``NON`` carry the same observation. The ordinary
    field convergence pass records that encoding change; it is not permission
    to alter demand, identity, coordinates or any other source attribute.
    """
    from .design_field_convergence import _domains, _flag
    schema=load_schema()['IMB']
    domains=_domains(profile.get('value_domain_profile','morocco'))
    events={}
    for event in package.get('field_evidence',[]):
        if event.get('layer')=='IMB':
            events.setdefault((event.get('code'),event.get('field')),[]).append(event)
    actual=_index(package,'IMB');normalizations=[]
    if set(actual)!=set(source_buildings):raise ValueError('GOAL_FIXED_BUILDING_METADATA_CHANGED')
    for code,row in actual.items():
        before=source_buildings[code]
        if row['geometry']!=before['geometry'] or set(row['properties'])!=set(before['properties']):
            raise ValueError('GOAL_FIXED_BUILDING_METADATA_CHANGED')
        for field,value in row['properties'].items():
            old=before['properties'][field]
            if field=='BPE_CODE' or value==old:continue
            official_binary=(schema.get(field,{}).get('type')=='Text' and
                {'OUI','NON'}<=set(domains.get(('IMB',field),())) and value in {'OUI','NON'} and
                _flag('IMB',field,old,domains)==value)
            evidence=events.get((code,field),[])
            event=evidence[0]if len(evidence)==1 else {}
            proven=(event.get('basis')=='RULE_INFERRED' and
                event.get('rule_id')=='DOMAIN_BINARY_FLAG_TO_FRENCH_YN' and
                'raw_value'in event and type(event['raw_value'])is type(old) and event['raw_value']==old and
                event.get('value')==value and 'OFFICIAL_VALUE_DOMAIN:IMB.'+field in event.get('source_refs',[]))
            if not official_binary or not proven:raise ValueError('GOAL_FIXED_BUILDING_METADATA_CHANGED')
            normalizations.append(dict(layer='IMB',code=code,field=field,source_value=old,delivery_value=value,
                rule_id=event['rule_id'],source_refs=deepcopy(event['source_refs'])))
    return normalizations


def _point(value):
    geometry = shape(value)
    if geometry.geom_type != 'Point' or geometry.is_empty or not geometry.is_valid:
        raise ValueError('GOAL_POINT_GEOMETRY')
    return geometry


def _line(value, start, end):
    line = shape(value)
    if line.geom_type != 'LineString' or line.is_empty or not line.is_valid or not line.is_simple:
        raise ValueError('GOAL_LINE_GEOMETRY')
    coords = list(line.coords)
    if Point(coords[0]).distance(start) > TOLERANCE:
        coords.reverse()
    if Point(coords[0]).distance(start) > TOLERANCE or Point(coords[-1]).distance(end) > TOLERANCE:
        raise ValueError('GOAL_EDGE_ENDPOINT')
    coords[0], coords[-1] = start.coords[0], end.coords[0]
    return LineString(coords)


def adapt_goal_network(seed_package, original, profile, network):
    """Return an independently verified package and adapter audit.

    District topology is the ``optimize_distribution_tree`` result. Its target
    nodes bind building slot zero; remaining slots form that building's own
    private riser chain. All supplied points and route lines use metric_crs.
    """
    if seed_package.get('input_contract_kind')=='FIXED_ASSETS_WITHOUT_EXISTING_NETWORK':
        from .generic_seed_contract import validate_generic_seed
        validate_generic_seed(seed_package,original)
        # A valid frozen seed is insufficient if an intermediate network has
        # substituted a district's building models or moved a real building to
        # another real PM. Rebind the complete payload before generating rows.
        from generic_source_contract import validate_input_contract
        frozen_buildings=seed_package['_input_buildings']
        source_pms={r.get('properties',r)['CODE']for r in original['layers']['SITE']
            if r.get('properties',r).get('TYPE')=='PM'}
        districts=network.get('districts',[])
        pm_codes=[district.get('pm_code')for district in districts]
        if len(set(pm_codes))!=len(pm_codes)or set(pm_codes)!=source_pms:
            raise ValueError('GOAL_PM_DISTRICT_COVERAGE')
        actual_buildings={}
        for district in districts:
            models=district.get('buildings')
            if not isinstance(models,dict):raise ValueError('GOAL_BUILDING_IDENTITY')
            for imb,building in models.items():
                if imb not in frozen_buildings or imb in actual_buildings:
                    raise ValueError('GOAL_BUILDING_IDENTITY')
                if frozen_buildings[imb].get('pm_code')!=district['pm_code']:
                    raise ValueError('GOAL_FROZEN_PM_ASSIGNMENT:'+imb)
                actual_buildings[imb]=building
        validate_input_contract(original,actual_buildings,seed_package['_input_source_contract'])
    else:
        validate_field_convergence(seed_package)
    metric = CRS.from_user_input(network['metric_crs'])
    if not metric.is_projected or abs(metric.axis_info[0].unit_conversion_factor - 1.) > 1e-9:
        raise ValueError('GOAL_METRIC_CRS')
    project = Transformer.from_crs(seed_package['crs'], metric, always_xy=True).transform
    unproject = Transformer.from_crs(metric, seed_package['crs'], always_xy=True).transform
    schema = load_schema()
    out = deepcopy(seed_package)
    for key in ('field_convergence', 'quality', 'source_attribute_migration', 'identity_normalization',
                'scope_projection', 'building_support_context', 'shared_well_optimization', 'service_zone_design'):
        out.pop(key, None)
    audit = dict(version='1', network_digest=fingerprint(network), seed_digest=fingerprint(seed_package),
        coalesced_degree_two_nodes=[], pulling_span_points=[], preserved_transport_codes=[],
        source_service_locations_preserved=True, assumptions=[], global_optimum_claimed=False)
    old_index = {layer: _index(seed_package, layer) for layer in schema}
    old_evidence = {(e['layer'], e['code'], e['field']): e for e in seed_package['field_evidence']}
    original_index = {layer: {r.get('properties', r)['CODE']: r for r in rows}
        for layer, rows in original.get('layers', {}).items()}
    transport = {c for c, r in old_index['CABLE'].items() if r['properties']['TYPE_CABLE'] == 'TRANSPORT'}
    transport_boxes = {c for k in transport for c in (old_index['CABLE'][k]['properties']['ORIGINE'],
        old_index['CABLE'][k]['properties']['EXTREMITE']) if c in old_index['BOITE']}
    transport_infra = {k for c in transport for k in seed_package['association_expectations']['cable_paths'][c]}
    transport_supports = {old_index['BOITE'][c]['properties']['CODE_PTC'] for c in transport_boxes}
    transport_supports |= {old_index['INFRASTRUCTURE'][c]['properties'][f]
        for c in transport_infra for f in ('ORIGINE', 'EXTREMITE')}
    keep = dict(BOITE=transport_boxes, CABLE=transport, PTECH=transport_supports, INFRASTRUCTURE=transport_infra)
    for layer, codes in keep.items():
        out['layers'][layer] = [deepcopy(r) for r in seed_package['layers'][layer] if r['properties']['CODE'] in codes]
    out['layers']['ZPM'], out['layers']['ZNRO'] = [], []
    out['absence_reasons'].update(ZPM='REBUILD_SERVICE_ZONE', ZNRO='REBUILD_SERVICE_ZONE')
    out['relationships'] = dict(model_codes=[], premise_pbo=[], cable_infrastructure=[], boite_support=[])
    paths = {c: deepcopy(seed_package['association_expectations']['cable_paths'][c]) for c in sorted(transport)}
    audit['preserved_transport_codes'] = sorted(transport)
    used = {r['properties']['CODE'] for rows in seed_package['layers'].values() for r in rows}
    used |= {r.get('properties', r).get('CODE') for rows in original.get('layers', {}).values() for r in rows}
    serial = Counter()
    plate = next((r['properties']['REF_PLAQUE'] for r in out['layers']['SITE'] if r['properties']['REF_PLAQUE']), 'DESIGN')
    namespace = profile.get('design_code_namespace',plate if len(plate) <= 7 else fingerprint(plate)[:7].upper())
    if not isinstance(namespace,str) or not namespace or any(c not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-' for c in namespace):
        raise ValueError('GOAL_CODE_NAMESPACE')
    pm_specs=profile.get('pm_specs',PM_SPECS)
    if not pm_specs or any(type(cap) is not int or cap<=0 or not isinstance(price,(int,float)) or not math.isfinite(price) or price<=0 for cap,price in pm_specs):
        raise ValueError('GOAL_PM_CATALOG')
    pm_specs=sorted(pm_specs)

    def code(prefix):
        while True:
            serial[prefix] += 1
            if serial[prefix] > 9999:
                raise ValueError('GOAL_FOUR_DIGIT_CODE_SPACE')
            value = prefix + f'{serial[prefix]:04d}'
            if value not in used:
                used.add(value)
                return value

    def emit(layer, identifier, geometry, **values):
        props = dict.fromkeys(schema[layer])
        props.update(CODE=identifier, **values)
        geographic = mapping(transform(unproject, geometry))
        if 'X' in props:
            props.update(X=geographic['coordinates'][0], Y=geographic['coordinates'][1])
        row = dict(geometry=geographic, properties=props)
        out['layers'][layer].append(row)
        return row

    supports = {c: r for c, r in old_index['PTECH'].items() if c in transport_supports}
    support_points = {c: transform(project, shape(r['geometry'])) for c, r in supports.items()}

    def support(point, *, kind='CHAMBRE', nature=None, reuse=True, reason='PHYSICAL_BRANCH_OR_OPTICAL_DEVICE'):
        if reuse:
            colocated = sorted(c for c, where in support_points.items() if where.distance(point) <= TOLERANCE)
            if colocated:
                return colocated[0]
        if kind not in {'CHAMBRE', 'IMMEUBLE', 'ANCRAGE FACADE'}:
            raise ValueError('GOAL_SOURCE_SUPPORT_TYPE')
        identifier = code({'CHAMBRE': 'UNF-CHA-', 'IMMEUBLE': 'UNF-IMM-', 'ANCRAGE FACADE': 'UNF-FAC-'}[kind])
        row = emit('PTECH', identifier, point, NOM=identifier, TYPE=kind,
            NATURE=nature or ('L2T' if kind == 'CHAMBRE' else 'PBOI' if kind == 'IMMEUBLE' else 'AUTRE'),
            NB_BOITIERS=0, STATUT='EN PROJET', COMMENT='PROPOSED;' + reason)
        supports[identifier], support_points[identifier] = row, point
        return identifier

    def infrastructure(line, a, b, *, indoor=False):
        identifier = code('UNF-INF-')
        emit('INFRASTRUCTURE', identifier, line, NOM=identifier, ORIGINE=a, EXTREMITE=b,
            TYPE='COLONNE MONTANTE' if indoor else 'SOUTERRAIN',
            COMPOSITION=None if indoor else '2WAY', LONGUEUR=line.length,
            COMMENT='PROPOSED_RISER_PLAN' if indoor else 'COALESCED_PHYSICAL_TREE')
        return identifier

    def cable(origin, target, line, capacity, carriers, *, indoor=False):
        if type(capacity) is not int or capacity not in CABLE_PRICES:
            raise ValueError('GOAL_CABLE_CAPACITY')
        identifier = code(f'CDI-{namespace}-04-')
        emit('CABLE', identifier, line, NOM=identifier, ORIGINE=origin, EXTREMITE=target,
            CAPACITE=capacity, MODE_POSE='COLONNE MONTANTE' if indoor else 'SOUTERRAIN',
            CODE_INFRA=carriers[0] if len(carriers) == 1 else None, LONGUEUR=line.length,
            COMMENT='PRIVATE_BUILDING_RISER_CHAIN' if indoor else 'ADMITTED_PUBLIC_TREE_OPTICAL_PATH')
        paths[identifier] = carriers
        return identifier

    entries, building_ledgers, pm_selection = {}, [], []
    all_pm = {c for c, r in old_index['SITE'].items() if r['properties']['TYPE'] == 'PM'}
    districts = sorted(network['districts'], key=lambda d: d['pm_code'])
    if len({d['pm_code'] for d in districts}) != len(districts) or {d['pm_code'] for d in districts} != all_pm:
        raise ValueError('GOAL_PM_DISTRICT_COVERAGE')
    for district in districts:
        pm, root = district['pm_code'], district['root']
        topology = district['topology']
        if topology.get('status') != 'PASS':
            raise ValueError('GOAL_TOPOLOGY_NOT_ADMITTED')
        points = {n: _point(v) for n, v in district['points'].items()}
        if root not in points or points[root].distance(transform(project, shape(old_index['SITE'][pm]['geometry']))) > TOLERANCE:
            raise ValueError('GOAL_ROOT_SITE_LOCATION')
        graph = nx.Graph()
        for edge in district['edges']:
            a, b = edge['from_node'], edge['to_node']
            if a not in points or b not in points or a == b or graph.has_edge(a, b):
                raise ValueError('GOAL_EDGE_IDENTITY')
            line = _line(edge['geometry'], points[a], points[b])
            if abs(line.length - edge['length_m']) > .001:
                raise ValueError('GOAL_EDGE_MEASURED_LENGTH')
            graph.add_edge(a, b, geometry=line)
        if not nx.is_tree(graph) or root not in graph:
            raise ValueError('GOAL_PUBLIC_TREE_REQUIRED')
        targets = {b['entry_node'] for b in district['buildings'].values()}
        if len(targets) != len(district['buildings']) or not targets <= set(points):
            raise ValueError('GOAL_BUILDING_ENTRY_NODE_IDENTITY')
        devices = set(topology['devices'])
        if devices & (targets | {root}) or not devices <= set(points):
            raise ValueError('GOAL_OPTICAL_DEVICE_IDENTITY')
        node_codes, node_supports, local_boxes = {root: pm}, {}, {}
        node_supports[root] = support(points[root], reason='PM_SITE_ACCESS')
        for n in sorted(devices):
            capacity = topology['devices'][n]
            if type(capacity) is not int or capacity < 144 or capacity % 144:
                raise ValueError('GOAL_BPE_CAPACITY')
            identifier = code(f'BPE-{namespace}-')
            node_codes[n], node_supports[n] = identifier, support(points[n])
            local_boxes[identifier] = emit('BOITE', identifier, points[n], TYPE='BPE', CAPACITE=capacity,
                NB_LOGEMENT=0, NB_FIBRE_UTIL=0, CODE_PTC=node_supports[n], MODE_POSE='CHAMBRE',
                COMMENT='PROPOSED_OPTICAL_BRANCH_BPE')
        district_units, district_ports = 0, 0
        for imb, building in sorted(district['buildings'].items()):
            if imb not in old_index['IMB'] or imb in entries:
                raise ValueError('GOAL_BUILDING_IDENTITY')
            slots = building['slots']
            private_edges=building.get('private_riser_edges')
            if private_edges is None:
                private_edges=[dict(from_slot=j,to_slot=j+1,geometry=geometry)
                    for j,geometry in enumerate(building.get('riser_geometries',[]))]
                downstream_ports=False
            else:downstream_ports=True
            if not slots or not isinstance(private_edges,list)or len(private_edges)!=len(slots)-1:
                raise ValueError('GOAL_PRIVATE_RISER_CHAIN_CARDINALITY')
            private_graph=nx.DiGraph();private_graph.add_nodes_from(range(len(slots)))
            for edge in private_edges:
                start,end=edge.get('from_slot'),edge.get('to_slot')
                if (type(start)is not int or type(end)is not int or start not in private_graph or
                    end not in private_graph or start==end or private_graph.has_edge(start,end)):
                    raise ValueError('GOAL_PRIVATE_RISER_EDGE_IDENTITY')
                private_graph.add_edge(start,end)
            if not nx.is_arborescence(private_graph)or private_graph.in_degree(0)!=0:
                raise ValueError('GOAL_PRIVATE_RISER_ROOTED_TREE')
            if sum(s['units'] for s in slots) != old_index['IMB'][imb]['properties']['NB_LOC_TOT']:
                raise ValueError('GOAL_BUILDING_FULL_DEMAND')
            slot_codes, slot_points, slot_supports = [], [], []
            for j, slot in enumerate(slots):
                if (type(slot['capacity']) is not int or slot['capacity'] not in profile.get('pbo_capacity_catalog',(12,24))
                        or type(slot['units']) is not int or not 0 < slot['units'] <= slot['capacity']):
                    raise ValueError('GOAL_SLOT_CAPACITY')
                point = _point(slot['geometry'])
                if j == 0 and point.distance(points[building['entry_node']]) > TOLERANCE:
                    raise ValueError('GOAL_BUILDING_ENTRY_SLOT_LOCATION')
                refs = sorted(set(slot.get('source_pbo_codes', ())))
                source = original_index.get('BOITE', {}).get(refs[0]) if len(refs) == 1 else None
                raw = source.get('properties', source) if source else {}
                source_position = source and source.get('geometry') and transform(project, shape(source['geometry'])).distance(point) <= TOLERANCE
                kind, nature = 'IMMEUBLE', 'PBOI'
                if source_position:
                    source_pt = original_index.get('PTECH', {}).get(raw.get('CODE_PTC'))
                    raw_pt = source_pt.get('properties', source_pt) if source_pt else {}
                    if raw_pt.get('TYPE') in {'CHAMBRE', 'IMMEUBLE', 'ANCRAGE FACADE'}:
                        kind, nature = raw_pt['TYPE'], raw_pt.get('NATURE')
                else:
                    audit['source_service_locations_preserved'] = False
                identifier = code(f'PBO-{namespace}-')
                pt = support(point, kind=kind, nature=nature, reuse=False, reason='PRIVATE_BUILDING_PBO_SUPPORT')
                local_boxes[identifier] = emit('BOITE', identifier, point, TYPE='PBO', CAPACITE=slot['capacity'],
                    NB_LOGEMENT=slot['units'], NB_FIBRE_UTIL=slot['units'], CODE_PTC=pt, MODE_POSE='IMMEUBLE',
                    REF_BPE=f"RESEARCH-PBO{slot['capacity']}", COMMENT='PRIVATE_BUILDING_SERVICE;INSTALLATION_UNCONFIRMED')
                rel = dict(premise_code=imb, pbo_code=identifier, allocated_units=slot['units'],
                    allocations={'building-unlocated-households': slot['units']}, service_capacity=slot['capacity'],
                    reserve=0, capacity_basis='WORKBOOK_7_1_PORTS', mounting_confirmed=False)
                if len(refs) == 1:
                    rel['source_pbo_code'] = refs[0]
                    if source:
                        rel['source_service_geometry'] = deepcopy(source['geometry'])
                elif refs:
                    rel['source_pbo_codes'] = refs
                if len(refs) != 1:
                    audit['source_service_locations_preserved'] = False
                out['relationships']['premise_pbo'].append(rel)
                slot_codes.append(identifier); slot_points.append(point); slot_supports.append(pt)
                district_units += slot['units']; district_ports += slot['capacity']
            entries[imb] = slot_codes[0]
            node_codes[building['entry_node']] = slot_codes[0]
            node_supports[building['entry_node']] = slot_supports[0]
            _index(out, 'IMB')[imb]['properties']['BPE_CODE'] = slot_codes[0]
            riser_codes = []
            for edge in private_edges:
                start,end=edge['from_slot'],edge['to_slot']
                line = _line(edge['geometry'], slot_points[start], slot_points[end])
                carrier = infrastructure(line, slot_supports[start], slot_supports[end], indoor=True)
                field='capacity'if downstream_ports else 'units'
                units = sum(slots[index][field]for index in {end}|nx.descendants(private_graph,end))
                cap = next((c for c in CABLE_PRICES if c >= units), None)
                if cap is None:
                    raise ValueError('GOAL_PRIVATE_RISER_CAPACITY')
                cc = cable(slot_codes[start], slot_codes[end], line, cap, [carrier], indoor=True)
                local_boxes[slot_codes[end]]['properties']['CABLE_AMONT'] = cc
                riser_codes.append(cc)
            building_ledgers.append(dict(imb_code=imb, pm_code=pm, entry_pbo=slot_codes[0],
                pbo_chain=slot_codes, riser_cable_codes=riser_codes, access_scope='PRIVATE_OWN_BUILDING',
                public_transit_through_building=False, riser_access_confirmed=False))
        cabinet = next(((cap, price) for cap, price in pm_specs if cap >= district_ports), None)
        if cabinet is None:
            raise ValueError('GOAL_PM_CABINET_CAPACITY')
        pm_selection.append(dict(code=pm, households=district_units, pbo_ports=district_ports,
            capacity=cabinet[0], price=cabinet[1], cabinet_sizing_basis='PBO_TOTAL_PORTS_CONSERVATIVE_RESEARCH_ASSUMPTION'))

        anchors = {n for n in graph if graph.degree(n) != 2} | devices | targets | {root}
        audit['coalesced_degree_two_nodes'] += [pm + ':' + n for n in sorted(set(graph) - anchors)]
        for n in sorted(anchors):
            node_supports.setdefault(n, support(points[n], reason='PHYSICAL_BRANCH_OR_EQUIPMENT'))
        visited, carriers = set(), []
        for start in sorted(anchors):
            for neighbor in sorted(graph[start]):
                if frozenset((start, neighbor)) in visited:
                    continue
                walk, a, b = [start], start, neighbor
                coords = []
                while True:
                    visited.add(frozenset((a, b)))
                    piece = _line(mapping(graph[a][b]['geometry']), points[a], points[b])
                    coords += list(piece.coords) if not coords else list(piece.coords)[1:]
                    walk.append(b)
                    if b in anchors:
                        break
                    following = next(n for n in graph[b] if n != a)
                    a, b = b, following
                line = LineString(coords)
                count = max(1, math.ceil((line.length - 1e-7) / 100.))
                previous = node_supports[start]
                for j in range(count):
                    part = substring(line, line.length * j / count, line.length * (j + 1) / count)
                    if j == count - 1:
                        end = node_supports[b]
                    else:
                        end = support(Point(part.coords[-1]), reason='PULLING_SPAN')
                        audit['pulling_span_points'].append(end)
                    carrier = infrastructure(part, previous, end)
                    carriers.append((carrier, part)); previous = end

        optical = nx.DiGraph()
        optical.add_nodes_from(node_codes)
        for link in sorted(topology['links'], key=lambda r: (r['from_node'], r['to_node'])):
            start, end = link['from_node'], link['to_node']
            walk = link['path_nodes']
            if start in targets:
                raise ValueError('GOAL_PUBLIC_BUILDING_TRANSIT')
            if (start not in node_codes or end not in node_codes or not walk or walk[0] != start or walk[-1] != end
                    or len(set(walk)) != len(walk) or set(walk[1:-1]) & set(node_codes)
                    or any(not graph.has_edge(a, b) for a, b in zip(walk, walk[1:]))):
                raise ValueError('GOAL_OPTICAL_PATH_BINDING')
            coords = []
            for a, b in zip(walk, walk[1:]):
                line = _line(mapping(graph[a][b]['geometry']), points[a], points[b])
                coords += list(line.coords) if not coords else list(line.coords)[1:]
            line = LineString(coords)
            selected = [(c, part) for c, part in carriers if line.buffer(.0005).covers(part)]
            selected.sort(key=lambda item: (line.project(item[1].interpolate(.5, normalized=True)), item[0]))
            if not selected or not unary_union([g for _, g in selected]).buffer(.001).covers(line):
                raise ValueError('GOAL_OPTICAL_CARRIER_COVERAGE')
            cc = cable(node_codes[start], node_codes[end], line, link['capacity'], [c for c, _ in selected])
            local_boxes[node_codes[end]]['properties']['CABLE_AMONT'] = cc
            optical.add_edge(start, end)
        validate_optical_tree(optical,root,root_outlet_limit=profile.get('pm_distribution_outlet_limit',5))

    if set(entries) != set(old_index['IMB']):
        raise ValueError('GOAL_ALL_BUILDINGS_REQUIRED')
    mounts = Counter(r['properties']['CODE_PTC'] for r in out['layers']['BOITE'])
    for row in out['layers']['PTECH']:
        row['properties']['NB_BOITIERS'] = mounts[row['properties']['CODE']]
    out['full_service_contract'] = dict(entry_references=entries, box_policy='GOAL_NETWORK_SLOTS',
        scope='PM_TO_PBO_BUILDING_DISTRIBUTION_FULL_DEMAND', pm_selection=pm_selection,
        source_service_locations_preserved=audit['source_service_locations_preserved'],
        product_capacity_and_riser_access_confirmed=False, vertical_height_estimated=False,
        source_drawing_scope_unchanged=True, global_optimum_claimed=False,
        entry_PBO_may_serve_all_four_storeys_assumption=True)
    out['service_roles'] = dict(version='1', buildings=building_ledgers,
        no_private_building_as_public_transit=True, assumptions=['PRIVATE_RISER_ACCESS_NOT_SURVEYED', 'MERGED_PBO_LOCATIONS_ARE_PROPOSED'])
    if seed_package.get('input_contract_kind')=='FIXED_ASSETS_WITHOUT_EXISTING_NETWORK':
        out['full_service_contract'].pop('entry_PBO_may_serve_all_four_storeys_assumption',None)
        out['full_service_contract']['owned_indoor_tree_from_explicit_bindings']=True
        out['service_roles']['assumptions']=['PRIVATE_INDOOR_ACCESS_REQUIRES_REVIEW','SOURCE_SERVICE_POSITIONS_PRESERVED','NO_HEIGHT_OR_STOREY_COUNT_INFERRED']
    out['relationships']['model_codes'] = [dict(layer=layer, code=r['properties']['CODE'], model_id='GOAL:' + r['properties']['CODE'])
        for layer, rows in out['layers'].items() for r in rows]
    out['relationships']['boite_support'] = [dict(boite_code=r['properties']['CODE'], ptech_code=r['properties']['CODE_PTC'],
        basis='GENERATED_DESIGN', installation_confirmed=False) for r in out['layers']['BOITE']]
    out['relationships']['cable_infrastructure'] = [dict(cable_code=c, infrastructure_code=k, order=j)
        for c, refs in sorted(paths.items()) for j, k in enumerate(refs)]
    out['association_expectations'] = dict(cable_paths=paths, premise_pbo=deepcopy(out['relationships']['premise_pbo']))
    out['field_evidence'] = []
    for layer, rows in out['layers'].items():
        for row in rows:
            for field, value in row['properties'].items():
                key = layer, row['properties']['CODE'], field
                prior = old_evidence.get(key)
                event = deepcopy(prior) if prior and prior['value'] == value else dict(layer=key[0], code=key[1], field=field,
                    value=value, basis='MISSING' if value is None else 'GENERATED_DESIGN',
                    rule_id='ADMITTED_GOAL_NETWORK_ADAPTER', source_refs=['GOAL_NETWORK:' + audit['network_digest']],
                    confidence=0. if value is None else .7, scope='GENERATED_DESIGN', review_status='UNCONFIRMED_DESIGN')
                out['field_evidence'].append(event)
    for layer, rows in out['layers'].items():
        if not rows:
            out['absence_reasons'][layer] = 'NO_ASSET_IN_ADMITTED_NETWORK'
    out = enrich_design_fields(out, profile)
    out.pop('field_convergence'); out.pop('quality')
    oldzone = seed_package.get('service_zone_design')
    if oldzone:
        boundary, boundary_crs, basis, refs = (oldzone['boundary_geometry'], oldzone['boundary_crs'], oldzone['boundary_basis'], oldzone['source_refs'])
    else:
        zones = original.get('layers', {}).get('ZNRO', [])
        if len(zones) != 1:
            raise ValueError('GOAL_SOURCE_ZNRO_BOUNDARY_REQUIRED')
        boundary, boundary_crs, basis, refs = zones[0]['geometry'], original.get('crs', seed_package['crs']), 'SOURCE_ZNRO', ['SOURCE_OBJECT:ZNRO']
    out, zone_audit = build_service_zones(out, boundary, boundary_crs=boundary_crs,
        boundary_basis=basis, source_refs=refs, metric_crs=metric.to_string())
    out = enrich_design_fields(out, profile)
    counts = dict(Counter(r['properties']['TYPE'] for r in out['layers']['PTECH']))
    civil = unary_union([transform(project, shape(r['geometry'])) for r in out['layers']['INFRASTRUCTURE']]).length
    out['physical_design'] = dict(metric_crs=metric.to_string(), counts=counts, civil_m=civil,
        cost=dict(civil_base=340. * civil, technical_points=sum({'CHAMBRE': 6000., 'IMMEUBLE': 150., 'ANCRAGE FACADE': 100.}[k] * v for k, v in counts.items()), chamber_amortization=0.),
        policy=dict(max_pull_span_m=100., chambers_at_geometry_bends=False, chamber_each=6000., building_entry_each=150., facade_each=100.),
        source_transport_preserved=True, permission_confirmed=False, construction_grade=False)
    if out['layers']['SITE'] != seed_package['layers']['SITE']:
        raise ValueError('GOAL_FIXED_SITE_CHANGED')
    audit['fixed_source_binary_normalizations']=validate_fixed_building_metadata(out,old_index['IMB'],profile)
    for c in transport:
        actual=_index(out,'CABLE')[c];before=old_index['CABLE'][c]
        if seed_package.get('input_contract_kind')=='FIXED_ASSETS_WITHOUT_EXISTING_NETWORK':
            if actual['geometry']!=before['geometry']or any(
                actual['properties'].get(field)!=value for field,value in before['properties'].items()
                if value not in (None,'')):
                raise ValueError('GOAL_TRANSPORT_CHANGED')
            for field,value in actual['properties'].items():
                if before['properties'].get(field)in(None,'')and value not in(None,''):
                    out.setdefault('source_transport_inferred_attributes',[]).append(dict(
                        source_cable_code=c,field=field,value=value,original_value=None,
                        object_origin='SOURCE_OBJECT_WITH_SYSTEM_INFERRED_ATTRIBUTE',review_status='PENDING_ENGINEERING_REVIEW'))
                    for evidence in out['field_evidence']:
                        if (evidence['layer'],evidence['code'],evidence['field'])==('CABLE',c,field):
                            evidence.update(basis='GENERATED_DESIGN',scope='GENERATED_DESIGN',
                                rule_id='GENERIC_SOURCE_TRANSPORT_NULL_FIELD_INFERENCE',
                                source_refs=[*profile.get('project_source_refs',[]),'OBSERVED_TRANSPORT:'+c],
                                review_status='PENDING_ENGINEERING_REVIEW')
        elif actual!=before:raise ValueError('GOAL_TRANSPORT_CHANGED')
    audit['verification'] = verify_and_quote(out)
    audit['zone_audit'] = zone_audit
    audit['status'] = 'PASS'
    out['goal_network_adapter'] = dict(version='1', network_digest=audit['network_digest'], seed_digest=audit['seed_digest'],
        source_assets_modified=False, global_optimum_claimed=False)
    return out, audit
