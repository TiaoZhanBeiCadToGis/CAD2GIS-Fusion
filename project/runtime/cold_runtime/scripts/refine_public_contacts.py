"""Explicit public-contact refinement of an existing verified user design."""
from pathlib import Path
from copy import deepcopy
from collections import Counter
import sys,time,json,argparse
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK));sys.dont_write_bytecode=True
from cad2gis.design.independent_runs import read,dump,sha


def run(parent,output):
    from cad2gis.scene.models import fingerprint
    from cad2gis.design.construction_alignment import catalog_from_record,free_ground
    from cad2gis.design.public_contacts import node_public_contacts
    from cad2gis.design.full_graph_routing import improve_full_graph
    from cad2gis.design.echo.facility_optical import check_facility
    from cad2gis.design.pm_hierarchy import rehash
    from shapely.ops import unary_union
    f=read(parent/'freeze.json');fd=f.pop('digest');assert fingerprint(f)==fd
    assert all(sha(parent/n)==h for n,h in f['pins'].items())
    proof=read(parent.parent/'PLAN-records-02/independent-verification.json');assert proof['status']=='PASS' and proof['freeze_digest']==fd
    output.mkdir(exist_ok=True);started=time.monotonic()
    def progress(**r):
        r['elapsed_s']=time.monotonic()-started
        with (output/'progress.jsonl').open('a',encoding='utf8') as h:h.write(json.dumps(r,ensure_ascii=True)+'\n')
        print(json.dumps(r,ensure_ascii=True),flush=True)
    if (output/'static-catalog.json').exists():
        base=catalog_from_record(read(output/'static-catalog.json'));contacts=read(output/'public-contacts.json')
    else:
        base=catalog_from_record(read(parent/'static-catalog.json'));base.problem['arcs']=[];base.problem['assignments']=[];base.problem.pop('rooted_backbone',None)
        progress(phase='BASE_CONTACTS_START');contacts=node_public_contacts(base,free_ground(base));dump(output/'public-contacts.json',contacts)
    oldcs={r['carrier_id']:r for r in read(parent/'static-catalog.json')['problem']['carriers']};transport=read(parent/'transport.json')
    for s in transport['segments']:
        current=s['from_node'];keys=[]
        for key in s['carriers']:
            c=oldcs[key];parts=contacts['expansion'][key]
            if current==c['from_node']:keys.extend(parts);current=c['to_node']
            elif current==c['to_node']:keys.extend(reversed(parts));current=c['from_node']
            else:raise ValueError('CONTACT_TRANSPORT_DISCONNECTED')
        s['carriers']=keys;s['length_m']=sum(base.geometries[k].length for k in keys)
    dump(output/'transport.json',transport);rehash(base);dump(output/'static-catalog.json',base.to_record());cases=[]
    for bound in (6,4):
        case=output/('downstream-'+str(bound));case.mkdir();records=[];keys=set();lengths=Counter();loops=[]
        for j in (1,2):
            source=parent/('downstream-'+str(bound))/('pm-'+str(j));dest=case/('pm-'+str(j));dest.mkdir();c=catalog_from_record(read(source/'catalog.json'));r=read(source/'result.json')
            progress(phase='PM_CONTACTS_START',bound=bound,pm=j);q=node_public_contacts(c,free_ground(c));loops.extend(q['loop_erased_arcs']);checked=check_facility(c.problem,r['solution'])
            if checked['status']!='PASS':raise ValueError('CONTACT_INITIAL_ORACLE:'+repr(checked))
            c.problem['routing_search'].update(rounds=0,paths_per_pair=3,seconds=45.)
            improved=improve_full_graph(c,r['solution'],deadline_at=time.monotonic()+45,seed=17,on_progress=lambda row:progress(phase='REROUTE_UPDATE',bound=bound,pm=j,detail=row))
            r['solution']=improved['solution'];r['check']=check_facility(c.problem,r['solution']);r['search']=improved['trace']
            if r['check']['status']!='PASS':raise ValueError('CONTACT_FINAL_ORACLE')
            rehash(c);r['catalog_digest']=c.catalog_digest;aa={a['arc_id']:a for a in c.problem['arcs']}
            for a,sp in r['solution']['cables'].items():
                if aa[a].get('kind')!='INDOOR_PASS_THROUGH':lengths[sp]+=aa[a]['length_m']
            b=r['check']['budget'];keys.update(b['selected_carriers']);row=dict(pm=j,units=read(source/'input.json')['total_units'],cable_m=b['cable_m'],civil_m=b['civil_m'],pbo=len(r['solution']['pbos']),bpe=len(r['solution']['devices']))
            records.append(row)
            for n in ['input.json','prices.json']:(dest/n).write_bytes((source/n).read_bytes())
            rules=read(source/'rules.json');rules['routing_search'].update(rounds=0,paths_per_pair=3,seconds=45.)
            for n,obj in [('catalog.json',c.to_record()),('result.json',r),('rules.json',rules),('contacts.json',q)]:dump(dest/n,obj)
            progress(phase='PM_CONTACTS_PASS',bound=bound,**row)
        for s in transport['segments']:keys.update(s['carriers']);lengths[s['spec_id']]+=s['length_m']
        civil=unary_union([base.geometries[k] for k in sorted(keys)]).length;cable=sum(lengths.values());rates={'FO1':16,'FO12':22,'FO24':28,'FO48':40,'FO72':52,'FO144':88,'FO288':160}
        estimate=1.1*(civil*400+sum(rates[s]*n for s,n in lengths.items())+sum(r['pbo']*290+r['bpe']*650 for r in records)+650*len(transport['junctions']))
        summary=dict(bound=bound,pm=records,civil_m=civil,cable_m=cable,cable_m_by_spec=dict(lengths),objective_m=cable+civil,estimate_mad_ht=estimate,selected_carriers=sorted(keys),loop_erased_arcs=loops)
        dump(case/'summary.json',summary);cases.append(summary);progress(phase='CASE_CONTACTS_PASS',bound=bound,civil_m=civil,cable_m=cable,estimate_mad_ht=estimate)
    for n in ['input.json','rules.json','prices.json','anchors.json','assignment.json']:(output/n).write_bytes((parent/n).read_bytes())
    dump(output/'cases.json',cases);frozen=dict(status='EXISTING_USER_DESIGN_PUBLIC_CONTACT_REFINEMENT',cold_generation=False,parent_freeze=fd,pins={str(p.relative_to(output)):sha(p) for p in output.rglob('*.json') if p.name!='freeze.json'})
    frozen['digest']=fingerprint(frozen);dump(output/'freeze.json',frozen)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--parent',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();run(a.parent,a.output)
