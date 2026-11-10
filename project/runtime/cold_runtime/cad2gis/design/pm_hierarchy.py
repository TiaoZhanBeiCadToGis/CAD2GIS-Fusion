"""Opt-in two-PM study: source site facts, independent grouping and transport.

The splitter ratio and service budget are declared research assumptions. This
module never accepts source cable routes or manual subscriber assignments.
"""
from copy import deepcopy
from itertools import pairwise
import math
import networkx as nx
from shapely.geometry import LineString
from shapely.ops import substring
from cad2gis.scene.models import fingerprint


def upstream_cores(units, *, splitter=32, direct_fraction=.1):
    if type(units) is not int or units<0 or type(splitter) is not int or splitter<1 or not 0<=direct_fraction<=1:
        raise ValueError('TRANSPORT_CORE_ASSUMPTIONS')
    direct=math.ceil(units*direct_fraction)
    return direct+math.ceil((units-direct)/splitter)


def assign_two_pms(loads, distances, *, capacity):
    """Exact indivisible-building distance assignment, with two equal budgets."""
    if not loads or type(capacity) is not int or capacity<1:
        raise ValueError('PM_ASSIGNMENT_INPUT')
    states={0:(0.,())};keys=sorted(loads)
    for key in keys:
        load=loads[key];ds=distances[key]
        if type(load) is not int or load<0 or len(ds)!=2 or any(not math.isfinite(d) or d<0 for d in ds):
            raise ValueError('PM_ASSIGNMENT_INPUT')
        nxt={}
        for used,(score,choices) in states.items():
            for j in (0,1):
                q=used+(load if j==0 else 0)
                if q>capacity:continue
                candidate=(score+ds[j],choices+(j,))
                if q not in nxt or candidate<nxt[q]:nxt[q]=candidate
        states=nxt
    total=sum(loads.values())
    opts=[(v,k) for k,v in states.items() if total-k<=capacity and 0<k<total]
    if not opts:raise ValueError('PM_ASSIGNMENT_INFEASIBLE')
    (score,choices),used=min(opts)
    return dict(assignment=dict(zip(keys,choices)),loads=[used,total-used],objective=score,
                basis='UNWEIGHTED_GRAPH_DISTANCE_PER_WHOLE_BUILDING_EXACT_DP',capacity=capacity)


def public_graph(catalog):
    from .full_graph_routing import admitted
    p=catalog.problem;g=nx.Graph();g.add_nodes_from(p['nodes'])
    for c in sorted(p['carriers'],key=lambda c:c['carrier_id']):
        if not admitted(c) or c.get('private_building_nodes'):continue
        a,b=c['from_node'],c['to_node'];w=c['length_m']
        if not g.has_edge(a,b) or (w,c['carrier_id'])<(g[a][b]['weight'],g[a][b]['key']):
            g.add_edge(a,b,weight=w,key=c['carrier_id'])
    return g


def transport_tree(g, root, pms):
    if len(pms)!=2 or len({root,*pms})!=3:raise ValueError('THREE_TRANSPORT_TERMINALS_REQUIRED')
    terminals=[root,*pms]
    data=[nx.single_source_dijkstra(g,n,weight='weight') for n in terminals]
    common=set.intersection(*(set(d) for d,_ in data))
    if not common:raise ValueError('TRANSPORT_DISCONNECTED')
    junction=min(common,key=lambda n:(sum(d[n] for d,_ in data),n))
    union=nx.Graph()
    for _,paths in data:
        for a,b in pairwise(paths[junction]):union.add_edge(a,b,**g[a][b])
    tree=nx.minimum_spanning_tree(union,weight='weight')
    while True:
        leaves=[n for n in tree if tree.degree(n)==1 and n not in terminals]
        if not leaves:break
        tree.remove_nodes_from(leaves)
    if not nx.is_tree(tree):raise ValueError('TRANSPORT_NOT_TREE')
    return tree


