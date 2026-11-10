"""Inventory-constrained PM cases, all allowed activation subsets, no guessed SITE."""
from pathlib import Path
import sys,argparse
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha
from scripts.verify_auto_pm import frozen,verify_case


def verify(root,output):
    prepared=root/'prepared-01';f=frozen(prepared);registry=read(prepared/'site-registry.json');policy=read(prepared/'policy.json');source=read(prepared/'source-input.json');catalog=read(prepared/'catalog.json');expected={s['id']:set(s['nodes']) for s in read(prepared/'scenarios.json')};rows=[];proofs=[]
    assert len(registry['sites'])==2 and set(expected)=={'only-A','only-B','both'}
    replay=root/'independent-prepared-replay-01';frozen(replay)
    for n in ['catalog.json','candidate-paths.json','site-registry.json','anchors.json','scenarios.json']:assert read(prepared/n)==read(replay/n),('PERMITTED_SOURCE_REPLAY',n)
    for mode in ['COST','LENGTH']:
        run=root/(mode.lower()+'-01');rf=frozen(run);assert rf['parent_preparation_digest']==f['digest'] and not read(run/'read-audit.json')['denied'];proofs.append(dict(run=run.name,freeze_digest=rf['digest']))
        cases=read(run/'cases.json');assert len(cases)==3 and {r['scenario_id'] for r in cases}==set(expected)
        for row in cases:
            case=run/(mode.lower()+'-'+row['scenario_id']);assert row==read(case/'summary.json');assert set(s['node'] for s in read(case/'sites.json'))==expected[row['scenario_id']]
            report=verify_case(case,policy,source,read(run/'cost-prices.json'),catalog,registry);report.update(scenario_id=row['scenario_id'],case=str(case),permitted_site_inventory_bound=True);rows.append(report)
    restricted=root/'prepared-two-512-02';restricted_freeze=frozen(restricted);assert restricted_freeze['parent_preparation_digest']==f['digest']
    for n in ['catalog.json','candidate-paths.json','site-registry.json']:assert read(restricted/n)==read(prepared/n)
    for mode in ['COST','LENGTH']:
        run=root/(mode.lower()+'-512-02');rf=frozen(run);assert rf['parent_preparation_digest']==restricted_freeze['digest'];proofs.append(dict(run=run.name,freeze_digest=rf['digest']))
        case=run/(mode.lower()+'-both');row=read(case/'summary.json');assert len(read(run/'cases.json'))==1 and {s['node'] for s in read(case/'sites.json')}==expected['both']
        report=verify_case(case,read(restricted/'policy.json'),source,read(run/'cost-prices.json'),catalog,registry);report.update(scenario_id='both-two-512',case=str(case),permitted_site_inventory_bound=True);rows.append(report)
    shared=root.parent/'g46_auto_pm_20261031/corridor-fixed-sites-02';shared_freeze=frozen(shared);shared_base=read(shared/'static-catalog.json');assert read(root.parent/'g46_auto_pm_20261031/corridor-independent-verification.json')['status']=='PASS'
    raw_incumbents=frozen(root/'preserved-incumbents-03')
    for name in ['accepted-cost-incumbent-05','preserved-pure-length-04']:
        run=root/name;rf=frozen(run);assert rf['parent_shared_graph_freeze']==shared_freeze['digest']
        if 'accepted' in name:assert rf['parent_experiment_freeze']==raw_incumbents['digest']
        proofs.append(dict(run=run.name,freeze_digest=rf['digest']))
        for row in read(run/'cases.json'):
            case=run/(row['mode'].lower()+'-'+row['scenario_id']);assert {s['node'] for s in read(case/'sites.json')}==expected['both']
            report=verify_case(case,policy,read(run/'source-input.json'),read(run/'cost-prices.json'),shared_base,registry);report.update(scenario_id=row['scenario_id'],case=str(case),permitted_site_inventory_bound=True,verified_parent_incumbent_retained=True,cold_generation=False);rows.append(report)
    parent=root.parent/'g46_auto_pm_20261031';old=read(parent/'prior-artifact-pins.json');assert all(sha(Path(p))==h for p,h in old.items());assert sha(parent/'自动PM选址_共沟修复与人工对比.zip')==read(root/'site-permission-policy.json')['source_g46_archive_sha256']
    workflow=read(root/'site-workflow-policy.json');assert workflow['no_automatic_site_creation_movement_replacement'] and workflow['current_selected_site_count']==2
    proof=dict(status='PASS',prepared_freeze=f['digest'],independent_permitted_source_replay_exact=True,run_freezes=proofs,cases=rows,location_subsets_exhaustive_for_quantity_studies=True,current_formal_site_count_fixed_by_human=2,formal_site_locations_manually_marked=True,allowed_location_subsets=expected,confirmed_permitted_pm_sites=2,unconfirmed_sites_in_formal_solution=False,source_pm_coordinates_used=True,manual_optical_routes_used=False,route_global_optimum_claimed=False,prior_g45_files_unchanged=len(old),prior_g46_archive_unchanged=True,permission_authority='USER_CONFIRMATION_NOT_INDEPENDENT_DOCUMENT_REVIEW')
    proof['allowed_location_subsets']={k:sorted(v) for k,v in expected.items()};dump(output,proof);print('PERMITTED_PM_INDEPENDENT_VERIFICATION_PASS',len(rows),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();verify(a.root,a.output)
