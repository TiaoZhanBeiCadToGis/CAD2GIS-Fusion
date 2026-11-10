"""Recheck saved solver results without rerunning the solver or changing parents."""
from pathlib import Path
from collections import Counter
import argparse,sys,shutil
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha


def finalize(source,output,run,aligned,refine_seconds=0,price_mode=None):
    from cad2gis.design.construction_alignment import catalog_from_record
    from cad2gis.design.echo.facility_optical import check_facility
    from cad2gis.design.pm_hierarchy import rehash
    from scripts.verify_auto_pm import verify_case
    from scripts.export_plan_joint import verify_source_binding,verify_minimum_cable_specs
    from shapely.ops import unary_union
    assert not output.exists();shutil.copytree(source,output)
    old_proof=output/'independent-verification.json'
    if old_proof.exists():old_proof.rename(output/'parent-independent-verification.json')
    sites=read(output/'sites.json');transport=read(output/'transport.json');summary=read(output/'summary.json')
    base=read(output/'static-catalog.json');policy=read(run/'policy.json');prices=read(run/'cost-prices.json');value=read(run/'source-input.json')
    if price_mode:
        from cad2gis.design.auto_pm import reprice_catalog
        assert price_mode=='COST';summary['parent_generation_mode']=summary['mode'];summary['mode']='COST'
        for j in (1,2):
            d=output/f'pm-{j}';c=catalog_from_record(read(d/'catalog.json'));r=read(d/'result.json');rules=read(d/'rules.json')
            rules['indoor']['specifications'][0]['cost']=prices['pbo12_cost'];rules['routing_search']['objective']='KNOWN_COST_CABLE_PARETO'
            reprice_catalog(c,rules,prices);rehash(c);r['catalog_digest']=c.catalog_digest;r['check']=check_facility(c.problem,r['solution']);assert r['check']['status']=='PASS'
            r['settings'].update(length_only_no_money=False,parent_generation_mode=summary['parent_generation_mode'],cost_coordinate_refinement=True)
            for name,obj in [('catalog',c.to_record()),('result',r),('rules',rules),('prices',prices)]:dump(d/(name+'.json'),obj)
        c=catalog_from_record(base);rules=read(output/'pm-1/rules.json');reprice_catalog(c,rules,prices);rehash(c);base=c.to_record();dump(output/'static-catalog.json',base)
    if refine_seconds:
        from cad2gis.design.joint_tree import improve_joint_tree,whole_network_score
        catalogs=[catalog_from_record(read(output/f'pm-{j}/catalog.json')) for j in (1,2)]
        results=[read(output/f'pm-{j}/result.json') for j in (1,2)]
        before_summary=dict(summary)
        for i,c in enumerate(catalogs):
            other=set(results[1-i]['check']['budget']['selected_carriers'])|{k for s in transport['segments'] for k in s['carriers']}
            cache={}
            def global_score(ch):
                return whole_network_score(c,ch,other,summary['mode'],cache=cache)
            def progress(row):
                print('GLOBAL_COORDINATE',i+1,row['operator'],round(row['cable_m'],2),row.get('accepted'),flush=True)
                with (output/'global-coordinate-progress.jsonl').open('a',encoding='utf8') as f:
                    import json
                    f.write(json.dumps(dict(pm=i+1,**row))+'\n')
            result=improve_joint_tree(c,results[i]['solution'],mode=summary['mode'],seconds=refine_seconds,passes=1,
                fixed_carriers=other,score_check=global_score,max_cable_m=results[i]['check']['budget']['cable_m'] if summary['mode']=='COST' else None,on_progress=progress)
            results[i].update(solution=result['solution'],check=result['check'])
            results[i]['search']+=result['trace'];rehash(c);results[i]['catalog_digest']=c.catalog_digest
            dump(output/f'pm-{i+1}/catalog.json',c.to_record());dump(output/f'pm-{i+1}/result.json',results[i])
        dump(output/'aggregate-before-coordinate.json',before_summary)
    lengths=Counter();keys=set();records=[]
    for j,site in enumerate(sites,1):
        d=output/('pm-'+str(j));c=catalog_from_record(read(d/'catalog.json'));r=read(d/'result.json');s=r['solution'];check=check_facility(c.problem,s);assert check['status']=='PASS'
        for key,load in check['budget']['cable_loads'].items():
            s['cables'][key]=min((sp for sp in c.problem['cable_specs'] if sp['capacity']>=load),key=lambda sp:(sp['capacity'],sp['cost'],sp['spec_id']))['spec_id']
        r['check']=check_facility(c.problem,s);assert r['check']['status']=='PASS';rehash(c);r['catalog_digest']=c.catalog_digest
        dump(d/'catalog.json',c.to_record());dump(d/'result.json',r)
        b=r['check']['budget'];aa={a['arc_id']:a for a in c.problem['arcs']};keys.update(b['selected_carriers'])
        for a,sp in s['cables'].items():
            if aa[a].get('kind')!='INDOOR_PASS_THROUGH':lengths[sp]+=aa[a]['length_m']
        node=site['node'];dist=sum(aa[a]['from_node']==node for a in s['cables']);att=dist+sum(node in {x['from_node'],x['to_node']} for x in transport['segments'])
        records.append(dict(pm=j,node=node,units=site['load'],buildings=len(read(d/'input.json')['premises']),cable_m=b['cable_m'],civil_m=b['civil_m'],pbo=len(s['pbos']),bpe=len(s['devices']),distribution_outlets=dist,total_attachments=att))
    for s in transport['segments']:keys.update(s['carriers']);lengths[s['spec_id']]+=s['length_m']
    catalog=catalog_from_record(base);civil=unary_union([catalog.geometries[k] for k in sorted(keys)]).length
    costs=dict(civil=400*civil,cable=sum(next(x['cost'] for x in prices['cable_specs'] if x['spec_id']==sp)*n for sp,n in lengths.items()),boxes=290*sum(r['pbo'] for r in records)+650*(sum(r['bpe'] for r in records)+len(transport['junctions'])),pm=sum(next(t['opening_cost'] for t in policy['types'] if t['id']==s['type']) for s in sites))
    summary.update(pm=records,civil_m=civil,cable_m=sum(lengths.values()),objective_m=civil+sum(lengths.values()),cable_m_by_spec=dict(lengths),cost_components=costs,estimate_mad_ht=1.1*sum(costs.values()),selected_carriers=sorted(keys))
    dump(output/'summary.json',summary)
    registry=aligned.parents[3]/'g47_permitted_pm_sites_20261031/formal-site-registry.json'
    proof=verify_case(output,policy,value,prices,read(aligned/'static-catalog.json'),site_registry=read(registry))
    paths=[*output.glob('*.json'),*output.glob('pm-*/*.json'),*[run/n for n in ['source-input.json','source-rules.json','source-prices.json','cost-prices.json','policy.json']],aligned/'static-catalog.json']
    paths=[p for p in paths if p.name!='independent-verification.json']
    proof.update(source_pins={str(p.resolve()):sha(p) for p in paths},parent_source_pins=read(run/'assignment-proposals.json')['source_ledger_pins'],source_geometry_aligned_parent=str(aligned),original_saved_case=str(source),original_case_pins={str(p.resolve()):sha(p) for p in source.rglob('*.json')},global_optimum_claimed=False)
    if refine_seconds:
        target='estimate_mad_ht' if summary['mode']=='COST' else 'objective_m'
        assert summary[target]<=before_summary[target]+1e-5,'AGGREGATE_COORDINATE_OBJECTIVE_INCREASED'
        proof['aggregate_coordinate_acceptance']=dict(status='PASS',objective=target,before=before_summary[target],after=summary[target],actual_other_pm_carriers_used=True,actual_global_geometry_union=True)
    verify_source_binding(output,proof);verify_minimum_cable_specs(output);dump(output/'independent-verification.json',proof)
    print('SAVED_CASE_VERIFIED',summary['mode'],summary['cable_m'],summary['civil_m'],summary['estimate_mad_ht'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['source','output','run','aligned']:p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--refine-seconds',type=float,default=0)
    p.add_argument('--price-mode',choices=['COST'])
    a=p.parse_args();finalize(a.source,a.output,a.run,a.aligned,a.refine_seconds,a.price_mode)
