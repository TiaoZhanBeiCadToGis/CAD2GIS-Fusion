"""Bounded joint optical cuts and cable sizing on an admitted physical tree.

The public physical tree is fixed. Removing an optical junction can make
several cables share its physical trunk; retaining it bundles that trunk.
No route producer, service assignment or geometry repair is invoked here.
"""
from collections import Counter
import math
import time

import networkx as nx


FO_PRICES = {12: 22., 24: 28., 48: 40., 72: 52., 144: 88., 288: 160.}
CAPACITIES = (12, 24, 48, 72, 144, 288)


def optimize_distribution_tree(tree, root, targets, mode='COST', seconds=10,
                               on_progress=None, *, price_supports=False,root_outlet_limit=5):
    """Optimize optional public BPE positions, returning a replayable tree.

    Root cables reserve the full downstream PBO ports (7.2); subsequent cables
    carry occupied units. Each BPE has at most five children plus its incoming
    cable, while the PM leaves its sixth outlet for transport. Oversized
    junctions are explicitly rejected, not silently split or dropped. Heavy
    upstream BPEs are first bypassed into their existing safe descendant groups,
    allowing parallel root cables to share a physical corridor.

    Search is deterministic best-improvement over removals, reinsertions and
    adjacent ancestor relocations until a fixed point or the wall-clock budget.
    Exact ties use device IDs and capacity tuples, never prices in LENGTH mode.
    Geometry remains on the input tree; ``path_nodes`` witnesses each cable.
    """
    started = time.monotonic()
    if mode not in {'COST', 'LENGTH'}:
        raise ValueError('JOINT_DISTRIBUTION_MODE')
    if type(root_outlet_limit) is not int or not 1<=root_outlet_limit<=6:raise ValueError('JOINT_ROOT_OUTLETS')
    if (type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0):
        raise ValueError('JOINT_DISTRIBUTION_SECONDS')
    if (not isinstance(tree, nx.Graph) or tree.is_directed() or tree.is_multigraph()
            or not tree or not nx.is_tree(tree) or root not in tree):
        raise ValueError('JOINT_DISTRIBUTION_TREE_REQUIRED')
    if any(not isinstance(n, str) for n in tree):
        raise ValueError('JOINT_DISTRIBUTION_STABLE_NODE_IDS')
    if not targets or not set(targets) <= set(tree) or root in targets:
        raise ValueError('JOINT_DISTRIBUTION_TARGETS')
    for demand in targets.values():
        if (not isinstance(demand, dict) or type(demand.get('units')) is not int
                or type(demand.get('ports')) is not int
                or not 0 < demand['units'] <= demand['ports']):
            raise ValueError('JOINT_DISTRIBUTION_TARGET_LOAD')
    for _, _, data in tree.edges(data=True):
        length = data.get('length_m')
        if (type(length) not in (int, float) or not math.isfinite(length) or length < 0):
            raise ValueError('JOINT_DISTRIBUTION_EDGE_LENGTH')
    deadline = started + seconds
    trace = dict(passes=0, evaluated_candidates=0, feasible_candidates=0,
                 accepted_moves=[], attempted_moves=Counter(), rejections=Counter(),
                 search_exhausted=False, budget_seconds=float(seconds))
    last_progress = started

    def notify(event, **details):
        nonlocal last_progress
        now = time.monotonic()
        if on_progress is not None and (event != 'SEARCH' or now - last_progress >= 10.):
            on_progress(dict(event=event, elapsed_seconds=now - started,
                             evaluated_candidates=trace['evaluated_candidates'], **details))
            last_progress = now

    def finish(status, result=None):
        trace['elapsed_seconds'] = time.monotonic() - started
        trace['attempted_moves'] = dict(trace['attempted_moves'])
        trace['rejections'] = dict(trace['rejections'])
        output = dict(status=status, devices={}, links=[], objective=None,
                      trace=trace, global_optimum_claimed=False)
        if result is not None:
            output.update(result)
        notify('FINISHED', status=status, objective=output['objective'])
        return output

    notify('STARTED', mode=mode)
    parent, order, children = {}, [root], {n: [] for n in tree}
    for node in order:
        for child in sorted(tree[node]):
            if child == parent.get(node):
                continue
            parent[child] = node
            children[node].append(child)
            order.append(child)
    if any(children[node] for node in targets):
        trace['rejections']['TARGET_TRANSIT'] += 1
        return finish('REJECTED')
    units = {n: targets.get(n, {}).get('units', 0) for n in tree}
    ports = {n: targets.get(n, {}).get('ports', 0) for n in tree}
    for node in reversed(order[1:]):
        units[parent[node]] += units[node]
        ports[parent[node]] += ports[node]
    public = {n for n in tree if n != root and n not in targets and units[n] > 0}
    baseline = frozenset(n for n in public if sum(units[c] > 0 for c in children[n]) > 1)
    civil_m = math.fsum(float(data['length_m']) for _, _, data in tree.edges(data=True))
    physical_supports={n for n in tree if n not in targets and (tree.degree(n)!=2 or n==root)}
    physical_supports|={n for n in tree if tree.nodes[n].get('support_already_required')}

    def evaluate(selected):
        trace['evaluated_candidates'] += 1
        selected = frozenset(selected)
        optical = selected | set(targets) | {root}
        links, counts = [], Counter()
        for node in sorted(selected | set(targets)):
            path = [node]
            cursor = parent[node]
            while cursor not in optical:
                path.append(cursor)
                cursor = parent[cursor]
            path.append(cursor)
            path.reverse()
            counts[cursor] += 1
            required = ports[node] if cursor == root else units[node]
            capacity = next((c for c in CAPACITIES if c >= required), None)
            if capacity is None:
                trace['rejections']['CABLE_CAPACITY_EXCEEDED'] += 1
                return None
            links.append(dict(from_node=cursor, to_node=node, path_nodes=path,
                              length_m=math.fsum(float(tree[a][b]['length_m'])
                                                for a, b in zip(path, path[1:])),
                              capacity=capacity, required_units=units[node],
                              required_ports=ports[node]))
        if any(count > (root_outlet_limit if n==root else 5) for n,count in counts.items()):
            trace['rejections']['OPTICAL_CHILD_LIMIT'] += 1
            return None
        devices = {n: max(144, 144 * math.ceil(units[n] / 144)) for n in sorted(selected)}
        cable_m = math.fsum(link['length_m'] for link in links)
        if mode == 'LENGTH':
            objective = civil_m + cable_m
            components={}
        else:
            technical=0.
            if price_supports:
                for n in physical_supports|selected:
                    price=tree.nodes[n].get('support_cost_mad',6000.)
                    if type(price) not in (int,float) or not math.isfinite(price) or price<0:raise ValueError('JOINT_SUPPORT_PRICE')
                    technical+=price
            components=dict(civil=340.*civil_m,cable=math.fsum(link['length_m']*FO_PRICES[link['capacity']] for link in links),
                boxes=650.*sum(c//144 for c in devices.values()),technical_points=technical)
            objective=sum(components.values())
        links.sort(key=lambda r: (r['from_node'], r['to_node']))
        trace['feasible_candidates'] += 1
        return dict(devices=devices, links=links, objective=objective,cost_components=components,
                    civil_m=civil_m, optical_cable_m=cable_m)

    def ranking(result):
        # Fewer devices breaks equal geometric/monetary ties, then stable IDs.
        return (result['objective'], len(result['devices']), tuple(result['devices'].items()),
                tuple((r['from_node'], r['to_node'], r['capacity']) for r in result['links']))

    selected = baseline
    bypassed = []
    # The first physical hub can collect more than one 288FO root cable.
    # A physical hub need not be an optical splice: keep its safe descendant
    # junctions as separate root outlets instead of inventing colocated BPEs.
    while True:
        optical = selected | set(targets) | {root}
        removed = None
        for node in order[1:]:
            if node not in selected:
                continue
            cursor = parent[node]
            while cursor not in optical:
                cursor = parent[cursor]
            required = ports[node] if cursor == root else units[node]
            if required > CAPACITIES[-1]:
                removed = node
                break
        if removed is None:
            break
        selected = selected - {removed}
        bypassed.append(removed)
    trace['initial_bypassed_devices'] = bypassed
    best = evaluate(selected)
    if best is None:
        return finish('REJECTED')
    trace['baseline_objective'] = best['objective']
    visited = {selected}
    while time.monotonic() < deadline:
        trace['passes'] += 1
        chosen, chosen_result, move = selected, best, None
        proposals = []
        for node in sorted(selected):
            proposals.append(('REMOVE', node, None, selected - {node}))
        for node in sorted(public - selected):
            proposals.append(('INSERT', None, node, selected | {node}))
        for node in sorted(selected):
            ancestor = parent[node]
            if ancestor in public and ancestor not in selected:
                proposals.append(('RELOCATE', node, ancestor, (selected - {node}) | {ancestor}))
        complete = True
        for kind, before, after, proposal in proposals:
            if time.monotonic() >= deadline:
                complete = False
                break
            trace['attempted_moves'][kind] += 1
            if proposal in visited:
                continue
            visited.add(proposal)
            result = evaluate(proposal)
            notify('SEARCH', objective=best['objective'])
            if result is not None and ranking(result) < ranking(chosen_result):
                chosen, chosen_result, move = proposal, result, dict(kind=kind, before=before, after=after)
        if chosen == selected:
            trace['search_exhausted'] = complete
            break
        move.update(objective_before=best['objective'], objective_after=chosen_result['objective'])
        trace['accepted_moves'].append(move)
        selected, best = chosen, chosen_result
        notify('IMPROVED', objective=best['objective'])
    return finish('PASS', best)
