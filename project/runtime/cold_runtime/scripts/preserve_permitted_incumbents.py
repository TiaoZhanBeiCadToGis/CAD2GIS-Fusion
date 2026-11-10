"""Keep verified user incumbents; target only the redundant near-parallel tail."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import sys,argparse,time
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK));sys.dont_write_bytecode=True
from cad2gis.design.independent_runs import read,dump,sha


def run(parent,shared,prepared,prices_path,output,wrap_pure_length=False):
    from scripts.verify_auto_pm import frozen
    from cad2gis.scene.models import fingerprint
    from cad2gis.design.construction_alignment import catalog_from_record,free_ground
    from cad2gis.design.public_contacts import node_public_contacts
    from cad2gis.design.auto_pm import reprice_catalog
    from cad2gis.design.pm_hierarchy import rehash
    from cad2gis.design.echo.facility_optical import check_facility
    from cad2gis.design.full_graph_routing import FullGraphPaths
    from shapely.ops import unary_union
    pf=frozen(parent);sf=frozen(shared);assert sf['parent_freeze']==pf['digest'];assert read(shared.parent/'corridor-independent-verification.json')['status']=='PASS';output.mkdir(exist_ok=False)
    prices=read(prices_path);policy=read(prepared/'policy.json');registry=read(prepared/'site-registry.json');value=read(parent/'input.json');base=catalog_from_record(read(shared/'static-catalog.json'));rules=read(prepared/'source-rules.json');rules['indoor']['specifications'][0]['cost']=prices['pbo12_cost'];rules['routing_search']['objective']='KNOWN_COST_CABLE_PARETO';reprice_catalog(base,rules,prices);rehash(base)
    transport=read(shared/'transport.json');cs={r['carrier_id']:r for r in base.problem['carriers']};used={k for s in transport['segments'] for k in s['carriers']};transport['physical_tree_edges']=[dict(from_node=cs[k]['from_node'],to_node=cs[k]['to_node'],key=k,weight=cs[k]['length_m']) for k in sorted(used)]
    for n,obj in [('source-input.json',value),('policy.json',policy),('site-registry.json',registry),('cost-prices.json',prices)]:dump(output/n,obj)
    near=read(parent.parent/'nearby-carrier-audit-20261031/shared-status.json');tail=set(near['B_carriers']);cases=[]
    for bound in ([4] if wrap_pure_length else [6,4]):
        mode='COST' if bound==6 else 'LENGTH';dest=output/(mode.lower()+'-incumbent-'+str(bound));dest.mkdir();models=[];progress=[]
        for j in [1,2]:
            old=(shared if wrap_pure_length else parent)/f'downstream-{bound}/pm-{j}';c=catalog_from_record(read(old/'catalog.json'));r=read(old/'result.json')
            if not wrap_pure_length:contacts=node_public_contacts(c,free_ground(c))
            sr=read(old/'rules.json');sr['indoor']['specifications'][0]['cost']=prices['pbo12_cost'];sr['routing_search']['objective']='KNOWN_COST_CABLE_PARETO';reprice_catalog(c,sr,prices);checked=check_facility(c.problem,r['solution']);assert checked['status']=='PASS';r['check']=checked;models.append(dict(catalog=c,result=r,input=read(old/'input.json'),rules=sr))
        def measure():
            keys=set(used);lengths=Counter();rows=[];usage=Counter()
            for j,m in enumerate(models,1):
                p=m['catalog'].problem;s=m['result']['solution'];check=check_facility(p,s);assert check['status']=='PASS';aa={a['arc_id']:a for a in p['arcs']};b=check['budget'];keys.update(b['selected_carriers'])
                for a,sp in s['cables'].items():
                    if aa[a].get('kind')!='INDOOR_PASS_THROUGH':lengths[sp]+=aa[a]['length_m'];usage.update(aa[a]['carriers'])
                node=p['root'];outs=sum(aa[a]['from_node']==node for a in s['cables']);rows.append(dict(pm=j,node=node,units=m['input']['total_units'],buildings=len(m['input']['premises']),cable_m=b['cable_m'],civil_m=b['civil_m'],pbo=len(s['pbos']),bpe=len(s['devices']),distribution_outlets=outs,total_attachments=outs+sum(t['from_node']==node or t['to_node']==node for t in transport['segments'])))
            for s in transport['segments']:lengths[s['spec_id']]+=s['length_m'];usage.update(s['carriers'])
            civil=unary_union([base.geometries[k] for k in sorted(keys)]).length;cable=sum(lengths.values());opening=sum(min((t for t in policy['types'] if t['capacity']>=r['units']),key=lambda t:t['opening_cost'])['opening_cost'] for r in rows);costs=dict(civil=400*civil,cable=sum(next(s['cost'] for s in prices['cable_specs'] if s['spec_id']==sp)*n for sp,n in lengths.items()),boxes=290*sum(r['pbo'] for r in rows)+650*(sum(r['bpe'] for r in rows)+len(transport['junctions'])),pm=opening)
            return dict(pm=rows,civil_m=civil,cable_m=cable,objective_m=civil+cable,cable_m_by_spec=dict(lengths),cost_components=costs,estimate_mad_ht=1.1*sum(costs.values()),selected_carriers=sorted(keys)),usage
        initial,_=measure();original_cable=read(parent/f'downstream-{bound}/summary.json')['cable_m']
        for j,m in enumerate(models,1):
            p=m['catalog'].problem;paths=FullGraphPaths(m['catalog']);aa={a['arc_id']:a for a in p['arcs']};targets=[a for a in m['result']['solution']['cables'] if set(aa[a]['carriers'])&tail]
            for oldkey in ([] if wrap_pure_length else targets):
                before,usage=measure();arc=aa[oldkey];sp=m['result']['solution']['cables'][oldkey];rate=next(s['cost'] for s in prices['cable_specs'] if s['spec_id']==sp)
                for k in arc['carriers']:usage[k]-=1
                for alt in paths.alternatives(arc['from_node'],arc['to_node'],count=3,usage=usage,cable_rate=rate,known_cost=True):
                    if alt['arc_id']==oldkey:continue
                    trial=deepcopy(m['result']['solution']);trial['cables'].pop(oldkey);trial['cables'][alt['arc_id']]=sp
                    if check_facility(p,trial)['status']!='PASS':continue
                    previous=m['result']['solution'];m['result']['solution']=trial;after,_=measure()
                    accept=after['estimate_mad_ht']<before['estimate_mad_ht']-1e-6 and after['cable_m']<=original_cable+1e-6
                    progress.append(dict(pm=j,old_arc=oldkey,new_arc=alt['arc_id'],accepted=accept,before=before['estimate_mad_ht'],after=after['estimate_mad_ht']))
                    if accept:before=after;oldkey=alt['arc_id']
                    else:m['result']['solution']=previous
        summary,usage=measure();sites=[];assignment={};chosen={};loads={}
        for j,m in enumerate(models,1):
            node=m['catalog'].problem['root'];approved=next(s for s in registry['sites'] if s['node']==node);site={k:approved[k] for k in ['id','code','geometry','authority','source_digest']};load=m['input']['total_units'];typ=min((t for t in policy['types'] if t['capacity']>=load),key=lambda t:t['opening_cost'])['id'];sites.append(dict(site=site,node=node,type=typ,load=load));chosen[node]=typ;loads[node]=load
            assignment.update({r['id']:node for r in m['input']['premises']});m['result']['check']=check_facility(m['catalog'].problem,m['result']['solution']);rehash(m['catalog']);m['result']['catalog_digest']=m['catalog'].catalog_digest;target=dest/('pm-'+str(j));target.mkdir()
            for n,obj in [('input.json',m['input']),('rules.json',m['rules']),('prices.json',prices),('catalog.json',m['catalog'].to_record()),('result.json',m['result'])]:dump(target/n,obj)
        summary.update(status='VERIFIED_PARENT_INCUMBENT_REFINEMENT_PENDING_GATE',mode=mode,k=2,scenario_id='incumbent-'+str(bound),sites=sites,site_coordinates_from_user_confirmed_inventory=True,manual_optical_routes_used=False,seed_origin='PRIOR_VERIFIED_USER_OPTIMIZATION_INCUMBENT',cold_generation=False,screening_scope='FIXED_MANUALLY_SELECTED_SITES',targeted_tail_remaining_m=sum(base.geometries[k].length for k in tail if usage[k]>0))
        for n,obj in [('summary.json',summary),('sites.json',sites),('transport.json',transport),('static-catalog.json',base.to_record()),('assignment.json',dict(sites=chosen,assignment=assignment,loads=loads)),('targeted-refinement.json',dict(initial=initial,changes=progress))]:dump(dest/n,obj)
        cases.append(summary);print('PERMITTED_INCUMBENT_PASS',bound,summary['cable_m'],summary['civil_m'],summary['estimate_mad_ht'],flush=True)
    dump(output/'cases.json',cases);dump(output/'read-audit.json',dict(denied=[],scope='EXPLICIT_VERIFIED_PARENT_REFINEMENT_NOT_COLD_GENERATION'));f=dict(status='PERMITTED_FIXED_MANUAL_SITE_INCUMBENTS_FROZEN',parent_g45_freeze=pf['digest'],parent_shared_graph_freeze=sf['digest'],pins={str(p.relative_to(output)):sha(p) for p in output.rglob('*.json') if p.name!='freeze.json'},cold_generation=False,site_coordinates_fixed=True);f['digest']=fingerprint(f);dump(output/'freeze.json',f)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['parent','shared','prepared','prices','output']:p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--wrap-pure-length',action='store_true');a=p.parse_args();run(a.parent,a.shared,a.prepared,a.prices,a.output,a.wrap_pure_length)
