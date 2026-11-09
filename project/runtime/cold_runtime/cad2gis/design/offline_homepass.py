"""Joint finite device/assignment/feeder proposals beyond original carriers."""
import math
from collections import Counter
from copy import deepcopy
from dataclasses import asdict, dataclass

from pyproj import Transformer
from shapely import wkb
from shapely.geometry import LineString, Point
from shapely.ops import substring, transform, unary_union
from shapely.strtree import STRtree

from cad2gis.scene.models import fingerprint

from .echo.models import EchoProblem
from .echo.solver import solve_echo
from .network_graph import EvidenceNetworkGraph, _rows
from .shared_homepass import PENDING, _nominal_capacity, plan_shared_homepass

NEW_PENDING = [*PENDING, 'NEW_BUILD_PERMISSION_UNVERIFIED', 'ROAD_WIDTH_AND_SIDE_UNVERIFIED',
               'SUPPORT_TYPE_AND_FOUNDATION_UNVERIFIED', 'MISSING_WATER_LAND_AND_UTILITY_CONSTRAINTS',
               'BUILDING_ENTRY_AND_PREMISE_IDENTITY_UNVERIFIED']


@dataclass(frozen=True)
class OfflineRules:
    new_build_per_m: float = 2.0
    support_cost: float = 20.0
    support_spacing_m: float = 40.0
    min_offline_m: float = 10.0
    max_gateway_m: float = 40.0
    max_access_m: float = 120.0
    max_new_feeder_m: float = 600.0
    max_sites_per_parent: int = 32
    time_limit_per_parent: float = 10.0

    def __post_init__(self):
        for name, value in asdict(self).items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError('OFFLINE_POSITIVE_FINITE_RULE_REQUIRED:' + name)
        if (self.new_build_per_m < 1 or type(self.max_sites_per_parent) is not int
                or self.max_sites_per_parent > 100 or self.time_limit_per_parent > 1800
                or not 1 <= self.support_spacing_m <= 1000 or self.max_access_m > 1000
                or self.max_gateway_m > 1000 or self.max_new_feeder_m > 10000):
            raise ValueError('OFFLINE_RULE_BOUND')


def _length_cost(route, rules):
    return sum(s['length_m'] * (1 if s['segment_kind'].startswith('EXISTING') else rules.new_build_per_m)
               for s in route['segment_sources'])


def _support_charge(route, rules):
    # Deliberately conservative per-path construction pricing, not deduplicated trench cost.
    return sum(math.ceil(sum(s['length_m'] for s in run) / rules.support_spacing_m) + 1
               for run in _new_runs(route)) * rules.support_cost


def _new_runs(route):
    runs, current = [], []
    for segment in route['segment_sources']:
        if segment['segment_kind'].startswith('NEW_'):
            current.append(segment)
        elif current:
            runs.append(current); current = []
    if current:
        runs.append(current)
    return runs


def _metrics(scenario, rules, measurable=True):
    if not measurable:
        return {'coverage': len(scenario['assignments']), 'research_score': None, 'total_cable_m': None,
                'metric_status': 'UNVERIFIABLE'}
    drops, feeders = scenario['assignments'], scenario['feeders']
    device_score = sum(d['research_device_cost'] for d in scenario['devices'])
    support_score = sum(_support_charge(r, rules) for r in [*drops, *feeders])
    return {'coverage': len(drops), 'new_boxes': len(scenario['devices']),
            'off_original_boxes': sum(d['placement'] == 'OFF_ORIGINAL_ROUTE' for d in scenario['devices']),
            'new_supports': len(scenario.get('new_supports', [])),
            'new_carrier_sections': len(scenario.get('new_branches', [])),
            'access_m': sum(a['length_m'] for a in drops),
            'feeder_m': sum(a['length_m'] for a in feeders),
            'total_cable_m': sum(a['length_m'] for a in [*drops, *feeders]),
            'proposed_last_span_m': sum(s['length_m'] for r in drops for s in r['segment_sources']
                                      if s['segment_kind'] == 'PROPOSED_PREMISE_SPAN'),
            'new_road_and_gateway_sum_m': sum(s['length_m'] for r in [*drops, *feeders]
                                             for s in r['segment_sources'] if s['segment_kind'].startswith('NEW_')),
            'device_score': device_score, 'conservative_support_score': support_score,
            'research_score': sum(_length_cost(r, rules) for r in [*drops, *feeders]) + device_score + support_score,
            'metric_status': 'MEASURABLE_RESEARCH_CANDIDATE'}


