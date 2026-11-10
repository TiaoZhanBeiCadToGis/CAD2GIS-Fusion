"""Node proposed shared access without changing old physical route semantics."""
from copy import deepcopy
from itertools import pairwise
from collections import defaultdict,Counter
import math
import networkx as nx
from shapely.geometry import Point,LineString
from shapely.ops import unary_union,substring
from shapely.strtree import STRtree
from cad2gis.scene.models import fingerprint


def _lines(geometry):
    if geometry.is_empty:return []
    if geometry.geom_type=='LineString':return [geometry]
    if hasattr(geometry,'geoms'):return [v for g in geometry.geoms for v in _lines(g)]
    return []


def _hits(geometry):
    if geometry.is_empty:return []
    if geometry.geom_type=='Point':return [geometry]
    if geometry.geom_type=='LineString':return [Point(geometry.coords[0]),Point(geometry.coords[-1])]
    if hasattr(geometry,'geoms'):return [p for g in geometry.geoms for p in _hits(g)]
    return []


def integrate_routes(p,points,geometries,new_terminals,routes,*,civil_per_m,fast_nodes=False):
    if not math.isfinite(civil_per_m) or civil_per_m<0:raise ValueError('ACCESS_PRICE')
    q=deepcopy(p);pts=dict(points);pts.update(new_terminals);old={c['carrier_id']:c for c in p['carriers']}
    protected={d['node'] for d in p['demands'].values()}|set(new_terminals)
    for line in routes:
        for n in protected:
            point=pts[n]
            if line.distance(point)<1e-7 and min(Point(line.coords[0]).distance(point),Point(line.coords[-1]).distance(point))>1e-7:raise ValueError('ACCESS_TERMINAL_TRANSIT')
    old_union=unary_union(list(geometries.values()))
    novel=unary_union([line.difference(old_union) for line in routes]);new={}
    for line in _lines(novel):
        for a,b in pairwise(line.coords):
            piece=LineString([a,b])
            if piece.length<1e-6:continue
            k='access:'+fingerprint(sorted([list(a),list(b)]))[:24];new[k]=piece
    lines={**geometries,**new};cuts={k:{0.,line.length} for k,line in lines.items()}
    # Endpoints survive even when all of a proposal reuses an old carrier.
    # Otherwise difference(old_union) erases the new terminal's junction.
    endpoints=[Point(line.coords[i]) for line in routes for i in [0,-1]]+list(new_terminals.values())
    for k,line in geometries.items():
        for point in endpoints:
            if line.distance(point)<1e-7:cuts[k].add(line.project(point))
    # Boundary segmentation grows sharply when reviewed gaps split a roof.
    # The old all-pairs exact intersection is quadratic even for disjoint
    # segments. Query bounding boxes first, retaining insertion order and the
    # exact intersection/cut logic so geometry, identities and costs agree.
    indexed_lines=list(lines.items())
    spatial=STRtree([g for _,g in indexed_lines]) if fast_nodes and indexed_lines else None
    for k,line in new.items():
        neighbors=(indexed_lines[int(i)] for i in sorted(spatial.query(line))) if spatial is not None else lines.items()
        for j,other in neighbors:
            if j==k:continue
            for hit in _hits(line.intersection(other)):cuts[k].add(line.project(hit));cuts[j].add(other.project(hit))
    physical_nodes={n for c in old.values() for n in [c['from_node'],c['to_node']]}
    buckets=defaultdict(set)
    def bucket(point):return math.floor(point.x/1e-6),math.floor(point.y/1e-6)
    if fast_nodes:
        for n in physical_nodes|set(new_terminals):buckets[bucket(pts[n])].add(n)
    def node(point):
        if fast_nodes:
            x,y=bucket(point);near={n for dx in [-1,0,1] for dy in [-1,0,1] for n in buckets[x+dx,y+dy]}
            px,py=point.x,point.y
            matches=[n for n in near if math.hypot(pts[n].x-px,pts[n].y-py)<1e-6]
        else:matches=[n for n in physical_nodes|set(new_terminals) if pts[n].distance(point)<1e-6]
        if matches:return min(matches)
        n='access-junction:'+fingerprint([round(point.x,7),round(point.y,7)])[:24];pts[n]=point;physical_nodes.add(n)
        if fast_nodes:buckets[bucket(point)].add(n)
        return n
    records=[];gs={};expansion={};new_m=0.
    for k,line in lines.items():
        pieces=[];ordered=sorted(cuts[k])
        for i,(lo,hi) in enumerate(pairwise(ordered)):
            if hi-lo<1e-6:continue
            piece=substring(line,lo,hi);a=old[k]['from_node'] if k in old and lo<1e-6 else node(Point(piece.coords[0]));b=old[k]['to_node'] if k in old and line.length-hi<1e-6 else node(Point(piece.coords[-1]))
            key=k if len(ordered)==2 else k+':part:'+str(i)
            if k in old:row={**old[k],'carrier_id':key,'from_node':a,'to_node':b,'length_m':piece.length,'fixed_cost':old[k]['fixed_cost']*piece.length/line.length}
            else:
                row=dict(carrier_id=key,from_node=a,to_node=b,length_m=piece.length,fixed_cost=piece.length*civil_per_m,capacity=100000);new_m+=piece.length
            records.append(row);gs[key]=piece;pieces.append(key)
        expansion[k]=pieces
    for a in [*q['arcs'],*q['assignments']]:
        current=a['from_node'] if 'from_node' in a else q['facilities'][a['facility']]['node'];keys=[]
        for k in a['carriers']:
            c=old[k];forward=c['from_node']==current
            if not forward and c['to_node']!=current:raise ValueError('ACCESS_OLD_PATH')
            keys.extend(expansion[k] if forward else reversed(expansion[k]));current=c['to_node'] if forward else c['from_node']
        a['carriers']=keys
    q['nodes']=sorted(set(q['nodes'])|set(pts));q['carriers']=records
    graph=nx.Graph()
    for c in records:
        if not graph.has_edge(c['from_node'],c['to_node']) or c['length_m']<graph[c['from_node']][c['to_node']]['weight']:
            graph.add_edge(c['from_node'],c['to_node'],key=c['carrier_id'],weight=c['length_m'])
    q['branches']=sorted(set(q['branches'])|{n for n in graph if graph.degree(n)>=3 and n not in protected|{p['root']}})
    return q,pts,gs,dict(new_civil_m=new_m,new_carriers=sum(k.startswith('access:') for k in gs),new_branch_candidates=sorted(set(q['branches'])-set(p['branches'])),old_path_expansion=expansion,
        construction_grade=False,source='PUBLIC_OBSTACLE_VISIBILITY_NOT_MANUAL_CABLE')


