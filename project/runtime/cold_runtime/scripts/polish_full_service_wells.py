"""Re-evaluate the approved well-only 8m/5m review on full-service records."""
from copy import deepcopy
import json
from pathlib import Path
import sys

WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from pyproj import Transformer
from shapely.geometry import shape,mapping
from shapely.ops import transform
from cad2gis.design.full_service_candidates import verify_and_quote
from cad2gis.design.shared_well_optimization import optimize_shared_wells,package_from_shared_wells
from scripts.investigate_plan_service import dump,sha


def run(root):
    read=lambda p:json.loads(p.read_text(encoding='utf8'));repo=WORK.parents[2]
    base=repo/'project/data/output/local_confidential/plugin_demo_analysis'
    surface=read(base/'g56_constructible_20261101/alignment/COST/static-catalog.json')['access_evidence']['__surface__']
    profile=read(base/'g48_manual_site_field_convergence_20261031/final-records-04/source-field-profile.json')
    result={}
    for mode in ['COST','LENGTH']:
        parent_path=root/'attempt04'/mode/'design-records.json';p=read(parent_path);before=verify_and_quote(p)
        tf=Transformer.from_crs(p['crs'],'EPSG:32629',always_xy=True).transform
        model=lambda c:'G58:'+c
        points={model(r['properties']['CODE']):dict(type=r['properties']['TYPE'],geometry=mapping(transform(tf,shape(r['geometry'])))) for r in p['layers']['PTECH']}
        links=[dict(link_id=model(r['properties']['CODE']),from_id=model(r['properties']['ORIGINE']),to_id=model(r['properties']['EXTREMITE']),
                    geometry=mapping(transform(tf,shape(r['geometry']))),length_m=transform(tf,shape(r['geometry'])).length,
                    source_carriers=[dict(parent_code=r['properties']['CODE'])]) for r in p['layers']['INFRASTRUCTURE']]
        physical=dict(status='PASS',points=points,links=links,metric_crs='EPSG:32629',policy=dict(max_span_m=100.),
            counts=deepcopy(p['physical_design']['counts']),civil_m=before['civil_unique_m'],cost=deepcopy(p['physical_design']['cost']),optical_splices_created=False)
        target=root/'final'/mode;target.mkdir(parents=True,exist_ok=False)
        print(json.dumps(dict(phase='FULL_SERVICE_WELL_REVIEW_START',mode=mode,max_span=max(r['length_m'] for r in links))),flush=True)
        try:
            candidate,audit=optimize_shared_wells(physical,p,roofs=surface['roofs'],pavement=surface['pavement'],mode=mode,
                max_distance_m=8.,priority_distance_m=5.,fixed_costs={k:before['cost_components'][k] for k in ['boxes','pm']})
            package,export=package_from_shared_wells(p,physical,candidate,profile)
            quote=verify_and_quote(package)
            objective=lambda q:(q['total_mad_with_10percent'],q['length_objective_m']) if mode=='COST' else (q['length_objective_m'],q['pbo_ports'],q['pbo_count'])
            if objective(quote)>objective(before):raise ValueError('FULL_SERVICE_POLISH_OBJECTIVE_WORSE')
            dump(target/'well-review.json',audit);dump(target/'well-package-export.json',export)
            package['full_service_contract']['verified_quote']=deepcopy(quote)
        except Exception as error:
            package=p;quote=before;dump(target/'well-review-rejection.json',dict(error=str(error),verified_parent_retained=True))
        dump(target/'design-records.json',package);dump(target/'verification.json',quote)
        # Preserve both building and initial noding decisions with the final.
        dump(target/'choices.json',read(root/'attempt04'/mode/'choices.json'))
        result[mode]=dict(quote=quote,records=str(target/'design-records.json'),parent_sha256=sha(parent_path))
        print(json.dumps(dict(phase='FULL_SERVICE_FINAL_SAVED',mode=mode,cable_m=quote['cable_m'],cost=quote['total_mad_with_10percent'],chambers=quote['ptech_types'].get('CHAMBRE'))),flush=True)
    dump(root/'final/selection.json',result)


if __name__=='__main__':run(Path(sys.argv[1]).resolve())
