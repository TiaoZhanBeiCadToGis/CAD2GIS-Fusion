"""Authorized, bounded design PM alternatives on caller-proved legal routes.

No coordinates are used for routing or ownership inference. Original survey
objects, observed REF_PM fields, demand, PBO slots and indoor geometry remain
unchanged. Every returned alternative still requires its own frozen contract
and the complete physical/optical/capacity replay before delivery.
"""
from copy import deepcopy
import hashlib
import json
import math


def _fail(code,detail=''):
    raise ValueError(code+(':'+str(detail)if detail else ''))


def _hash(value):
    try:
        text=json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    except (TypeError,ValueError)as error:
        _fail('PM_ASSIGNMENT_NON_JSON_INPUT',error)
    return hashlib.sha256(text.encode('utf8')).hexdigest()


def _props(row):
    return row.get('properties',row)


def _rows(value):
    return value.get('features',[])if isinstance(value,dict)else value


def _positive_int(value,code):
    if type(value)is not int or value<=0:_fail('PM_ASSIGNMENT_MODEL_INTEGER',code)
    return value


def _context(project):
    buildings=project.get('buildings')
    if not isinstance(buildings,dict)or not buildings:_fail('PM_ASSIGNMENT_BUILDINGS_REQUIRED')
    original=project.get('original',{})
    roots=sorted(_props(row)['CODE']for row in _rows(original.get('layers',{}).get('SITE',[]))
                 if _props(row).get('TYPE')=='PM')
    if not roots or len(set(roots))!=len(roots)or any(not isinstance(code,str)or not code.strip()for code in roots):
        _fail('PM_ASSIGNMENT_REAL_SOURCE_PM_REQUIRED')
    source_imbs={_props(row)['CODE']:_props(row).get('NB_LOC_TOT')
                 for row in _rows(original.get('layers',{}).get('IMB',[]))}
    if set(source_imbs)!=set(buildings):_fail('PM_ASSIGNMENT_SOURCE_BUILDING_IDS')
    baseline=project.get('root_assignments',{code:row.get('pm_code')for code,row in buildings.items()})
    if not isinstance(baseline,dict)or set(baseline)!=set(buildings):_fail('PM_ASSIGNMENT_BASELINE_BUILDING_IDS')
    for code,building in buildings.items():
        units=_positive_int(building.get('units'),code+':units')
        ports=_positive_int(building.get('ports'),code+':ports')
        if units!=source_imbs[code]:_fail('PM_ASSIGNMENT_SOURCE_DEMAND_CHANGED',code)
        if building.get('pm_code')!=baseline[code]:_fail('PM_ASSIGNMENT_BASELINE_MODEL_MISMATCH',code)
        slots=building.get('slots')
        if not isinstance(slots,list)or not slots:_fail('PM_ASSIGNMENT_BUILDING_SLOTS_REQUIRED',code)
        if (sum(_positive_int(slot.get('units'),code+':slot_units')for slot in slots)!=units or
            sum(_positive_int(slot.get('capacity'),code+':slot_capacity')for slot in slots)!=ports or
            any(slot['units']>slot['capacity']for slot in slots)):
            _fail('PM_ASSIGNMENT_SLOT_ALLOCATION',code)
    specs=project.get('price_catalog',{}).get('pm',[])
    if (not isinstance(specs,list)or not specs or any(not isinstance(row,(list,tuple))or
        len(row)!=2 or type(row[0])is not int or row[0]<=0 for row in specs)):
        _fail('PM_ASSIGNMENT_PM_CAPACITY_CATALOG')
    return dict(buildings=buildings,codes=sorted(buildings),roots=roots,baseline=deepcopy(baseline),
        limit=min(6*288,max(row[0]for row in specs)),
        authorized=project.get('settings',{}).get('allow_pm_reassignment')is True,
        original_sha256=_hash(original),
        invariants_sha256=_hash({code:{key:value for key,value in building.items()if key!='pm_code'}
            for code,building in buildings.items()}))


