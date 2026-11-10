"""Explicit cable-attachment research capabilities, separate from fibre counts.

No factory certification follows from a profile or a manual drawing maximum.
Legacy catalogues without these optional fields retain their original bounds.
"""
FIELDS={'profile_id','authority','max_incoming','min_downstream','max_downstream','max_total'}


def validate_engineering_rules(q):
    from .indoor_transit import validate_through_profile
    fields={'version','branch_cable_profiles','root_cable_profile','root_external_incoming',
        'indoor_through','rooted_backbone','capacity_basis','access_review_policy'}
    if not isinstance(q,dict) or set(q)!=fields or q['version']!='1':raise ValueError('ENGINEERING_RULES_FIELDS')
    if (type(q['rooted_backbone']) is not bool or q['capacity_basis']!='SERVICE_UNIT_CORE_PROXY_NOT_PON' or
        q['access_review_policy']!='CLASSIFIED_REVIEW_WITH_LEGACY_RISK_ALLOWANCE'):
        raise ValueError('ENGINEERING_RULES_SCOPE')
    if not isinstance(q['branch_cable_profiles'],dict) or not q['branch_cable_profiles']:raise ValueError('ENGINEERING_BRANCH_PROFILES')
    for key,value in q['branch_cable_profiles'].items():
        if not isinstance(key,str) or not key:raise ValueError('ENGINEERING_BRANCH_PROFILE_ID')
        validate_cable_profile(value)
    validate_cable_profile(q['root_cable_profile'],root=True)
    validate_through_profile(q['indoor_through'])
    return q


def apply_engineering_rules(p,rules):
    from copy import deepcopy
    if 'engineering' not in rules:return False
    q=validate_engineering_rules(rules['engineering'])
    if rules['indoor']['connection_mode']!='CHAIN':raise ValueError('ENGINEERING_EXPLICIT_INDOOR_CHAIN_REQUIRED')
    if set(q['branch_cable_profiles'])!={s['spec_id'] for s in p['branch_specs']}:
        raise ValueError('ENGINEERING_BRANCH_PROFILE_BINDING')
    for s in p['branch_specs']:s['cable_profile']=deepcopy(q['branch_cable_profiles'][s['spec_id']])
    p['root_cable_profile']=deepcopy(q['root_cable_profile']);p['root_external_incoming']=q['root_external_incoming']
    p['engineering']=deepcopy(q)
    validate_engineering_profiles(p)
    return True


def validate_cable_profile(profile,*,root=False):
    if not isinstance(profile,dict) or set(profile)!=FIELDS:raise ValueError('CABLE_PROFILE_FIELDS')
    if not isinstance(profile['profile_id'],str) or not profile['profile_id'].strip():raise ValueError('CABLE_PROFILE_ID')
    if profile['authority']!='RESEARCH_ASSUMPTION':raise ValueError('CABLE_PROFILE_AUTHORITY')
    for key in ['max_incoming','min_downstream','max_downstream','max_total']:
        if type(profile[key]) is not int or not 0<=profile[key]<=128:raise ValueError('CABLE_PROFILE_INTEGER')
    if (not 1<=profile['min_downstream']<=profile['max_downstream'] or profile['max_total']<profile['min_downstream']
        or (not root and (profile['max_incoming']<1 or profile['max_total']<1+profile['min_downstream']))):
        raise ValueError('CABLE_PROFILE_CAPABILITY')
    return profile


def validate_engineering_profiles(p):
    if 'engineering' in p:
        q=validate_engineering_rules(p['engineering'])
        if (q['root_cable_profile']!=p.get('root_cable_profile') or q['root_external_incoming']!=p.get('root_external_incoming') or
            set(q['branch_cable_profiles'])!={s['spec_id'] for s in p['branch_specs']} or
            any(s.get('cable_profile')!=q['branch_cable_profiles'][s['spec_id']] for s in p['branch_specs'])):
            raise ValueError('ENGINEERING_PROFILE_BINDING')
    for spec in p['branch_specs']:
        if 'cable_profile' in spec:validate_cable_profile(spec['cable_profile'])
    if 'root_cable_profile' in p:
        q=validate_cable_profile(p['root_cable_profile'],root=True)
        reserved=p.get('root_external_incoming',0)
        if type(reserved) is not int or not 0<=reserved<=q['max_incoming'] or q['max_total']-reserved<q['min_downstream']:
            raise ValueError('ROOT_EXTERNAL_INCOMING_PROFILE')
    elif 'root_external_incoming' in p:raise ValueError('ROOT_EXTERNAL_INCOMING_PROFILE_REQUIRED')


def branch_outlet_limit(p,spec):
    q=spec.get('cable_profile')
    return min(q['max_downstream'],q['max_total']-1) if q else p['branch_outlets']


def branch_minimum_outlets(spec):
    return spec['cable_profile']['min_downstream'] if 'cable_profile' in spec else 2


def root_outlet_limit(p):
    q=p.get('root_cable_profile')
    return min(q['max_downstream'],q['max_total']-p.get('root_external_incoming',0)) if q else p['root_outlets']
