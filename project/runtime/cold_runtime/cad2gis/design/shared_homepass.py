"""Bounded incremental equipment siting over an evidence-qualified carrier graph.

Original service domains remain parent domains. All new objects are proposals;
finite service-unit capacity is never evidence of ports or optical split ratio.
"""

import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass

from cad2gis.scene.models import fingerprint

from .drop_routing import generate_drop_scenario
from .echo.models import EchoProblem
from .echo.solver import solve_echo
from .gap_analysis import GapKind, analyze_engineering_gaps
from .network_graph import EvidenceNetworkGraph, _fact_id, _rows, _text

PENDING = ['AVAILABLE_PORTS_UNVERIFIED', 'MOUNT_PERMISSION_UNVERIFIED',
           'OPTICAL_FUNCTION_UNCONFIRMED', 'FEEDER_FIBRES_UNVERIFIED',
           'ROUTE_PERMISSION_SPAN_AND_OPTICAL_BUDGET_REVIEW']


@dataclass(frozen=True)
class SharedAccessRules:
    device_specs: tuple[tuple[int, float], ...] = ((4, 60.0), (8, 90.0), (16, 140.0))
    feeder_cost_per_m: float = 1.0
    access_cost_per_m: float = 1.0
    time_limit_per_group: float = 10.0

    def __post_init__(self):
        for value in (self.feeder_cost_per_m, self.access_cost_per_m, self.time_limit_per_group):
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value <= 0:
                raise ValueError('SHARED_RULE_POSITIVE_FINITE_REQUIRED')
        if self.feeder_cost_per_m < self.access_cost_per_m or self.time_limit_per_group > 1800:
            raise ValueError('SHARED_RULE_WEIGHTS_OR_LIMIT')
        if not 1 <= len(self.device_specs) <= 16:
            raise ValueError('SHARED_SPECIFICATIONS_REQUIRED')
        capacities = []
        for capacity, cost in self.device_specs:
            if type(capacity) is not int or not 2 <= capacity <= 1000000:
                raise ValueError('SHARED_CAPACITY_INVALID')
            if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost <= 0:
                raise ValueError('SHARED_DEVICE_COST_INVALID')
            capacities.append(capacity)
        if len(set(capacities)) != len(capacities):
            raise ValueError('SHARED_DUPLICATE_CAPACITY')


def _route_record(route):
    return {'geometry_wkb': route.geometry.wkb_hex, 'length_m': route.length_m,
            'support_ids': list(route.support_ids), 'source_object_ids': list(route.source_object_ids),
            'segment_sources': [dict(s) for s in route.segment_sources]}


def _nominal_capacity(row):
    try:
        value = float(_text(row.get('CAPACITE')))
        return int(value) if math.isfinite(value) and value.is_integer() and 0 < value <= 1000000 else None
    except (ValueError, TypeError):
        return None