def _legal_distances(context,route_costs):
    costs={code:{}for code in context['codes']};ignored=[]
    if not isinstance(route_costs,dict):_fail('PM_ASSIGNMENT_ROUTE_COSTS_REQUIRED')
    for code in context['codes']:
        values=route_costs.get(code,{})
        if not isinstance(values,dict):_fail('PM_ASSIGNMENT_ROUTE_COST_ROW',code)
        for pm,value in values.items():
            if pm not in context['roots']:continue
            if type(value)not in(int,float):ignored.append([code,pm]);continue
            try:distance=float(value)
            except (ValueError,OverflowError):ignored.append([code,pm]);continue
            if not math.isfinite(distance)or distance<0:ignored.append([code,pm]);continue
            costs[code][pm]=distance
    return costs,ignored


def _proof(context,assignment,costs,methods):
    issues=[];per_pm={pm:dict(building_count=0,buildings=[],units=0,ports=0)for pm in context['roots']}
    routes={};score=0.;complete=True
    if set(assignment)!=set(context['codes']):issues.append('PM_ASSIGNMENT_BUILDING_COVERAGE')
    for code in context['codes']:
        pm=assignment.get(code);building=context['buildings'][code]
        if pm not in per_pm:issues.append('PM_ASSIGNMENT_NOT_SOURCE_PM:'+code+':'+str(pm));complete=False;continue
        root=per_pm[pm];root['building_count']+=1;root['buildings'].append(code)
        root['units']+=building['units'];root['ports']+=building['ports']
        if pm not in costs[code]:
            issues.append('PM_ASSIGNMENT_LEGAL_ROUTE_MISSING:'+code+':'+pm);complete=False
        else:
            distance=costs[code][pm];score+=building['units']*distance
            routes[code]=dict(pm_code=pm,distance_m=distance)
    for pm,root in per_pm.items():
        if root['building_count']==0:issues.append('PM_ASSIGNMENT_EMPTY_ACTIVE_PM:'+pm)
        if root['ports']>context['limit']:issues.append('PM_ASSIGNMENT_PM_PORT_CAPACITY:'+pm)
    if not math.isfinite(score):issues.append('PM_ASSIGNMENT_WEIGHTED_ROUTE_NONFINITE');complete=False
    changed=[code for code in context['codes']if assignment.get(code)!=context['baseline'][code]]
    kind='BASELINE'if not changed else 'SINGLE_BUILDING_MOVE'if len(changed)==1 else 'CAPACITY_CONSTRAINED_NETWORK_NEAREST'
    if (len(changed)==2 and assignment[changed[0]]==context['baseline'][changed[1]]and
        assignment[changed[1]]==context['baseline'][changed[0]]):kind='PAIR_SWAP'
    return dict(status='PASS'if not issues else 'BLOCKED',feasible=not issues,blocking_issues=issues,
        policy_authorized=context['authorized'],proposal_type=kind,proposal_methods=sorted(methods),
        building_count=len(context['codes']),total_units=sum(row['units']for row in context['buildings'].values()),
        total_ports=sum(row['ports']for row in context['buildings'].values()),port_limit_per_pm=context['limit'],
        per_pm=per_pm,weighted_route_m=score if complete else None,selected_legal_routes=routes,
        root_assignments_sha256=_hash(assignment),source_original_sha256=context['original_sha256'],
        building_invariants_sha256=context['invariants_sha256'],actual_source_pm_codes=context['roots'],
        whole_buildings_only=True,all_buildings_assigned_once=set(assignment)==set(context['codes']),
        route_distance_basis='CALLER_PROVIDED_LEGAL_ADMITTED_GRAPH_ROUTE_METRES',
        source_observations_modified=False,source_ref_pm_rewritten=False,
        assignment_is_design_proposal=True,full_engine_replay_required=True,global_optimum_claimed=False)


