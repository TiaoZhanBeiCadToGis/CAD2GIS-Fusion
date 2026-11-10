"""Capacity-safe noncontiguous feeder neighborhoods on a fixed route tree.

Group optical solves are cached. Joint support/pulling costs are a screening
proxy; only a complete geometry/resource replay may accept monetary savings.
"""
from collections import Counter
from copy import deepcopy
from itertools import combinations
import math
import time

import networkx as nx

from .joint_distribution_tree import optimize_distribution_tree, FO_PRICES, CAPACITIES


def refine_feeder_partition(tree, root, targets, initial_groups, *, mode='COST',
                            seconds=25., group_seconds=.012, max_passes=8,
                            max_evaluations=600, proposals_per_pass=64,
                            archive_size=6, on_progress=None):
    """Bound optional search time, retaining mandatory feasible initialization.

    Each group search is capped by remaining time. Tree validation and initial
    feasible construction finish even at the deadline; callers needing a hard
    wall-clock bound should retain their process timeout.
    """
    if mode not in {'COST', 'LENGTH'}:
        raise ValueError('REFINEMENT_MODE')
    for v in [seconds, group_seconds]:
        if type(v) not in (int, float) or not math.isfinite(v) or v <= 0:
            raise ValueError('REFINEMENT_TIME')
    for v in [max_passes, max_evaluations, proposals_per_pass, archive_size]:
        if type(v) is not int or v < 1:
            raise ValueError('REFINEMENT_BUDGET')
    if (not isinstance(tree, nx.Graph) or not tree or tree.is_directed()
            or tree.is_multigraph() or not nx.is_tree(tree) or root not in tree
            or not targets or not set(targets) <= set(tree) or root in targets):
        raise ValueError('REFINEMENT_TREE')
    if any(tree.degree(n) != 1 for n in targets):
        raise ValueError('REFINEMENT_TARGET_LEAF')
    if any(not isinstance(n, str) for n in tree):
        raise ValueError('REFINEMENT_STABLE_IDS')
    if any(type(d.get('units')) is not int or type(d.get('ports')) is not int
           or not 0 < d['units'] <= d['ports'] <= 288 for d in targets.values()):
        raise ValueError('REFINEMENT_LOAD')
    if any(type(d.get('length_m')) not in (int, float) or not math.isfinite(d['length_m'])
           or d['length_m'] < 0 for _, _, d in tree.edges(data=True)):
        raise ValueError('REFINEMENT_EDGE_LENGTH')

    def canonical(groups):
        return tuple(sorted(tuple(sorted(g)) for g in groups))

    initial = canonical(g['targets'] if isinstance(g, dict) else g for g in initial_groups)
    names = [n for g in initial for n in g]
    if (not 1 <= len(initial) <= 6 or any(not g for g in initial)
            or len(names) != len(targets) or set(names) != set(targets)
            or any(sum(targets[n]['ports'] for n in g) > 288 for g in initial)):
        raise ValueError('REFINEMENT_INITIAL_PARTITION')
    start = time.monotonic()
    paths = {n: nx.shortest_path(tree, root, n) for n in targets}
    edge_paths = {n: {tuple(sorted((a, b))) for a, b in zip(path, path[1:])}
                  for n, path in paths.items()}
    base_supports = {n for n in tree if n not in targets and (n == root or tree.degree(n) != 2)}
    cache, rough_cache, archive = {}, {}, {}
    trace = dict(partition_evaluations=0, group_solves=0, accepted_moves=[],
                 proposed_moves=Counter(), rejected_groups=0, passes=0,
                 deadline_reached=False, evaluation_budget_reached=False)

    def price(n):
        p = tree.nodes[n].get('support_cost_mad', 6000.)
        if type(p) not in (int, float) or not math.isfinite(p) or p < 0:
            raise ValueError('REFINEMENT_SUPPORT_PRICE')
        return p

    def group(names):
        if names in cache:
            return cache[names]
        keep = {n for target in names for n in paths[target]}
        local = tree.subgraph(keep).copy()
        for n in local:
            local.nodes[n]['support_already_required'] = n in base_supports
        remaining=max(1e-6,seconds-(time.monotonic()-start))
        top = optimize_distribution_tree(local, root, {n: targets[n] for n in names},
            mode=mode, seconds=min(group_seconds,remaining), price_supports=mode == 'COST', root_outlet_limit=1)
        trace['group_solves'] += 1
        if top['status'] != 'PASS':
            trace['rejected_groups'] += 1
            cache[names] = None
            return None
        cable_m = math.fsum(link['length_m'] for link in top['links'])
        components = {} if mode == 'LENGTH' else dict(
            cable=math.fsum(link['length_m'] * FO_PRICES[link['capacity']] for link in top['links']),
            boxes=650. * sum(cap / 144 for cap in top['devices'].values()))
        value = dict(targets=list(names), ports=sum(targets[n]['ports'] for n in names),
                     topology=top, tree_nodes=sorted(keep), cable_m=cable_m, components=components)
        cache[names] = value
        return value

    def pulling_count(anchors):
        visited, count = set(), 0
        for anchor in sorted(anchors):
            for neighbor in sorted(tree[anchor]):
                a,b=anchor,neighbor
                if frozenset((a, b)) in visited:
                    continue
                length = 0.
                while True:
                    visited.add(frozenset((a, b)))
                    length += tree[a][b]['length_m']
                    if b in anchors:
                        break
                    nxt = next(n for n in tree[b] if n != a)
                    a, b = b, nxt
                count += max(0, math.ceil((length - 1e-7) / 100.) - 1)
        return count

    def evaluate(partition):
        trace['partition_evaluations'] += 1
        groups = [group(g) for g in partition]
        if any(g is None for g in groups):
            return None
        cable = math.fsum(g['cable_m'] for g in groups)
        if mode == 'LENGTH':
            objective, components = cable, {}
        else:
            supports = base_supports | {n for g in groups for n in g['topology']['devices']}
            components = dict(cable=sum(g['components']['cable'] for g in groups),
                boxes=sum(g['components']['boxes'] for g in groups),
                shared_supports=sum(price(n) for n in supports),
                pulling_supports=6000. * pulling_count(supports | set(targets)))
            objective = sum(components.values())
        value = dict(mode=mode, group_count=len(partition), groups=groups, score=objective,
                     objective=objective, cost_components=components, cable_m=cable,
                     screening_only=True, global_optimum_claimed=False)
        archive[partition] = value
        if len(archive) > archive_size:
            worst = max(archive, key=lambda k: (archive[k]['objective'], k))
            del archive[worst]
        return value

    def rough(names):
        if names not in rough_cache:
            edges = set().union(*(edge_paths[n] for n in names))
            # Geometry only: candidate ordering cannot introduce price reads
            # into LENGTH. Full group solves and joint costs select the move.
            rough_cache[names] = sum(tree[a][b]['length_m'] for a, b in edges)
        return rough_cache[names]

    best = evaluate(initial)
    if best is None:
        return dict(status='REJECTED', groups=[], trace=trace, global_optimum_claimed=False)
    trace['initial_objective'] = best['objective']
    current = initial
    visited = {initial}
    for iteration in range(max_passes):
        if time.monotonic() - start >= seconds:
            trace['deadline_reached'] = True
            break
        if trace['partition_evaluations'] >= max_evaluations:
            trace['evaluation_budget_reached'] = True
            break
        proposals = {}
        loads = [sum(targets[n]['ports'] for n in g) for g in current]

        def propose(i, j, take_i, take_j, kind):
            if (loads[i] - sum(targets[n]['ports'] for n in take_i) + sum(targets[n]['ports'] for n in take_j) > 288
                    or loads[j] - sum(targets[n]['ports'] for n in take_j) + sum(targets[n]['ports'] for n in take_i) > 288):
                return
            a, b = (set(current[i]) - set(take_i)) | set(take_j), (set(current[j]) - set(take_j)) | set(take_i)
            if not a or not b:
                return
            new = list(current); new[i], new[j] = tuple(sorted(a)), tuple(sorted(b))
            key = canonical(new)
            if key in visited or key in proposals:
                return
            trace['proposed_moves'][kind] += 1
            proxy = sum(rough(g) for g in key)
            proposals[key] = (proxy, kind)

        stopped = False
        for i, j in combinations(range(len(current)), 2):
            for a in current[i]:
                if time.monotonic()-start>=seconds:
                    stopped=True;break
                propose(i, j, (a,), (), 'TRANSFER')
                for b in current[j]:
                    if time.monotonic()-start>=seconds:
                        stopped=True;break
                    propose(i, j, (a,), (b,), 'SWAP')
                if stopped:break
            if stopped:break
            for b in current[j]:
                if time.monotonic()-start>=seconds:
                    stopped=True;break
                propose(i, j, (), (b,), 'TRANSFER')
            if stopped:break
            for a in combinations(current[i], 2):
                if time.monotonic() - start >= seconds:
                    stopped = True;break
                for b in current[j]:propose(i, j, a, (b,), 'TWO_FOR_ONE')
            for b in combinations(current[j], 2):
                if stopped or time.monotonic() - start >= seconds:
                    stopped = True;break
                for a in current[i]:propose(i, j, (a,), b, 'TWO_FOR_ONE')
            if stopped:break
        if stopped:trace['deadline_reached']=True
        chosen, chosen_value, chosen_kind = current, best, None
        for proposal, (_, kind) in sorted(proposals.items(), key=lambda item: (item[1][0], item[0]))[:proposals_per_pass]:
            if time.monotonic() - start >= seconds:
                trace['deadline_reached'] = True;break
            if trace['partition_evaluations'] >= max_evaluations:
                trace['evaluation_budget_reached'] = True;break
            visited.add(proposal)
            value = evaluate(proposal)
            if value is not None and value['objective'] < chosen_value['objective'] - 1e-7:
                chosen, chosen_value, chosen_kind = proposal, value, kind
        trace['passes'] = iteration + 1
        if chosen != current:
            trace['accepted_moves'].append(dict(kind=chosen_kind, before=best['objective'], after=chosen_value['objective']))
            current, best = chosen, chosen_value
        if on_progress:
            on_progress(dict(pass_index=iteration + 1, objective=best['objective'],
                partition_evaluations=trace['partition_evaluations'], group_solves=trace['group_solves'],
                accepted_moves=len(trace['accepted_moves']), elapsed_seconds=time.monotonic() - start))
        if chosen_kind is None:
            break
    trace.update(elapsed_seconds=time.monotonic() - start, proposed_moves=dict(trace['proposed_moves']))
    values = sorted(archive.values(), key=lambda r: (r['objective'], tuple(tuple(g['targets']) for g in r['groups'])))
    return dict(status='PASS', **deepcopy(best), trace=trace, archive=deepcopy(values))
