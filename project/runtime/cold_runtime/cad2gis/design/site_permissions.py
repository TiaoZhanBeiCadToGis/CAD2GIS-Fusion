"""Formal PM SITE eligibility is a surveyed inventory fact, never an image guess."""
from shapely.geometry import shape
import math


def pm_quantity_advice(total_households,types):
    if type(total_households) is not int or total_households<1 or not types:raise ValueError('PM_QUANTITY_DEMAND_OR_TYPES')
    if any(type(t['capacity']) is not int or t['capacity']<1 for t in types):raise ValueError('PM_QUANTITY_CAPACITY')
    return dict(options=[dict(type=t['id'],effective_capacity=t['capacity'],capacity_lower_bound_count=math.ceil(total_households/t['capacity'])) for t in sorted(types,key=lambda t:t['capacity'])],
        proposed_site_coordinates=[],requires_manual_site_marking=True,requires_confirmed_installation_permission=True,counts_are_capacity_bounds_not_routed_optima=True,
        next_step='Human marks and confirms the selected SITE set; optimize demand assignment and routes with those coordinates fixed')


def require_permitted_site(row,metric_point,building_masks):
    if any(row.get(k) is not True for k in ['survey_confirmed','permission_confirmed','installation_allowed']) or not row.get('evidence_ref'):
        raise ValueError('PM_SITE_NOT_CONFIRMED')
    if building_masks.covers(metric_point):raise ValueError('PM_SITE_INSIDE_BUILDING')
    return dict(status='PASS',site_id=row['id'],survey_and_permission_authority=row['evidence_ref'],outside_building_masks=True)


def require_site_layer_permissions(features,registry):
    bycode={r['code']:r for r in registry['sites']};checked=[]
    if len(bycode)!=len(registry['sites']):raise ValueError('PM_SITE_DUPLICATE_INVENTORY_CODE')
    for feature in features:
        if feature['properties']['TYPE']!='PM':continue
        code=feature['properties']['CODE']
        if code not in bycode:raise ValueError('PM_SITE_NOT_IN_PERMITTED_INVENTORY:'+code)
        r=bycode[code]
        if any(r.get(k) is not True for k in ['survey_confirmed','permission_confirmed','installation_allowed']) or not r.get('evidence_ref'):raise ValueError('PM_SITE_NOT_CONFIRMED')
        if feature['geometry'] is None or shape(feature['geometry']).distance(shape(r['geometry']))>1e-10:raise ValueError('PM_SITE_COORDINATE_CHANGED')
        checked.append(code)
    if len(set(checked))!=len(checked):raise ValueError('PM_SITE_DUPLICATE_SELECTED_CODE')
    if 'manually_selected_site_codes' in registry and set(checked)!=set(registry['manually_selected_site_codes']):raise ValueError('PM_SITE_SET_DIFFERS_FROM_MANUAL_SELECTION')
    return dict(status='PASS',approved_selected_pm_codes=checked,unconfirmed_sites_promoted=False)