def refresh_arcs(p,*,extra_parents=None):
    """Optical paths share physical carriers; a bend/fork alone creates no BPE."""
    if 'rooted_backbone' in p:
        from .rooted_optical import refresh_rooted_arcs
        return refresh_rooted_arcs(p)
    terminals={d['node'] for d in p['demands'].values()}
    def network(target=None):
        graph=nx.DiGraph();graph.add_nodes_from(p['nodes'])
        for c in p['carriers']:
            owners=c.get('private_building_nodes',[])
            if owners and target not in owners:continue
            a,b=c['from_node'],c['to_node'];weight=c.get('route_weight_m',c['length_m']);v=dict(key=c['carrier_id'],weight=weight)
            if a not in terminals and (not graph.has_edge(a,b) or weight<graph[a][b]['weight']):graph.add_edge(a,b,**v)
            if b not in terminals and (not graph.has_edge(b,a) or weight<graph[b][a]['weight']):graph.add_edge(b,a,**v)
        return graph
    carrier_lengths={c['carrier_id']:c['length_m'] for c in p['carriers']}
    graph=network();owned={n for c in p['carriers'] for n in c.get('private_building_nodes',[])}
    short={n:nx.single_source_dijkstra(graph,n,weight='weight') for n in [p['root'],*p['branches']]}
    private={n:(network(n),None) for n in owned}
    for n,(h,_) in list(private.items()):private[n]=(h,nx.single_source_dijkstra(h.reverse(),n,weight='weight'))
    signatures={(a['from_node'],a['to_node'],tuple(a['carriers'])) for a in p['arcs']};pairs=set()
    for b in p['branches']:
        pairs.add((p['root'],b,b))
        near=sorted((n for n in p['branches'] if n!=b and n in short[b][0]),key=lambda n:(short[b][0][n],n))[:10]
        pairs.update((b,n,n) for n in near)
    for f,v in p['facilities'].items():
        n=v['node'];distance=(lambda b:private[n][1][0].get(b,float('inf'))) if n in private else (lambda b:short[b][0].get(n,float('inf')))
        near=sorted((b for b in p['branches'] if math.isfinite(distance(b))),key=lambda b:(distance(b),b))[:10]
        extra=set((extra_parents or {}).get(f,[]))
        if not extra<=set(p['branches']):raise ValueError('ACCESS_EXTRA_PARENT')
        pairs.update((b,f,n) for b in [p['root'],*sorted(set(near)|extra)])
    for a,b,n in sorted(pairs):
        if n in private:
            h,(dist,paths)=private[n]
            if a not in dist:continue
            route=list(reversed(paths[a]));length=dist[a]
        else:
            if n not in short[a][0]:continue
            h=graph;route=short[a][1][n];length=short[a][0][n]
        keys=[h[x][y]['key'] for x,y in pairwise(route)];sig=(a,b,tuple(keys))
        if sig in signatures:continue
        signatures.add(sig);p['arcs'].append(dict(arc_id='access-arc:'+fingerprint(sig),from_node=a,to_node=b,carriers=keys,length_m=sum(carrier_lengths[k] for k in keys)))
    return p


