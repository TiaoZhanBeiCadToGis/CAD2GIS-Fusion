"""Finite joint PBO assignment, optical BPE/tree and shared civil design.

PBO facilities may denote checked building banks of several real boxes. The
adapter must retain the bank layout, reserves and service-group provenance.
This model neither infers splices at road forks nor certifies constructability.
"""
import math
import time
from collections import Counter,defaultdict,deque
import numpy as np
from copy import deepcopy
import networkx as nx

from .solver import _Model
from .mip_backend import solve_mip
from ..engineering_profiles import (validate_engineering_profiles,branch_outlet_limit,
    branch_minimum_outlets,root_outlet_limit)
from ..indoor_transit import validate_transit_catalog,feeder_capacity,through_outlet_limit


def validate_facility(p):
    nodes=set(p['nodes']);root=p['root'];branches=set(p['branches']);fs=p['facilities'];ds=p['demands']
    if (root not in nodes or root in branches or not branches<=nodes or not ds or set(fs)&(branches|{root})
        or len(nodes)!=len(p['nodes']) or len(branches)!=len(p['branches'])):raise ValueError('FACILITY_IDENTITIES')
    for specs in [p['branch_specs'],p['cable_specs'],*[f['specs'] for f in fs.values()]]:
        if not specs or len({s['spec_id'] for s in specs})!=len(specs):raise ValueError('FACILITY_SPEC_IDENTITY')
        for s in specs:
            if type(s['capacity']) is not int or s['capacity']<=0 or not math.isfinite(s['cost']) or s['cost']<0:raise ValueError('FACILITY_SPEC')
            if not 0<=s.get('reserve',0)<s['capacity']:raise ValueError('FACILITY_RESERVE')
    if any(d['node'] not in nodes or type(d['units']) is not int or d['units']<=0 or type(d['reserve']) is not int or d['reserve']<0 for d in ds.values()):raise ValueError('FACILITY_DEMAND')
    if any(f['node'] not in nodes for f in fs.values()):raise ValueError('FACILITY_LOCATION')
    for f in fs.values():
        required=f.get('required_groups',[])
        if len(set(required))!=len(required) or not set(required)<=set(ds):raise ValueError('FACILITY_LEGACY_GROUP')
    if not 1<=p['root_outlets']<=128 or not 2<=p['branch_outlets']<=128:raise ValueError('FACILITY_OUTLETS')
    validate_engineering_profiles(p)
    validate_transit_catalog(p)
    from ..construction_costs import validate_construction_catalog
    validate_construction_catalog(p)
    if any(not math.isfinite(p[k]) or p[k]<0 for k in ['drop_per_unit_m','chamber_each']):raise ValueError('FACILITY_PRICE')
    cs={c['carrier_id']:c for c in p['carriers']}
    if len(cs)!=len(p['carriers']):raise ValueError('FACILITY_CARRIER_IDENTITY')
    for c in cs.values():
        if (not {c['from_node'],c['to_node']}<=nodes or c['from_node']==c['to_node'] or c['capacity']<=0
            or not math.isfinite(c['length_m']) or c['length_m']<=0 or not math.isfinite(c['fixed_cost']) or c['fixed_cost']<0):raise ValueError('FACILITY_CARRIER')
    def path(a,b,keys,length):
        current=a;seen={a};total=0.
        terminals={d['node'] for d in ds.values()}
        for k in keys:
            c=cs.get(k)
            if c is None or current not in {c['from_node'],c['to_node']}:raise ValueError('FACILITY_PATH')
            if c.get('private_building_nodes') and b not in c['private_building_nodes']:raise ValueError('FACILITY_PRIVATE_BUILDING_ACCESS')
            current=c['to_node'] if current==c['from_node'] else c['from_node'];total+=c['length_m']
            if current in seen:raise ValueError('FACILITY_PATH_CYCLE')
            if current in terminals and current!=b:raise ValueError('FACILITY_TERMINAL_TRANSIT')
            seen.add(current)
        if current!=b or not math.isclose(total,length,abs_tol=1e-6,rel_tol=1e-9):raise ValueError('FACILITY_PATH_ENDPOINT_OR_LENGTH')
    if len({a['arc_id'] for a in p['arcs']})!=len(p['arcs']):raise ValueError('FACILITY_ARC_IDENTITY')
    for a in p['arcs']:
        if a['from_node'] not in branches|{root}|set(fs) or a['to_node'] not in branches|set(fs) or a['from_node']==a['to_node']:raise ValueError('FACILITY_ARC_ENDPOINT')
        path(fs[a['from_node']]['node'] if a['from_node'] in fs else a['from_node'],fs[a['to_node']]['node'] if a['to_node'] in fs else a['to_node'],a['carriers'],a['length_m'])
    if len({(a['group'],a['facility']) for a in p['assignments']})!=len(p['assignments']):raise ValueError('FACILITY_ASSIGNMENT_IDENTITY')
    for a in p['assignments']:
        if a['group'] not in ds or a['facility'] not in fs:raise ValueError('FACILITY_ASSIGNMENT')
        path(fs[a['facility']]['node'],ds[a['group']]['node'],a['carriers'],a['length_m'])
    from ..rooted_optical import validate_rooted_catalog
    validate_rooted_catalog(p)
    if 'indoor' in p:
        from ..indoor_facility import validate_indoor_catalog
        validate_indoor_catalog(p)
    return p