def plan_offline_homepass(package, profile, corridors, *, rules=None, shared_result=None):
    rules = rules or OfflineRules()
    shared = deepcopy(shared_result) if shared_result is not None else plan_shared_homepass(package, profile)
    graph = EvidenceNetworkGraph.from_input(package, profile)
    baseline = {'assignments': shared['baseline'], 'devices': [], 'feeders': [], 'groups': []}
    online = {'assignments': shared['assignments'], 'devices': shared['devices'],
              'feeders': shared['feeders'], 'groups': shared['groups']}
    for d in online['devices']:
        d['placement'] = 'ON_ORIGINAL_ROUTE'
    expanded = deepcopy(online)
    result = {'baseline': baseline, 'online': online, 'expanded': expanded,
              'construction_grade': False, 'pending_premises': shared['pending_premises'],
              'working_crs': graph.working_crs, 'rules': asdict(rules),
              'device_specs': shared['rules']['device_specs'],
              'scope': 'FINITE_ORIGINAL_PARENT_DOMAINS_WITH_PROPOSED_NEW_CONSTRUCTION',
              'source_digest': fingerprint([shared['source_digest'], corridors.source_digest, asdict(rules)]),
              'context': {'source_digest': corridors.source_digest, 'excluded': corridors.excluded,
                          'road_side': 'CENTERLINE_CORRIDOR_ANCHOR_NOT_CONFIRMED_MOUNT'}}
    if graph.working_crs is None:
        for s in (baseline, online, expanded):
            s.update(new_supports=[], new_branches=[], metrics=_metrics(s, rules, False))
        return result
    if graph.working_crs != corridors.crs:
        raise ValueError('OFFLINE_CONTEXT_CRS_MISMATCH')
    native = package.layers['IMB'].crs
    forward = Transformer.from_crs(native, graph.working_crs, always_xy=True)
    backward = Transformer.from_crs(graph.working_crs, native, always_xy=True)
    def metric(geometry):
        return transform(forward.transform, geometry)
    def native_wkb(geometry):
        return transform(backward.transform, geometry).wkb_hex
    points = {key: metric(r['geometry']) for key, r in _rows(package, 'IMB').items()}
    supports = {key: metric(r['geometry']) for key, r in _rows(package, 'PTECH').items()
                if isinstance(r['geometry'], Point)}
    original = unary_union([metric(g) for name in ('INFRASTRUCTURE', 'CABLE')
                            for g in package.layers[name].geometry if g is not None and not g.is_empty])
    active = {a['premise'] for a in shared['baseline']}
    active_points = [points[k] for k in sorted(active)]
    demand_tree = STRtree(active_points)
    demand_anchors = {key: corridors.anchor(points[key], rules.max_access_m) for key in sorted(active)}
    used_supports = sorted({s for a in shared['baseline'] for s in a['support_ids']})
    gateways = {}
    for key in used_supports:
        anchor = corridors.anchor(supports[key], rules.max_gateway_m)
        if anchor is not None:
            point = corridors.nodes[anchor]
            connector = LineString([supports[key], point])
            if connector.length < 1e-8 or corridors.clear(connector):
                gateways[key] = anchor
    # Add finite road samples near demands. Road width is unknown: no false curb offset.
    for segment in corridors.segments:
        line = segment['geometry']
        for i in range(math.ceil(line.length / rules.support_spacing_m) + 1):
            point = line.interpolate(min(i * rules.support_spacing_m, line.length))
            if len(demand_tree.query(point, predicate='dwithin', distance=rules.max_access_m)) >= 2:
                corridors.anchor(point, 1e-5)
    corridors.build()
    sites = {key: p for key, p in corridors.nodes.items()
             if key in corridors._graph and p.distance(original) >= rules.min_offline_m
             and not any(b.covers(p) for b in corridors.buildings)
             and len(demand_tree.query(p, predicate='dwithin', distance=rules.max_access_m)) >= 2}
    result['context'].update({'generated_offline_sites': len(sites), 'qualified_gateways': len(gateways)})
    def part(line, kind, source, **extra):
        return {'geometry': line, 'segment_kind': kind, 'source_object_id': source, **extra}
    def record(parts):
        coordinates, segments = [], []
        for s in parts:
            line = s['geometry']
            if line.length < 1e-8:
                continue
            raw = list(line.coords)
            if coordinates and Point(coordinates[-1]).distance(Point(raw[0])) > 1e-6:
                raise ValueError('OFFLINE_ROUTE_DISCONTINUITY')
            coordinates.extend(raw if not coordinates else raw[1:])
            segments.append({k: v for k, v in s.items() if k != 'geometry'} |
                            {'geometry_wkb': native_wkb(line), 'length_m': line.length})
        if len(coordinates) < 2:
            return None
        return {'geometry_wkb': native_wkb(LineString(coordinates)),
                'length_m': sum(s['length_m'] for s in segments), 'segment_sources': segments,
                'source_object_ids': sorted({s['source_object_id'] for s in segments}),
                'support_ids': [], 'pending': list(NEW_PENDING), 'review_required': True}
    def drop(site, premise):
        point, target = sites[site], points[premise]
        direct = LineString([point, target])
        if direct.length > 1e-8 and direct.length <= rules.max_access_m and corridors.clear(direct, target=target):
            return record([part(direct, 'PROPOSED_PREMISE_SPAN', premise)])
        anchor = demand_anchors[premise]
        if anchor is None:
            return None
        steps = corridors.path(site, anchor)
        last = LineString([corridors.nodes[anchor], target])
        if (steps is None or last.length > rules.max_access_m or not corridors.clear(last, target=target)
                or sum(s['geometry'].length for s in steps) + last.length > rules.max_access_m):
            return None
        return record([*steps, part(last, 'PROPOSED_PREMISE_SPAN', premise)])
    def feeder(parent, members, site):
        root = graph.mounted_support(parent)
        choices = []
        for support in sorted({s for a in members for s in a['support_ids']}):
            anchor = gateways.get(support)
            if anchor is None:
                continue
            road_parts = corridors.path(anchor, site)
            if road_parts is None:
                continue
            connector = LineString([supports[support], corridors.nodes[anchor]])
            if connector.length + sum(s['geometry'].length for s in road_parts) > rules.max_new_feeder_m:
                continue
            parts = []
            if support != root:
                route = graph.route_between_supports(root, support)
                if route.geometry is None or route.blocking_inputs:
                    continue
                parts.append(part(metric(route.geometry), 'EXISTING_QUALIFIED_ROUTE', support,
                                  qualified_segment_sources=[dict(s) for s in route.segment_sources]))
            parts.extend([part(connector, 'NEW_GATEWAY_CONNECTOR', support,
                               from_node=support, to_node=anchor), *road_parts])
            value = record(parts)
            if value:
                value.update(gateway_support=support, gateway_road_node=anchor)
                choices.append(value)
        return min(choices, key=lambda r: (_length_cost(r, rules) + _support_charge(r, rules), r['geometry_wkb'])) if choices else None
    boites = _rows(package, 'BOITE')
    selected, devices, feeders, groups = [], [], [], []
    for old_group in shared['groups']:
        parent = old_group['parent']
        members = [a for a in shared['baseline'] if a['original_parent'] == parent]
        fallback = {'assignments': [a for a in online['assignments'] if a['original_parent'] == parent],
                    'devices': [d for d in online['devices'] if d['original_parent'] == parent],
                    'feeders': [f for f in online['feeders'] if f['original_parent'] == parent]}
        group = {'parent': parent, 'pending': list(old_group['pending']), 'oracle_status': 'NOT_RUN'}
        chosen = None
        nominal = _nominal_capacity(boites[parent])
        if not group['pending'] and nominal is not None and len(members) <= 256:
            candidates = []
            for site, position in sites.items():
                near = [a for a in members if position.distance(points[a['premise']]) <= rules.max_access_m]
                if len(near) < 2:
                    continue
                access = {a['premise']: value for a in near if (value := drop(site, a['premise'])) is not None}
                if len(access) < 2:
                    continue
                feed = feeder(parent, members, site)
                if feed is None:
                    continue
                benefit = sum(max(0, _length_cost(a, rules) - _length_cost(access[a['premise']], rules))
                              for a in near if a['premise'] in access)
                candidates.append((benefit - _length_cost(feed, rules) - _support_charge(feed, rules), site, access, feed))
            candidates.sort(key=lambda v: (-v[0], v[1]))
            group['feasible_offline_sites_before_limit'] = len(candidates)
            candidates = candidates[:rules.max_sites_per_parent]
            group['candidate_limit'] = rules.max_sites_per_parent
            chosen = _solve(parent, members, fallback, candidates, sites, rules, result['source_digest'], nominal,
                            native_wkb, group, shared['rules']['device_specs'])
        if chosen is None:
            chosen = fallback
            group['used_online_fallback'] = True
        selected.extend(chosen['assignments']); devices.extend(chosen['devices']); feeders.extend(chosen['feeders'])
        groups.append(group)
    expanded.update(assignments=sorted(selected, key=lambda a: a['premise']), devices=devices, feeders=feeders, groups=groups)
    for device in expanded['devices']:
        device['distance_to_original_m'] = metric(wkb.loads(device['geometry_wkb'], hex=True)).distance(original)
    _construction(expanded, supports, rules, result['source_digest'], metric, native_wkb)
    _co_location(expanded)
    for s in (baseline, online):
        s.update(new_supports=[], new_branches=[])
    for s in (baseline, online, expanded):
        s['metrics'] = _metrics(s, rules)
    return result


