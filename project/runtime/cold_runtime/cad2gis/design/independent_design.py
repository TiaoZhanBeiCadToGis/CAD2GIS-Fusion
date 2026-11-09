"""Independent cold start: own constructive tree, then bounded joint search.

An unsuccessful constructor is not proof of mathematical infeasibility. A
verified current-run incumbent survives optimization limits; historical designs
and completed user solutions are never fallback inputs to this entry point.
"""
from collections import defaultdict, Counter
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import pairwise
import math
import time

import networkx as nx

from cad2gis.scene.models import fingerprint
from .mode_inputs import validate_design_input
from .survey_catalog import build_survey_catalog, _deadline
from .echo.facility_optical import check_facility, solve_facility
from .engineering_profiles import branch_outlet_limit, root_outlet_limit


@dataclass
class IndependentDesignResult:
    status: str
    input_digest: str
    catalog: object
    solution: dict | None
    check: dict
    outcomes: dict
    timings: dict
    search: list
    pending: list
    global_optimum_claimed: bool = False
    settings: dict = field(default_factory=dict)

    def to_record(self):
        return dict(status=self.status, input_digest=self.input_digest,
                    catalog_digest=self.catalog.catalog_digest if self.catalog else None,
                    solution=self.solution, check=self.check, outcomes=self.outcomes,
                    timings=self.timings, search=self.search, pending=self.pending,
                    global_optimum_claimed=False, settings=self.settings)


def _networks(p, allowed_carriers=None):
    terminals = {d['node'] for d in p['demands'].values()}
    graph = nx.DiGraph(); graph.add_nodes_from(p['nodes'])
    rooted=p.get('rooted_backbone');rooted_keys=set(rooted['carrier_ids']) if rooted else None
    for c in p['carriers']:
        if allowed_carriers is not None and c['carrier_id'] not in allowed_carriers:
            continue
        if rooted_keys is not None and c['carrier_id'] not in rooted_keys:continue
        a, b = c['from_node'], c['to_node']
        for x, y in [(a, b), (b, a)]:
            if rooted and rooted['parent'].get(y)!=x:continue
            if x in terminals:
                continue
            if c.get('private_building_nodes') and y not in c['private_building_nodes']:
                continue
            weight=c.get('route_weight_m',c['length_m'])
            if not graph.has_edge(x, y) or weight < graph[x][y]['weight']:
                graph.add_edge(x, y, weight=weight, key=c['carrier_id'])
    return graph


def _rehash(c):
    record = c.to_record(); record.pop('catalog_digest')
    c.catalog_digest = fingerprint(record)


class CurrentPaths:
    def __init__(self, c, allowed_carriers=None):
        self.c = c; self.p = c.problem; self.g = _networks(self.p, allowed_carriers)
        self.allowed = allowed_carriers
        self.lengths = {c['carrier_id']: c['length_m'] for c in self.p['carriers']}
        self.short = {}
        self.existing = defaultdict(list)
        for a in self.p['arcs']:
            self.existing[a['from_node'], a['to_node']].append(a)

    def physical(self, node):
        return self.p['facilities'][node]['node'] if node in self.p['facilities'] else node

    def paths(self, a):
        if a not in self.short:
            self.short[a] = nx.single_source_dijkstra(self.g, a, weight='weight')
        return self.short[a]

    def distance(self, a, b):
        return self.paths(a)[0].get(self.physical(b), float('inf'))

    def ensure(self, a, b):
        if self.existing[a, b] and self.allowed is None:
            return min(self.existing[a, b], key=lambda v: (v['length_m'], v['arc_id']))
        target = self.physical(b); dist, paths = self.paths(a)
        if target not in dist:
            return None
        keys = [self.g[x][y]['key'] for x, y in pairwise(paths[target])]
        for existing in self.existing[a, b]:
            if existing['carriers'] == keys:
                return existing
        sig = [a, b, keys]
        row = dict(arc_id='cold-arc:' + fingerprint(sig), from_node=a, to_node=b,
                   carriers=keys, length_m=sum(self.lengths[k] for k in keys))
        self.p['arcs'].append(row); self.existing[a, b].append(row)
        return row


