"""Bounded demand-only source transitions on unchanged reviewed carriers."""

from copy import deepcopy

from cad2gis.scene.models import fingerprint

from .indoor_layers import checked_layouts
from .models import EchoSolution
from .optical_verify import verify_optical
from .oracle import check_decisions, verify_echo


def rebase_carrier(before, after, baseline):
    """Revalidate fixed roads/assignments; only affected indoor layout may vary.

    Both projections must have been rebuilt by the trusted host from public
    facts. This function grants neither artifact authentication nor approval.
    No new/moved/removed buildings, roads, rules, observations or roots here.
    """
    if verify_echo(before.problem, baseline, controls=before.flow_controls).status != "PASS":
        raise ValueError("OPTICAL_SOURCE_OLD_CARRIER_INVALID")
    old, new = before.to_record(), after.to_record()
    old_problem, new_problem = old.pop("problem"), new.pop("problem")
    for records in (old, new):
        records.pop("indoor_plans"); records.pop("indoor_spatial")
        controls = records.get("flow_controls")
        if controls: controls.pop("source_digest")
    if old != new or not before.indoor_plans or before.indoor_plans.keys() != after.indoor_plans.keys():
        raise ValueError("OPTICAL_SOURCE_FIXED_CARRIER_CHANGED")
    old_demands = {d.demand_id: d.units for d in before.problem.demands}
    new_demands = {d.demand_id: d.units for d in after.problem.demands}
    if old_demands.keys() != new_demands.keys():
        raise ValueError("OPTICAL_SOURCE_DEMAND_IDENTITIES_CHANGED")
    changed = {d for d in old_demands if old_demands[d] != new_demands[d]}
    if not changed:
        raise ValueError("OPTICAL_SOURCE_DEMAND_CHANGE_REQUIRED")
    for records in (old_problem, new_problem):
        records.pop("source_digest")
        for demand in records["demands"]: demand.pop("units")
        for site in records["sites"]:
            if site["site_id"] in {baseline.assignments[d] for d in changed}:
                site.pop("specifications")
    if old_problem != new_problem:
        raise ValueError("OPTICAL_SOURCE_MODEL_OR_RULE_CHANGED")
    for site, prior in before.indoor_plans.items():
        current = after.indoor_plans[site]
        a, b = deepcopy(prior.source_fact.to_record()), deepcopy(current.source_fact.to_record())
        for record in (a, b):
            for field in ("NB_LOC_TOT", "households"):
                record["properties"].pop(field, None)
        if (a != b or prior.rules_digest != current.rules_digest
                or prior.group_basis != current.group_basis or prior.group_evidence_ref != current.group_evidence_ref):
            raise ValueError("OPTICAL_SOURCE_BUILDING_FACT_CHANGED")
    devices = dict(baseline.devices)
    sites = {s.site_id: s for s in after.problem.sites}
    for site in {baseline.assignments[d] for d in changed}:
        load = sum(new_demands[d] for d, selected in baseline.assignments.items() if selected == site)
        choices = [s for s in sites[site].specifications if s.capacity >= load]
        if not choices: raise ValueError("OPTICAL_SOURCE_INDOOR_CAPACITY_CONFLICT")
        devices[site] = min(choices, key=lambda s: (s.cost, s.spec_id)).spec_id
    checked = check_decisions(after.problem, devices=devices, assignments=baseline.assignments,
                              corridors=baseline.corridors, controls=after.flow_controls)
    if checked.status != "PASS":
        raise ValueError("OPTICAL_SOURCE_FIXED_CARRIER_CAPACITY_CONFLICT")
    result = EchoSolution(devices=devices, assignments=baseline.assignments, corridors=baseline.corridors,
        corridor_flows=checked.corridor_flows, total_cost=checked.total_cost,
        structure_digest=baseline.structure_digest, verification=checked,
        optimality_scope="TIME_LIMIT_INCUMBENT", lower_bound=None, relative_gap=None)
    checked_layouts(after, result)
    terminals = {sites[baseline.assignments[d]].node_id for d in changed}
    return result, terminals


def local_constraints(previous, solution, current, changed):
    """Release changed terminals and their ancestors, retain other cable choices."""
    if verify_optical(previous, solution).status != "PASS":
        raise ValueError("OPTICAL_SOURCE_OLD_OPTICAL_INVALID")
    if (not set(changed) <= previous.demands.keys() or previous.demands.keys() != current.demands.keys()
            or previous.root != current.root
            or fingerprint([c.to_record() for c in previous.carriers]) != fingerprint([c.to_record() for c in current.carriers])):
        raise ValueError("OPTICAL_SOURCE_BOUNDARY_CHANGED")
    arcs = {a.arc_id: a for a in previous.arcs}
    parents = {arcs[k].to_node: arcs[k].from_node for k in solution.cables}
    affected = set(changed)
    for node in changed:
        while node != previous.root:
            node = parents[node]; affected.add(node)
    fixed = {a.arc_id: solution.cables.get(a.arc_id) for a in current.arcs if a.to_node not in affected}
    return {"fixed_branches": {n: solution.devices.get(n) for n in current.candidate_branches if n not in affected},
        "fixed_cables": fixed, "fixed_cable_loads": {k: solution.cable_loads[k] for k, s in fixed.items() if s is not None}}