def check_facility(p,s):
    """Independent rooted topology, capacity, reserve and quantity reconstruction."""
    try:validate_facility(p)
    except (KeyError,ValueError,TypeError,StopIteration) as e:return dict(status='FAIL',conflicts=[str(e)])
    return _check_facility_decisions(p,s)


def facility_oracle(p):
    """Own an immutable validated catalogue for repeated complete decision checks.

    Copying isolates validation from caller mutations. Every solution still goes
    through the same rooted topology, allocation, load and quantity oracle.
    """
    checked=deepcopy(p);validate_facility(checked)
    return lambda s:_check_facility_decisions(checked,s)


def _check_facility_decisions(p,s):
    try:
        ds=p['demands'];fs=p['facilities'];root=p['root'];devices=s['devices'];pbos=s['pbos'];assign=s['assignments'];cables=s['cables']
        bs={x['spec_id']:x for x in p['branch_specs']};specs={x['spec_id']:x for x in p['cable_specs']};arcs={a['arc_id']:a for a in p['arcs']}
        options={(a['group'],a['facility']):a for a in p['assignments']};byfacility=defaultdict(list)
        if set(assign)!=set(ds) or not set(devices)<=set(p['branches']) or not set(pbos)<=set(fs):raise ValueError('DECISIONS')
        for d,f in assign.items():
            if (d,f) not in options or f not in pbos:raise ValueError('ASSIGNMENT')
            byfacility[f].append(d)
        if set(byfacility)!=set(pbos):raise ValueError('IDLE_PBO')
        pbo_cost=0.
        for f,k in pbos.items():
            if fs[f].get('required_groups') and set(byfacility[f])!=set(fs[f]['required_groups']):raise ValueError('LEGACY_BANK_ALLOCATION')
            spec=next(x for x in fs[f]['specs'] if x['spec_id']==k)
            units=sum(ds[d]['units'] for d in byfacility[f]);reserve=sum(ds[d]['reserve'] for d in byfacility[f])
            if units+max(reserve,spec.get('reserve',0))>spec['capacity']:raise ValueError('PBO_CAPACITY_RESERVE')
            pbo_cost+=spec['cost']
        incoming=defaultdict(list);outgoing=defaultdict(list)
        for k,sp in cables.items():
            if sp not in specs:raise ValueError('CABLE_SPEC')
            a=arcs[k];incoming[a['to_node']].append(k);outgoing[a['from_node']].append(k)
        if not p.get('root_cable_profile',{}).get('min_downstream',1)<=len(outgoing[root])<=root_outlet_limit(p):raise ValueError('ROOT_OUTLETS')
        for n in p['branches']:
            if n in devices:
                if devices[n] not in bs or len(incoming[n])!=1:raise ValueError('BPE_DEGREE')
                spec=bs[devices[n]]
                if not branch_minimum_outlets(spec)<=len(outgoing[n])<=branch_outlet_limit(p,spec):raise ValueError('BPE_DEGREE')
            elif incoming[n] or outgoing[n]:raise ValueError('BPE_REQUIRED')
        for f in fs:
            if len(incoming[f])!=int(f in pbos):raise ValueError('PBO_COVERAGE')
            maximum=through_outlet_limit(p,fs[f])
            if len(outgoing[f])>maximum or (outgoing[f] and f not in pbos):raise ValueError('PBO_THROUGH_OUTLETS')
        seen={root};q=deque([root]);order=[]
        while q:
            n=q.popleft();order.append(n)
            for k in outgoing[n]:
                v=arcs[k]['to_node']
                if v in seen:raise ValueError('CYCLE')
                seen.add(v);q.append(v)
        if seen!={root,*devices,*pbos}:raise ValueError('NOT_ROOTED')
        totals={f:sum(ds[d]['units'] for d in vals) for f,vals in byfacility.items()};loads={};usage=Counter();selected=set();degree=Counter()
        for n in reversed(order):
            load=totals.get(n,0)
            if n in devices and load>bs[devices[n]]['capacity']:raise ValueError('BPE_CAPACITY')
            if n in pbos and load>feeder_capacity(fs[n]):raise ValueError('PBO_THROUGH_CAPACITY')
            for k in incoming[n]:
                if not 0<load<=specs[cables[k]]['capacity']:raise ValueError('CABLE_CAPACITY')
                loads[k]=load;a=arcs[k];totals[a['from_node']]=totals.get(a['from_node'],0)+load
                for c in a['carriers']:usage[c]+=load;selected.add(c)
        drop_m=0.;drop_cost=0.
        for d,f in assign.items():
            a=options[d,f];units=ds[d]['units'];drop_m+=a['length_m']*units
            drop_cost+=a['length_m']*units*p['drop_per_unit_m']
            for c in a['carriers']:usage[c]+=units;selected.add(c)
        carriers={c['carrier_id']:c for c in p['carriers']}
        construction_bases=[carriers[c]['construction_base_id'] for c in selected if 'construction_base_id' in carriers[c]]
        if len(construction_bases)!=len(set(construction_bases)):raise ValueError('CONSTRUCTION_ALTERNATIVES_EXCLUSIVE')
        for c in selected:
            e=carriers[c]
            if usage[c]>e['capacity']:raise ValueError('CARRIER_CAPACITY')
            degree.update([e['from_node'],e['to_node']])
        pits=({n for n,v in degree.items() if v>=3}|set(devices)|{fs[f]['node'] for f in pbos if fs[f]['requires_chamber']})-{root}
        civil=sum(carriers[c]['fixed_cost'] for c in selected);cable=sum(arcs[a]['length_m']*specs[k]['cost']+p.get('cable_install_cost',0.) for a,k in cables.items())
        bpe=sum(bs[k]['cost'] for k in devices.values());pit=len(pits)*p['chamber_each']
        budget=dict(total_cost=civil+cable+bpe+pbo_cost+pit+drop_cost,civil_cost=civil,cable_cost=cable,bpe_cost=bpe,pbo_cost=pbo_cost,
            chamber_cost=pit,drop_cost=drop_cost,civil_m=sum(carriers[c]['length_m'] for c in selected),
            cable_m=sum(arcs[a]['length_m'] for a in cables),drop_cable_m=drop_m,selected_carriers=sorted(selected),chambers=sorted(pits),
            cable_loads=loads,carrier_loads=dict(usage))
        return dict(status='PASS',budget=budget)
    except (KeyError,ValueError,TypeError,StopIteration) as e:return dict(status='FAIL',conflicts=[str(e)])