def make_survey_seed(catalog, *, seed=0, deadline_at=None, _allowed_carriers=None, _full_graph=False, _shortest_routes=False):
    """Pack complete building demand into root-fed capacitated optical subtrees.

    Spatial bottom-up groups of at most product-outlet children give real BPE
    decisions. Profile-gated indoor continuation can share a building feeder.
    """
    p = catalog.problem
    def failed(reason):
        return dict(status='SEED_NOT_FOUND', solution=None, reason=reason,
                    unmet=sorted(catalog.demand_index))
    if catalog.unresolved:
        return failed('UNRESOLVED_FULL_INPUT')
    if not p['demands']:
        return failed('NO_POSITIVE_DEMAND')
    if _full_graph:
        from .full_graph_routing import FullGraphPaths
        if not p.get('routing_search') or _allowed_carriers is not None:raise ValueError('FULL_GRAPH_SEED_POLICY')
        paths=FullGraphPaths(catalog)
    else:paths = CurrentPaths(catalog, _allowed_carriers)
    tree_mode='rooted_backbone' in p and not _full_graph
    from .indoor_transit import initial_feeds
    initial = catalog.initial_assignments;feeds=initial_feeds(p,initial)
    leafloads=feeds['local'];buildings=feeds['heads']
    headkeys={f for keys in buildings.values() for f in keys}
    feedloads={f:feeds['loads'][f] for f in leafloads if f in headkeys}
    maxcap = max(x['capacity'] for x in p['branch_specs'])
    leaves = list(feedloads)
    if len(leaves) <= root_outlet_limit(p):
        bins = [leaves]
    else:
        bins = []; loads = []
        order = sorted(buildings, key=lambda b: (-sum(feedloads[f] for f in buildings[b]), b))
        # Fixed seed rotates deterministic spatial tie breaks, not source scope.
        for b in order:
            _deadline(deadline_at)
            vals = buildings[b]; load = sum(feedloads[f] for f in vals)
            if load > maxcap:
                return failed('BUILDING_EXCEEDS_RESEARCH_BPE_CAPACITY')
            point = catalog.points[p['facilities'][vals[0]]['node']]
            choices = [i for i, v in enumerate(loads) if v+load <= maxcap]
            if tree_mode:
                from .rooted_optical import common_ancestor_sites
                choices=[i for i in choices if common_ancestor_sites(p,[paths.physical(f) for f in [*bins[i],*vals]])]
            if choices:
                def key(i):
                    others = [catalog.points[p['facilities'][f]['node']] for f in bins[i]]
                    distance = min(point.distance(q) for q in others)
                    if tree_mode:
                        common=common_ancestor_sites(p,[paths.physical(f) for f in [*bins[i],*vals]])
                        return (-max(p['rooted_backbone']['distance_m'][n] for n in common),distance,maxcap-loads[i]-load,(i+seed)%max(1,len(bins)))
                    return (distance, maxcap-loads[i]-load, (i+seed) % max(1, len(bins)))
                i = min(choices, key=key); bins[i].extend(vals); loads[i] += load
            else:
                bins.append(list(vals)); loads.append(load)
        if len(bins) > root_outlet_limit(p):
            return failed('CONSTRUCTIVE_BIN_PACK_EXCEEDS_ROOT_OUTLETS')
    active = set(); parent = dict(feeds['parents']); subtree_load = dict(feeds['loads'])
    outlet = max(branch_outlet_limit(p,sp) for sp in p['branch_specs'])
    for items in bins:
        _deadline(deadline_at)
        if len(leaves) <= root_outlet_limit(p):
            parent.update({f: p['root'] for f in items}); continue
        items = list(items)
        while len(items) > 1:
            _deadline(deadline_at)
            # Sort along alternate axes; close siblings share civil support.
            axis = seed % 2
            first = min(items, key=lambda n: (catalog.points[paths.physical(n)].coords[0][axis], n))
            origin = catalog.points[paths.physical(first)]
            group = sorted(items, key=lambda n: (origin.distance(catalog.points[paths.physical(n)]), n))[:outlet]
            if tree_mode:
                from .rooted_optical import common_ancestor_sites
                depth=p['rooted_backbone']['distance_m']
                first=max(items,key=lambda n:(depth[paths.physical(n)],n));group=[first]
                available=common_ancestor_sites(p,[paths.physical(first)])-active
                def near(n):
                    common=available&common_ancestor_sites(p,[paths.physical(n)])
                    return (-max((depth[v] for v in common),default=-1.),n)
                for n in sorted((n for n in items if n!=first),key=near):
                    common=available&common_ancestor_sites(p,[paths.physical(n)])
                    proposal=[*group,n]
                    if common and any(sp['capacity']>=sum(subtree_load[v] for v in proposal) and branch_outlet_limit(p,sp)>=len(proposal) for sp in p['branch_specs']):
                        group=proposal;available=common
                    if len(group)>=outlet:break
                if len(group)<2:return failed('ROOTED_FINITE_COMMON_ANCESTOR_SITE_EXHAUSTED')
            while len(group)>2 and not any(sp['capacity']>=sum(subtree_load[n] for n in group) and branch_outlet_limit(p,sp)>=len(group) for sp in p['branch_specs']):
                group.pop()
            load = sum(subtree_load[n] for n in group)
            candidates = [n for n in p['branches'] if n not in active and n != p['root'] and paths.g.degree(n)]
            def score(n):
                return (sum(paths.distance(n, v)*max(1., math.sqrt(subtree_load[v])) for v in group)
                        + .25*paths.distance(p['root'], n)*math.sqrt(load), n)
            if not candidates:
                return failed('FINITE_BPE_SITES_EXHAUSTED')
            n = min(candidates, key=score)
            if not math.isfinite(score(n)[0]):
                return failed('NO_ROOTED_OPTICAL_PATH')
            active.add(n); subtree_load[n] = load
            for child in group:
                parent[child] = n; items.remove(child)
            items.append(n)
        parent[items[0]] = p['root']
    solution = dict(devices={}, pbos={}, assignments=deepcopy(initial), cables={})
    for f, load in leafloads.items():
        reserve = sum(p['demands'][d]['reserve'] for d, v in initial.items() if v == f)
        opts = [s for s in p['facilities'][f]['specs'] if load+max(reserve, s['reserve']) <= s['capacity']]
        if not opts:
            return failed('GENERATED_INDOOR_PRODUCT_CAPACITY')
        solution['pbos'][f] = min(opts, key=lambda s: (s['cost'], s['spec_id']))['spec_id']
    for n in sorted(active):
        opts = [s for s in p['branch_specs'] if s['capacity'] >= subtree_load[n] and branch_outlet_limit(p,s)>=Counter(parent.values())[n]]
        if not opts:
            return failed('GENERATED_BPE_CAPACITY')
        solution['devices'][n] = min(opts, key=lambda s: (s['cost'], s['spec_id']))['spec_id']
    from .full_graph_routing import known_objective
    from .engineering_quote import carrier_known_cost
    used_carriers=Counter();carrier_cost={r['carrier_id']:(carrier_known_cost(p,r) if known_objective(p) else r['fixed_cost']) for r in p['carriers']}
    for child, par in sorted(parent.items()):
        _deadline(deadline_at)
        opts = [s for s in p['cable_specs'] if s['capacity'] >= subtree_load[child]]
        spec=min(opts,key=lambda s:(s['cost'],s['spec_id'])) if opts else None
        if _full_graph and spec and not _shortest_routes:
            alternatives=paths.alternatives(par,child,count=2,usage=used_carriers,cable_rate=spec['cost'],known_cost=known_objective(p))
            arc=min(alternatives,key=lambda a:(a['length_m']*spec['cost']+
                sum(carrier_cost[k] for k in a['carriers'] if not used_carriers[k]),a['arc_id']),default=None)
        else:arc = paths.ensure(par, child)
        if arc is None or not opts:
            return failed('GENERATED_PATH_OR_CABLE_CAPACITY')
        solution['cables'][arc['arc_id']] = spec['spec_id']
        used_carriers.update(arc['carriers'])
    checked = check_facility(p, solution)
    if checked['status'] != 'PASS':
        return failed('GENERATED_SEED_ORACLE:' + str(checked))
    _rehash(catalog)
    return dict(status='VERIFIED_CURRENT_RUN_SEED', solution=solution, check=checked)


