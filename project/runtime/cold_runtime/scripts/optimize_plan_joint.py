"""Bounded fixed-SITE Plan topology/assignment experiments; retain all runs."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import argparse,json,time,sys,traceback,threading,os
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha


def run(repo,output,mode,proposal_id,seconds):
    from cad2gis.design.construction_alignment import catalog_from_record
    from cad2gis.design.auto_pm import reprice_catalog,multi_pm_transport
    from cad2gis.design.pm_hierarchy import district_catalog,sub_input,rehash
    from cad2gis.design.independent_design import make_survey_seed
    from cad2gis.design.joint_tree import improve_joint_tree,whole_network_score
    from cad2gis.design.full_graph_routing import improve_full_graph
    from cad2gis.design.echo.facility_optical import check_facility
    from scripts.verify_auto_pm import verify_case
    from shapely.ops import unary_union
    baseout=repo/'project/data/output/local_confidential/plugin_demo_analysis'
    g47=baseout/'g47_permitted_pm_sites_20261031';selection=read(g47/'final-selection.json')[mode]
    oldcase=Path(selection['case']);aligned=baseout/'g51_resume_20261101/routes/alignment-02'/'Plan-LENGTH'
    warm_source=baseout/'g53_plan_joint_20261101/verified-length-baseline-02'
    proposals=read(output/'assignment-proposals.json');proposal=next(p for p in proposals['proposals'] if p['id']==proposal_id)
    assert all(sha(Path(pin['path']))==pin['sha256'] for pin in proposals['source_ledger_pins'].values()),'PARENT_SOURCE_PIN'
    output.mkdir(parents=True,exist_ok=True)
    for name in ['source-input.json','source-rules.json','source-prices.json','cost-prices.json','policy.json']:
        origin=(g47/'accepted-cost-incumbent-05'/name)
        if not origin.exists():origin=g47/'prepared-01'/name
        data=origin.read_bytes();dest=output/name
        if dest.exists():assert dest.read_bytes()==data,('RUN_INPUT_CONFLICT',name)
        else:dest.write_bytes(data)
    case=output/(mode.lower()+'-'+proposal_id);case.mkdir(exist_ok=False)
    started=time.monotonic();timer=threading.Timer(300,lambda:os._exit(124));timer.daemon=True;timer.start()
    def progress(**r):
        r.update(mode=mode,proposal=proposal_id,elapsed_s=round(time.monotonic()-started,2))
        with (case/'progress.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(r,ensure_ascii=True)+'\n')
        print(json.dumps(r,ensure_ascii=True),flush=True)
    value=read(output/'source-input.json');rules=read(output/'source-rules.json');prices=read(output/'cost-prices.json');policy=read(output/'policy.json')
    raw=read(aligned/'static-catalog.json');catalog=catalog_from_record(raw)
    seed_models=[dict(catalog=catalog_from_record(read(warm_source/f'pm-{j}/catalog.json')),
        solution=read(warm_source/f'pm-{j}/result.json')['solution']) for j in (1,2)]
    registry=read(g47/'formal-site-registry.json');olds=read(oldcase/'sites.json')
    sites=deepcopy(olds)
    for s in sites:s.update(type=proposal['sites'][s['node']],load=proposal['loads'][s['node']])
    choice={k:deepcopy(proposal[k]) for k in ['assignment','sites','loads']}
    choice.update(status='FEASIBLE_WHOLE_BUILDING_FIXED_SITE_ASSIGNMENT',scope=proposals['search_scope'],proposal_id=proposal_id)
    transport=read(aligned/'transport.json')
    if proposal_id!='old-assignment':transport=multi_pm_transport(catalog,sorted(choice['sites']),choice['loads'],policy)
    dump(case/'assignment.json',choice);dump(case/'sites.json',sites);dump(case/'transport.json',transport)
    # Shared transport and the other PM are fixed while refining one district.
    fixed=set(k for s in transport['segments'] for k in s['carriers']);models=[]
    progress(phase='START',loads=proposal['loads'])
    from cad2gis.design.plan_exchange import retarget_district
    warm_candidates={}
    for j,site in enumerate(sites,1):
        owned={b for b,n in choice['assignment'].items() if n==site['node']}
        sv=sub_input(value,site['site'],owned);progress(phase='WARM_BOTH_DISTRICTS',pm=j)
        seed=retarget_district(seed_models,site['node'],owned,sv['input_digest'],mode=mode,seconds=45)
        if seed['status']!='PASS':raise ValueError('WARM_TRANSFER_FAILED:'+str(seed['check']))
        warm_candidates[site['node']]=seed
    for j,site in enumerate(sites,1):
        node=site['node'];owned={b for b,n in choice['assignment'].items() if n==node}
        sr=deepcopy(rules);sp=prices if mode=='COST' else read(output/'source-prices.json')
        sr['indoor']['specifications'][0]['cost']=sp['pbo12_cost']
        sr['routing_search'].update(objective='KNOWN_COST_CABLE_PARETO' if mode=='COST' else 'TOTAL_SEARCH_SCORE',
            seconds=seconds,rounds=6,neighborhood_buildings=6,solver_seconds=3.,paths_per_pair=2)
        sv=sub_input(value,site['site'],owned)
        seed=warm_candidates[node]
        c=seed['catalog'];solution=seed['solution'];reprice_catalog(c,sr,sp)
        before=check_facility(c.problem,solution);assert before['status']=='PASS',before
        progress(phase='PM_SEED',pm=j,cable_m=before['budget']['cable_m'],bpe=len(solution['devices']))
        other=set(fixed)
        if j==1:
            othercheck=warm_candidates[sites[1]['node']]['check'];other.update(othercheck['budget']['selected_carriers'])
        score_cache={}
        exact_score=lambda ch:whole_network_score(c,ch,other,mode,cache=score_cache)
        first=improve_joint_tree(c,solution,mode=mode,seconds=seconds,passes=2,fixed_carriers=other,
            score_check=exact_score,
            max_cable_m=before['budget']['cable_m'] if mode=='COST' else None,
            on_progress=lambda r:progress(phase='JOINT_TREE',pm=j,detail=r))
        progress(phase='MILP_START',pm=j,cable_m=first['check']['budget']['cable_m'])
        milp=improve_full_graph(c,first['solution'],deadline_at=time.monotonic()+min(25,seconds),
            on_progress=lambda r:progress(phase='JOINT_MILP',pm=j,detail=r))
        # District MILP has an independent score. Reject it if the full marginal
        # objective, including already shared outside carriers, is worse.
        def marginal(ch):
            return exact_score(ch)
        selected=milp if marginal(milp['check'])<marginal(first['check'])-1e-6 else first
        final=improve_joint_tree(c,selected['solution'],mode=mode,seconds=min(20,seconds),passes=1,fixed_carriers=other,
            score_check=exact_score,
            max_cable_m=before['budget']['cable_m'] if mode=='COST' else None,
            on_progress=lambda r:progress(phase='JOINT_FINAL',pm=j,detail=r))
        rehash(c);result=dict(status='VERIFIED_FIXED_MANUAL_SITE_JOINT_CANDIDATE',input_digest=sv['input_digest'],
            catalog_digest=c.catalog_digest,solution=final['solution'],check=final['check'],
            outcomes={},timings={},search=first['trace']+milp['trace']+final['trace'],pending=c.pending,
            global_optimum_claimed=False,settings=dict(length_only_no_money=mode=='LENGTH',fixed_manual_sites=True))
        models.append((c,result));fixed.update(final['check']['budget']['selected_carriers'])
        target=case/('pm-'+str(j));target.mkdir()
        for n,v in [('input',sv),('rules',sr),('prices',sp),('catalog',c.to_record()),('result',result)]:dump(target/(n+'.json'),v)
        dump(target/'joint-search.json',dict(before=before,first=first,final=final))
        progress(phase='PM_DONE',pm=j,cable_m=final['check']['budget']['cable_m'],bpe=len(result['solution']['devices']))
    lengths=Counter();keys=set();records=[]
    for j,((c,result),site) in enumerate(zip(models,sites),1):
        s=result['solution'];b=result['check']['budget'];aa={a['arc_id']:a for a in c.problem['arcs']};keys.update(b['selected_carriers'])
        for a,sp in s['cables'].items():
            if aa[a].get('kind')!='INDOOR_PASS_THROUGH':lengths[sp]+=aa[a]['length_m']
        node=site['node'];dist=sum(aa[a]['from_node']==node for a in s['cables']);att=dist+sum(node in {x['from_node'],x['to_node']} for x in transport['segments'])
        records.append(dict(pm=j,node=node,units=site['load'],buildings=sum(n==node for n in choice['assignment'].values()),
            cable_m=b['cable_m'],civil_m=b['civil_m'],pbo=len(s['pbos']),bpe=len(s['devices']),distribution_outlets=dist,total_attachments=att))
    for s in transport['segments']:keys.update(s['carriers']);lengths[s['spec_id']]+=s['length_m']
    civil=unary_union([catalog.geometries[k] for k in sorted(keys)]).length
    costs=dict(civil=400*civil,cable=sum(next(x['cost'] for x in prices['cable_specs'] if x['spec_id']==sp)*n for sp,n in lengths.items()),
        boxes=290*sum(r['pbo'] for r in records)+650*(sum(r['bpe'] for r in records)+len(transport['junctions'])),
        pm=sum(next(t['opening_cost'] for t in policy['types'] if t['id']==s['type']) for s in sites))
    summary=dict(status='JOINT_FIXED_SITE_ROUTED',mode=mode,k=2,proposal_id=proposal_id,pm=records,sites=sites,
        civil_m=civil,cable_m=sum(lengths.values()),objective_m=civil+sum(lengths.values()),cable_m_by_spec=dict(lengths),
        cost_components=costs,estimate_mad_ht=1.1*sum(costs.values()),selected_carriers=sorted(keys),global_optimum_claimed=False)
    global_rules=deepcopy(rules);global_rules['indoor']['specifications'][0]['cost']=prices['pbo12_cost'] if mode=='COST' else read(output/'source-prices.json')['pbo12_cost']
    reprice_catalog(catalog,global_rules,prices if mode=='COST' else read(output/'source-prices.json'))
    dump(case/'summary.json',summary);rehash(catalog);dump(case/'static-catalog.json',catalog.to_record())
    proof=verify_case(case,policy,value,prices,raw,site_registry=registry)
    proof.update(source_pins={str(p.resolve()):sha(p) for p in [*case.glob('*.json'),*case.glob('pm-*/*.json'),*[output/n for n in ['source-input.json','source-rules.json','source-prices.json','cost-prices.json','policy.json']],*aligned.glob('*.json'),*warm_source.glob('pm-*/*.json')]},
        parent_source_pins=proposals['source_ledger_pins'],source_geometry_aligned_parent=str(aligned),global_optimum_claimed=False)
    from scripts.export_plan_joint import verify_source_binding,verify_minimum_cable_specs
    verify_source_binding(case,proof);verify_minimum_cable_specs(case)
    dump(case/'independent-verification.json',proof);progress(phase='CASE_PASS',summary=summary);timer.cancel()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--mode',choices=['COST','LENGTH'],required=True);p.add_argument('--proposal',required=True);p.add_argument('--seconds',type=float,default=40)
    a=p.parse_args()
    try:run(a.repo,a.output,a.mode,a.proposal,a.seconds)
    except Exception:
        traceback.print_exc();sys.exit(1)
