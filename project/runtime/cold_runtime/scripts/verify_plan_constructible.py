"""Independent saved-route verification; never calls the alignment proposer."""
from pathlib import Path
from collections import Counter
import argparse
import hashlib
import json
import math
import sys

WORK=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(WORK))
from shapely.geometry import LineString,Point,shape
from shapely.ops import unary_union
from cad2gis.design.echo.facility_optical import check_facility
from cad2gis.design.independent_runs import read,dump,sha


def require(value, reason):
    if not value: raise ValueError('CONSTRUCTIBLE_ALIGNMENT_'+reason)


def route(row, catalog):
    if row.get('kind')=='INDOOR_PASS_THROUGH':return None
    points=catalog['points'];cur=row['from_node'];target=row.get('to_node')
    facilities=catalog['problem'].get('facilities',{})
    if cur in facilities:cur=facilities[cur]['node']
    if target in facilities:target=facilities[target]['node']
    start=cur
    carriers={r['carrier_id']:r for r in catalog['problem']['carriers']};xy=[]
    for key in row['carriers']:
        carrier=carriers[key];coords=list(shape(catalog['geometries'][key]).coords)
        if carrier['from_node']==cur:cur=carrier['to_node']
        elif carrier['to_node']==cur:cur=carrier['from_node'];coords.reverse()
        else:raise ValueError('CONSTRUCTIBLE_ALIGNMENT_ROUTE_INCIDENCE')
        require(not xy or math.dist(xy[-1],coords[0])<1e-4,'ROUTE_GAP')
        xy.extend(coords if not xy else coords[1:])
    require(len(xy)>=2,'EMPTY_ROUTE')
    require(Point(xy[0]).distance(shape(points[start]))<1e-4,'ROUTE_START_GEOMETRY')
    if target is not None:
        require(cur==target,'ROUTE_DESTINATION')
        require(Point(xy[-1]).distance(shape(points[target]))<1e-4,'ROUTE_END_GEOMETRY')
    return LineString(xy)


def turns(line):
    if line is None:return 0
    xy=[]
    for point in line.coords:
        if not xy or math.dist(xy[-1],point)>=.2:xy.append(point)
    if xy[-1]!=line.coords[-1]:xy.append(line.coords[-1])
    count=0
    for a,b,c in zip(xy,xy[1:],xy[2:]):
        u=(b[0]-a[0],b[1]-a[1]);v=(c[0]-b[0],c[1]-b[1])
        lu,lv=math.hypot(*u),math.hypot(*v)
        if min(lu,lv)<.2:continue
        count+=math.degrees(math.acos(max(-1.,min(1.,sum(x*y for x,y in zip(u,v))/(lu*lv)))))>=15.-1e-8
    return count


