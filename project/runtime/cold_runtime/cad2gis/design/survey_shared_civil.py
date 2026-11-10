"""Survey-only g20 bridge; no completed manual design is read by this module."""
from collections import defaultdict
from itertools import pairwise
import math

import networkx as nx
from pyproj import Transformer
from shapely.geometry import LineString
from shapely.geometry import Point,shape,mapping
from shapely.ops import transform as transform_shape

from cad2gis.scene.models import EngineeringPackage,Geometry,fingerprint
from .echo.projection import _hidden
from .echo.network import metric_transform,line_length
from .echo.optical_models import OpticalProblem
from .echo.shared_optical import make_shared_seed
from .shared_civil_pairs import optimize_pair_paths
from .shared_civil_neighborhoods import refine_pair_neighborhoods
from .shared_branch_catalog import propose_shared_branches


def augment_shared_branches(projection,problem,package,*,max_lead_m):
    """Derived research routing catalogue; not an approved/reprojected ECHO scene."""
    forward=metric_transform(projection.source_crs,problem.rules.metric_crs)
    inverse=Transformer.from_crs(problem.rules.metric_crs,projection.source_crs,always_xy=True)
    points={n:transform_shape(forward.transform,shape(projection.points[n].to_record())) for n in projection.problem.nodes}
    edges={e.corridor_id:dict(source=e.from_node,target=e.to_node,
        geometry=transform_shape(forward.transform,shape(projection.routes[e.corridor_id].geometry.to_record()))) for e in projection.problem.corridors}
    buildings=[transform_shape(forward.transform,shape(c.geometry.to_record())) for c in package.context if c.role=='buildings' and c.geometry]
    room=min(16,256-len(projection.problem.nodes),128-len(problem.candidate_branches))
    if room<1:return projection,dict(nodes=0,edges=0,reason='FINITE_MODEL_NODE_LIMIT')
    proposals=propose_shared_branches(points,edges,set(problem.demands),buildings,max_lead_m=max_lead_m,max_hubs=room)
    record=projection.to_record();capacity=max(c.capacity for c in problem.carriers)
    for n,p in proposals['nodes'].items():
        geo=transform_shape(inverse.transform,p)
        record['points'][n]=dict(type='Point',coordinates=[float(geo.x),float(geo.y)]);record['problem']['nodes'].append(n)
    for key,e in proposals['edges'].items():
        geometry=dict(type='LineString')
        # Bind the exact inverse-projected endpoints so floating point noise
        # cannot create an apparent lead gap in a later geometry check.
        geometry['coordinates']=[record['points'][e['source']]['coordinates'],record['points'][e['target']]['coordinates']]
        record['routes'][key]=dict(geometry=geometry,source_feature_uuids=[],review_ref='RESEARCH_ASSUMPTION:shared-last-span',
            evidence_refs=['RESEARCH_ASSUMPTION:shared-last-span','PUBLIC_CONTEXT_ONLY_NOT_OBSERVED_INFRASTRUCTURE'],mode='NEW_BUILD',usage=e['usage'])
        record['problem']['corridors'].append(dict(corridor_id=key,from_node=e['source'],to_node=e['target'],fixed_cost=0.,
            specifications=[dict(spec_id='research-shared2048',capacity=capacity,cost=0.)],
            evidence_refs=['RESEARCH_ASSUMPTION:shared-last-span'],evidence_status='RESEARCH_ASSUMPTION'))
    digest=fingerprint([fingerprint(projection),max_lead_m,sorted(proposals['edges'])])
    record['network_digest']=digest;record['problem']['source_digest']=digest;record['flow_controls']=None
    from .echo.projection import EchoProjection
    revised=EchoProjection.model_validate(record)
    audit={k:v for k,v in proposals.items() if k not in {'nodes','edges'}}
    audit.update(nodes=len(proposals['nodes']),edges=len(proposals['edges']),node_ids=sorted(proposals['nodes']),edge_ids=sorted(proposals['edges']))
    return revised,audit


def survey_only(package):
    """Remove stored candidates/answer relations before rebuilding any projection."""
    record=package.to_record()
    facts=[o for o in record['objects'] if o['state']=='FACT' and o['object_type'] in {'SITE','IMB'}]
    if not any(o['object_type']=='SITE' for o in facts) or not any(o['object_type']=='IMB' for o in facts):
        raise ValueError('SURVEY_SITE_AND_IMB_REQUIRED')
    for o in facts:_hidden(o['properties'])
    ids={o['fw_uuid'] for o in facts}|{o['fw_uuid'] for o in record['context']}
    record['objects']=facts
    record['evidence']=[e for e in record['evidence'] if e['object_uuid'] in ids]
    for k in ['planning','topology','carriers','ports','fibres','splices','issues','reviews','receipt_uuids']:record[k]=[]
    return EngineeringPackage.model_validate(record)


