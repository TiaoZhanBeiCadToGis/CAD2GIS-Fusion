"""Independent hard checks and tiny exhaustive reference; no MILP imports."""

import math
from collections import defaultdict, deque
from itertools import product

from .controls import bound_controls
from .models import (
    Conflict,
    EchoProblem,
    ExactReference,
    Verification,
    structure_digest,
)


def _route(problem, selected, loads, branch_capacities=None):
    """Integral undirected max flow using a separate augmenting-path algorithm."""
    adjacency = defaultdict(list)
    residual = {}
    initial = {}

    def arc(a, b, capacity):
        key = len(initial)
        initial[key] = capacity
        residual[key, 0] = capacity
        residual[key, 1] = 0
        adjacency[a].append((b, key, 0))
        adjacency[b].append((a, key, 1))
        return key

    branches = branch_capacities or {}
    def incoming(node):
        return ('branch-in', node) if node in branches else node

    def outgoing(node):
        return ('branch-out', node) if node in branches else node

    for node, capacity in branches.items():
        arc(incoming(node), outgoing(node), capacity)
    edge_arcs = {}
    for edge in problem.corridors:
        if edge.corridor_id not in selected:
            continue
        capacity = next(
            x.capacity
            for x in edge.specifications
            if x.spec_id == selected[edge.corridor_id]
        )
        # Two directed capacities implement an undirected net-capacity edge.
        edge_arcs[edge.corridor_id] = (
            arc(outgoing(edge.from_node), incoming(edge.to_node), capacity),
            arc(outgoing(edge.to_node), incoming(edge.from_node), capacity),
        )
    sink = object()
    for node, units in loads.items():
        if units:
            arc(outgoing(node), sink, units)
    routed = 0
    while True:
        reached = {problem.root: None}
        queue = deque([problem.root])
        while queue and sink not in reached:
            node = queue.popleft()
            for other, key, direction in adjacency[node]:
                if other not in reached and residual[key, direction] > 0:
                    reached[other] = (node, key, direction)
                    queue.append(other)
        if sink not in reached:
            break
        amount = math.inf
        node = sink
        while node != problem.root:
            previous, key, direction = reached[node]
            amount = min(amount, residual[key, direction])
            node = previous
        amount = int(amount)
        node = sink
        while node != problem.root:
            previous, key, direction = reached[node]
            residual[key, direction] -= amount
            residual[key, 1 - direction] += amount
            node = previous
        routed += amount
    flows = {
        edge: (initial[a] - residual[a, 0]) - (initial[b] - residual[b, 0])
        for edge, (a, b) in edge_arcs.items()
    }
    reached_nodes = {n for n in problem.nodes if incoming(n) in reached and outgoing(n) in reached}
    return routed, flows, reached_nodes


