"""Final reviewed package transaction; preserve all intermediate goal stages."""
from copy import deepcopy
import argparse
import json
from pathlib import Path
import sys

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.goal_well_review import review_goal_wells
from cad2gis.design.building_address_derivation import derive_building_addresses
from cad2gis.design.full_service_candidates import verify_and_quote
from cad2gis.design.service_roles import verify_source_roles
from scripts.investigate_plan_service import dump,sha


def run(repo,root,layout):
    base=repo/'project/data/output/local_confidential/plugin_demo_analysis';read=lambda p:json.loads(p.read_text(encoding='utf8'))
    raw=read(base/'g56_constructible_20261101/alignment/LENGTH/static-catalog.json');profile=read(base/'g48_manual_site_field_convergence_20261031/final-records-04/source-field-profile.json')
    output=root/('final' if layout=='CAPACITY_RISER' else 'source-preserving')
    for mode in ['COST','LENGTH']:
        parent=root/'selected-02'/layout/mode/'design-records.json';p=read(parent)
        target=output/mode;target.mkdir(parents=True,exist_ok=False)
        if mode=='LENGTH':
            p,review=review_goal_wells(p,mode,raw,profile,seconds=90.,maxpairs=60,
                on_progress=lambda r:print(json.dumps(dict(r,layout=layout,mode=mode),ensure_ascii=True),flush=True))
            dump(target/'closing-well-review.json',review)
        before=verify_and_quote(p);p,addresses=derive_building_addresses(p,profile);q=verify_and_quote(p)
        if q['cost_components']!=before['cost_components'] or q['cable_m']!=before['cable_m']:raise ValueError('ADDRESS_PASS_CHANGED_QUANTITIES')
        roles=verify_source_roles(p,tolerance=1e-8)
        if roles['errors']:raise ValueError('FINAL_SOURCE_ROLE_CONTRACT')
        p['full_service_contract']['verified_quote']=deepcopy(q)
        p['goal_delivery']=dict(layout=layout,objective=mode,parent_path=str(parent),parent_sha256=sha(parent),
            pure_length_price_free=mode=='LENGTH',source_and_old_deliveries_preserved=True,
            whole_building_riser_model_is_conditional=layout=='CAPACITY_RISER',official_acceptance=False)
        dump(target/'design-records.json',p);dump(target/'verification.json',q);dump(target/'address-derivation.json',addresses);dump(target/'roles.json',roles)
        print(json.dumps(dict(phase='FINAL_LAYOUT_SAVED',layout=layout,mode=mode,cable_m=q['cable_m'],civil_m=q['civil_unique_m'],cost=q['total_mad_with_10percent'],missing=q['mandatory_missing_count']),ensure_ascii=True),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--root',type=Path,required=True);p.add_argument('--layout',required=True)
    a=p.parse_args();run(a.repo,a.root,a.layout)
