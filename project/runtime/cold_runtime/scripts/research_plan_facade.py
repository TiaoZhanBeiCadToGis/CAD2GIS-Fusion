"""Bounded, separately verified facade-installation comparison; no global solve."""
from pathlib import Path
from collections import Counter
import argparse
import json
import sys
import time

WORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORK))

from pyproj import Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform

from cad2gis.design.independent_runs import read, dump, sha
from cad2gis.design.eight_layer_output import validate_package
from cad2gis.design.facade_candidate import propose_facade_network
from cad2gis.design.facade_verify import verify_facade_network
from scripts.export_plan_facade import package_from_facade
from scripts.export_plan_ptech import _unique_support, read_source_inventory, remap_reservations


def run(base, output, mode):
    started = time.monotonic()
    target = output / mode
    target.mkdir(parents=True, exist_ok=False)
    def progress(phase, **values):
        row = dict(phase=phase, mode=mode, elapsed_s=round(time.monotonic()-started, 2), **values)
        with (target/'progress.jsonl').open('a', encoding='utf8') as stream:
            stream.write(json.dumps(row, ensure_ascii=True)+'\n')
        print(json.dumps(row, ensure_ascii=True), flush=True)
    g54 = base/'g54_ptech_complete_20261101'
    parent_path = g54/f'{mode}-final-records/design-records.json'
    physical_path = g54/f'numeric-consolidation/{mode.lower()}/physical-design.json'
    source_case = 'final-cost-balanced' if mode=='COST' else 'final-length-short'
    catalog_path = base/f'g53_plan_joint_20261101/{source_case}/static-catalog.json'
    profile_path = base/'g48_manual_site_field_convergence_20261031/final-records-04/source-field-profile.json'
    comparison_path = g54/'corrected-comparison.json'
    ledger_path = parent_path.parent/'planned-core-reservations.json'
    paths = [parent_path,physical_path,catalog_path,profile_path,comparison_path,ledger_path,
             WORK/'cad2gis/design/facade_candidate.py',WORK/'cad2gis/design/facade_verify.py',
             WORK/'scripts/export_plan_facade.py',Path(__file__)]
    pins = {str(path.resolve()):sha(path) for path in paths}
    parent, physical, catalog, profile = map(read,[parent_path,physical_path,catalog_path,profile_path])
    to_metric = Transformer.from_crs(parent['crs'], physical['metric_crs'],always_xy=True).transform
    buildings = [transform(to_metric,shape(row['geometry'])) for row in parent['layers']['IMB']]
    roofs = {str(index):shape(geometry) for index,geometry in enumerate(catalog['access_evidence']['__surface__']['roofs'])
             if any(shape(geometry).covers(point) for point in buildings)}
    immutable = {_unique_support(transform(to_metric,shape(row['geometry'])),physical['points'])
                 for layer in ('SITE','IMB') for row in parent['layers'][layer]}
    protected = {_unique_support(transform(to_metric,shape(row['geometry'])),physical['points'])
                 for row in parent['layers']['BOITE'] if row['properties']['TYPE']=='BPE'}
    dump(target/'owned-roofs.json',{key:mapping(value) for key,value in roofs.items()})
    progress('INPUTS_PINNED', roofs=len(roofs), immutable=len(immutable), protected_bpe=len(protected))
    result = propose_facade_network(physical,roofs,building_points=buildings,
                    immutable_point_ids=immutable,protected_chamber_ids=protected)
    candidate, producer_audit = result if isinstance(result,tuple) else (result,result.get('facade_audit',{}))
    dump(target/'physical-design.json',candidate)
    dump(target/'producer-audit.json',producer_audit)
    progress('CANDIDATE',counts=candidate['counts'],civil_m=candidate['civil_m'])
    proof = verify_facade_network(candidate,physical,roofs,
                     immutable_point_ids=immutable,protected_chamber_ids=protected)
    proof.update(pins={**pins,str((target/'physical-design.json').resolve()):sha(target/'physical-design.json'),
                       str((target/'owned-roofs.json').resolve()):sha(target/'owned-roofs.json')})
    dump(target/'facade-independent-verification.json',proof)
    progress('INDEPENDENT_PHYSICAL_PASS')
    package, audit = package_from_facade(parent,physical,candidate,profile,read_source_inventory(profile))
    records = target/'records'; records.mkdir()
    dump(records/'design-records.json',package)
    dump(records/'delivery-verification.json',audit)
    dump(records/'schema.json',package['schema'])
    dump(records/'field-evidence.json',package['field_evidence'])
    dump(records/'planned-core-reservations.json',remap_reservations(read(ledger_path),package,audit.get('code_map',{})))
    comparison = read(comparison_path)
    before = comparison['candidates'][mode]
    unit_prices = {1:16.,12:22.,24:28.,48:40.,72:52.,144:88.,288:160.}
    def cable_cost(rows):
        return sum((row['properties']['LONGUEUR'] or 0.)*unit_prices[row['properties']['CAPACITE']]
                   for row in rows)
    # Only the measured geometry changes. Preserve the parent's unmeasured
    # indoor allowance and other equipment prices, avoiding a false saving.
    delta_cable = cable_cost(package['layers']['CABLE'])-cable_cost(parent['layers']['CABLE'])
    components = dict(before['cost_components'])
    components.update(civil=candidate['cost']['civil_base'],ptech=candidate['cost']['technical_points'],
                      cable=components['cable']+delta_cable)
    estimate = 1.1*sum(components.values())
    line = 1.1*sum(value for key,value in components.items() if key!='pm')
    summary = dict(status='INDEPENDENTLY_VERIFIED_SIMULATION',mode=mode,
        before=before,after=dict(cost_components=components,estimate_mad_ht=estimate,
            line_excluding_pm_mad_ht=line,technical_counts=candidate['counts'],
            civil_m=candidate['civil_m'],
            cable_m=sum(row['properties']['LONGUEUR'] or 0. for row in package['layers']['CABLE'])),
        saving_mad=before['estimate_mad_ht']-estimate,
        saving_percent=100*(1-estimate/before['estimate_mad_ht']),
        manual=comparison['manual'],
        saving_vs_manual_excluding_pm_percent=100*(1-line/comparison['manual']['line_excluding_pm_mad_ht']),
        construction_grade=False,facade_permission_confirmed=False,
        facade_route_per_m=340.,facade_anchor_each=100.,prices_are_declared_competition_assumptions=True,
        indoor_unmeasured_allowances_preserved=True,global_optimum_claimed=False)
    if estimate>=before['estimate_mad_ht']-.01:
        raise ValueError('FACADE_CANDIDATE_NOT_CHEAPER')
    if any(sha(Path(path))!=digest for path,digest in pins.items()):
        raise ValueError('FACADE_INPUT_CHANGED')
    dump(target/'comparison.json',summary)
    dump(target/'source-pins.json',pins)
    progress('RECORDS_PASS', counts=validate_package(package)['counts'],saving_mad=summary['saving_mad'],
             saving_percent=summary['saving_percent'])


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('base','output'):parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--mode',choices=('COST','LENGTH'),required=True)
    args=parser.parse_args();run(args.base,args.output,args.mode)
