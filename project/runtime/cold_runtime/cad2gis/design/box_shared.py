"""Bounded joint neighborhoods and provenance-preserving single-box candidates."""
from copy import deepcopy
from collections import defaultdict,Counter
from itertools import pairwise
import networkx as nx
from cad2gis.scene.models import fingerprint
from .echo.facility_optical import check_facility,validate_facility,facility_oracle


def restrict_catalog(p,seed,free):
    """Remove fixed-zero choices before building the MILP, preserving all physics.

    This is exactly the previous free-node neighborhood, not a new global bound.
    Active outside decisions are retained and fixed by solve_facility as before.
    """
    q=deepcopy(p);retained={p['root'],*seed['devices'],*seed['pbos'],*free}
    q['branches']=[b for b in p['branches'] if b in retained]
    q['facilities']={f:v for f,v in p['facilities'].items() if f in retained}
    q['arcs']=[a for a in p['arcs'] if {a['from_node'],a['to_node']}<=retained and
               (a['arc_id'] in seed['cables'] or {a['from_node'],a['to_node']}&free)]
    q['assignments']=[a for a in p['assignments'] if a['facility'] in q['facilities'] and
                      (a['facility'] in free or seed['assignments'][a['group']]==a['facility'])]
    return q


def single_box_catalog(p,seeds,*,box12_cost,box24_cost,max_service_m,indoor=None):
    """Checked floor-allocation atoms; legacy banks plus optional real boxes.

    Atom reserves partition the old box reserve exactly. New boxes additionally
    keep their 2/4-port minimum; sharing never erases the old minimum reserve.
    Outside installation, access rights and vertical cable remain hypotheses.
    """
    q=deepcopy(p);q['demands']={};atoms=defaultdict(list)
    reference=next(iter(seeds.values()))
    for d,old in sorted(p['demands'].items()):
        f=reference['assignments'][d];sp=reference['pbos'][f]
        layout=next(s for s in p['facilities'][f]['specs'] if s['spec_id']==sp)
        boxes=layout['box_layout'];remaining=old['reserve']
        entries=[(b,level,units) for b in boxes for level,units in sorted(b['allocations'].items()) if units>0]
        # Reserve attribution is deterministic accounting, not a surveyed floor fact.
        for i,(box,level,units) in enumerate(entries):
            reserve=remaining//(len(entries)-i);remaining-=reserve
            key='atom:'+fingerprint([d,box['box_id'],level])[:24]
            q['demands'][key]=dict(node=old['node'],units=units,reserve=reserve,building=d,level=level,source_box=box['box_id'])
            atoms[d].append(key)
        if sum(q['demands'][k]['units'] for k in atoms[d])!=old['units']:raise ValueError('BOX_SOURCE_DEMAND')
    q['assignments']=[]
    for f,v in q['facilities'].items():
        building=v['source_group'];v['required_groups']=atoms[building];v['kind']='LEGACY_BANK'
    for a in p['assignments']:
        q['assignments'].extend({**a,'group':k} for k in atoms[a['group']])
    rebound={}
    for name,s in seeds.items():
        rebound[name]=deepcopy(s);rebound[name]['assignments']={k:s['assignments'][d] for d,keys in atoms.items() for k in keys}
    g=nx.Graph()
    for c in q['carriers']:g.add_edge(c['from_node'],c['to_node'],key=c['carrier_id'],weight=c['length_m'])
    terminals={d['node'] for d in q['demands'].values()};locations=defaultdict(dict)
    for building,keys in atoms.items():
        node=p['demands'][building]['node'];h=g.subgraph((set(g)-terminals)|{node})
        dist,paths=nx.single_source_dijkstra(h,node,cutoff=max_service_m,weight='weight')
        near=sorted((n for n in dist if n not in terminals|{p['root']}),key=lambda n:(dist[n],n))[:4]
        for n in [node,*near]:
            route=list(reversed(paths[n]));locations[n][building]=dict(carriers=[g[a][b]['key'] for a,b in pairwise(route)],length_m=dist[n])
    # Slots permit individual splits without representing a multi-box bank as one box.
    for node,buildings in sorted(locations.items()):
        count=max(len(atoms[d]) for d in buildings) if node in terminals else min(4,sum(len(atoms[d]) for d in buildings))
        count=min(count,8)  # bounded research catalogue; legacy bank always remains
        for slot in range(count):
            f='single:'+fingerprint([node,slot])[:24]
            q['facilities'][f]=dict(node=node,kind='SINGLE_BOX',slot=slot,source_groups=sorted(buildings),
                placement='BUILDING_ENTRY_SINGLE_BOX' if node in terminals else 'UNCONFIRMED_SHARED_EXTERNAL_PBO',
                requires_chamber=node not in terminals,specs=[dict(spec_id='PBO12',capacity=12,reserve=2,cost=box12_cost,boxes=1),dict(spec_id='PBO24',capacity=24,reserve=4,cost=box24_cost,boxes=1)])
            for d,route in buildings.items():
                for k in atoms[d]:q['assignments'].append(dict(group=k,facility=f,**route))
    # Physical building nodes are sinks, never shortcuts through another building.
    directed=nx.DiGraph();directed.add_nodes_from(g)
    for a,b,v in g.edges(data=True):
        if a not in terminals:directed.add_edge(a,b,**v)
        if b not in terminals:directed.add_edge(b,a,**v)
    sources=[p['root'],*p['branches']];short={b:nx.single_source_dijkstra(directed,b,weight='weight') for b in sources}
    for f,row in q['facilities'].items():
        if row['kind']!='SINGLE_BOX':continue
        n=row['node'];near=sorted((b for b in p['branches'] if n in short[b][0]),key=lambda b:(short[b][0][n],b))[:6]
        for b in [p['root'],*near]:
            if n not in short[b][0]:continue
            route=short[b][1][n];cs=[g[a][v]['key'] for a,v in pairwise(route)]
            q['arcs'].append(dict(arc_id='box-arc:'+fingerprint([b,f,cs]),from_node=b,to_node=f,carriers=cs,length_m=short[b][0][n]))
    q['pending']=[x for x in q.get('pending',[]) if 'NO_CROSS_BUILDING' not in x and 'NOT_INDIVIDUAL' not in x]+[
        'SINGLE_BOX_FLOOR_GROUPING_RESEARCH_NOT_SURVEYED_VERTICAL_GEOMETRY',
        'CROSS_BUILDING_ACCESS_AND_OUTDOOR_PBO_INSTALLATION_PERMISSION_UNCONFIRMED',
        'OLD_MINIMUM_RESERVE_CONSERVED_PER_ATOM_PLUS_NEW_BOX_MINIMUM',
        'MAX_8_ENTRY_AND_4_SHARED_BOX_SLOTS_FINITE_CATALOG']
    if indoor is not None:
        from .indoor_facility import constrain_catalog
        q=constrain_catalog(q,{**indoor,'box12_cost':box12_cost,'box24_cost':box24_cost})
    validate_facility(q)
    for name,s in rebound.items():
        if check_facility(q,s)['status']!='PASS':raise ValueError('BOX_REBOUND:'+name)
    return q,rebound


