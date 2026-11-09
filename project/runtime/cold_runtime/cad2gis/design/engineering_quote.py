"""Research cost bridge; never promote missing work to a zero-price quote."""
import math
from .echo.facility_optical import check_facility
from .civil_access_audit import classify_access


def carrier_known_cost(p,c):
    penalty=c.get('research_penalty',0.)
    if type(penalty) not in (int,float) or not math.isfinite(penalty) or not 0<=penalty<=c['fixed_cost']:
        raise ValueError('QUOTE_RESEARCH_PENALTY')
    proxy=c.get('construction',{}).get('proxy_subtotal',0.) if 'construction_prices' in p else 0.
    value=c['fixed_cost']-penalty-proxy
    if not math.isfinite(value) or value < -1e-6:raise ValueError('QUOTE_KNOWN_CARRIER_COST')
    return max(0.,value)


def known_cost_value(p,budget):
    cs={c['carrier_id']:c for c in p['carriers']}
    deductions=sum(cs[k]['fixed_cost']-carrier_known_cost(p,cs[k]) for k in budget['selected_carriers'])
    return budget['total_cost']-budget['chamber_cost']-deductions


def engineering_quote(p,s):
    check=check_facility(p,s)
    if check['status']!='PASS':raise ValueError('QUOTE_INVALID_SOLUTION')
    b=check['budget'];cs={c['carrier_id']:c for c in p['carriers']};penalty=0.
    for k in b['selected_carriers']:
        c=cs[k];v=c.get('research_penalty',0.)
        if type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=c['fixed_cost']:
            raise ValueError('QUOTE_RESEARCH_PENALTY')
        penalty+=v
    components={k:b[k] for k in ['civil_cost','cable_cost','pbo_cost','bpe_cost','drop_cost']}
    components['civil_cost']-=penalty
    from .construction_costs import construction_quote
    construction=construction_quote(p,b['selected_carriers'])
    proxy=construction['proxy_subtotal'] if construction else 0.
    components['civil_cost']-=proxy
    arcs={a['arc_id']:a for a in p['arcs']}
    indoor=[dict(arc_id=k,source=arcs[k]['from_node'],target=arcs[k]['to_node'],
        cable_specification=sp,load=b['cable_loads'][k],length_m=None,cost=None,
        installation_confirmed=False) for k,sp in s['cables'].items() if arcs[k].get('kind')=='INDOOR_PASS_THROUGH']
    heads=[arcs[k]['to_node'] for k in s['cables'] if arcs[k]['to_node'] in s['pbos'] and arcs[k].get('kind')!='INDOOR_PASS_THROUGH']
    known=sum(components.values());allowances=dict(crossing_risk=penalty,legacy_access_risk=b['chamber_cost'])
    if construction:allowances['unpriced_construction_proxy']=proxy
    if not math.isclose(known+sum(allowances.values()),b['total_cost'],abs_tol=1e-6):raise ValueError('QUOTE_RECONCILIATION')
    return dict(version='1',complete_quote_available=False,engineering_conditions_matched=False,
        **({'construction':construction} if construction else {}),
        currency='MAD_HT_RESEARCH_UNITS_UNCONFIRMED',known_components=components,known_priced_subset=known,
        research_allowances=allowances,search_score=b['total_cost'],
        capacity_basis='SERVICE_UNIT_CORE_PROXY_NOT_PON',
        unpriced_work=dict(access_candidates=classify_access(p,s,selected_carriers=b['selected_carriers']),
            indoor_links=indoor,indoor_first_box_approaches=[dict(facility=f,length_m=None,cost=None) for f in heads],
            additional=['PULLING_BENDS_AND_ACCESS_SPACING_NOT_ENGINEERING_VERIFIED','PM_NRO_PON_AND_OPTICAL_BUDGET',
                'DUCT_DIAMETER_FILL_AND_SUBDUCT_CAPACITY','CROSSING_PERMISSION_AND_RESTORATION',
                'INDOOR_MEASURED_LENGTH_AND_INSTALLATION','ROOT_APPROACH_LABOR_TESTING_AND_PRODUCT_EQUIVALENCE']))