def _solve_group(parent, baseline, graph, boites, rules, source_digest):
    """Star of real routed feeders: distinct optical cables may reuse a carrier."""
    nominal = _nominal_capacity(boites[parent])
    group = {'parent': parent, 'pending': [], 'oracle_status': 'NOT_RUN',
             'scope': 'FINITE_ORIGINAL_PARENT_DOMAIN', 'demand_count': len(baseline)}
    failures = sorted({failure for row in baseline for failure in row['constraint_failures']})
    if failures:
        group['pending'] = ['BASELINE_HARD_CONSTRAINT_FAIL', *failures]
        return baseline, [], [], group
    if any(a['port_selection_required'] for a in baseline):
        group['pending'] = ['PARENT_FREE_PORT_CAPACITY_EXCEEDED']
        return baseline, [], [], group
    if nominal is None or nominal < len(baseline):
        group['pending'] = ['PARENT_NOMINAL_CAPACITY_REQUIRED' if nominal is None else 'PARENT_CAPACITY_EXCEEDED']
        return baseline, [], [], group
    source_support = graph.mounted_support(parent)
    site_ids = sorted({s for a in baseline for s in a['support_ids']} - {source_support})
    if len(site_ids) > 127 or len(baseline) > 256 or len(baseline) * (len(site_ids) + 1) > 16384:
        group['pending'] = ['FINITE_LOCAL_INPUT_LIMIT']
        return baseline, [], [], group
    feeders, links = {}, {(a['premise'], parent): a for a in baseline}
    for support in site_ids:
        feeder = graph.route_between_supports(source_support, support)
        if feeder.blocking_inputs or feeder.geometry is None:
            continue
        feeders[support] = _route_record(feeder)
        for a in baseline:
            route = graph.route_from_support(support, a['premise'])
            if route.blocking_inputs or route.geometry is None:
                continue
            links[a['premise'], support] = {**a, **_route_record(route)}
    sites = [{'site_id': parent, 'node_id': parent,
              'specifications': [{'spec_id': 'NOMINAL_ONLY', 'capacity': nominal, 'cost': 0.0}],
              'evidence_refs': [parent, 'NOMINAL_NOT_FREE_PORTS']}]
    sites.extend({'site_id': s, 'node_id': s,
                  'specifications': [{'spec_id': f'RESEARCH_{n}', 'capacity': n, 'cost': float(c)}
                                     for n, c in sorted(rules.device_specs)],
                  'evidence_refs': [s, source_digest, 'PROPOSED_MOUNT_UNCONFIRMED']}
                 for s in sorted(feeders))
    problem = EchoProblem(
        problem_id='SHARED:' + parent, source_digest=source_digest,
        policy_ref='SHARED_HOMEPASS_RESEARCH', policy_version='1',
        cost_unit='RESEARCH_SCORE_NOT_CURRENCY', service_unit='SYNTHETIC_HOME_SERVICE_UNIT',
        root=parent, nodes=[parent, *sorted(feeders)],
        demands=[{'demand_id': a['premise'], 'units': 1, 'evidence_refs': [a['premise'], source_digest]}
                 for a in baseline],
        sites=sites, fixed_devices={parent: 'NOMINAL_ONLY'},
        links=[{'demand_id': demand, 'site_id': site,
                'cost': float(route['length_m'] * rules.access_cost_per_m),
                'evidence_refs': route['source_object_ids']}
               for (demand, site), route in sorted(links.items())],
        corridors=[{'corridor_id': support, 'from_node': parent, 'to_node': support,
                    'fixed_cost': float(route['length_m'] * rules.feeder_cost_per_m),
                    'specifications': [{'spec_id': 'SERVICE_UNITS_ONLY', 'capacity': nominal, 'cost': 0.0}],
                    'evidence_refs': route['source_object_ids'], 'evidence_status': 'RESEARCH_ASSUMPTION'}
                   for support, route in sorted(feeders.items())],
        missing_items=PENDING,
    )
    portfolio = solve_echo(problem, count=1, time_limit=rules.time_limit_per_group)
    group.update({'problem': problem.to_record(), 'portfolio': portfolio.to_record()})
    if not portfolio.solutions:
        group['pending'] = ['LOCAL_SOLVER_NO_VERIFIED_INCUMBENT']
        return baseline, [], [], group
    solution = portfolio.solutions[0]
    group.update({'oracle_status': solution.verification.status, 'optimality_scope': solution.optimality_scope})
    baseline_cost = sum(a['length_m'] for a in baseline) * rules.access_cost_per_m
    if solution.verification.status != 'PASS' or solution.total_cost >= baseline_cost - 1e-7:
        return baseline, [], [], group
    loads = Counter(solution.assignments.values())
    devices, selected_feeders, selected = [], [], []
    device_ids = {}
    for site, spec in sorted(solution.devices.items()):
        if site == parent:
            continue
        capacity = next(n for n, _ in rules.device_specs if spec == f'RESEARCH_{n}')
        if not 2 <= loads[site] <= capacity or site not in solution.corridors:
            raise ValueError('SHARED_DEVICE_OR_FEEDER_INVARIANT')
        device_id = 'NEW-BOX-' + fingerprint([source_digest, parent, site])[:16]
        device_ids[site] = device_id
        devices.append({'device_id': device_id, 'original_parent': parent, 'support_id': site,
                        'capacity': capacity, 'load': loads[site],
                        'research_device_cost': float(next(c for n, c in rules.device_specs if n == capacity)),
                        'function': 'DISTRIBUTION_BOX_PBO_FAT_TYPE_UNCONFIRMED',
                        'geometry_wkb': boites['_supports'][site]['geometry'].wkb_hex,
                        'pending': list(PENDING), 'review_required': True})
        selected_feeders.append({**feeders[site], 'device_id': device_id,
                                 'original_parent': parent, 'load': loads[site],
                                 'pending': list(PENDING), 'review_required': True})
    for demand, site in sorted(solution.assignments.items()):
        selected.append({**links[demand, site], 'site_id': device_ids.get(site, site),
                         'pending': list(links[demand, site]['pending'])})
    return selected, devices, selected_feeders, group


