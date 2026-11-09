"""Joint discrete facility/assignment/fixed-charge capacity model via HiGHS."""

import math
import time
from collections import defaultdict

import numpy as np
import scipy
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_array

from cad2gis.scene.models import fingerprint

from .controls import bound_controls
from .models import (
    EchoPortfolio,
    EchoProblem,
    EchoSolution,
    OracleFeedback,
    Verification,
    structure_digest,
)
from .oracle import check_decisions, verify_echo


class _Model:
    def __init__(self):
        self.keys = {}
        self.costs, self.upper = [], []
        self.integrality = []
        self.rows, self.low, self.high = [], [], []

    def var(self, key, cost=0, upper=1, *, integer=True):
        index = len(self.costs)
        self.keys[key] = index
        self.costs.append(cost)
        self.upper.append(upper)
        self.integrality.append(int(integer))
        return index

    def row(self, terms, low=-np.inf, high=np.inf):
        self.rows.append({key: value for key, value in terms.items() if value})
        self.low.append(low)
        self.high.append(high)

    def solve(self, seconds):
        data, rows, columns = [], [], []
        for row, values in enumerate(self.rows):
            for col, value in values.items():
                rows.append(row)
                columns.append(col)
                data.append(float(value))
        matrix = coo_array(
            (
                np.array(data),
                (np.array(rows, dtype=np.int32), np.array(columns, dtype=np.int32)),
            ),
            shape=(len(self.rows), len(self.costs)),
        ).tocsc()
        return milp(
            np.array(self.costs, dtype=float),
            integrality=np.asarray(self.integrality, dtype=np.uint8),
            bounds=Bounds(np.zeros(len(self.costs)), np.array(self.upper, dtype=float)),
            constraints=LinearConstraint(matrix, self.low, self.high),
            options={"time_limit": seconds, "mip_rel_gap": 0.0, "presolve": True},
        )


