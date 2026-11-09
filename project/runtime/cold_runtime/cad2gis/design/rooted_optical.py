"""Deterministic shared physical backbone and outward optical candidates.

This is a bounded metric-MST construction, not an optimal Steiner certificate.
The topology is rebuilt solely from admitted physical candidates and premises.
"""
from collections import defaultdict
from itertools import combinations,pairwise
import math
import time
import networkx as nx
from cad2gis.scene.models import fingerprint
from .engineering_profiles import root_outlet_limit


def _tick(deadline):
    if deadline is not None and time.monotonic()>=deadline:raise TimeoutError('ROOTED_BACKBONE_DEADLINE')


def backbone_search_options(rules):
    q=rules.get('backbone_search')
    if q is None:return dict(variants=1,seconds=0.)
    if (not isinstance(q,dict) or not {'variants','seconds'}<=set(q)
        or set(q)-{'variants','seconds','district_neighborhoods'} or type(q['variants']) is not int
        or not 1<=q['variants']<=8 or type(q['seconds']) not in (int,float)
        or not math.isfinite(q['seconds']) or not 0<q['seconds']<=300):
        raise ValueError('BACKBONE_SEARCH_POLICY')
    if type(q.get('district_neighborhoods',0)) is not int or not 0<=q.get('district_neighborhoods',0)<=8:
        raise ValueError('BACKBONE_SEARCH_DISTRICTS')
    if not rules.get('engineering',{}).get('rooted_backbone'):raise ValueError('BACKBONE_SEARCH_ROOTED_REQUIRED')
    return q


def install_rooted_backbone(p,points,*,max_branches=96,allowed_sites=None,deadline_at=None,variant=0):
    if type(variant) is not int or not 0<=variant<8:raise ValueError('ROOTED_VARIANT')
    terminals={d['node'] for d in p['demands'].values()};root=p['root'];private=defaultdict(list)
    g=nx.Graph();g.add_nodes_from(p['nodes'])
    minimum=min(s['cost'] for s in p['cable_specs'])
    def add(c):
        a,b=c['from_node'],c['to_node'];weight=c['fixed_cost']+minimum*c['length_m']
        if variant>1:
            # Diversify search weights only; never alter engineering costs.
            fraction=int(fingerprint([variant,c['carrier_id']])[:8],16)/0xffffffff
            weight*=1.+.5*fraction
        score=(weight,c['carrier_id'])
        if not g.has_edge(a,b) or score<(g[a][b]['weight'],g[a][b]['key']):
            g.add_edge(a,b,weight=weight,length=c['length_m'],key=c['carrier_id'])
    for c in sorted(p['carriers'],key=lambda c:c['carrier_id']):
        ends={c['from_node'],c['to_node']};owners=ends&terminals
        if owners or c.get('private_building_nodes'):
            for owner in owners:
                if len(owners)==1:private[owner].append(c)
            continue
        add(c)
    component=nx.node_connected_component(g,root)
    root_cost=nx.single_source_dijkstra_path_length(g,root,weight='weight') if variant else {}
    for n in sorted(terminals):
        choices=[c for c in private[n] if ({c['from_node'],c['to_node']}-{n})<=component]
        if not choices:raise ValueError('ROOTED_PREMISE_UNREACHABLE:'+n)
        def entry_score(c):
            cost=c['fixed_cost']+minimum*c['length_m']
            if variant:
                target=next(iter({c['from_node'],c['to_node']}-{n}));cost+=root_cost[target]
                if variant>1:cost*=1.+.25*int(fingerprint([variant,n,c['carrier_id']])[:8],16)/0xffffffff
            return cost,c['carrier_id']
        add(min(choices,key=entry_score))
    required=sorted(terminals|{root});short={}
    for n in required:
        _tick(deadline_at);short[n]=nx.single_source_dijkstra(g,n,weight='weight')
    closure=nx.Graph();closure.add_nodes_from(required)
    for a,b in combinations(required,2):
        if b not in short[a][0]:raise ValueError('ROOTED_PREMISE_UNREACHABLE:'+b)
        closure.add_edge(a,b,weight=short[a][0][b])
    # Edge insertion and node identities are sorted so ties survive worker /
    # verifier hash randomization and independent process reconstruction.
    metric=nx.minimum_spanning_tree(closure,weight='weight',algorithm='kruskal')
    expanded=nx.Graph()
    for a,b in sorted(metric.edges()):
        for x,y in pairwise(short[a][1][b]):expanded.add_edge(x,y,**g[x][y])
    ordered=nx.Graph();ordered.add_nodes_from(sorted(expanded))
    for a,b,d in sorted(expanded.edges(data=True),key=lambda r:(r[2]['weight'],min(r[0],r[1]),max(r[0],r[1]),r[2]['key'])):
        ordered.add_edge(a,b,**d)
    tree=nx.minimum_spanning_tree(ordered,weight='weight',algorithm='kruskal')
    leaves=sorted(n for n in tree if tree.degree(n)==1 and n not in required)
    while leaves:
        n=leaves.pop()
        if n not in tree or tree.degree(n)!=1 or n in required:continue
        parent=next(iter(tree[n]));tree.remove_node(n)
        if tree.degree(parent)==1 and parent not in required:leaves.append(parent)
    parent={};distance={root:0.};order=[root]
    for n in order:
        for child in sorted(tree[n]):
            if child in distance:continue
            parent[child]=n;distance[child]=distance[n]+tree[n][child]['length'];order.append(child)
    if not set(required)<=set(order):raise ValueError('ROOTED_PREMISE_UNREACHABLE')
    ids=sorted(d['key'] for _,_,d in tree.edges(data=True))
    p['rooted_backbone']=dict(version='1',root=root,carrier_ids=ids,parent=parent,distance_m=distance,
        method='DETERMINISTIC_METRIC_MST_PRUNED_V1')
    if variant:p['rooted_backbone'].update(variant=variant,method='DETERMINISTIC_VARIANT_METRIC_MST_PRUNED_V1')
    candidates=(set(allowed_sites) if allowed_sites is not None else set(tree))&set(tree)-terminals-{root}
    subtree={n:int(n in terminals) for n in tree}
    for n in reversed(order[1:]):subtree[parent[n]]+=subtree[n]
    trunk=sorted((n for n in candidates if subtree[n]==len(terminals)),key=lambda n:(distance[n],n))
    count=min(len(trunk),max(1,root_outlet_limit(p)*2));chosen=[]
    if count:
        chosen=[trunk[round(i*(len(trunk)-1)/max(1,count-1))] for i in range(count)]
    for n in sorted(terminals):
        current=parent.get(n)
        while current is not None and current not in candidates:current=parent.get(current)
        if current is not None and current not in chosen:chosen.append(current)
    for n in sorted(candidates,key=lambda n:(-tree.degree(n),-distance[n],n)):
        if n not in chosen:chosen.append(n)
    p['branches']=sorted(chosen[:max_branches])
    p['arcs']=[a for a in p['arcs'] if a.get('kind')=='INDOOR_PASS_THROUGH']
    refresh_rooted_arcs(p)
    return p