def required_bridge_keys(physical,root,required,multiplicity):
    """Find unavoidable carriers with one rooted traversal, not E graph copies.

    Each bridge is also a spanning-tree edge. Its far-side demand count is the
    subtree sum, even if other non-bridge edges form cycles. Keep original bridge
    order and the disconnected-input behavior of the former edge-removal check.
    Parallel physical carriers never become individually mandatory.
    """
    bridges=[(a,b) for a,b in nx.bridges(physical) if multiplicity[frozenset((a,b))]==1]
    if not bridges:return []
    if root not in physical:raise nx.NodeNotFound(root)
    parents={root:None};order=[root]
    for a,b in nx.dfs_edges(physical,root):parents[b]=a;order.append(b)
    if required-set(parents):return [physical[a][b]['key'] for a,b in bridges]
    loads={n:int(n in required) for n in order};needed=set();pairs={frozenset((a,b)) for a,b in bridges}
    for n in reversed(order[1:]):
        parent=parents[n];edge=frozenset((parent,n))
        if loads[n] and edge in pairs:needed.add(edge)
        loads[parent]+=loads[n]
    return [physical[a][b]['key'] for a,b in bridges if frozenset((a,b)) in needed]


def build_facility_model(p,*,seed=None):
    validate_facility(p);m=_Model();ds=p['demands'];fs=p['facilities'];branches=p['branches'];root=p['root'];total=sum(d['units'] for d in ds.values())
    terminals=set(fs);nodes=[root,*branches,*fs];n=len(nodes);rank={v:m.var(('rank',v),upper=n-1,integer=False) for v in nodes};m.row({rank[root]:1},0,0)
    incoming=defaultdict(dict);outgoing=defaultdict(dict);balance={v:{} for v in nodes};usage=defaultdict(dict);users=defaultdict(list);host=defaultdict(list)
    groups=defaultdict(list);assigned=defaultdict(list);assignment_group={};pbo={};device={};flow={};arcvars={}
    for f in fs:
        variables={s['spec_id']:m.var(('pbo',f,s['spec_id']),s['cost']) for s in fs[f]['specs']};pbo[f]=variables
        m.row({i:1 for i in variables.values()},high=1)
        if fs[f]['requires_chamber']:host[fs[f]['node']].extend(variables.values())
    for j,a in enumerate(p['assignments']):
        d=ds[a['group']];i=m.var(('assign',a['group'],a['facility']),a['length_m']*d['units']*p['drop_per_unit_m'])
        assignment_group[i]=a['group']
        groups[a['group']].append(i);assigned[a['facility']].append((i,d));balance[a['facility']][i]=d['units']
        for c in a['carriers']:usage[c][i]=d['units'];users[c].append(i)
    for d in ds:m.row({i:1 for i in groups[d]},1,1)
    for f,variables in pbo.items():
        active={i:1 for i in variables.values()}
        for i,d in assigned[f]:
            group=assignment_group[i]
            if group in fs[f].get('required_groups',[]):m.row({i:1,**{v:-1 for v in variables.values()}},0,0)
        for i,d in assigned[f]:m.row({i:1,**{v:-1 for v in variables.values()}},high=0)
        m.row({**active,**{i:-1 for i,d in assigned[f]}},high=0)
        m.row({**{i:d['units'] for i,d in assigned[f]},**{variables[s['spec_id']]:-(s['capacity']-s.get('reserve',0)) for s in fs[f]['specs']}},high=0)
        m.row({**{i:d['units']+d['reserve'] for i,d in assigned[f]},**{variables[s['spec_id']]:-s['capacity'] for s in fs[f]['specs']}},high=0)
    for v in branches:
        device[v]={s['spec_id']:m.var(('bpe',v,s['spec_id']),s['cost']) for s in p['branch_specs']};m.row({i:1 for i in device[v].values()},high=1);host[v].extend(device[v].values())
    for a in p['arcs']:
        # Each cable terminates at one PBO bank or a bounded-capacity BPE.
        upper=min(total,feeder_capacity(fs[a['to_node']]) if a['to_node'] in fs else max(s['capacity'] for s in p['branch_specs']))
        available=[s for s in p['cable_specs'] if s['capacity']<=upper]
        bigger=[s for s in p['cable_specs'] if s['capacity']>upper]
        if bigger:available.append(min(bigger,key=lambda s:(s['cost'],s['capacity'])))
        if a['to_node'] in fs and 'through' not in fs[a['to_node']] and len(assigned[a['to_node']])==1:
            demand=assigned[a['to_node']][0][1]['units']
            feasible=[s for s in p['cable_specs'] if s['capacity']>=demand]
            # Keep one impossible-to-activate option if catalogue capacity is
            # insufficient, so the normal infeasibility constraints still apply.
            available=[min(feasible,key=lambda s:(s['cost'],s['capacity']))] if feasible else [max(p['cable_specs'],key=lambda s:s['capacity'])]
        if seed and a['arc_id'] in seed['cables']:
            used=seed['cables'][a['arc_id']]
            if used not in {s['spec_id'] for s in available}:available.append(next(s for s in p['cable_specs'] if s['spec_id']==used))
        variables={s['spec_id']:m.var(('cable',a['arc_id'],s['spec_id']),a['length_m']*s['cost']+p.get('cable_install_cost',0.)) for s in available}
        arcvars[a['arc_id']]=variables;m.row({i:1 for i in variables.values()},high=1)
        f=m.var(('flow',a['arc_id']),upper=upper,integer=False);flow[a['arc_id']]=f
        m.row({f:1,**{variables[s['spec_id']]:-s['capacity'] for s in available}},high=0)
        m.row({f:-1,**{i:1 for i in variables.values()}},high=0)
        incoming[a['to_node']].update({i:1 for i in variables.values()});outgoing[a['from_node']].update({i:1 for i in variables.values()})
        balance[a['from_node']][f]=1;balance[a['to_node']][f]=-1
        m.row({rank[a['to_node']]:1,rank[a['from_node']]:-1,**{i:-n for i in variables.values()}},low=1-n)
        for c in a['carriers']:usage[c][f]=1;users[c].append(tuple(variables.values()))
    m.row(outgoing[root],p.get('root_cable_profile',{}).get('min_downstream',1),root_outlet_limit(p))
    for v,variables in device.items():
        m.row({**incoming[v],**{i:-1 for i in variables.values()}},0,0)
        m.row({**outgoing[v],**{variables[s['spec_id']]:-branch_minimum_outlets(s) for s in p['branch_specs']}},low=0)
        m.row({**outgoing[v],**{variables[s['spec_id']]:-branch_outlet_limit(p,s) for s in p['branch_specs']}},high=0)
        inflow={flow[a['arc_id']]:1 for a in p['arcs'] if a['to_node']==v}
        m.row({**inflow,**{variables[s['spec_id']]:-s['capacity'] for s in p['branch_specs']}},high=0)
    for f,variables in pbo.items():
        m.row({**incoming[f],**{i:-1 for i in variables.values()}},0,0)
        limit=through_outlet_limit(p,fs[f])
        m.row({**outgoing[f],**{i:-limit for i in variables.values()}},high=0)
    for v in nodes:m.row(balance[v],total if v==root else 0,total if v==root else 0)
    incident=defaultdict(list);physical=nx.Graph();carrier_vars={};multiplicity=Counter()
    for c in p['carriers']:
        k=c['carrier_id'];z=m.var(('carrier',k),c['fixed_cost']);incident[c['from_node']].append(z);incident[c['to_node']].append(z)
        carrier_vars[k]=z;physical.add_edge(c['from_node'],c['to_node'],key=k)
        multiplicity[frozenset([c['from_node'],c['to_node']])]+=1
        m.row(usage[k],high=c['capacity'])
        flat=set()
        for user in users[k]:
            group=user if isinstance(user,tuple) else (user,)
            m.row({**{i:1 for i in group},z:-1},high=0);flat.update(group)
        m.row({z:1,**{i:-1 for i in flat}},high=0)
    construction_groups=defaultdict(list)
    for c in p['carriers']:
        if 'construction_base_id' in c:construction_groups[c['construction_base_id']].append(carrier_vars[c['carrier_id']])
    for variables in construction_groups.values():
        if len(variables)>1:m.row({i:1 for i in variables},high=1)
    required={d['node'] for d in ds.values()}-{root}
    # Every building must be physically connected even when its PBO is moved.
    # Prevent fractional alternative facilities from paying only part of the
    # same unavoidable lead/bridge in the LP relaxation.
    for node in required:m.row({i:1 for i in incident[node]},low=1)
    for key in required_bridge_keys(physical,root,required,multiplicity):
        m.row({carrier_vars[key]:1},1,1)
    for v,variables in incident.items():
        if v==root or (len(variables)<3 and not host[v]):continue
        z=m.var(('pit',v),p['chamber_each'])
        m.row({**{i:1 for i in variables},z:-max(1,len(variables)-2)},high=2)
        for i in host[v]:m.row({i:1,z:-1},high=0)
        # Pit may only exist for a host or degree >=3; multiple PBOs can share it.
        m.row({**{i:1 for i in variables},z:-3,**{i:3 for i in host[v]}},low=0)
    return m


