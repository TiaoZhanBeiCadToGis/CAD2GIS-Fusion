"""Read-only intake regression over four templates and two converted networks."""
from pathlib import Path
from collections import Counter
import sys,argparse,json
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha


def run(repo,output):
    import geopandas as gpd
    from shapely.geometry import mapping
    from cad2gis.commands.adapters.survey import json_value
    from cad2gis.design.existing_network_intake import prepare_existing_network,assert_existing_assets_preserved
    from cad2gis.design.eight_layer_output import LAYERS
    sources=[]
    for name in ['Plan_de_récolement','EJA02-MRJ02','HCA02','HCA03']:sources.append((name,'SOURCE_TEMPLATE',repo/'project/data/reference/golden'/name/'Shape'))
    for name in ['Morocco','Indonesia']:sources.append((name,'CONVERTED_EXISTING_NETWORK',next((repo/'project/data/output/final'/name/'gpkg').glob('*.gpkg'))))
    reports=[];output.mkdir(exist_ok=False)
    for name,kind,source in sources:
        try:
            layers={};crs=set();pins={}
            if source.is_file():pins[str(source)]=sha(source)
            for layer in LAYERS:
                path=source/(layer+'.shp') if source.is_dir() else source
                if source.is_dir():
                    for ext in ['.shp','.shx','.dbf','.prj','.cpg']:
                        f=path.with_suffix(ext)
                        if f.is_file():pins[str(f)]=sha(f)
                frame=gpd.read_file(path,layer=None if source.is_dir() else layer);crs.add(str(frame.crs));rows=[]
                for i,r in frame.iterrows():
                    props={k:json_value(v) for k,v in r.items() if k!='geometry'};geom=None if r.geometry is None else mapping(r.geometry);rows.append(dict(properties=props,geometry=geom,native_id=str(i)))
                layers[layer]=rows
            if len(crs)!=1 or None in crs or 'None' in crs:raise ValueError('COMPLETION_CRS_MIXED_OR_UNKNOWN')
            baseline=prepare_existing_network(layers,dataset_id='existing-test:'+name,crs=next(iter(crs)),source_pins=pins,source_metadata=dict(source=str(source),kind=kind));assert_existing_assets_preserved(baseline,baseline['design_input']['network_assets']);assert all(sha(Path(p))==h for p,h in pins.items())
            target=output/name;target.mkdir();dump(target/'baseline.json',baseline);report=dict(name=name,kind=kind,status='PASS',layer_counts=baseline['source_layer_counts'],locked_existing_assets=baseline['verification']['asset_count'],source_reference_issues=len(baseline['source_reference_issues']),reference_repair_proposals=len(baseline['reference_repair_proposals']),source_upstream_representation_notes=len(baseline['source_upstream_representation_notes']),no_source_asset_or_fibre_usage_changes=True,optimization_performed=False,completion_optimizer_ready=False);dump(target/'intake-verification.json',report);reports.append(report);print(json.dumps(report,ensure_ascii=True),flush=True)
        except Exception as exc:
            report=dict(name=name,kind=kind,status='BLOCKED_SOURCE_OR_ADAPTER',error=repr(exc),optimization_performed=False);reports.append(report);print(json.dumps(report,ensure_ascii=True),flush=True)
    dump(output/'intake-test-matrix.json',dict(cases=reports,source_modifications=False,mode='NETWORK_COMPLETION',optimization_performed=False,no_from_survey_rebuild=True))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();run(a.repo,a.output)