def complete_seed(p,seed,new_buildings):
    """Add every missing bank with spare upstream capacity, never erase a demand."""
    from .echo.facility_optical import check_facility
    s=deepcopy(seed);arcs={a['arc_id']:a for a in p['arcs']};carriers={c['carrier_id']:c for c in p['carriers']}
    specs={v['spec_id']:v for v in p['branch_specs']};cable_specs={v['spec_id']:v for v in p['cable_specs']}
    for b in sorted(new_buildings):
        d=p['demands'][b];units=d['units']
        fs=[(f,v,sp) for f,v in p['facilities'].items() if v['source_group']==b and v['node']==d['node'] for sp in v['specs'] if sp['capacity']>=units+max(d['reserve'],sp.get('reserve',0))]
        if not fs:raise ValueError('ACCESS_NO_BOX_CAPACITY:'+b)
        f,v,sp=min(fs,key=lambda x:(x[2]['cost'],x[0],x[2]['spec_id']))
        parent={arcs[k]['to_node']:arcs[k]['from_node'] for k in s['cables']};incoming={arcs[k]['to_node']:k for k in s['cables']};degree=Counter(parent.values())
        loads=Counter()
        for group,ff in s['assignments'].items():
            current=ff;amount=p['demands'][group]['units'];seen=set()
            while current!=p['root']:
                if current in seen or current not in parent:raise ValueError('ACCESS_SEED_NOT_ROOTED')
                seen.add(current);loads[current]+=amount;current=parent[current]
        active={c for k in s['cables'] for c in arcs[k]['carriers']};choices=[]
        for a in p['arcs']:
            n=a['from_node']
            if a['to_node']!=f or n not in {p['root'],*s['devices']}:continue
            if degree[n]>=(p['root_outlets'] if n==p['root'] else p['branch_outlets']):continue
            current=n;feasible=True;upgrades={};upgrade_cost=0.
            while current!=p['root']:
                if loads[current]+units>specs[s['devices'][current]]['capacity']:feasible=False;break
                key=incoming[current];existing=cable_specs[s['cables'][key]]
                if existing['capacity']<loads[current]+units:
                    options=[v for v in p['cable_specs'] if v['capacity']>=loads[current]+units]
                    if not options:feasible=False;break
                    upgraded=min(options,key=lambda v:(v['cost'],v['spec_id']));upgrades[key]=upgraded['spec_id'];upgrade_cost+=arcs[key]['length_m']*(upgraded['cost']-existing['cost'])
                current=parent[current]
            if not feasible:continue
            for cable in p['cable_specs']:
                if cable['capacity']<units:continue
                cost=sp['cost']+a['length_m']*cable['cost']+sum(carriers[k]['fixed_cost'] for k in a['carriers'] if k not in active)+upgrade_cost
                choices.append((cost,a['arc_id'],cable['spec_id'],upgrades))
        if not choices:raise ValueError('ACCESS_NO_ROOTED_SPARE_CAPACITY:'+b)
        _,arc,cable,upgrades=min(choices,key=lambda v:v[:3]);s['pbos'][f]=sp['spec_id'];s['assignments'][b]=f;s['cables'][arc]=cable;s['cables'].update(upgrades)
    checked=check_facility(p,s)
    if checked['status']!='PASS':raise ValueError('ACCESS_FULL_SEED:'+str(checked))
    return s


def collapse_banks(p,seed):
    """Invert atomic bookkeeping only when every selected facility is a bank."""
    from .echo.facility_optical import check_facility
    if any(p['facilities'][f]['kind']!='LEGACY_BANK' for f in seed['pbos']):raise ValueError('ACCESS_BANK_BASELINE_REQUIRED')
    q=deepcopy(p);q.pop('indoor',None);q['demands']={};s=deepcopy(seed);s['assignments']={}
    for atom,f in seed['assignments'].items():
        row=p['demands'][atom];b=row['building']
        if b in s['assignments'] and s['assignments'][b]!=f:raise ValueError('ACCESS_SPLIT_BANK_SOURCE')
        s['assignments'][b]=f
        d=q['demands'].setdefault(b,dict(node=row['node'],units=0,reserve=0));d['units']+=row['units'];d['reserve']+=row['reserve']
    q['facilities']={f:v for f,v in q['facilities'].items() if v['kind']=='LEGACY_BANK'}
    for v in q['facilities'].values():v.pop('required_groups',None)
    q['arcs']=[a for a in q['arcs'] if a['to_node'] not in p['facilities'] or a['to_node'] in q['facilities']]
    options={}
    for a in p['assignments']:
        if a['facility'] not in q['facilities']:continue
        b=p['demands'][a['group']]['building'];options[b,a['facility']]={**a,'group':b}
    q['assignments']=list(options.values())
    before=check_facility(p,seed);after=check_facility(q,s)
    if before['status']!='PASS' or after!=before:raise ValueError('ACCESS_COLLAPSE_DRIFT')
    return q,s