def _solve(parent, members, fallback, candidates, positions, rules, digest, nominal, native_wkb, group, specs):
    if not candidates:
        group['pending'].append('NO_REACHABLE_OFFLINE_SITE_WITH_TWO_DEMANDS')
        return None
    feeds, site_meta = {}, {}
    links = {(a['premise'], parent): a for a in members}
    for d in fallback['devices']:
        site = d['device_id']
        site_meta[site] = d
        feeds[site] = next(f for f in fallback['feeders'] if f['device_id'] == site)
        links.update({(a['premise'], site): a for a in fallback['assignments'] if a['site_id'] == site})
    for _, site, access, feed in candidates:
        site_meta[site] = {'placement': 'OFF_ORIGINAL_ROUTE', 'position': positions[site]}
        feeds[site] = feed
        links.update({(premise, site): route for premise, route in access.items()})
    if len(feeds) > 127 or len(links) > 16384:
        group['pending'].append('FINITE_LOCAL_INPUT_LIMIT')
        return None
    specs = [(int(n), float(c)) for n, c in specs]
    problem = EchoProblem(problem_id='OFFLINE:' + parent, source_digest=digest,
        policy_ref='OFFLINE_PUBLIC_CONTEXT_RESEARCH', policy_version='1',
        cost_unit='RESEARCH_SCORE_NOT_CURRENCY', service_unit='SYNTHETIC_HOME_SERVICE_UNIT',
        root=parent, nodes=[parent, *sorted(feeds)],
        demands=[{'demand_id': a['premise'], 'units': 1, 'evidence_refs': [a['premise'], digest]} for a in members],
        sites=[{'site_id': parent, 'node_id': parent, 'specifications': [{'spec_id': 'ORIGINAL', 'capacity': nominal, 'cost': 0.0}],
                'evidence_refs': [parent, 'NOMINAL_NOT_FREE_PORTS']}] +
              [{'site_id': site, 'node_id': site, 'specifications': [{'spec_id': f'R{n}', 'capacity': n, 'cost': c} for n, c in specs],
                'evidence_refs': [site, digest, 'MOUNT_NOT_CONFIRMED']} for site in sorted(feeds)],
        fixed_devices={parent: 'ORIGINAL'},
        links=[{'demand_id': d, 'site_id': s, 'cost': float(_length_cost(r, rules) + _support_charge(r, rules)),
                'evidence_refs': r['source_object_ids']} for (d, s), r in sorted(links.items())],
        corridors=[{'corridor_id': site, 'from_node': parent, 'to_node': site,
                    'fixed_cost': float(_length_cost(feed, rules) + _support_charge(feed, rules)),
                    'specifications': [{'spec_id': 'UNITS_ONLY', 'capacity': nominal, 'cost': 0.0}],
                    'evidence_refs': feed['source_object_ids'], 'evidence_status': 'RESEARCH_ASSUMPTION'} for site, feed in sorted(feeds.items())],
        missing_items=NEW_PENDING)
    portfolio = solve_echo(problem, count=1, time_limit=rules.time_limit_per_parent)
    group.update(problem=problem.to_record(), portfolio=portfolio.to_record())
    if not portfolio.solutions:
        group['pending'].append('NO_VERIFIED_INCUMBENT'); return None
    solution = portfolio.solutions[0]
    group.update(oracle_status=solution.verification.status, optimality_scope=solution.optimality_scope)
    if solution.verification.status != 'PASS' or solution.total_cost > _metrics(fallback, rules)['research_score'] + 1e-6:
        group['pending'].append('NO_VERIFIED_IMPROVEMENT'); return None
    loads = Counter(solution.assignments.values())
    if any(loads[s] < 2 for s in solution.devices if s != parent):
        group['pending'].append('SINGLETON_DEVICE_REJECTED'); return None
    out = {'assignments': [], 'devices': [], 'feeders': []}
    device_ids = {}
    for site, spec in sorted(solution.devices.items()):
        if site == parent:
            continue
        capacity = int(spec[1:])
        identity = 'OFF-BOX-' + fingerprint([digest, parent, site])[:16]
        device_ids[site] = identity
        meta = site_meta[site]
        offline = meta['placement'] == 'OFF_ORIGINAL_ROUTE'
        d = {'device_id': identity, 'original_parent': parent, 'placement': meta['placement'],
             'support_id': None if offline else meta['support_id'],
             'function': 'DISTRIBUTION_BOX_PBO_FAT_TYPE_UNCONFIRMED',
             'capacity': capacity, 'load': loads[site], 'research_device_cost': dict(specs)[capacity],
             'source_site_id': site, 'geometry_wkb': native_wkb(meta['position']) if offline else meta['geometry_wkb'],
             'pending': list(NEW_PENDING if offline else PENDING), 'review_required': True}
        out['devices'].append(d)
        out['feeders'].append({**feeds[site], 'device_id': identity, 'original_parent': parent, 'load': loads[site]})
    for demand, site in sorted(solution.assignments.items()):
        out['assignments'].append({**links[demand, site], 'premise': demand, 'original_parent': parent,
                                   'site_id': device_ids.get(site, site)})
    group['used_online_fallback'] = False
    return out


