"""Bounded shared last-span hypotheses from survey points and public obstacles.

No proposed hub is an observed well, optical splice or approved construction site.
Candidate crossings are rejected rather than silently creating unpriced junctions.
"""
import math
from shapely.geometry import Point,LineString
from cad2gis.scene.models import fingerprint


def _clear(line,endpoints,buildings):
    for polygon in buildings:
        contact=line.intersection(polygon)
        if contact.length<=1e-7:continue
        if contact.geom_type!='LineString' or not any(polygon.covers(p) and contact.distance(p)<=1e-7 for p in endpoints):return False
    return True


def _planar(line,a,b,edges,points):
    for edge in edges.values():
        hit=line.intersection(edge['geometry'])
        if hit.is_empty:continue
        common={a,b}&{edge['source'],edge['target']}
        if hit.geom_type!='Point' or not any(hit.distance(points[n])<=1e-7 for n in common):return False
    return True


def propose_shared_branches(points,edges,terminals,buildings,*,max_lead_m,max_hubs=16):
    if (isinstance(max_hubs,bool) or not isinstance(max_hubs,int) or not 1<=max_hubs<=32
        or not math.isfinite(max_lead_m) or max_lead_m<=0):raise ValueError('SHARED_BRANCH_LIMIT')
    adjacent={n:[] for n in points}
    for key,e in edges.items():
        adjacent[e['source']].append((key,e['target']));adjacent[e['target']].append((key,e['source']))
    eligible=[t for t in sorted(terminals) if len(adjacent[t])==1 and edges[adjacent[t][0][0]]['geometry'].length>4.]
    groups=set()
    for t in eligible:
        near=sorted((n for n in eligible if points[n].distance(points[t])<=2*max_lead_m),key=lambda n:(points[n].distance(points[t]),n))[:4]
        if len(near)>=2:groups.add(tuple(sorted(near)))
    def position(group):
        mids=[edges[adjacent[t][0][0]]['geometry'].interpolate(.5,normalized=True) for t in group]
        return Point(sum(p.x for p in mids)/len(mids),sum(p.y for p in mids)/len(mids))
    groups=sorted(groups,key=lambda g:(position(g).x,position(g).y,g));examined=len(groups)
    if len(groups)>max_hubs:groups=[groups[round(i*(len(groups)-1)/max(1,max_hubs-1))] for i in range(max_hubs)]
    nodes={};added={};allpoints=dict(points);rejected=0
    anchors=[n for n in points if n not in terminals]
    for group in groups:
        hub=position(group);name='shared-hub:'+fingerprint([list(group),hub.x,hub.y])
        if any(b.covers(hub) for b in buildings) or any(hub.distance(p)<=1e-6 for p in allpoints.values()):rejected+=1;continue
        allpoints[name]=hub
        links=[]
        for terminal in group:
            line=LineString([hub,points[terminal]])
            if (line.length<=max_lead_m and _clear(line,[hub,points[terminal]],buildings)
                    and _planar(line,name,terminal,{**edges,**added},allpoints)):
                links.append(dict(source=name,target=terminal,geometry=line,usage='BUILDING_LEAD'))
        if len(links)<2:allpoints.pop(name);rejected+=1;continue
        roadlinks=[]
        for anchor in sorted(anchors,key=lambda n:(points[n].distance(hub),n)):
            line=LineString([points[anchor],hub])
            if line.length>2*max_lead_m:break
            if _clear(line,[points[anchor],hub],buildings) and _planar(line,anchor,name,{**edges,**added},allpoints):
                roadlinks.append(dict(source=anchor,target=name,geometry=line,usage='TRUNK'))
            if len(roadlinks)==2:break
        if not roadlinks:allpoints.pop(name);rejected+=1;continue
        # Reject overlap between links of the same hub as well.
        accepted={};bad=False
        for e in [*roadlinks,*links]:
            if not _planar(e['geometry'],e['source'],e['target'],accepted,allpoints):bad=True;break
            accepted['shared-branch:'+fingerprint([name,e['source'],e['target']])]=e
        if bad:allpoints.pop(name);rejected+=1;continue
        nodes[name]=hub;added.update(accepted)
    return dict(nodes=nodes,edges=added,examined_groups=examined,sampled_groups=len(groups),rejected_groups=rejected,
        construction_grade=False,pending=['SHARED_BRANCH_SITE_AND_CONSTRUCTION_PERMISSION_UNCONFIRMED',
            'BOUNDED_MIDSPAN_HUB_CATALOG_NOT_GLOBAL_SITING_OPTIMUM','PUBLIC_BUILDING_FOOTPRINTS_INCOMPLETE'])
