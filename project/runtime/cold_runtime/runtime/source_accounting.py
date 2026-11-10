"""Source normalization and same-catalog manual comparison, never route input."""
from collections import Counter,defaultdict
from shapely.geometry import shape
from shapely.ops import transform,unary_union
from pyproj import Transformer

def canonical_manual(original):
    from cad2gis.design.eight_layer_output import load_schema
    schema=load_schema();layers={};conflicts=[]
    def present(v):return v is not None and str(v).strip().upper() not in {'','NA','N/A','NR','NULL','NONE'}
    for layer,rows in original['layers'].items():
        layers[layer]=[]
        for row in rows:
            raw=row.get('properties',row);props={}
            for field,spec in schema[layer].items():
                names=list(dict.fromkeys([field,spec.get('dbf_name',field)]));values=[(n,raw[n]) for n in names if n in raw and present(raw[n])]
                if len({str(v) for _,v in values})>1:conflicts.append(dict(layer=layer,code=raw.get('CODE'),field=field,values=dict(values)))
                props[field]=values[0][1] if values else next((raw[n] for n in names if n in raw),None)
            layers[layer].append(dict(properties=props,geometry=row['geometry']))
    return dict(crs=original['crs'],layers=layers),conflicts

def manual_statistics(original):
    from cad2gis.design.full_service_candidates import CABLE_PRICES,PBO_PRICES,PM_SPECS
    p,_=canonical_manual(original);tf=Transformer.from_crs(p['crs'],32629,always_xy=True).transform
    grouped=defaultdict(list)
    for r in p['layers']['INFRASTRUCTURE']:grouped[r['properties']['TYPE']].append(transform(tf,shape(r['geometry'])))
    civil=sum(unary_union(gs).length*(340 if mode=='SOUTERRAIN' else 50) for mode,gs in grouped.items())
    point_types=Counter(r['properties']['TYPE'] for r in p['layers']['PTECH']);ports=Counter()
    for r in p['layers']['BOITE']:
        if r['properties']['TYPE']=='PBO':ports[r['properties']['REF_PM']]+=int(r['properties']['CAPACITE'])
    components=dict(infrastructure=civil,ptech=sum(point_types[k]*v for k,v in {'CHAMBRE':6000,'IMMEUBLE':150,'ANCRAGE FACADE':100}.items()),cable=sum(transform(tf,shape(r['geometry'])).length*CABLE_PRICES[int(r['properties']['CAPACITE'])] for r in p['layers']['CABLE']),boxes=sum(PBO_PRICES[int(r['properties']['CAPACITE'])] if r['properties']['TYPE']=='PBO' else 650*int(r['properties']['CAPACITE'])/144 for r in p['layers']['BOITE']),pm=sum(next(price for cap,price in PM_SPECS if cap>=load) for load in ports.values()))
    return dict(total_without_contingency_mad=sum(components.values()),cost_components_without_contingency_mad=components,length_fields={l:{'field_total_m':sum(r['properties']['LONGUEUR'] for r in p['layers'][l])} for l in ['CABLE','INFRASTRUCTURE']})