def check_decisions(problem, *, devices, assignments, corridors, controls=None):
    """Check chosen finite decisions without trusting a solver flow/cost stamp."""
    problem = EchoProblem.model_validate(problem.to_record()).canonical()
    controls = bound_controls(problem, controls)
    conflicts = []

    def fail(code, ids, required=None, available=None):
        conflicts.append(
            Conflict(
                code=code,
                object_ids=sorted(ids),
                required=required,
                available=available,
            )
        )

    demands = {x.demand_id: x for x in problem.demands}
    sites = {x.site_id: x for x in problem.sites}
    branch_sites = {x.site_id: x for x in controls.branches}
    edges = {x.corridor_id: x for x in problem.corridors}
    links = {(x.demand_id, x.site_id): x for x in problem.links}
    if set(assignments) != set(demands):
        fail("DEMAND_ASSIGNMENT", set(assignments) ^ set(demands))
    capacities = {}
    cost = 0.0
    for chosen, rows, fixed, label in (
        (devices, {**sites, **branch_sites}, problem.fixed_devices, "DEVICE"),
        (corridors, edges, problem.fixed_corridors, "CORRIDOR"),
    ):
        for key, spec_id in chosen.items():
            row = rows.get(key)
            spec = (
                next((x for x in row.specifications if x.spec_id == spec_id), None)
                if row
                else None
            )
            if spec is None:
                fail(f"{label}_SPECIFICATION", [key])
            else:
                cost += spec.cost
                if label == "CORRIDOR":
                    cost += row.fixed_cost
                else:
                    capacities[key] = spec.capacity
        for key, spec in fixed.items():
            if chosen.get(key) != spec:
                fail(f"FIXED_{label}", [key])
    for key, target in problem.fixed_assignments.items():
        if assignments.get(key) != target:
            fail("FIXED_ASSIGNMENT", [key, target])
    site_loads = defaultdict(int)
    for demand, site in assignments.items():
        link = links.get((demand, site))
        if demand not in demands or site not in capacities or link is None:
            fail("SERVICE_LINK", [demand, site])
            continue
        site_loads[site] += demands[demand].units
        cost += link.cost
    loads = defaultdict(int)
    for site, units in site_loads.items():
        if units > capacities[site]:
            fail("DEVICE_CAPACITY", [site], units, capacities[site])
        loads[sites[site].node_id] += units
    for site in devices:
        if site in sites and not site_loads[site] and problem.fixed_devices.get(site) is None:
            fail("UNUSED_DEVICE", [site])
    if conflicts:
        return Verification(status="FAIL", conflicts=conflicts)
    total = sum(x.units for x in problem.demands)
    degree = defaultdict(int)
    for key in corridors:
        degree[edges[key].from_node] += 1
        degree[edges[key].to_node] += 1
    for branch in controls.branches:
        active = degree[branch.node_id] >= 3
        chosen = branch.site_id in devices
        if active != chosen:
            fail('BRANCH_DEVICE_REQUIRED' if active else 'UNUSED_BRANCH_DEVICE', [branch.site_id])
    if conflicts:
        return Verification(status='FAIL', conflicts=conflicts)
    routed, flows, reached = _route(
        problem, corridors, loads,
        {b.node_id: capacities.get(b.site_id, 0) for b in controls.branches if degree[b.node_id] >= 3},
    )
    if routed != total:
        fail(
            "ROOT_CAPACITY_CUT",
            {x for x in problem.nodes if x not in reached},
            total,
            routed,
        )
    incoming = defaultdict(int)
    for key, flow in flows.items():
        if flow:
            edge = edges[key]
            incoming[edge.to_node if flow > 0 else edge.from_node] += abs(flow)
    for branch in controls.branches:
        if branch.site_id in devices and not incoming[branch.node_id]:
            fail('UNUSED_BRANCH_DEVICE', [branch.site_id])
    return Verification(
        status="FAIL" if conflicts else "PASS",
        conflicts=conflicts,
        total_cost=cost,
        corridor_flows=flows,
    )


