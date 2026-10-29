"""Join source routes through a shared circular symbol, never across open space."""
from collections import defaultdict
import json
import math
from shapely.geometry import Point, LineString
from shapely.strtree import STRtree
from .field_evidence import FieldEvidence, attach_field_evidence
from .network_postprocessor import BUSINESS_LAYER_BY_CODE


def restore_circle_contacts(features, primitives):
    cables=[f for f in features if BUSINESS_LAYER_BY_CODE.get(f.standard_code)=='CABLE'
            and f.geometry is not None and f.geometry.geom_type=='LineString'
            and not f.geometry.is_ring
            and not any(x in str(f.layer).upper() for x in ('SLING','DUCT','FEEDER CABLE ROUTE'))]
    result=dict(method='SOURCE_CIRCLE_RADIAL_CONTACT_V1', symbols=[], repaired_endpoints=0,
                repaired_cables=0, derived_carriers=0, rejected_competing_endpoints=0)
    if len(cables)<2:return result
    circles = {}
    supports={f.handle:f for f in features if BUSINESS_LAYER_BY_CODE.get(f.standard_code)=='PTECH'}
    def add(center,radius,handle,support=None):
        key=tuple(round(v,8) for v in (*center,radius))
        row=circles.setdefault(key,dict(center=center,radius=radius,handles=[],supports=[]))
        row['handles'].append(handle)
        if support is not None:row['supports'].append(support)
    for p in primitives:
        g = p.geometry
        if p.entity_type=='INSERT' and p.handle in supports:
            rows=p.block_attrs.get('symbol_circles') or []
            if len(rows)==1 and rows[0]['radius']>0:
                add(tuple(rows[0]['center']),rows[0]['radius'],p.handle,supports[p.handle])
        if p.entity_type != 'CIRCLE' or g is None or g.is_empty:
            continue
        a,b,c,d = g.bounds
        radius=(c-a)/2
        if radius<=0 or abs((d-b)/2-radius)>max(1e-8,radius*1e-6):
            continue
        center=((a+c)/2,(b+d)/2)
        add(center,radius,p.handle)
    symbols=list(circles.values())
    if not symbols:
        return result
    tree=STRtree([Point(s['center']).buffer(s['radius']*1.00001) for s in symbols])
    contacts=defaultdict(list)
    for f in cables:
        points=list(f.geometry.coords)
        if len(points)<2:
            continue
        for end,neighbor in ((0,1),(-1,-2)):
            point=Point(points[end][:2]);hits=[]
            for i in tree.query(point):
                s=symbols[int(i)];cx,cy=s['center'];x,y=points[end][:2];px,py=points[neighbor][:2]
                delta=math.hypot(cx-x,cy-y)
                if abs(delta-s['radius'])>max(1e-7,s['radius']*1e-5):continue
                vx,vy=x-px,y-py;length=math.hypot(vx,vy)
                if length==0 or ((cx-x)*vx+(cy-y)*vy)/(delta*length)<.999:continue
                hits.append(int(i))
            if len(hits)==1:contacts[hits[0]].append((f,end))
            elif len(hits)>1:result['rejected_competing_endpoints']+=1
    accepted={}
    for index,owners in contacts.items():
        # A terminal circle alone is not evidence of a missing connection.
        # Different semantic cable classes do not acquire a shared junction.
        if len({f.handle for f,_ in owners})<2 or len({f.standard_code for f,_ in owners})!=1:continue
        if len({(f.handle,end) for f,end in owners})!=len(owners):continue
        accepted[index]=owners
    # Validate the whole junction before moving either routes or supports.
    # Reject all contacts of an invalid prospective route, then recalculate.
    while accepted:
        proposals=defaultdict(list)
        for index,owners in accepted.items():
            for f,end in owners:proposals[f.handle].append((end,index))
        rejected=set()
        for f in cables:
            changes=proposals.get(f.handle,[])
            if not changes:continue
            points=list(f.geometry.coords)
            for end,index in changes:points[end]=(*symbols[index]['center'],*points[end][2:])
            candidate=LineString(points)
            if candidate.length<=0 or not candidate.is_simple:
                rejected.update(index for _,index in changes)
        if not rejected:break
        accepted={i:owners for i,owners in accepted.items() if i not in rejected}
    moves=defaultdict(list)
    for index,owners in accepted.items():
        symbol=symbols[index]
        for f,end in owners:moves[f.handle].append((end,symbol))
        for support in symbol['supports']:
            support.fixed_props.setdefault('PRE_SYMBOL_POINT_WKT',support.geometry.wkt)
            support.geometry=Point(symbol['center'])
            support.fixed_props['SOURCE_CONTACT_SYMBOL_HANDLE']=';'.join(symbol['handles'])
        result['symbols'].append(dict(source_handles=symbol['handles'],center=list(symbol['center']),
            radius=symbol['radius'],route_handles=sorted({f.handle for f,_ in owners})))
    for f in cables:
        changes=moves.get(f.handle,[])
        if not changes:continue
        old=f.geometry;points=list(old.coords);details=[]
        for end,s in changes:
            prior=points[end];points[end]=(*s['center'],*prior[2:])
            details.append(dict(endpoint=end,original=list(prior),logical_point=list(points[end]),
                                symbol_handles=s['handles'],distance=s['radius']))
        new=LineString(points)
        if new.length<=0 or not new.is_simple:continue
        f.geometry=new;f.fixed_props.setdefault('PRE_SYMBOL_CONTACT_WKT',old.wkt)
        value=json.dumps(details,ensure_ascii=False,sort_keys=True)
        f.fixed_props['SOURCE_SYMBOL_CONTACTS_JSON']=value
        attach_field_evidence(f,FieldEvidence('SOURCE_SYMBOL_CONTACTS_JSON',value,'SOURCE_STRICT',
            'CAD_SYMBOL_CONTACT',result['method'],tuple([f.handle]+[h for _,s in changes for h in s['handles']]),1.0,'SOURCE_DRAWING'))
        result['repaired_cables']+=1;result['repaired_endpoints']+=len(changes)
        # Only an existing carrier derived from this exact source route follows.
        for carrier in features:
            if BUSINESS_LAYER_BY_CODE.get(carrier.standard_code)!='INFRASTRUCTURE':continue
            if str(carrier.fixed_props.get('SOURCE_CABLE_HANDLE') or '')!=str(f.handle):continue
            if carrier.geometry is None or not carrier.geometry.equals_exact(old,1e-8):continue
            carrier.fixed_props.setdefault('PRE_SYMBOL_CONTACT_WKT',carrier.geometry.wkt)
            carrier.geometry=new;carrier.fixed_props['SOURCE_SYMBOL_CONTACTS_JSON']=value
            result['derived_carriers']+=1
    return result
