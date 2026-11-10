"""Finite whole-building reassignment research with fixed, permitted manual PMs.

Recomputes shortest distances on the admitted source public graph. It does not
read optical routes, move sites, certify hardware, or claim a network optimum.
"""
import argparse
from collections import defaultdict, Counter
from heapq import heappop, heappush
from itertools import combinations
from pathlib import Path
import hashlib
import json
import math
import time


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate(source_root, output):
    started = time.monotonic()
    prepared = source_root / "prepared-01"
    files = {
        "catalog": prepared / "catalog.json",
        "paths": prepared / "candidate-paths.json",
        "source": prepared / "source-input.json",
        "policy": prepared / "policy.json",
        "freeze": prepared / "freeze.json",
        "registry": source_root / "formal-site-registry.json",
        "selection": source_root / "final-selection.json",
        "prices": source_root / "accepted-cost-incumbent-05/cost-prices.json",
        "old_assignment": source_root / "accepted-cost-incumbent-05/cost-incumbent-6/assignment.json",
        "old_length_assignment": source_root / "preserved-pure-length-04/length-incumbent-4/assignment.json",
    }
    # Pin the complete read ledger before decoding any source or writing output.
    pins = {name: {"path": str(path.resolve()), "sha256": sha(path)} for name, path in files.items()}
    data = {name: json.loads(path.read_text(encoding="utf-8")) for name, path in files.items()}
    for name in ("catalog", "paths", "source", "policy"):
        assert data["freeze"]["pins"][files[name].name] == pins[name]["sha256"]
    raw, policy, prices = data["catalog"], data["policy"], data["prices"]
    p = raw["problem"]
    sites = sorted(row["node"] for row in data["registry"]["sites"])
    assert len(sites) == 2 and set(sites) == set(data["paths"]["nodes"])
    assert all(row["survey_confirmed"] and row["permission_confirmed"] and row["installation_allowed"] for row in data["registry"]["sites"])
    premises = {r["id"]: r for r in data["source"]["premises"] if r["units"] > 0}
    units = {i: r["units"] for i, r in premises.items()}
    assert all(type(n) is int and n > 0 for n in units.values())
    assert units == {i: r["units"] for i, r in raw["demand_index"].items() if r["units"] > 0}
    assert sum(units.values()) == data["source"]["total_units"]
    old = data["old_assignment"]["assignment"]
    assert old == data["old_length_assignment"]["assignment"] and set(old) == set(units)
    assert set(old.values()) == set(sites)
    old_types = data["old_assignment"]["sites"]
    types = {t["id"]: t for t in policy["types"]}
    terminals = {r["node"] for r in p["demands"].values()}
    carriers = {c["carrier_id"]: c for c in p["carriers"]}
    adjacency = defaultdict(list)
    admitted_count = 0
    for c in sorted(carriers.values(), key=lambda r: r["carrier_id"]):
        if c.get("surface_kind") in {"BUILDING_PASSAGE", "UNCERTAIN_GROUND"}:
            continue
        a, b = c["from_node"], c["to_node"]
        owners = set(c.get("private_building_nodes", []))
        for x, y in ((a, b), (b, a)):
            if x in terminals or (owners and y not in owners):
                continue
            adjacency[x].append((y, c["length_m"], c["carrier_id"]))
        admitted_count += 1

    def shortest(start):
        dist, pred, queue = {start: 0.0}, {}, [(0.0, start)]
        while queue:
            length, node = heappop(queue)
            if length != dist[node]:
                continue
            for target, weight, key in adjacency[node]:
                nxt = length + weight
                if nxt < dist.get(target, math.inf):
                    dist[target], pred[target] = nxt, (node, key)
                    heappush(queue, (nxt, target))
        return dist, pred

    distances, routes = {}, {}
    root = p["root"]
    results = {node: shortest(node) for node in [*sites, root]}
    def path_keys(start, target):
        pred = results[start][1]
        keys = []
        while target != start:
            target, key = pred[target]
            keys.append(key)
        return tuple(reversed(keys))
    max_delta = 0.0
    for i in sorted(units):
        target = raw["demand_index"][i]["node"]
        distances[i] = {}
        for site in sites:
            d = results[site][0].get(target, math.inf)
            assert math.isfinite(d)
            distances[i][site] = d
            routes[i, site] = frozenset(path_keys(site, target))
            max_delta = max(max_delta, abs(d - data["paths"]["distances"][i][site]))
    assert max_delta < 1e-6
    root_keys = set().union(*(path_keys(root, node) for node in sites))
    root_m = sum(results[root][0][node] for node in sites)
    cable_rates = {i: min((s for s in prices["cable_specs"] if s["capacity"] >= n), key=lambda s: s["capacity"])["cost"] for i, n in units.items()}
    old_loads = {s: sum(units[i] for i in units if old[i] == s) for s in sites}
    assert old_loads == data["old_assignment"]["loads"]
    capacity_rejections = Counter()
    candidates = []
    for size in (0, 1, 2):
        for changed in combinations(sorted(units), size):
            assignment = dict(old)
            for i in changed:
                assignment[i] = sites[1] if old[i] == sites[0] else sites[0]
            loads = {s: sum(units[i] for i in units if assignment[i] == s) for s in sites}
            if any(not 0 < loads[s] <= types[old_types[s]]["capacity"] for s in sites):
                capacity_rejections["current_types"] += 1
                continue
            if any(distances[i][assignment[i]] > policy["maximum_pm_service_distance_m"] for i in units):
                capacity_rejections["service_distance"] += 1
                continue
            minimum_types = {s: min((t for t in types.values() if t["capacity"] >= loads[s]), key=lambda t: (t["opening_cost"], t["capacity"]))["id"] for s in sites}
            all_keys = root_keys.copy()
            length = 0.0
            cable = 0.0
            for i in units:
                s = assignment[i]
                all_keys.update(routes[i, s])
                length += distances[i][s]
                cable += distances[i][s] * cable_rates[i]
            civil_m = sum(carriers[k]["length_m"] for k in sorted(all_keys))
            opening = sum(types[t]["opening_cost"] for t in minimum_types.values())
            # Same explicit research screening assumptions as auto_pm: route
            # union charged at 400/m and transport FO144 proxy charged at 88/m.
            score = cable + 400.0 * civil_m + 88.0 * root_m + opening
            changed_rows = [{"building_id": i, "code": premises[i]["code"], "units": units[i], "from_pm": old[i], "to_pm": assignment[i]} for i in changed]
            candidates.append(dict(assignment=assignment, sites=minimum_types, loads=loads, changed_buildings=changed_rows,
                surrogate=dict(shortest_pm_building_distance_sum_m=length, shortest_root_pm_distance_sum_m=root_m,
                    independent_shortest_route_union_m=civil_m, distribution_cable_proxy_mad_ht=cable,
                    civil_proxy_mad_ht=400.0*civil_m, transport_cable_proxy_mad_ht=88.0*root_m,
                    cabinet_opening_research_mad_ht=opening, total_research_screening_proxy_mad_ht=score)))
    identity = lambda q: tuple(sorted(q["assignment"].items()))
    cost_key = lambda q: (q["surrogate"]["total_research_screening_proxy_mad_ht"], len(q["changed_buildings"]), identity(q))
    length_key = lambda q: (q["surrogate"]["shortest_pm_building_distance_sum_m"], q["surrogate"]["independent_shortest_route_union_m"], identity(q))
    selected, seen = [], set()
    def choose(label, pool, key):
        for q in sorted(pool, key=key):
            if identity(q) in seen:
                continue
            q = dict(q, id=label, status="FEASIBLE_ASSIGNMENT_RESEARCH_PROPOSAL_REQUIRES_FULL_ROUTING", selection_basis=label)
            selected.append(q)
            seen.add(identity(q))
            return q
        return None
    choose("old-assignment", [q for q in candidates if not q["changed_buildings"]], cost_key)
    current = [q for q in candidates if q["sites"] == old_types and q["changed_buildings"]]
    balanced = [q for q in candidates if all(q["loads"][s] <= 512 for s in sites)]
    choose("current-types-cost-neighbor", current, cost_key)
    choose("current-types-length-neighbor", current, length_key)
    choose("balanced-512-cost-neighbor", balanced, cost_key)
    choose("balanced-512-length-neighbor", balanced, length_key)
    # A geographically close cross-boundary swap adds diversity to cost/length
    # screening. Coordinates are source metric points, never site proposals.
    swaps = [q for q in current if len(q["changed_buildings"]) == 2 and len({r["from_pm"] for r in q["changed_buildings"]}) == 2]
    def geographic_key(q):
        a, b = [raw["points"][raw["demand_index"][r["building_id"]]["node"]]["coordinates"] for r in q["changed_buildings"]]
        return (math.dist(a, b), cost_key(q))
    choose("geographic-boundary-swap", swaps, geographic_key)
    assert len(selected) <= 6
    for q in selected:
        assert set(q["assignment"]) == set(units)
        assert set(q["assignment"].values()) == set(sites)
        assert all(0 < q["loads"][s] <= types[q["sites"][s]]["capacity"] for s in sites)
        q["fixed_pm_node_by_building_id"] = q["assignment"]
        q["type_choices"] = q["sites"]
        q["building_count"] = len(units)
        q["total_units"] = sum(units.values())
    assert all(sha(files[name]) == pin["sha256"] for name, pin in pins.items())
    result = dict(status="FINITE_FIXED_MANUAL_PM_ASSIGNMENT_PROPOSALS_NOT_GLOBAL_OPTIMUM", schema_version=1,
        source_ledger_pins=pins, script_sha256=sha(Path(__file__)), source_only_public_graph=True,
        optical_routes_read=False, site_positions_changed=False, automatically_added_pm_count=0,
        fixed_root_node=root, fixed_site_registry=data["registry"], positive_source_buildings=len(units), total_source_units=sum(units.values()),
        baseline_loads=old_loads, baseline_types=old_types, source_building_units=units,
        shortest_graph_check=dict(method="INDEPENDENT_UNCOMPRESSED_DIJKSTRA", admitted_carriers=admitted_count,
            private_entries_owner_directed=True, building_passage_and_uncertain_ground_excluded=True,
            max_difference_from_prepared_m=max_delta),
        search_scope=dict(maximum_whole_buildings_changed=2, complete_subset_count=sum(math.comb(len(units), k) for k in range(3)),
            feasible_candidate_count=len(candidates), current_type_candidate_count=len(current), balanced_512_candidate_count=len(balanced),
            rejected_counts=dict(capacity_rejections), globally_exhaustive=False),
        surrogate_limitations=["Shortest independent building paths ignore optimized PBO/BPE grouping and optical topology.",
            "Civil union is carrier-length union, not final geometric shared-trench accounting.",
            "400 MAD/m, 88 MAD/m transport cable, and cabinet opening costs are declared research screening assumptions.",
            "Scores cannot replace complete routed costs or establish an optimum."], proposals=selected,
        elapsed_seconds=time.monotonic()-started)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({"output": str(output), "counts": result["search_scope"], "shortest_check": result["shortest_graph_check"], "proposals": [{"id": q["id"], "loads": q["loads"], "changes": len(q["changed_buildings"]), "proxy": q["surrogate"]["total_research_screening_proxy_mad_ht"]} for q in selected]}, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    generate(args.source_root, args.output)