def attach_site(catalog, node, point):
    """Preserve SITE coordinates; explicitly split a public edge and add entry."""
    from .full_graph_routing import admitted
    from .construction_costs import _record
    p=catalog.problem
    if node in catalog.points:raise ValueError('SITE_NODE_EXISTS')
    options=[c for c in p['carriers'] if admitted(c) and not c.get('private_building_nodes')]
    c=min(options,key=lambda c:(catalog.geometries[c['carrier_id']].distance(point),c['carrier_id']))
    oldkey=c['carrier_id'];geom=catalog.geometries[oldkey]
    # Carrier endpoint orientation must match its geometry.
    if catalog.points[c['from_node']].distance(__import__('shapely').geometry.Point(geom.coords[0]))>1e-5:
        geom=LineString(list(geom.coords)[::-1])
    at=geom.project(point);foot=geom.interpolate(at)
    if at<1e-7:anchor=c['from_node']
    elif geom.length-at<1e-7:anchor=c['to_node']
    else:
        anchor='site-foot:'+node;catalog.points[anchor]=foot;p['nodes'].append(anchor)
        p['carriers'].remove(c);catalog.geometries.pop(oldkey)
        for i,(a,b,g) in enumerate([(c['from_node'],anchor,substring(geom,0,at)),(anchor,c['to_node'],substring(geom,at,geom.length))]):
            row=deepcopy(c);key=oldkey+':site-split:'+node+':'+str(i)
            row.update(carrier_id=key,construction_base_id=key,from_node=a,to_node=b,length_m=g.length)
            _reprice(row,p,_record);p['carriers'].append(row);catalog.geometries[key]=g
    catalog.points[node]=point;p['nodes'].append(node)
    p['arcs']=[a for a in p['arcs'] if a.get('kind')=='INDOOR_PASS_THROUGH']
    if foot.distance(point)<=1e-7:
        # Exact coincident source SITE uses existing physical node identity.
        catalog.points.pop(node);p['nodes'].remove(node)
        return dict(node=anchor,site_point=[point.x,point.y],connector_m=0.,parent_carrier=oldkey)
    key='site-connector:'+node;row=deepcopy(c);g=LineString([foot,point])
    row.update(carrier_id=key,construction_base_id=key,from_node=anchor,to_node=node,length_m=g.length)
    _reprice(row,p,_record);p['carriers'].append(row);catalog.geometries[key]=g
    p['nodes']=sorted(set(p['nodes']))
    # Parent edge references are obsolete. Optical arcs will be rebuilt.
    p['arcs']=[a for a in p['arcs'] if a.get('kind')=='INDOOR_PASS_THROUGH']
    return dict(node=node,site_point=[point.x,point.y],connector_m=g.length,parent_carrier=oldkey)


def _reprice(row,p,record):
    if 'construction_prices' in p:
        row['construction']=record(row,p['construction_prices'],row['construction_mode'])
        row['fixed_cost']=row['construction']['known_subtotal']+row['construction']['proxy_subtotal']+row.get('research_penalty',0.)
        row['route_weight_m']=row['fixed_cost']/p['construction_prices']['reference_per_m']
    else:
        row['fixed_cost']=row['length_m'];row['route_weight_m']=row['length_m']


def rehash(catalog):
    record=catalog.to_record();record.pop('catalog_digest')
    catalog.catalog_digest=fingerprint(record)


def sub_input(value, site, owned):
    out=deepcopy(value);out['known_sites']=[deepcopy(site)]
    out['premises']=[r for r in out['premises'] if r['id'] in owned]
    out['source_premise_ids']=[k for k in out['source_premise_ids'] if k in owned]
    out['excluded_premise_ids']=[];out['total_units']=sum(r['units'] for r in out['premises'])
    out.pop('input_digest');out['input_digest']=fingerprint(out)
    from .mode_inputs import validate_design_input
    validate_design_input(out)
    return out


def district_catalog(base, value, root, owned, rules):
    from .rooted_optical import install_rooted_backbone
    from .engineering_profiles import apply_engineering_rules
    c=deepcopy(base);p=c.problem;c.input_digest=value['input_digest'];p['root']=root
    c.demand_index={k:v for k,v in c.demand_index.items() if k in owned}
    c.unresolved={k:v for k,v in c.unresolved.items() if k in owned}
    c.indoor_plans={k:v for k,v in c.indoor_plans.items() if k in owned}
    p['facilities']={k:v for k,v in p['facilities'].items() if v['building'] in owned}
    p['demands']={k:v for k,v in p['demands'].items() if v['premise_id'] in owned} if any('premise_id' in v for v in p['demands'].values()) else {
        k:v for k,v in p['demands'].items() if v['building'] in owned}
    p['assignments']=[a for a in p['assignments'] if a['group'] in p['demands']]
    c.initial_assignments={k:v for k,v in c.initial_assignments.items() if k in p['demands']}
    p['indoor']['buildings']={k:v for k,v in p['indoor']['buildings'].items() if k in owned}
    p['arcs']=[a for a in p['arcs'] if a.get('kind')=='INDOOR_PASS_THROUGH' and a['from_node'] in p['facilities'] and a['to_node'] in p['facilities']]
    p.pop('engineering',None);p.pop('cable_port_profiles',None)
    apply_engineering_rules(p,rules)
    forbidden={'root',*[n for n in p['nodes'] if n.startswith('site:')],*[d['node'] for d in base.problem['demands'].values()]}
    allowed=set(base.problem['branches'])-forbidden
    install_rooted_backbone(p,c.points,max_branches=rules['max_branches'],allowed_sites=allowed,variant=0)
    # Retain the same source-generated finite candidate sites for full graph search.
    p['branches']=sorted(allowed)
    # FullGraphPaths creates exact optical routes on demand. The rooted tree is
    # metadata, not a requirement to preload every unused root/facility path.
    p['arcs']=[a for a in p['arcs'] if a.get('kind')=='INDOOR_PASS_THROUGH']
    if 'engineering' in rules:
        from .indoor_transit import add_indoor_transit
        add_indoor_transit(p,rules['engineering']['indoor_through'])
    rehash(c)
    return c
