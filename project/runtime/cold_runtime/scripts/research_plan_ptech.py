"""Bounded Plan re-solve with explicit physical supports, preserving G53."""
from pathlib import Path
from copy import deepcopy
import argparse,json,time,sys,threading,os,shutil
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha


def physical(c,models,transport):
    from cad2gis.design.technical_point_design import design_technical_network
    keys={k for row in transport['segments'] for k in row['carriers']};devices={'root',*[m['catalog'].problem['root'] for m in models],*transport['junctions']}
    for m in models:keys.update(m['result']['check']['budget']['selected_carriers']);devices.update(m['result']['solution']['devices'])
    buildings={d['node'] for d in c.problem['demands'].values()}
    return design_technical_network(c,keys,building_nodes=buildings,device_nodes=devices)


def quote(summary,phys):
    costs=dict(civil=phys['cost']['civil_base'],ptech=phys['cost']['technical_points'],
        cable=summary['cost_components']['cable'],boxes=summary['cost_components']['boxes'],pm=summary['cost_components']['pm'])
    return dict(cost_components=costs,estimate_mad_ht=1.1*sum(costs.values()),
        line_excluding_pm_mad_ht=1.1*sum(v for k,v in costs.items() if k!='pm'),
        technical_counts=phys['counts'],civil_m=phys['civil_m'],cable_m=summary['cable_m'],chamber_amortization=0.)


