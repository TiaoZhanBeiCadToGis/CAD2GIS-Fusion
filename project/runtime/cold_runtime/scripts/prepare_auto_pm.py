"""Source-derived public contacts and PM location candidates, no old solutions."""
from pathlib import Path
import sys,json,argparse,time
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK));sys.dont_write_bytecode=True


def prepare(source,policy_path,output):
    from cad2gis.design.independent_runs import read,dump,sha
    from cad2gis.scene.models import fingerprint
    f=read(source/'freeze.json');d=f.pop('digest');assert fingerprint(f)==d
    assert all(sha(source/n)==h for n,h in f['pins'].items()) and not read(source/'read-audit.json')['denied']
    output.mkdir(exist_ok=False)
    for n in ['input.json','rules.json','prices.json','catalog.json']:(output/('source-'+n)).write_bytes((source/n).read_bytes())
    (output/'policy.json').write_bytes(policy_path.read_bytes())
    from cad2gis.design.independent_io import GenerationIOGuard
    with GenerationIOGuard(inputs=[output/('source-'+n) for n in ['input.json','rules.json','prices.json','catalog.json']]+[output/'policy.json'],output=output,code_root=WORK) as guard:
        from cad2gis.design.construction_alignment import catalog_from_record,free_ground
        from cad2gis.design.pm_hierarchy import rehash
        from cad2gis.design.public_contacts import node_public_contacts
        from cad2gis.design.auto_pm import prepare_candidates
        started=time.monotonic();c=catalog_from_record(read(output/'source-catalog.json'));policy=read(output/'policy.json')
        c.problem['arcs']=[a for a in c.problem['arcs'] if a.get('kind')=='INDOOR_PASS_THROUGH'];c.problem.pop('rooted_backbone',None)
        print('PUBLIC_CONTACT_NODING_START',flush=True);contacts=node_public_contacts(c,free_ground(c));print('PUBLIC_CONTACTS_READY',contacts['new_junctions'],flush=True)
        print('AUTO_PM_CANDIDATE_DISTANCES_START',flush=True);q=prepare_candidates(c,policy);q['routes']={i+'|'+j:keys for (i,j),keys in q['routes'].items()};rehash(c)
        dump(output/'catalog.json',c.to_record());dump(output/'candidate-paths.json',q);dump(output/'public-contacts.json',contacts);dump(output/'read-audit.json',guard.report())
        if guard.denied:raise ValueError('AUTO_PREPARE_IO_DENIED')
        freeze=dict(status='SOURCE_DERIVED_PM_CANDIDATES',parent_source_digest=d,only_nro_fixed=True,manual_pm_coordinates_read=False,pins={n:sha(output/n) for n in ['catalog.json','candidate-paths.json','public-contacts.json','read-audit.json','policy.json','source-input.json','source-rules.json','source-prices.json','source-catalog.json']})
        freeze['digest']=fingerprint(freeze);dump(output/'freeze.json',freeze)
        print('AUTO_PM_CANDIDATES_FROZEN',len(q['nodes']),q['eligible_public_footprints'],'routes',len(q['routes']),'seconds',time.monotonic()-started,flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for k in ['source','policy','output']:p.add_argument('--'+k,type=Path,required=True)
    a=p.parse_args();prepare(a.source,a.policy,a.output)
