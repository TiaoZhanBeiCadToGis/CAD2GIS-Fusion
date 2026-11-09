"""Floor/shaft constraints for finite PBO catalogs, with explicit evidence scope."""
from collections import defaultdict
from copy import deepcopy
from cad2gis.scene.models import fingerprint


def strict_plan(fact,rules):
    """Rebuild from public floors/demand, never selected manual box pairs."""
    from .echo.indoor_models import IndoorRules
    from .echo.indoor import plan_indoor
    from .echo.indoor_verify import verify_indoor
    record=rules.to_record();record['synthetic_group_policy']='ENFORCE_SPAN'
    record['max_group_span']=min(2,record['max_group_span'])
    record['specifications']=[s for s in record['specifications'] if s['capacity']==12 and s['reserve']==2]
    if not record['specifications']:raise ValueError('INDOOR_PBO12_PRODUCT_REQUIRED')
    strict=IndoorRules.model_validate(record);plan=plan_indoor(fact,strict)
    conflicts=verify_indoor(plan,strict)
    if conflicts:raise ValueError('INDOOR_REBUILD:'+str(conflicts))
    return strict,plan


def rebuild_banks(problem,seed,projection):
    """Same outdoor old topology, independently regenerated indoor engineering."""
    p=deepcopy(problem);s=deepcopy(seed);plans={};rules={};buildings={};seen_sources=set()
    if set(p['demands'])!=set(projection.indoor_plans):raise ValueError('INDOOR_SOURCE_BINDING')
    for b,d in p['demands'].items():
        fact=projection.indoor_plans[b].source_fact
        if fact.fw_uuid!=projection.indoor_plans[b].building_uuid:raise ValueError('INDOOR_SOURCE_IDENTITY')
        if str(fact.fw_uuid) in seen_sources:raise ValueError('INDOOR_DUPLICATE_SOURCE_IMB')
        seen_sources.add(str(fact.fw_uuid))
        r,plan=strict_plan(fact,projection.indoor_rules)
        if plan.total_units!=d['units']:raise ValueError('INDOOR_SOURCE_UNITS')
        rules[b]=r.to_record();plans[b]=plan.to_record()
        buildings[b]=dict(code=fact.code,source_uuid=str(fact.fw_uuid),shaft_evidence='SOURCE_VERTICAL_PATH_PRESENT_COUNT_POSITION_UNCONFIRMED' if str(fact.properties.get('COL_MONTAN','')).upper()=='OUI' else 'PROVISIONAL_SHAFT_PRESENCE_UNCONFIRMED',
            missing_items=plan.missing_items+['SHAFT_COUNT_POSITION_CAPACITY_UNCONFIRMED','ACTUAL_PBO_MOUNTING_FLOOR_UNCONFIRMED'],
            groups={g.group_id:dict(index=i+1,shaft_id=b+':provisional-private-shaft',units=g.units) for i,g in enumerate(plan.groups)})
    kept={f:v for f,v in p['facilities'].items() if v['node']==p['demands'][v['source_group']]['node']}
    if not set(s['pbos'])<=set(kept):raise ValueError('INDOOR_OLD_BASELINE_NOT_ENTRY')
    for f,v in kept.items():
        b=v['source_group'];specs=[]
        for key,layout in plans[b]['layouts'].items():
            boxes=layout['boxes'];capacity=sum(x['capacity'] for x in boxes);reserve=max(p['demands'][b]['reserve'],sum(x['reserve'] for x in boxes))
            if capacity-reserve<p['demands'][b]['units']:continue
            specs.append(dict(spec_id=key,capacity=capacity,reserve=reserve,cost=290.*len(boxes),boxes=len(boxes),box_layout=boxes))
        if not specs:raise ValueError('INDOOR_RESERVE_NO_LAYOUT')
        v['specs']=specs
        if f in s['pbos']:s['pbos'][f]=min(specs,key=lambda x:(x['cost'],x['spec_id']))['spec_id']
    p['facilities']=kept;p['arcs']=[a for a in p['arcs'] if a['to_node'] not in problem['facilities'] or a['to_node'] in kept]
    p['assignments']=[a for a in p['assignments'] if a['facility'] in kept]
    policy=dict(version='1',authority='RESEARCH_ASSUMPTION',allowed_capacities=[12],max_group_span=2,riser_capacity=projection.indoor_rules.riser_capacity,buildings=buildings)
    return p,s,policy,dict(rules=rules,plans=plans)


