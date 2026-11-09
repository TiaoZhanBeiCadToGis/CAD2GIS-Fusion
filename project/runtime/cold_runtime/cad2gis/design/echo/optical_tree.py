"""Deterministic fixed-carrier tree contraction paths, not new physical routes."""

import heapq
from collections import defaultdict

from cad2gis.scene.models import fingerprint


def tree_catalog(root, demands, branches, carriers, root_limit, branch_limit):
    adjacency=defaultdict(list);lengths={}
    for c in carriers:
        adjacency[c.from_node].append((c.to_node,c.carrier_id,c.length_m))
        adjacency[c.to_node].append((c.from_node,c.carrier_id,c.length_m));lengths[c.carrier_id]=c.length_m
    distances={root:0.0};physical_parent={};queue=[(0.0,root)]
    while queue:
        distance,node=heapq.heappop(queue)
        if distance!=distances[node] or node in demands:continue
        for neighbor,key,length in sorted(adjacency[node]):
            proposed=distance+length
            if proposed<distances.get(neighbor,float('inf')):
                distances[neighbor]=proposed;physical_parent[neighbor]=(node,key)
                heapq.heappush(queue,(proposed,neighbor))
    if any(n not in distances for n in demands):return [],[]
    used={root}
    for terminal in demands:
        node=terminal
        while node not in used:
            used.add(node);node=physical_parent[node][0]
    children=defaultdict(list)
    for node in used-{root}:children[physical_parent[node][0]].append(node)
    joints={node for node in used-{root} if len(children[node])>=2}
    if not joints<=set(branches):return [],[]
    logical={root,*joints,*demands};parents={};paths={};catalog={}
    def arc(a,b,path):
        key='optical:'+fingerprint([a,b,path])
        catalog[key]={'arc_id':key,'from_node':a,'to_node':b,'carriers':list(path),
                      'length_m':float(sum(lengths[k] for k in path))}
        return key
    for node in sorted(logical-{root}):
        parent,key=physical_parent[node];path=[key]
        while parent not in logical:
            parent,key=physical_parent[parent];path.append(key)
        parents[node]=parent;paths[node]=list(reversed(path))
    def snapshot():return {n:arc(parents[n],n,paths[n]) for n in sorted(parents)}
    trees=[snapshot()]
    for node in sorted(joints,key=lambda n:(-distances[n],n)):
        parent=parents[node];offspring=sorted(n for n,p in parents.items() if p==node)
        siblings=sum(p==parent for p in parents.values());limit=root_limit if parent==root else branch_limit
        if siblings-1+len(offspring)>limit:continue
        for child in offspring:
            parents[child]=parent;paths[child]=paths[node]+paths[child]
        del parents[node];del paths[node];trees.append(snapshot())
    return [catalog[k] for k in sorted(catalog)],trees
