"""Bounded physical-tree/entrance proposals evaluated by the common oracle."""
from copy import deepcopy
import math
import time
from .rooted_optical import install_rooted_backbone,backbone_search_options
from .echo.facility_optical import check_facility


def improve_districts(catalog,solution,*,count,deadline_at):
    """Rebuild paired complete buildings, their active parents and nearby sites."""
    from itertools import combinations
    from .independent_design import CurrentPaths
    from .echo.facility_optical import solve_facility
    p=catalog.problem;fs=p['facilities'];check=check_facility(p,solution);trace=[]
    if check['status']!='PASS':raise ValueError('DISTRICT_INVALID_INCUMBENT')
    buildings=sorted(catalog.indoor_plans)
    positions={b:catalog.points[next(v['node'] for v in fs.values() if v['building']==b)] for b in buildings}
    pairs=sorted(combinations(buildings,2),key=lambda pair:(positions[pair[0]].distance(positions[pair[1]]),pair))
    used=set();chosen=[]
    for pair in pairs:
        if not used.intersection(pair):chosen.append(pair);used.update(pair)
        if len(chosen)>=count:break
    if not count:return dict(solution=solution,check=check,trace=trace)
    paths=CurrentPaths(catalog)
    for pair in chosen:
        if deadline_at-time.monotonic()<3.:break
        before=check['budget']['total_cost'];own={f for f,v in fs.items() if v['building'] in pair}
        arcs={a['arc_id']:a for a in p['arcs']};active={arcs[k]['from_node'] for k in solution['cables'] if arcs[k]['to_node'] in own}&set(solution['devices'])
        center=positions[pair[0]].union(positions[pair[1]]).centroid
        near=sorted(p['branches'],key=lambda n:(catalog.points[n].distance(center),n))[:4]
        targets=own
        for n in near:
            paths.ensure(p['root'],n)
            for target in targets:paths.ensure(n,target)
        answer=solve_facility(p,seed=solution,free_nodes=own|active|set(near),
            time_limit=min(1.,max(.05,deadline_at-time.monotonic()-2.)))
        checked=check_facility(p,answer['solution'])
        if checked['status']!='PASS':raise ValueError('DISTRICT_PROPOSAL_INVALID')
        accepted=checked['budget']['total_cost']<before-1e-6
        if accepted:solution,check=answer['solution'],checked
        trace.append(dict(phase='JOINT_DISTRICT',buildings=list(pair),accepted=accepted,
            before_cost=before,cost=check['budget']['total_cost'],scope='RESTRICTED_TWO_BUILDING_JOINT',
            variables=answer['variables'],solver_s=answer['elapsed_s'],global_optimum=False))
    return dict(solution=solution,check=check,trace=trace)


def search_backbones(catalog,solution,rules,*,seed,deadline_at):
    from .independent_design import make_survey_seed
    options=backbone_search_options(rules)
    check=check_facility(catalog.problem,solution) if solution is not None else dict(status='NOT_RUN')
    if solution is not None and check['status']!='PASS':raise ValueError('BACKBONE_SEARCH_INVALID_INCUMBENT')
    best=dict(catalog=catalog,solution=solution,check=check,trace=[],
              variant=catalog.problem.get('rooted_backbone',{}).get('variant',0))
    end=min(deadline_at-2.,time.monotonic()+options['seconds'])
    if time.monotonic()>=end or options['variants']==1:return best
    allowed=catalog.access_evidence['__backbone_candidates__']['allowed_sites']
    seen={tuple(catalog.problem['rooted_backbone']['carrier_ids'])}
    for variant in range(1,options['variants']):
        if time.monotonic()>=end:break
        started=time.monotonic();proposal=deepcopy(catalog)
        try:
            install_rooted_backbone(proposal.problem,proposal.points,max_branches=rules['max_branches'],
                allowed_sites=allowed,deadline_at=end,variant=variant)
            if proposal.problem.get('routing_search'):
                proposal.problem['branches']=sorted(set(proposal.problem['branches'])|set(proposal.routing_seed_sites))
            signature=tuple(proposal.problem['rooted_backbone']['carrier_ids'])
            if signature in seen:
                best['trace'].append(dict(phase='ALTERNATIVE_ROOTED_TREE',variant=variant,accepted=False,
                    status='DUPLICATE_PHYSICAL_TREE',elapsed_s=time.monotonic()-started));continue
            seen.add(signature)
            answer=make_survey_seed(proposal,seed=seed,deadline_at=end)
            if answer['solution'] is None:
                best['trace'].append(dict(phase='ALTERNATIVE_ROOTED_TREE',variant=variant,accepted=False,
                    status=answer['status'],reason=answer.get('reason'),elapsed_s=time.monotonic()-started));continue
            checked=check_facility(proposal.problem,answer['solution'])
            if checked['status']!='PASS':raise ValueError('BACKBONE_SEARCH_PROPOSAL_INVALID')
            incumbent_cost=best['check']['budget']['total_cost'] if best['solution'] is not None else math.inf
            accepted=checked['budget']['total_cost']<incumbent_cost-1e-6
            best['trace'].append(dict(phase='ALTERNATIVE_ROOTED_TREE',variant=variant,accepted=accepted,
                proposed_cost=checked['budget']['total_cost'],cost=min(checked['budget']['total_cost'],incumbent_cost),
                physical_union_m=checked['budget']['civil_m'],elapsed_s=time.monotonic()-started,
                source='CURRENT_ADMITTED_FACTS_SAME_PHYSICAL_CATALOG',global_optimum=False))
            if accepted:best.update(catalog=proposal,solution=answer['solution'],check=checked,variant=variant)
        except TimeoutError:
            best['trace'].append(dict(phase='ALTERNATIVE_ROOTED_TREE',variant=variant,accepted=False,
                status='DEADLINE_INCUMBENT_PRESERVED',elapsed_s=time.monotonic()-started));break
    return best