def make_shared_survey_seed(catalog, *, seed=0, deadline_at=None):
    """An independent Steiner approximation supplies *alternative* civil paths.

    Private entries are leaves. It is a proposal checked with cable, device and
    chamber costs afterwards, not a claim that a minimum-length tree minimizes
    the full engineering bill. No historical topology is an input.
    """
    p = catalog.problem; terminals = {d['node'] for d in p['demands'].values()}
    if 'rooted_backbone' in p:
        answer=make_survey_seed(catalog,seed=seed,deadline_at=deadline_at)
        answer['proposal']='CURRENT_FACTS_ROOTED_SHARED_BACKBONE'
        return answer
    graph = nx.Graph(); graph.add_node(p['root']); private = defaultdict(list)
    for c in p['carriers']:
        a, b = c['from_node'], c['to_node']
        if {a, b} & terminals:
            for n in {a, b} & terminals:
                private[n].append(c)
            continue
        if c.get('private_building_nodes'):
            continue
        weight=c.get('route_weight_m',c['length_m'])
        if not graph.has_edge(a, b) or weight < graph[a][b]['weight']:
            graph.add_edge(a, b, weight=weight, key=c['carrier_id'])
    component = nx.node_connected_component(graph, p['root'])
    graph = graph.subgraph(component).copy()
    for n in sorted(terminals):
        opts = [c for c in private[n] if ({c['from_node'], c['to_node']}-{n}) <= component]
        if not opts:
            return dict(status='SEED_NOT_FOUND', solution=None, reason='SHARED_TREE_NO_PUBLIC_ENTRY',
                        unmet=sorted(catalog.demand_index))
        c = min(opts, key=lambda c: (c['length_m'], c['carrier_id']))
        graph.add_edge(c['from_node'], c['to_node'], weight=c.get('route_weight_m',c['length_m']), key=c['carrier_id'])
    _deadline(deadline_at)
    from networkx.algorithms.approximation.steinertree import steiner_tree
    tree = steiner_tree(graph, sorted(terminals | {p['root']}), weight='weight', method='mehlhorn')
    keys = {v['key'] for _, _, v in tree.edges(data=True)}
    answer = make_survey_seed(catalog, seed=seed, deadline_at=deadline_at, _allowed_carriers=keys)
    answer['proposal'] = 'CURRENT_FACTS_STEINER_CIVIL_TREE_NOT_COMPLETE_COST_OPTIMUM'
    return answer


