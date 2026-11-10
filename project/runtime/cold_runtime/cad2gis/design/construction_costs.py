"""Conditional construction methods, shared-edge quantities and priced scope.

Profiles are declared project rates, not an implicit market quotation. Fixed
components are per physical link/event, never a project-wide mobilization fee.
"""
from copy import deepcopy
import math
import re

MODES={'NEW_TRENCH_DUCT','EXISTING_DUCT_REUSE','FACADE','ROAD_OPEN_CUT','ROAD_DRILLING',
       'BUILDING_ENTRY','BUILDING_PASSAGE','ROOT_APPROACH'}


def _nonnegative(x):return type(x) in (int,float) and math.isfinite(x) and x>=0


def validate_construction_prices(book):
    required={'version','currency','reference_per_m','profiles','by_surface_kind'}
    if (not isinstance(book,dict) or not required<=set(book) or set(book)-required-{'facade_profile'}
        or book['version']!='1' or book['currency']!='MAD_HT_RESEARCH_UNITS_UNCONFIRMED'
        or not _nonnegative(book['reference_per_m']) or not book['reference_per_m']>0):
        raise ValueError('CONSTRUCTION_PRICE_FIELDS')
    profiles=book['profiles']
    if not isinstance(profiles,dict) or not profiles or not set(profiles)<=MODES:raise ValueError('CONSTRUCTION_MODES')
    for q in profiles.values():
        if (not isinstance(q,dict) or set(q)!={'source_ref','per_m','fixed','proxy_per_m','proxy_fixed'}
            or not isinstance(q['source_ref'],str) or not q['source_ref'].strip()
            or not _nonnegative(q['proxy_per_m']) or not _nonnegative(q['proxy_fixed'])):
            raise ValueError('CONSTRUCTION_RATE')
        values=[]
        for group in ['per_m','fixed']:
            if not isinstance(q[group],dict):raise ValueError('CONSTRUCTION_COMPONENT')
            for key,value in q[group].items():
                if (not isinstance(key,str) or re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,63}',key) is None
                    or (value is not None and not _nonnegative(value))):raise ValueError('CONSTRUCTION_COMPONENT')
                values.append(value)
        if not values:raise ValueError('CONSTRUCTION_EMPTY_PRICE')
        if None in values and q['proxy_per_m']+q['proxy_fixed']<=0:raise ValueError('CONSTRUCTION_UNPRICED_PROXY_REQUIRED')
        if None not in values and q['proxy_per_m']+q['proxy_fixed']>0:raise ValueError('CONSTRUCTION_PROXY_WITHOUT_UNPRICED')
    if not isinstance(book['by_surface_kind'],dict) or not book['by_surface_kind']:raise ValueError('CONSTRUCTION_SURFACE_MAPPING')
    for key,modes in book['by_surface_kind'].items():
        if (not isinstance(key,str) or not isinstance(modes,list) or not 1<=len(modes)<=3
            or not all(isinstance(m,str) for m in modes) or len(set(modes))!=len(modes) or not set(modes)<=set(profiles)):
            raise ValueError('CONSTRUCTION_SURFACE_MAPPING')
    if 'facade_profile' in book and book['facade_profile']!='FACADE':raise ValueError('CONSTRUCTION_FACADE_PROFILE')
    if 'facade_profile' in book and 'FACADE' not in profiles:raise ValueError('CONSTRUCTION_FACADE_PROFILE')
    return book


def _eligible(c,mode):
    kind=c.get('surface_kind')
    if mode=='EXISTING_DUCT_REUSE' and (c.get('resource_confirmed') is not True or not c.get('resource_id')):
        raise ValueError('CONSTRUCTION_CONFIRMED_REUSE_REQUIRED')
    if mode=='FACADE' and c.get('wall_candidate') is not True:raise ValueError('CONSTRUCTION_WALL_EVIDENCE_REQUIRED')
    if mode.startswith('ROAD_') and kind!='ROAD_CROSSING':raise ValueError('CONSTRUCTION_CROSSING_GEOMETRY_REQUIRED')
    if mode=='BUILDING_PASSAGE' and kind!='BUILDING_PASSAGE':raise ValueError('CONSTRUCTION_PASSAGE_GEOMETRY_REQUIRED')


