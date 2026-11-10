"""Same-catalog comparisons without inventing a missing device price."""
from collections import Counter,defaultdict
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import transform,unary_union

def manual_summary(original,source_profile):
    from plan_support.source_accounting import canonical_manual
    from cad2gis.design.full_service_candidates import CABLE_PRICES,PBO_PRICES,PM_SPECS
    canonical,conflicts=canonical_manual(original)
    if conflicts:raise ValueError('MANUAL_SCHEMA_ALIAS_CONFLICT')
    layers=canonical['layers'];tf=Transformer.from_crs(canonical['crs'],32629,always_xy=True).transform
    by_mode=defaultdict(list)
    for row in layers['INFRASTRUCTURE']:
        mode=row['properties']['TYPE']
        if mode not in {'SOUTERRAIN','IMMEUBLE','COLONNE MONTANTE','FACADE','AERIEN'}:raise ValueError('UNPRICED_MANUAL_CIVIL_MODE:'+str(mode))
        by_mode[mode].append(transform(tf,shape(row['geometry'])))
    components={'infrastructure':sum(unary_union(geoms).length*(340 if mode=='SOUTERRAIN' else 50) for mode,geoms in by_mode.items())}
    ptech_price={'CHAMBRE':6000,'IMMEUBLE':150,'ANCRAGE FACADE':100}
    types=Counter(row['properties']['TYPE'] for row in layers['PTECH'])
    if set(types)-set(ptech_price):raise ValueError('UNPRICED_MANUAL_PTECH:'+str(set(types)-set(ptech_price)))
    components['ptech']=sum(count*ptech_price[kind] for kind,count in types.items())
    components['cable']=sum(transform(tf,shape(row['geometry'])).length*CABLE_PRICES[int(row['properties']['CAPACITE'])] for row in layers['CABLE'])
    components['boxes']=sum(PBO_PRICES[int(row['properties']['CAPACITE'])] if row['properties']['TYPE']=='PBO' else 650*int(row['properties']['CAPACITE'])/144 for row in layers['BOITE'])
    ports=Counter()
    for row in layers['BOITE']:
        if row['properties']['TYPE']=='PBO':ports[row['properties']['REF_PM']]+=int(row['properties']['CAPACITE'])
    specs=sorted(source_profile.get('pm_specs',PM_SPECS))
    chosen=[]
    for pm,load in ports.items():
        match=next(((capacity,price) for capacity,price in specs if capacity>=load),None)
        if match is None:raise ValueError('MANUAL_PM_PRICE_NOT_AVAILABLE:'+str(pm)+':'+str(load))
        chosen.append({'pm':pm,'assigned_ports':load,'capacity':match[0],'price_mad':match[1]})
    components['pm']=sum(row['price_mad'] for row in chosen)
    return {'total_without_contingency_mad':sum(components.values()),'cost_components_without_contingency_mad':components,
            'pm_pricing':chosen,'catalog_basis':'SOURCE_PROFILE_PM_SPECS_AND_SAME_REPLAY_COMPONENT_CATALOG',
            'length_fields':{name:{'field_total_m':sum(float(row['properties']['LONGUEUR'] or 0) for row in layers[name])} for name in ['CABLE','INFRASTRUCTURE']}}