def box_errors(box,groups,*,allowed_capacities,max_span,minimum_reserve=0):
    errors=[];alloc=box['allocations']
    if type(box['reserve']) is not int or not 0<=box['reserve']<box['capacity']:errors.append('INDOOR_BOX_RESERVE')
    if box['reserve']<minimum_reserve:errors.append('INDOOR_PRODUCT_RESERVE')
    if box['capacity'] not in allowed_capacities:errors.append('INDOOR_BOX_PRODUCT')
    if not alloc or any(k not in groups or type(v) is not int or v<=0 for k,v in alloc.items()):return errors+['INDOOR_BOX_ALLOCATION']
    if sum(alloc.values())+box['reserve']>box['capacity']:errors.append('INDOOR_BOX_CAPACITY_RESERVE')
    if max(groups[k]['index'] for k in alloc)-min(groups[k]['index'] for k in alloc)+1>max_span:errors.append('INDOOR_BOX_FLOOR_SPAN')
    if len({groups[k]['shaft_id'] for k in alloc})!=1:errors.append('INDOOR_BOX_CROSS_SHAFT')
    return errors


def validate_indoor_catalog(p):
    policy=p['indoor'];buildings=policy['buildings']
    if not policy['allowed_capacities'] or policy['max_group_span']<1 or policy['riser_capacity']<1:raise ValueError('INDOOR_POLICY')
    for b,v in buildings.items():
        groups=v['groups'];loads=defaultdict(int)
        for g in groups.values():
            if type(g['index']) is not int or g['index']<1 or type(g['units']) is not int or g['units']<0:raise ValueError('INDOOR_GROUP')
            loads[g['shaft_id']]+=g['units']
        if any(n>policy['riser_capacity'] for n in loads.values()):raise ValueError('INDOOR_SHAFT_CAPACITY')
        actual=defaultdict(int)
        for d in p['demands'].values():
            if d['building']==b:actual[d['level']]+=d['units']
        if dict(actual)!={k:g['units'] for k,g in groups.items() if g['units']}:raise ValueError('INDOOR_GROUP_CONSERVATION')
    if {d['building'] for d in p['demands'].values()}!=set(buildings):raise ValueError('INDOOR_BUILDING_BINDING')
    for f,v in p['facilities'].items():
        if v.get('kind')=='LEGACY_BANK':
            b=v['source_group'];groups=buildings[b]['groups']
            if set(v['required_groups'])!={d for d,r in p['demands'].items() if r['building']==b}:raise ValueError('INDOOR_BANK_MEMBERSHIP')
            for spec in v['specs']:
                allocations=defaultdict(int)
                for box in spec['box_layout']:
                    errors=box_errors(box,groups,allowed_capacities=policy['allowed_capacities'],max_span=policy['max_group_span'],minimum_reserve={12:2,24:4}.get(box['capacity'],0))
                    if errors:raise ValueError(errors[0])
                    for k,n in box['allocations'].items():allocations[k]+=n
                if dict(allocations)!={k:g['units'] for k,g in groups.items() if g['units']}:raise ValueError('INDOOR_BANK_CONSERVATION')
                if spec['capacity']!=sum(x['capacity'] for x in spec['box_layout']) or spec['reserve']<sum(x['reserve'] for x in spec['box_layout']):raise ValueError('INDOOR_BANK_TOTALS')
        elif v.get('kind')=='SINGLE_BOX':
            if (type(v['floor_low']) is not int or type(v['floor_high']) is not int or v['floor_low']<1 or
                not 1<=v['floor_high']-v['floor_low']+1<=policy['max_group_span']):raise ValueError('INDOOR_WINDOW_SPAN')
            if any(s['capacity'] not in policy['allowed_capacities'] for s in v['specs']):raise ValueError('INDOOR_BOX_PRODUCT')
            if any(type(s.get('reserve',0)) is not int for s in v['specs']):raise ValueError('INDOOR_PRODUCT_INTEGER_RESERVE')
            if any(s.get('reserve',0)<{12:2,24:4}.get(s['capacity'],0) for s in v['specs']):raise ValueError('INDOOR_PRODUCT_RESERVE')
        else:raise ValueError('INDOOR_FACILITY_KIND')
    for a in p['assignments']:
        d=p['demands'][a['group']];v=p['facilities'][a['facility']]
        if v['kind']=='LEGACY_BANK':
            if d['building']!=v['source_group']:raise ValueError('INDOOR_BANK_BUILDING')
        else:
            g=buildings[d['building']]['groups'][d['level']]
            if (v['building']!=d['building'] or v['shaft_id']!=g['shaft_id'] or
                not v['floor_low']<=g['index']<=v['floor_high'] or v['node']!=d['node'] or a['carriers'] or a['length_m']!=0):raise ValueError('INDOOR_ASSIGNMENT_WINDOW')