def generate_design(design_input, rules, prices, *, deadline_s, seed, on_progress=None):
    if type(seed) is not int or type(deadline_s) not in (int, float) or not math.isfinite(deadline_s) or deadline_s < 0:
        raise ValueError('INDEPENDENT_DEADLINE_OR_RANDOM_SEED')
    started = time.monotonic(); at = started+deadline_s
    value = validate_design_input(design_input); c = None; solution = None; check = dict(status='NOT_RUN')
    timings = {}; search = []; status = 'UNRESOLVED_FULL_DEMAND'; pending = list(value.pending)
    try:
        _deadline(at)
        c = build_survey_catalog(value, rules, prices, deadline_at=at)
        timings['catalog_s'] = time.monotonic()-started
        if on_progress:
            on_progress(dict(phase='CATALOG', elapsed_s=timings['catalog_s'], unresolved=c.unresolved))
        pending += c.pending
        if c.unresolved:
            pending += sorted(set(c.unresolved.values()))
        else:
            begin = time.monotonic()
            answer = make_survey_seed(c, seed=seed, deadline_at=at)
            timings['constructive_seed_s'] = time.monotonic()-begin
            recovered_tree=False;recovered_full_graph=False
            if answer['solution'] is None and 'backbone_search' in rules:
                from .backbone_search import search_backbones
                begin_trees=time.monotonic()
                trees=search_backbones(c,None,rules,seed=seed,deadline_at=at)
                search.extend(trees['trace']);timings['backbone_search_s']=time.monotonic()-begin_trees
                if on_progress:
                    for row in trees['trace']:on_progress(row)
                if trees['solution'] is not None:
                    c=trees['catalog'];answer=dict(solution=trees['solution'],check=trees['check'])
                    recovered_tree=True
            if answer['solution'] is None and c.problem.get('routing_search'):
                begin=time.monotonic()
                if on_progress:on_progress(dict(phase='FULL_GRAPH_SEED_RECOVERY_START'))
                answer=make_survey_seed(c,seed=seed,deadline_at=at-2.,_full_graph=True)
                recovered_full_graph=answer['solution'] is not None
                row=dict(phase='FULL_GRAPH_SEED_RECOVERY',accepted=recovered_full_graph,
                    cost=answer.get('check',{}).get('budget',{}).get('total_cost'),
                    reason=answer.get('reason'),elapsed_s=time.monotonic()-begin)
                search.append(row)
                if on_progress:on_progress(row)
            if answer['solution'] is None:
                pending.append(answer['reason']); status = 'SEED_NOT_FOUND'
            else:
                solution = answer['solution']; check = answer['check']; status = 'FEASIBLE_RESEARCH'
                search.append(dict(phase='CONSTRUCTIVE_CURRENT_RUN', cost=check['budget']['total_cost']))
                if on_progress:
                    on_progress(search[-1])
                if c.problem.get('routing_search'):
                    if on_progress:on_progress(dict(phase='FULL_GRAPH_CONSTRUCTIVE_PROPOSAL_START',cost=check['budget']['total_cost']))
                    begin=time.monotonic()
                    proposal=(answer if recovered_full_graph else
                        make_survey_seed(c,seed=seed,deadline_at=at-2.,_full_graph=True))
                    from .full_graph_routing import routing_improves,routing_value
                    accepted=(proposal['solution'] is not None and routing_improves(c.problem,check,proposal['check']))
                    if accepted:solution,check=proposal['solution'],proposal['check']
                    row=dict(phase='FULL_GRAPH_CONSTRUCTIVE_PROPOSAL',accepted=accepted,
                        proposed_cost=proposal.get('check',{}).get('budget',{}).get('total_cost'),
                        proposed_cable_m=proposal.get('check',{}).get('budget',{}).get('cable_m'),
                        cost=check['budget']['total_cost'],objective_value=routing_value(c.problem,check),
                        cable_m=check['budget']['cable_m'],civil_m=check['budget']['civil_m'],
                        reason=proposal.get('reason'),elapsed_s=time.monotonic()-begin)
                    search.append(row);timings['full_graph_constructive_s']=time.monotonic()-begin
                    if on_progress:on_progress(row)
                    from .full_graph_routing import improve_full_graph
                    begin=time.monotonic()
                    improved=improve_full_graph(c,solution,deadline_at=at-1.,on_progress=on_progress,seed=seed)
                    solution,check=improved['solution'],improved['check'];search.extend(improved['trace'])
                    timings['full_graph_search_s']=time.monotonic()-begin
                    if time.monotonic()>=at-2.:status='FEASIBLE_RESEARCH_LIMIT'
                else:
                    if 'backbone_search' in rules and not recovered_tree:
                        from .backbone_search import search_backbones
                        begin_trees=time.monotonic()
                        trees=search_backbones(c,solution,rules,seed=seed,deadline_at=at)
                        c,solution,check=trees['catalog'],trees['solution'],trees['check']
                        search.extend(trees['trace']);timings['backbone_search_s']=time.monotonic()-begin_trees
                        if on_progress:
                            for row in trees['trace']:on_progress(row)
                    begin_shared = time.monotonic()
                    shared = make_shared_survey_seed(c, seed=seed, deadline_at=at)
                    accepted = (shared['solution'] is not None and
                                shared['check']['budget']['total_cost'] < check['budget']['total_cost']-1e-6)
                    if accepted:
                        solution = shared['solution']; check = shared['check']
                    search.append(dict(phase='CURRENT_RUN_SHARED_CIVIL_PROPOSAL', accepted=accepted,
                        proposed_cost=shared.get('check', {}).get('budget', {}).get('total_cost'),
                        cost=check['budget']['total_cost'], reason=shared.get('reason')))
                    timings['shared_civil_seed_s'] = time.monotonic()-begin_shared
                    if on_progress:
                        on_progress(search[-1])
                    paths = CurrentPaths(c); facilities = c.problem['facilities']
                    begin = time.monotonic()
                    # Visit all buildings, reselect their floor boxes and nearby BPE
                    # locations together, always checking the complete area oracle.
                    for b in sorted(c.indoor_plans):
                        if at-time.monotonic() < 2.:
                            status = 'FEASIBLE_RESEARCH_LIMIT'; break
                        own = {f for f, r in facilities.items() if r['building'] == b}
                        selected = own & set(solution['pbos'])
                        arcs = {a['arc_id']: a for a in c.problem['arcs']}
                        pars = {arcs[k]['from_node'] for k in solution['cables'] if arcs[k]['to_node'] in selected}
                        active_pars = pars & set(solution['devices'])
                        free = set(own) | active_pars
                        for par in sorted(active_pars):
                            near = sorted((n for n in c.problem['branches'] if n not in solution['devices']),
                                          key=lambda n: (c.points[n].distance(c.points[par]), n))[:2]
                            free.update(near)
                            children = [arcs[k]['to_node'] for k in solution['cables'] if arcs[k]['from_node'] == par]
                            upstream = next(arcs[k]['from_node'] for k in solution['cables'] if arcs[k]['to_node'] == par)
                            for n in near:
                                paths.ensure(upstream, n)
                                for child in children:
                                    paths.ensure(n, child)
                        model_start = time.monotonic()
                        answer = solve_facility(c.problem, seed=solution, free_nodes=free,
                                                time_limit=min(float(rules.get('neighborhood_s', 1.)), max(.05, at-time.monotonic()-1.)))
                        verified = check_facility(c.problem, answer['solution'])
                        if verified['status'] != 'PASS':
                            raise ValueError('INDEPENDENT_OPTIMIZATION_ORACLE:' + str(verified))
                        if verified['budget']['total_cost'] <= check['budget']['total_cost']+1e-6:
                            solution = answer['solution']; check = verified
                        search.append(dict(phase='JOINT_BUILDING_BPE', building=b, status=answer['status'],
                            cost=check['budget']['total_cost'], variables=answer['variables'],
                            model_solve_check_s=time.monotonic()-model_start,
                            solver_s=answer['elapsed_s'], model_build_s=answer['model_build_s'],
                            verification_s=answer['verification_s'], scope=answer['scope']))
                        if on_progress:
                            on_progress(search[-1])
                        if time.monotonic() >= at:
                            status = 'FEASIBLE_RESEARCH_LIMIT'; break
                    timings['joint_search_s'] = time.monotonic()-begin
                    if rules.get('backbone_search',{}).get('district_neighborhoods',0) and at-time.monotonic()>3.:
                        from .backbone_search import improve_districts
                        district=improve_districts(c,solution,count=rules['backbone_search']['district_neighborhoods'],deadline_at=at)
                        solution,check=district['solution'],district['check'];search.extend(district['trace'])
                        if on_progress:
                            for row in district['trace']:on_progress(row)
                    if value.version == '2' and at-time.monotonic()>2.:
                        from .shared_route_refine import improve_shared_routes
                        begin=time.monotonic()
                        refined=improve_shared_routes(c,solution,deadline_at=min(at-1.,begin+45.),rounds=2)
                        solution=refined['solution'];check=refined['check']
                        search.extend(refined['trace'])
                        timings['shared_route_refine_s']=time.monotonic()-begin
                        if on_progress:on_progress(dict(phase='WHOLE_AREA_SHARED_ROUTE_REFINE',cost=check['budget']['total_cost'],elapsed_s=timings['shared_route_refine_s']))
                _rehash(c)
    except TimeoutError:
        status = 'FEASIBLE_RESEARCH_LIMIT' if solution else 'DEADLINE_NO_VERIFIED_SOLUTION'
        if c is not None:
            _rehash(c)
    outcomes = {}
    for row in value.premises:
        key = row['id']
        outcome = ('ZERO_DEMAND' if row['status'] == 'ZERO_DEMAND' else
                   'ROOTED_CANDIDATE' if solution is not None else
                   c.unresolved.get(key, 'NO_VERIFIED_FULL_DESIGN') if c else 'NO_VERIFIED_FULL_DESIGN')
        outcomes[key] = dict(code=row['code'], units=row['units'], status=outcome)
    timings['generation_total_s'] = time.monotonic()-started
    answer = IndependentDesignResult(status, value.input_digest, c, solution, check, outcomes,
                                     timings, search, sorted(set(pending)))
    answer.settings = dict(random_seed=seed, cooperative_generation_budget_s=deadline_s)
    if 'backbone_search' in rules:
        answer.settings['backbone_variant']=c.problem.get('rooted_backbone',{}).get('variant',0) if c else 0
    return answer
