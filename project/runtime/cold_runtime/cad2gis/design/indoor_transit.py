"""Profile-gated, private logical PBO continuation, never measured floor lines."""
from collections import Counter,defaultdict
from copy import deepcopy
from cad2gis.scene.models import fingerprint


def validate_through_profile(q):
    fields={'profile_id','authority','capacity','max_downstream','max_total'}
    if not isinstance(q,dict) or set(q)!=fields:raise ValueError('INDOOR_THROUGH_PROFILE_FIELDS')
    if not isinstance(q['profile_id'],str) or not q['profile_id'].strip() or q['authority']!='RESEARCH_ASSUMPTION':
        raise ValueError('INDOOR_THROUGH_PROFILE_AUTHORITY')
    if (type(q['capacity']) is not int or not 1<=q['capacity']<=1000000 or
        type(q['max_downstream']) is not int or q['max_downstream']!=1 or
        type(q['max_total']) is not int or q['max_total']!=2):raise ValueError('INDOOR_THROUGH_PROFILE_CAPACITY')


def floor_rank(f,key):
    if (f.get('kind')!='SINGLE_BOX' or not isinstance(f.get('building'),str) or not f['building'] or
        not isinstance(f.get('shaft_id'),str) or not f['shaft_id'] or
        type(f.get('floor_low')) is not int or type(f.get('floor_high')) is not int or
        not 1<=f['floor_low']<=f['floor_high'] or type(f.get('slot',0)) is not int or f.get('slot',0)<0):
        raise ValueError('INDOOR_THROUGH_PRIVATE_FLOOR_METADATA')
    return f['floor_low'],f.get('slot',0),key


def validate_transit_catalog(p):
    fs=p['facilities']
    if 'indoor_through_enabled' in p and type(p['indoor_through_enabled']) is not bool:
        raise ValueError('INDOOR_THROUGH_MODE')
    for key,f in fs.items():
        if 'through' not in f:continue
        validate_through_profile(f['through']);floor_rank(f,key)
        if p.get('indoor',{}).get('buildings',{}).get(f['building'],{}).get('vertical_access_basis')=='SOURCE_EXPLICIT_NO_RISER':
            raise ValueError('INDOOR_THROUGH_EXPLICIT_NO_RISER')
        if 'indoor' in p and f['through']['capacity']>p['indoor']['riser_capacity']:
            raise ValueError('INDOOR_THROUGH_EXCEEDS_RISER')
    for a in p['arcs']:
        if a['from_node'] not in fs:
            if a.get('kind')=='INDOOR_PASS_THROUGH':raise ValueError('INDOOR_THROUGH_SOURCE')
            continue
        source,target=fs[a['from_node']],fs.get(a['to_node'])
        if (target is None or 'through' not in source or a.get('kind')!='INDOOR_PASS_THROUGH' or
            source['node']!=target['node'] or source.get('building')!=target.get('building') or
            source.get('shaft_id')!=target.get('shaft_id') or
            floor_rank(source,a['from_node'])>=floor_rank(target,a['to_node'])):
            raise ValueError('INDOOR_THROUGH_PRIVATE_ORDER')
        if (a['carriers'] or a['length_m']!=0 or a.get('geometry_measured') is not False or
            a.get('length_priced') is not False or a.get('installation_confirmed') is not False):
            raise ValueError('INDOOR_THROUGH_UNMEASURED_SCOPE')


def through_outlet_limit(p,f):
    return f['through']['max_downstream'] if 'through' in f and p.get('indoor_through_enabled') is not False else 0


def feeder_capacity(f):
    return f['through']['capacity'] if 'through' in f else max(s['capacity'] for s in f['specs'])


def add_indoor_transit(p,profile):
    validate_through_profile(profile);groups=defaultdict(list)
    for key,f in p['facilities'].items():
        floor_rank(f,key)
        if p.get('indoor',{}).get('buildings',{}).get(f['building'],{}).get('vertical_access_basis')=='SOURCE_EXPLICIT_NO_RISER':continue
        f['through']=deepcopy(profile)
        groups[f['building'],f['shaft_id'],f['node']].append(key)
    existing={(a['from_node'],a['to_node']) for a in p['arcs']}
    for keys in groups.values():
        keys.sort(key=lambda k:floor_rank(p['facilities'][k],k))
        for i,a in enumerate(keys):
            for b in keys[i+1:]:
                if (a,b) in existing:continue
                p['arcs'].append(dict(arc_id='indoor-through:'+fingerprint([a,b,profile]),from_node=a,to_node=b,
                    carriers=[],length_m=0.,kind='INDOOR_PASS_THROUGH',geometry_measured=False,
                    length_priced=False,installation_confirmed=False))
    p['indoor_through_enabled']=True
    p.setdefault('pending',[]).append('INDOOR_CONTINUATION_UNMEASURED_LENGTH_AND_PRODUCT_PASS_THROUGH_UNCONFIRMED')
    validate_transit_catalog(p)
    return p


def initial_feeds(p,initial):
    """One external chain head per building; local box allocations stay intact."""
    local=Counter()
    for d,f in initial.items():local[f]+=p['demands'][d]['units']
    groups=defaultdict(list)
    for f in sorted(local):groups[p['facilities'][f].get('building',f)].append(f)
    parents={};loads=dict(local);heads={}
    for b,keys in groups.items():
        if not p.get('indoor_through_enabled') or not all('through' in p['facilities'][f] for f in keys):
            heads[b]=keys;continue
        private=defaultdict(list);heads[b]=[]
        for f in keys:
            row=p['facilities'][f];private[row['shaft_id'],row['node']].append(f)
        for group in private.values():
            group.sort(key=lambda f:floor_rank(p['facilities'][f],f));heads[b].append(group[0])
            for i,f in enumerate(group):
                loads[f]=sum(local[k] for k in group[i:])
                if i:parents[f]=group[i-1]
    return dict(local=dict(local),heads=heads,parents=parents,loads=loads)