def _nearest(context,costs,width=96,maximum_expansions=30000):
    """Finite beam search retains whole loads and reserves every active root."""
    roots=context['roots'];root_index={pm:index for index,pm in enumerate(roots)}
    def order(code):
        values=sorted(costs[code].values())
        regret=(values[1]-values[0])*context['buildings'][code]['units']if len(values)>1 else math.inf
        return len(values),-regret,-context['buildings'][code]['ports'],code
    codes=sorted(context['codes'],key=order)
    if any(not costs[code]for code in codes):return None,dict(expanded_states=0,beam_pruned=False,reason='BUILDING_WITHOUT_LEGAL_ROUTE')
    future=[set()for _ in range(len(codes)+1)]
    for index in range(len(codes)-1,-1,-1):future[index]=future[index+1]|set(costs[codes[index]])
    states=[(0.,{},(0,)*len(roots),0)];expanded=0;pruned=False
    full_mask=(1<<len(roots))-1
    for step,code in enumerate(codes):
        candidates={};building=context['buildings'][code]
        for score,assignment,loads,mask in states:
            for pm in sorted(costs[code],key=lambda pm:(costs[code][pm],pm)):
                expanded+=1
                if expanded>maximum_expansions:
                    return None,dict(expanded_states=expanded,beam_pruned=True,reason='BEAM_EXPANSION_BUDGET')
                index=root_index[pm]
                if loads[index]+building['ports']>context['limit']:continue
                updated=list(loads);updated[index]+=building['ports'];updated=tuple(updated)
                next_mask=mask|(1<<index)
                missing=[root for offset,root in enumerate(roots)if not next_mask&(1<<offset)]
                if len(missing)>len(codes)-step-1 or not set(missing)<=future[step+1]:continue
                next_assignment=dict(assignment);next_assignment[code]=pm
                next_score=score+building['units']*costs[code][pm]
                key=(updated,next_mask)
                candidate=(next_score,next_assignment,updated,next_mask)
                before=candidates.get(key)
                if before is None or(next_score,tuple(sorted(next_assignment.items())))<(before[0],tuple(sorted(before[1].items()))):
                    candidates[key]=candidate
        ordered=sorted(candidates.values(),key=lambda item:(item[0],tuple(sorted(item[1].items()))))
        pruned=pruned or len(ordered)>width;states=ordered[:width]
        if not states:break
    feasible=[state for state in states if state[3]==full_mask and len(state[1])==len(codes)]
    return (feasible[0][1]if feasible else None),dict(expanded_states=expanded,beam_pruned=pruned,
        beam_width=width,reason='FINITE_BEAM_COMPLETED'if feasible else 'NO_FEASIBLE_BEAM_ASSIGNMENT')


def propose_assignments(project,route_costs,*,maximum_candidates=3):
    """Retain the baseline and return only strictly better feasible designs.

    An infeasible baseline is retained as a BLOCKED comparison record. It is
    never relabelled feasible or silently applied. A legal alternative may
    improve feasibility even when the baseline has no complete route score.
    """
    if type(maximum_candidates)is not int or maximum_candidates<1:_fail('PM_ASSIGNMENT_CANDIDATE_LIMIT')
    context=_context(project);costs,ignored=_legal_distances(context,route_costs)
    baseline=context['baseline'];baseline_proof=_proof(context,baseline,costs,{'BASELINE'})
    result=[dict(id='BASELINE',root_assignments=deepcopy(baseline),proof=baseline_proof)]
    search=dict(bounded_search=True,global_optimum_claimed=False,ignored_unavailable_route_pairs=ignored,
        single_moves_examined=0,pair_swaps_examined=0)
    if not context['authorized']or maximum_candidates==1:
        search['reason']='POLICY_DISABLED'if not context['authorized']else 'CANDIDATE_LIMIT_BASELINE_ONLY'
        baseline_proof['search']=search;return result
    nearest,beam=_nearest(context,costs,width=max(64,min(256,maximum_candidates*32)))
    search['network_nearest']=beam
    pool={};pool_limit=max(32,min(128,maximum_candidates*8))
    baseline_score=baseline_proof['weighted_route_m']
    def register(assignment,method):
        if assignment==baseline:return
        key=tuple(sorted(assignment.items()))
        if key in pool:pool[key]['methods'].add(method);return
        proof=_proof(context,assignment,costs,{method})
        if not proof['feasible']:return
        if baseline_proof['feasible']and proof['weighted_route_m']>=baseline_score-1e-9:return
        pool[key]=dict(assignment=deepcopy(assignment),score=proof['weighted_route_m'],methods={method})
        if len(pool)>pool_limit:
            worst=max(pool,key=lambda item:(pool[item]['score'],item));del pool[worst]
    if nearest is not None:register(nearest,'CAPACITY_CONSTRAINED_NETWORK_NEAREST')
    seeds=[baseline]+([nearest]if nearest is not None and nearest!=baseline else [])
    move_budget=4096;pair_budget=4096
    for seed in seeds:
        for code in context['codes']:
            for pm in sorted(costs[code]):
                if pm==seed.get(code):continue
                if search['single_moves_examined']>=move_budget:break
                search['single_moves_examined']+=1
                changed=dict(seed);changed[code]=pm;register(changed,'SINGLE_BUILDING_MOVE')
        for index,left in enumerate(context['codes']):
            if search['pair_swaps_examined']>=pair_budget:break
            for right in context['codes'][index+1:]:
                if search['pair_swaps_examined']>=pair_budget:break
                if seed.get(left)==seed.get(right):continue
                search['pair_swaps_examined']+=1
                a,b=seed.get(left),seed.get(right)
                if b not in costs[left]or a not in costs[right]:continue
                changed=dict(seed);changed[left],changed[right]=b,a;register(changed,'PAIR_SWAP')
    selected=sorted(pool.values(),key=lambda row:(row['score'],tuple(sorted(row['assignment'].items()))))[:maximum_candidates-1]
    search.update(reason='FEASIBLE_ROUTE_IMPROVEMENTS_FOUND'if selected else 'NO_STRICT_FEASIBLE_IMPROVEMENT',
        retained_improvements=len(selected),single_move_budget=move_budget,pair_swap_budget=pair_budget)
    for row in selected:
        assignment=row['assignment'];proof=_proof(context,assignment,costs,row['methods'])
        proof['improvement_basis']='WEIGHTED_LEGAL_ROUTE_METRES'if baseline_proof['feasible']else 'RESTORES_ASSIGNMENT_FEASIBILITY'
        result.append(dict(id='PM_ASSIGN_'+_hash(assignment)[:10],root_assignments=assignment,proof=proof))
    for variant in result:variant['proof']['search']=deepcopy(search)
    return result


