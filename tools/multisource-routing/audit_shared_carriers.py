"""Inspect delivered carrier associations; never infer sharing from proximity."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform, unary_union


def audit(package):
    project=Transformer.from_crs(package['crs'],'EPSG:32629',always_xy=True).transform
    infra={r['properties']['CODE']:r for r in package['layers']['INFRASTRUCTURE']}
    cables={r['properties']['CODE']:r for r in package['layers']['CABLE']}
    geometry={code:transform(project,shape(row['geometry'])) for code,row in infra.items()}
    refs=defaultdict(set);paths=defaultdict(list);bad=[];pairs=set();duplicates=[]
    for row in package['relationships']['cable_infrastructure']:
        cable,carrier=row['cable_code'],row['infrastructure_code']
        if cable not in cables or carrier not in infra:
            bad.append(row);continue
        pair=(cable,carrier)
        if pair in pairs:duplicates.append(row)
        pairs.add(pair);refs[carrier].add(cable);paths[cable].append((row['order'],carrier))
    coverage=[]
    for code,row in cables.items():
        line=transform(project,shape(row['geometry']))
        carriers=[geometry[c] for _,c in sorted(paths[code])]
        # One millimetre is numerical reprojection tolerance, not a design allowance.
        missing=line.difference(unary_union(carriers).buffer(.001)).length if carriers else line.length
        if missing>.001:coverage.append(dict(cable=code,uncovered_m=missing,carrier_count=len(carriers)))
    groups={}
    for name,codes in [('ALL',list(infra)),('OUTDOOR_UNDERGROUND',[c for c,r in infra.items() if r['properties']['TYPE']=='SOUTERRAIN']),
                       ('INDOOR',[c for c,r in infra.items() if r['properties']['TYPE']=='COLONNE MONTANTE'])]:
        shared=[c for c in codes if len(refs[c])>=2]
        total=sum(geometry[c].length for c in codes);unique=unary_union([geometry[c] for c in codes]).length
        groups[name]=dict(infrastructure_count=len(codes),geometry_sum_m=total,unique_geometry_m=unique,
            overlap_excess_m=max(0,total-unique),shared_carrier_count=len(shared),
            shared_carrier_unique_m=unary_union([geometry[c] for c in shared]).length,
            max_cables_on_one_carrier=max((len(refs[c]) for c in codes),default=0),
            carrier_use_histogram={str(n):sum(len(refs[c])==n for c in codes) for n in sorted({len(refs[c]) for c in codes})})
    return dict(status='PASS' if not bad and not coverage and not duplicates else 'REVIEW',
        basis='EXPLICIT_CABLE_INFRASTRUCTURE_ASSOCIATIONS_AND_METRIC_GEOMETRY',crs='EPSG:32629',
        nearby_parallel_lines_inferred_shared=False,relationship_count=len(pairs),
        missing_references=bad,duplicate_associations=duplicates,carrier_coverage_failures=coverage,groups=groups,
        shared_carriers=[dict(infrastructure=c,cables=sorted(refs[c]),length_m=geometry[c].length) for c in infra if len(refs[c])>=2])


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('job');args=parser.parse_args();job=Path(args.job)
    results={}
    for mode in ['COST','LENGTH']:
        folder=job/'solve/delivery'/mode
        results[mode]=audit(json.loads((folder/'design-records.json').read_text('utf8')))
        account=json.loads((folder/'accounting.json').read_text('utf8'))
        results[mode]['quoted_civil_unique_m']=account['civil_unique_m']
        results[mode]['quote_geometry_difference_m']=account['civil_unique_m']-results[mode]['groups']['ALL']['unique_geometry_m']
    destination=job/'shared-carrier-audit.json';destination.write_text(json.dumps(results,ensure_ascii=False,indent=2),'utf8')
    print(json.dumps({mode:{k:v for k,v in row.items() if k!='shared_carriers'} for mode,row in results.items()},ensure_ascii=False,indent=2))