def facility_start(p,m,s):
    check=check_facility(p,s)
    if check['status']!='PASS':raise ValueError('FACILITY_SEED:'+str(check))
    b=check['budget'];arcs={a['arc_id']:a for a in p['arcs']};depth={p['root']:0};pending=set(s['cables'])
    while pending:
        ready=[a for a in pending if arcs[a]['from_node'] in depth]
        if not ready:raise ValueError('FACILITY_START_ROOT')
        for a in ready:depth[arcs[a]['to_node']]=depth[arcs[a]['from_node']]+1;pending.remove(a)
    values=np.zeros(len(m.costs))
    for k,i in m.keys.items():
        if k[0]=='rank':values[i]=depth.get(k[1],0)
        elif k[0]=='flow':values[i]=b['cable_loads'].get(k[1],0)
        elif k[0]=='bpe':values[i]=s['devices'].get(k[1])==k[2]
        elif k[0]=='pbo':values[i]=s['pbos'].get(k[1])==k[2]
        elif k[0]=='cable':values[i]=s['cables'].get(k[1])==k[2]
        elif k[0]=='assign':values[i]=s['assignments'].get(k[1])==k[2]
        elif k[0]=='carrier':values[i]=k[1] in b['selected_carriers']
        elif k[0]=='pit':values[i]=k[1] in b['chambers']
    return values