def _build(problem, controls):
    model = _Model()
    total = sum(x.units for x in problem.demands)
    demands = {x.demand_id: x for x in problem.demands}
    features = []
    site_vars, edge_vars = {}, {}
    links_by_demand, links_by_site = defaultdict(list), defaultdict(list)
    node_flow = {key: defaultdict(int) for key in problem.nodes}
    ranks = {
        node: model.var(("rank", node), upper=len(problem.nodes) - 1)
        for node in problem.nodes
    }
    model.row({ranks[problem.root]: 1}, low=0, high=0)
    for site in problem.sites:
        variables = {
            spec.spec_id: model.var(("device", site.site_id, spec.spec_id), spec.cost)
            for spec in site.specifications
        }
        site_vars[site.site_id] = variables
        model.row({index: 1 for index in variables.values()}, high=1)
        features.append(("site", site.site_id, list(variables.values())))
        if site.site_id in problem.fixed_devices:
            choice = problem.fixed_devices[site.site_id]
            for spec, index in variables.items():
                model.row({index: 1}, low=int(spec == choice), high=int(spec == choice))
    for link in problem.links:
        index = model.var(("assign", link.demand_id, link.site_id), link.cost)
        links_by_demand[link.demand_id].append(index)
        links_by_site[link.site_id].append((index, demands[link.demand_id].units))
        features.append(("assignment", (link.demand_id, link.site_id), [index]))
        if link.demand_id in problem.fixed_assignments:
            value = int(link.site_id == problem.fixed_assignments[link.demand_id])
            model.row({index: 1}, low=value, high=value)
    for demand in problem.demands:
        model.row(
            {index: 1 for index in links_by_demand[demand.demand_id]}, low=1, high=1
        )
    for site in problem.sites:
        capacities = {x.spec_id: x.capacity for x in site.specifications}
        terms = {
            index: -capacities[spec] for spec, index in site_vars[site.site_id].items()
        }
        for index, units in links_by_site[site.site_id]:
            terms[index] = units
            node_flow[site.node_id][index] += units
        model.row(terms, high=0)
        if problem.fixed_devices.get(site.site_id) is None:
            # Do not create an idle device merely to fake another structure.
            terms = {index: 1 for index in site_vars[site.site_id].values()}
            terms.update({index: -1 for index, _ in links_by_site[site.site_id]})
            model.row(terms, high=0)
    for edge in problem.corridors:
        variables = {
            spec.spec_id: model.var(
                ("corridor", edge.corridor_id, spec.spec_id),
                edge.fixed_cost + spec.cost,
            )
            for spec in edge.specifications
        }
        edge_vars[edge.corridor_id] = variables
        model.row({index: 1 for index in variables.values()}, high=1)
        features.append(("edge", edge.corridor_id, list(variables.values())))
        if edge.corridor_id in problem.fixed_corridors:
            choice = problem.fixed_corridors[edge.corridor_id]
            for spec, index in variables.items():
                model.row({index: 1}, low=int(spec == choice), high=int(spec == choice))
        forward = model.var(("forward", edge.corridor_id), upper=total)
        reverse = model.var(("reverse", edge.corridor_id), upper=total)
        direction = model.var(("direction", edge.corridor_id))
        terms = {forward: 1, reverse: 1}
        terms.update(
            {variables[spec.spec_id]: -spec.capacity for spec in edge.specifications}
        )
        model.row(terms, high=0)
        model.row({forward: 1, direction: -total}, high=0)
        model.row({reverse: 1, direction: total}, high=total)
        # An acyclic positive-flow orientation prevents fake portfolio diversity
        # obtained by routing units in a demand-free circulation.
        n = len(problem.nodes)
        terms = {ranks[edge.to_node]: 1, ranks[edge.from_node]: -1, direction: -n}
        terms.update({index: -n for index in variables.values()})
        model.row(terms, low=1 - 2 * n)
        terms = {ranks[edge.from_node]: 1, ranks[edge.to_node]: -1, direction: n}
        terms.update({index: -n for index in variables.values()})
        model.row(terms, low=1 - n)
        if problem.fixed_corridors.get(edge.corridor_id) is None:
            terms = {index: 1 for index in variables.values()}
            terms.update({forward: -1, reverse: -1})
            model.row(terms, high=0)
        for node, sign in ((edge.from_node, 1), (edge.to_node, -1)):
            node_flow[node][forward] += sign
            node_flow[node][reverse] -= sign
    for branch in controls.branches:
        variables = {s.spec_id: model.var(('device', branch.site_id, s.spec_id), s.cost)
                     for s in branch.specifications}
        model.row({index: 1 for index in variables.values()}, high=1)
        features.append(('site', branch.site_id, list(variables.values())))
        incoming = {}
        incident = {}
        for edge in problem.corridors:
            if edge.to_node == branch.node_id:
                incoming[model.keys['forward', edge.corridor_id]] = 1
            if edge.from_node == branch.node_id:
                incoming[model.keys['reverse', edge.corridor_id]] = 1
            if branch.node_id in {edge.from_node, edge.to_node}:
                incident.update({i: 1 for i in edge_vars[edge.corridor_id].values()})
        terms = dict(incident)
        terms.update({i: -max(1, len(incident)) for i in variables.values()})
        model.row(terms, high=2)
        terms = {i: -v for i, v in incident.items()}
        terms.update({i: 3 for i in variables.values()})
        model.row(terms, high=0)
        terms = dict(incoming)
        terms.update({variables[s.spec_id]: total - s.capacity for s in branch.specifications})
        model.row(terms, high=total)
        terms = {i: -v for i, v in incoming.items()}
        terms.update({index: 1 for index in variables.values()})
        model.row(terms, high=0)
    for node, terms in node_flow.items():
        value = total if node == problem.root else 0
        model.row(terms, low=value, high=value)
    return model, features


def _extract(problem, model, result, controls):
    if result.x is None or any(
        not math.isfinite(float(x)) or abs(x - round(x)) > 1e-5 for x in result.x
    ):
        raise ValueError("ECHO_NONINTEGRAL_INCUMBENT")
    values = np.rint(result.x).astype(np.int64)
    devices, assignments, corridors, flows = {}, {}, {}, {}
    for key, index in model.keys.items():
        if key[0] == "device" and values[index]:
            devices[key[1]] = key[2]
        elif key[0] == "assign" and values[index]:
            assignments[key[1]] = key[2]
        elif key[0] == "corridor" and values[index]:
            corridors[key[1]] = key[2]
    for key in corridors:
        flows[key] = int(
            values[model.keys["forward", key]] - values[model.keys["reverse", key]]
        )
    bound, gap = (
        getattr(result, "mip_dual_bound", None),
        getattr(result, "mip_gap", None),
    )
    solution = EchoSolution(
        devices=devices,
        assignments=assignments,
        corridors=corridors,
        corridor_flows=flows,
        total_cost=float(result.fun),
        structure_digest=structure_digest(devices, assignments, corridors),
        verification=Verification(status="FAIL"),
        optimality_scope="FINITE_MODEL"
        if result.status == 0
        else "TIME_LIMIT_INCUMBENT",
        lower_bound=float(bound)
        if bound is not None and math.isfinite(bound)
        else None,
        relative_gap=float(gap) if gap is not None and math.isfinite(gap) else None,
    )
    solution.verification = verify_echo(problem, solution, controls=controls)
    if solution.verification.status != "PASS":
        raise ValueError(
            "ECHO_INCUMBENT_ORACLE_REJECTED:"
            + ",".join(x.code for x in solution.verification.conflicts)
        )
    return solution