def run(repo,output,mode,seconds=40):
    from cad2gis.design.construction_alignment import catalog_from_record
    from cad2gis.design.echo.facility_optical import check_facility
    from cad2gis.design.joint_tree import improve_joint_tree
    from cad2gis.design.pm_hierarchy import rehash
    from scripts.finalize_plan_joint_case import finalize
    from cad2gis.design.technical_point_design import design_technical_network
    from shapely.geometry import mapping
    base=repo/'project/data/output/local_confidential/plugin_demo_analysis';g53=base/'g53_plan_joint_20261101';root=output/(mode.lower()+'-solve-01');root.mkdir(exist_ok=False)
    started=time.monotonic();watch=threading.Timer(300,lambda:os._exit(124));watch.daemon=True;watch.start()
    def progress(**r):
        r.update(mode=mode,elapsed_s=round(time.monotonic()-started,2))
        with (root/'progress.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(r,ensure_ascii=True)+'\n')
        print(json.dumps(r,ensure_ascii=True),flush=True)
    source=g53/('final-cost-balanced' if mode=='COST' else 'final-length-short')
    compatibility=read(source/'summary.json');c=catalog_from_record(read(source/'static-catalog.json'));transport=read(source/'transport.json')
    models=[dict(catalog=catalog_from_record(read(source/f'pm-{j}/catalog.json')),result=read(source/f'pm-{j}/result.json')) for j in (1,2)]
    initial=physical(c,models,transport);initial_quote=quote(compatibility,initial);dump(root/'before-quote.json',initial_quote)
    progress(phase='BASELINE_EXPLICIT_PTECH',quote=initial_quote)
    work=root/'working';shutil.copytree(source,work);old_proof=work/'independent-verification.json'
    if old_proof.exists():old_proof.rename(work/'parent-independent-verification.json')
    buildings={d['node'] for d in c.problem['demands'].values()};base_devices={'root',*[m['catalog'].problem['root'] for m in models],*transport['junctions']}
    for j,m in enumerate(models):
        local=m['catalog'];other=models[1-j];other_keys=set(other['result']['check']['budget']['selected_carriers'])|{k for s in transport['segments'] for k in s['carriers']}
        other_devices=set(other['result']['solution']['devices'])|base_devices
        aa={a['arc_id']:a for a in local.problem['arcs']};cached={};observations=0
        def objective(ch):
            nonlocal observations
            keys=frozenset(set(ch['budget']['selected_carriers'])|other_keys)
            # Every BPE terminal must be a physical access point even if it is
            # on a degree-two civil chain. The oracle exposes cable parents.
            arcs={a['arc_id']:a for a in local.problem['arcs']}
            devices=frozenset(other_devices|{arcs[k]['to_node'] for k in ch['budget']['cable_loads'] if arcs[k]['to_node'] in local.problem['branches']})
            identity=keys,devices
            if identity not in cached:
                cached[identity]=design_technical_network(c,keys,building_nodes=buildings,device_nodes=devices,_quantities_only=True)
            phys=cached[identity];b=ch['budget'];observations+=1
            return (phys['cost']['civil_base']+phys['cost']['technical_points']+b['cable_cost']+b['pbo_cost']+b['bpe_cost']
                if mode=='COST' else phys['civil_m']+b['cable_m'])
        answer=improve_joint_tree(local,m['result']['solution'],mode=mode,seconds=seconds,passes=2,
            score_check=objective,max_cable_m=m['result']['check']['budget']['cable_m'] if mode=='COST' else None,
            on_progress=lambda r:progress(phase='EXPLICIT_PTECH_JOINT_SEARCH',pm=j+1,detail=r))
        rehash(local);m['result'].update(solution=answer['solution'],check=answer['check'],catalog_digest=local.catalog_digest)
        m['result']['search']+=answer['trace'];m['result']['settings']['physical_ptech_cost_in_objective']=mode=='COST'
        for name,value in [('catalog',local.to_record()),('result',m['result'])]:dump(work/f'pm-{j+1}'/(name+'.json'),value)
        progress(phase='PM_SEARCH_PASS',pm=j+1,objective_evaluations=observations,cached_physical_designs=len(cached),cable_m=answer['check']['budget']['cable_m'])
    # This compatibility replay verifies source, optical core/ports and actual
    # lengths with the old frozen validator. It is not the new civil quote.
    final=root/'case';finalize(work,final,g53/'warm-portfolio-03',base/'g51_resume_20261101/routes/alignment-02/Plan-LENGTH')
    summary=read(final/'summary.json');final_physical=physical(c,models,transport);final_quote=quote(summary,final_physical)
    target='estimate_mad_ht' if mode=='COST' else None
    if target:assert final_quote[target]<=initial_quote[target]+.01,'PTECH_GLOBAL_COST_INCREASE'
    else:assert final_quote['cable_m']+final_quote['civil_m']<=initial_quote['cable_m']+initial_quote['civil_m']+1e-4
    for p in final_physical['points'].values():p['geometry']=mapping(p['geometry'])
    for p in final_physical['links']:p['geometry']=mapping(p['geometry'])
    final_physical.update(metric_crs=c.metric_crs,parent_case=str(final));dump(root/'physical-design.json',final_physical)
    final_quote.update(mode=mode,source_case=str(source),case=str(final),policy=final_physical['policy'],
        research_assumptions=True,official_tariff=False,measured_indoor_length_included=False,
        global_optimum_claimed=False,parent_optical_compatibility_summary_is_not_quote=True)
    dump(root/'design-summary.json',final_quote)
    proof=dict(status='PASS',scope='EXPLICIT_PTECH_GEOMETRY_COUNTS_AND_WHOLE_NETWORK_COST',
        parent_case=str(source),optical_verification=read(final/'independent-verification.json'),before=initial_quote,after=final_quote,
        pins={str(p.resolve()):sha(p) for p in [root/'physical-design.json',root/'design-summary.json',root/'before-quote.json',final/'independent-verification.json']})
    proof['status']='CANONICAL_PRODUCER_PASS_PENDING_INDEPENDENT_PHYSICAL_REPLAY'
    dump(root/'physical-producer-verification.json',proof);progress(phase='COMPLETE',summary=final_quote);watch.cancel()


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['repo','output']:p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--mode',choices=['COST','LENGTH'],required=True);p.add_argument('--seconds',type=float,default=40.)
    a=p.parse_args();run(a.repo,a.output,a.mode,a.seconds)