def _construction(scenario, old_supports, rules, digest, metric, native_wkb):
    points, branches = {}, {}
    # An old mount may be reused only through a selected, qualified attachment.
    # A coordinate match to any other old PTECH is never a mounting relation.
    attachments = {}
    for route in scenario['feeders']:
        old_id, node = route.get('gateway_support'), route.get('gateway_road_node')
        if old_id in old_supports and node:
            attachments.setdefault(node, set()).add(old_id)
    def technical(point, topology_ref, explicit_old=None):
        if explicit_old in old_supports and point.distance(old_supports[explicit_old]) < 1e-7:
            return explicit_old
        if topology_ref[0] == 'ROAD_NODE':
            matches = [key for key in attachments.get(topology_ref[1], ())
                       if point.distance(old_supports[key]) < 1e-7]
            if len(matches) == 1:
                return matches[0]
        key = 'NEW-PTECH-' + fingerprint([digest, topology_ref])[:16]
        if key in points and metric(wkb.loads(points[key]['geometry_wkb'], hex=True)).distance(point) > 1e-6:
            raise ValueError('OFFLINE_SUPPORT_TOPOLOGY_POSITION_CONFLICT')
        points[key] = {'support_id': key, 'geometry_wkb': native_wkb(point),
                       'topology_ref': topology_ref,
                       'support_type': 'POLE_CHAMBER_OR_ANCHOR_UNCONFIRMED',
                       'pending': list(NEW_PENDING), 'review_required': True}
        return key
    def support_at(run, distance, point):
        offset = 0.0
        for s in run:
            length = s['length_m']
            if distance <= offset + length + 1e-7:
                local = min(length, max(0.0, distance - offset))
                if local < 1e-7 or length - local < 1e-7:
                    at_start = local < 1e-7
                    node = s['from_node'] if at_start else s['to_node']
                    if s['segment_kind'] == 'NEW_GATEWAY_CONNECTOR' and at_start:
                        return technical(point, ('EXPLICIT_GATEWAY', node), explicit_old=node)
                    return technical(point, ('ROAD_NODE', node))
                if s['segment_kind'] == 'NEW_ROAD_CORRIDOR':
                    source_distance = s['source_start_m'] + (s['source_end_m'] - s['source_start_m']) * local / length
                    ref = ('ROAD_SEGMENT_POSITION', s['source_object_id'], s['source_segment'], round(source_distance, 6))
                else:
                    ref = ('GATEWAY_POSITION', s['from_node'], s['to_node'], round(local, 6))
                return technical(point, ref)
            offset += length
        raise ValueError('OFFLINE_SUPPORT_DISTANCE_OUTSIDE_RUN')
    for route in [*scenario['feeders'], *scenario['assignments']]:
        for run in _new_runs(route):
            coordinates = []
            for s in run:
                piece = metric(wkb.loads(s['geometry_wkb'], hex=True))
                raw = list(piece.coords)
                if coordinates and Point(coordinates[-1]).distance(Point(raw[0])) > 1e-6:
                    raise ValueError('OFFLINE_CONSTRUCTION_RUN_DISCONTINUITY')
                coordinates.extend(raw if not coordinates else raw[1:])
            line = LineString(coordinates)
            count = math.ceil(line.length / rules.support_spacing_m)
            sources = sorted({s['source_object_id'] for s in run})
            for i in range(count):
                piece = substring(line, line.length * i / count, line.length * (i + 1) / count)
                start = support_at(run, line.length * i / count, Point(piece.coords[0]))
                end = support_at(run, line.length * (i + 1) / count, Point(piece.coords[-1]))
                key = 'NEW-INFRA-' + fingerprint([digest, sorted((start, end)), piece.normalize().wkb_hex, sources])[:16]
                branches[key] = {'branch_id': key, 'from_support': start, 'to_support': end,
                                 'geometry_wkb': native_wkb(piece), 'length_m': piece.length,
                                 'source_object_id': ','.join(sources), 'source_segments': run,
                                 'segment_kind': 'NEW_PROPOSED_CARRIER',
                                 'pending': list(NEW_PENDING), 'review_required': True}
    for d in scenario['devices']:
        if d['placement'] == 'OFF_ORIGINAL_ROUTE':
            d['support_id'] = technical(metric(wkb.loads(d['geometry_wkb'], hex=True)),
                                        ('ROAD_NODE', d['source_site_id']))
    scenario['new_supports'] = list(points.values())
    scenario['new_branches'] = list(branches.values())


def _co_location(scenario):
    locations = Counter(d['geometry_wkb'] for d in scenario['devices'])
    colocated = {d['device_id'] for d in scenario['devices'] if locations[d['geometry_wkb']] > 1}
    flag = 'COLOCATED_PARENT_DOMAIN_DEVICES'
    for row in [*scenario['devices'], *scenario['feeders'], *scenario['assignments']]:
        row['pending'] = [p for p in row['pending'] if p != flag]
        if row.get('device_id', row.get('site_id')) in colocated:
            row['pending'].append(flag)