def _rebuild_tree(p,seed,assignment):
    """Reconnect changed leaves and collapse empty/unary BPEs; oracle gates all."""
    fs=p['facilities'];ds=p['demands'];arcs={a['arc_id']:a for a in p['arcs']};by=defaultdict(list)
    for a in p['arcs']:by[a['from_node'],a['to_node']].append(a)
    groups=defaultdict(list)
    for d,f in assignment.items():groups[f].append(d)
    pbos={}
    for f,vals in groups.items():
        if fs[f].get('required_groups') and set(vals)!=set(fs[f]['required_groups']):return None
        units=sum(ds[d]['units'] for d in vals);reserve=sum(ds[d]['reserve'] for d in vals)
        specs=[s for s in fs[f]['specs'] if s['capacity']>=units+max(reserve,s.get('reserve',0))]
        if not specs:return None
        pbos[f]=min(specs,key=lambda s:(s['cost'],s['spec_id']))['spec_id']
    parent={a['to_node']:a['from_node'] for k,a in arcs.items() if k in seed['cables']}
    oldparent=dict(parent);active=set(seed['devices']);chosen={f:parent[f] for f in pbos if f in parent}
    degree=Counter(chosen.values());degree.update(parent[n] for n in active)
    carriers={c['carrier_id']:c for c in p['carriers']};used={c for k in seed['cables'] for c in arcs[k]['carriers']}
    def edge(a,b,load):
        choices=[]
        for arc in by[a,b]:
            for spec in p['cable_specs']:
                if spec['capacity']<load:continue
                score=arc['length_m']*spec['cost']+sum(carriers[k]['fixed_cost'] for k in arc['carriers'] if k not in used)
                choices.append((score,arc['arc_id'],spec['spec_id']))
        return min(choices) if choices else None
    for f in sorted(set(pbos)-set(chosen)):
        load=sum(ds[d]['units'] for d in groups[f]);candidates=[]
        preferred={oldparent.get(seed['assignments'][d],p['root']) for d in groups[f]}
        for b in {p['root'],*active}:
            limit=p['root_outlets'] if b==p['root'] else p['branch_outlets']
            if degree[b]>=limit:continue
            e=edge(b,f,load)
            if e:candidates.append((e[0],b not in preferred,b))
        if not candidates:return None
        b=min(candidates)[2];chosen[f]=b;degree[b]+=1
    parent={n:v for n,v in parent.items() if n in active};parent.update(chosen)
    # Every dead or unary branch is removed, not disguised as an optical splice.
    changed=True
    while changed:
        changed=False
        for n in sorted(active):
            children=[v for v,b in parent.items() if b==n]
            if len(children)>1:continue
            par=parent[n]
            if children:
                child=children[0]
                if not by[par,child]:return None
                parent[child]=par
            parent.pop(n);active.remove(n);changed=True;break
    loads={f:sum(ds[d]['units'] for d in vals) for f,vals in groups.items()};pending=set(parent);order=[];seen={p['root']}
    while pending:
        ready=sorted(n for n in pending if parent[n] in seen)
        if not ready:return None
        order+=ready;seen.update(ready);pending.difference_update(ready)
    for n in reversed(order):loads[parent[n]]=loads.get(parent[n],0)+loads[n]
    cables={};devices={}
    for n in active:
        specs=[s for s in p['branch_specs'] if s['capacity']>=loads[n]]
        if not specs:return None
        devices[n]=min(specs,key=lambda s:s['cost'])['spec_id']
    for n,b in parent.items():
        e=edge(b,n,loads[n])
        if not e:return None
        cables[e[1]]=e[2]
    return dict(devices=devices,pbos=pbos,assignments=dict(assignment),cables=cables)