def apply_assignment(project,variant):
    """Apply a bound design proposal to a private copy; preserve survey JSON."""
    context=_context(project);assignment=variant.get('root_assignments',{});proof=variant.get('proof',{})
    if assignment!=context['baseline']and not context['authorized']:_fail('PM_ASSIGNMENT_NOT_AUTHORIZED')
    if (proof.get('source_original_sha256')!=context['original_sha256']or
        proof.get('building_invariants_sha256')!=context['invariants_sha256']):
        _fail('PM_ASSIGNMENT_VARIANT_SOURCE_MISMATCH')
    if proof.get('root_assignments_sha256')!=_hash(assignment):_fail('PM_ASSIGNMENT_VARIANT_CHANGED')
    baseline_unchanged=variant.get('id')=='BASELINE'and assignment==context['baseline']
    if variant.get('id')=='BASELINE'and not baseline_unchanged:_fail('PM_ASSIGNMENT_BASELINE_CHANGED')
    costs={code:{}for code in context['codes']}
    for code,evidence in proof.get('selected_legal_routes',{}).items():
        if code in costs:costs[code][evidence.get('pm_code')]=evidence.get('distance_m')
    costs,_=_legal_distances(context,costs)
    checked=_proof(context,assignment,costs,{'APPLIED_DESIGN_PROPOSAL'})
    if not checked['feasible']and not baseline_unchanged:_fail('PM_ASSIGNMENT_VARIANT_NOT_FEASIBLE',checked['blocking_issues'])
    out=deepcopy(project);out['root_assignments']=deepcopy(assignment)
    for code,building in out['buildings'].items():building['pm_code']=assignment[code]
    for binding in out.get('service_bindings',[]):
        code=binding.get('imb_code',binding.get('premise_code'))
        if code not in assignment:_fail('PM_ASSIGNMENT_SERVICE_BINDING_ID',code)
        binding['pm_code']=assignment[code];binding['design_pm_code']=assignment[code]
    out['pm_assignment_design']=dict(variant_id=variant.get('id'),user_authorized=context['authorized'],
        previous_root_assignments=deepcopy(context['baseline']),root_assignments=deepcopy(assignment),
        assignment_basis='IMPORTED_OR_PREVIOUS_DESIGN_BASELINE_UNCHANGED'if baseline_unchanged else 'ALGORITHM_PROPOSED_DESIGN_ON_LEGAL_ADMITTED_GRAPH_ROUTES',
        previous_assignment_basis='IMPORTED_OR_PREVIOUS_DESIGN_BINDING_NOT_A_NEW_SOURCE_OBSERVATION',
        source_objects_modified=False,source_ref_pm_rewritten=False,full_engine_replay_required=True,
        new_frozen_input_contract_required=True,source_original_sha256=context['original_sha256'],proof=deepcopy(proof))
    return out