def constrain_catalog(q,policy):
    """Private-shaft floor windows replace unsupported shared outdoor boxes.

    A window makes EVERY subset MILP may select floor/shaft safe. Floors remain
    logical anchors at the IMB entry, not fabricated measured floor geometry.
    """
    q['indoor']=deepcopy(policy)
    oldsingles={f for f,v in q['facilities'].items() if v['kind']=='SINGLE_BOX'}
    q['facilities']={f:v for f,v in q['facilities'].items() if f not in oldsingles}
    q['arcs']=[a for a in q['arcs'] if a['to_node'] not in oldsingles]
    q['assignments']=[a for a in q['assignments'] if a['facility'] not in oldsingles]
    atoms=defaultdict(list)
    for k,d in q['demands'].items():atoms[d['building']].append(k)
    for b,keys in atoms.items():
        groups=policy['buildings'][b]['groups'];node=q['demands'][keys[0]]['node']
        banks=[f for f,v in q['facilities'].items() if v.get('source_group')==b and v['node']==node]
        if not banks:raise ValueError('INDOOR_ENTRY_BANK_REQUIRED')
        routes=[a for a in q['arcs'] if a['to_node']==banks[0]]
        products=[dict(spec_id='PBO12',capacity=12,reserve=2,cost=policy['box12_cost'],boxes=1)]
        if 24 in policy['allowed_capacities']:products.append(dict(spec_id='PBO24',capacity=24,reserve=4,cost=policy['box24_cost'],boxes=1))
        for low in sorted({g['index'] for g in groups.values() if g['units']}):
            high=low+policy['max_group_span']-1
            shafts=sorted({g['shaft_id'] for g in groups.values() if low<=g['index']<=high and g['units']})
            for shaft in shafts:
                eligible=[k for k in keys if low<=groups[q['demands'][k]['level']]['index']<=high and groups[q['demands'][k]['level']]['shaft_id']==shaft]
                for slot in range(len(eligible)):
                    f='floor-box:'+fingerprint([b,shaft,low,slot])[:24]
                    q['facilities'][f]=dict(node=node,kind='SINGLE_BOX',building=b,source_groups=[b],shaft_id=shaft,floor_low=low,floor_high=high,slot=slot,
                        placement='LOGICAL_FLOOR_WINDOW_POSITION_UNCONFIRMED',requires_chamber=False,specs=deepcopy(products))
                    q['assignments'].extend(dict(group=k,facility=f,carriers=[],length_m=0.) for k in eligible)
                    q['arcs'].extend({**a,'arc_id':'floor-arc:'+fingerprint([a['arc_id'],f]),'to_node':f} for a in routes)
    q['pending']=[x for x in q.get('pending',[]) if 'CROSS_BUILDING' not in x and 'MAX_8_ENTRY' not in x]+[
        'NO_UNCONFIRMED_CROSS_BUILDING_OR_CROSS_SHAFT_SHARING',
        'FLOOR_DEMAND_EQUAL_DISTRIBUTION_AND_PRIVATE_SHAFT_ARE_RESEARCH_ASSUMPTIONS',
        'INDOOR_CABLE_LENGTH_UNMEASURED_EXCLUDED_FROM_BOTH_COSTS']
    validate_indoor_catalog(q)
    return q
