"""Read-only comparison of manual templates and fixed-site design attributes."""
from pathlib import Path
import sys,argparse,json
from collections import Counter
WORK=Path(__file__).resolve().parents[1];sys.path.insert(0,str(WORK))
from cad2gis.design.independent_runs import read,dump,sha


def audit(repo,output):
    import geopandas as gpd
    from cad2gis.design.eight_layer_output import load_schema,normalise_properties
    schema=load_schema();base=repo/'project/data/output/local_confidential/plugin_demo_analysis';pins=read(base/'g40_full_graph_20261030/comparison.json')['manual_pins'];manual=next(Path(p).parent for p in pins if p.endswith('SITE.shp'))
    out=dict(schema_counts={k:len(v) for k,v in schema.items()},manual_source=str(manual),manual_layers={},template_families={},design_before={})
    for layer in schema:
        path=manual/(layer+'.shp')
        if not path.is_file():out['manual_layers'][layer]=dict(absence='SOURCE_LAYER_NOT_FOUND');continue
        frame=gpd.read_file(path);rows=[]
        for _,r in frame.iterrows():
            props=normalise_properties({k:None if v is None or str(v)=='nan' else v.item() if hasattr(v,'item') else v for k,v in r.items() if k!='geometry'},layer=layer);rows.append(props)
        stats=dict(features=len(frame),field_count=len(frame.columns)-1,fields=[k for k in frame.columns if k!='geometry'],unique_values={k:sorted({str(r.get(k)) for r in rows if r.get(k) is not None})[:20] for k in schema[layer]})
        if layer=='SITE':stats['source_site_records']=rows
        out['manual_layers'][layer]=stats
    for family in ['Plan_de_récolement','EJA02-MRJ02','HCA02','HCA03']:
        root=repo/'project/data/reference/golden'/family/'Shape';items={}
        for layer in schema:
            path=root/(layer+'.shp')
            if not path.is_file():items[layer]=dict(status='MISSING_SOURCE_LAYER');continue
            frame=gpd.read_file(path);cols=set(normalise_properties({k:None for k in frame.columns if k!='geometry'},layer=layer));items[layer]=dict(features=len(frame),field_count=len(cols),missing=sorted(set(schema[layer])-cols),extra=sorted(cols-set(schema[layer])))
        out['template_families'][family]=items
    for mode in ['COST','LENGTH']:
        path=base/'g47_permitted_pm_sites_20261031'/(mode+'-records/design-records.json');p=read(path);out['design_before'][mode]={layer:dict(features=len(rows),populated=sum(v is not None for r in rows for v in r['properties'].values()),missing_by_field={k:sum(r['properties'][k] is None for r in rows) for k in schema[layer]}) for layer,rows in p['layers'].items()}
    output.mkdir(exist_ok=False);dump(output/'field-audit.json',out);dump(output/'source-pins.json',{str(Path(p)):sha(Path(p)) for p in pins});print(json.dumps(dict(schema_counts=out['schema_counts'],site_records=out['manual_layers']['SITE']['source_site_records'],cable_domain=out['manual_layers']['CABLE']['unique_values']['TYPE_CABLE'],site_status=out['manual_layers']['SITE']['unique_values']['STATUT']),ensure_ascii=True),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();audit(a.repo,a.output)