def expand_survey_catalog(projection,old_problem,*,civil_per_m):
    """Reopen every g20 corridor and junction; retain every old logical path."""
    if not math.isfinite(civil_per_m) or civil_per_m<=0:raise ValueError('SURVEY_CIVIL_PRICE')
    transform=metric_transform(projection.source_crs,old_problem.rules.metric_crs)
    carriers=[];g=nx.Graph();g.add_nodes_from(projection.problem.nodes)
    for edge in projection.problem.corridors:
        route=projection.routes.get(edge.corridor_id)
        if route is None or (route.geometry.coordinates[0]!=projection.points[edge.from_node].coordinates or
            route.geometry.coordinates[-1]!=projection.points[edge.to_node].coordinates):raise ValueError('SURVEY_GEOMETRY_BINDING')
        if route.mode not in {'NEW_BUILD','CONNECTOR'}:raise ValueError('SURVEY_REUSE_REQUIRES_EXPLICIT_PRICE_ADAPTER')
        length=line_length(route.geometry,transform)
        if length<=0:raise ValueError('SURVEY_GEOMETRY_LENGTH')
        if g.has_edge(edge.from_node,edge.to_node):raise ValueError('SURVEY_PARALLEL_CORRIDOR_ADAPTER_REQUIRED')
        carriers.append(dict(carrier_id=edge.corridor_id,from_node=edge.from_node,to_node=edge.to_node,
            capacity=max(s.capacity for s in edge.specifications),length_m=length,fixed_cost=length*civil_per_m))
        g.add_edge(edge.from_node,edge.to_node,key=edge.corridor_id,length_m=length)
    demands=old_problem.demands;root=old_problem.root
    branches=sorted(set(old_problem.candidate_branches)|{n for n in g if g.degree(n)>=3 and n not in {root,*demands}})
    if len(branches)>128:raise ValueError('SURVEY_BRANCH_CATALOG_LIMIT')
    directed=nx.DiGraph();directed.add_nodes_from(g)
    for a,b,d in g.edges(data=True):
        if a not in demands:directed.add_edge(a,b,**d)
        if b not in demands:directed.add_edge(b,a,**d)
    shortest={n:nx.single_source_dijkstra(directed,n,weight='length_m') for n in [root,*branches]}
    pairs={(root,n) for n in [*branches,*demands]}
    for b in branches:
        near=sorted((n for n in branches if n!=b and n in shortest[b][0]),key=lambda n:(shortest[b][0][n],n))[:old_problem.rules.neighbors]
        pairs.update((b,n) for n in near)
    for d in demands:
        near=sorted((b for b in branches if d in shortest[b][0]),key=lambda b:(shortest[b][0][d],b))[:old_problem.rules.neighbors]
        pairs.update((b,d) for b in near)
    arcs={a.arc_id:a.to_record() for a in old_problem.arcs}
    semantics={(a.from_node,a.to_node,tuple(a.carriers)) for a in old_problem.arcs}
    for a,b in sorted(pairs):
        if b not in shortest[a][0]:continue
        path=shortest[a][1][b];keys=[g[x][y]['key'] for x,y in pairwise(path)]
        if (a,b,tuple(keys)) in semantics:continue
        if len(arcs)>=2048:break
        key='shared-optical:'+fingerprint([a,b,keys]);arcs[key]=dict(arc_id=key,from_node=a,to_node=b,carriers=keys,length_m=float(shortest[a][0][b]))
    record=old_problem.to_record();record.update(source_digest=fingerprint([fingerprint(projection),old_problem.source_digest,'ALL_G20_CORRIDORS']),
        nodes=projection.problem.nodes,carriers=carriers,candidate_branches=branches,arcs=[arcs[k] for k in sorted(arcs)])
    return OpticalProblem.model_validate(record)


def rebind_decisions(problem,devices,cables,*,chamber_each):
    return make_shared_seed(problem,devices,cables,chamber_each=chamber_each)


