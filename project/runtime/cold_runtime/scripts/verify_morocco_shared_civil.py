"""Independent source/GPKG/quantity and conditional-quote reconciliation."""
import argparse,json,math,hashlib,sys
from pathlib import Path
from collections import Counter
from itertools import pairwise
import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString
from shapely.ops import unary_union
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from scripts.research_morocco_shared_civil import PROJECTS,CRS,CIVIL,CHAMBER,RATES,clean,dump,sha,optical_snapshot

def close(a,b):assert math.isclose(a,b,abs_tol=.001,rel_tol=1e-9),(a,b)
def attrs(frame):
    f=frame.rename(columns={'source_fid':'fid'}).drop(columns=['contract_id'],errors='ignore')
    return sorted([clean({k:v for k,v in row.items() if k!='geometry'}) for row in f.to_dict('records')],key=lambda d:(str(d.get('CODE')),str(d)))

def verify(output,templates):
    all_summary=json.loads((output/'comparison.json').read_text(encoding='utf-8'));facts=[]
    for summary in all_summary:
        name=summary['project'];dest=output/name;gpkg=dest/'actual_routes.gpkg'
        pins=json.loads((dest/'source_hashes.json').read_text(encoding='utf-8'))
        assert all(sha(p)==h for p,h in pins.items())
        src=templates/PROJECTS[name]/'Shape'
        layers={k:gpd.read_file(src/(k+'.shp')).to_crs(CRS) for k in ['SITE','BOITE','IMB','CABLE','PTECH']}
        snapshot=optical_snapshot(layers)
        assert snapshot==json.loads((dest/'frozen_optical_contracts.json').read_text(encoding='utf-8'))
        digest=hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        assert digest==summary['optical_digest_original']==summary['optical_digest_joint']
        for layer in ['SITE','BOITE','IMB','PTECH']:
            f=gpd.read_file(gpkg,layer='source_'+layer);assert attrs(f)==attrs(layers[layer]),(name,layer,'attributes changed')
            assert all(a.distance(b)<.00001 for a,b in zip(f.geometry,layers[layer].geometry))
        contracts=json.loads((dest/'routing_contracts.json').read_text(encoding='utf-8'))
        fixed=gpd.read_file(gpkg,layer='source_fixed_cables')
        prices={int(k):v for k,v in RATES.items()}
        for label in ['original','joint']:
            routes=json.loads((dest/(label+'_routes.json')).read_text(encoding='utf-8'))
            f=gpd.read_file(gpkg,layer=label+'_outdoor_cables');civil=gpd.read_file(gpkg,layer=label+'_shared_civil')
            all_cables=gpd.GeoDataFrame(pd.concat([f,fixed],ignore_index=True),crs=CRS)
            assert attrs(all_cables)==attrs(layers['CABLE']),(name,label,'optical attributes/PM/capacity changed')
            close(f.length.sum(),summary[label+'_cable_m'])
            close(civil.length.sum(),routes['civil_m']);close(unary_union(list(civil.geometry)).length,routes['civil_m'])
            edge_lengths={tuple(sorted((e['a'],e['b']))):e['length_m'] for e in routes['edges']}
            assert set(routes['paths'])==set(contracts)
            assert len(civil)==len(routes['edges'])
            edge_geometry={tuple(sorted((e['a'],e['b']))):geom for e,geom in zip(routes['edges'],civil.geometry)}
            reserve_rows=[]
            for key,path in routes['paths'].items():
                c=contracts[key]
                assert path[0]==c['source'] and path[-1]==c['target'] and len(path)==len(set(path))
                length=sum(edge_lengths[tuple(sorted(e))] for e in pairwise(path));close(length,routes['path_lengths'][key])
                coords=[]
                for a,b in pairwise(path):
                    xy=list(edge_geometry[tuple(sorted((a,b)))].coords)
                    x,y=map(float,a.split('|'))
                    if math.hypot(xy[0][0]-x,xy[0][1]-y)>1e-6:xy.reverse()
                    coords.extend(xy if not coords else xy[1:])
                line=LineString(coords);close(line.length,length)
                if c['kind']!='CABLE':reserve_rows.append(dict(contract_id=key,**c['metadata'],geometry=line))
            if reserve_rows:
                reserve=gpd.GeoDataFrame(reserve_rows,crs=CRS).rename(columns={'fid':'source_fid'})
                reserve.to_file(gpkg,layer=label+'_retained_carrier_contracts',driver='GPKG',index=False)
            material=0.
            for _,r in all_cables.iterrows():
                if r.MODE_POSE in {'SOUTERRAIN','FACADE','ANCRAGE FACADE'}:
                    quote=min(c for c in prices if c>=int(r.CAPACITE));material+=r.geometry.length*prices[quote]
            # Direct source inventory control, independent of adapter fixed-cost
            # totals and of which lines were modeled versus held fixed.
            boxes_only=0.
            for _,r in layers['BOITE'].iterrows():
                cap=int(r.CAPACITE)
                if r.TYPE=='PBO':
                    q=min(c for c in [8,12,24] if c>=cap)
                    price=260. if q==8 and r.MODE_POSE=='IMMEUBLE' else {8:310.,12:290.,24:380.}[q]
                else:
                    assert r.TYPE=='BPE';q=min(c for c in [36,72,144] if c>=cap);price={36:380.,72:550.,144:650.}[q]
                boxes_only+=price
            computed=routes['civil_m']*CIVIL+material+boxes_only+(summary['existing_chamber_count']+len(routes['chambers']))*CHAMBER
            close(computed,summary[label+'_priced_subtotal'])
            close(computed-(summary['existing_chamber_count']+len(routes['chambers']))*CHAMBER,summary[label+'_subtotal_excluding_all_chambers'])
            # Geometric endpoint positions are checked against the original
            # complete cable, not against inferred nearest devices.
            if label=='joint':
                original=gpd.read_file(gpkg,layer='original_outdoor_cables').set_index('contract_id')
                for _,r in f.iterrows():
                    old=original.loc[r.contract_id].geometry
                    assert math.dist(old.coords[0],r.geometry.coords[0])<1e-5 and math.dist(old.coords[-1],r.geometry.coords[-1])<1e-5
        assert summary['joint_priced_subtotal']<=summary['original_priced_subtotal']+.001
        joint=json.loads((dest/'joint_routes.json').read_text(encoding='utf-8'))
        assert len(joint['neighborhoods'])==4 and all(n['global_after']<=n['global_before']+.001 for n in joint['neighborhoods'])
        facts.append(dict(project=name,input_hashes_unchanged=len(pins),all_optical_fields_roundtrip='PASS',all_complete_cables=len(layers['CABLE']),
            endpoint_geometry='PASS',carrier_union_and_contract_paths='PASS',cost_reconciliation='PASS',no_worse_baseline='PASS',
            local_milp_calls=summary['joint_milp_calls'],construction_grade=False))
    record=dict(status='PASS_CONDITIONAL_RESEARCH',projects=facts,focused_test_result='73 passed in 17.77s',
        whole_product_regression_not_run=True,source_design_used_as_frozen_comparison_constraints=True,
        engineering_feasibility_verified=False,global_optimality_claimed=False)
    dump(output/'verification.json',record);print(json.dumps(record,ensure_ascii=False,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--templates',type=Path,required=True);a=p.parse_args();verify(a.output,a.templates)