def add_connectivity_cuts(p,m,*,rounds=3,seconds=2.):
    """Separate valid physical root-to-building cuts from fractional solutions."""
    started=time.monotonic();seen=set();count=0
    for _ in range(rounds):
        relaxed=deepcopy(m);relaxed.integrality=[0]*len(m.costs)
        lp=solve_mip(relaxed,time_limit=seconds)
        if lp.x is None:break
        g=nx.Graph();g.add_nodes_from(p['nodes'])
        for c in p['carriers']:
            a,b=c['from_node'],c['to_node'];value=max(0.,float(lp.x[m.keys['carrier',c['carrier_id']]]))
            if g.has_edge(a,b):g[a][b]['capacity']+=value
            else:g.add_edge(a,b,capacity=value)
        added=0
        for node in sorted({d['node'] for d in p['demands'].values()}-{p['root']}):
            value,partition=nx.minimum_cut(g,p['root'],node,capacity='capacity')
            if value>=1.-1e-6:continue
            side=partition[0];cut=tuple(sorted(c['carrier_id'] for c in p['carriers'] if (c['from_node'] in side)!=(c['to_node'] in side)))
            if cut in seen:continue
            seen.add(cut);m.row({m.keys['carrier',k]:1 for k in cut},low=1);added+=1
        count+=added
        if not added:break
    return dict(cuts=count,elapsed_s=time.monotonic()-started,scope='VALID_PHYSICAL_CONNECTIVITY_CUTS')