def complete_cable_geometry(projection,problem,arc_id):
    """Reconstruct the actual bent route, never a straight endpoint diagram."""
    arc=next(a for a in problem.arcs if a.arc_id==arc_id)
    carriers={c.carrier_id:c for c in problem.carriers};current=arc.from_node;coords=[]
    for key in arc.carriers:
        c=carriers[key];route=projection.routes[key].geometry
        if (route.coordinates[0]!=projection.points[c.from_node].coordinates or
            route.coordinates[-1]!=projection.points[c.to_node].coordinates):raise ValueError('SURVEY_GEOMETRY_BINDING')
        points=[tuple(xy) for xy in route.coordinates]
        if current==c.from_node:current=c.to_node
        elif current==c.to_node:points.reverse();current=c.from_node
        else:raise ValueError('SURVEY_GEOMETRY_DISCONTINUOUS')
        if coords and coords[-1]!=points[0]:raise ValueError('SURVEY_GEOMETRY_DISCONTINUOUS')
        coords.extend(points if not coords else points[1:])
    transform=metric_transform(projection.source_crs,problem.rules.metric_crs)
    geom=LineString([transform.transform(x,y) for x,y in coords])
    if current!=arc.to_node or not math.isclose(geom.length,arc.length_m,abs_tol=1e-5,rel_tol=1e-8):
        raise ValueError('SURVEY_GEOMETRY_LENGTH')
    return geom


def shared_pair_feedback(problem,seed,*,chamber_each,time_limit=30.):
    """Latest multi-pair civil search supplies paths; optical oracle gates reuse.

    The pair engine does not prove capacity. Its proposal must pass the optical
    checker (including summed shared-carrier loads) before becoming an incumbent.
    """
    base=rebind_decisions(problem,seed['solution']['devices'],seed['solution']['cables'],chamber_each=chamber_each)
    carriers={c.carrier_id:c for c in problem.carriers};arcs={a.arc_id:a for a in problem.arcs}
    rates={s.spec_id:s.cost for s in problem.rules.cable_specs};g=nx.Graph(crs=problem.rules.metric_crs)
    for c in problem.carriers:
        for n in [c.from_node,c.to_node]:g.add_node(n,xy=(0.,0.),chamber_exempt=n==problem.root,terminal_only=n in problem.demands,
            requires_chamber=n in base['solution']['devices'])
        if g.has_edge(c.from_node,c.to_node):raise ValueError('SURVEY_PARALLEL_CORRIDOR_ADAPTER_REQUIRED')
        g.add_edge(c.from_node,c.to_node,key=c.carrier_id,length_m=c.length_m,civil_rate_override=c.fixed_cost/c.length_m)
    # Spatial grouping is only a bounded search order, never an engineering site.
    for i,n in enumerate(sorted(g)):g.nodes[n]['xy']=(float(i),0.)
    contracts={};paths={}
    for key,spec in base['solution']['cables'].items():
        arc=arcs[key];path=[arc.from_node]
        for cid in arc.carriers:
            c=carriers[cid];path.append(c.to_node if c.from_node==path[-1] else c.from_node)
        contracts[key]=dict(source=arc.from_node,target=arc.to_node,cable_per_m=rates[spec]);paths[key]=path
    typical=next(iter(carriers.values()));civil=typical.fixed_cost/typical.length_m
    result=optimize_pair_paths(g,contracts,paths,civil_per_m=civil,chamber_each=chamber_each,time_limit=max(.01,time_limit*.5))
    refined=refine_pair_neighborhoods(g,contracts,result['paths'],civil_per_m=civil,chamber_each=chamber_each,
        time_limit=max(.01,time_limit*.5),group_size=8,max_groups=32)
    proposal=dict(base['solution']['cables']);record=problem.to_record();by_id={a['arc_id']:a for a in record['arcs']}
    changed=0
    for key,path in refined['paths'].items():
        keys=[g[a][b]['key'] for a,b in pairwise(path)]
        if keys==arcs[key].carriers:continue
        new='shared-optical:'+fingerprint([path[0],path[-1],keys])
        if new not in by_id and len(by_id)>=2048:continue
        by_id[new]=dict(arc_id=new,from_node=path[0],to_node=path[-1],carriers=keys,
            length_m=sum(g[a][b]['length_m'] for a,b in pairwise(path)))
        proposal[new]=proposal.pop(key);changed+=1
    record['arcs']=[by_id[k] for k in sorted(by_id)]
    audit=dict(named_pair_contracts=len(contracts),changed_proposals=changed,
        pair_status=result['status'],pair_gap=result['solver_gap'],neighborhoods=refined['neighborhoods'],
        independent_optical_check='PASS',accepted=False)
    try:
        revised=OpticalProblem.model_validate(record)
        incumbent=rebind_decisions(revised,base['solution']['devices'],base['solution']['cables'],chamber_each=chamber_each)
        candidate=rebind_decisions(revised,base['solution']['devices'],proposal,chamber_each=chamber_each)
    except ValueError as exc:
        audit.update(proposal_rejection=str(exc));return problem,base,audit
    if candidate['budget']['total_cost']<incumbent['budget']['total_cost']-1e-6:
        incumbent=candidate;audit['accepted']=True
    return revised,incumbent,audit