def ancestor_sites(p,target):
    parent=p['rooted_backbone']['parent'];sites=set(p['branches']);result=[]
    current=target
    while current in parent:
        current=parent[current]
        if current in sites:result.append(current)
    return result


def common_ancestor_sites(p,targets):
    result=None
    for n in targets:
        sites=set(ancestor_sites(p,n));result=sites if result is None else result&sites
    return result or set()


def rooted_path(p,source,target):
    parent=p['rooted_backbone']['parent'];selected=set(p['rooted_backbone']['carrier_ids'])
    edges={frozenset((c['from_node'],c['to_node'])):c['carrier_id'] for c in p['carriers'] if c['carrier_id'] in selected}
    current=target;result=[]
    while current!=source:
        if current not in parent:return None
        a=parent[current];result.append(edges[frozenset((a,current))]);current=a
    return list(reversed(result))


def refresh_rooted_arcs(p):
    lengths={c['carrier_id']:c['length_m'] for c in p['carriers']};known={(a['from_node'],a['to_node']) for a in p['arcs']}
    for target in [*p['branches'],*sorted(p['facilities'])]:
        physical=p['facilities'][target]['node'] if target in p['facilities'] else target
        for source in [p['root'],*ancestor_sites(p,physical)[:10]]:
            if source==target or (source,target) in known:continue
            keys=rooted_path(p,source,physical)
            if keys is None:continue
            sig=[source,target,keys]
            p['arcs'].append(dict(arc_id='rooted-arc:'+fingerprint(sig),from_node=source,to_node=target,
                carriers=keys,length_m=sum(lengths[k] for k in keys)))
            known.add((source,target))
    p['arcs'].sort(key=lambda a:a['arc_id'])
    return p