def plan_shared_homepass(package, profile, *, rules=None):
    """Recompute the baseline and propose new, parent-bound shared devices."""
    rules = rules or SharedAccessRules()
    if not isinstance(rules, SharedAccessRules):
        raise TypeError('SHARED_RULES_REQUIRED')
    active = {}
    for _, row in package.layers['IMB'].iterrows():
        value = row.get('NB_LOC_TOT')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value not in (0, 1):
            raise ValueError('SHARED_HOMEPASS_ONE_SERVICE_UNIT_REQUIRED')
        if value == 1:
            active[_fact_id('IMB', row)] = row
    if not active:
        raise ValueError('SHARED_ACTIVE_DEMAND_REQUIRED')
    inventory = analyze_engineering_gaps(package, profile)
    gaps = [g.gap_id for g in inventory.gaps if g.kind is GapKind.UNCONNECTED_PREMISE
            and set(g.object_ids).intersection(active)]
    scenario = generate_drop_scenario(package, inventory, gaps, profile)
    graph = EvidenceNetworkGraph.from_input(package, profile)
    boites = _rows(package, 'BOITE')
    boites['_supports'] = _rows(package, 'PTECH')
    facts = {k: [{c: (getattr(r.geometry, 'wkb_hex', None) if c == 'geometry' else _text(r[c])) for c in f.columns}
                 for _, r in f.iterrows()] for k, f in package.layers.items()}
    source_digest = fingerprint({'facts': facts, 'profile': dict(profile), 'rules': asdict(rules),
                                 'input_version': package.manifest.conversion_run_id,
                                 'output_crs': package.manifest.output_crs,
                                 'crs_status': package.manifest.crs_status,
                                 'files': [(f.role, f.reference, f.sha256) for f in package.manifest.files]})
    baseline, by_parent = [], defaultdict(list)
    for c in scenario.candidate_objects:
        premise, parent = c.attributes['premise'], c.attributes['service_boite']
        failures = [v.rule_id for v in c.constraint_results if v.hard_constraint and v.status.value == 'FAIL']
        port_selection = any(v.rule_id == 'CAPACITY_PORT_EVIDENCE' and v.details.get('selection_required')
                             for v in c.constraint_results)
        row = {'premise': premise, 'original_parent': parent, 'site_id': parent,
               'geometry_wkb': c.proposed_geometry.wkb_hex, 'length_m': c.extensions['route_length_m'],
               'support_ids': list(c.extensions['support_ids']),
               'source_object_ids': list(c.source_objects),
               'segment_sources': [dict(s) for s in c.extensions['segment_sources']],
               'constraint_failures': failures,
               'port_selection_required': port_selection,
               'pending': [*PENDING, *('SOURCE_CONSTRAINT_FAILED:' + f for f in failures),
                           *(['PARENT_PORT_SELECTION_REQUIRED'] if port_selection else [])], 'review_required': True}
        baseline.append(row)
        by_parent[parent].append(row)
    baseline.sort(key=lambda a: a['premise'])
    assignments, devices, feeders, groups = [], [], [], []
    for parent, members in sorted(by_parent.items()):
        selected, new_devices, new_feeders, group = _solve_group(
            parent, sorted(members, key=lambda a: a['premise']), graph, boites, rules, source_digest)
        assignments.extend(selected)
        devices.extend(new_devices)
        feeders.extend(new_feeders)
        groups.append(group)
    assignments.sort(key=lambda a: a['premise'])
    support_counts = Counter(d['support_id'] for d in devices)
    colocated = {d['device_id'] for d in devices if support_counts[d['support_id']] > 1}
    for item in [*devices, *feeders, *assignments]:
        if item.get('device_id', item.get('site_id')) in colocated:
            item['pending'].append('COLOCATED_PARENT_DOMAIN_DEVICES')
    base_length = sum(a['length_m'] for a in baseline)
    access_length = sum(a['length_m'] for a in assignments)
    feeder_length = sum(f['length_m'] for f in feeders)
    device_cost = sum(d['research_device_cost'] for d in devices)
    result = {'source_digest': source_digest, 'input_version': package.manifest.conversion_run_id,
            'working_crs': graph.working_crs,
            'rules': asdict(rules), 'construction_grade': False,
            'scope': 'INCREMENTAL_WITHIN_ORIGINAL_PARENT_DOMAINS',
            'baseline': baseline, 'assignments': assignments, 'devices': devices, 'feeders': feeders,
            'groups': groups, 'baseline_scenario': scenario.to_record(),
            'pending_premises': [{'premise': k, 'pending': ['BASELINE_UPSTREAM_OR_ACCESS_EVIDENCE_REQUIRED']
                                 if graph.working_crs else ['CONFIRMED_OUTPUT_CRS_REQUIRED']}
                                 for k in sorted(set(active) - {a['premise'] for a in baseline})],
            'metrics': {'requested_units': len(active), 'baseline_candidates': len(baseline),
                        'shared_candidates': len(assignments), 'original_parent_count': len(groups),
                        'new_device_count': len(devices), 'shared_imbs': sum(d['load'] for d in devices),
                        'new_device_support_count': len(support_counts),
                        'colocated_new_device_supports': sum(n > 1 for n in support_counts.values()),
                        'baseline_access_m': base_length, 'shared_access_m': access_length,
                        'new_feeder_m': feeder_length, 'shared_total_cable_m': access_length + feeder_length,
                        'baseline_score': base_length * rules.access_cost_per_m,
                        'shared_score': access_length * rules.access_cost_per_m +
                                        feeder_length * rules.feeder_cost_per_m + device_cost}}
    result['metrics']['metric_status'] = 'MEASURABLE_CANDIDATE_GEOMETRY' if graph.working_crs else 'UNVERIFIABLE'
    if graph.working_crs is None:
        for key in result['metrics']:
            if key.endswith(('_m', '_score')):
                result['metrics'][key] = None
    return result