def solve_facility(p,*,time_limit=30.,seed=None,free_nodes=None,log_file=None,objective='TOTAL_COST',max_cable_m=None):
    build_started=time.monotonic()
    if objective not in {'TOTAL_COST','KNOWN_COST'}:raise ValueError('FACILITY_OBJECTIVE_KIND')
    if max_cable_m is not None and (type(max_cable_m) not in (int,float) or not math.isfinite(max_cable_m) or max_cable_m<0):
        raise ValueError('FACILITY_CABLE_LIMIT')
    if seed and check_facility(p,seed)['status']!='PASS':raise ValueError('FACILITY_SEED')
    if free_nodes is not None:
        if seed is None:raise ValueError('FACILITY_NEIGHBORHOOD_REQUIRES_SEED')
        from ..box_shared import restrict_catalog
        p=restrict_catalog(p,seed,set(free_nodes))
    m=build_facility_model(p,seed=seed);start=facility_start(p,m,seed) if seed else None
    from ..engineering_quote import carrier_known_cost,known_cost_value
    value=lambda b:known_cost_value(p,b) if objective=='KNOWN_COST' else b['total_cost']
    if objective=='KNOWN_COST':
        cs={c['carrier_id']:c for c in p['carriers']}
        for k,i in m.keys.items():
            if k[0]=='carrier':m.costs[i]=carrier_known_cost(p,cs[k[1]])
            elif k[0]=='pit':m.costs[i]=0.
    if max_cable_m is not None:
        aa={a['arc_id']:a for a in p['arcs']}
        if seed and check_facility(p,seed)['budget']['cable_m']>max_cable_m+1e-6:raise ValueError('FACILITY_SEED_CABLE_LIMIT')
        m.row({i:aa[k[1]]['length_m'] for k,i in m.keys.items() if k[0]=='cable'},high=max_cable_m)
    model_build_s=time.monotonic()-build_started
    cuts=add_connectivity_cuts(p,m) if free_nodes is None else dict(cuts=0,elapsed_s=0.)
    if start is not None:
        m.row({i:c for i,c in enumerate(m.costs) if c},high=float(np.dot(start,m.costs))+1e-5)
        if free_nodes is not None:
            free=set(free_nodes);arcs={a['arc_id']:a for a in p['arcs']}
            for k,i in list(m.keys.items()):
                if k[0]=='bpe':fixed=k[1] not in free
                elif k[0]=='pbo':fixed=k[1] not in free
                elif k[0]=='assign':fixed=k[2] not in free
                elif k[0]=='cable':fixed=not ({arcs[k[1]]['from_node'],arcs[k[1]]['to_node']}&free)
                else:continue
                if fixed:m.row({i:1},start[i],start[i])
    answer=solve_mip(m,time_limit=time_limit,start=start,log_file=log_file)
    verification_started=time.monotonic()
    best=seed;budget=check_facility(p,seed)['budget'] if seed else None
    if answer.x is not None:
        values=answer.x
        s=dict(devices={},pbos={},assignments={},cables={})
        for k,i in m.keys.items():
            if not m.integrality[i]:continue
            if abs(values[i]-round(values[i]))>1e-5:raise ValueError('FACILITY_NONINTEGRAL')
            if values[i]<.5:continue
            if k[0]=='bpe':s['devices'][k[1]]=k[2]
            elif k[0]=='pbo':s['pbos'][k[1]]=k[2]
            elif k[0]=='assign':s['assignments'][k[1]]=k[2]
            elif k[0]=='cable':s['cables'][k[1]]=k[2]
        check=check_facility(p,s)
        if check['status']!='PASS':raise ValueError('FACILITY_ORACLE:'+str(check))
        if not math.isclose(value(check['budget']),answer.fun,abs_tol=.001,rel_tol=1e-8):raise ValueError('FACILITY_OBJECTIVE')
        if budget is None or value(check['budget'])<value(budget)-1e-6:best=s;budget=check['budget']
    if seed and answer.status==2:raise ValueError('FACILITY_START_INFEASIBLE')
    bound=float(answer.mip_dual_bound) if math.isfinite(answer.mip_dual_bound) else None
    return dict(status='OPTIMAL' if answer.status==0 else 'FEASIBLE_LIMIT' if best else 'INFEASIBLE' if answer.status==2 else 'LIMITED',
        solution=best,budget=budget,solver_has_incumbent=answer.x is not None,mip_start_submitted=answer.mip_start_submitted,
        lower_bound=bound,relative_gap=max(0.,(value(budget)-bound)/max(1.,value(budget))) if budget and bound is not None else None,
        objective_kind=objective,objective_value=value(budget) if budget else None,cable_limit_m=max_cable_m,
        solver_message=answer.message,solver_nodes=answer.mip_node_count,elapsed_s=answer.elapsed_s,
        variables=len(m.costs),integer_variables=sum(m.integrality),scope='RESTRICTED_NEIGHBORHOOD' if free_nodes is not None else 'FINITE_FULL_AREA_CATALOG',
        model_build_s=model_build_s,verification_s=time.monotonic()-verification_started,
        connectivity_cuts=cuts,
        global_optimum_claimed=False)


