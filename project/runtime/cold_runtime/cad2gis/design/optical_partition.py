"""Capacity-constrained contiguous cuts of a rooted physical tree.

Groups follow network paths. Each group has one PM feeder, ending at a
natural downstream device; no artificial group BPE is forced at the PM.
"""
import math,time
import networkx as nx
from .joint_distribution_tree import optimize_distribution_tree,FO_PRICES

def partition_optical_tree(tree,root,targets,*,mode='COST',group_counts=(4,5,6),group_seconds=.015,order=None,on_progress=None):
    if mode not in {'COST','LENGTH'} or not nx.is_tree(tree):raise ValueError('PARTITION_INPUT')
    paths={n:nx.shortest_path(tree,root,n) for n in targets}
    if order is None:
        order=[n for n in nx.dfs_preorder_nodes(tree,root,sort_neighbors=lambda ns:sorted(ns)) if n in targets]
    if len(order)!=len(targets) or set(order)!=set(targets):raise ValueError('PARTITION_TARGET_ORDER')
    n=len(order);cache={};started=time.monotonic()
    def group(i,j):
        if (i,j) in cache:return cache[i,j]
        names=order[i:j];ports=sum(targets[x]['ports'] for x in names)
        if ports>288:return None
        keep={v for x in names for v in paths[x]};local=tree.subgraph(keep).copy()
        for v in local:local.nodes[v]['support_already_required']=tree.degree(v)!=2 or v==root
        solution=optimize_distribution_tree(local,root,{x:targets[x] for x in names},mode=mode,seconds=group_seconds,price_supports=True,root_outlet_limit=1)
        if solution['status']!='PASS':cache[i,j]=None;return None
        if mode=='LENGTH':score=sum(l['length_m'] for l in solution['links'])
        else:
            score=sum(l['length_m']*FO_PRICES[l['capacity']] for l in solution['links'])+650.*sum(c/144 for c in solution['devices'].values())
            score+=sum(local.nodes[v].get('support_cost_mad',6000.) for v in solution['devices'] if tree.degree(v)==2 and v!=root)
        value=dict(targets=names,ports=ports,score=score,topology=solution,tree_nodes=sorted(local));cache[i,j]=value
        return value
    # Dynamic programming jointly chooses feeder groups and their natural
    # downstream optical junctions on each candidate physical tree.
    dp={(0,0):(0.,[])};answers=[]
    for k in range(1,max(group_counts)+1):
        for end in range(k,n+1):
            best=None;load=0
            for start in range(end-1,k-2,-1):
                load+=targets[order[start]]['ports']
                if load>288:break
                previous=dp.get((k-1,start))
                if previous is None:continue
                item=group(start,end)
                if item is None:continue
                value=previous[0]+item['score']
                if best is None or value<best[0]-1e-8:best=(value,previous[1]+[item])
            if best is not None:dp[k,end]=best
        if k in group_counts and (k,n) in dp:
            score,groups=dp[k,n];answers.append(dict(mode=mode,group_count=k,score=score,groups=groups,global_optimum_claimed=False))
        if on_progress:on_progress(dict(groups=k,cached_groups=len(cache),elapsed_seconds=time.monotonic()-started))
    return answers