def _record(c,book,mode):
    _eligible(c,mode);q=book['profiles'][mode];components=[];missing=[];known=0.
    for group,quantity,unit in [('per_m',c['length_m'],'m'),('fixed',1.,'physical_link_event')]:
        for key,price in sorted(q[group].items()):
            amount=quantity*price if price is not None else None
            row=dict(component=key,quantity=quantity,unit=unit,unit_price=price,amount=amount)
            components.append(row)
            if price is None:missing.append(row)
            else:known+=amount
    return dict(mode=mode,currency=book['currency'],source_ref=q['source_ref'],components=components,
        known_subtotal=known,unpriced_components=missing,
        proxy_subtotal=q['proxy_per_m']*c['length_m']+q['proxy_fixed'],
        installation_and_permission_confirmed=False)


def apply_construction_costs(p,book,*,geometries=None):
    if book is None:return p
    validate_construction_prices(book)
    if 'construction_prices' in p:raise ValueError('CONSTRUCTION_ALREADY_APPLIED')
    carriers=[];extra={}
    for source in p['carriers']:
        modes=list(book['by_surface_kind'].get(source.get('surface_kind'),[]))
        if not modes:raise ValueError('CONSTRUCTION_UNMAPPED_SURFACE')
        if source.get('wall_candidate') and book.get('facade_profile') and 'FACADE' not in modes:modes.append('FACADE')
        for i,mode in enumerate(modes):
            c=deepcopy(source);record=_record(c,book,mode)
            if i:
                if geometries is None:raise ValueError('CONSTRUCTION_ALTERNATIVE_GEOMETRY_REQUIRED')
                c['carrier_id']=source['carrier_id']+':construction:'+mode
                if c['carrier_id'] in geometries:raise ValueError('CONSTRUCTION_DUPLICATE_ID')
                extra[c['carrier_id']]=geometries[source['carrier_id']]
            c.update(construction_mode=mode,construction=record,construction_base_id=source['carrier_id'])
            c['fixed_cost']=record['known_subtotal']+record['proxy_subtotal']+c.get('research_penalty',0.)
            c['route_weight_m']=c['fixed_cost']/book['reference_per_m']
            carriers.append(c)
    p['carriers']=carriers;p['construction_prices']=deepcopy(book)
    if geometries is not None:geometries.update(extra)
    return p


def validate_construction_catalog(p):
    if 'construction_prices' not in p:
        if any('construction' in c or 'construction_mode' in c for c in p['carriers']):raise ValueError('CONSTRUCTION_PRICE_BINDING')
        return
    book=validate_construction_prices(p['construction_prices'])
    for c in p['carriers']:
        mode=c.get('construction_mode');allowed=book['by_surface_kind'].get(c.get('surface_kind'),[])
        if c.get('wall_candidate') and book.get('facade_profile'):allowed=[*allowed,'FACADE']
        if mode not in allowed:raise ValueError('CONSTRUCTION_MODE_BINDING')
        expected=_record(c,book,mode)
        if c.get('construction')!=expected or not math.isclose(c['fixed_cost'],
            expected['known_subtotal']+expected['proxy_subtotal']+c.get('research_penalty',0.),abs_tol=1e-6):
            raise ValueError('CONSTRUCTION_QUANTITY_OR_COST_BINDING')


def construction_quote(p,selected):
    if 'construction_prices' not in p:return None
    validate_construction_catalog(p);cs={c['carrier_id']:c for c in p['carriers']};rows=[];missing=[]
    for key in selected:
        c=cs[key];r=c['construction'];rows.append(dict(carrier_id=key,**r))
        missing.extend(dict(carrier_id=key,mode=r['mode'],**v) for v in r['unpriced_components'])
    return dict(currency=p['construction_prices']['currency'],carriers=rows,unpriced_components=missing,
        known_subtotal=sum(r['known_subtotal'] for r in rows),proxy_subtotal=sum(r['proxy_subtotal'] for r in rows),
        rates_are_project_declared=True,complete_engineering_quote=False)
