"""Select fresh candidates, bounded CH-only pair review, preserve every parent."""
import json,sys,shutil,time
from pathlib import Path
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.goal_well_review import review_goal_wells
from cad2gis.design.full_service_candidates import verify_and_quote
from cad2gis.design.service_roles import verify_source_roles
ROOT=WORK.parents[2]/'project/data/output/local_confidential/plugin_demo_analysis/g62_eja02_from_imb_20261102'
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def dump(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def main():
    records=[]
    for path in ROOT.glob('candidates-*/**/design-records.json'):
        p=read(path);q=read(path.parent/'verification.json')
        if q['status']=='PASS':records.append((path,p,q))
    profile=read(ROOT/'inputs-01/source-profile.json');raw=read(ROOT/'inputs-01/raw-road-catalog.json')
    selected={}
    for mode in ['COST','LENGTH']:
        allowed=[r for r in records if mode=='COST' or r[1]['goal_candidate']['mode_generated']=='LENGTH' and r[1]['goal_candidate']['guide'] in ['SPT','LENGTH_SHARE']]
        path,p,q=min(allowed,key=lambda r:(r[2]['total_mad_with_10percent'] if mode=='COST' else r[2]['length_objective_m'],str(r[0])))
        folder=ROOT/'final'/mode;folder.mkdir(parents=True,exist_ok=True)
        if (folder/'design-records.json').exists():raise FileExistsError('Preserve completed candidate')
        shutil.copy2(path,folder/'pre-well-design-records.json');shutil.copy2(path.parent/'verification.json',folder/'pre-well-verification.json')
        def progress(row):print(json.dumps({**row,'mode':mode},ensure_ascii=True),flush=True)
        print(json.dumps(dict(event='SELECTED',mode=mode,parent=str(path),cost=q['total_mad_with_10percent'],length=q['length_objective_m']),ensure_ascii=True),flush=True)
        p,audit=review_goal_wells(p,mode,raw,profile,seconds=50 if mode=='COST' else 35,maxpairs=18,on_progress=progress)
        p['project_crs']=p['crs'];p['project_name']='EJA02-MRJ02 '+mode
        p['goal_selection_provenance']=dict(mode=mode,parent=str(path),price_free=mode=='LENGTH',
            candidate_count=len(allowed),length_price_guided_seeds_excluded=mode=='LENGTH')
        q=verify_and_quote(p);roles=verify_source_roles(p,tolerance=1e-8)
        assert q['households']==804 and q['buildings']==47 and roles['status']!='FAIL'
        dump(folder/'design-records.json',p);dump(folder/'verification.json',q);dump(folder/'well-review.json',audit);dump(folder/'roles.json',roles)
        selected[mode]=dict(records=str(folder/'design-records.json'),verification=q,parent=str(path))
        print(json.dumps(dict(event='FINAL_SELECTED',mode=mode,cost=q['total_mad_with_10percent'],cable_m=q['cable_m'],civil_m=q['civil_unique_m']),ensure_ascii=True),flush=True)
    dump(ROOT/'selection.json',selected)


if __name__=='__main__':main()