def verify(case, parent):
    case,parent=Path(case),Path(parent)
    pins={}
    for name in ('parent-pin-ledger.json','candidate-pin-ledger.json'):
        for path,digest in read(case/name)['pins'].items():
            require(sha(Path(path))==digest,'INPUT_PIN');pins[path]=digest
    old,new=read(parent/'static-catalog.json'),read(case/'static-catalog.json')
    require(old['points']==new['points'],'FIXED_GRAPH_NODES')
    require(old['access_evidence']==new['access_evidence'],'SOURCE_MASKS')
    for name in ('sites.json','assignment.json'):
        require(read(case/name)==read(parent/name),'FIXED_SITES_OR_ASSIGNMENT')
    surface=old['access_evidence']['__surface__']
    blocked=unary_union([shape(g).buffer(.3,join_style=2) for g in surface['roofs']]+[shape(surface['excluded']),shape(surface['pavement'])])
    free=shape(surface['area']).difference(blocked)
    old_cs={r['carrier_id']:r for r in old['problem']['carriers']}
    new_cs={r['carrier_id']:r for r in new['problem']['carriers']}
    selected=set();selected_old=set();before=[];after=[];oracle=[]
    for j in (1,2):
        oc,nc=read(parent/f'pm-{j}/catalog.json'),read(case/f'pm-{j}/catalog.json')
        os,ns=read(parent/f'pm-{j}/result.json')['solution'],read(case/f'pm-{j}/result.json')['solution']
        for field in ('devices','pbos'):
            require(os[field]==ns[field],'FIXED_OPTICAL_EQUIPMENT')
        require(oc['points']==nc['points'],'DISTRICT_NODES')
        oa={a['arc_id']:a for a in oc['problem']['arcs']};na={a['arc_id']:a for a in nc['problem']['arcs']}
        seen=set()
        for key,spec in ns['cables'].items():
            ancestor=key;visited=set()
            while ancestor not in os['cables']:
                require(ancestor not in visited and ancestor in na,'ARC_ANCESTRY');visited.add(ancestor)
                ancestor=na[ancestor].get('alignment_parent_arc')
            require(ancestor not in seen,'DUPLICATED_OPTICAL_ARC');seen.add(ancestor)
            require(spec==os['cables'][ancestor],'OPTICAL_CABLE_SPEC')
            for field in ('from_node','to_node','kind'):
                require(na[key].get(field)==oa[ancestor].get(field),'OPTICAL_TOPOLOGY')
            before.append(route(oa[ancestor],oc));after.append(route(na[key],nc))
            selected.update(na[key]['carriers']);selected_old.update(oa[ancestor]['carriers'])
        require(seen==set(os['cables']),'OPTICAL_COVERAGE')
        check=check_facility(nc['problem'],ns)
        require(check['status']=='PASS','OPTICAL_ORACLE')
        require(check==read(case/f'pm-{j}/result.json')['check'],'SAVED_OPTICAL_CHECK')
        oracle.append(dict(pm=j,status='PASS'))
    ot,nt=read(parent/'transport.json'),read(case/'transport.json')
    require(len(ot['segments'])==len(nt['segments']),'TRANSPORT_COUNT')
    require(ot['junctions']==nt['junctions'],'TRANSPORT_DEVICES')
    for a,b in zip(ot['segments'],nt['segments']):
        for field in ('from_node','to_node','spec_id'):
            require(a[field]==b[field],'TRANSPORT_TOPOLOGY')
        before.append(route(a,old));after.append(route(b,new))
        selected_old.update(a['carriers']);selected.update(b['carriers'])
    new_geometries={key:shape(new['geometries'][key]) for key in selected}
    changed=[]
    for key,line in new_geometries.items():
        row=new_cs[key]
        require(abs(line.length-row['length_m'])<1e-4,'CARRIER_LENGTH')
        if key in old_cs:
            require(new['geometries'][key]==old['geometries'][key] and row==old_cs[key],'OLD_CARRIER_DRIFT')
            continue
        parents=row.get('alignment_parent_carriers',[])
        require(parents and set(parents)<=selected_old,'NEW_CARRIER_LINEAGE')
        previous=route(dict(from_node=row['from_node'],carriers=parents),old)
        require(Point(previous.coords[-1]).distance(shape(new['points'][row['to_node']]))<1e-4,'REPLACEMENT_ENDPOINT')
        require(Point(line.coords[0]).distance(Point(previous.coords[0]))<1e-4 and Point(line.coords[-1]).distance(Point(previous.coords[-1]))<1e-4,'CHORD_ENDPOINT')
        require(line.is_simple and line.length<=previous.length+1e-5,'CHORD_LENGTH')
        require(free.buffer(1e-6).covers(line),'CHORD_MASK_CLEARANCE')
        others=unary_union([g for other,g in new_geometries.items() if other!=key])
        allowed=Point(line.coords[0]).buffer(1e-5).union(Point(line.coords[-1]).buffer(1e-5))
        require(line.intersection(others).difference(allowed).is_empty,'NEW_PHYSICAL_CONTACT')
        changed.append(key)
    values={}
    for label,lines,base,keys in [('before',before,old,selected_old),('after',after,new,selected)]:
        measured=[g for g in lines if g is not None]
        values[label]=dict(cable_m=sum(g.length for g in measured),bends=sum(map(turns,measured)),
            civil_m=unary_union([shape(base['geometries'][key]) for key in keys]).length)
    for key in ('cable_m','civil_m','bends'):
        require(values['after'][key]<=values['before'][key]+1e-4,'OBJECTIVE_INCREASE_'+key.upper())
    pins.update({str(Path(__file__).resolve()):sha(Path(__file__))})
    return dict(status='PASS',scope='INDEPENDENT_FIXED_OPTICAL_TOPOLOGY_AND_NEW_ALIGNMENT_GEOMETRY',
        before=values['before'],after=values['after'],changed_carriers=changed,pm_oracles=oracle,
        source_geometry_proof_reused=False,clearance_m=.3,construction_grade=False,global_optimum_claimed=False,
        caveat='Source masks interpreted; turning radius, wall rights and indoor lengths unconfirmed',pins=pins)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for name in ('case','parent','output'):parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args();proof=verify(args.case,args.parent);dump(args.output,proof)
    print(json.dumps({k:proof[k] for k in ('status','before','after')},ensure_ascii=True),flush=True)
