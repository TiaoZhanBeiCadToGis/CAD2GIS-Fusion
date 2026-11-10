"""Source-only cold multi-PM study. No historical routes accepted by worker."""
import argparse
from copy import deepcopy
import json
import multiprocessing as mp
from pathlib import Path
import sys
import time

WORK=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(WORK))
sys.dont_write_bytecode=True


def prepare_static(value,rules,prices,progress=lambda v:None,deadline_at=None):
    from shapely.geometry import shape
    from shapely.ops import transform
    from pyproj import Transformer
    from cad2gis.scene.models import fingerprint
    from cad2gis.design.survey_catalog import build_survey_catalog
    from cad2gis.design.pm_hierarchy import attach_site,assign_two_pms,public_graph,transport_tree,rehash,upstream_cores
    from cad2gis.design.full_graph_routing import FullGraphPaths
    sites={r['id']:r for r in value['known_sites']};q=rules['pm_hierarchy']
    nro=sites[q['nro']];pms=[sites[k] for k in q['pms']]
    if len(sites)!=3 or len(pms)!=2:raise ValueError('OBSERVED_SITE_ROLES_REQUIRED')
    base_value=deepcopy(value);base_value['known_sites']=[nro];base_value.pop('input_digest')
    base_value['input_digest']=fingerprint(base_value)
    progress(dict(phase='BUILD_PHYSICAL_GRAPH_START'))
    c=build_survey_catalog(base_value,rules,prices,deadline_at=deadline_at)
    if c.unresolved:raise ValueError('FULL_SOURCE_UNRESOLVED:'+str(c.unresolved))
    tf=Transformer.from_crs(value['crs'],c.metric_crs,always_xy=True)
    anchors=[]
    for site in pms:
        anchors.append(attach_site(c,'site:'+site['id'],transform(tf.transform,shape(site['geometry']))))
    # Protect source PM nodes from FullGraphPaths degree-two contraction.
    original_branches=list(c.problem['branches'])
    c.problem['branches']=sorted(set(original_branches)|{r['node'] for r in anchors})
    paths=FullGraphPaths(c)
    distances={k:tuple(paths.distance(a['node'],r['node']) for a in anchors) for k,r in c.demand_index.items() if r['units']}
    loads={k:r['units'] for k,r in c.demand_index.items() if r['units']}
    groups=assign_two_pms(loads,distances,capacity=q['pm_service_budget'])
    c.problem['branches']=original_branches
    graph=public_graph(c);tree=transport_tree(graph,'root',[a['node'] for a in anchors])
    cores={a['node']:upstream_cores(n,splitter=q['splitter_ratio'],direct_fraction=q['direct_fraction']) for a,n in zip(anchors,groups['loads'])}
    # Compress degree-two physical support nodes into actual optical cables.
    significant={n for n in tree if tree.degree(n)!=2}|{'root',*[a['node'] for a in anchors]}
    parent=dict(__import__('networkx').bfs_predecessors(tree,'root'));children={n:[] for n in tree}
    for n,par in parent.items():children[par].append(n)
    demands={n:cores.get(n,0) for n in tree}
    for n in reversed(list(__import__('networkx').bfs_tree(tree,'root'))):
        if n in parent:demands[parent[n]]+=demands[n]
    segments=[]
    for a in sorted(significant):
        for child in sorted(children[a]):
            nodes=[a,child]
            while nodes[-1] not in significant:nodes.append(children[nodes[-1]][0])
            keys=[tree[x][y]['key'] for x,y in zip(nodes,nodes[1:])]
            load=demands[child]
            spec=min((s for s in c.problem['cable_specs'] if s['capacity']>=load),key=lambda s:(s['capacity'],s['spec_id']))
            segments.append(dict(from_node=a,to_node=nodes[-1],carriers=keys,length_m=sum(tree[x][y]['weight'] for x,y in zip(nodes,nodes[1:])),cores=load,spec_id=spec['spec_id']))
    transport=dict(segments=segments,core_demand=cores,shared_trunk_cores=demands['root'],junctions=sorted(significant-{'root',*[a['node'] for a in anchors]}),
                   physical_tree_edges=[dict(from_node=a,to_node=b,**d) for a,b,d in sorted(tree.edges(data=True))])
    rehash(c)
    progress(dict(phase='STATIC_GRAPH_READY',pm_loads=groups['loads'],anchors=anchors,transport_cable_m=sum(s['length_m'] for s in segments),shared_trunk_cores=demands['root']))
    return c,pms,anchors,groups,transport