def compute_route_costs(request,project):
    """Return real graph+legal-entry metres from every observed source PM.

    The probe must contain the full immutable building model. Its original PM
    lead is removed before each root is attached anew through the same strict
    public/unknown/building/road validators used by the fresh graph builder.
    Missing legal access produces no matrix entry, never a straight-line guess.
    A dirty/incomplete probe raises so callers can keep their original baseline.
    """
    import networkx as nx
    from pyproj import Transformer
    from shapely.geometry import shape,Point
    from shapely.ops import transform,unary_union
    from shapely.prepared import prep
    from public_route_simplification import attach_legal_pm_access
    import eja_solver as solver
    context=_context(project)
    solver.verify_pins(request)
    out,original,models,record,policy,road=solver.context(request)
    # context() has already revalidated every saved gate and its source hashes.
    # Assignment distances are proposal proxies, so all eligible exact cores
    # may be considered together. This does not select gates or relax the final
    # per-project quota: each assignment still needs its complete tree replay.
    base_public=policy.get('_portal_base_public',policy['public_allowed'])
    cores=unary_union([shape(gate['core_geometry'])for gate in policy.get('_project_portal_gates',[])
        if gate.get('registry_eligible')and gate.get('graph_usable')])
    policy=dict(policy,public_allowed=base_public.union(cores),_authorized_portal_cores=cores,
                _entry_cache={},_private_allowed_cache={},_proposal_candidate_portals_only=True)
    policy['_prepared_allowed']=prep(policy['public_allowed'])
    expected=deepcopy(project['original']);actual=deepcopy(original)
    expected.pop('metric_crs',None);actual.pop('metric_crs',None)
    if _hash(expected)!=_hash(actual):_fail('PM_ROUTE_PROBE_SOURCE_MISMATCH')
    if set(models)!=set(context['codes']):_fail('PM_ROUTE_PROBE_FULL_BUILDING_MODEL_REQUIRED')
    proof=solver.read(out/'graph/graph-proof.json')
    if proof.get('status')!='PASS':_fail('PM_ROUTE_PROBE_GRAPH_NOT_ADMITTED')
    graph=solver.load_graph(out/'graph/public-graph.json')
    if 'root'in graph:graph.remove_node('root')
    graph.remove_edges_from([(a,b)for a,b,data in graph.edges(data=True)
        if data.get('root_access_candidate')or data.get('source_id')=='FIXED_SOURCE_PM_ACCESS'])
    epsilon=solver.NUMERIC_EPSILON_M
    public=policy['public_allowed']
    # Preserve the ordinary numeric guard on base ground; approved linear
    # cores themselves are never buffered into a traversable public strip.
    from generic_portal_routing import core_line_allowed
    fresh_gates=policy.get('_project_portal_gates',[])
    for a,b,data in graph.edges(data=True):
        line=shape(data['geometry']);distance=data.get('length_m')
        if (line.geom_type!='LineString'or line.is_empty or not line.is_valid or not line.is_simple or
            type(distance)not in(int,float)or not math.isfinite(distance)or distance<=0 or abs(line.length-distance)>.001):
            _fail('PM_ROUTE_PROBE_GRAPH_EDGE_INVALID',str((a,b)))
        if (not core_line_allowed(line,base_public,fresh_gates)or not solver.public_policy_allowed(line,policy)or
            not solver.check_line(line,road)):_fail('PM_ROUTE_PROBE_PUBLIC_EDGE_NOT_ADMITTED',str((a,b)))
    points={node:shape(data['geometry'])for node,data in graph.nodes(data=True)}
    if any(point.geom_type!='Point'or point.is_empty or not point.is_valid for point in points.values()):
        _fail('PM_ROUTE_PROBE_GRAPH_POINT_INVALID')
    options=solver.read(out/'graph/entry-options.json')
    if set(options)!=set(context['codes']):_fail('PM_ROUTE_PROBE_ENTRY_COVERAGE')
    legal_entries={code:[]for code in context['codes']}
    for code in context['codes']:
        building=models[code];target=shape(building['slots'][0]['geometry'])
        expected_model=context['buildings'][code]
        if (building['units']!=expected_model['units']or building['ports']!=expected_model['ports']or
            target.distance(shape(expected_model['slots'][0]['geometry']))>.0001):
            _fail('PM_ROUTE_PROBE_MODEL_CHANGED',code)
        for option in options[code]:
            node=option.get('node')
            if node not in graph:continue
            line=shape(option['geometry']);length=option.get('length_m')
            if (line.geom_type!='LineString'or line.is_empty or not line.is_valid or not line.is_simple or
                type(length)not in(int,float)or not math.isfinite(length)or length<=0 or abs(line.length-length)>.001):
                _fail('PM_ROUTE_PROBE_PRIVATE_ENTRY_INVALID',code)
            a,b=Point(line.coords[0]),Point(line.coords[-1])
            if not ((a.distance(points[node])<=.001 and b.distance(target)<=.001)or
                    (b.distance(points[node])<=.001 and a.distance(target)<=.001)):
                _fail('PM_ROUTE_PROBE_ENTRY_ENDPOINT_MISMATCH',code)
            if solver.private_ground_allowed(line,code,policy)and solver.check_line(line,road):
                legal_entries[code].append((node,float(length)))
    metric=solver.metric_crs(request)
    project_point=Transformer.from_crs(original['crs'],metric,always_xy=True).transform
    sites={_props(row)['CODE']:row for row in original['layers']['SITE']if _props(row).get('TYPE')=='PM'}
    matrix={code:{}for code in context['codes']}
    unknown=policy.get('_unknown_ground',unary_union([]))
    for pm in context['roots']:
        root=transform(project_point,shape(sites[pm]['geometry']))
        owned=[geometry for geometry in policy['buildings'].values()if geometry.covers(root)]
        root_allowed=base_public.union(unary_union(owned)).difference(unknown).buffer(epsilon).union(cores).difference(unknown)
        candidate=graph.copy()
        try:
            attach_legal_pm_access(candidate,root,points,
                ground_validator=root_allowed.covers,
                road_validator=lambda line:solver.public_policy_allowed(line,policy)and solver.check_line(line,road))
        except ValueError as error:
            if str(error).startswith('PM_ACCESS_NOT_FOUND'):continue
            raise
        distances=nx.single_source_dijkstra_path_length(candidate,'root',weight='length_m')
        for code,entries in legal_entries.items():
            distance=min((distances.get(node,math.inf)+length for node,length in entries),default=math.inf)
            if math.isfinite(distance):matrix[code][pm]=float(distance)
    solver.verify_pins(request)
    if not any(matrix.values()):_fail('PM_ROUTE_PROBE_NO_LEGAL_ROUTE_PAIRS')
    return matrix


