"""Bounded warm whole-building PM exchange, preserving proven indoor chains.

This is a feasible-seed constructor, not a cold district solver or optimum.
The foreign PM is never promoted to a branch or an optical attachment point.
"""
from collections import defaultdict, Counter
from copy import deepcopy
import itertools
import math
import time
import networkx as nx
from .echo.facility_optical import check_facility
from .engineering_profiles import branch_outlet_limit, branch_minimum_outlets, root_outlet_limit
from .full_graph_routing import FullGraphPaths
from .pm_hierarchy import rehash


def _normalize(p, solution):
    """Reconstruct loads for the complete/partial forest; enforce local ports."""
    arcs = {a["arc_id"]: a for a in p["arcs"]}
    g = nx.DiGraph()
    g.add_nodes_from([p["root"], *solution["devices"], *solution["pbos"]])
    incoming = {}
    for key in solution["cables"]:
        a = arcs[key]
        if a["to_node"] in incoming: raise ValueError("EXCHANGE_MULTIPLE_PARENTS")
        incoming[a["to_node"]] = key
        g.add_edge(a["from_node"], a["to_node"])
    if not nx.is_directed_acyclic_graph(g): raise ValueError("EXCHANGE_CYCLE")
    loads = Counter()
    for demand, facility in solution["assignments"].items(): loads[facility] += p["demands"][demand]["units"]
    for node in reversed(list(nx.topological_sort(g))):
        for child in g.successors(node): loads[node] += loads[child]
    for node in solution["devices"]:
        choices = [s for s in p["branch_specs"] if s["capacity"] >= loads[node] and branch_minimum_outlets(s) <= g.out_degree(node) <= branch_outlet_limit(p,s)]
        if not choices: raise ValueError("EXCHANGE_BPE_LOAD_OR_PORTS")
        solution["devices"][node] = min(choices, key=lambda s:(s["capacity"],s["cost"],s["spec_id"]))["spec_id"]
    if g.out_degree(p["root"]) > root_outlet_limit(p): raise ValueError("EXCHANGE_ROOT_PORTS")
    for node in solution["pbos"]:
        local = [d for d,f in solution["assignments"].items() if f == node]
        units = sum(p["demands"][d]["units"] for d in local)
        reserve = sum(p["demands"][d]["reserve"] for d in local)
        choices = [s for s in p["facilities"][node]["specs"] if units+max(reserve,s.get("reserve",0)) <= s["capacity"]]
        if not choices: raise ValueError("EXCHANGE_LOCAL_PBO_CAPACITY")
        solution["pbos"][node] = min(choices,key=lambda s:(s["capacity"],s["cost"],s["spec_id"]))["spec_id"]
    for node,key in incoming.items():
        choices = [s for s in p["cable_specs"] if 0 < loads[node] <= s["capacity"]]
        if not choices: raise ValueError("EXCHANGE_FEEDER_CAPACITY")
        solution["cables"][key] = min(choices,key=lambda s:(s["capacity"],s["cost"],s["spec_id"]))["spec_id"]
    return loads


def _prune_empty(p, solution):
    arcs = {a["arc_id"]: a for a in p["arcs"]}
    while True:
        outgoing = {arcs[k]["from_node"] for k in solution["cables"]}
        empty = set(solution["devices"]) - outgoing
        if not empty: return
        for node in empty: solution["devices"].pop(node)
        solution["cables"] = {k:v for k,v in solution["cables"].items() if arcs[k]["to_node"] not in empty}


def _seed_backbone(catalog):
    """Reuse finite admitted paths to extend seed metadata; no fresh visibility."""
    p = catalog.problem
    if "rooted_backbone" not in p: return
    keys = set(p["rooted_backbone"]["carrier_ids"])
    keys.update(k for arc in p["arcs"] for k in arc["carriers"])
    cs = {c["carrier_id"]: c for c in p["carriers"]}
    g = nx.Graph()
    for key in sorted(keys):
        c = cs[key];a,b=c["from_node"],c["to_node"]
        if not g.has_edge(a,b) or (c["length_m"],key)<(g[a][b]["length"],g[a][b]["key"]):
            g.add_edge(a,b,length=c["length_m"],key=key)
    root = p["root"]
    if root not in g: raise ValueError("EXCHANGE_SEED_ROOT_DISCONNECTED")
    tree = nx.minimum_spanning_tree(g.subgraph(nx.node_connected_component(g,root)), weight="length")
    required = {root} | {d["node"] for d in p["demands"].values()}
    if not required <= set(tree): raise ValueError("EXCHANGE_SEED_DEMAND_DISCONNECTED")
    while True:
        empty=[n for n in tree if tree.degree(n)==1 and n not in required]
        if not empty: break
        tree.remove_nodes_from(empty)
    parent={};distance={root:0.};order=[root]
    for node in order:
        for child in sorted(tree[node]):
            if child not in distance:
                parent[child]=node;distance[child]=distance[node]+tree[node][child]["length"];order.append(child)
    p["rooted_backbone"] = dict(version="1",root=root,carrier_ids=sorted(d["key"] for _,_,d in tree.edges(data=True)),parent=parent,distance_m=distance,method="DETERMINISTIC_METRIC_MST_PRUNED_V1")