def worker(dest,hard_end,seed):
    from cad2gis.design.independent_io import GenerationIOGuard
    dest=Path(dest)
    with GenerationIOGuard(inputs=[dest/n for n in ['input.json','rules.json','prices.json','physical-cache.json']],output=dest,code_root=WORK) as guard:
        from cad2gis.design.independent_runs import read,dump,sha
        from cad2gis.design.independent_design import make_survey_seed,IndependentDesignResult
        from cad2gis.design.full_graph_routing import improve_full_graph
        from cad2gis.design.echo.facility_optical import check_facility
        from cad2gis.design.pm_hierarchy import district_catalog,sub_input,rehash
        from cad2gis.scene.models import fingerprint
        value,rules,prices=[read(dest/n) for n in ['input.json','rules.json','prices.json']]
        def progress(v):
            v['elapsed_s']=time.monotonic()-started
            with (dest/'progress.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(v,ensure_ascii=False)+'\n')
            print(json.dumps(v,ensure_ascii=True),flush=True)
        started=time.monotonic()
        if (dest/'physical-cache.json').is_file():
            cache=read(dest/'physical-cache.json')
            if cache['source_pins']!={n:sha(dest/n) for n in ['input.json','rules.json','prices.json']}:raise ValueError('CURRENT_SOURCE_CACHE_BINDING')
            from cad2gis.design.survey_catalog import SurveyCatalog
            from shapely.geometry import shape
            record=deepcopy(cache['static_catalog']);record['timings']={}
            for key in ['points','geometries']:record[key]={k:shape(g) for k,g in record[key].items()}
            c=SurveyCatalog(**record);anchors=cache['anchors'];groups=cache['assignment'];transport=cache['transport']
            byid={r['id']:r for r in value['known_sites']};pms=[byid[k] for k in rules['pm_hierarchy']['pms']]
            progress(dict(phase='CURRENT_RUN_SOURCE_PHYSICAL_CACHE_LOADED',no_optical_solution_in_cache=True,independent_raw_rebuild_required=True))
        else:c,pms,anchors,groups,transport=prepare_static(value,rules,prices,progress,hard_end-10)
        dump(dest/'static-catalog.json',c.to_record());dump(dest/'assignment.json',groups);dump(dest/'anchors.json',anchors);dump(dest/'transport.json',transport)
        cases=[]
        for bound in rules['pm_hierarchy']['downstream_cases']:
            case=dest/('downstream-'+str(bound));case.mkdir();records=[];allkeys=set()
            for j,(pm,anchor) in enumerate(zip(pms,anchors)):
                owned={k for k,v in groups['assignment'].items() if v==j};subvalue=sub_input(value,pm,owned)
                subrules=deepcopy(rules);subrules.pop('pm_hierarchy');subrules['branch_outlets']=bound
                profile=subrules['engineering']['branch_cable_profiles']['BPE_RESEARCH']
                profile.update(profile_id='RESEARCH_BPE_'+str(bound)+'_DOWNSTREAM',max_downstream=bound,max_total=bound+1)
                subrules['routing_search']['seconds']=rules['pm_hierarchy']['seconds_per_pm']
                begin=time.monotonic();progress(dict(phase='PM_CONSTRUCT_START',bound=bound,pm=j+1,buildings=len(owned),units=subvalue['total_units']))
                district=district_catalog(c,subvalue,anchor['node'],owned,subrules)
                answer=make_survey_seed(district,seed=seed,deadline_at=hard_end-10,_full_graph=True)
                if answer['solution'] is None:raise ValueError('PM_CONSTRUCTOR:'+str(answer))
                solution=answer['solution'];progress(dict(phase='PM_SEED_PASS',bound=bound,pm=j+1,budget=answer['check']['budget']['cable_m']))
                improved=improve_full_graph(district,solution,deadline_at=min(hard_end-10,time.monotonic()+subrules['routing_search']['seconds']),
                    on_progress=lambda row:progress(dict(row,bound=bound,pm=j+1)),seed=seed)
                solution,checked,trace=improved['solution'],improved['check'],improved['trace']
                for key,load in checked['budget']['cable_loads'].items():
                    solution['cables'][key]=min((s for s in district.problem['cable_specs'] if s['capacity']>=load),key=lambda s:(s['capacity'],s['spec_id']))['spec_id']
                checked=check_facility(district.problem,solution)
                if checked['status']!='PASS':raise ValueError('PM_FINAL_ORACLE')
                rehash(district)
                result=IndependentDesignResult('GENERATED_RESEARCH_DRAFT',subvalue['input_digest'],district,solution,checked,
                    {r['id']:dict(code=r['code'],units=r['units'],status='ROOTED_CANDIDATE') for r in subvalue['premises']},
                    dict(generation_total_s=time.monotonic()-begin),trace,district.pending,settings=dict(length_only_no_money=True,backbone_variant=0,pm_hierarchy=True))
                target=case/('pm-'+str(j+1));target.mkdir()
                for name,obj in [('input.json',subvalue),('rules.json',subrules),('prices.json',prices),('catalog.json',district.to_record()),('result.json',result.to_record())]:dump(target/name,obj)
                records.append(dict(pm=j+1,units=subvalue['total_units'],cable_m=checked['budget']['cable_m'],civil_m=checked['budget']['civil_m'],pbo=len(solution['pbos']),bpe=len(solution['devices'])))
                allkeys.update(checked['budget']['selected_carriers'])
                progress(dict(phase='PM_FINAL_PASS',bound=bound,**records[-1]))
            allkeys.update(k for s in transport['segments'] for k in s['carriers'])
            from shapely.ops import unary_union
            civil=unary_union([c.geometries[k] for k in sorted(allkeys)]).length
            cable=sum(r['cable_m'] for r in records)+sum(s['length_m'] for s in transport['segments'])
            summary=dict(bound=bound,pm=records,cable_m=cable,civil_m=civil,objective_m=civil+cable,selected_carriers=sorted(allkeys))
            dump(case/'summary.json',summary);cases.append(summary);progress(dict(phase='CASE_FINAL_PASS',**summary,selected_carriers_count=len(allkeys)))
        dump(dest/'cases.json',cases);dump(dest/'selection.json',min(cases,key=lambda r:(r['objective_m'],r['bound'])))
        dump(dest/'read-audit.json',guard.report())
        if guard.denied:raise ValueError('GENERATION_IO_DENIED')
        pins={str(p.relative_to(dest)):sha(p) for p in dest.rglob('*.json') if p.name!='freeze.json'}
        frozen=dict(status='SOURCE_ONLY_TWO_PM_FROZEN',pins=pins,global_optimum_claimed=False);frozen['digest']=fingerprint(frozen)
        dump(dest/'freeze.json',frozen)


def main():
    p=argparse.ArgumentParser();p.add_argument('--input',type=Path,required=True);p.add_argument('--rules',type=Path,required=True);p.add_argument('--prices',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--seconds',type=float,default=1500);p.add_argument('--seed',type=int,default=17)
    p.add_argument('--physical-cache',type=Path);a=p.parse_args()
    a.output.mkdir(exist_ok=False)
    for name,source in [('input.json',a.input),('rules.json',a.rules),('prices.json',a.prices)]:a.output.joinpath(name).write_bytes(source.read_bytes())
    if a.physical_cache:a.output.joinpath('physical-cache.json').write_bytes(a.physical_cache.read_bytes())
    started=time.monotonic();hard_end=started+a.seconds
    proc=mp.get_context('spawn').Process(target=worker,args=(str(a.output),hard_end,a.seed));proc.start()
    while proc.is_alive() and time.monotonic()<hard_end:proc.join(timeout=1.)
    timeout=proc.is_alive()
    if timeout:proc.terminate();proc.join(5.)
    receipt=dict(worker_exitcode=proc.exitcode,hard_timeout=timeout,elapsed_s=time.monotonic()-started,hard_budget_s=a.seconds,fresh_spawn=True)
    a.output.joinpath('supervisor.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(receipt,flush=True)
    if timeout or proc.exitcode!=0 or not (a.output/'freeze.json').is_file():raise RuntimeError('PM_RUN_FAILED_PRESERVED')


if __name__=='__main__':mp.freeze_support();main()
