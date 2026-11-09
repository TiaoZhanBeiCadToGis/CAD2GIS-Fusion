"""Independent parent replay and final oracle for the public-contact refinement."""
from pathlib import Path
from collections import Counter
import sys,math,argparse,json
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha
from scripts.verify_auto_pm import frozen


def verify(parent,run,output):
    from cad2gis.design.construction_alignment import catalog_from_record,free_ground
    from cad2gis.design.public_contacts import node_public_contacts
    from cad2gis.design.echo.facility_optical import check_facility
    from shapely.geometry import shape
    from shapely.ops import unary_union
    pf=frozen(parent);f=frozen(run);assert f['parent_freeze']==pf['digest'];base=read(run/'static-catalog.json');geoms={n:shape(g) for n,g in base['geometries'].items()};reports=[];rates={'FO1':16,'FO12':22,'FO24':28,'FO48':40,'FO72':52,'FO144':88,'FO288':160}
    original=catalog_from_record(read(parent/'static-catalog.json'));original.problem['arcs']=[];original.problem['assignments']=[];original.problem.pop('rooted_backbone',None);contacts=node_public_contacts(original,free_ground(original))
    assert json.loads(json.dumps(original.to_record()))['geometries']==base['geometries'] and contacts==read(run/'public-contacts.json')
    transport=read(run/'transport.json')
    for bound in (4,6):
        summary=read(run/f'downstream-{bound}/summary.json');keys=set();lengths=Counter();rows=[]
        for j in (1,2):
            old=parent/f'downstream-{bound}/pm-{j}';new=run/f'downstream-{bound}/pm-{j}';c=read(new/'catalog.json');r=read(new/'result.json');replay=catalog_from_record(read(old/'catalog.json'));q=node_public_contacts(replay,free_ground(replay))
            assert q==read(new/'contacts.json') and json.loads(json.dumps(replay.to_record()))['geometries']==c['geometries'] and replay.problem['carriers']==c['problem']['carriers'],'CONTACT_REPLAY'
            assert read(new/'input.json')==read(old/'input.json') and read(new/'prices.json')==read(old/'prices.json')
            check=check_facility(c['problem'],r['solution']);assert check['status']=='PASS' and check==r['check'];aa={a['arc_id']:a for a in c['problem']['arcs']};b=check['budget'];keys.update(b['selected_carriers'])
            for a,sp in r['solution']['cables'].items():
                if aa[a].get('kind')!='INDOOR_PASS_THROUGH':lengths[sp]+=aa[a]['length_m']
            rows.append(dict(pm=j,units=read(new/'input.json')['total_units'],cable_m=b['cable_m'],civil_m=b['civil_m'],pbo=len(r['solution']['pbos']),bpe=len(r['solution']['devices'])))
        for s in transport['segments']:keys.update(s['carriers']);lengths[s['spec_id']]+=s['length_m']
        cable=sum(lengths.values());civil=unary_union([geoms[k] for k in sorted(keys)]).length;estimate=1.1*(400*civil+sum(rates[s]*n for s,n in lengths.items())+sum(r['pbo']*290+r['bpe']*650 for r in rows)+650*len(transport['junctions']))
        assert summary['pm']==rows and math.isclose(cable,summary['cable_m'],abs_tol=1e-6) and math.isclose(civil,summary['civil_m'],abs_tol=1e-6) and math.isclose(estimate,summary['estimate_mad_ht'],abs_tol=1e-5)
        assert sorted(keys)==summary['selected_carriers'];reports.append(dict(bound=bound,status='PASS',civil_m=civil,cable_m=cable,estimate_mad_ht=estimate))
    old=read(run.parent/'prior-artifact-pins.json');assert all(sha(Path(p))==h for p,h in old.items())
    dump(output,dict(status='PASS',parent_freeze=pf['digest'],freeze_digest=f['digest'],public_contact_replay_exact=True,all_final_routes_canonical=True,cold_generation=False,prior_files_unchanged=len(old),cases=reports));print('PUBLIC_CONTACT_INDEPENDENT_REPLAY_PASS',flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    for n in ['parent','run','output']:p.add_argument('--'+n,type=Path,required=True)
    a=p.parse_args();verify(a.parent,a.run,a.output)
