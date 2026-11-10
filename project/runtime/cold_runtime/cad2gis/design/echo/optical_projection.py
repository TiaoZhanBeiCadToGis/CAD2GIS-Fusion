"""Trusted current projection -> bounded logical paths on its fixed carrier scope."""

import heapq
from collections import Counter, defaultdict

from cad2gis.scene.models import fingerprint

from .indoor_layers import checked_layouts
from .network import line_length, metric_transform
from .optical_models import OpticalProblem, OpticalRules
from .optical_tree import tree_catalog
from .oracle import verify_echo


def build_optical_problem(projection, baseline, rules, *, fixed_branches=None, fixed_cables=None, fixed_cable_loads=None):
    """Input must be a canonical current/source-checked projection, not raw CAD.

    This adapter verifies the old decision/indoor records, but does not authenticate
    a raw source package or grant an old artifact current approval authority.
    """
    rules=OpticalRules.model_validate(rules.to_record())
    if (not projection.physical_access or not projection.network_digest
            or rules.service_unit!=projection.problem.service_unit):
        raise ValueError('OPTICAL_PHYSICAL_SOURCE_AND_UNIT_REQUIRED')
    if verify_echo(projection.problem,baseline,controls=projection.flow_controls).status!='PASS':
        raise ValueError('OPTICAL_CARRIER_BASELINE_INVALID')
    checked_layouts(projection,baseline)
    forward=metric_transform(projection.source_crs,rules.metric_crs)
    original={e.corridor_id:e for e in projection.problem.corridors};carriers=[];adjacency=defaultdict(list)
    for key,spec_id in sorted(baseline.corridors.items()):
        edge=original[key];route=projection.routes.get(key)
        if (route is None or route.geometry.coordinates[0]!=projection.points[edge.from_node].coordinates
                or route.geometry.coordinates[-1]!=projection.points[edge.to_node].coordinates):
            raise ValueError('OPTICAL_CARRIER_GEOMETRY_BINDING')
        length=line_length(route.geometry,forward)
        if length<=0:raise ValueError('OPTICAL_CARRIER_LENGTH')
        spec=next(s for s in edge.specifications if s.spec_id==spec_id)
        carriers.append({'carrier_id': key,'from_node': edge.from_node,'to_node': edge.to_node,
            'capacity': spec.capacity,'length_m': length,'fixed_cost': float(edge.fixed_cost+spec.cost)})
        adjacency[edge.from_node].append((edge.to_node,key,length))
        adjacency[edge.to_node].append((edge.from_node,key,length))
    sites={s.site_id:s for s in projection.problem.sites};units={d.demand_id:d.units for d in projection.problem.demands}
    active={site for site in baseline.assignments.values()}
    if len({sites[s].node_id for s in active})!=len(active):
        raise ValueError('OPTICAL_COLOCATED_TERMINALS_REQUIRE_ADAPTER')
    demands=Counter()
    for demand,site in baseline.assignments.items():demands[sites[site].node_id]+=units[demand]
    root=projection.problem.root
    branches=sorted(n for n,edges in adjacency.items() if len(edges)>=3 and n not in {root,*demands})
    def shortest(start):
        distances={start:0.0};parents={};queue=[(0.0,start)]
        while queue:
            distance,node=heapq.heappop(queue)
            if distance!=distances[node]:continue
            if node in demands:continue
            for target,key,length in sorted(adjacency[node]):
                proposed=distance+length
                if proposed<distances.get(target,float('inf')):
                    distances[target]=proposed;parents[target]=(node,key)
                    heapq.heappush(queue,(proposed,target))
        return distances,parents
    paths={node:shortest(node) for node in [root,*branches]};pairs={(root,n) for n in [*branches,*demands]}
    # Preserve actual neighbouring junction connections even if a long bridge
    # falls outside metric-nearest pruning. Otherwise the catalog can lose the
    # carrier graph's connectivity before optical choices are considered.
    endpoints={root,*branches,*demands}
    for source in branches:
        reached={source};pending=[n for n,_,_ in adjacency[source]]
        while pending:
            node=pending.pop()
            if node in reached:continue
            reached.add(node)
            if node in endpoints:
                if node!=root:pairs.add((source,node))
            else:pending.extend(n for n,_,_ in adjacency[node] if n not in reached)
    for source in branches:
        nearest=sorted((n for n in branches if n!=source and n in paths[source][0]),
                       key=lambda n:(paths[source][0][n],n))[:rules.neighbors]
        pairs.update((source,n) for n in nearest)
    for target in demands:
        nearest=sorted((b for b in branches if target in paths[b][0]),
                       key=lambda b:(paths[b][0][target],b))[:rules.neighbors]
        pairs.update((b,target) for b in nearest)
    arcs=[]
    for a,b in sorted(pairs):
        distances,parents=paths[a]
        if b not in distances:continue
        keys=[];node=b
        while node!=a:
            node,key=parents[node];keys.append(key)
        keys.reverse()
        arcs.append({'arc_id': 'optical:'+fingerprint([a,b,keys]),'from_node': a,'to_node': b,
                         'carriers': keys,'length_m': float(distances[b])})
    from .optical_models import OpticalCarrier
    tree_arcs,_=tree_catalog(root,demands,branches,[OpticalCarrier.model_validate(c) for c in carriers],
                            rules.root_outlets,rules.branch_outlets)
    by_id={a['arc_id']:a for a in [*arcs,*tree_arcs]}
    arcs=[by_id[k] for k in sorted(by_id)]
    return OpticalProblem(source_digest=fingerprint([fingerprint(projection),fingerprint(baseline)]),root=root,
        nodes=projection.problem.nodes,demands=dict(demands),candidate_branches=branches,rules=rules,
        carriers=carriers,arcs=arcs,fixed_branches=fixed_branches or {},
        fixed_cables=fixed_cables or {},fixed_cable_loads=fixed_cable_loads or {})
