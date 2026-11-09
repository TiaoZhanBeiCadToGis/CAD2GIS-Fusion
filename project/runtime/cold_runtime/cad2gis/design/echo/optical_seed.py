"""Bounded constructive incumbent; never bypasses the independent optical check."""

from collections import defaultdict

from cad2gis.scene.models import fingerprint

from .optical_models import OpticalProblem, OpticalSolution
from .optical_tree import tree_catalog
from .optical_verify import _check


def _decisions(problem, parents):
    arcs={a.arc_id:a for a in problem.arcs};children=defaultdict(list)
    for node,key in parents.items():children[arcs[key].from_node].append(node)
    totals={};visiting=set()
    def total(node):
        if node in visiting:raise ValueError('OPTICAL_SEED_CYCLE')
        if node not in totals:
            visiting.add(node);totals[node]=problem.demands.get(node,0)+sum(total(c) for c in children[node])
            visiting.remove(node)
        return totals[node]
    total(problem.root);cables={};devices={}
    for node,key in parents.items():
        load=totals.get(node,0);arc=arcs[key]
        available=[s for s in problem.rules.cable_specs if s.capacity>=load
            and (key not in problem.fixed_cables or problem.fixed_cables[key]==s.spec_id)]
        if not available:return None
        cables[key]=min(available,key=lambda s:(s.cost*arc.length_m,s.spec_id)).spec_id
        if node in problem.candidate_branches:
            available=[s for s in problem.rules.branch_specs if s.capacity>=load
                and (node not in problem.fixed_branches or problem.fixed_branches[node]==s.spec_id)]
            if not available:return None
            devices[node]=min(available,key=lambda s:(s.cost,s.spec_id)).spec_id
    verdict=_check(problem,devices,cables)
    return (devices,cables,verdict) if verdict.status=='PASS' else None


def seed_optical(problem):
    """Merge root-level subtrees using ONLY already registered arcs.

    May return None on a feasible problem. It is an incumbent heuristic, not an
    infeasibility test. Intermediate root relaxation is never returned/exported.
    """
    problem=OpticalProblem.model_validate(problem.to_record())
    arcs={a.arc_id:a for a in problem.arcs};pairs=defaultdict(list)
    for arc in problem.arcs:pairs[arc.from_node,arc.to_node].append(arc)
    tree_arcs,trees=tree_catalog(problem.root,problem.demands,problem.candidate_branches,
        problem.carriers,problem.rules.root_outlets,problem.rules.branch_outlets)
    semantic={(a.from_node,a.to_node,tuple(a.carriers)):a.arc_id for a in problem.arcs}
    registered={a['arc_id']:semantic.get((a['from_node'],a['to_node'],tuple(a['carriers']))) for a in tree_arcs}
    best_tree=None
    for tree in trees:
        if any(registered.get(k) is None for k in tree.values()):continue
        checked=_decisions(problem,{n:registered[k] for n,k in tree.items()})
        if checked and (best_tree is None or checked[2].total_cost<best_tree[2].total_cost):best_tree=checked
    if best_tree:
        devices,cables,check=best_tree
        return OpticalSolution(problem_digest=fingerprint(problem),devices=devices,cables=cables,
            cable_loads=check.cable_loads,total_cost=check.total_cost,optimality_scope='VERIFIED_HEURISTIC_INCUMBENT')
    def path(a,b):
        choices=pairs[a,b]
        return min(choices,key=lambda c:(c.length_m,c.arc_id)).arc_id if choices else None
    parents={node:path(problem.root,node) for node in problem.demands}
    if any(key is None for key in parents.values()):return None
    relaxed=problem.model_copy(deep=True);relaxed.rules.root_outlets=128
    # Required devices may not exist yet during construction. Forbidden devices
    # remain forbidden. All original fixed choices are checked before return.
    relaxed.fixed_branches={k:v for k,v in problem.fixed_branches.items() if v is None}
    current=_decisions(relaxed,parents)
    if current is None:return None
    for _ in range(len(problem.demands)):
        roots={node for node,key in parents.items() if arcs[key].from_node==problem.root}
        if len(roots)<=problem.rules.root_outlets:break
        best=None
        for parent in problem.candidate_branches:
            if parent in problem.fixed_branches and problem.fixed_branches[parent] is None:continue
            root_path=path(problem.root,parent)
            if root_path is None:continue
            used=sum(arcs[k].from_node==parent for k in parents.values())
            ancestor=parent
            while ancestor in parents and ancestor not in roots:ancestor=arcs[parents[ancestor]].from_node
            targets=sorted((n for n in roots if n not in {parent,ancestor} and path(parent,n) is not None),
                           key=lambda n:(arcs[path(parent,n)].length_m,n))
            slots=min(problem.rules.branch_outlets-used,len(targets));minimum=1 if parent in parents else 2
            for count in range(slots,minimum-1,-1):
                proposed=dict(parents)
                if parent not in proposed:proposed[parent]=root_path
                for node in targets[:count]:proposed[node]=path(parent,node)
                checked=_decisions(relaxed,proposed)
                if checked is None:continue
                reduction=count-int(parent not in parents)
                score=(reduction,current[2].total_cost-checked[2].total_cost,parent)
                if best is None or score>best[0]:best=(score,proposed,checked)
                break
        if best is None:return None
        _,parents,current=best
    final=_decisions(problem,parents)
    if final is None:return None
    devices,cables,check=final
    return OpticalSolution(problem_digest=fingerprint(problem),devices=devices,cables=cables,
        cable_loads=check.cable_loads,total_cost=check.total_cost,optimality_scope='VERIFIED_HEURISTIC_INCUMBENT')