def improve_facility(p,seed,*,passes=2):
    """Whole-area coordinated descent, always rechecking the complete network.

    This supplies better MIP starts; it is not a global optimality certificate.
    Every selected BPE is tested for removal and relocation to all finite sites,
    and every service group for each allowed PBO placement/layout.
    """
    oracle=facility_oracle(p);check=oracle(seed)
    if check['status']!='PASS':raise ValueError('FACILITY_SEED')
    best=deepcopy(seed);budget=check['budget'];arcs={a['arc_id']:a for a in p['arcs']};by_pair=defaultdict(list)
    for a in p['arcs']:by_pair[a['from_node'],a['to_node']].append(a)
    carriers={c['carrier_id']:c for c in p['carriers']};specs=p['cable_specs'];evaluated=0;examined=0;history=[]
    def trial(s):
        nonlocal best,budget,evaluated
        evaluated+=1;c=oracle(s)
        if c['status']=='PASS' and c['budget']['total_cost']<budget['total_cost']-1e-6:
            history.append(dict(before=budget['total_cost'],after=c['budget']['total_cost']))
            best=deepcopy(s);budget=c['budget'];return True
        return False
    def edge(a,b,load,active):
        choices=[]
        for arc in by_pair[a,b]:
            for s in specs:
                if s['capacity']<load:continue
                score=arc['length_m']*s['cost']+sum(carriers[k]['fixed_cost'] for k in arc['carriers'] if k not in active)
                choices.append((score,arc['arc_id'],s['spec_id']))
        return min(choices)[1:] if choices else None
    for sweep in range(passes):
        previous=budget['total_cost']
        for node in sorted(list(best['devices'])):
            if node not in best['devices']:continue
            incoming=[k for k in best['cables'] if arcs[k]['to_node']==node]
            children=[k for k in best['cables'] if arcs[k]['from_node']==node]
            parent=arcs[incoming[0]]['from_node'];loads=budget['cable_loads'];childloads={k:loads[k] for k in children};load=loads[incoming[0]]
            for target in [None,*p['branches']]:
                examined+=1
                if target is not None and (target in best['devices'] or target==parent):continue
                # A move is evaluated against the latest full-area incumbent.
                if node not in best['devices']:break
                s=deepcopy(best);oldkeys=[*incoming,*children]
                for k in oldkeys:s['cables'].pop(k,None)
                s['devices'].pop(node,None);active={c for k in s['cables'] for c in arcs[k]['carriers']}
                pairs=[]
                if target is not None:pairs.append((parent,target,load))
                pairs.extend((target if target is not None else parent,arcs[k]['to_node'],childloads[k]) for k in children)
                possible=True
                for a,b,v in pairs:
                    chosen=edge(a,b,v,active)
                    if chosen is None:possible=False;break
                    key,sp=chosen;s['cables'][key]=sp;active.update(arcs[key]['carriers'])
                if not possible:continue
                if target is not None:
                    candidates=[x for x in p['branch_specs'] if x['capacity']>=load]
                    if not candidates:continue
                    s['devices'][target]=min(candidates,key=lambda x:x['cost'])['spec_id']
                if trial(s):break  # next sweep reconsiders all sites for the moved device
        for d in sorted(p['demands']):
            oldf=best['assignments'][d];incoming=next(k for k in best['cables'] if arcs[k]['to_node']==oldf);parent=arcs[incoming]['from_node']
            options=[a for a in p['assignments'] if a['group']==d]
            for a in options:
                f=a['facility']
                if f!=oldf and f in best['pbos']:continue  # general shared-facility changes are left to the MIP
                for sp in p['facilities'][f]['specs']:
                    s=deepcopy(best);s['pbos'].pop(oldf,None);s['pbos'][f]=sp['spec_id'];s['assignments'][d]=f;s['cables'].pop(incoming,None)
                    active={c for k in s['cables'] for c in arcs[k]['carriers']};chosen=edge(parent,f,p['demands'][d]['units'],active)
                    if chosen is None:continue
                    key,cs=chosen;s['cables'][key]=cs
                    if trial(s):
                        oldf=f;incoming=key;parent=arcs[key]['from_node']
        if budget['total_cost']>=previous-1e-6:break
    return dict(solution=best,budget=budget,evaluated=evaluated,examined_bpe_sites=examined,history=history,global_optimum_claimed=False)