def solve_echo(problem, *, count=3, time_limit=30, cancelled=None, seeds=(), controls=None):
    """Enumerate best distinct finite layouts; check every incumbent separately.

    HiGHS is a native blocking call. Cancellation is checked before/after each
    call, with its remaining wall-clock time limit; this is not a preemptive
    process-kill interface.
    """
    problem = EchoProblem.model_validate(problem.to_record()).canonical()
    controls = bound_controls(problem, controls)
    if type(count) is not int or not 1 <= count <= 5:
        raise ValueError("ECHO_PORTFOLIO_LIMIT_INVALID")
    if (
        isinstance(time_limit, bool)
        or not isinstance(time_limit, (int, float))
        or not math.isfinite(time_limit)
        or not 0 < time_limit <= 1800
    ):
        raise ValueError("ECHO_TIME_LIMIT_INVALID")
    deadline = time.monotonic() + time_limit

    def check():
        if cancelled and cancelled():
            raise ValueError("CANCELLED")

    check()
    model, features = _build(problem, controls)
    if len(seeds) > 16:
        raise ValueError("ECHO_SEED_LIMIT_INVALID")
    feedback = []
    for seed in seeds:
        check()
        seed = EchoSolution.model_validate(seed.to_record())
        verdict = verify_echo(problem, seed, controls=controls)
        if verdict.status == "PASS":
            continue
        decisions = check_decisions(
            problem,
            devices=seed.devices,
            assignments=seed.assignments,
            corridors=seed.corridors,
            controls=controls,
        )
        known_devices = {
            x.site_id: {s.spec_id for s in x.specifications}
            for x in [*problem.sites, *controls.branches]
        }
        known_edges = {
            x.corridor_id: {s.spec_id for s in x.specifications}
            for x in problem.corridors
        }
        known_links = {(x.demand_id, x.site_id) for x in problem.links}
        represented = (
            set(seed.assignments) == {x.demand_id for x in problem.demands}
            and all(
                key in known_devices and spec in known_devices[key]
                for key, spec in seed.devices.items()
            )
            and all(
                key in known_edges and spec in known_edges[key]
                for key, spec in seed.corridors.items()
            )
            and all(item in known_links for item in seed.assignments.items())
        )
        cut = decisions.status == "FAIL" and represented
        # Exclude the exact invalid discrete decisions, including specifications;
        # a capacity upgrade of the same layout must remain available.
        if cut:
            terms, selected = {}, 0
            for key, index in model.keys.items():
                if key[0] not in {"device", "assign", "corridor"}:
                    continue
                present = (
                    seed.devices.get(key[1]) == key[2]
                    if key[0] == "device"
                    else seed.assignments.get(key[1]) == key[2]
                    if key[0] == "assign"
                    else seed.corridors.get(key[1]) == key[2]
                )
                terms[index] = 1 if present else -1
                selected += int(present)
            model.row(terms, high=selected - 1)
        feedback.append(
            OracleFeedback(
                rejected_solution_digest=fingerprint(seed),
                conflicts=verdict.conflicts,
                cut_kind="EXACT_DECISION_NO_GOOD" if cut else "NONE",
            )
        )
    solutions = []
    missing = set(problem.missing_items)
    status = "COMPLETE"
    for _ in range(count):
        check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            status = "LIMITED"
            break
        result = model.solve(remaining)
        check()
        if result.status == 2:
            status = "EXHAUSTED" if solutions else "INFEASIBLE"
            missing.add(
                "PORTFOLIO_STRUCTURAL_SHORTFALL" if solutions else "MODEL_INFEASIBLE"
            )
            break
        if result.x is None or result.status not in {0, 1}:
            status = "LIMITED" if result.status == 1 else "ERROR"
            missing.add("SOLVER_TIME_LIMIT" if result.status == 1 else "SOLVER_FAILURE")
            break
        solution = _extract(problem, model, result, controls)
        solutions.append(solution)
        chosen = []
        terms = {}
        for kind, key, indices in features:
            present = (
                key in solution.devices
                if kind == "site"
                else key in solution.corridors
                if kind == "edge"
                else solution.assignments.get(key[0]) == key[1]
            )
            chosen.append(int(present))
            terms.update({index: 1 if present else -1 for index in indices})
        model.row(terms, high=sum(chosen) - 1)
        if result.status == 1:
            status = "LIMITED"
            missing.add("SOLVER_TIME_LIMIT")
            break
    if len(solutions) < count:
        missing.add("PORTFOLIO_STRUCTURAL_SHORTFALL")
    return EchoPortfolio(
        problem_digest=fingerprint(problem),
        status=status,
        requested_count=count,
        solutions=solutions,
        feedback=feedback,
        missing_items=sorted(missing),
        solver_version=scipy.__version__,
    )