def verify_echo(problem, solution, *, controls=None):
    controls = bound_controls(problem, controls)
    verdict = check_decisions(
        problem,
        devices=solution.devices,
        assignments=solution.assignments,
        corridors=solution.corridors,
        controls=controls,
    )
    if any(x.code != "ROOT_CAPACITY_CUT" for x in verdict.conflicts):
        return verdict
    conflicts = list(verdict.conflicts)
    if solution.structure_digest != structure_digest(
        solution.devices, solution.assignments, solution.corridors
    ):
        conflicts.append(Conflict(code="STRUCTURE_MISMATCH", object_ids=[]))
    edges = {x.corridor_id: x for x in problem.corridors}
    if set(solution.corridor_flows) != set(solution.corridors):
        conflicts.append(
            Conflict(
                code="FLOW_EDGE_SET",
                object_ids=sorted(
                    set(solution.corridor_flows) ^ set(solution.corridors)
                ),
            )
        )
    balance = defaultdict(int)
    incoming_units = defaultdict(int)
    degree = defaultdict(int)
    for key in solution.corridors:
        degree[edges[key].from_node] += 1
        degree[edges[key].to_node] += 1
    directed = defaultdict(set)
    for key, flow in solution.corridor_flows.items():
        if key not in solution.corridors or key not in edges or type(flow) is not int:
            conflicts.append(Conflict(code="FLOW_VALUE", object_ids=[key]))
            continue
        edge = edges[key]
        spec = next(
            x for x in edge.specifications if x.spec_id == solution.corridors[key]
        )
        if abs(flow) > spec.capacity:
            conflicts.append(
                Conflict(
                    code="CORRIDOR_CAPACITY",
                    object_ids=[key],
                    required=abs(flow),
                    available=spec.capacity,
                )
            )
        if not flow and problem.fixed_corridors.get(key) is None:
            conflicts.append(Conflict(code="UNUSED_CORRIDOR", object_ids=[key]))
        balance[edge.from_node] += flow
        balance[edge.to_node] -= flow
        if flow:
            a, b = (
                (edge.from_node, edge.to_node)
                if flow > 0
                else (edge.to_node, edge.from_node)
            )
            directed[a].add(b)
            incoming_units[b] += abs(flow)
    for branch in controls.branches:
        spec_id = solution.devices.get(branch.site_id)
        spec = next((s for s in branch.specifications if s.spec_id == spec_id), None)
        units = incoming_units[branch.node_id]
        capacity = spec.capacity if spec else 0
        if degree[branch.node_id] >= 3 and units > capacity:
            conflicts.append(Conflict(code='BRANCH_CAPACITY', object_ids=[branch.site_id],
                                      required=units, available=capacity))
        if spec and (units == 0 or degree[branch.node_id] < 3):
            conflicts.append(Conflict(code='UNUSED_BRANCH_DEVICE', object_ids=[branch.site_id]))
    # Kahn's check rejects a pure circulation masquerading as a used corridor.
    indegree = {node: 0 for node in problem.nodes}
    for neighbors in directed.values():
        for node in neighbors:
            indegree[node] += 1
    pending = deque(x for x in problem.nodes if indegree[x] == 0)
    visited = set()
    while pending:
        node = pending.popleft()
        visited.add(node)
        for other in directed[node]:
            indegree[other] -= 1
            if indegree[other] == 0:
                pending.append(other)
    if len(visited) != len(problem.nodes):
        conflicts.append(
            Conflict(
                code="FLOW_CIRCULATION", object_ids=sorted(set(problem.nodes) - visited)
            )
        )
    demand_units = {x.demand_id: x.units for x in problem.demands}
    sites = {x.site_id: x for x in problem.sites}
    required = defaultdict(int)
    required[problem.root] = sum(demand_units.values())
    for demand, site in solution.assignments.items():
        required[sites[site].node_id] -= demand_units[demand]
    for node in problem.nodes:
        if balance[node] != required[node]:
            conflicts.append(
                Conflict(
                    code="FLOW_CONSERVATION",
                    object_ids=[node],
                    required=required[node],
                    available=balance[node],
                )
            )
    if not math.isclose(
        solution.total_cost, verdict.total_cost, rel_tol=1e-9, abs_tol=1e-6
    ):
        conflicts.append(
            Conflict(
                code="COST_MISMATCH",
                object_ids=[],
                required=verdict.total_cost,
                available=solution.total_cost,
            )
        )
    return Verification(
        status="FAIL" if conflicts else "PASS",
        conflicts=conflicts,
        total_cost=verdict.total_cost,
        corridor_flows=dict(solution.corridor_flows),
    )


def enumerate_echo(problem, *, max_states=100_000, controls=None):
    """Exhaust every finite choice, using independent max flow, only if tiny."""
    problem = EchoProblem.model_validate(problem.to_record()).canonical()
    controls = bound_controls(problem, controls)
    all_sites = [*problem.sites, *controls.branches]
    if type(max_states) is not int or not 1 <= max_states <= 1_000_000:
        raise ValueError("ECHO_EXACT_LIMIT_INVALID")
    device_choices = [
        [None, *[x.spec_id for x in site.specifications]] for site in all_sites
    ]
    edge_choices = [
        [None, *[x.spec_id for x in edge.specifications]] for edge in problem.corridors
    ]
    assignment_choices = [
        [x.site_id for x in problem.links if x.demand_id == demand.demand_id]
        for demand in problem.demands
    ]
    choices = [*device_choices, *assignment_choices, *edge_choices]
    bound = math.prod(len(x) for x in choices)
    if bound > max_states:
        return ExactReference(
            status="LIMIT_EXCEEDED",
            best_cost=None,
            states_examined=0,
            state_bound=bound,
        )
    best = None
    examined = 0
    n, m = len(all_sites), len(problem.demands)
    for values in product(*choices):
        examined += 1
        devices = {
            x.site_id: spec
            for x, spec in zip(all_sites, values[:n], strict=True)
            if spec is not None
        }
        assignments = {
            x.demand_id: site
            for x, site in zip(problem.demands, values[n : n + m], strict=True)
        }
        corridors = {
            x.corridor_id: spec
            for x, spec in zip(problem.corridors, values[n + m :], strict=True)
            if spec is not None
        }
        result = check_decisions(
            problem, devices=devices, assignments=assignments, corridors=corridors,
            controls=controls,
        )
        if result.status == "PASS" and (best is None or result.total_cost < best[0]):
            best = result.total_cost, devices, assignments, corridors
    return ExactReference(
        status="OPTIMAL" if best else "INFEASIBLE",
        best_cost=best[0] if best else None,
        devices=best[1] if best else {},
        assignments=best[2] if best else {},
        corridors=best[3] if best else {},
        states_examined=examined,
        state_bound=bound,
    )