def validate_rooted_catalog(p):
    from .full_graph_routing import routing_search_options
    full_graph=routing_search_options(p)
    q=p.get('rooted_backbone')
    if q is None:
        if p.get('engineering',{}).get('rooted_backbone'):raise ValueError('ROOTED_BACKBONE_REQUIRED')
        return
    fields={'version','root','carrier_ids','parent','distance_m','method'}
    variant=q.get('variant',0) if isinstance(q,dict) else None
    if (not isinstance(q,dict) or type(variant) is not int or not 0<=variant<8
        or set(q)!=(fields|({'variant'} if variant else set())) or q['version']!='1' or q['root']!=p['root']
        or q['method']!=('DETERMINISTIC_VARIANT_METRIC_MST_PRUNED_V1' if variant else 'DETERMINISTIC_METRIC_MST_PRUNED_V1')):
        raise ValueError('ROOTED_BACKBONE_SCHEMA')
    cs={c['carrier_id']:c for c in p['carriers']};ids=q['carrier_ids']
    if not isinstance(ids,list) or len(ids)!=len(set(ids)) or not set(ids)<=set(cs):raise ValueError('ROOTED_CARRIER_BINDING')
    tree=nx.Graph();tree.add_node(p['root'])
    for k in ids:
        c=cs[k];tree.add_edge(c['from_node'],c['to_node'],length=c['length_m'])
    if len(tree.edges)!=len(ids) or not nx.is_tree(tree):raise ValueError('ROOTED_NOT_TREE')
    if not {d['node'] for d in p['demands'].values()}<=set(tree):raise ValueError('ROOTED_PREMISE_UNREACHABLE')
    parent={};distance={p['root']:0.};order=[p['root']]
    for n in order:
        for child in sorted(tree[n]):
            if child in distance:continue
            parent[child]=n;distance[child]=distance[n]+tree[n][child]['length'];order.append(child)
    if parent!=q['parent'] or set(distance)!=set(q['distance_m']):raise ValueError('ROOTED_PARENT_BINDING')
    if any(type(q['distance_m'][n]) not in (int,float) or not math.isfinite(q['distance_m'][n]) or
        not math.isclose(distance[n],q['distance_m'][n],abs_tol=1e-6) for n in distance):raise ValueError('ROOTED_DISTANCE_BINDING')
    selected=set(ids)
    # The seed tree is still checked above. In the explicit new mode the
    # general facility path and optical-tree validators govern searched arcs.
    if full_graph:
        from .full_graph_routing import admitted
        if any(not admitted(cs[k]) for a in p['arcs'] if a.get('kind')!='INDOOR_PASS_THROUGH' for k in a['carriers']):
            raise ValueError('ROUTING_SEARCH_UNADMITTED_CARRIER')
        return
    for arc in p['arcs']:
        if arc.get('kind')=='INDOOR_PASS_THROUGH':continue
        current=arc['from_node']
        for key in arc['carriers']:
            if key not in selected:raise ValueError('ROOTED_OFF_BACKBONE')
            c=cs[key];n=c['to_node'] if current==c['from_node'] else c['from_node']
            if parent.get(n)!=current:raise ValueError('ROOTED_BACKTRACK_ARC')
            current=n


def rooted_solution_audit(p,solution):
    from .echo.facility_optical import check_facility
    check=check_facility(p,solution)
    if check['status']!='PASS':raise ValueError('ROOTED_SOLUTION_INVALID:'+str(check))
    arcs={a['arc_id']:a for a in p['arcs']};incoming={arcs[k]['to_node']:(arcs[k]['from_node'],k) for k in solution['cables']}
    worst=0.;backtracking=0.;chains={}
    full_graph=p.get('routing_search')
    if full_graph:
        from types import SimpleNamespace
        from .full_graph_routing import FullGraphPaths
        distances=FullGraphPaths(SimpleNamespace(problem=p)).paths(p['root'])[0]
    for f in solution['pbos']:
        current=f;length=0.
        while current!=p['root']:
            parent,key=incoming[current];length+=arcs[key]['length_m'];current=parent
        direct=(distances if full_graph else p['rooted_backbone']['distance_m'])[p['facilities'][f]['node']]
        extra=max(0.,length-direct);backtracking+=extra
        worst=max(worst,length/direct if direct>1e-9 else 1.)
        chains[f]=dict(outdoor_feeder_m=length,backbone_root_m=direct,extra_m=extra)
    if full_graph:
        return dict(status='PASS',backtracking_m=backtracking,max_feeder_detour_ratio=worst,
            boxes=chains,distance_reference='FULL_ADMITTED_PUBLIC_GRAPH',
            detour_is_diagnostic_not_infeasibility=True,indoor_lengths_measured=False,global_optimum_claimed=False)
    if backtracking>1e-5:raise ValueError('ROOTED_FEEDER_BACKTRACK')
    return dict(status='PASS',backtracking_m=backtracking,max_feeder_detour_ratio=worst,
        boxes=chains,indoor_lengths_measured=False,global_optimum_claimed=False)
