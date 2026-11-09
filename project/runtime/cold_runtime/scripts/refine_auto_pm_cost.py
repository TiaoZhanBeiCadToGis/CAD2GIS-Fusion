"""Price and improve a frozen, independently generated geometric PM candidate."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import sys,time,argparse,json
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK));sys.dont_write_bytecode=True
from cad2gis.design.independent_runs import read,dump,sha


def run(parent,output):
    from scripts.verify_auto_pm import frozen
    from cad2gis.design.construction_alignment import catalog_from_record
    from cad2gis.design.auto_pm import reprice_catalog
    from cad2gis.design.pm_hierarchy import rehash
    from cad2gis.design.full_graph_routing import improve_full_graph
    from cad2gis.design.echo.facility_optical import check_facility
    from cad2gis.scene.models import fingerprint
    from cad2gis.design.independent_io import GenerationIOGuard
    from shapely.ops import unary_union
    pf=frozen(parent.parent);output.mkdir(exist_ok=False)
    for n in ['source-input.json','source-rules.json','source-prices.json','policy.json','cost-prices.json','catalog.json','candidate-paths.json']:(output/n).write_bytes((parent.parent/n).read_bytes())
    bundle=dict(parent_auto_freeze=pf['digest'],summary=read(parent/'summary.json'),assignment=read(parent/'assignment.json'),sites=read(parent/'sites.json'),transport=read(parent/'transport.json'),static_catalog=read(parent/'static-catalog.json'),models=[{n:read(d/(n+'.json')) for n in ['input','rules','catalog','result']} for d in sorted(parent.glob('pm-*'))])
    dump(output/'source-candidate-bundle.json',bundle)
    with GenerationIOGuard(inputs=[p for p in output.glob('*.json')],output=output,code_root=WORK) as guard:
        started=time.monotonic();bundle=read(output/'source-candidate-bundle.json');prices=read(output/'cost-prices.json');policy=read(output/'policy.json');k=bundle['summary']['k'];case=output/('cost-'+str(k));case.mkdir();keys=set();lengths=Counter();records=[]
        def progress(**r):
            r['elapsed_s']=time.monotonic()-started
            with (output/'progress.jsonl').open('a',encoding='utf8') as h:h.write(json.dumps(r,ensure_ascii=True)+'\n')
            print(json.dumps(r,ensure_ascii=True),flush=True)
        for j,model in enumerate(bundle['models'],1):
            c=catalog_from_record(model['catalog']);rules=model['rules'];rules['indoor']['specifications'][0]['cost']=prices['pbo12_cost'];rules['routing_search']['objective']='KNOWN_COST_CABLE_PARETO';reprice_catalog(c,rules,prices);before=check_facility(c.problem,model['result']['solution']);assert before['status']=='PASS';progress(phase='COST_PORTFOLIO_REFINEMENT_START',pm=j,cable_m=before['budget']['cable_m'])
            improved=improve_full_graph(c,model['result']['solution'],deadline_at=time.monotonic()+25,seed=17,on_progress=lambda r:progress(phase='COST_PORTFOLIO_UPDATE',pm=j,detail=r));r=deepcopy(model['result']);r.update(solution=improved['solution'],check=improved['check'],search=improved['trace'],settings=dict(auto_pm=True,length_only_no_money=False,seed_origin='FROZEN_SOURCE_ONLY_GEOMETRIC_CANDIDATE'))
            assert r['check']['status']=='PASS' and r['check']['budget']['cable_m']<=before['budget']['cable_m']+1e-6
            rehash(c);r['catalog_digest']=c.catalog_digest;aa={a['arc_id']:a for a in c.problem['arcs']};b=r['check']['budget'];keys.update(b['selected_carriers']);row=deepcopy(bundle['summary']['pm'][j-1]);row.update(cable_m=b['cable_m'],civil_m=b['civil_m'],pbo=len(r['solution']['pbos']),bpe=len(r['solution']['devices']))
            node=row['node'];row['distribution_outlets']=sum(aa[a]['from_node']==node for a in r['solution']['cables']);row['total_attachments']=row['distribution_outlets']+sum(s['to_node']==node or s['from_node']==node for s in bundle['transport']['segments']);records.append(row)
            for a,sp in r['solution']['cables'].items():
                if aa[a].get('kind')!='INDOOR_PASS_THROUGH':lengths[sp]+=aa[a]['length_m']
            dest=case/('pm-'+str(j));dest.mkdir()
            for n,obj in [('input',model['input']),('rules',rules),('prices',prices),('catalog',c.to_record()),('result',r)]:dump(dest/(n+'.json'),obj)
            progress(phase='COST_PORTFOLIO_PM_PASS',**row)
        base=catalog_from_record(bundle['static_catalog']);rules=read(output/'source-rules.json');rules['indoor']['specifications'][0]['cost']=prices['pbo12_cost'];rules['routing_search']['objective']='KNOWN_COST_CABLE_PARETO';reprice_catalog(base,rules,prices);rehash(base)
        for s in bundle['transport']['segments']:keys.update(s['carriers']);lengths[s['spec_id']]+=s['length_m']
        civil=unary_union([base.geometries[key] for key in sorted(keys)]).length;cable=sum(lengths.values());opening=bundle['summary']['cost_components']['pm'];costs=dict(civil=400*civil,cable=sum(next(s['cost'] for s in prices['cable_specs'] if s['spec_id']==sp)*n for sp,n in lengths.items()),boxes=290*sum(r['pbo'] for r in records)+650*(sum(r['bpe'] for r in records)+len(bundle['transport']['junctions'])),pm=opening)
        summary=deepcopy(bundle['summary']);summary.update(mode='COST',pm=records,civil_m=civil,cable_m=cable,objective_m=civil+cable,cable_m_by_spec=dict(lengths),cost_components=costs,estimate_mad_ht=1.1*sum(costs.values()),selected_carriers=sorted(keys),seed_origin='FROZEN_SOURCE_ONLY_GEOMETRIC_CANDIDATE')
        for n,obj in [('summary.json',summary),('assignment.json',bundle['assignment']),('sites.json',bundle['sites']),('transport.json',bundle['transport']),('static-catalog.json',base.to_record())]:dump(case/n,obj)
        dump(output/'cases.json',[summary]);dump(output/'selection.json',dict(COST=summary));dump(output/'read-audit.json',guard.report());assert not guard.denied
        f=dict(status='SOURCE_ONLY_AUTO_PM_COST_PORTFOLIO_REFINEMENT_FROZEN',parent_preparation_digest=pf['parent_preparation_digest'],parent_auto_freeze=pf['digest'],pins={str(p.relative_to(output)):sha(p) for p in output.rglob('*.json') if p.name!='freeze.json'},manual_pm_coordinates_used=False,cold_generation=False,full_network_global_optimum_claimed=False)
        f['digest']=fingerprint(f);dump(output/'freeze.json',f);progress(phase='COST_PORTFOLIO_FROZEN',civil_m=civil,cable_m=cable,estimate_mad_ht=summary['estimate_mad_ht'])


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--parent',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();run(a.parent,a.output)