def retarget_district(models, target_node, owned, input_digest, mode="COST", seconds=30):
    """Return checked warm seed or explicit bounded failure; inputs never mutate."""
    started=time.monotonic();deadline=started+seconds;trace=[]
    def fail(reason): return dict(status="NO_FEASIBLE_WARM_SEED",catalog=None,solution=None,check=dict(status="FAIL",conflicts=[reason]),trace=trace)
    if len(models)!=2 or mode not in {"COST","LENGTH"} or not 0<seconds<=180: return fail("EXCHANGE_SETTINGS")
    catalogs=[m["catalog"] for m in models]
    roots={c.problem["root"] for c in catalogs}
    if len(roots)!=2 or target_node not in roots: return fail("EXCHANGE_TWO_FIXED_ROOTS_REQUIRED")
    target=next(m for m in models if m["catalog"].problem["root"]==target_node)
    other=next(m for m in models if m is not target)
    if catalogs[0].points!=catalogs[1].points or catalogs[0].geometries!=catalogs[1].geometries or catalogs[0].access_evidence!=catalogs[1].access_evidence:
        return fail("EXCHANGE_SOURCE_GEOMETRY_MISMATCH")
    owned=set(owned);all_buildings=set().union(*(set(c.demand_index) for c in catalogs))
    old_owned=set(target["catalog"].demand_index)
    if not owned or not owned<=all_buildings or len(owned^old_owned)>2: return fail("EXCHANGE_WHOLE_BUILDING_SCOPE")
    c=deepcopy(target["catalog"]);p=c.problem;c.input_digest=input_digest
    def merged(name):
        out={}
        for cat in catalogs:
            for key,val in getattr(cat,name).items():
                if key in owned: out[key]=deepcopy(val)
        return out
    c.demand_index=merged("demand_index");c.indoor_plans=merged("indoor_plans")
    p["demands"]={k:deepcopy(v) for cat in catalogs for k,v in cat.problem["demands"].items() if v.get("building") in owned}
    p["facilities"]={k:deepcopy(v) for cat in catalogs for k,v in cat.problem["facilities"].items() if v.get("building",v.get("source_group")) in owned}
    if "indoor" in p:
        p["indoor"]["buildings"]={k:deepcopy(v) for cat in catalogs for k,v in cat.problem.get("indoor",{}).get("buildings",{}).items() if k in owned}
    p["assignments"]=[deepcopy(a) for cat in catalogs for a in cat.problem["assignments"] if a["group"] in p["demands"] and a["facility"] in p["facilities"]]
    c.initial_assignments={k:v for cat in catalogs for k,v in cat.initial_assignments.items() if k in p["demands"] and v in p["facilities"]}
    p["branches"]=sorted(set(p["branches"])-roots)
    allowed={target_node,*p["branches"],*p["facilities"]}
    arcs={a["arc_id"]:deepcopy(a) for cat in catalogs for a in cat.problem["arcs"] if a["from_node"] in allowed and a["to_node"] in allowed}
    p["arcs"]=list(arcs.values())
    s=deepcopy(target["solution"])
    s["pbos"]={k:v for k,v in s["pbos"].items() if k in p["facilities"]}
    s["assignments"]={k:v for k,v in s["assignments"].items() if k in p["demands"]}
    s["cables"]={k:v for k,v in s["cables"].items() if k in arcs and arcs[k]["to_node"] in {*s["pbos"],*s["devices"]} and arcs[k]["from_node"] in {target_node,*s["pbos"],*s["devices"]}}
    _prune_empty(p,s)
    transferred=owned-old_owned
    donor=other["solution"]
    for key,spec in donor["pbos"].items():
        if p["facilities"].get(key,{}).get("building") in transferred: s["pbos"][key]=spec
    s["assignments"].update({key:f for key,f in donor["assignments"].items() if key in p["demands"]})
    for key,spec in donor["cables"].items():
        arc=arcs.get(key)
        if arc and arc.get("kind")=="INDOOR_PASS_THROUGH" and arc["from_node"] in s["pbos"] and arc["to_node"] in s["pbos"]:
            if p["facilities"][arc["from_node"]]["building"]!=p["facilities"][arc["to_node"]]["building"]: return fail("EXCHANGE_CROSS_BUILDING_TRANSIT")
            s["cables"][key]=spec
    if set(s["assignments"])!=set(p["demands"]): return fail("EXCHANGE_SOURCE_ASSIGNMENT_COVERAGE")
    expected_units=sum(row["units"] for row in c.demand_index.values())
    if expected_units!=sum(row["units"] for row in p["demands"].values()): return fail("EXCHANGE_SOURCE_UNIT_CONSERVATION")
    incoming={arcs[k]["to_node"] for k in s["cables"]}
    heads=sorted(set(s["pbos"])-incoming)
    if any(p["facilities"][f]["building"] not in transferred for f in heads): return fail("EXCHANGE_RETAINED_TREE_BROKEN")
    trace.append(dict(phase="WARM_PRUNED_AND_INDOOR_TRANSFERRED",transferred_buildings=sorted(transferred),removed_buildings=sorted(old_owned-owned),external_heads=len(heads),owned_buildings=len(owned),units=expected_units))
    if time.monotonic()>=deadline: return fail("EXCHANGE_DEADLINE")
    # Protect every original building terminal, including those no longer owned,
    # so no private building entry becomes a transit shortcut after filtering.
    paths=FullGraphPaths(c)
    all_terminals={row["node"] for cat in catalogs for row in cat.problem["demands"].values()}
    for node in all_terminals:
        if node in paths.g: paths.g.remove_edges_from(list(paths.g.out_edges(node)))
    def near(nodes, head, count):
        point=c.points[p["facilities"][head]["node"]]
        return sorted(nodes,key=lambda n:(c.points[n].distance(point),n))[:count]
    active=set(s["devices"])
    inactive=set(p["branches"])-active
    inactive_pool=set(n for head in heads for n in near(inactive,head,4))
    path_cache={}
    def route(a,b):
        if (a,b) not in path_cache:
            if time.monotonic()>=deadline: raise TimeoutError
            arc=paths.ensure(a,b);path_cache[a,b]=arc
        return path_cache[a,b]
    beam=[(0.,s,frozenset())]
    try:
        for head in heads:
            candidates=[]
            parent_pool=[target_node,*near(active,head,4)]
            near_inactive=near(inactive_pool,head,4)
            for score,state,opened in beam:
                for parent in [*parent_pool,*sorted(opened)]:
                    arc=route(parent,head)
                    if arc is None: continue
                    proposal=deepcopy(state);proposal["cables"][arc["arc_id"]]=p["cable_specs"][-1]["spec_id"]
                    try:_normalize(p,proposal)
                    except ValueError:continue
                    candidates.append((score+arc["length_m"],proposal,opened))
                if not opened:
                    for new in near_inactive:
                        feeder=route(new,head)
                        if feeder is None:continue
                        for parent in near(parent_pool,head,4):
                            trunk=route(parent,new)
                            if trunk is None:continue
                            proposal=deepcopy(state);proposal["devices"][new]=p["branch_specs"][0]["spec_id"]
                            for arc in (trunk,feeder):proposal["cables"][arc["arc_id"]]=p["cable_specs"][-1]["spec_id"]
                            try:_normalize(p,proposal)
                            except ValueError:continue
                            candidates.append((score+trunk["length_m"]+feeder["length_m"],proposal,frozenset([new])))
            if not candidates:return fail("EXCHANGE_NO_PARENT_CAPACITY_OR_PORTS")
            beam=sorted(candidates,key=lambda row:(row[0],str(sorted(row[1]["cables"]))))[:24]
        _seed_backbone(c)
        for _,proposal,opened in beam:
            if time.monotonic()>=deadline:return fail("EXCHANGE_DEADLINE")
            _normalize(p,proposal)
            checked=check_facility(p,proposal)
            if checked["status"]=="PASS":
                if c.points!=target["catalog"].points or c.geometries!=target["catalog"].geometries:return fail("EXCHANGE_GEOMETRY_CHANGED")
                rehash(c)
                trace.append(dict(phase="COMPLETE_WARM_DISTRICT_VERIFIED",opened_new_bpe=sorted(opened),dijkstra_sources=len(paths.short),path_pairs=len(path_cache),elapsed_s=time.monotonic()-started,units=expected_units,mode=mode,global_optimum_claimed=False))
                return dict(status="PASS",catalog=c,solution=proposal,check=checked,trace=trace)
            trace.append(dict(phase="CANDIDATE_REJECTED",conflicts=checked.get("conflicts")))
    except (ValueError,KeyError,TimeoutError) as exc:
        return fail("EXCHANGE_BOUNDED_FAILURE:"+str(exc))
    return fail("EXCHANGE_NO_VERIFIED_COMPLETE_CANDIDATE")