def repack_boxes(p,seed,*,passes=2):
    """Whole-area single-building splits and neighboring-building shared packs."""
    oracle=facility_oracle(p);check=oracle(seed)
    if check['status']!='PASS':raise ValueError('BOX_SEED')
    best=deepcopy(seed);budget=check['budget'];ds=p['demands'];fs=p['facilities'];buildings=defaultdict(list);options=defaultdict(set)
    for d,v in ds.items():buildings[v['building']].append(d)
    for a in p['assignments']:
        if fs[a['facility']].get('kind')=='SINGLE_BOX':options[ds[a['group']]['building']].add(fs[a['facility']]['node'])
    slots=defaultdict(list)
    for f,v in fs.items():
        if v.get('kind')=='SINGLE_BOX':slots[v['node']].append(f)
    eligible={(a['group'],a['facility']) for a in p['assignments']};regions=set()
    for b in buildings:
        regions.add((b,))
        others=sorted(c for c in buildings if c!=b and options[b]&options[c])
        for c in others:regions.add(tuple(sorted([b,c])))
    history=[];evaluated=0
    for sweep in range(passes):
        before=budget['total_cost']
        for region in sorted(regions,key=lambda r:(len(r),r)):
            atoms=[d for b in region for d in buildings[b]]
            for node in sorted(set.intersection(*(options[b] for b in region))):
                # Fixed capacity bins are simple seeds; the subsequent MILP can
                # choose mixed sizes and individual atom assignments jointly.
                for capacity in [12,24]:
                    bins=[];reserve=2 if capacity==12 else 4
                    for d in sorted(atoms,key=lambda d:(-(ds[d]['units']+ds[d]['reserve']),d)):
                        feasible=[i for i,vals in enumerate(bins) if sum(ds[k]['units'] for k in [*vals,d])+max(reserve,sum(ds[k]['reserve'] for k in [*vals,d]))<=capacity]
                        if feasible:bins[feasible[0]].append(d)
                        else:bins.append([d])
                    available=sorted(f for f in slots[node] if f not in best['pbos'] or all(ds[d]['building'] in region for d,v in best['assignments'].items() if v==f))
                    if len(available)<len(bins):continue
                    assignment=dict(best['assignments']);valid=True
                    for f,vals in zip(available,bins):
                        for d in vals:
                            if (d,f) not in eligible:valid=False;break
                            assignment[d]=f
                    if not valid:continue
                    s=_rebuild_tree(p,best,assignment);evaluated+=1
                    if s is None:continue
                    c=oracle(s)
                    if c['status']=='PASS' and c['budget']['total_cost']<budget['total_cost']-1e-5:
                        history.append(dict(sweep=sweep,buildings=list(region),site=node,before=budget['total_cost'],after=c['budget']['total_cost']))
                        best=s;budget=c['budget']
        if budget['total_cost']>=before-1e-5:break
    return dict(solution=best,budget=budget,history=history,evaluated=evaluated,global_optimum_claimed=False)
