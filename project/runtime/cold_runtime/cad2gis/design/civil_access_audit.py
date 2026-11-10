"""Separate geometric access reviews from proven construction quantities."""
from collections import Counter,defaultdict
import math


def classify_access(p,s,*,selected_carriers=None,max_pull_m=80.):
    if type(max_pull_m) not in (int,float) or not math.isfinite(max_pull_m) or max_pull_m<=0:raise ValueError("ACCESS_PULL_RESEARCH_SPACING")
    if selected_carriers is None:
        from .echo.facility_optical import check_facility
        check=check_facility(p,s)
        if check['status']!='PASS':raise ValueError('ACCESS_INVALID_SOLUTION')
        selected_carriers=check['budget']['selected_carriers']
    carriers={c['carrier_id']:c for c in p['carriers']};degree=Counter();roles=defaultdict(set)
    for k in selected_carriers:degree.update([carriers[k]['from_node'],carriers[k]['to_node']])
    for n,d in degree.items():
        if d>=3 and n!=p['root']:roles[n].add('DUCT_DIVERGENCE_REVIEW')
    for n in s['devices']:roles[n].add('OPTICAL_SPLICE_INSTALLATION_REVIEW')
    for f in s['pbos']:
        if p['facilities'][f]['requires_chamber']:roles[p['facilities'][f]['node']].add('DEVICE_ACCESS_REVIEW')
    result=[dict(node=n,roles=sorted(v),access_type='UNCONFIRMED',installation_confirmed=False,
        cost=None,large_chamber_proven=False) for n,v in sorted(roles.items())]

    # Maximal physical runs: spacing does not reset at every CAD vertex.
    adjacency=defaultdict(list)
    for k in sorted(selected_carriers):
        c=carriers[k];a,b=c['from_node'],c['to_node'];adjacency[a].append((b,k));adjacency[b].append((a,k))
    anchors={n for n in adjacency if degree[n]!=2}|{p['root']}|set(roles)
    seen=set()
    for start in sorted(anchors,key=lambda n:(n!=p['root'],n)):
        for other,key in sorted(adjacency[start]):
            if key in seen:continue
            previous=start;current=other;travel=0.;threshold=float(max_pull_m)
            while key not in seen:
                seen.add(key);c=carriers[key];length=c['length_m']
                while threshold<travel+length-1e-6:
                    fraction=(threshold-travel)/length
                    if previous!=c['from_node']:fraction=1.-fraction
                    result.append(dict(node=None,carrier_id=key,fraction=fraction,roles=['LONG_PULL_REVIEW'],
                        research_spacing_m=float(max_pull_m),access_type='UNCONFIRMED',installation_confirmed=False,
                        cost=None,large_chamber_proven=False))
                    threshold+=max_pull_m
                travel+=length
                if current in anchors:break
                options=[(n,k) for n,k in adjacency[current] if k not in seen]
                if not options:break
                previous,current,key=current,*sorted(options)[0]
    return result

