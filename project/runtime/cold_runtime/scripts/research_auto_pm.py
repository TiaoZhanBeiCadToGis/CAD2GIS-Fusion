"""Source-only finite-site PM study with complete routed candidates."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import sys,json,time,argparse,traceback,uuid,math
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK));sys.dont_write_bytecode=True
from cad2gis.design.independent_runs import read,dump,sha


def run(prepared,cost_prices,output,counts=None,modes=None):
    from cad2gis.scene.models import fingerprint
    from cad2gis.design.independent_io import GenerationIOGuard
    f=read(prepared/'freeze.json');d=f.pop('digest');assert fingerprint(f)==d
    assert all(sha(prepared/n)==h for n,h in f['pins'].items())
    output.mkdir(exist_ok=False)
    for n in ['catalog.json','candidate-paths.json','policy.json','source-input.json','source-rules.json','source-prices.json']:(output/n).write_bytes((prepared/n).read_bytes())
    for n in ['site-registry.json','scenarios.json']:
        if (prepared/n).is_file():(output/n).write_bytes((prepared/n).read_bytes())
    (output/'cost-prices.json').write_bytes(cost_prices.read_bytes())
    dump(output/'run-settings.json',dict(counts=counts,modes=modes,source_code_sha256=sha(Path(__file__))))
    with GenerationIOGuard(inputs=list(output.glob('*.json')),output=output,code_root=WORK) as guard:
        from cad2gis.design.construction_alignment import catalog_from_record
        from cad2gis.design.auto_pm import solve_site_assignment,reprice_catalog,multi_pm_transport
        from cad2gis.design.pm_hierarchy import district_catalog,sub_input,rehash
        from cad2gis.design.independent_design import make_survey_seed,IndependentDesignResult
        from cad2gis.design.full_graph_routing import improve_full_graph
        from cad2gis.design.echo.facility_optical import check_facility
        from shapely.ops import transform,unary_union
        from shapely.geometry import mapping
        from pyproj import Transformer
        start=time.monotonic()
        def progress(**row):
            row['elapsed_s']=time.monotonic()-start
            with (output/'progress.jsonl').open('a',encoding='utf8') as h:h.write(json.dumps(row,ensure_ascii=True)+'\n')
            print(json.dumps(row,ensure_ascii=True),flush=True)
        raw=read(output/'catalog.json');q=read(output/'candidate-paths.json');policy=read(output/'policy.json');value=read(output/'source-input.json');rules=read(output/'source-rules.json');prices=read(output/'cost-prices.json')
        registry=read(output/'site-registry.json') if (output/'site-registry.json').is_file() else None
        scenarios=read(output/'scenarios.json') if registry else [dict(id=str(k),k=k,nodes=q['nodes']) for k in policy['pm_count_cases']]
        if counts:scenarios=[s for s in scenarios if s['k'] in counts]
        demands={i:r['units'] for i,r in raw['demand_index'].items() if r['units']};cs={r['carrier_id']:r for r in raw['problem']['carriers']}
        routes={tuple(k.split('|')):v for k,v in q['routes'].items()};rates={i:min((s for s in prices['cable_specs'] if s['capacity']>=n),key=lambda s:s['capacity'])['cost'] for i,n in demands.items()}
        cases=[]
        for mode in modes or policy['modes']:
            for scenario in scenarios:
                k=scenario['k'];dest=output/(mode.lower()+'-'+scenario['id']);dest.mkdir();progress(phase='PM_SCREENING_START',mode=mode,k=k,scenario=scenario['id'])
                try:
                    choice=solve_site_assignment(demands,scenario['nodes'],q['distances'],policy['types'],k=k,mode=mode,seconds=policy['screening_seconds'],routes=routes,carriers=cs,root_routes=q['root_routes'],root_distances=q['root_distances'],cable_rates=rates)
                    dump(dest/'screening.json',choice)
                    if choice['status']!='FEASIBLE':cases.append(dict(mode=mode,k=k,status=choice['status']));continue
                    if mode=='LENGTH':choice['sites']={n:min((t for t in policy['types'] if t['capacity']>=choice['loads'][n]),key=lambda t:(t['capacity'],t['id']))['id'] for n in choice['sites']}
                    dump(dest/'assignment.json',choice);progress(phase='PM_SITES_SELECTED',mode=mode,k=k,loads=choice['loads'])
                    c=catalog_from_record(raw);sr=deepcopy(rules);sp=prices if mode=='COST' else read(output/'source-prices.json')
                    sr['indoor']['specifications'][0]['cost']=sp['pbo12_cost'];sr['routing_search']['objective']='KNOWN_COST_CABLE_PARETO' if mode=='COST' else 'TOTAL_SEARCH_SCORE';sr['routing_search']['seconds']=policy['routing_seconds_per_pm']
                    reprice_catalog(c,sr,sp);pmnodes=sorted(choice['sites']);c.problem['branches']=[n for n in c.problem['branches'] if n not in pmnodes]
                    transport=multi_pm_transport(c,pmnodes,choice['loads'],policy);dump(dest/'transport.json',transport)
                    rehash(c);dump(dest/'static-catalog.json',c.to_record());records=[];keys=set();lengths=Counter();sites=[]
                    tf=Transformer.from_crs(c.metric_crs,value['crs'],always_xy=True)
                    for j,node in enumerate(pmnodes,1):
                        site=dict(id=str(uuid.uuid5(uuid.NAMESPACE_URL,'cad2gis:auto-pm:'+node)),code='PM-AUTO-'+str(j),geometry=mapping(transform(tf.transform,c.points[node])),authority='RESEARCH_ASSUMED_KNOWN_SITE',source_digest=fingerprint([node,policy]))
                        if registry:
                            approved=next(s for s in registry['sites'] if s['node']==node)
                            site={key:deepcopy(approved[key]) for key in ['id','code','geometry','authority','source_digest']}
                        sites.append(dict(site=site,node=node,type=choice['sites'][node],load=choice['loads'][node]))
                        owned={i for i,n in choice['assignment'].items() if n==node};sv=sub_input(value,site,owned);begin=time.monotonic();progress(phase='PM_ROUTING_START',mode=mode,k=k,pm=j,buildings=len(owned),units=sv['total_units'])
                        district=district_catalog(c,sv,node,owned,sr)
                        answer=make_survey_seed(district,seed=17,deadline_at=time.monotonic()+180,_full_graph=True,_shortest_routes=True)
                        if answer['solution'] is None:raise ValueError('AUTO_PM_CONSTRUCTOR:'+str(answer))
                        progress(phase='PM_SEED_PASS',mode=mode,k=k,pm=j,cable_m=answer['check']['budget']['cable_m'])
                        improved=improve_full_graph(district,answer['solution'],deadline_at=time.monotonic()+policy['routing_seconds_per_pm'],seed=17,on_progress=lambda r:progress(phase='ROUTING_UPDATE',mode=mode,k=k,pm=j,detail=r))
                        sol=improved['solution'];checked=improved['check']
                        for a,load in checked['budget']['cable_loads'].items():sol['cables'][a]=min((s for s in district.problem['cable_specs'] if s['capacity']>=load),key=lambda s:(s['capacity'],s['spec_id']))['spec_id']
                        checked=check_facility(district.problem,sol)
                        if checked['status']!='PASS':raise ValueError('AUTO_PM_CANONICAL_CHECK')
                        aa={a['arc_id']:a for a in district.problem['arcs']};outs=sum(aa[a]['from_node']==node for a in sol['cables']);ins=sum(s['to_node']==node for s in transport['segments']);transouts=sum(s['from_node']==node for s in transport['segments'])
                        if ins!=1 or outs>policy['distribution_outlets'] or ins+outs+transouts>policy['max_total_attachments']:raise ValueError('AUTO_PM_GLOBAL_PORTS')
                        for a,spec in sol['cables'].items():
                            if aa[a].get('kind')!='INDOOR_PASS_THROUGH':lengths[spec]+=aa[a]['length_m']
                        rehash(district);result=IndependentDesignResult('GENERATED_RESEARCH_DRAFT',sv['input_digest'],district,sol,checked,{r['id']:dict(code=r['code'],units=r['units'],status='ROOTED_CANDIDATE') for r in sv['premises']},dict(generation_total_s=time.monotonic()-begin),improved['trace'],district.pending,settings=dict(auto_pm=True,length_only_no_money=mode=='LENGTH'))
                        target=dest/('pm-'+str(j));target.mkdir()
                        for n,obj in [('input.json',sv),('rules.json',sr),('prices.json',sp),('catalog.json',district.to_record()),('result.json',result.to_record())]:dump(target/n,obj)
                        row=dict(pm=j,node=node,units=sv['total_units'],buildings=len(owned),cable_m=checked['budget']['cable_m'],civil_m=checked['budget']['civil_m'],pbo=len(sol['pbos']),bpe=len(sol['devices']),distribution_outlets=outs,total_attachments=ins+outs+transouts)
                        records.append(row);keys.update(checked['budget']['selected_carriers']);progress(phase='PM_ROUTING_PASS',mode=mode,k=k,**row)
                    for s in transport['segments']:keys.update(s['carriers']);lengths[s['spec_id']]+=s['length_m']
                    civil=unary_union([c.geometries[n] for n in sorted(keys)]).length;cable=sum(lengths.values());opening=sum(next(t['opening_cost'] for t in policy['types'] if t['id']==choice['sites'][n]) for n in pmnodes)
                    costs=dict(civil=400*civil,cable=sum(next(s['cost'] for s in prices['cable_specs'] if s['spec_id']==spec)*length for spec,length in lengths.items()),boxes=290*sum(r['pbo'] for r in records)+650*(sum(r['bpe'] for r in records)+len(transport['junctions'])),pm=opening)
                    summary=dict(status='ROUTED_CANONICAL_PASS_PENDING_INDEPENDENT_VERIFICATION',mode=mode,k=k,scenario_id=scenario['id'],pm=records,sites=sites,civil_m=civil,cable_m=cable,objective_m=civil+cable,cable_m_by_spec=dict(lengths),cost_components=costs,estimate_mad_ht=1.1*sum(costs.values()),selected_carriers=sorted(keys),screening_scope=choice['scope'],manual_pm_coordinates_used=bool(registry),site_coordinates_from_user_confirmed_inventory=bool(registry),manual_optical_routes_used=False)
                    dump(dest/'sites.json',sites);dump(dest/'summary.json',summary);cases.append(summary);progress(phase='CASE_ROUTED',mode=mode,k=k,civil_m=civil,cable_m=cable,estimate_mad_ht=summary['estimate_mad_ht'])
                except Exception as exc:
                    dump(dest/'failure.json',dict(error=repr(exc),traceback=traceback.format_exc()));cases.append(dict(mode=mode,k=k,status='FAILED_PRESERVED',error=repr(exc)));progress(phase='CASE_FAILED',mode=mode,k=k,error=repr(exc))
                dump(output/'cases.json',cases)
        selections={mode:min((r for r in cases if r['mode']==mode and 'summary' not in r and 'estimate_mad_ht' in r),key=lambda r:r['estimate_mad_ht'] if mode=='COST' else r['objective_m']) for mode in policy['modes'] if any('estimate_mad_ht' in r and r['mode']==mode for r in cases)}
        dump(output/'selection.json',selections);dump(output/'read-audit.json',guard.report())
        if guard.denied:raise ValueError('AUTO_PM_IO_DENIED')
        freeze=dict(status='PERMITTED_SITE_PM_STUDY_FROZEN' if registry else 'SOURCE_ONLY_AUTO_PM_STUDY_FROZEN',parent_preparation_digest=d,pins={str(p.relative_to(output)):sha(p) for p in output.rglob('*.json') if p.name!='freeze.json'},manual_pm_coordinates_used=bool(registry),manual_optical_routes_used=False,full_network_global_optimum_claimed=False)
        freeze['digest']=fingerprint(freeze);dump(output/'freeze.json',freeze);progress(phase='STUDY_FROZEN',selected={m:r['k'] for m,r in selections.items()})


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['prepared','cost-prices','output']:p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--counts',type=int,nargs='+');p.add_argument('--modes',nargs='+',choices=['COST','LENGTH'])
    a=p.parse_args();run(a.prepared,a.cost_prices,a.output,a.counts,a.modes)