def _main():
    import sys
    from pathlib import Path
    from generic_project_import import read,write
    if len(sys.argv)!=5 or sys.argv[1]!='routes':
        raise SystemExit('usage: generic_pm_assignment.py routes REQUEST_JSON PROJECT_JSON OUTPUT_JSON')
    output=Path(sys.argv[4])
    try:
        request=read(sys.argv[2]);project=read(sys.argv[3]);matrix=compute_route_costs(request,project)
        graph=Path(request['output_directory'])/'graph/public-graph.json'
        result=dict(status='PASS',route_costs=matrix,
            basis='ADMITTED_PUBLIC_GRAPH_PLUS_LEGAL_PM_ACCESS_AND_OWNED_ENTRY',
            source_original_sha256=_hash(project['original']),graph_file=str(graph.resolve()),
            graph_sha256=hashlib.sha256(graph.read_bytes()).hexdigest(),
            source_observations_modified=False,euclidean_assignment_inference=False,
            assignment_route_proxy_only=True,selected_portal_cores_claimed=False,portal_quota_checked=False,
            full_engine_replay_required=True,global_optimum_claimed=False)
        write(output,result);print(json.dumps(result,ensure_ascii=False),flush=True)
        return 0
    except Exception as error:
        result=dict(status='SKIPPED',reason=str(error),error_type=type(error).__name__,
            original_assignment_retained=True,source_observations_modified=False)
        write(output,result);print(json.dumps(result,ensure_ascii=False),flush=True)
        return 1


if __name__=='__main__':
    raise SystemExit(_main())
